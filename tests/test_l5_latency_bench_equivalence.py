"""Pure-performance optimizations (dev/l5-latency-bench) give identical outputs.

1. src/l5_sports_winwin_controller.worst_case (closed form) == worst_case_enumerated
   (the original 2**n corner enumeration), compared by repr, and the full decide()
   output is identical under either.
2. src/l5_payoff_optimizer.scenarios (fill memo) == the original per-combination fill,
   compared by repr, and BTC5m decide() with Win-Win ON is identical over the Friday
   step fixtures.
"""
from __future__ import annotations

import copy
import random
import sys
from decimal import Decimal as D
from itertools import product
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "analysis/l5/latency_bench"))

from src import l5_payoff_optimizer as O  # noqa: E402
from src import l5_sports_winwin_controller as W  # noqa: E402

CFG = W.config({})


def _rand_state(r):
    pos = {s: D(r.choice([0, 0, 1, 5, 10, r.randint(0, 300) / 10])).quantize(D("0.1"))
           for s in W.SIDES}
    cost = {s: (pos[s] * D(r.randint(1, 99)) / 100).quantize(D(r.choice(["0.01", "0.0001", "1"])))
            for s in W.SIDES}
    out = [{"side": r.choice(W.SIDES), "px": D(r.randint(0, 99)) / 100,
            "qty": D(r.choice([0, 1, 5, r.randint(0, 60)])) / 10}
           for _ in range(r.randint(0, 11))]
    return pos, cost, out


def test_sports_worst_case_closed_form_identical_random():
    r = random.Random(20261208)
    for _ in range(6000):
        pos, cost, out = _rand_state(r)
        for cfg in (CFG, dict(CFG, maker_theta=D("0.0695"))):
            a = W.worst_case(pos, cost, out, cfg)
            b = W.worst_case_enumerated(pos, cost, out, cfg)
            assert repr(a) == repr(b), (pos, cost, out)


def test_sports_decide_identical_over_historical_fixtures(monkeypatch):
    import latency_fixtures as FX
    cases = FX.sports_fixtures(max_outstanding=8)
    fast = [W.decide(p, c, **copy.deepcopy(kw)) for p, c, kw in cases]
    monkeypatch.setattr(W, "worst_case", W.worst_case_enumerated)
    slow = [W.decide(p, c, **copy.deepcopy(kw)) for p, c, kw in cases]
    assert repr(fast) == repr(slow)


def _scenarios_original(legs, orders, fee_fn=O.no_fee, increment=1, max_scenarios=4096):
    legs, orders = list(legs), list(orders)
    n = O._check([l.contract for l in legs] + [o.contract for o in orders])
    inc = O._d(increment)
    grids = []
    for o in orders:
        top = min(o.qty, O.executable_depth(o))
        g = [O.ZERO] + [inc * k for k in range(1, int(top // inc) + 1)]
        if top > g[-1]:
            g.append(top)
        grids.append(g)
    size = 1
    for g in grids:
        size *= len(g)
    exhaustive = size <= max_scenarios
    if not exhaustive:
        grids = [[g[0], g[-1]] if len(g) > 1 else g for g in grids]
    out = []
    for combo in product(*grids):
        ls = list(legs)
        for o, q in zip(orders, combo):
            got, cost, _ = O.fill(o, q, fee_fn)
            if got > 0:
                ls.append(O.Leg(o.contract, got, cost))
        vec = O.payoff_vector(ls, n)
        out.append(dict(fills=combo, vector=vec, floor=O.floor(vec)))
    fl = [s['floor'] for s in out]
    return dict(outcomes=out, worst_floor=min(fl), best_floor=max(fl), exhaustive=exhaustive,
                basis=O.MODELED)


def test_payoff_scenarios_memo_identical(monkeypatch):
    r = random.Random(7)
    yes = O.Contract("YES", "x", (1, 0))
    no = O.Contract("NO", "x", (0, 1))
    fee_fn = O.linear_fee(maker_rate="0", taker_rate="0.0695")
    for _ in range(400):
        legs = [O.Leg(r.choice([yes, no]), D(r.randint(1, 50)) / 10, D(r.randint(0, 300)) / 100)
                for _ in range(r.randint(0, 3))]
        orders = []
        for _ in range(r.randint(0, 4)):
            c = r.choice([yes, no])
            px = D(r.randint(1, 99)) / 100
            if r.random() < 0.5:
                orders.append(O.Order(c, D(r.randint(1, 40)) / 10, "maker", px))
            else:
                orders.append(O.Order(c, D(r.randint(1, 40)) / 10, "taker", px,
                                      depth=[(px - D("0.01"), D("1.3")), (px, D("2"))]))
        inc = r.choice(["0.1", "0.5", "1"])
        assert repr(O.scenarios(legs, orders, fee_fn, inc)) == \
            repr(_scenarios_original(legs, orders, fee_fn, inc))


def test_btc5m_decide_winwin_on_identical_over_friday_steps(monkeypatch):
    import latency_fixtures as FX
    from src import l5_btc5m_controller as C
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(C.WINWIN_ENV, "ON")
    monkeypatch.setenv(C.WINWIN_PROPOSE_ENV, "ON")
    cases = FX.btc5m_fixtures()
    fast = [C.decide(**copy.deepcopy(k)) for k in cases]
    monkeypatch.setattr(O, "scenarios", _scenarios_original)
    slow = [C.decide(**copy.deepcopy(k)) for k in cases]
    assert repr(fast) == repr(slow)
