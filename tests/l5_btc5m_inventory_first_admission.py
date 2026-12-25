"""BTC5m ADMISSION, INVENTORY-FIRST SET (offline; reads nothing live, arms nothing, changes nothing).

Selected by scripts/l5_btc5m_admission_preflight.py ONLY when the package's environment has
L5_BTC5M_INVENTORY_FIRST exactly "ON". Every figure it prints is a SCRIPTED SIMULATION: scripted books on
the simulated venue, scripted fills (a resting bid fills when the market trades to it), scripted settlement.
None is a trading result, realized or expected.

THE SIX EXISTING SCENARIOS under this selector. They still RUN through the same harness, and these still
gate: every run passes its preflight and ends without error, no shared-reservation refusal of the lane's own
orders, every order post-only, the campaign loss cap within the conservative headroom, and
c_falling_accumulation. The other five capability lines are printed with the verdict the unchanged classifier
gives them and do NOT gate for this selector (each is replaced by a line of this set):
  a_open                          needs TWO opening orders sent flat; this mode opens ONE side by design
                                  (owner: no two-sided opening)                     -> if_a_single_maker_start
  b_stranded_recovery             needs a TAKER order on the empty side; this mode has no taker path
                                  (owner: no recovery taker)                        -> if_i_no_taker_intent
  d_complement                    counted only when the light side is bought while BOTH sides are already
                                  held; this mode's complement is normally bought from a one-sided position
                                                                                    -> if_b_complement_nonnegative
  e_pivot_rebalance               a d_complement after the heavy side flipped: same presupposition
                                                                                    -> if_d_late_risk_reduction
  f_reaccumulate_after_rebalance  a send after a FILLED d_complement: same presupposition
                                                                                    -> if_h_retention
Nothing is deleted or weakened for any other selector: without this selector the preflight is unchanged.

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
  if_l_three_windows           three consecutive markets of one campaign, each a one-way loss: the campaign
                               loss stays within the package's stop, and nothing is sent once it is out of room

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
#: of the six capability lines, the ones that do not gate under this selector (see the module text)
NOT_GATING = {"a_open": "if_a_single_maker_start", "b_stranded_recovery": "if_i_no_taker_intent",
              "d_complement": "if_b_complement_nonnegative", "e_pivot_rebalance": "if_d_late_risk_reduction",
              "f_reaccumulate_after_rebalance": "if_h_retention"}
#: controls of other deciders that the harness's own arm set carries (tests/test_l5_btc5m_winwin_live_fix2
#: `package`) and this mode refuses by name. A lane that does not state them gets them switched off HERE, so
#: the run tests the lane and not the harness default; a lane that sets one is refused, as in production.
HARNESS_ONLY = ("L5_BTC5M_DYNAMIC_ACCUM", "L5_BTC5M_ADAPTIVE_COMPLETION", "L5_BTC5M_AC_LOSS_BUDGET_USD")


def lane_env(env: Mapping[str, str]) -> Dict[str, str]:
    out = dict(env)
    for k in HARNESS_ONLY:
        out.setdefault(k, "")
    return out


def plateau(points: List[tuple]) -> Callable[[float], Dict]:
    """UP mid = the last (t, mid) at or before t."""
    def book(t):
        m = D(str(next((p for s, p in reversed(points) if s <= t + 1e-6), points[0][1])))
        return {"bid": m - D("0.01"), "ask": m + D("0.01"), "age_s": 0.1}
    return book


def _limits(env: Mapping[str, str]) -> Dict[str, D]:
    return {"unmatched": D(env.get("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD") or "0"),
            "window_loss": D(env.get("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD") or "0"),
            "campaign": A.campaign_cap(env) or ZERO}


def run(env: Mapping[str, str], name: str, path, *, cons: D, ven: D, workdir: str, settle: str = "1",
        fee: Optional[str] = None, before: Optional[Callable] = None, swap: bool = False,
        reject: int = 0, age: Optional[Callable[[float], Optional[float]]] = None) -> Dict[str, Any]:
    """One window through `A.run_scenario`, with the per-step record this set judges on."""
    from src import l5_btc5m_execution as X
    from tests import test_l5_btc5m_winwin_live_fix2 as F
    box: Dict[str, Any] = {"log": [], "rejected": 0}

    def vopen(sim):
        v = sim.venue
        return [o for o in v.by_oid if o not in v.full and o not in v.retired]

    def prepare(sim):
        if fee is not None:
            sim.venue.fee = fee
        state = {"ex": sim.ex, "step": sim.ex.step}

        def step(**kw):
            t = float(kw["t_in_window_s"])
            if swap and t >= 10.0 and "new" not in box:
                box["new"] = X.Btc5mExecutor(sim.venue, sim.ledger, now_fn=lambda: dt.datetime.fromtimestamp(
                    sim.clock(), F.UTC))
                box["found_open"] = sum(1 for r in box["new"]._ledger["orders"].values()   # noqa: SLF001
                                        if r.get("state") in X.OPEN)
                state["ex"], state["step"] = box["new"], box["new"].step
            if before is not None:
                before(sim, t, vopen(sim))
            if age is not None and age(t) is not None and isinstance(kw.get("book"), Mapping):
                #: scripted: the age of the book the runner hands this step
                kw = dict(kw, book=dict(kw["book"], age_s=age(t)))
            n0 = len(sim.venue.sent)
            rep = state["step"](**kw)
            w = rep.get("winwin") or {}
            rows = state["ex"]._ledger["orders"].values()                                   # noqa: SLF001
            box["log"].append({"t": t, "sent": len(sim.venue.sent) - n0, "vopen": len(vopen(sim)),
                               "lopen": sum(1 for r in rows if r.get("state") in X.OPEN),
                               "why": w.get("why"), "kind": w.get("placed_kind"),
                               "skipped": w.get("skipped") or {}, "phase": w.get("phase"),
                               "floor": w.get("floor"), "threshold": w.get("threshold"),
                               "reserved_floor": w.get("reserved_floor"), "high_water": w.get("high_water"),
                               "ceiling": w.get("ceiling"), "if_filled": w.get("if_filled"),
                               "payoffs": w.get("payoffs")})
            return rep
        sim.ex.step = step
        box["state"] = state

    def post_submit(sim, oid, intent):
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
                         prepare=prepare, inspect=inspect, post_submit=post_submit if reject else None)
    out["if"] = box
    return out


def _line(r: Dict[str, Any]) -> Dict[str, Any]:
    b = r["if"]
    pay = b.get("payoff") or {}
    return {"sends": r.get("sent"), "cancels": b.get("cancels"), "fills": b.get("fills"),
            "payoff": {s: str(pay.get(s)) for s in SIDES},
            "worst_case": str(min(pay.values())) if pay else None,
            "inventory": {s: "%s@%s" % (b["qty"][s], b["cost"][s]) for s in SIDES} if b.get("qty") else None,
            "label": LABEL}


def _common(r: Dict[str, Any], lim: Dict[str, D]) -> List[str]:
    """What every run of this set must satisfy."""
    b, bad = r["if"], []
    if r.get("error") or r.get("preflight") != "PASSED":
        return ["RUN_FAILED:%s" % (r.get("error") or r.get("preflight_failed"))]
    if not all(b.get("intents") or [True]) or not all(o["post_only"] is True for o in r["orders"]):
        bad.append("NON_POST_ONLY_INTENT")
    if any(l["vopen"] > 1 or l["lopen"] > 1 for l in b["log"]):
        bad.append("MORE_THAN_ONE_ORDER")
    if any(o["t"] >= RUNNER_STOP_S for o in r["orders"]):
        bad.append("SENT_AFTER_270S")
    if b.get("open_after") or b.get("venue_open_after"):
        bad.append("ORDER_LEFT_OPEN")
    floors = [D(l["floor"]) for l in b["log"] if l["floor"] is not None]
    if floors and min(floors) < -lim["unmatched"]:
        bad.append("FLOOR_BELOW_UNMATCHED_LIMIT:%s" % min(floors))
    if b.get("payoff") and min(b["payoff"].values()) < -lim["window_loss"]:
        bad.append("WORST_CASE_BELOW_WINDOW_LOSS")
    if any(l["why"] == "FLOOR_ALREADY_BREACHED" for l in b["log"]):
        bad.append("FLOOR_ALREADY_BREACHED")
    if any(k for k in r.get("refusals", {}) if "RESERVATION" in k):
        bad.append("SHARED_RESERVATION_REFUSAL")
    return bad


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
    if not fresh or not fresh[0]["sent"] or sum(l["sent"] for l in fresh) < 2:
        bad.append("DID_NOT_RESUME_ON_FRESH_BOOK")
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


def v_retention(r, lim):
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
    if not seen:
        bad.append("NO_ORDER_AFTER_THE_POSITIVE_FLOOR")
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
    held = b["partial_done"]
    if not any(q <= held and s != o[0][1] for _t, s, _p, q in o[1:]) and b["qty"][o[0][1]] == held:
        bad.append("LATER_ORDERS_NOT_SIZED_ON_THE_HELD_QUANTITY")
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
    plan = [W.window(fall, settle="DOWN") for _ in range(3)]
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

    def partial(sim, t, open_):
        if t == 5.0 and open_ and "partial_done" not in box_partial:
            sim.venue.fill(open_[0], "0.20")
            box_partial["partial_done"] = D("0.20")
    box_partial: Dict[str, Any] = {}
    spec = [
        ("if_a_single_maker_start", plateau([(0, .50)]), {}, v_start),
        ("if_b_complement_nonnegative", plateau([(0, .50), (8, .48), (20, .56), (40, .58), (50, .56)]), {},
         v_complement),
        ("if_c_cheap_same_side", plateau([(0, .50), (8, .48), (20, .29), (40, .27), (50, .29)]),
         {"settle": "0"}, v_accumulate),
        ("if_d_late_risk_reduction", plateau([(0, .50), (8, .48), (20, .29), (40, .27), (50, .42), (240, .44),
                                              (250, .42)]), {}, v_late),
        ("if_e_stale_book", plateau([(0, .50)]), {"age": lambda t: 60.0 if stale(t) else None},
         lambda r, lim_: v_stale(r, lim_, stale)),
        ("if_f_cutoff", plateau([(0, .50), (8, .48), (20, .50)]), {}, v_cutoff),
        ("if_g_one_way", plateau([(0, .50), (8, .48), (20, .40), (60, .30), (100, .20), (150, .10), (200, .05)]),
         {"settle": "0"}, v_one_way),
        ("if_h_retention", plateau([(0, .50), (8, .48), (20, .60), (40, .62), (60, .06), (80, .04), (100, .06),
                                    (140, .50)]), {"fee": "0.01"}, v_retention),
        ("if_i_no_taker_intent", plateau([(0, .50), (30, .48), (60, .56), (80, .58)]), {"reject": 3},
         v_rejected),
        ("if_j_restart", plateau([(0, .50)]), {"swap": True}, v_restart),
        ("if_k_partial_fill", plateau([(0, .50), (20, .56), (40, .60), (60, .56)]), {"before": partial},
         v_partial),
    ]
    with contextlib.ExitStack() as stack:
        base = workdir or stack.enter_context(tempfile.TemporaryDirectory(prefix="l5ifadm-"))
        for name, path, kw, verdict in spec:
            wd = os.path.join(base, name)
            os.makedirs(wd, exist_ok=True)
            r = run(env, name, path, cons=cons, ven=ven, workdir=wd, **kw)
            if name == "if_k_partial_fill":
                r["if"].update(box_partial)
            bad = _common(r, lim)
            if not bad:
                bad = verdict(r, lim)
            runs[name] = r
            lines[name] = _line(r)
            if "scripted_loss_usd" in r["if"]:
                lines[name]["scripted_loss_usd"] = r["if"]["scripted_loss_usd"]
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

    The six scenarios' lines stay as the unchanged classifier printed them. Of their failures, the five
    capability names of NOT_GATING are moved to `inventory_first.not_gating` (with the line that replaces
    each); every other failure of the six (a failed run, a reservation refusal, a non-post-only seed order,
    the campaign cap, c_falling_accumulation) still fails the report."""
    res = simulate(env, conservative_headroom=conservative_headroom, venue_headroom=venue_headroom,
                   workdir=workdir)
    kept = [f for f in rep.get("failures") or [] if f not in NOT_GATING]
    res["not_gating"] = {c: {"six_verdict": rep.get("capabilities", {}).get(c), "replaced_by": by}
                         for c, by in NOT_GATING.items()}
    rep["inventory_first"] = res
    rep["failures"] = kept + res["failures"]
    rep["ok"] = not rep["failures"]
    return rep
