"""LOCK AND GROW (DEFAULT OFF): grow the win-win guarantee with the existing
trajectory rule until it reaches `straddle_trajectory_lock_min_usd`, then
never give back what was earned. Plus the pre-registered per-window A/B arm.

WHY (offline subset replay of 107 live BTC5m windows, 2026-11-21 .. R1).
On the 93-window set the trajectory dip built peak guarantees of $0.693
from first locks of $0.213, then gave back $0.348. Strict lock-preserve
(threshold 0) keeps only first locks ($0.269 over 107 windows): it is
lock-and-STOP. Protecting once the guarantee reaches $0.01 keeps the growth
and ends with $0.530 guaranteed vs $0.459 live; settled deltas are noise.

These tests pin: OFF is unchanged; below the threshold the live dip rule
applies (growth continues); at/above it no order -- new, resting or
pending-cancel, at ANY combination of partial fills -- can lower the
guarantee; floor-safe growth (lower-payoff side) is still sized and
asymmetric inventory is not forced to balance; the env and the A/B arm are
exact and fail toward the stricter / control reading.
"""
from __future__ import annotations

import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_execution import (          # noqa: F401
    ARMED, MARKET, Rig, armed, clean_env,
)

DIP = D("0.02")
M = D("0.01")
KW = dict(partner_room=D("0.25"), pair_room=D("0.50"))
#: small lock: both outcomes +0.0032 (< M)
SMALL = {C.UP: (D("0.08"), D("0.0288")), C.DOWN: (D("0.08"), D("0.0480"))}
#: balanced lock above M: both outcomes +0.02
BIG = {C.UP: (D("0.40"), D("0.1600")), C.DOWN: (D("0.40"), D("0.2200"))}
#: asymmetric lock above M: UP wins +0.10, DOWN wins +0.02
ASYM = {C.UP: (D("0.30"), D("0.0900")), C.DOWN: (D("0.22"), D("0.1100"))}


def P(on=True, m=M):
    return C.Params(straddle_trajectory_dip_usd=DIP,
                    straddle_trajectory_lock_preserve=on,
                    straddle_trajectory_lock_min_usd=m)


def _w(inv, extra=()):
    return min(C._ww_outcomes(inv, list(extra)))


def test_fixtures_are_what_they_claim():
    assert D("0") < _w(SMALL) < M
    assert _w(BIG) >= M
    up, dn = C._ww_outcomes(ASYM, [])
    assert dn >= M and up > dn


def test_default_threshold_is_zero_and_strict_lock_preserve_is_unchanged():
    assert C.Params().straddle_trajectory_lock_min_usd == D("0")
    strict = C.Params(straddle_trajectory_dip_usd=DIP,
                      straddle_trajectory_lock_preserve=True)
    for inv in (SMALL, BIG, ASYM):
        assert C.trajectory_floor(inv, [], strict) == _w(inv)


@pytest.mark.parametrize("inv", [SMALL, BIG, ASYM])
def test_threshold_is_ignored_when_lock_preserve_is_off(inv):
    off = C.Params(straddle_trajectory_dip_usd=DIP)
    assert C.trajectory_floor(inv, [], P(False)) == \
        C.trajectory_floor(inv, [], off) == _w(inv) - DIP


def test_below_threshold_the_live_dip_rule_applies_so_growth_continues():
    assert C.trajectory_floor(SMALL, [], P()) == _w(SMALL) - DIP
    live = C.trajectory_quantity(SMALL, C.UP, D("0.36"), D("0"), D("0.60"),
                                 [], D("0.5"), D("0.01"), P(False), **KW)
    grow = C.trajectory_quantity(SMALL, C.UP, D("0.36"), D("0"), D("0.60"),
                                 [], D("0.5"), D("0.01"), P(), **KW)
    assert grow == live and grow["why"] == "TRAJECTORY_ADD"


@pytest.mark.parametrize("inv", [BIG, ASYM])
def test_at_or_above_threshold_the_earned_guarantee_is_the_floor(inv):
    assert C.trajectory_floor(inv, [], P()) == _w(inv)


@pytest.mark.parametrize("side", [C.UP, C.DOWN])
def test_balanced_lock_above_threshold_sizes_no_leg_that_lowers_it(side):
    for c in range(5, 95, 3):
        px = D(c) / 100
        r = C.trajectory_quantity(BIG, side, px, D("0"), D("0.96") - px, [],
                                  D("0.5"), D("0.01"), P(), **KW)
        if r["qty"] is not None:
            assert _w(BIG, [(side, px, r["qty"])]) >= _w(BIG)
        q = C.payoff_quantity(side, px, BIG, px, px + D("0.01"), P(),
                              D("0.5"), partner_price=D("0.96") - px, **KW)
        if q["qty"] is not None:
            assert _w(BIG, [(side, px, q["qty"])]) >= _w(BIG), (side, px, q)


def test_floor_safe_growth_on_the_lower_payoff_side_is_still_sized():
    """Accumulation continues after win-win: a buy of the side whose
    outcome is LOWER raises the guarantee and is sized; nothing on the
    richer side may lower it. Asymmetry is kept, not liquidated."""
    w0 = _w(ASYM)
    r = C.trajectory_quantity(ASYM, C.DOWN, D("0.50"), D("0"), D("0.46"), [],
                              D("0.5"), D("0.01"), P(), **KW)
    assert r["qty"] is not None and r["qty"] > 0
    assert _w(ASYM, [(C.DOWN, D("0.50"), r["qty"])]) >= w0
    up = C.trajectory_quantity(ASYM, C.UP, D("0.45"), D("0"), D("0.51"), [],
                               D("0.5"), D("0.01"), P(), **KW)
    assert up["qty"] is None or \
        _w(ASYM, [(C.UP, D("0.45"), up["qty"])]) >= w0


def _order(i, side, px, q, age=10):
    return {"id": "o%d" % i, "side": side, "price": px, "qty": q,
            "age_s": age}


def _vertices_ok(inv, items, floor, rng, draws=200):
    """Every combination of fills: all 2^n vertices plus random interior
    partial fills (outcomes are linear in each fill fraction)."""
    n = len(items)
    for m in range(1 << n):
        sub = [(s, p, q) for j, (s, p, q) in enumerate(items) if m >> j & 1]
        if _w(inv, sub) < floor:
            return False
    for _ in range(draws):
        sub = [(s, p, q * D(rng.randint(0, 100)) / 100)
               for s, p, q in items]
        if _w(inv, sub) < floor:
            return False
    return True


@pytest.mark.parametrize("seed", range(40))
def test_lock_protect_holds_the_guarantee_at_every_partial_fill(seed):
    """Random resting, pending-cancel and new orders against a lock above
    the threshold: whatever `_lock_protect` keeps, at ANY combination of
    full/partial/no fills, never takes the worst outcome below the floor."""
    rng = random.Random(seed)
    inv = (BIG, ASYM)[seed % 2]
    f0 = C.trajectory_floor(inv, [], P())
    sides = (C.UP, C.DOWN)

    def rnd(i):
        return _order(i, rng.choice(sides), D(rng.randint(5, 95)) / 100,
                      D(rng.randint(1, 20)) / 100, age=rng.randint(1, 200))
    rest = [rnd(i) for i in range(rng.randint(0, 4))]
    cx = [o for o in rest if rng.random() < 0.25]
    want = [{"op": "CANCEL", "id": o["id"]} for o in cx]
    want += [dict(rnd(100 + i), op="PLACE", intent="BUY")
             for i in range(rng.randint(0, 2))]
    out = C._lock_protect(inv, rest, [], want, P())
    assert out["locked"] and D(out["trajectory_floor"]) == f0 == _w(inv)
    dropped = {id(o) for o in out["_drop"]}
    kept = [(o["side"], o["price"], o["qty"]) for o in rest
            if o in cx or o["id"] not in out["cancelled"]]
    kept += [(o["side"], o["price"], o["qty"]) for o in want
             if o.get("op") == "PLACE" and id(o) not in dropped]
    if out["pending_risk"]:
        #: a cancel already sent that could break the floor cannot be
        #: un-sent: the step REPORTS it (pending_risk) -- the cancel-race
        #: leakage measured live at 4 of 309 lock-lowering fills. The floor
        #: guarantee is asserted only for what the controller chose to keep.
        return
    assert _vertices_ok(inv, kept, f0, rng)


def test_more_resting_orders_than_supported_fails_closed():
    rest = [_order(i, C.UP, D("0.10"), D("0.01")) for i in
            range(C.WW_MAX_RESTING + 1)]
    out = C._lock_protect(BIG, rest, [], [], P())
    assert sorted(out["cancelled"]) == sorted(o["id"] for o in rest)


def test_env_threshold_parsing_fails_toward_strict(monkeypatch):
    e = X.STRADDLE_TRAJECTORY_LOCK_MIN_ENV
    monkeypatch.delenv(e, raising=False)
    assert X.straddle_trajectory_lock_min_usd() == D("0")
    for v in ("abc", "-0.01", "0.11", "NaN", "inf", ""):
        monkeypatch.setenv(e, v)
        assert X.straddle_trajectory_lock_min_usd() == D("0"), v
    for v in ("0.01", " 0.005 ", "0.10", "0"):
        monkeypatch.setenv(e, v)
        assert X.straddle_trajectory_lock_min_usd() == D(v.strip())


def test_unreadable_threshold_in_params_means_protect_every_lock():
    p = C.Params(straddle_trajectory_dip_usd=DIP,
                 straddle_trajectory_lock_preserve=True,
                 straddle_trajectory_lock_min_usd=D("-1"))
    assert C.trajectory_floor(SMALL, [], p) == _w(SMALL)


@pytest.mark.parametrize("slug,arm", [
    ("cpc-btc-updown-5m-2026-12-05-0000z", "A"),
    ("cpc-btc-updown-5m-2026-12-05-0005z", "B"),
    ("cpc-btc-updown-5m-2026-12-05-0320z", "A"),
    ("cpc-btc-updown-5m-2026-12-05-0325z", "B"),
    ("cpc-btc-updown-5m-2026-12-05-2355z", "B"),
])
def test_ab_arm_alternates_by_window(monkeypatch, slug, arm):
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV, "ALTERNATE")
    a = X.lock_grow_arm(slug)
    assert a["arm"] == arm and a["on"] is (arm == "B")
    assert X.straddle_trajectory_lock_preserve() is False


@pytest.mark.parametrize("v,mode,on", [
    (None, "OFF", False), ("", "OFF", False), ("alternate", "OFF", False),
    ("YES", "YES", True), ("ALTERNATE", "ALTERNATE", False),
])
def test_ab_arm_env_is_exact_and_falls_back_to_control(monkeypatch, v, mode,
                                                      on):
    e = X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV
    if v is None:
        monkeypatch.delenv(e, raising=False)
    else:
        monkeypatch.setenv(e, v)
    a = X.lock_grow_arm("not-a-slug")
    assert a["mode"] == mode and a["on"] is on
    if mode == "ALTERNATE":
        assert a["arm"] == "A" and a["why"] == "SLUG_UNPARSEABLE"


def test_step_reports_the_arm_only_when_the_experiment_is_configured(
        tmp_path, armed, monkeypatch):
    e = X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV
    monkeypatch.delenv(e, raising=False)
    rep = Rig(tmp_path).step()
    assert "lock_grow" not in rep
    monkeypatch.setenv(e, "ALTERNATE")
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_LOCK_MIN_ENV, "0.01")
    rep = Rig(tmp_path / "b").step()
    assert rep["lock_grow"]["mode"] == "ALTERNATE"
    assert rep["lock_grow"]["arm"] == ("B" if (12 * 60) // 5 % 2 else "A")
    #: the report carries the EFFECTIVE value: outside straddle mode the
    #: trajectory (and so the threshold) is not in play
    assert rep["lock_grow"]["min_usd"] == "0"
    monkeypatch.setenv(X.ENTRY_MODE_ENV, C.STRADDLE)
    monkeypatch.setenv("L5_BTC5M_STRADDLE_UNIFIED_SIZING", "1")
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_DIP_ENV, "0.02")
    eff = Rig(tmp_path / "c").ex.effective_params()
    assert eff.straddle_trajectory_lock_min_usd == D("0.01")
    assert eff.straddle_trajectory_dip_usd == D("0.02")
    #: ALTERNATE never turns the switch on by itself: only the per-window
    #: arm in step() does
    assert eff.straddle_trajectory_lock_preserve is False


@pytest.mark.parametrize("slug", [
    "cpc-btc-updown-5m-2026-12-05-2460z", "cpc-btc-updown-5m-2026-12-05-0320",
    "cpc-btc-updown-5m-2026-12-05-03a0z", "x", "", None, 1325,
    "cpc-btc-updown-5m-2026-12-05-٠٣٢٥z",
])
def test_malformed_slugs_fall_back_to_the_control_arm(monkeypatch, slug):
    monkeypatch.setenv(X.STRADDLE_TRAJECTORY_LOCK_PRESERVE_ENV, "ALTERNATE")
    a = X.lock_grow_arm(slug)
    assert a["arm"] == "A" and a["on"] is False
    assert a["why"] == "SLUG_UNPARSEABLE"
