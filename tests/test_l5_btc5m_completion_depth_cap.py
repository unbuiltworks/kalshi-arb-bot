"""COMPLETION DEPTH CAP (`Params.straddle_completion_max_depth_ticks`).

1. OFF IS IDENTICAL: None is byte-identical, with no report key.
2. ONLY REMOVES: with it on, no order is added, enlarged or repriced, and no
   cancel is withdrawn (400 random states, guard, cutoff and lock mixed in).
3. WHAT IT REMOVES: only non-recovery BUYs on the DEFICIT side priced more
   than k ticks below that side's bid; such resting orders are cancelled
   unless a cancel is already in flight or planned.
4. RECOVERY AND THE HEAVY SIDE ARE UNTOUCHED.
5. ENV: unset is off; bad values are 0, the strictest.
"""
from __future__ import annotations

import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_late_extend_cutoff import LOCK, _sig, _state
from tests.test_l5_btc5m_one_sided_control import inv, live_params, tup  # noqa


def _side_bid(book, s):
    return D(book["bid"]) if s == C.UP else 1 - D(book["ask"])


def _base(rng):
    b = dict(LOCK)
    if rng.random() < 0.5:
        b["straddle_no_avg_down_tol"] = D("0")
    if rng.random() < 0.3:
        b["straddle_extend_cutoff_s"] = 180.0
    return b


def test_off_is_identical_and_reports_nothing(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    rng = random.Random(21)
    for _ in range(150):
        kw = _state(rng)
        t = float(rng.randint(1, 268))
        base = _base(rng)
        a = C.decide(params=live_params(**base), t_in_window_s=t, **kw)
        b = C.decide(params=live_params(
            straddle_completion_max_depth_ticks=None, **base),
            t_in_window_s=t, **kw)
        assert a == b
        assert "completion_depth_cap" not in (a.get("evaluation") or {})


@pytest.mark.parametrize("k", [0, 3, 10])
def test_only_removes_and_only_deep_deficit_buys(k, monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    rng = random.Random(100 + k)
    changed = 0
    for n in range(400):
        kw = _state(rng)
        t = float(rng.randint(1, 268))
        base = _base(rng)
        off = C.decide(params=live_params(**base), t_in_window_s=t, **kw)
        on = C.decide(params=live_params(
            straddle_completion_max_depth_ticks=k, **base),
            t_in_window_s=t, **kw)
        q0, c0 = _sig(off)
        q1, c1 = _sig(on)
        assert set(q1) <= set(q0), n
        assert all(q1[key] <= q0[key] for key in q1), n
        assert c0 <= c1, n
        if (q0, c0) == (q1, c1):
            continue
        changed += 1
        held = tup(kw["inventory"])
        book = kw["book"]
        # every removed placement is a deep, non-recovery deficit-side buy
        for key, q in q0.items():
            if q1.get(key, D(0)) < q:
                s, px, reason = key
                o_ = C.DOWN if s == C.UP else C.UP
                assert reason != C.RECOVERY_REASON, n
                assert held[s][0] < held[o_][0], n
                assert D(px) < _side_bid(book, s) - k * D("0.01"), n
        # every cancel it adds is a deep, non-recovery deficit-side order
        added = c1 - c0
        rest = {o["id"]: o for o in kw["resting"]}
        for oid in added:
            o = rest[oid]
            s = o["side"]
            o_ = C.DOWN if s == C.UP else C.UP
            assert o.get("reason") != C.RECOVERY_REASON, n
            assert not o.get("cancel_pending"), n
            assert held[s][0] < held[o_][0], n
            assert D(o["price"]) < _side_bid(book, s) - k * D("0.01"), n
        ev = on["evaluation"]["completion_depth_cap"]
        assert ev["on"] is True and ev["max_depth_ticks"] == k
    assert changed > 0


def test_a_deep_resting_completion_is_cancelled_and_a_shallow_one_kept(
        monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    book = {"bid": "0.40", "ask": "0.41", "age_s": 0.1}   # DOWN bid 0.59
    held = inv("0.10", "0.040", "0", "0")                # deficit: DOWN
    rest = [{"id": "deep", "side": C.DOWN, "price": "0.45", "qty": "0.10",
             "age_s": 5.0, "reason": "STRADDLE_COMPLETION"},
            {"id": "rec", "side": C.DOWN, "price": "0.40", "qty": "0.05",
             "age_s": 5.0, "reason": C.RECOVERY_REASON}]
    kw = dict(book=book, inventory=held, resting=rest, p_up=None,
              p_source="VENUE_INDEX", p_age_s=1.0, last_fill_px={})
    r = C.decide(params=live_params(straddle_completion_max_depth_ticks=10,
                                    **LOCK), t_in_window_s=60.0, **kw)
    cx = {o["id"] for o in r["orders"] if o.get("op") == "CANCEL"}
    assert "deep" in cx and "rec" not in cx
    assert "deep" in r["evaluation"]["completion_depth_cap"]["cancelled"]
    for o in r["orders"]:
        if o.get("op", "PLACE") == "PLACE" and o.get("side") == C.DOWN \
                and o.get("reason") != C.RECOVERY_REASON:
            assert D(str(o["price"])) >= D("0.49")


def test_env(monkeypatch):
    for v, want in ((None, None), ("", None), ("10", 10), ("0", 0),
                    ("-1", 0), ("100", 0), ("x", 0), ("2.5", 0)):
        if v is None:
            monkeypatch.delenv(X.COMPLETION_DEPTH_ENV, raising=False)
        else:
            monkeypatch.setenv(X.COMPLETION_DEPTH_ENV, v)
        assert X.straddle_completion_max_depth_ticks() == want, v


def test_unreadable_param_is_the_strictest(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    rng = random.Random(77)
    for _ in range(80):
        kw = _state(rng)
        a = C.decide(params=live_params(
            straddle_completion_max_depth_ticks="junk", **LOCK),
            t_in_window_s=60.0, **kw)
        b = C.decide(params=live_params(
            straddle_completion_max_depth_ticks=0, **LOCK),
            t_in_window_s=60.0, **kw)
        assert _sig(a) == _sig(b)
