"""Research sizing (#259): OPEN_WORSTCASE / PROFIT_INTERVAL / PROFIT_RESERVE. Default unset = no change.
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


def test_profit_interval_clips_complement_to_positive_floor():
    qty, cost, fills = _owner_state()
    env = {W.PROFIT_INTERVAL_ENV: "ON"}
    px = {UP: D("0.65"), DOWN: D("0.30")}
    q, tr = rs(env, qty=qty, cost=cost, fills=fills, px=px, flat=False, q0={UP: D(30), DOWN: D(0)})
    assert q[UP] == D("23.84") and tr["profit_interval"][UP]["class"] == "POSITIVE_FLOOR"
    assert min(W.payoffs(dict(qty, UP=qty[UP] + q[UP]), dict(cost, UP=cost[UP] + q[UP] * D("0.65"))).values()) > 0
    q, _ = rs(env, qty=qty, cost=cost, fills=fills, px=px, flat=False, q0={UP: D(15), DOWN: D(0)})
    assert q[UP] == D(15)                                         # inside the interval: unchanged
    # a losing position: no positive interval -> unchanged, labelled loss reduction only
    q, tr = rs(env, qty={UP: D("0.5"), DOWN: D(0)}, cost={UP: D("0.45"), DOWN: D(0)}, fills=[(UP, D("0.5"), D("0.45"))],
               px={UP: D("0.10"), DOWN: D("0.61")}, flat=False, q0={UP: D(0), DOWN: D("0.5")})
    assert q[DOWN] == D("0.5") and tr["profit_interval"][DOWN]["class"] == "LOSS_REDUCTION"


def test_reserve_ratchets_and_covers_every_fill_subset():
    env = {W.PROFIT_RESERVE_ENV: "0.5"}
    # after the opening 100/100 (+5 each outcome, high water 5): secured 2.5; both quotes at their worst
    qty, cost = {UP: D(100), DOWN: D(100)}, {UP: D(47), DOWN: D(48)}
    fills = [(UP, D(100), D(47)), (DOWN, D(100), D(48))]
    px = {UP: D("0.40"), DOWN: D("0.40")}
    q, tr = rs(env, qty=qty, cost=cost, fills=fills, px=px, flat=False, q0={UP: D(20), DOWN: D(20)})
    assert D(tr["reserve"]["secured"]) == D("2.5")
    pend = [(UP, q[UP], px[UP], D(0)), (DOWN, q[DOWN], px[DOWN], D(0))]
    assert min(W.reserved(qty, cost, pend).values()) >= D("2.5") and q[UP] < 20
    # the owner's DOWN adds pulled the UP outcome to 0.5 (< secured): an add that lowers it further is
    # refused, the UP complement that raises it is kept
    qty, cost, fills = _owner_state()
    q, tr = rs(env, qty=qty, cost=cost, fills=fills, px={UP: D("0.65"), DOWN: D("0.10")}, flat=False,
               q0={UP: D(15), DOWN: D(5)})
    assert q == {UP: D(15), DOWN: D(0)}
    # no positive high water yet: nothing is secured, quotes unchanged
    q, tr = rs(env, flat=False, fills=[(UP, D("0.5"), D("0.175"))], qty={UP: D("0.5"), DOWN: D(0)},
               cost={UP: D("0.175"), DOWN: D(0)})
    assert q == {UP: D("0.50"), DOWN: D("0.50")}


# ---------------------------------------------------------------------- executor level (production path)
ARMS = {"off": {}, "worstcase": {W.OPEN_WORSTCASE_ENV: "0.20"}, "interval": {W.PROFIT_INTERVAL_ENV: "ON"},
        "reserve50": {W.PROFIT_RESERVE_ENV: "0.5"}}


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
