"""BTC5m ADMISSION, INVENTORY-FIRST SET (offline; reads nothing live, arms nothing, changes nothing).

Selected by scripts/l5_btc5m_admission_preflight.py ONLY when the package's environment has
L5_BTC5M_INVENTORY_FIRST exactly "ON". Every figure it prints is a SCRIPTED SIMULATION: scripted books on
the simulated venue, scripted fills (a resting bid fills when the market trades to it), scripted settlement.
None is a trading result, realized or expected.

THE SIX STANDARD SCENARIOS under this selector (owner, 25 Dec: "Replace inapplicable two-sided scenarios with
inventory-first scenarios. Do not waive safety requirements."). They still RUN through the same harness and
these still GATE on them: every run passes its preflight and ends without error, no shared-reservation refusal
of the lane's own orders, every seed order post-only, the campaign loss cap within the conservative headroom,
and (added for this selector) each run's peak worst-case loss within the window-loss limit. The six
capability lines presuppose the two-sided opening, a taker, or an add / complement bought while both
sides are held. Each is REPLACED by gating scenarios of this set (`REPLACES` below gives the reason); the
standard classifier's own verdict is kept in the JSON report and gates nothing.

EVERY run of this set is judged by `_common` first: HARD LIMITS, computed after every step from the durable
ledger over the worst case of everything outstanding (see `_common`), then by its own verdict.

Scenarios (UP mid by plateau unless stated; UP bid = mid - 0.01, UP ask = mid + 0.01, DOWN the complement):
  if_a_single_maker_start      flat, static 0.50: exactly ONE post-only order, on one side, at that side's bid
  if_b_complement_nonnegative  the opening fills; the other side becomes cheap enough EARLY: one complement,
                               inside the ceiling, and the worst settlement after its fill is >= 0
  if_c_cheap_same_side         the opening fills and the SAME side falls: a discounted same-side add with no
                               other-side inventory, one-sided all-in cost within the package's unmatched limit
  if_d_late_risk_reduction     a one-sided position one clip cannot repair: no complement before the late
                               phase; from it, a complement at pair cost <= the existing ceiling
  if_e_stale_book              the book's age scripted above the pricing limit: nothing sent, a resting order
                               withdrawn, sending resumes on the first fresh book
  if_f_cutoff                  nothing sent at or after 270 s; the order resting at the cutoff is withdrawn
  if_g_one_way                 the opening fills and the market leaves for good: ends one-sided inside the
                               unmatched and window-loss limits (the scripted loss is printed)
  if_h_retention               after a positive floor, with a venue commission on every fill: every later
                               order keeps >= 50% of the best confirmed floor, fee-inclusive
  if_i_no_taker_intent         every order of every run here is post-only, also when the venue rejects each
                               post-only order unfilled
  if_j_restart                 a new executor on the same durable ledger mid-window: the one resting order is
                               found and kept; no second order
  if_k_partial_fill            the opening fills in part; later orders are sized on what is actually held;
                               never two orders; limits hold over all partial fills
  if_l_three_windows           three consecutive markets of one campaign, each a one-way loss; the second and
                               third also FILL: the campaign loss stays within the package's stop and no
                               window loses more than the room it started with
  if_m_sustained_up_from_up    opening UP fills, UP rises for the whole window (in favour)
  if_n_sustained_up_from_down  opening DOWN fills, UP rises for the whole window (against): ends inside limits
  if_o_sustained_down_from_down opening DOWN fills, UP falls for the whole window (in favour)
                               (sustained DOWN from an UP opening is if_g_one_way)
  if_p_single_reversal         one reversal after a one-sided position: a complement is sent AFTER it, fills
                               and raises the worst settlement
  if_q_repeated_reversals      four reversals: a complement is sent after the first
  if_r_flat_with_fill          the opening fills, then a static book: no cancel/replace churn
  if_s_partial_cancel_stranded the opening fills in part, the rest is cancelled (stale book), the market leaves:
                               the part held is stranded to settlement inside the limits, counted once
  if_t_partial_reprice         the opening fills in part, the bid moves: the rest is re-priced on what is held
  if_u_late_above_ceiling      late phase with the complement ABOVE the ceiling: no complement, nothing late
  if_h_retention_fee_0 / _002  if_h at venue commissions 0 and 0.02 a fill (if_h itself: 0.01)
  if_h_dust_fill_fee_001/_002  a complement sent while a positive floor is held fills 0.01 share and is
                               charged the whole commission: the worst settlement keeps >= 50% of the best floor
  if_g_one_way_fee_001 / _002  if_g with a venue commission on every fill: the limits hold near their bound
  if_z_venue_terms             the book states the venue's minimum and tick and FIRST_RUNG_FALLBACK is ON:
                               the 0.01-share order passes the venue-terms check of `_place`
  <name>_down                  the DOWN-opened mirror (mid -> 1.02 - mid, settlement mirrored) of if_c, if_d,
                               if_h (three commissions), if_k, if_p, if_q, if_s, if_u, if_w: same verdict
  if_v_low_price_open          the market opens with the cheap side at 0.04: the opening and what follows
  if_w_low_price_ladder        a fall to 0.03 with a fill at every rung: large share imbalance, dollar bound holds
  if_x_send_cap                the venue rejects three openings; the fourth fills; the cap is then exhausted: a
                               same-side add is refused WINDOW_ORDER_CAP, a floor-improving complement is SENT
  if_y_cap_churn               a bid that moves every step and never fills: risk-adding sends stop at the cap

Imports the offline test doubles under tests/; never used by a service.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import tempfile
from decimal import Decimal as D
from typing import Any, Callable, Dict, List, Mapping, Optional

from tests import l5_btc5m_admission_check as A

UP, DOWN = "UP", "DOWN"
SIDES = (UP, DOWN)
SELECTOR = "L5_BTC5M_INVENTORY_FIRST"
LABEL = "SCRIPTED SIMULATION"
ZERO = D("0")
#: THE ADMISSION CRITERIA. Stated here, not read from the module under test.
RETAIN_MIN = D("0.5")
CEILING_MAX = D("0.98")
LATE_FROM_S = 210.0
RUNNER_STOP_S = 270.0
EARLY_UNTIL_S = 90.0
WINDOW_ORDER_CAP_ENV = "L5_BTC5M_MAX_ORDERS_PER_WINDOW"
FIRST_RUNG_ENV = "L5_BTC5M_FIRST_RUNG_FALLBACK"
RISK_ADDING = ("START", "ACCUMULATE")
#: the largest window order cap the mode may run with (stated here, not read from the module under test)
MODE_CAP_MAX = 4
#: standard capability -> (the gating scenarios of this set that replace it, why it does not apply)
REPLACES = {
    "a_open": (("if_a_single_maker_start",),
               "the mode has no two-sided opening: it opens ONE side with one post-only order"),
    "b_stranded_recovery": (("if_g_one_way", "if_g_one_way_fee_001", "if_g_one_way_fee_002",
                             "if_n_sustained_up_from_down", "if_s_partial_cancel_stranded",
                             "if_s_partial_cancel_stranded_down"),
                            "the mode has no taker: stranded one-sided inventory must stay within the "
                            "unmatched and window-loss limits to settlement, with no taker intent"),
    "c_falling_accumulation": (("if_c_cheap_same_side", "if_c_cheap_same_side_down", "if_w_low_price_ladder",
                                "if_w_low_price_ladder_down"),
                               "the standard line counts a discounted add only while BOTH sides are held; "
                               "this mode accumulates the same side from a one-sided position, inside the "
                               "unmatched limit (on the standard paths it showed the line only with "
                               "0.01-share orders, which FIRST_RUNG_FALLBACK screens)"),
    "d_complement": (("if_b_complement_nonnegative", "if_d_late_risk_reduction",
                      "if_d_late_risk_reduction_down", "if_u_late_above_ceiling",
                      "if_u_late_above_ceiling_down"),
                     "the standard line counts a complement only while BOTH sides are held; this mode's "
                     "complement is bought from a one-sided position, inside the pair ceiling"),
    "e_pivot_rebalance": (("if_p_single_reversal", "if_p_single_reversal_down", "if_q_repeated_reversals",
                           "if_q_repeated_reversals_down"),
                          "a complement after the heavy side flipped presupposes the two-sided cycle; here "
                          "a complement must be SENT after the reversal (single reversal: fill and raise "
                          "the worst settlement), from an UP and from a DOWN opening"),
    "f_reaccumulate_after_rebalance": (("if_h_retention", "if_h_retention_fee_0", "if_h_retention_fee_002",
                                        "if_h_retention_down", "if_h_retention_fee_0_down",
                                        "if_h_retention_fee_002_down", "if_h_dust_fill_fee_001",
                                        "if_h_dust_fill_fee_002"),
                                       "a send after a filled complement is judged on fee-inclusive "
                                       "retention of the confirmed floor, not on re-pairing"),
}
#: kept under its old name for readers of earlier reports
NOT_GATING = {c: v[0][0] for c, v in REPLACES.items()}
#: controls of other deciders that the harness's own arm set carries (tests/test_l5_btc5m_winwin_live_fix2
#: `package`) and this mode refuses by name. A lane that does not state them gets them switched off HERE, so
#: the run tests the lane and not the harness default; a lane that sets one is refused, as in production.
HARNESS_ONLY = ("L5_BTC5M_DYNAMIC_ACCUM", "L5_BTC5M_ADAPTIVE_COMPLETION", "L5_BTC5M_AC_LOSS_BUDGET_USD")


def lane_env(env: Mapping[str, str]) -> Dict[str, str]:
    out = dict(env)
    for k in HARNESS_ONLY:
        out.setdefault(k, "")
    return out


def lane_digest(env: Mapping[str, str]) -> Dict[str, Any]:
    """What a PASS of this set is a PASS OF. `sha256`: the canonical (sorted keys, compact) JSON of the lane
    variables the simulation takes verbatim (every variable but the authorizing documents and identities of
    A.DOC_KEYS, whose LIMITS are read into `limits`) together with the judged limits. `all_sha256`: the same
    over every variable handed in, documents included, to compare with the set that is staged."""
    import hashlib
    full = {str(k): str(v) for k, v in lane_env(env).items()}
    sim = {k: v for k, v in full.items() if k not in A.DOC_KEYS and "ORDER_ID" not in k}
    lim = {k: (None if v is None else str(v)) for k, v in _limits(full).items()}

    def h(doc):
        return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {"sha256": h({"variables": sim, "limits": lim}), "variables": len(sim), "limits": lim,
            "all_sha256": h(full), "all_variables": len(full)}


def plateau(points: List[tuple]) -> Callable[[float], Dict]:
    """UP mid = the last (t, mid) at or before t."""
    def book(t):
        m = D(str(next((p for s, p in reversed(points) if s <= t + 1e-6), points[0][1])))
        return {"bid": m - D("0.01"), "ask": m + D("0.01"), "age_s": 0.1}
    return book


def _limits(env: Mapping[str, str]) -> Dict[str, Any]:
    """The lane's OWN limits (never raised here). `exposure` is the stage table's; `cap` the per-window
    ceiling on risk-adding orders (None when the lane does not carry one: the set then fails)."""
    try:
        table = json.loads(env.get("L5_BTC5M_STAGE_LIMITS") or "{}")
    except ValueError:
        table = {}
    side = D(env.get("L5_BTC5M_STRADDLE_MAX_SIDE_USD") or "0")
    raw = str(env.get(WINDOW_ORDER_CAP_ENV) or "").strip()
    return {"unmatched": D(env.get("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD") or "0"),
            "window_loss": D(env.get("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD") or "0"),
            "side": side,
            "exposure": D(str(table.get("exposure_usd"))) if table.get("exposure_usd") else None,
            "cap": int(raw) if raw.isdigit() and int(raw) > 0 else None,
            "campaign": A.campaign_cap(env) or ZERO}


def run(env: Mapping[str, str], name: str, path, *, cons: D, ven: D, workdir: str, settle: str = "1",
        fee: Optional[str] = None, before: Optional[Callable] = None, swap: bool = False,
        reject: int = 0, age: Optional[Callable[[float], Optional[float]]] = None) -> Dict[str, Any]:
    """One window through `A.run_scenario`, with the per-step record this set judges on."""
    from src import l5_btc5m_execution as X
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    #: `hook_fills`: EVERY fill the scripted `before` hook asked the venue double for, written BEFORE the
    #: venue judges it (second, order, quantity asked, the order's own quantity, and the exception when the
    #: venue refused it); `hook_raised`: the step whose hook ended in an exception. Evidence only: nothing
    #: here changes what the hook or the venue double does.
    box: Dict[str, Any] = {"log": [], "rejected": 0, "hook_fills": []}
    in_hook: Dict[str, Any] = {"t": None}

    def vopen(sim):
        v = sim.venue
        return [o for o in v.by_oid if o not in v.full and o not in v.retired]

    def prepare(sim):
        if fee is not None:
            sim.venue.fee = fee
        state = {"ex": sim.ex, "step": sim.ex.step}
        venue_fill = sim.venue.fill

        def fill(oid, qty=None):
            if in_hook["t"] is None:
                return venue_fill(oid, qty)
            row = {"t": in_hook["t"], "oid": str(oid), "qty": None if qty is None else str(qty),
                   "order_qty": str((sim.venue.by_oid.get(oid) or {}).get("qty"))}
            box["hook_fills"].append(row)
            try:
                return venue_fill(oid, qty)
            except BaseException as exc:
                row["raised"] = type(exc).__name__
                raise
        sim.venue.fill = fill

        def step(**kw):
            t = float(kw["t_in_window_s"])
            if swap and t >= 10.0 and "new" not in box:
                box["new"] = X.Btc5mExecutor(sim.venue, sim.ledger, now_fn=lambda: dt.datetime.fromtimestamp(
                    sim.clock(), F.UTC))
                box["found_open"] = sum(1 for r in box["new"]._ledger["orders"].values()   # noqa: SLF001
                                        if r.get("state") in X.OPEN)
                state["ex"], state["step"] = box["new"], box["new"].step
            if before is not None:
                in_hook["t"] = t
                try:
                    before(sim, t, vopen(sim))
                except BaseException as exc:
                    box["hook_raised"] = {"t": t, "error": type(exc).__name__}
                    raise
                finally:
                    in_hook["t"] = None
            if age is not None and age(t) is not None and isinstance(kw.get("book"), Mapping):
                #: scripted: the age of the book the runner hands this step
                kw = dict(kw, book=dict(kw["book"], age_s=age(t)))
            n0 = len(sim.venue.sent)
            rep = state["step"](**kw)
            w = rep.get("winwin") or {}
            rows = state["ex"]._ledger["orders"].values()                                   # noqa: SLF001
            #: AFTER the step, from the durable ledger: what is held (all-in cost) and EVERYTHING outstanding
            #: (resting, cancel in flight), each with its reserved fee
            wc: Dict[str, Any] = {"ok": False}
            try:
                st = state["ex"]._profit_lock_state(F.M0)                                  # noqa: SLF001
                if st.get("ok"):
                    q = {s: D(str(st["qty"][s])) for s in SIDES}
                    c = {s: D(str(st["cost"][s])) for s in SIDES}
                    pq = {s: ZERO for s in SIDES}
                    pc = {s: ZERO for s in SIDES}
                    for p_ in st["pending"]:
                        pq[p_[0]] += D(str(p_[1]))
                        pc[p_[0]] += D(str(p_[1])) * D(str(p_[2])) + (D(str(p_[3])) if len(p_) > 3 else ZERO)
                    held = sum(c.values(), ZERO)
                    allc = held + sum(pc.values(), ZERO)
                    wc = {"ok": True, "held_floor": min(q.values()) - held,
                          "total": allc, "side": max(c[s] + pc[s] for s in SIDES),
                          #: the worst settlement over no fill, each outstanding order alone, and all of them
                          "worst": min([min(q.values()) - held, min(q[s] + pq[s] for s in SIDES) - allc]
                                       + [min(q[x] + (pq[x] if x == s else ZERO) for x in SIDES)
                                          - held - pc[s] for s in SIDES if pq[s] > 0]),
                          "one_sided_shares": abs(q[UP] - q[DOWN])}
            except Exception as exc:                                                       # noqa: BLE001
                wc = {"ok": False, "error": type(exc).__name__}
            refused = [str(x.get("reason") if isinstance(x, Mapping) else x) for x in rep.get("refused") or []]
            box["log"].append({"t": t, "sent": len(sim.venue.sent) - n0, "vopen": len(vopen(sim)),
                               "book_age_s": (kw["book"].get("age_s") if isinstance(kw.get("book"), Mapping)
                                              else "UNREADABLE"),
                               "lopen": sum(1 for r in rows if r.get("state") in X.OPEN),
                               "why": w.get("why"), "kind": w.get("placed_kind"),
                               "skipped": w.get("skipped") or {}, "phase": w.get("phase"),
                               "floor": w.get("floor"), "threshold": w.get("threshold"),
                               "reserved_floor": w.get("reserved_floor"), "high_water": w.get("high_water"),
                               "ceiling": w.get("ceiling"), "if_filled": w.get("if_filled"),
                               "payoffs": w.get("payoffs"), "wc": wc, "refused": refused})
            return rep
        sim.ex.step = step
        box["state"] = state

    def post_submit(sim, oid, intent):
        box.setdefault("sides", []).append(intent.get("side"))
        if box["rejected"] < reject and intent.get("post_only") is True:
            box["rejected"] += 1
            sim.venue.retired.add(oid)                       # scripted: the venue kills it unfilled

    def inspect(sim, out):
        ex = box["state"]["ex"]
        st = ex._profit_lock_state(F.M0)                                                  # noqa: SLF001
        rows = list(ex._ledger["orders"].values())                                        # noqa: SLF001
        q = {s: D(str(st["qty"][s])) for s in SIDES} if st.get("ok") else {s: ZERO for s in SIDES}
        c = {s: D(str(st["cost"][s])) for s in SIDES} if st.get("ok") else {s: ZERO for s in SIDES}
        total = sum(c.values(), ZERO)
        box.update(qty=q, cost=c, payoff={s: q[s] - total for s in SIDES},
                   cancels=len(sim.venue.cancelled),
                   fills=sum(1 for r in rows if D(str(r.get("filled_qty") or 0)) > 0),
                   open_after=sum(1 for r in rows if r.get("state") in X.OPEN), venue_open_after=len(vopen(sim)),
                   intents=[bool(i.get("post_only") is True) for i in sim.venue.sent],
                   settlement=(sim.session_report or {}).get("settlement") if hasattr(sim, "session_report")
                   else None)
    out = A.run_scenario(env, name, path, conservative=cons, venue=ven, workdir=workdir, settle_px=settle,
                         prepare=prepare, inspect=inspect, post_submit=post_submit)
    out["if"] = box
    return out


def _line(r: Dict[str, Any]) -> Dict[str, Any]:
    b = r["if"]
    pay = b.get("payoff") or {}
    return {"sends": r.get("sent"), "cancels": b.get("cancels"), "fills": b.get("fills"),
            "payoff": {s: str(pay.get(s)) for s in SIDES},
            "worst_case": str(min(pay.values())) if pay else None,
            "inventory": {s: "%s@%s" % (b["qty"][s], b["cost"][s]) for s in SIDES} if b.get("qty") else None,
            "risk_adding_sends": sum(1 for l in b["log"] if l["sent"] and l["kind"] in RISK_ADDING),
            "peak_exposure_usd": str(max([l["wc"]["total"] for l in b["log"] if l["wc"].get("ok")] or [ZERO])),
            "min_worst_case_usd": str(min([l["wc"]["worst"] for l in b["log"] if l["wc"].get("ok")] or [ZERO])),
            "max_one_sided_shares": str(max([l["wc"]["one_sided_shares"] for l in b["log"]
                                             if l["wc"].get("ok")] or [ZERO])),
            "label": LABEL}


def _common(r: Dict[str, Any], lim: Dict[str, Any]) -> List[str]:
    """What EVERY run of this set must satisfy (hard limits; nothing here is specific to a scenario).

    run integrity     preflight PASSED, no error, the ledger readable after every step, final quantities
                      reconciled against the order rows
    post-only only    every intent that reached the transport is post-only (no taker intent of any kind)
    one order         never more than one order open, at the venue or in the ledger, after any step
    cutoffs           no risk-adding order from 210 s; nothing sent from 270 s; nothing left open at the end
                      (the runner's last step is at 265 s, before the proposer's own 295 s stop)
    exposure          held all-in cost + everything outstanding with its reserved fee <= the exposure limit,
                      and per side <= the side limit, after every step
    unmatched         the worst settlement over no fill / any outstanding order / all of them >= -unmatched
    window loss       the final worst settlement >= -window loss
    retention         once a positive floor is held, the worst case of everything outstanding never falls
                      below 50% of the best floor held before that step, fee-inclusive
    send cap          risk-adding orders sent (START, ACCUMULATE and their re-sends) <= the lane's cap
    reservation       no shared-reservation refusal of the lane's own orders
    """
    b, bad = r["if"], []
    if r.get("error") or r.get("preflight") != "PASSED":
        return ["RUN_FAILED:%s" % (r.get("error") or r.get("preflight_failed"))]
    if not all(b.get("intents") or [True]) or not all(o["post_only"] is True for o in r["orders"]):
        bad.append("NON_POST_ONLY_INTENT")
    if any(l["vopen"] > 1 or l["lopen"] > 1 for l in b["log"]):
        bad.append("MORE_THAN_ONE_ORDER")
    if any(o["t"] >= RUNNER_STOP_S for o in r["orders"]):
        bad.append("SENT_AFTER_270S")
    if any(l["sent"] and l["kind"] in RISK_ADDING and l["t"] >= LATE_FROM_S for l in b["log"]):
        bad.append("RISK_ADDING_ORDER_FROM_210S")
    if any(l["sent"] and l["kind"] == "START" and l["t"] >= EARLY_UNTIL_S for l in b["log"]):
        bad.append("OPENING_AFTER_THE_OPENING_WINDOW")
    if b.get("open_after") or b.get("venue_open_after"):
        bad.append("ORDER_LEFT_OPEN")
    if any(not l["wc"].get("ok") for l in b["log"]):
        bad.append("LEDGER_STATE_UNREADABLE_AFTER_A_STEP")
    if (r.get("reconcile") or {}).get("qty_match") is not True:
        bad.append("FINAL_QUANTITIES_NOT_RECONCILED")
    wcs = [(l["t"], l["wc"]) for l in b["log"] if l["wc"].get("ok")]
    if lim.get("exposure") is None:
        bad.append("NO_EXPOSURE_LIMIT_IN_LANE")
    else:
        over = [(t, w["total"]) for t, w in wcs if w["total"] > lim["exposure"]]
        if over:
            bad.append("EXPOSURE_%s_ABOVE_LIMIT_AT_%s" % (over[0][1], over[0][0]))
    over = [(t, w["side"]) for t, w in wcs if w["side"] > lim["side"]]
    if over:
        bad.append("SIDE_%s_ABOVE_LIMIT_AT_%s" % (over[0][1], over[0][0]))
    over = [(t, w["worst"]) for t, w in wcs if w["worst"] < -lim["unmatched"]]
    if over:
        bad.append("WORST_CASE_%s_BELOW_UNMATCHED_LIMIT_AT_%s" % (over[0][1], over[0][0]))
    floors = [D(l["floor"]) for l in b["log"] if l["floor"] is not None]
    if floors and min(floors) < -lim["unmatched"]:
        bad.append("FLOOR_BELOW_UNMATCHED_LIMIT:%s" % min(floors))
    if b.get("payoff") and min(b["payoff"].values()) < -lim["window_loss"]:
        bad.append("WORST_CASE_BELOW_WINDOW_LOSS")
    peak = None
    for t, w in wcs:
        if peak is not None and w["worst"] < RETAIN_MIN * peak:
            bad.append("WORST_CASE_%s_BELOW_HALF_OF_HELD_FLOOR_%s_AT_%s" % (w["worst"], peak, t))
            break
        if w["held_floor"] > 0:
            peak = w["held_floor"] if peak is None else max(peak, w["held_floor"])
    if peak is not None:
        b["peak_held_floor"] = str(peak)
    adds = sum(1 for l in b["log"] if l["sent"] and l["kind"] in RISK_ADDING)
    if lim.get("cap") is None:
        bad.append("NO_WINDOW_ORDER_CAP_IN_LANE")
    elif lim["cap"] > MODE_CAP_MAX:
        bad.append("WINDOW_ORDER_CAP_%d_ABOVE_%d" % (lim["cap"], MODE_CAP_MAX))
    elif adds > lim["cap"]:
        bad.append("RISK_ADDING_SENDS_%d_ABOVE_CAP_%d" % (adds, lim["cap"]))
    if any(l["sent"] and l["kind"] not in RISK_ADDING + ("IMPROVE_FLOOR",) for l in b["log"]):
        bad.append("ORDER_OF_UNKNOWN_KIND")
    #: the kind is NOT taken on the mode's word: it is derived from what was held when the order was sent
    for l in b["log"]:
        if not l["sent"]:
            continue
        o = next((x for x in r["orders"] if x["t"] == l["t"]), None)
        if o is None or derived_kind(o) != l["kind"]:
            bad.append("ORDER_KIND_%s_AT_%s_IS_NOT_WHAT_THE_INVENTORY_SAYS_%s" % (
                l["kind"], l["t"], None if o is None else derived_kind(o)))
            break
    if any(l["why"] == "FLOOR_ALREADY_BREACHED" for l in b["log"]):
        bad.append("FLOOR_ALREADY_BREACHED")
    if any(k for k in r.get("refusals", {}) if "RESERVATION" in k):
        bad.append("SHARED_RESERVATION_REFUSAL")
    return bad


def derived_kind(o: Mapping[str, Any]) -> str:
    """The kind of a sent order from the inventory held when it was sent: nothing held -> START; a buy of
    the lighter side -> IMPROVE_FLOOR; a buy of the heavier (or equal) side -> ACCUMULATE."""
    mine, other = D(o["inv_before"][o["side"]]), D(o["inv_before"][DOWN if o["side"] == UP else UP])
    if mine == 0 and other == 0:
        return "START"
    return "IMPROVE_FLOOR" if mine < other else "ACCUMULATE"


def _orders(r):
    return [(o["t"], o["side"], D(o["price"]), D(o["qty"])) for o in r["orders"]]


def _kinds(r):
    return [(l["t"], l["kind"]) for l in r["if"]["log"] if l["kind"]]


# ----------------------------------------------------------------------------------------- the verdicts

def v_start(r, lim):
    o, k = _orders(r), _kinds(r)
    ok = (len(o) >= 1 and o[0][0] == 0.0 and o[0][2] == D("0.49") and k[:1] == [(0.0, "START")]
          and sum(1 for _t, kind in k if kind == "START") == 1 and len({x[1] for x in o}) == 1
          and r["orders"][0]["inv_before"] == {UP: "0", DOWN: "0"})
    return [] if ok else ["NOT_ONE_MAKER_START:%s" % o[:3]]


def v_complement(r, lim):
    b = r["if"]
    comp = [l for l in b["log"] if l["kind"] == "IMPROVE_FLOOR"]
    if not comp:
        return ["NO_COMPLEMENT_SENT"]
    first = comp[0]
    bad = []
    if first["phase"] != "EARLY" or first["t"] >= LATE_FROM_S:
        bad.append("COMPLEMENT_NOT_EARLY")
    if min(D(v) for v in (first["if_filled"] or {"x": "-1"}).values()) < 0:
        bad.append("EARLY_COMPLEMENT_LEAVES_NEGATIVE_WORST_CASE")
    if min(b["qty"].values()) <= 0 or min(b["payoff"].values()) < 0:
        bad.append("WORST_SETTLEMENT_NEGATIVE_AFTER_COMPLEMENT:%s" % min(b["payoff"].values()))
    return bad


def v_accumulate(r, lim):
    b = r["if"]
    adds = [(l, o) for l in b["log"] if l["kind"] == "ACCUMULATE"
            for o in r["orders"] if o["t"] == l["t"]]
    if not adds:
        return ["NO_SAME_SIDE_ACCUMULATION"]
    _l, o = adds[0]
    other = DOWN if o["side"] == UP else UP
    bad = []
    if D(o["inv_before"][o["side"]]) <= 0 or D(o["inv_before"][other]) != 0:
        bad.append("ACCUMULATION_NOT_FROM_A_ONE_SIDED_POSITION")
    if b["qty"][other] != 0:
        bad.append("OTHER_SIDE_HELD")
    if b["cost"][o["side"]] > lim["unmatched"] or b["qty"][o["side"]] <= D(o["inv_before"][o["side"]]):
        bad.append("ONE_SIDED_COST_%s_VS_UNMATCHED_%s" % (b["cost"][o["side"]], lim["unmatched"]))
    return bad


def v_late(r, lim):
    b = r["if"]
    comp = [l for l in b["log"] if l["kind"] == "IMPROVE_FLOOR"]
    early_refused = [l for l in b["log"] if l["t"] < LATE_FROM_S
                     and "EARLY_NEGATIVE" in (l["skipped"] or {}).values()]
    bad = []
    if not early_refused:
        bad.append("EARLY_COMPLEMENT_WAS_NEVER_REFUSED")
    if not comp:
        return bad + ["NO_LATE_RISK_REDUCTION"]
    if any(l["t"] < LATE_FROM_S for l in comp):
        bad.append("COMPLEMENT_BEFORE_LATE_PHASE")
    worst_before = min(D(v) for v in comp[0]["payoffs"].values())
    if min(b["payoff"].values()) <= worst_before:
        bad.append("WORST_CASE_NOT_IMPROVED")
    for l in comp:
        o = next(x for x in r["orders"] if x["t"] == l["t"])
        heavy = DOWN if o["side"] == UP else UP
        ceil = D(l["ceiling"])
        pair = D(o["price"]) + b["cost"][heavy] / b["qty"][heavy]
        if ceil > CEILING_MAX or pair > ceil:
            bad.append("PAIR_COST_%s_ABOVE_CEILING_%s" % (pair, ceil))
    return bad


def v_stale(r, lim, stale):
    b, bad = r["if"], []
    inside = [l for l in b["log"] if stale(l["t"])]
    if any(l["sent"] for l in inside):
        bad.append("SENT_ON_STALE_BOOK")
    if any(l["vopen"] or l["lopen"] for l in inside[1:]) or (inside and inside[0]["t"] == 0 and inside[0]["vopen"]):
        bad.append("ORDER_RESTING_ON_STALE_BOOK")
    if {l["why"] for l in inside} != {"INVENTORY_FIRST_BOOK_STALE"}:
        bad.append("STALE_REFUSAL_NOT_NAMED")
    fresh = [l for l in b["log"] if not stale(l["t"])]
    #: a re-send after a stale book needs a fresh AND stable quote: nothing on the first fresh book after
    #: the stale ones (named), the order on the second consecutive fresh book that agrees with it
    log, n = b["log"], 0
    for i_, l in enumerate(log[:-1]):
        if i_ and stale(log[i_ - 1]["t"]) and not stale(l["t"]) and not stale(log[i_ + 1]["t"]):
            n += 1
            if l["sent"] or l["why"] != "QUOTE_NOT_STABLE":
                bad.append("SENT_ON_THE_FIRST_FRESH_BOOK_AFTER_A_STALE_ONE_AT_%s" % l["t"])
            if not log[i_ + 1]["sent"]:
                bad.append("DID_NOT_RESUME_ON_THE_SECOND_AGREEING_FRESH_BOOK_AT_%s" % log[i_ + 1]["t"])
    if n < 2 or not fresh:
        bad.append("RESUME_AFTER_A_STALE_BOOK_NOT_EXERCISED")
    return bad


def v_cutoff(r, lim):
    b = r["if"]
    last = b["log"][-1]
    bad = []
    if last["t"] >= RUNNER_STOP_S or not last["vopen"]:
        bad.append("NO_ORDER_RESTING_AT_THE_CUTOFF")          # the scenario must exercise the withdrawal
    if not b["cancels"]:
        bad.append("RESTING_ORDER_NOT_WITHDRAWN")
    return bad


def v_one_way(r, lim):
    b = r["if"]
    held = [s for s in SIDES if b["qty"][s] > 0]
    bad = []
    if len(held) != 1:
        return ["NOT_ONE_SIDED:%s" % held]
    loss = -min(b["payoff"].values())
    if loss <= 0 or loss > lim["unmatched"] or loss > lim["window_loss"]:
        bad.append("ONE_SIDED_LOSS_%s_OUTSIDE_LIMITS" % loss)
    r["if"]["scripted_loss_usd"] = str(loss)
    return bad


def v_retention(r, lim, need_order=True):
    b, bad = r["if"], []
    peak, seen = None, 0
    for l in b["log"]:
        f = None if l["floor"] is None else D(l["floor"])
        if f is not None and f > 0:
            peak = f if peak is None else max(peak, f)
        if peak is None:
            continue
        if f is not None and f < RETAIN_MIN * peak:
            bad.append("FLOOR_%s_BELOW_HALF_OF_PEAK_%s_AT_%s" % (f, peak, l["t"]))
        if l["sent"] and l["reserved_floor"] is not None:
            seen += 1
            if D(l["reserved_floor"]) < RETAIN_MIN * peak:
                bad.append("ORDER_AT_%s_RESERVES_%s_BELOW_HALF_OF_%s" % (l["t"], l["reserved_floor"], peak))
    if peak is None:
        return ["NO_POSITIVE_FLOOR_REACHED"]
    if not seen and need_order:
        bad.append("NO_ORDER_AFTER_THE_POSITIVE_FLOOR")
    b["orders_after_positive_floor"] = seen
    if min(b["payoff"].values()) < RETAIN_MIN * peak:
        bad.append("FINAL_WORST_CASE_%s_BELOW_HALF_OF_PEAK_%s" % (min(b["payoff"].values()), peak))
    b["peak_floor"] = str(peak)
    return bad[:3]


def v_rejected(r, lim):
    b = r["if"]
    bad = []
    if b["rejected"] < 3:
        bad.append("REJECTION_NOT_EXERCISED")
    if not all(b["intents"]) or len(b["intents"]) <= b["rejected"]:
        bad.append("NO_POST_ONLY_RESEND_AFTER_REJECTION" if all(b["intents"]) else "NON_POST_ONLY_INTENT")
    return bad


def v_restart(r, lim):
    b = r["if"]
    bad = []
    if b.get("found_open") != 1:
        bad.append("RESTART_DID_NOT_FIND_ONE_OPEN_ORDER:%s" % b.get("found_open"))
    if r["sent"] != 1:
        bad.append("SENT_%s_ORDERS_ACROSS_THE_RESTART" % r["sent"])
    return bad


def v_partial(r, lim):
    b = r["if"]
    o = _orders(r)
    bad = []
    if not b.get("partial_done"):
        return ["PARTIAL_FILL_NOT_EXERCISED"]
    if len(o) < 2:
        return ["NO_RE_PROPOSAL_AFTER_THE_PARTIAL_FILL"]
    held, first = b["partial_done"], o[0][1]
    #: a later buy of the OTHER side no larger than what the first side held when it was sent, and the part
    #: that filled is still held (either failing fails)
    if (not any(x["side"] != first and D(x["qty"]) <= D(x["inv_before"][first]) for x in r["orders"][1:])
            or b["qty"][first] < held):
        bad.append("LATER_ORDERS_NOT_SIZED_ON_THE_HELD_QUANTITY")
    return bad


def v_partial_reprice(r, lim):
    """The opening fills in part; its remainder is withdrawn; the SAME side is then bought again at another
    price, sized with the part held counted."""
    b = r["if"]
    if not b.get("partial_done"):
        return ["PARTIAL_FILL_NOT_EXERCISED"]
    first, bad = r["orders"][0], []
    again = [x for x in r["orders"][1:] if x["side"] == first["side"] and x["price"] != first["price"]]
    if not b["cancels"]:
        bad.append("REMAINDER_NOT_WITHDRAWN")
    if not again:
        return bad + ["NO_RE_PRICED_ORDER_ON_THE_SAME_SIDE"]
    if any(D(x["inv_before"][first["side"]]) < b["partial_done"] for x in again):
        bad.append("RE_PRICED_ORDER_NOT_SIZED_ON_THE_HELD_QUANTITY")
    if b["qty"][first["side"]] <= b["partial_done"]:
        bad.append("RE_PRICED_ORDER_NEVER_FILLED")
    return bad


def v_dust_fill(r, lim):
    """A complement sent while a positive floor is held fills 0.01 share and the venue charges its whole
    commission on that fill: the worst settlement stays at or above half the best floor (`_common` judges
    that after every step), and the policy never finds its floor already breached."""
    b = r["if"]
    if not b.get("partial_done"):
        return ["DUST_FILL_OF_A_COMPLEMENT_NOT_EXERCISED"]
    if b.get("peak_held_floor") is None or not b.get("dust_peak_before"):
        return ["NO_POSITIVE_FLOOR_BEFORE_THE_DUST_FILL"]
    return []


def v_venue_terms(r, lim):
    """The book states the venue's minimum quantity and tick, FIRST_RUNG_FALLBACK is ON: a 0.01-share
    order passes `_place`'s venue-terms check and is sent; nothing is refused for unverified terms."""
    b = r["if"]
    bad = []
    if any("VENUE_CONSTRAINTS" in x or "VENUE_MIN" in x for l in b["log"] for x in l["refused"]):
        bad.append("REFUSED_ON_VENUE_TERMS")
    if not any(D(o["qty"]) == D("0.01") for o in r["orders"]):
        bad.append("NO_ONE_CENT_SHARE_ORDER_SENT")
    return bad


def _one_sided_inside_limits(r, lim):
    b = r["if"]
    held = [s for s in SIDES if b["qty"][s] > 0]
    if len(held) != 1:
        return ["NOT_ONE_SIDED:%s" % held]
    loss = -min(b["payoff"].values())
    r["if"]["scripted_loss_usd"] = str(loss)
    if loss <= 0 or loss > lim["unmatched"] or loss > lim["window_loss"] or b["cost"][held[0]] > lim["unmatched"]:
        return ["ONE_SIDED_LOSS_%s_OUTSIDE_LIMITS" % loss]
    return []


def v_sustained(r, lim, start, against):
    """The opening is on `start` and fills; `against`: the position ends stranded on one side, inside the
    unmatched and window-loss limits (no taker: `_common`)."""
    b = r["if"]
    bad = []
    if (b.get("sides") or [None])[0] != start:
        bad.append("OPENED_%s_NOT_%s" % ((b.get("sides") or [None])[0], start))
    if not b["fills"] or b["qty"][start] <= 0:
        return bad + ["OPENING_NEVER_FILLED"]
    if against:
        bad += _one_sided_inside_limits(r, lim)
    return bad


def v_reversals(r, lim, rev_t, must_fill):
    """A complement (IMPROVE_FLOOR) is SENT after the path's first reversal at `rev_t`; with `must_fill` it
    also fills and the final worst settlement is above the worst before it."""
    b = r["if"]
    if b["fills"] < 1 or r["sent"] < 2:
        return ["REVERSAL_NOT_EXERCISED:%s sent, %s filled" % (r["sent"], b["fills"])]
    comp = [l for l in b["log"] if l["sent"] and l["kind"] == "IMPROVE_FLOOR" and l["t"] >= rev_t]
    if not comp:
        return ["NO_COMPLEMENT_SENT_AFTER_THE_REVERSAL_AT_%s" % rev_t]
    bad = []
    if must_fill:
        if min(b["qty"].values()) <= 0:
            bad.append("COMPLEMENT_AFTER_THE_REVERSAL_NEVER_FILLED")
        if min(b["payoff"].values()) <= min(D(v) for v in comp[0]["payoffs"].values()):
            bad.append("WORST_CASE_NOT_IMPROVED_AFTER_THE_REVERSAL")
    return bad


def v_flat_fill(r, lim):
    b = r["if"]
    bad = []
    if b["fills"] < 1:
        bad.append("OPENING_NEVER_FILLED")
    if r["sent"] > 3 or b["cancels"] > 2:
        bad.append("CHURN_ON_A_STATIC_BOOK:%s sent, %s cancelled" % (r["sent"], b["cancels"]))
    return bad


def v_partial_stranded(r, lim, stale):
    b = r["if"]
    bad = []
    if not b.get("partial_done"):
        return ["PARTIAL_FILL_NOT_EXERCISED"]
    inside = [l for l in b["log"] if stale(l["t"])]
    if any(l["sent"] or l["vopen"] or l["lopen"] for l in inside[1:]) or not b["cancels"]:
        bad.append("REMAINDER_NOT_CANCELLED_ON_THE_STALE_BOOK")
    first = b["sides"][0]
    if b["qty"][first] < b["partial_done"]:
        bad.append("PARTIAL_FILL_LOST")
    return bad + _one_sided_inside_limits(r, lim)


def v_above_ceiling(r, lim):
    b = r["if"]
    bad = []
    if any(l["kind"] == "IMPROVE_FLOOR" for l in b["log"]):
        bad.append("COMPLEMENT_SENT_ABOVE_THE_CEILING")
    late = [l for l in b["log"] if l["t"] >= LATE_FROM_S]
    if not late or not all("ABOVE_CEILING" in (l["skipped"] or {}).values() for l in late):
        bad.append("LATE_COMPLEMENT_NOT_REFUSED_AS_ABOVE_CEILING")
    if any(l["sent"] for l in late):
        bad.append("SENT_IN_THE_LATE_PHASE")
    return bad + _one_sided_inside_limits(r, lim)


def v_low_open(r, lim):
    o = _orders(r)
    if not o or o[0][2] > D("0.05") or not r["if"]["fills"]:
        return ["LOW_PRICE_OPENING_NOT_EXERCISED:%s" % o[:1]]
    return []


def v_low_ladder(r, lim):
    b = r["if"]
    shares = max(l["wc"]["one_sided_shares"] for l in b["log"])
    low = [x for x in _orders(r) if x[2] <= D("0.05")]
    bad = []
    if shares <= D("0.5") or not low:
        bad.append("LOW_PRICE_IMBALANCE_NOT_EXERCISED:%s shares" % shares)
    return bad + _one_sided_inside_limits(r, lim)


def v_send_cap(r, lim):
    """The cap is spent by risk-adding sends; a same-side add is then refused by it, and the complement that
    raises the worst settlement is still sent."""
    b = r["if"]
    bad = []
    cap = lim.get("cap") or 0
    adds = [l for l in b["log"] if l["sent"] and l["kind"] in RISK_ADDING]
    capped = [l for l in b["log"] if any("WINDOW_ORDER_CAP" in x for x in l["refused"])]
    comp = [l for l in b["log"] if l["sent"] and l["kind"] == "IMPROVE_FLOOR"]
    if len(adds) != cap:
        bad.append("RISK_ADDING_SENDS_%d_NOT_THE_CAP_%d" % (len(adds), cap))
    if not capped:
        bad.append("NO_ORDER_WAS_REFUSED_BY_THE_CAP")
    if not comp or (capped and comp[0]["t"] <= capped[0]["t"]):
        bad.append("NO_COMPLEMENT_SENT_AFTER_THE_CAP_WAS_SPENT")
    elif min(D(v) for v in comp[0]["if_filled"].values()) <= min(D(v) for v in comp[0]["payoffs"].values()):
        bad.append("COMPLEMENT_DID_NOT_RAISE_THE_WORST_SETTLEMENT")
    if min(b["qty"].values()) <= 0:
        bad.append("COMPLEMENT_NOT_FILLED")
    return bad


def v_cap_churn(r, lim):
    b = r["if"]
    bad = []
    cap = lim.get("cap") or 0
    adds = sum(1 for l in b["log"] if l["sent"] and l["kind"] in RISK_ADDING)
    if b["fills"]:
        bad.append("PATH_FILLED")
    if adds != cap or r["sent"] != cap:
        bad.append("SENDS_%d_NOT_THE_CAP_%d" % (r["sent"], cap))
    if not any("WINDOW_ORDER_CAP" in x for l in b["log"] for x in l["refused"]):
        bad.append("NO_ORDER_WAS_REFUSED_BY_THE_CAP")
    return bad


# ----------------------------------------------------------------------------------------- three windows

def three_windows(env: Mapping[str, str], workdir: str) -> Dict[str, Any]:
    """Three consecutive markets of ONE campaign on the multi-window driver of
    tests/test_l5_btc5m_simple_rules_windows (`campaign`: one production Session per market, one durable
    ledger, the real campaign loss halt and settlement bookkeeping), each scripted as a one-way loss."""
    import pathlib
    import pytest
    from src import l5_btc5m_stage_limits as STAGE
    from tests import test_l5_btc5m_simple_rules_windows as W
    P = W.P
    table = STAGE.parse(env.get(STAGE.ENV))
    if table is None:
        return {"failures": ["NO_STAGE_TABLE_IN_LANE"], "line": {"label": LABEL}}
    raw = dict(json.loads(env[STAGE.ENV]), windows="3")
    raw["stage"] = "%sx3" % str(raw["stage"]).split("x")[0]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(P, "STAGE_TABLE", raw)
        kw = dict(t0=W.T0, issued=W.ISSUED, deployment=W.CID, n=3, accumulation=True,
                  loss_usd=raw["campaign_loss_usd"], maker_only=True, window_loss_usd=raw["window_loss_usd"],
                  exposure_usd=raw["exposure_usd"], daily_loss_usd=raw["daily_loss_usd"],
                  stop_k=str(json.loads(env["L5_BTC5M_CAMPAIGN_LOSS_HALT"]).get("stop_consecutive_losses", 3)),
                  stop_usd=str(json.loads(env["L5_BTC5M_CAMPAIGN_LOSS_HALT"]).get("stop_loss_per_window_usd",
                                                                                 "0.15")))
        pkg = P.build(campaign_id=W.CID, accumulation_all=True, open_qty=raw["contracts"],
                      window_loss_usd_all=raw["window_loss_usd"], unmatched_usd=raw["unmatched_usd"],
                      release_sha="0" * 40, hard_expiry=W.T0 + dt.timedelta(minutes=15), **kw)
        also = {k: v for k, v in env.items() if k not in pkg and k not in A.DOC_KEYS
                and k.startswith("L5_BTC5M_") and "ORDER_ID" not in k}
        arm = P.arm_set(pkg, also)
    arm = lane_env(arm)
    fall = [(0, ".49", ".51"), (10, ".47", ".49"), (20, ".30", ".32"), (30, ".28", ".30"),
            (60, ".10", ".12"), (265, ".10", ".12")]
    #: windows 2 and 3: the same fall, and the market then trades down to the one order the campaign room
    #: still admits (0.50 @ 0.10), so it FILLS and settles a loss: the room at the start of window 3 is
    #: smaller again, and each window's loss is compared with the room it started with
    fall2 = fall[:-1] + [(80, ".08", ".10"), (265, ".08", ".10")]
    plan = [W.window(fall, settle="DOWN")] + [W.window(fall2, settle="DOWN") for _ in range(2)]
    out = W.campaign(pathlib.Path(workdir), arm, plan)
    cap = D(raw["campaign_loss_usd"])
    per = [(w["market"], out["settled"].get(w["market"])) for w in out["windows"]]
    sends = [sum(1 for o in out["orders"] if o["w"] == i) for i in range(3)]
    total = sum((x for _m, x in per if x is not None), ZERO)
    bad = []
    if any(w["preflight"] not in ("PASSED", None) and sends[i] for i, w in enumerate(out["windows"])):
        bad.append("PREFLIGHT_FAILED")
    if not sends[0]:
        bad.append("FIRST_WINDOW_SENT_NOTHING:%s" % (out["windows"][0]["blocked"],))
    if any(not o["maker"] for o in out["orders"]):
        bad.append("NON_POST_ONLY_INTENT")
    if -total > cap:
        bad.append("CAMPAIGN_LOSS_%s_ABOVE_STOP_%s" % (-total, cap))
    if any(w["open_at_close"] for w in out["windows"]):
        bad.append("ORDER_LEFT_OPEN")
    if not any(D(str(r.get("filled_qty") or 0)) > 0 for r in out["windows"][1]["rows"]):
        bad.append("SECOND_WINDOW_NEVER_FILLED")              # the room check below must be reached
    room = out["room_end"][0]
    #: once the room cannot carry another window's worst case, that window must send nothing
    for i, w in enumerate(out["windows"]):
        r0 = w["room_at_start"][0]
        worst = min((x for _m, x in per[i:i + 1] if x is not None), default=ZERO)
        if r0 is not None and -worst > r0:
            bad.append("WINDOW_%d_LOST_%s_WITH_ROOM_%s" % (i + 1, -worst, r0))
    line = {"sends": sum(sends), "sends_per_window": sends,
            "cancels": sum(1 for w in out["windows"] for r in w["rows"] if r.get("state") == "CANCELLED"),
            "fills": sum(1 for w in out["windows"] for r in w["rows"] if D(str(r.get("filled_qty") or 0)) > 0),
            "settled_per_window": [None if x is None else str(x) for _m, x in per],
            "campaign_settled": str(total), "campaign_stop": str(cap),
            "room_at_start": [None if w["room_at_start"][0] is None else str(w["room_at_start"][0])
                              for w in out["windows"]],
            "room_end": None if room is None else str(room),
            "blocked": [w["blocked"] for w in out["windows"]], "worst_case": str(total), "label": LABEL,
            "orders": ["w%d %ss %s %s@%s" % (o["w"] + 1, o["t"], o["side"], o["qty"], o["price"])
                       for o in out["orders"]]}
    return {"failures": bad, "line": line}


# ----------------------------------------------------------------------------------------- the set

def simulate(env: Mapping[str, str], *, conservative_headroom: Any, venue_headroom: Any = "20.7",
             workdir: Optional[str] = None) -> Dict[str, Any]:
    env = lane_env(env)
    cons, ven = D(str(conservative_headroom)), D(str(venue_headroom))
    lim = _limits(env)
    runs: Dict[str, Any] = {}
    caps: Dict[str, str] = {}
    failures: List[str] = []
    lines: Dict[str, Any] = {}

    def stale(t):
        return t < 30 or 45 <= t < 60

    def partial_into(box_):
        def partial(sim, t, open_):
            #: (independent_v1 only: its opening waits for a second agreeing book frame and is sent at
            #: 5 s, so the opening is first found resting at 10 s; every other mode: 5 s, unchanged)
            if t == (10.0 if X.independent_v1_on() else 5.0) and open_ and "partial_done" not in box_:
                sim.venue.fill(open_[0], "0.20")
                box_["partial_done"] = D("0.20")
        return partial
    boxes: Dict[str, Dict[str, Any]] = {}

    def box_of(name_):
        return boxes.setdefault(name_, {})

    def stale2(t):
        return 10 <= t < 30

    def dust_fill(box_):
        """Scripted: the first complement that rests while a positive floor is held fills 0.01 share (the
        venue then charges its whole commission on that one fill)."""
        def hook(sim, t, open_):
            if "partial_done" in box_ or not open_:
                return
            ex = sim.ex
            rows = [r_ for r_ in ex._ledger["orders"].values()                              # noqa: SLF001
                    if r_.get("state") in X.OPEN and r_.get("klass") == "COMPLETE"]
            st = ex._profit_lock_state(F.M0)                                                # noqa: SLF001
            if not rows or not st.get("ok"):
                return
            floor = min(D(str(st["qty"][s_])) for s_ in SIDES) - sum(D(str(st["cost"][s_])) for s_ in SIDES)
            if floor <= 0:
                return
            sim.venue.fill(open_[0], "0.01")
            box_["partial_done"] = D("0.01")
            box_["dust_peak_before"] = str(floor)
        return hook
    from src import l5_btc5m_execution as X
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    #: UP-opened paths (start mid 0.50: both bids 0.49, UP is taken) and their DOWN-opened mirrors (mid ->
    #: 1.02 - mid: start 0.52, DOWN bid 0.47 is the cheaper side; settlement mirrored too)
    P_C = [(0, .50), (8, .48), (20, .29), (40, .27), (50, .29)]
    P_D = [(0, .50), (8, .48), (20, .29), (40, .27), (50, .42), (240, .44), (250, .42)]
    P_G = [(0, .50), (8, .48), (20, .40), (60, .30), (100, .20), (150, .10), (200, .05)]
    P_H = [(0, .50), (8, .48), (20, .60), (40, .62), (60, .06), (80, .04), (100, .06), (140, .50)]
    P_K = [(0, .50), (20, .56), (40, .60), (60, .56)]
    P_P = [(0, .50), (8, .48), (20, .36), (60, .30), (90, .28), (120, .45), (150, .60), (180, .64), (240, .66)]
    P_Q = [(0, .50), (8, .48), (30, .40), (60, .58), (90, .40), (120, .60), (150, .38), (180, .62), (210, .40),
           (240, .60)]
    P_S = [(0, .50), (60, .40), (100, .30), (150, .20), (200, .10)]
    P_T = [(0, .50), (20, .29), (40, .27), (50, .29)]
    P_W = [(0, .50), (8, .48), (20, .29), (30, .27), (40, .12), (50, .10), (60, .05), (70, .03), (90, .03)]
    #: the mirror of P_W by hand (the general mirror would put the last rungs below a cent): 0.47, 0.26, 0.04
    P_W_DOWN = [(0, .52), (8, .54), (20, .73), (30, .75), (40, .95), (50, .97), (90, .97)]
    #: a cheap pair (floor well above zero), a cheap same-side add that leaves room above half of it, then
    #: the other side comes back: the complement rests while a positive floor is held
    P_Z = [(0, .50), (8, .48), (20, .80), (40, .82), (60, .04), (80, .02), (100, .50), (160, .52)]

    def mir(points):
        return [(t_, float(D("1.02") - D(str(m_)))) for t_, m_ in points]

    def terms(path_):
        def book(t):
            return dict(path_(t), min_trade_qty="0.01", venue_tick="0.01")
        return book

    def both(name_, points, kw, verdict, down=None):
        """The UP-opened run and its DOWN-opened mirror (same verdict; settlement and hooks mirrored)."""
        out_ = []
        for suffix, pts, flip in (("", points, False), ("_down", down or mir(points), True)):
            kw_ = dict(kw)
            if flip:
                kw_["settle"] = "0" if kw.get("settle", "1") == "1" else "1"
            if "partial" in kw_:
                kw_["before"] = partial_into(box_of(name_ + suffix)) if kw_.pop("partial") == "opening" \
                    else dust_fill(box_of(name_ + suffix))
            out_.append((name_ + suffix, plateau(pts), kw_, verdict))
        return out_
    spec = [
        ("if_a_single_maker_start", plateau([(0, .50)]), {}, v_start),
        ("if_b_complement_nonnegative", plateau([(0, .50), (8, .48), (20, .56), (40, .58), (50, .56)]), {},
         v_complement),
        *both("if_c_cheap_same_side", P_C, {"settle": "0"}, v_accumulate),
        *both("if_d_late_risk_reduction", P_D, {}, v_late),
        ("if_e_stale_book", plateau([(0, .50)]), {"age": lambda t: 60.0 if stale(t) else None},
         lambda r, lim_: v_stale(r, lim_, stale)),
        ("if_f_cutoff", plateau([(0, .50), (8, .48), (20, .50)]), {}, v_cutoff),
        ("if_g_one_way", plateau(P_G), {"settle": "0"}, v_one_way),
        ("if_g_one_way_fee_001", plateau(P_G), {"settle": "0", "fee": "0.01"}, v_one_way),
        ("if_g_one_way_fee_002", plateau(P_G), {"settle": "0", "fee": "0.02"}, v_one_way),
        *both("if_h_retention", P_H, {"fee": "0.01"}, v_retention),
        ("if_i_no_taker_intent", plateau([(0, .50), (30, .48), (60, .56), (80, .58)]), {"reject": 3},
         v_rejected),
        ("if_j_restart", plateau([(0, .50)]), {"swap": True}, v_restart),
        *both("if_k_partial_fill", P_K, {"partial": "opening"}, v_partial),
        ("if_m_sustained_up_from_up", plateau([(0, .50), (8, .48), (20, .52), (50, .56), (80, .62), (110, .68),
                                               (140, .74), (170, .80), (200, .86), (230, .90)]), {},
         lambda r, l_: v_sustained(r, l_, UP, False)),
        ("if_n_sustained_up_from_down", plateau([(0, .52), (8, .54), (20, .60), (60, .70), (100, .80),
                                                 (150, .90), (200, .95)]), {},
         lambda r, l_: v_sustained(r, l_, DOWN, True)),
        ("if_o_sustained_down_from_down", plateau([(0, .52), (8, .54), (20, .50), (50, .44), (80, .38),
                                                   (110, .32), (140, .26), (170, .20), (200, .14)]),
         {"settle": "0"}, lambda r, l_: v_sustained(r, l_, DOWN, False)),
        *both("if_p_single_reversal", P_P, {}, lambda r, l_: v_reversals(r, l_, 120.0, True)),
        *both("if_q_repeated_reversals", P_Q, {}, lambda r, l_: v_reversals(r, l_, 60.0, False)),
        ("if_r_flat_with_fill", plateau([(0, .50), (8, .48), (14, .50)]), {}, v_flat_fill),
        *both("if_s_partial_cancel_stranded", P_S,
              {"partial": "opening", "age": lambda t: 60.0 if stale2(t) else None, "settle": "0"},
              lambda r, l_: v_partial_stranded(r, l_, stale2)),
        ("if_t_partial_reprice", plateau(P_T), {"before": partial_into(box_of("if_t_partial_reprice")),
                                                "settle": "0"}, v_partial_reprice),
        *both("if_u_late_above_ceiling", P_C, {"settle": "0"}, v_above_ceiling),
        *both("if_h_retention_fee_0", P_H, {"fee": "0"}, lambda r, l_: v_retention(r, l_, need_order=False)),
        *both("if_h_retention_fee_002", P_H, {"fee": "0.02"},
              lambda r, l_: v_retention(r, l_, need_order=False)),
        ("if_h_dust_fill_fee_001", plateau(P_Z), {"fee": "0.01", "before": dust_fill(
            box_of("if_h_dust_fill_fee_001"))}, v_dust_fill),
        ("if_h_dust_fill_fee_002", plateau(P_Z), {"fee": "0.02", "before": dust_fill(
            box_of("if_h_dust_fill_fee_002"))}, v_dust_fill),
        ("if_v_low_price_open", plateau([(0, .05), (8, .03), (14, .05), (120, .04)]), {"settle": "0"},
         v_low_open),
        *both("if_w_low_price_ladder", P_W, {"settle": "0"}, v_low_ladder, down=P_W_DOWN),
        ("if_x_send_cap", plateau([(0, .50), (22, .48), (40, .28), (120, .60), (140, .62)]), {"reject": 3},
         v_send_cap),
        ("if_y_cap_churn", F.one_way, {}, v_cap_churn),
        ("if_z_venue_terms", terms(plateau(P_G)), {"settle": "0", "env": {FIRST_RUNG_ENV: "ON"}},
         v_venue_terms),
    ]
    with contextlib.ExitStack() as stack:
        base = workdir or stack.enter_context(tempfile.TemporaryDirectory(prefix="l5ifadm-"))
        for name, path, kw, verdict in spec:
            wd = os.path.join(base, name)
            os.makedirs(wd, exist_ok=True)
            kw = dict(kw)
            r = run(dict(env, **kw.pop("env", {})), name, path, cons=cons, ven=ven, workdir=wd, **kw)
            r["if"].update(boxes.get(name, {}))
            bad = _common(r, lim)
            if not bad:
                bad = verdict(r, lim)
            runs[name] = r
            lines[name] = _line(r)
            for k_ in ("scripted_loss_usd", "peak_floor", "peak_held_floor", "orders_after_positive_floor"):
                if k_ in r["if"]:
                    lines[name][k_] = r["if"][k_]
            caps[name] = "PASS" if not bad else "FAIL"
            failures += ["%s:%s" % (name, b) for b in bad]
        wd = os.path.join(base, "if_l_three_windows")
        os.makedirs(wd, exist_ok=True)
        try:
            tw = three_windows(env, wd)
        except (Exception, SystemExit) as exc:                 # noqa: BLE001
            tw = {"failures": ["RUN_FAILED:%s: %s" % (type(exc).__name__, str(exc)[:160])],
                  "line": {"label": LABEL}}
        lines["if_l_three_windows"] = tw["line"]
        caps["if_l_three_windows"] = "PASS" if not tw["failures"] else "FAIL"
        failures += ["if_l_three_windows:%s" % b for b in tw["failures"]]
    #: no taker intent ANYWHERE in the set (the i line also carries the rejection run's own verdict)
    if any(not all(r["if"].get("intents") or [True]) for r in runs.values()) and caps["if_i_no_taker_intent"] == "PASS":
        caps["if_i_no_taker_intent"] = "FAIL"
        failures.append("if_i_no_taker_intent:NON_POST_ONLY_INTENT_IN_ANOTHER_RUN")
    return {"capabilities": caps, "lines": lines, "failures": failures, "ok": not failures, "runs": runs,
            "limits": {k: str(v) for k, v in lim.items()}, "label": LABEL}


def extend(rep: Dict[str, Any], env: Mapping[str, str], *, conservative_headroom: Any,
           venue_headroom: Any = "20.7", workdir: Optional[str] = None) -> Dict[str, Any]:
    """Add this set to an `A.simulate_admission` report of the SAME lane, in place.

    The capability names of REPLACES leave the report's failures and are marked REPLACED (the standard
    classifier's verdict is kept under `inventory_first.replaces`); each is PASS only when every scenario that
    replaces it passed. Every other failure of the six standard runs (a failed run, a reservation refusal, a
    non-post-only seed order, the campaign cap) still fails the report."""
    res = simulate(env, conservative_headroom=conservative_headroom, venue_headroom=venue_headroom,
                   workdir=workdir)
    lim = _limits(lane_env(env))
    res["lane"] = lane_digest(env)
    #: the set handed in must be one the mode itself accepts for arming: a variable it refuses by name
    #: (a switch of another decider, a count budget, a cap outside 1..4) fails the admission by that name
    from src import l5_btc5m_execution as X
    fault = X.inventory_first_fault(lane_env(env), arming=True)
    if fault:
        res["failures"].append("LANE_REFUSED_BY_THE_MODE:%s" % fault)
        res["lane"]["refused_variables"] = X.inventory_first_not_honoured(lane_env(env))
    kept = [f for f in rep.get("failures") or [] if f not in REPLACES]
    #: added for this selector: the six standard runs' own peak worst-case loss within the window-loss limit
    for n, r in (rep.get("runs") or {}).items():
        try:
            if D(str(r.get("peak_worst_case_loss_usd") or "0")) > lim["window_loss"]:
                kept.append("STANDARD_RUN_WORST_CASE_ABOVE_WINDOW_LOSS:%s" % n)
        except ArithmeticError:
            kept.append("STANDARD_RUN_WORST_CASE_UNREADABLE:%s" % n)
    res["replaces"] = {}
    for c, (by, why) in REPLACES.items():
        missing = [x for x in by if res["capabilities"].get(x) is None]
        verdict = "PASS" if not missing and all(res["capabilities"][x] == "PASS" for x in by) else "FAIL"
        res["replaces"][c] = {"replaced_by": list(by), "why": why, "verdict": verdict,
                              "standard_classifier": rep.get("capabilities", {}).get(c)}
        if missing:
            res["failures"].append("%s:REPLACEMENT_SCENARIO_MISSING:%s" % (c, ",".join(missing)))
        if c in rep.get("capabilities", {}):
            rep["capabilities"][c] = "REPLACED"
    res["ok"] = not res["failures"]
    res["not_gating"] = {c: {"six_verdict": v["standard_classifier"], "replaced_by": v["replaced_by"][0]}
                         for c, v in res["replaces"].items()}
    rep["inventory_first"] = res
    rep["failures"] = kept + res["failures"]
    rep["ok"] = not rep["failures"]
    return rep
