"""BTC5m R10 ADMISSION CHECK (offline; mechanism only, never venue or economic evidence).

WHY (2026-12-18 16:00Z). Campaign btc5m-base70-20261218-1600z armed with L5_BTC5M_OPEN_QTY=1 and a $0.70
campaign loss cap. Every opening was refused OPEN_PAIR_OR_SKIP:SET_PRECHECK:SHARED_RESERVATION
(RESERVATION_WOULD_EXCEED_CAP: the two-leg opening holds its GROSS outlay, ~$0.90, against a reservation cap
of min(envelope aggregate, daily room, campaign room - unsettled worst cases) = $0.70). The campaign could
arm but could not execute its strategy.

`simulate_admission(env, scenarios)` drives the PRODUCTION runner Session + executor + Win-Win seed step with a
lane variable set, against a simulated venue (scripted books; a resting maker bid fills when that side's ask
reaches it) and a fake account record (venue lifetime room, conservative snapshot headroom), through every
admission gate up to the venue POST: preflight/readiness, session gates, `account_risk` (real code, with
L5_BTC5M_RUNTIME_CONSERVATIVE_LIFETIME as configured), the envelope, `_reservation_cap`, the
OPEN_PAIR_OR_SKIP whole-set pre-check (SET_PRECHECK:SHARED_RESERVATION), the completion-priority reservation
pre-check, `_scaled_loss_fault` (size-scaled stage) and `RESV.reserve`. An order counts as admitted only when
it reached the (fake) transport.

Capabilities, each judged on the orders that reached the transport, classified by the inventory held when
the step began:
  a OPEN          both opening legs (flat window, one order per side)
  b RECOVERY      one side filled, the other not: a taker submission on the empty side. Maker reprices
                  are counted separately. Neither proves a fill.
  c ACCUMULATE    an add on the falling side (a side already held, at a price under its average cost)
  d COMPLEMENT    an add on the underweight side once both sides are held
  e PIVOT         a complement after the heavy side flipped at least once (reversal)
  f REACCUMULATE  an add after a rebalance (|UP - DOWN| back under one opening lot) once a complement filled

Imports the offline test doubles under tests/ (simulated venue, arming package); never used by a service.
"""
from __future__ import annotations

import contextlib
import copy
import datetime as dt
import json
import os
import tempfile
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional

UP, DOWN = "UP", "DOWN"
CAPS = ("a_open", "b_stranded_recovery", "c_falling_accumulation", "d_complement", "e_pivot_rebalance",
        "f_reaccumulate_after_rebalance")
RELEASE_SHA = "5bd29ab381bf1e9782262c11fdb1db8ba5339698"

#: lane keys never copied: identities, dates and authorizing documents (the harness supplies its own,
#: consistent ones, with the lane's loss halt figures), and live-only plumbing the simulation cannot serve
DOC_KEYS = ("L5_CAMPAIGN_APPROVAL_BTC5M", "L5_PERSISTENT_ENVELOPE", "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN",
            "L5_BTC5M_CAMPAIGN_LOSS_HALT", "L5_ARM_RESERVE_ALLOWLIST", "L5_ARM_RESERVE_ALLOWLIST_SHA256",
            "L5_BTC5M_ACCUMULATION_DOC_SHA256", "L5_DEPLOYMENT_ID", "L5_EXPERIMENT_ID", "L5_BTC5M_HARD_EXPIRY_UTC",
            "L5_BTC5M_NOT_AFTER", "L5_LIVE_AUTH_NOT_AFTER", "L5_LIVE_AUTH_MAX_WINDOWS", "PMUS_Q1_ARM",
            "L5_BTC5M_LIVE", "L5_BTC5M_CAMPAIGN_RECON_ACCEPT_BOUND", "L5_BTC5M_AB_T0",
            #: venue-published figure and the private order socket: not served by the simulated venue
            "L5_VENUE_AUTHORITATIVE", "L5_BTC5M_PRIVATE_ORDER_STREAM")


IDENTITY_KEYS = ("deployment", "campaign_id", "markets", "window_starts", "series", "experiment",
                 "experiment_id", "deployment_id", "max_windows")


def _lin(points):
    def f(t):
        for (t0, m0), (t1, m1) in zip(points, points[1:]):
            if t0 <= t <= t1:
                return m0 + (m1 - m0) * (t - t0) / (t1 - t0)
        return points[-1][1] if t > points[-1][0] else points[0][1]

    def book(t):
        m = D(str(round(max(0.03, min(0.97, f(t))), 2)))
        return {"bid": m - D("0.01"), "ask": m + D("0.01"), "age_s": 0.1}
    return book


#: UP mid (DOWN is the complement) over the 300 s window
#: where each capability must be admitted (every listed scenario); "a_open" in every scenario run
REQUIRED_IN = {"b_stranded_recovery": ("stranded_mild",),
               "c_falling_accumulation": ("oscillating_fast", "reversals"),
               "d_complement": ("oscillating_fast", "reversals"),
               "e_pivot_rebalance": ("oscillating_fast", "reversals"),
               "f_reaccumulate_after_rebalance": ("oscillating_fast", "reversals")}


def _sine(center, amp, period_s):
    import math

    def book(t):
        m = D(str(round(center + amp * math.sin(2 * math.pi * t / period_s), 2)))
        return {"bid": m - D("0.01"), "ask": m + D("0.01"), "age_s": 0.1}
    return book


SCENARIOS: Dict[str, Any] = {
    #: both sides trade through resting bids repeatedly (the fix2 harness path: 0.65 +- 0.10, period 157 s)
    "oscillating": _sine(0.65, 0.10, 157.08),
    #: faster, wider swings around even money
    "oscillating_fast": _sine(0.50, 0.15, 80.0),
    #: UP drops right after the opening (UP leg fills) and DOWN runs away (DOWN leg stranded)
    "stranded": [(0, 0.50), (8, 0.50), (20, 0.34), (300, 0.30)],
    #: a milder stranding: the DOWN leg stays within the taker-recovery allowance
    "stranded_mild": [(0, 0.50), (8, 0.50), (14, 0.45), (300, 0.45)],
    #: no reversal: UP falls steadily
    "falling": [(0, 0.70), (250, 0.21), (300, 0.21)],
    #: repeated reversals
    "reversals": [(0, 0.50), (50, 0.30), (110, 0.70), (170, 0.30), (230, 0.70), (300, 0.55)],
}


#: ---------------------------------------------------------------------------------------------------------
#: SIMULATED IOC MATCH (opt-in; SIMULATED, mechanism only: never venue, fill or economic evidence).
#:
#: The default simulated venue (IOC_FILL_LEGACY) never matches at submit and fills resting orders only at the
#: NEXT book poll. Production reads a crossing order back and cancels its remainder in the SAME step, so on
#: that venue an immediate-or-cancel order can never fill, whatever its price: every recovery showed zero
#: fill. IOC_FILL_MODEL adds the missing venue behaviour and nothing else. It is selected explicitly
#: (`ioc_fill_model=IOC_FILL_MODEL`); without it every run, grade and existing assertion is unchanged. The
#: grader (_classify, recovery_check, REQUIRED_IN, SCENARIOS, CAPS) is not touched by it.
#:
#: Rules: an arriving non-post-only BUY is matched against the size DISPLAYED on its own side of the scripted
#: book at that instant (UP: the ask and its size; DOWN: 1 - bid and the bid's size, the venue's single-
#: instrument model; the same sizes the authenticated mirror publishes to the decision). Only levels priced AT
#: OR BELOW the limit fill, cheapest first, each up to its displayed size: short size gives a partial fill and
#: a limit below the ask gives nothing. The unfilled remainder is retired at once (immediate-or-cancel). The
#: taker commission is coefficient x q x p x (1 - p) summed over the fills, rounded to the cent half-to-even
#: (the venue's documented rule), and is reported on the order read. A scenario may state two latency cases:
#: `sim_ioc_depth` (the size actually met on arrival, when smaller than displayed) and `sim_ioc_adverse_ticks`
#: (the ask moved up that many ticks between the decision and the arrival). The simulated venue reports no
#: average price, so production books the fill at its limit (never below the true cost).
#:
#: ARRIVAL LATENCY (`ioc_arrival_latency_s`, default 0). At 0 the order is matched against the scripted book
#: of the very instant the decision priced on, with 1000 displayed against 0.50: that fill is GUARANTEED BY
#: CONSTRUCTION and is not evidence that a recovery fills. With a stated latency the order is matched against
#: the scripted book at decision time + latency instead (price and displayed size as of arrival), against
#: the unchanged limit. `ioc_latency_sweep` reports the outcome per scenario for a list of latencies; that
#: table, not the zero-latency one, is what may be cited about recovery.
#:
#: FEE. The simulated venue STATES the commission rounded to the nearest cent (half-even), which production
#: then books. Production's own formula fee (`booked_order_fee` without a stated commission,
#: `taker_fee_total`) rounds UP to the cent. Every audit row carries both (`fee`, `fee_formula_round_up`).
IOC_FILL_MODEL = "SIMULATED_IOC_MATCH_DISPLAYED_DEPTH"
IOC_FILL_LEGACY = "LEGACY_IOC_NEVER_MATCHED"
SIM_DISPLAYED_SIZE = D("1000")          # what tests.test_l5_btc5m_runner.MirrorAuthBook publishes


def simulated_ioc_match(limit: D, qty: D, levels: List[tuple], coef: Any) -> Dict[str, Any]:
    """SIMULATED. Fill `qty` at prices <= `limit` against `levels` [(price, displayed size)], cheapest first.
    Returns filled_qty, cost (at the level prices), fills [(price, qty)], fee_exact and fee (cent, half-even).
    Never fills above the limit or beyond a level's displayed size. An unreadable coefficient raises."""
    if coef is None:
        raise ValueError("simulated IOC match needs the venue fee coefficient")
    coef, limit, left = D(str(coef)), D(str(limit)), D(str(qty))
    fills, cost, exact = [], D("0"), D("0")
    for px, size in sorted((D(str(p)), D(str(z))) for p, z in levels):
        if left <= 0 or px > limit:
            break
        take = min(left, max(D("0"), size))
        if take <= 0:
            continue
        fills.append((px, take))
        cost += take * px
        exact += coef * take * px * (D("1") - px)
        left -= take
    filled = sum((q for _p, q in fills), D("0"))
    from decimal import ROUND_CEILING, ROUND_HALF_EVEN
    fee = exact.quantize(D("0.01"), rounding=ROUND_HALF_EVEN) if filled > 0 else D("0")
    fee_up = exact.quantize(D("0.01"), rounding=ROUND_CEILING) if filled > 0 else D("0")
    return {"filled_qty": filled, "cost": cost, "fills": fills, "fee_exact": exact, "fee": fee,
            "fee_formula_round_up": fee_up}


def load_lane(path: str) -> Dict[str, str]:
    with open(path) as fh:
        d = json.load(fh)
    if not isinstance(d, dict):
        raise ValueError("lane vars must be a JSON object")
    return {str(k): ("" if v is None else str(v)) for k, v in d.items()}


def proposed(lane: Mapping[str, str], open_qty: str, *, wpr: bool = True, rcl: bool = True,
             scaled: bool = False) -> Dict[str, str]:
    """The lane set with L5_BTC5M_OPEN_QTY=`open_qty` and both R10 switches; NO loss limit changed.

    The stage table's `contracts` follows the opening quantity and its DOLLAR taker allowance becomes
    contracts x the unchanged per-contract allowance (0.5 x 0.08 = 0.04: lower, never higher); every LIMIT
    (unmatched, window, side, exposure, campaign, daily) is the lane's. `scaled` adds the size-scaled
    controller key (stage 5's mechanism): the shared reservation then bounds GROSS outlay by the gross caps
    and WORST-CASE SETTLEMENT LOSS by the loss rooms (campaign cap, account room), instead of comparing gross
    outlay with the campaign loss room. Every authorizing document states the same table."""
    e = dict(lane)
    e["L5_BTC5M_OPEN_QTY"] = str(open_qty)
    if wpr:
        e["L5_BTC5M_WHOLE_POSITION_REBALANCE"] = "ON"
    if rcl:
        e["L5_BTC5M_RUNTIME_CONSERVATIVE_LIFETIME"] = "ON"
    raw = e.get("L5_BTC5M_STAGE_LIMITS")
    if raw:
        st = json.loads(raw)
        q = D(str(open_qty))
        st["contracts"] = format(q.normalize(), "f") if q != q.to_integral() else str(int(q))
        st["stage"] = "%sx%s" % (st["contracts"], st.get("windows", "6"))
        if "taker_allowance_per_contract_usd" in st:
            per = D(st["taker_allowance_per_contract_usd"])
            st["taker_allowance_usd"] = str(min(D(st.get("taker_allowance_usd", per * q)), per * q)
                                            .quantize(D("0.001")).normalize())
            #: the recovery's dollar allowance may not exceed the stage's (ww_open_taker_cfg: INVALID)
            tk = e.get("L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD")
            if tk and D(tk) > D(st["taker_allowance_usd"]):
                e["L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD"] = st["taker_allowance_usd"]
        if scaled:
            st["scaling"] = "OPEN_QTY"
        else:
            st.pop("scaling", None)
        e["L5_BTC5M_STAGE_LIMITS"] = json.dumps(st)
        for k in ("L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M", "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN",
                  "L5_BTC5M_CAMPAIGN_LOSS_HALT"):
            if e.get(k):
                d = json.loads(e[k])
                if "size_stage_limits" in d:
                    d["size_stage_limits"] = dict(st)
                    e[k] = json.dumps(d)
    return e


def limits_not_raised(before: Mapping[str, str], after: Mapping[str, str]) -> List[str]:
    """Every loss / exposure / taker figure in `after` that is ABOVE `before` (empty = none raised)."""
    out = []
    keys = ("L5_BTC5M_STRADDLE_MAX_SIDE_USD", "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD",
            "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD", "L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD",
            "L5_BTC5M_AC_LOSS_BUDGET_USD", "L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD")
    for k in keys:
        a, b = before.get(k), after.get(k)
        if a and b and D(b) > D(a):
            out.append(k)
    if after.get("L5_BTC5M_TAKER_COMPLETION", "") != before.get("L5_BTC5M_TAKER_COMPLETION", ""):
        out.append("L5_BTC5M_TAKER_COMPLETION")
    ca, cb = campaign_cap(before), campaign_cap(after)
    if ca is not None and (cb is None or cb > ca):
        out.append("campaign max_loss_usd")
    try:
        sa, sb = json.loads(before["L5_BTC5M_STAGE_LIMITS"]), json.loads(after["L5_BTC5M_STAGE_LIMITS"])
        for k in ("unmatched_usd", "window_loss_usd", "side_usd", "exposure_usd", "campaign_loss_usd",
                  "daily_loss_usd", "taker_allowance_usd", "taker_allowance_per_contract_usd"):
            if k in sb and (k not in sa or D(sb[k]) > D(sa[k])):
                out.append("stage." + k)
    except (KeyError, ValueError):
        pass
    try:
        ea, eb = json.loads(before["L5_PERSISTENT_ENVELOPE"]), json.loads(after["L5_PERSISTENT_ENVELOPE"])
        for k in ("max_aggregate_usd", "max_per_market_usd", "max_daily_loss_usd"):
            if D(eb[k]) > D(ea[k]):
                out.append("envelope." + k)
        if eb.get("taker_allowed") and not ea.get("taker_allowed"):
            out.append("envelope.taker_allowed")
    except (KeyError, ValueError):
        pass
    return out


def campaign_cap(env: Mapping[str, str]) -> Optional[D]:
    try:
        return D(str(json.loads(env.get("L5_BTC5M_CAMPAIGN_LOSS_HALT") or "")["max_loss_usd"]))
    except Exception:                                          # noqa: BLE001
        return None


def _account_doc(now: dt.datetime, conservative: D, venue: D) -> Dict[str, Any]:
    """An account-risk record whose venue lifetime room is `venue` and whose conservative snapshot lifetime
    headroom is `conservative` (daily rooms ample, reconciled, fresh at `now`)."""
    from src import l5_account_snapshot as SNAP
    from tests import test_l5_btc5m_runner as TR
    r = {"readable": True, "reason": None, "utc_day": now.strftime("%Y-%m-%d"),
         "utc_day_realized_usd": "0", "daily_halt_usd": "50",
         "lifetime_realized_usd": str(D("-81.30")), "cumulative_loss_ceiling_usd": str(D("81.30") + venue),
         "operator_halt": False, "portfolio_drawdown": {"state": "OFF", "refusal": None},
         "equity_baseline": {"state": "OFF", "refusal": None}, "venue_basis": dict(TR.venue_basis_block(), summary={
             "downward_adjustment_usd": "0", "feed_complete": True,
             "as_of": (now - dt.timedelta(seconds=600)).isoformat()})}
    ceiling = D("102")
    realized = conservative - ceiling
    s = {"schema": SNAP.SCHEMA, "sequence": 7, "as_of_utc": (now - dt.timedelta(seconds=2)).isoformat(),
         "limits": {"cumulative_loss_ceiling_usd": str(ceiling)},
         "trading": {"realized_trading_pnl_usd": str(realized)},
         "reserve": {"unresolved_usd": "0", "items": 0, "by_reason": {}, "largest": [],
                     "unquantified_markets": 0},
         "conservative": {"lifetime_usd": str(realized)},
         "headroom": {"lifetime_usd": str(conservative), "daily_usd": "50",
                      "new_exposure_usd": str(min(conservative, D("50")))},
         "reconciliation": {"status": "RECONCILED", "reasons": [], "alerts": []}}
    r[SNAP.BLOCK_KEY] = SNAP.seal(s)
    return {"as_of_utc": (now - dt.timedelta(seconds=3)).isoformat(), "account_risk": r}


def _classify(sends: List[Dict[str, Any]], q0: D) -> Dict[str, Any]:
    """Which capabilities the transported orders demonstrate (see module doc)."""
    got: Dict[str, Any] = {}
    heavy_seen, flips, complement_filled = None, 0, False
    for s in sends:
        inv = s["inv_before"]
        qu, qd = inv[UP]["qty"], inv[DOWN]["qty"]
        side, px = s["side"], s["price"]
        other = DOWN if side == UP else UP
        h = UP if qu > qd else DOWN if qd > qu else None
        if h is not None:
            if heavy_seen is not None and h != heavy_seen:
                flips += 1
            heavy_seen = h
        if s.get("complement_filled_before"):
            complement_filled = True
        if qu == 0 and qd == 0:
            got.setdefault("a_open", []).append(s)
            continue
        if (qu > 0) != (qd > 0) and inv[side]["qty"] == 0:
            #: the configured recovery is the capped TAKER cross (WW open taker recovery); a maker reprice
            #: of the stranded leg is reported beside it but does not count as recovering
            got.setdefault("b_stranded_recovery" if s.get("post_only") is False
                           else "b0_maker_reprice_of_stranded_leg", []).append(s)
            continue
        if qu > 0 and qd > 0:
            mine, oth = inv[side], inv[other]
            if mine["qty"] < oth["qty"]:
                got.setdefault("d_complement", []).append(s)
                if flips >= 1:
                    got.setdefault("e_pivot_rebalance", []).append(s)
                if flips >= 2:
                    got.setdefault("e2_pivot_after_second_reversal", []).append(s)
            elif mine["qty"] > 0 and px < mine["cost"] / mine["qty"]:
                got.setdefault("c_falling_accumulation", []).append(s)
            if complement_filled and abs(qu - qd) < q0:
                got.setdefault("f_reaccumulate_after_rebalance", []).append(s)
    return got


def recovery_check(got, orders, market, rec):
    """Separate simulated fill evidence for the stranded scenario.
    Conservative: one exact recovery must cover the original imbalance,
    and the scenario must close balanced with reconciled quantities.
    """
    attempts = got.get("b_stranded_recovery", [])
    result = {"attempts": len(attempts), "matched_full_fill": False,
              "balanced": False, "ok": False}
    try:
        q = rec["ledger_qty"]
        result["balanced"] = bool(rec.get("qty_match") is True
                                  and D(q[UP]) == D(q[DOWN]) > 0)
        for s in attempts:
            cid = s["cid"]
            row = orders.get(cid) or {}
            side = s["side"]
            other = DOWN if side == UP else UP
            qty = s["qty"]
            if (cid and row.get("client_order_id") == cid and row.get("venue_order_id")
                    and row.get("market") == market and row.get("side") == side
                    and row.get("mode") == "TAKER" and s["post_only"] is False
                    and row.get("reason") == s["reason"] == "TAKER_OPEN_COMPLETE"
                    and D(row["price"]) == s["price"]
                    and D(row["filled_qty"]) == D(row["qty"]) == qty > 0
                    and s["inv_before"][side]["qty"] == 0
                    and s["inv_before"][other]["qty"] == qty
                    and D(q[side]) >= qty):
                result["matched_full_fill"] = True
        result["ok"] = result["balanced"] and result["matched_full_fill"]
    except (KeyError, TypeError, ArithmeticError, ValueError):
        result["ok"] = False
    return result


def _two_opening_legs(sends: List[Dict[str, Any]]) -> bool:
    op = [s for s in sends if s["inv_before"][UP]["qty"] == 0 and s["inv_before"][DOWN]["qty"] == 0]
    return {s["side"] for s in op} == {UP, DOWN}


#: SERVICE-LEVEL variables the lane overlay does not carry (set on the BTC5m service itself). ASSUMED here and
#: reported: the behaviour probe (whose verdict gates the taker opening recovery) requires STRADDLE entry mode.
SERVICE_ENV = {"L5_BTC5M_ENTRY_MODE": "STRADDLE", "L5_BTC5M_STRADDLE_BOOK_RELATIVE": "YES",
               "L5_BTC5M_STRADDLE_REQUOTE_TICKS": "2", "L5_BTC5M_STRADDLE_LEG_MAX_AGE_S": "240",
               "L5_BTC5M_STRADDLE_PAIR_CEILING": "0.96"}


def run_scenario(env: Mapping[str, str], name: str, points: List[tuple], *, conservative: D, venue: D,
                 workdir: str, settle_px: str = "1",
                 service_env: Optional[Mapping[str, str]] = None,
                 prepare: Optional[Callable[[Any], None]] = None,
                 inspect: Optional[Callable[[Any, Dict[str, Any]], None]] = None,
                 post_submit: Optional[Callable[[Any, str, Dict[str, Any]], None]] = None,
                 ioc_fill_model: Optional[str] = None,
                 ioc_arrival_latency_s: Any = 0) -> Dict[str, Any]:
    """One 5-minute window of the production Session on the simulated venue with `env`.

    `ioc_fill_model` None = the legacy simulated venue (a crossing order never matches); IOC_FILL_MODEL = the
    SIMULATED displayed-depth match described at its definition. Any other value is refused.
    `ioc_arrival_latency_s` (IOC_FILL_MODEL only): the crossing order meets the scripted book of decision
    time + this many seconds. 0 = the decision's own instant (a fill by construction)."""
    if ioc_fill_model not in (None, IOC_FILL_LEGACY, IOC_FILL_MODEL):
        raise ValueError("unknown ioc_fill_model %r" % (ioc_fill_model,))
    ioc_fill_model = ioc_fill_model or IOC_FILL_LEGACY
    ioc_arrival_latency_s = float(ioc_arrival_latency_s)
    if not 0 <= ioc_arrival_latency_s <= 30:
        raise ValueError("ioc_arrival_latency_s must be within 0..30")
    if ioc_arrival_latency_s and ioc_fill_model != IOC_FILL_MODEL:
        raise ValueError("ioc_arrival_latency_s needs ioc_fill_model=IOC_FILL_MODEL")
    import pytest
    from src import l5_btc5m_execution as X
    from src import l5_btc5m_runner as R
    from src import l5_btc5m_winwin_seed as WW
    from tests import test_l5_btc5m_winwin_live_fix2 as F

    # First-check packages must carry one identical approval for the
    # direct runner and the fleet. Check before the synthetic identity
    # substitution below, which would otherwise hide missing approvals.
    first_check = X.first_check_pinned(env) or (
        env.get(X.POSITION_CYCLE_ENV) == "ON" and env.get(X.WW_OPEN_TAKER_WAIT_ENV) == "0")
    if first_check:
        direct = env.get("L5_CAMPAIGN_APPROVAL")
        if not direct or direct != env.get("L5_CAMPAIGN_APPROVAL_BTC5M"):
            return dict(scenario=name, preflight="FAILED", preflight_failed=["FIRST_CHECK_APPROVAL_MISMATCH"],
                        sent=0, orders=[], capabilities={}, refusals={}, recovery_outcomes={})

    path = points if callable(points) else _lin(points)
    if first_check:
        # ADDITIVE, first-check packages only. The production book always carries the venue's fee
        # coefficient key (l5_venue_constraints.carry) and this profile refuses to cross without a readable
        # one. The simulated venue states the documented coefficient unless the scenario states its own.
        from src import l5_venue_constraints as _VC
        _plain = path

        def path(t):
            book = dict(_plain(t))
            book.setdefault(_VC.BOOK_FEE, D("0.11"))
            return book
    os.makedirs(workdir, exist_ok=True)
    workdir = tempfile.mkdtemp(prefix="run-", dir=workdir)      # fresh durable state every run
    out: Dict[str, Any] = {"scenario": name}
    with pytest.MonkeyPatch.context() as mp, contextlib.redirect_stdout(open(os.devnull, "w")):
        for k in list(os.environ):
            if k.startswith(("L5_", "PMUS_")):
                mp.delenv(k, raising=False)
        # The cycle requires three authorizations. Generate matching fake
        # documents instead of importing live credentials or a 24-window grant.
        if env.get("L5_BTC5M_POSITION_CYCLE") == "ON":
            pkg, arm = F.package(windows=3)
        else:
            pkg, arm = F.package()
        arm = dict(arm)
        lane_halt = json.loads(env["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
        halt = json.loads(arm["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
        for k in ("max_loss_usd", "stop_consecutive_losses", "stop_loss_per_window_usd"):
            if k in lane_halt:
                halt[k] = lane_halt[k]
        arm["L5_BTC5M_CAMPAIGN_LOSS_HALT"] = json.dumps(halt)
        #: the lane's authorizing documents' LIMITS and grants (taker allowance, size stage, loss figures) on
        #: the harness's documents; identities, dates, markets and nonces stay the harness's own
        for k in ("L5_PERSISTENT_ENVELOPE", "L5_CAMPAIGN_APPROVAL_BTC5M", "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"):
            if not env.get(k):
                continue
            mine, theirs = json.loads(arm[k]), json.loads(env[k])
            for kk, vv in theirs.items():
                if kk in IDENTITY_KEYS or "nonce" in kk or "utc" in kk:
                    continue
                mine[kk] = vv
            arm[k] = json.dumps(mine)
        from src import l5_behaviour_probe as PROBE
        if arm.get(PROBE.ACCUMULATION_DOC_SHA256_ENV):
            arm[PROBE.ACCUMULATION_DOC_SHA256_ENV] = PROBE.campaign_document_sha256(
                arm[PROBE.CAMPAIGN_DOC_ENV])
        ap = json.loads(arm["L5_CAMPAIGN_APPROVAL_BTC5M"])
        ap["release_sha"] = RELEASE_SHA
        arm["L5_CAMPAIGN_APPROVAL_BTC5M"] = json.dumps(ap)
        mp.setattr(F, "package", lambda: (pkg, arm))
        extra = dict(SERVICE_ENV if service_env is None else service_env)
        extra.update({k: v for k, v in env.items() if k not in DOC_KEYS and "ORDER_ID" not in k})
        if first_check:
            # Sim.apply_arm_env mirrors the fixture's own dates, release
            # and nonce. Never replace that with the source document.
            extra.pop("L5_CAMPAIGN_APPROVAL", None)
        from src import l5_btc5m_execution as _X
        if env.get(_X.INVENTORY_FIRST_ENV) == "ON" and _X.inventory_first_budget_fault(env) is None:
            #: inventory-first only: the completing-order budget is judged against the LANE's own window
            #: count, which is a document key and is not copied (the harness authorizes its own windows).
            #: A budget the lane's own count accepts is therefore not handed to the simulation, where the
            #: harness's count would misjudge it; one the lane's count refuses is left in and fails the run.
            for _k in _X.INVENTORY_FIRST_NO_BUDGET:
                extra.pop(_k, None)
        extra["RAILWAY_GIT_COMMIT_SHA"] = RELEASE_SHA
        extra["L5_SHARED_RESERVATION"] = os.path.join(workdir, "resv", "reservation.json")
        os.makedirs(os.path.dirname(extra["L5_SHARED_RESERVATION"]), exist_ok=True)
        refusals: List[Dict[str, Any]] = []
        import pathlib
        sim = F.Sim(pathlib.Path(workdir), mp, path, settle_px=settle_px, extra_env=extra)
        sim.session.max_windows = 1
        #: as main() builds it: the behaviour probe is the executor's ev_waiver_fn (the taker-recovery gate
        #: reads its verdict)
        sim.ex._ev_waiver_fn = PROBE.evaluate                                   # noqa: SLF001

        def risk_fn(now, own):
            return R.account_risk(url="http://account.invalid/registry", now=now, own_unaccounted=own,
                                  fetch=lambda u: _account_doc(now, conservative, venue))
        sim.session.risk_fn = risk_fn
        rows_comp: set = set()
        sends: List[Dict[str, Any]] = []
        real_step = sim.ex.step

        t0 = F.T0.timestamp()

        peaks = {"gross_usd": D("0"), "worst_loss_usd": D("0")}

        def before_submit(o):
            #: EVERY order that reached the transport, from any path (step, fallback, wake), with the inventory
            #: the lane held at that instant
            inv = sim.ex.inventory(F.M0)
            try:
                from src import l5_shared_reservation as RESV
                agg = RESV.aggregate()
                n_ = D(str(o.get("qty"))) * D(str(o.get("price")))
                if agg.get("ok"):
                    #: the reserve call has already run: the aggregate includes this order
                    peaks["gross_usd"] = max(peaks["gross_usd"], D(str(agg["usd"])))
                wl = sim.ex.market_worst_loss(F.M0, sim.ex._now() if hasattr(sim.ex, "_now") else None)
                if wl is not None:
                    peaks["worst_loss_usd"] = max(peaks["worst_loss_usd"], wl)
            except Exception:                                  # noqa: BLE001
                pass
            sends.append({"cid": o.get("client_order_id"), "t": round(sim.clock() - t0, 2), "side": o.get("side"),
                          "price": D(str(o.get("price"))), "qty": D(str(o.get("qty"))),
                          "reason": o.get("reason"), "post_only": o.get("post_only"),
                          "inv_before": {s: {"qty": D(str(inv[s]["qty"])), "cost": D(str(inv[s]["cost"]))}
                                         for s in (UP, DOWN)},
                          "complement_filled_before": bool(rows_comp)})
        sim.venue.before_submit = before_submit
        if post_submit is not None:
            real_submit = sim.venue.submit

            def submit(intent):
                r_ = real_submit(intent)
                post_submit(sim, str(r_.get("order_id")), dict(intent))
                return r_
            sim.venue.submit = submit

        ioc_audit: List[Dict[str, Any]] = []
        if ioc_fill_model == IOC_FILL_MODEL:
            #: SIMULATED IOC MATCH (see IOC_FILL_MODEL). The mirror publishes the scripted sizes when a
            #: scenario states them, so the decision and the match see the same displayed book.
            from src import l5_venue_constraints as _VCI
            _sub, _ord, _snap = sim.venue.submit, sim.venue.order, sim.venue.ws_book.snapshot
            _ioc_fee: Dict[str, D] = {}

            def _scripted():
                return dict(path(sim.clock() - t0))

            def ioc_snapshot(slug):
                snap_, bk_ = _snap(slug), _scripted()
                if isinstance(snap_, dict):
                    for k_ in ("bid_shares", "ask_shares"):
                        if bk_.get(k_) is not None:
                            snap_[k_] = str(bk_[k_])
                return snap_

            def ioc_submit(intent):
                ack_ = _sub(intent)
                if intent.get("post_only") is False and intent.get("action", "BUY") == "BUY":
                    oid_, bk_ = str(ack_.get("order_id")), _scripted()
                    up_ = intent["side"] == UP
                    ask_ = D(str(bk_["ask"])) if up_ else D("1") - D(str(bk_["bid"]))
                    shown_ = bk_.get("ask_shares" if up_ else "bid_shares")
                    shown_ = SIM_DISPLAYED_SIZE if shown_ is None else D(str(shown_))
                    #: the book the order MEETS: the scripted book at decision time + the stated latency
                    arr_ = dict(path(sim.clock() - t0 + ioc_arrival_latency_s))
                    arr_ask_ = D(str(arr_["ask"])) if up_ else D("1") - D(str(arr_["bid"]))
                    arr_shown_ = arr_.get("ask_shares" if up_ else "bid_shares")
                    arr_shown_ = SIM_DISPLAYED_SIZE if arr_shown_ is None else D(str(arr_shown_))
                    met_ = arr_shown_ if bk_.get("sim_ioc_depth") is None else min(
                        arr_shown_, D(str(bk_["sim_ioc_depth"])))
                    venue_ask_ = arr_ask_ + D("0.01") * int(bk_.get("sim_ioc_adverse_ticks") or 0)
                    lim_, q_ = D(str(intent["price"])), D(str(intent["qty"]))
                    m_ = simulated_ioc_match(lim_, q_, [(venue_ask_, met_)], bk_.get(_VCI.BOOK_FEE))
                    if m_["filled_qty"] > 0:
                        sim.venue.fill(oid_, m_["filled_qty"])
                    if m_["filled_qty"] < q_:
                        sim.venue.retired.add(oid_)             # immediate-or-cancel: nothing rests
                    _ioc_fee[oid_] = m_["fee"]
                    inv_ = sim.ex.inventory(F.M0)
                    ioc_audit.append({
                        "simulated": True, "model": IOC_FILL_MODEL, "t": round(sim.clock() - t0, 2),
                        "side": intent["side"], "limit": str(lim_), "qty": str(q_),
                        "book_up": {"bid": str(bk_["bid"]), "ask": str(bk_["ask"])},
                        "displayed_ask": str(ask_), "displayed_size": str(shown_),
                        "arrival_latency_s": ioc_arrival_latency_s,
                        "filled_by_construction": ioc_arrival_latency_s == 0 and not bk_.get(
                            "sim_ioc_adverse_ticks") and bk_.get("sim_ioc_depth") is None,
                        "book_up_at_arrival": {"bid": str(arr_["bid"]), "ask": str(arr_["ask"])},
                        "venue_ask": str(venue_ask_), "venue_size": str(met_),
                        "filled_qty": str(m_["filled_qty"]), "fee": str(m_["fee"]),
                        "fee_rule": "VENUE_STATED_NEAREST_CENT_HALF_EVEN",
                        "fee_formula_round_up": str(m_["fee_formula_round_up"]),
                        "fee_exact": str(m_["fee_exact"]), "fee_coefficient": str(bk_.get(_VCI.BOOK_FEE)),
                        "fills": [[str(p_), str(z_)] for p_, z_ in m_["fills"]],
                        "inv_before": {s_: {"qty": str(inv_[s_]["qty"]), "cost": str(inv_[s_]["cost"])}
                                       for s_ in (UP, DOWN)}})
                return ack_

            def ioc_order(oid):
                row_ = _ord(oid)
                if oid in _ioc_fee:
                    row_["commissionNotionalTotalCollected"] = {"value": str(_ioc_fee[oid])}
                return row_
            sim.venue.submit, sim.venue.order = ioc_submit, ioc_order
            sim.venue.ws_book.snapshot = ioc_snapshot

        recov: List[str] = []

        def step(**k):
            rep = real_step(**k)
            fb = ((rep.get("maker_hybrid") or {}).get("fallback") or {}) if isinstance(rep, Mapping) else {}
            oc = str(fb.get("outcome") or "")
            if oc.startswith(("NO_CROSS", "REFUSED")) or (fb.get("plan") or {}).get("risk"):
                recov.append("%s%s" % (oc, (":" + str((fb.get("plan") or {}).get("risk")))
                                        if (fb.get("plan") or {}).get("risk") else ""))
            for r in rep.get("refused") or []:
                refusals.append({"t": float(k.get("t_in_window_s") or 0),
                                 "reason": (r.get("reason") if isinstance(r, Mapping) else str(r)),
                                 "detail": (r.get("detail") if isinstance(r, Mapping) else None)})
            #: complements that filled (the light side bought while both held)
            for c, row in sim.ex._ledger["orders"].items():                    # noqa: SLF001
                if c in rows_comp or D(str(row.get("filled_qty") or 0)) <= 0:
                    continue
                s_ = next((x for x in sends if x.get("cid") == c and x["side"] == row.get("side")
                           and x["price"] == D(str(row.get("price")))), None)
                if s_ is not None:
                    ib = s_["inv_before"]
                    o_ = DOWN if s_["side"] == UP else UP
                    if ib[UP]["qty"] > 0 and ib[DOWN]["qty"] > 0 and ib[s_["side"]]["qty"] < ib[o_]["qty"]:
                        rows_comp.add(c)
            return rep
        sim.ex.step = step
        if prepare is not None:
            prepare(sim)
        start = None
        try:
            sim.session.run()
        except Exception as exc:                               # noqa: BLE001
            out["error"] = "%s: %s" % (type(exc).__name__, str(exc)[:200])
        events = list(sim.session.events)
        for e in sim.session.events:
            if e.get("kind") == "L5_BTC5M_START":
                start = e
                break
        precheck = []
        for st in sim.steps():
            wd = st.get("winwin_dyn") or {}
            ops = wd.get("open_pair_or_skip")
            if ops and ops.get("precheck"):
                precheck.append(ops["precheck"])
        inv = sim.ex.inventory(F.M0)
        out["reconcile"] = _reconcile(sim.ex, F.M0)
        if inspect is not None:
            inspect(sim, out)
    q0 = D(env.get("L5_BTC5M_OPEN_QTY") or "1")
    got = _classify(sends, q0)
    out["recovery_check"] = recovery_check(got, sim.ex._ledger["orders"], F.M0,
                                            out["reconcile"])
    if "a_open" in got and not _two_opening_legs(sends):
        got.pop("a_open")
    from collections import Counter
    out.update(
        preflight=None if start is None else start.get("preflight"),
        preflight_failed=None if start is None else start.get("preflight_failed"),
        transport_armed=None if start is None else start.get("transport_armed"),
        arm_error=None if start is None else start.get("arm_error"),
        sent=len(sends), maker_only=all(s["post_only"] is True for s in sends
                                        if s["reason"] == WW.REASON),
        reasons=dict(Counter(s["reason"] for s in sends)),
        capabilities={c: len(got.get(c) or []) for c in CAPS + ("b0_maker_reprice_of_stranded_leg",
                                                               "e2_pivot_after_second_reversal")},
        blocked=dict(Counter(str(e.get("reason")) for e in events if e.get("kind") == "L5_BTC5M_BLOCKED")),
        recovery_outcomes=dict(Counter(recov).most_common(6)),
        peak_reserved_gross_usd=str(peaks["gross_usd"]),
        peak_worst_case_loss_usd=str(peaks["worst_loss_usd"]),
        refusals=dict(Counter(str(r["reason"]) for r in refusals).most_common(8)),
        first_reservation_refusal=next(({"t": r["t"], "reason": r["reason"], "detail": r["detail"]}
                                        for r in refusals if "RESERVATION" in str(r["reason"])), None),
        final_inventory={s: {"qty": str(inv[s]["qty"]), "cost": str(inv[s]["cost"])} for s in (UP, DOWN)},
        ioc_fill_model=ioc_fill_model, ioc_audit=ioc_audit, ioc_arrival_latency_s=ioc_arrival_latency_s,
        orders=[{"t": s["t"], "side": s["side"], "price": str(s["price"]), "qty": str(s["qty"]),
                 "reason": s["reason"], "post_only": s["post_only"],
                 "inv_before": {k: str(v["qty"]) for k, v in s["inv_before"].items()}} for s in sends])
    return out


def inject_position(up: tuple, down: tuple) -> Callable[[Any], None]:
    """A `prepare` hook: the window starts holding `up` = (qty, cost) and `down` = (qty, cost) as two FILLED
    maker orders of this lane, known to the simulated venue (so reconciliation confirms them)."""
    def prep(sim):
        from tests import test_l5_btc5m_winwin_live_fix2 as F
        L, m, v = sim.ex._ledger, F.M0, sim.venue                                 # noqa: SLF001
        for c, sd, (q, cost) in (("inj-up", UP, up), ("inj-dn", DOWN, down)):
            q, cost = D(str(q)), D(str(cost))
            px = str((cost / q).quantize(D("0.0001")))
            L["orders"][c] = {"client_order_id": c, "market": m, "side": sd, "price": px, "qty": str(q),
                              "venue_order_id": "inj" + c, "state": "FILLED", "filled_qty": str(q),
                              "filled_cost": str(cost), "created_at": F.T0.isoformat(), "reason": "WINWIN_SEED",
                              "slot": 0, "klass": "OPEN", "strategy": "ACCUMULATE", "post_only": True,
                              "mode": "MAKER", "venue_fees": "0", "venue_fees_terminal": "0"}
            v.by_oid["inj" + c] = {"client_order_id": c, "market": m, "side": sd, "price": px, "qty": str(q),
                                   "mode": "MAKER", "post_only": True, "action": "BUY", "reason": "WINWIN_SEED"}
            v.cum["inj" + c] = str(q)
            v.full.add("inj" + c)
        L.setdefault("inventory", {})[m] = {UP: {"qty": str(D(str(up[0]))), "cost": str(D(str(up[1])))},
                                            DOWN: {"qty": str(D(str(down[0]))), "cost": str(D(str(down[1])))}}
    return prep


def _reconcile(ex: Any, market: str) -> Dict[str, Any]:
    """Final position from the durable order rows (filled cost + booked fee) against the ledger inventory, and
    both settlement outcomes of the whole position (fees included)."""
    from src import l5_btc5m_execution as X
    coef = X.taker_fee_coef_floor() or D("0.11")
    q = {UP: D("0"), DOWN: D("0")}
    c = {UP: D("0"), DOWN: D("0")}
    fees = D("0")
    for r in ex._ledger["orders"].values():                                     # noqa: SLF001
        if r.get("market") != market or r.get("side") not in (UP, DOWN):
            continue
        fq = D(str(r.get("filled_qty") or 0))
        if fq <= 0:
            continue
        fe = X.booked_order_fee(r, fq, coef)
        q[r["side"]] += fq
        c[r["side"]] += D(str(r.get("filled_cost") or 0)) + fe
        fees += fe
    inv = ex.inventory(market)
    tot = c[UP] + c[DOWN]
    return {"rows_qty": {k: str(v) for k, v in q.items()}, "rows_cost_incl_fees": {k: str(v) for k, v in c.items()},
            "fees_usd": str(fees),
            "ledger_qty": {k: str(inv[k]["qty"]) for k in (UP, DOWN)},
            "ledger_cost": {k: str(inv[k]["cost"]) for k in (UP, DOWN)},
            "qty_match": all(q[k] == D(str(inv[k]["qty"])) for k in (UP, DOWN)),
            "payoff_if_up_usd": str(q[UP] - tot), "payoff_if_down_usd": str(q[DOWN] - tot)}


class _P(str):
    """A str path with the `/` operator (what the test doubles expect of pytest's tmp_path)."""

    def __truediv__(self, other):
        return _P(os.path.join(self, str(other)))

    def mkdir(self, *a, **k):
        os.makedirs(self, exist_ok=True)


def simulate_admission(env: Mapping[str, str], scenarios: Optional[Mapping[str, List[tuple]]] = None, *,
                       conservative_headroom: Any = "0.7604", venue_headroom: Any = "20.7",
                       workdir: Optional[str] = None, ioc_fill_model: Optional[str] = None,
                       ioc_arrival_latency_s: Any = 0) -> Dict[str, Any]:
    """Report: per scenario the run summary; per capability PASS/FAIL (admitted in EVERY scenario
    REQUIRED_IN names for it; the opening in every scenario); any shared-reservation refusal of the strategy's
    own orders (step refusals or a recovery blocked on reservation room); preflight / errors; post-only seed
    orders; and the invariant campaign loss cap <= conservative headroom. ok only when nothing failed."""
    scenarios = dict(scenarios or SCENARIOS)
    cons, ven = D(str(conservative_headroom)), D(str(venue_headroom))
    runs = {}
    with contextlib.ExitStack() as stack:
        base = workdir or stack.enter_context(tempfile.TemporaryDirectory(prefix="l5adm-"))
        for name, pts in scenarios.items():
            wd = os.path.join(base, name)
            os.makedirs(wd, exist_ok=True)
            runs[name] = run_scenario(env, name, pts, conservative=cons, venue=ven, workdir=wd,
                                      ioc_fill_model=ioc_fill_model,
                                      ioc_arrival_latency_s=ioc_arrival_latency_s)
    caps = {}
    for c in CAPS:
        where = [n for n in REQUIRED_IN.get(c, ()) if n in runs] or list(runs)
        caps[c] = "PASS" if all(runs[n]["capabilities"].get(c) for n in where) else "FAIL"
    #: a configuration that admits a capability somewhere but refuses the strategy's own orders on the shared
    #: reservation elsewhere is the incompatibility this check exists for (2026-12-18): reported and failed
    resv = {n: {k: v for k, v in r["refusals"].items() if "RESERVATION" in k} for n, r in runs.items()}
    resv.update({n: dict(resv.get(n) or {}, **{"recovery:" + k: v for k, v in r["recovery_outcomes"].items()
                                              if "RESERVATION" in k}) for n, r in runs.items()})
    resv = {n: v for n, v in resv.items() if v}
    cap = campaign_cap(env)
    inv_ok = cap is not None and cap <= cons
    failures = [c for c, v in caps.items() if v != "PASS"]
    if resv:
        failures.append("SHARED_RESERVATION_REFUSALS")
    if not inv_ok:
        failures.append("CAMPAIGN_CAP_EXCEEDS_CONSERVATIVE_HEADROOM" if cap is not None
                        else "CAMPAIGN_CAP_UNREADABLE")
    for n, r in runs.items():
        if r.get("error") or r.get("preflight") != "PASSED":
            failures.append("RUN_FAILED:%s:%s" % (n, r.get("error") or r.get("preflight_failed")))
    if not all(r.get("maker_only", True) for r in runs.values()):
        failures.append("SEED_ORDER_NOT_POST_ONLY")
    return {"ioc_fill_model": ioc_fill_model or IOC_FILL_LEGACY,
            "ioc_arrival_latency_s": float(ioc_arrival_latency_s),
            "open_qty": env.get("L5_BTC5M_OPEN_QTY"), "campaign_cap_usd": None if cap is None else str(cap),
            "conservative_headroom_usd": str(cons), "venue_headroom_usd": str(ven),
            "capabilities": caps, "reservation_refusals": resv, "runs": runs, "failures": failures, "ok": not failures}


IOC_LATENCY_SWEEP_S = (0, 0.5, 1, 2, 3)


def ioc_latency_sweep(env: Mapping[str, str], scenarios: Optional[Mapping[str, Any]] = None, *,
                      latencies=IOC_LATENCY_SWEEP_S, conservative_headroom: Any = "1.00",
                      venue_headroom: Any = "20.7", workdir: Optional[str] = None) -> Dict[str, Any]:
    """SIMULATED (IOC_FILL_MODEL). Per arrival latency and scenario: the crossing order sent, the ask it met,
    what filled, both fee columns, the final position and both settlement outcomes, and the grader's own
    `recovery_check`. `filled_of_sent` per latency counts FULL fills among the scenarios that sent one."""
    scenarios = dict(scenarios or SCENARIOS)
    cons, ven = D(str(conservative_headroom)), D(str(venue_headroom))
    out: Dict[str, Any] = {"model": IOC_FILL_MODEL, "simulated": True, "latencies_s": [float(x) for x in latencies],
                           "rows": [], "filled_of_sent": {}}
    with contextlib.ExitStack() as stack:
        base = workdir or stack.enter_context(tempfile.TemporaryDirectory(prefix="l5lat-"))
        for lat in latencies:
            full = sent = 0
            for name, pts in scenarios.items():
                wd = os.path.join(base, "lat%s" % lat, name)
                os.makedirs(wd, exist_ok=True)
                r = run_scenario(env, name, pts, conservative=cons, venue=ven, workdir=wd,
                                 ioc_fill_model=IOC_FILL_MODEL, ioc_arrival_latency_s=lat)
                rec = r.get("reconcile") or {}
                for a in r.get("ioc_audit") or [{}]:
                    row = {"latency_s": float(lat), "scenario": name, "error": r.get("error"), "sent": r.get("sent"),
                           "ioc_sent": bool(a), "t": a.get("t"), "side": a.get("side"), "limit": a.get("limit"),
                           "qty": a.get("qty"), "ask_at_decision": a.get("displayed_ask"),
                           "ask_at_arrival": a.get("venue_ask"), "filled_qty": a.get("filled_qty"),
                           "fee_venue_stated": a.get("fee"), "fee_formula_round_up": a.get("fee_formula_round_up"),
                           "final_qty": rec.get("rows_qty"), "payoff_if_up_usd": rec.get("payoff_if_up_usd"),
                           "payoff_if_down_usd": rec.get("payoff_if_down_usd"),
                           "matched_full_fill": (r.get("recovery_check") or {}).get("matched_full_fill"),
                           "recovery_ok": (r.get("recovery_check") or {}).get("ok")}
                    if a:
                        sent += 1
                        full += 1 if D(a["filled_qty"]) == D(a["qty"]) else 0
                        d_ = D(a["fee_formula_round_up"]) - D(a["fee"])
                        for k in ("payoff_if_up_usd", "payoff_if_down_usd"):
                            row[k + "_fee_round_up"] = (None if rec.get(k) is None else str(D(rec[k]) - d_))
                    out["rows"].append(row)
            out["filled_of_sent"][str(float(lat))] = "%d/%d" % (full, sent)
    return out
