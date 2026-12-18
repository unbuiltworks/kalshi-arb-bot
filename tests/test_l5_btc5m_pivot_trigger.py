"""WIN-WIN PIVOT trigger (L5_BTC5M_PIVOT_TRIGGER, default off), from live 2026-12-18 STEP books."""
from decimal import Decimal as D

from src import l5_btc5m_maker_hybrid as MH

CFG = {"fb_move_ticks": 20, "fb_wait_s": 30}   # the live campaign's configured trigger


def _trig(book, ref, elapsed, env):
    trig, doc = MH.fallback_trigger(cfg=CFG, book=book, light="UP", resting_px=[D(ref)],
                                    elapsed_s=D(elapsed))
    pv = MH.pivot_trigger(MH.pivot_trigger_on(env), doc.get("moved_ticks"))
    return trig, pv, doc


def test_0530_flag_off_waits_as_live():
    # t 7.73 s: DOWN 1@0.75 filled; UP 0.24/0.26; seed reference bid 0.19
    trig, pv, doc = _trig({"bid": "0.24", "ask": "0.26"}, "0.19", "0.03", {})
    assert doc["moved_ticks"] == 5 and not trig and not pv


def test_0530_pivot_opens_trigger_while_plan_inside_limits():
    trig, pv, _ = _trig({"bid": "0.24", "ask": "0.26"}, "0.19", "0.03", {MH.PIVOT_TRIGGER_ENV: "ON"})
    assert not trig and pv
    # the cost check is separate and unchanged: 0.75 + 0.26 + fee 0.02 = 1.03 all-in, loss 0.03/ct <= 0.08
    heavy, ask, fee = D("0.75"), D("0.26"), D("0.02")
    assert heavy + ask + fee - 1 <= D("0.08") and heavy + ask + fee <= D("1.15")
    # settlement vector after completion vs held: worst -0.75 -> -0.03
    assert min(1 - (heavy + ask + fee), 1 - (heavy + ask + fee)) == D("-0.03")


def test_pivot_not_open_while_maker_still_at_touch():
    trig, pv, doc = _trig({"bid": "0.19", "ask": "0.20"}, "0.19", "1", {MH.PIVOT_TRIGGER_ENV: "ON"})
    assert doc["moved_ticks"] == 0 and not trig and not pv


def test_0535_unchanged_already_crossed_by_move():
    # t 21.42 s: DOWN 1@0.34 filled; UP 0.66/0.67; reference 0.38 -> moved 28 >= 20 (live: CROSS)
    for env in ({}, {MH.PIVOT_TRIGGER_ENV: "ON"}):
        trig, _, doc = _trig({"bid": "0.66", "ask": "0.67"}, "0.38", "0.02", env)
        assert trig and doc["moved_ticks"] == 28


def test_flag_exact_and_unknown_move():
    assert not MH.pivot_trigger_on({MH.PIVOT_TRIGGER_ENV: "on"})
    assert not MH.pivot_trigger(True, None) and not MH.pivot_trigger(True, True)


def test_pivot_threshold_respects_opening_touch_cap():
    from src import l5_btc5m_maker_hybrid as MH
    env = {"L5_BTC5M_WW_OPEN_TOUCH_TICKS": "2"}
    assert MH.pivot_min_ticks(env) == 3
    assert not MH.pivot_trigger(True, 2, env)   # resting 2 below bid by design: not a lost touch
    assert MH.pivot_trigger(True, 3, env)
    assert MH.pivot_min_ticks({}) == 1
    assert MH.pivot_min_ticks({"L5_BTC5M_WW_OPEN_TOUCH_TICKS": "9"}) == 1
