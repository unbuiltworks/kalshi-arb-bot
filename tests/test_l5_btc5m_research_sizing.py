"""Research sizing (#259): OPEN_WORSTCASE / PROFIT_INTERVAL (quantity selection). Default unset = no change.
Pure-function checks use the owner's illustrative 100/100 sequence (sizes illustrative, not authorization);
executor-level checks drive the PRODUCTION session path (simulated venue: mechanism evidence only)."""
from __future__ import annotations
import os
from decimal import Decimal as D
from unittest.mock import patch
import pytest
from src import l5_btc5m_winwin_seed as W
from tests import test_l5_btc5m_integrated_accumulation as A
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_first_fill_trace import F_WAKE, SCEN, FILLS
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"
MIN = D("0.01")
PX = {UP: D("0.35"), DOWN: D("0.54")}


def rs(env, **kw):
    base = dict(qty={UP: D(0), DOWN: D(0)}, cost={UP: D(0), DOWN: D(0)}, pending=[], fills=[], px=PX,
                q0={UP: D("0.50"), DOWN: D("0.50")}, fee=D(0), flat=True, min_qty=MIN)
    base.update(kw)
    return W.research_sizing(env=env, **base)


def test_unset_is_identity():
    q, tr = rs({})
    assert q == {UP: D("0.50"), DOWN: D("0.50")} and tr is None


def test_open_worstcase_uses_both_one_leg_worst_cases():
    q, tr = rs({W.OPEN_WORSTCASE_ENV: "0.10"})
    assert q == {UP: D("0.18"), DOWN: D("0.18")}                 # 0.10 / 0.54 -> 0.18 (DOWN leg binds)
    assert all(D(v) <= D("0.10") for v in tr["open_worstcase"]["leg_worst"].values())
    assert rs({W.OPEN_WORSTCASE_ENV: "0.40"})[0] == {UP: D("0.50"), DOWN: D("0.50")}   # never raises
    assert rs({W.OPEN_WORSTCASE_ENV: "9"})[0] == {UP: 0, DOWN: 0}                       # invalid: fail closed
    assert rs({W.OPEN_WORSTCASE_ENV: "0.10"}, flat=False)[0] == {UP: D("0.50"), DOWN: D("0.50")}


def _owner_state():
    """100 UP @.47 + 100 DOWN @.48 (+5 each outcome), then 5 DOWN each at .40/.30/.20."""
    qty = {UP: D(100), DOWN: D(115)}
    cost = {UP: D(47), DOWN: D(48) + D(2) + D("1.5") + D(1)}
    return qty, cost, [(UP, D(100), D(47)), (DOWN, D(100), D(48)), (DOWN, D(5), D(2)), (DOWN, D(5), D("1.5")),
                       (DOWN, D(5), D(1))]


def test_owner_sequence_arithmetic():
    qty, cost, _ = _owner_state()
    q2 = dict(qty, **{UP: qty[UP] + 15})
    c2 = dict(cost, **{UP: cost[UP] + D(15) * D("0.65")})
    assert W.payoffs(q2, c2) == {UP: D("5.75"), DOWN: D("5.75")}


def _sel(qty, cost, side, px, proposed, pending=()):
    q, tr = rs({W.PROFIT_INTERVAL_ENV: "ON"}, qty=qty, cost=cost, pending=list(pending), flat=False,
               px={UP: px, DOWN: px}, q0={side: proposed, (DOWN if side == UP else UP): D(0)})
    return q[side], tr["profit_interval"][side]


def test_owner_full_sequence_selects_15_then_15_to_8():
    """$5 -> $5.75 -> $8 (pre-fee): the selector picks the owner's complement quantities from a larger proposal."""
    qty, cost, _ = _owner_state()                                 # UP +0.5 / DOWN +15.5 after the DOWN adds
    k, doc = _sel(qty, cost, UP, D("0.65"), D(30))
    assert k == D(15) and doc["class"] == "POSITIVE_FLOOR" and D(doc["worst_after"]) == D("5.75")
    qty[UP] += k
    cost[UP] += k * D("0.65")
    assert W.payoffs(qty, cost) == {UP: D("5.75"), DOWN: D("5.75")}
    # reversal: 5 UP each at .40/.25/.10 (UP 130 / DOWN 115), then the DOWN complement at .60
    for p in ("0.40", "0.25", "0.10"):
        qty[UP] += 5
        cost[UP] += 5 * D(p)
    k, doc = _sel(qty, cost, DOWN, D("0.60"), D(40))
    assert k == D(15) and D(doc["worst_after"]) == D(8)
    qty[DOWN] += k
    cost[DOWN] += k * D("0.60")
    assert W.payoffs(qty, cost) == {UP: D(8), DOWN: D(8)}


def test_selection_inside_range_and_loss_reduction():
    qty, cost, _ = _owner_state()
    assert _sel(qty, cost, UP, D("0.65"), D(10))[0] == D(10)       # below the optimum: whole proposal
    # losing position, no positive interval: least-loss point, labelled LOSS_REDUCTION
    k, doc = _sel({UP: D("0.5"), DOWN: D(0)}, {UP: D("0.45"), DOWN: D(0)}, DOWN, D("0.61"), D("0.5"))
    assert doc["class"] == "LOSS_REDUCTION" and doc["range"] == [None, None]
    assert k == D("0.5") and D(doc["worst_after"]) == D("-0.255")
    # an outstanding order is reserved at its worst, never credited
    k2, _ = _sel(qty, cost, UP, D("0.65"), D(30), pending=[(DOWN, D(5), D("0.10"), D(0))])
    assert k2 == D("15.5")                                        # its worst (-0.5 on UP) is covered, never its gain


def test_existing_retention_is_the_ratcheting_reserve():
    """Not duplicated: PCT retention 0.5 x high water through set_reserve_ok, judged on the whole set."""
    cfg = dict(W.DEFAULTS)
    qty, cost = {UP: D(100), DOWN: D(100)}, {UP: D(47), DOWN: D(48)}
    fills = [(UP, D(100), D(47)), (DOWN, D(100), D(48))]          # high water 5 -> protected 2.5
    ok = lambda pend: W.set_reserve_ok(qty=qty, cost=cost, pending=pend, fills=fills, cfg=cfg)
    assert ok([(UP, D(6), D("0.40"), D(0))]) and not ok([(UP, D(7), D("0.40"), D(0))])
    # two outstanding orders each fine alone are judged together (every fill subset)
    assert ok([(UP, D(4), D("0.40"), D(0))]) and ok([(UP, D(3), D("0.40"), D(0))])
    assert not ok([(UP, D(4), D("0.40"), D(0)), (UP, D(3), D("0.40"), D(0))])
    # after adverse fills the floor is below 2.5: a floor-raising complement stays admissible, a lowering add
    # is refused -- the exception never takes the reserved worst below the current filled floor
    qty2, cost2 = {UP: D(100), DOWN: D(115)}, {UP: D(47), DOWN: D("52.5")}
    f2 = fills + [(DOWN, D(5), D(2)), (DOWN, D(5), D("1.5")), (DOWN, D(5), D(1))]
    ok2 = lambda pend: W.set_reserve_ok(qty=qty2, cost=cost2, pending=pend, fills=f2, cfg=cfg)
    assert ok2([(UP, D(15), D("0.65"), D(0))]) and not ok2([(DOWN, D(1), D("0.10"), D(0))])


# ---------------------------------------------------------------------- executor level (production path)
ARMS = {"off": {}, "worstcase": {W.OPEN_WORSTCASE_ENV: "0.20"}, "interval": {W.PROFIT_INTERVAL_ENV: "ON"},
        "extend": {W.PROFIT_INTERVAL_ENV: "ON", W.PROFIT_EXTEND_ENV: "ON"}}


@pytest.mark.parametrize("arm", sorted(ARMS))
@pytest.mark.parametrize("name", sorted(SCEN))
def test_executor_arms(tmp_path, monkeypatch, name, arm):
    env = dict(A.INTEGRATED, **F_WAKE, **ARMS[arm])
    sim = IP.prod_run(tmp_path, monkeypatch, SCEN[name], env, fill_at=FILLS.get(name, ()), setup=lambda s: A.recorder(s))
    IP.invariants(sim, takers=len(A.W.takers(sim)))
    for r in sim.trace:
        for s_ in (UP, DOWN):
            assert A._d(r["inv"][s_]["qty"]) <= r["vq"][s_]
    out = os.environ.get("L5_TRACE_OUT")
    if out:
        import json
        end = sim.trace[-1]
        json.dump({"events": A.fill_events(sim), "final": [str(end["pay"][UP]), str(end["pay"][DOWN])],
                   "sent": [(r["t"], x["side"], str(x["price"]), str(x["qty"])) for r in sim.trace for x in r["sent"]]},
                  open(os.path.join(out, "arm_%s_%s.json" % (name, arm)), "w"))


# ---------------------------------------------------------------------- extension above the proposal (safety-bounded)
EXT = {W.PROFIT_INTERVAL_ENV: "ON", W.PROFIT_EXTEND_ENV: "ON"}
#: the PRODUCTION hard limits (subset_risk clamps any larger value to these ceilings: a test cannot raise them)
LIM = {"unmatched_usd": D("0.40"), "window_loss_usd": D("0.50"), "side_usd": D("1.20")}


def _small():
    """The owner's sequence at 1/100 scale (inside production limits): 1 UP @.47 + 1 DOWN @.48 (+0.05 each),
    then 0.05 DOWN each at .40/.30/.20 -> UP +0.005 / DOWN +0.155."""
    qty, cost = {UP: D(1), DOWN: D("1.15")}, {UP: D("0.47"), DOWN: D("0.525")}
    fills = [(UP, D(1), D("0.47")), (DOWN, D(1), D("0.48")), (DOWN, D("0.05"), D("0.02")),
             (DOWN, D("0.05"), D("0.015")), (DOWN, D("0.05"), D("0.01"))]
    return qty, cost, fills


def _ext(qty, cost, fills, side, px, proposed, limits=LIM, cap=None, imb=D(2)):
    return W.research_sizing(env=EXT, qty=qty, cost=cost, pending=[], fills=fills, px={UP: px, DOWN: px},
                             q0={side: proposed, (DOWN if side == UP else UP): D(0)}, fee=D(0), flat=False,
                             min_qty=MIN, limits=limits, cap_usd=cap, cfg=dict(W.DEFAULTS), max_imbalance=imb)


def test_extension_reaches_optimum_only_within_safety():
    qty, cost, fills = _small()
    q, tr = _ext(qty, cost, fills, UP, D("0.65"), D("0.05"))            # 0.05 proposal: a strategy clip
    assert q[UP] == D("0.15") and D(tr["profit_interval"][UP]["worst_after"]) == D("0.0575")
    assert W.subset_risk(qty, cost, [(UP, q[UP], D("0.65"), D(0))], LIM)["ok"]
    # the exposure cap binds first: committed 0.995 + 0.65k <= 1.06 -> k <= 0.10
    q, tr = _ext(qty, cost, fills, UP, D("0.65"), D("0.05"), cap=D("1.06"))
    assert q[UP] == D("0.10") and tr["profit_extend"][UP]["safe_upper"] == "0.10"
    # the per-side hard limit binds (max over sides; DOWN holds 0.525): UP 0.47 + 0.65k <= 0.535 -> k <= 0.10
    q, _ = _ext(qty, cost, fills, UP, D("0.65"), D("0.02"), limits=dict(LIM, side_usd=D("0.535")))
    assert q[UP] == D("0.10")
    # a proposal that is itself unsafe is never extended (downstream refuses it unchanged)
    assert _ext(qty, cost, fills, UP, D("0.65"), D("0.02"), limits=dict(LIM, side_usd=D("0.50")))[0][UP] == D("0.02")
    # max_imbalance binds: UP 1 + k - 1.15 <= -0.08 -> k <= 0.07
    assert _ext(qty, cost, fills, UP, D("0.65"), D("0.05"), imb=D("-0.08"))[0][UP] == D("0.07")
    # nothing to prove against: never extends; extend flag without the interval flag: nothing runs
    assert _ext(qty, cost, fills, UP, D("0.65"), D("0.05"), limits=None)[0][UP] == D("0.05")
    q, tr = W.research_sizing(env={W.PROFIT_EXTEND_ENV: "ON"}, qty=qty, cost=cost, pending=[], fills=fills,
                              px={UP: D("0.65"), DOWN: D("0.65")}, q0={UP: D("0.05"), DOWN: D(0)}, fee=D(0),
                              flat=False, min_qty=MIN, limits=LIM, cfg=dict(W.DEFAULTS), max_imbalance=D(2))
    assert q[UP] == D("0.05") and tr is None


def test_extension_full_small_sequence_to_8_cents():
    """1/100 of $5 -> $5.75 -> $8 through the selector with extension, inside production limits."""
    qty, cost, fills = _small()
    q, _ = _ext(qty, cost, fills, UP, D("0.65"), D("0.05"))
    qty[UP] += q[UP]; cost[UP] += q[UP] * D("0.65"); fills.append((UP, q[UP], q[UP] * D("0.65")))
    assert W.payoffs(qty, cost) == {UP: D("0.0575"), DOWN: D("0.0575")}
    for p in ("0.40", "0.25", "0.10"):
        qty[UP] += D("0.05"); cost[UP] += D("0.05") * D(p); fills.append((UP, D("0.05"), D("0.05") * D(p)))
    q, tr = _ext(qty, cost, fills, DOWN, D("0.60"), D("0.05"))
    assert q[DOWN] == D("0.15") and D(tr["profit_interval"][DOWN]["worst_after"]) == D("0.08")
    assert W.subset_risk(qty, cost, [(DOWN, q[DOWN], D("0.60"), D(0))], LIM)["ok"]


def test_wpr_complement_default_unchanged_and_locked_selection():
    """The executor's COMPLEMENT path (_wpr_lot_complement -> wpr_complement_qty): default refuses a locked
    floor exactly as before; with PROFIT_INTERVAL it selects the floor-maximising quantity (owner step 2)."""
    qty, cost = {UP: D(1), DOWN: D("1.15")}, {UP: D("0.47"), DOWN: D("0.525")}
    k, tr = W.wpr_complement_qty(qty=qty, cost=cost, pending=[], side=UP, px=D("0.65"), fee=D(0),
                                 qty_max=D("0.30"), min_qty=MIN)
    assert k is None and tr["why"] == "FLOOR_LOCKED"
    k, tr = W.wpr_complement_qty(qty=qty, cost=cost, pending=[], side=UP, px=D("0.65"), fee=D(0),
                                 qty_max=D("0.30"), min_qty=MIN, allow_locked=True)
    assert k == D("0.15") and D(tr["worst_after"]) == D("0.0575")
