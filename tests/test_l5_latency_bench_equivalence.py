"""Pure-performance optimizations (dev/l5-latency-bench) give identical outputs.

1. src/l5_sports_winwin_controller.worst_case (closed form) == worst_case_enumerated
   (the original 2**n corner enumeration), compared by repr, and the full decide()
   output is identical under either.
(The l5_payoff_optimizer memo half of 85072f41 is not carried: that module
is not on dev/sports-winwin-unified.)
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
