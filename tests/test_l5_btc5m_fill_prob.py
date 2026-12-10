"""Fill-probability estimator (L5_BTC5M_FILL_PROB_LOG, default OFF):
classification, monotonicity, horizon/time-left bounds, fit recovery,
and that the hybrid executor's orders are identical with the flag on."""
from __future__ import annotations

import copy
import math
import random
import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_fill_prob as FP
from src import l5_btc5m_hybrid_exec as HX

FLAT = {"UP": {"qty": "0", "cost": "0"}, "DOWN": {"qty": "0", "cost": "0"}}
BOOK = {"bid": "0.40", "ask": "0.44", "age_s": 0.1, "bid_shares": "500",
        "ask_shares": "300", "t_in_window_s": 100}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    for k in (HX.FLAG_ENV, HX.POLICY_ENV, FP.FLAG_ENV):
        monkeypatch.delenv(k, raising=False)


def test_default_off():
    assert FP.enabled({}) is False
    assert FP.enabled({FP.FLAG_ENV: ""}) is False
    assert FP.enabled({FP.FLAG_ENV: "0"}) is False
    assert FP.enabled({FP.FLAG_ENV: "1"}) is True


def test_ticks_behind_and_class_mirror_down():
    assert FP.ticks_behind("UP", "0.40", "0.40", "0.44") == 0
    assert FP.ticks_behind("UP", "0.38", "0.40", "0.44") == 2
    assert FP.ticks_behind("UP", "0.41", "0.40", "0.44") == -1
    # DOWN own bid = 1 - 0.44 = 0.56
    assert FP.ticks_behind("DOWN", "0.55", "0.40", "0.44") == 1
    assert FP.classify(1) == "PASSIVE"
    assert FP.classify(0) == "COMPETITIVE"
    assert FP.classify(-1) == "COMPETITIVE"
    assert FP.classify(None) == "UNKNOWN"
    assert FP.ticks_behind("UP", None, "0.4", "0.44") is None
    assert FP.ticks_behind("X", "0.4", "0.4", "0.44") is None


def test_passive_is_less_likely_and_bounds():
    at = FP.p_fill(ticks_behind=0, time_left_s=200)
    behind = FP.p_fill(ticks_behind=3, time_left_s=200)
    assert 0.0 <= behind < at <= 1.0
    assert FP.p_fill(ticks_behind=0, time_left_s=0) == 0.0
    assert FP.p_fill(ticks_behind=0, horizon_s=0) == 0.0
    # longer horizon never lowers the probability
    assert FP.p_fill(ticks_behind=2, horizon_s=60) >= FP.p_fill(ticks_behind=2, horizon_s=10)


def test_estimate_never_raises_on_garbage():
    out = FP.estimate("UP", "x", bid=None, ask="nan")
    assert out["p_fill"] is None and out["class"] == "UNKNOWN"
    out = FP.estimate("UP", "0.40", bid="0.40", ask="0.44", queue_ahead="bad",
                      time_left_s=None, touch_change_rate=float("inf"))
    assert 0.0 <= out["p_fill"] <= 1.0


def test_fit_recovers_passive_penalty():
    rnd = random.Random(3)
    recs = []
    for _ in range(600):
        tb = rnd.choice([0, 0, 1, 3, 6])
        lam = math.exp(-1.0 - 3.0 * min(tb, 10) / 10)
        t = rnd.expovariate(lam)
        cens = rnd.uniform(1, 60)
        recs.append({"ticks_behind": tb, "queue_ahead": 270, "spread_ticks": 1,
                     "time_left_s": 200, "touch_change_rate": 0.2,
                     "duration_s": min(t, cens), "filled": int(t <= cens)})
    c = FP.fit(recs, ridge=0.01)
    assert c["passive_dist"] < -2.0


def test_touch_rate():
    tr = FP.TouchRate(30)
    assert tr.rate("UP") is None
    for t, b in ((0, "0.40"), (5, "0.41"), (10, "0.41"), (15, "0.42")):
        tr.observe(t, b, "0.45")
    assert tr.rate("UP") == pytest.approx(2 / 15)
    assert tr.rate("DOWN") == 0.0


def _run(env_extra):
    r = {"action": "X", "why": "X", "evaluation": {},
         "orders": [C._place("UP", D("0.40"), D("0.10"), "STRADDLE"),
                    C._place("DOWN", D("0.55"), D("0.10"), "STRADDLE")]}
    env = {HX.FLAG_ENV: "A", **env_extra}
    return HX.apply(copy.deepcopy(r), book=dict(BOOK), inventory=FLAT, resting=[],
                    p_up="0.50", loss_room_usd="0.2421",
                    params=types.SimpleNamespace(taker_completion_only=False),
                    env=env, taker_cfg={})


def test_hybrid_orders_identical_with_flag_on_and_trace_annotated():
    off, on = _run({}), _run({FP.FLAG_ENV: "1"})
    assert off["orders"] == on["orders"]
    assert all("fill_prob" not in t for t in off["hybrid_exec"]["orders"])
    ann = [t["fill_prob"] for t in on["hybrid_exec"]["orders"] if "fill_prob" in t]
    assert ann and all(a["class"] in ("PASSIVE", "COMPETITIVE") for a in ann)
    assert all(0.0 <= a["p_fill"] <= 1.0 for a in ann)


def test_hybrid_off_untouched_by_flag():
    r = {"action": "X", "why": "X", "evaluation": {},
         "orders": [C._place("UP", D("0.40"), D("0.10"), "STRADDLE")]}
    out = HX.apply(copy.deepcopy(r), book=dict(BOOK), inventory=FLAT, resting=[],
                   p_up="0.5", loss_room_usd="0.2", env={FP.FLAG_ENV: "1"})
    assert out == r
