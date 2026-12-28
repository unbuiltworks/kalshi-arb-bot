"""L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS: opening legs k ticks below the bid.

A MEASUREMENT PROBE, default off. k in 1..3 moves ONLY opening legs -- book-
relative straddle legs placed while the window holds no inventory on either
side -- to k ticks below that side's own bid, post-only, from the same
dollar clip. Unset, empty, 0, unreadable or out of range is 0 and changes
nothing. L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM=ALTERNATE applies it only in odd
5-minute windows (the NO_AVG_DOWN_ARM pattern) and the STEP report carries
the arm and the offset actually applied.
"""
from __future__ import annotations

import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from tests.test_l5_btc5m_execution import (   # noqa: F401
    armed, clean_env)
from tests.test_l5_btc5m_one_sided_control import live_params

TICK = D("0.01")
R2 = dict(straddle_unified_sizing=True, straddle_trajectory_dip_usd=D("0.02"),
          straddle_trajectory_lock_preserve=True,
          straddle_trajectory_lock_min_usd=D("0.01"),
          straddle_max_completed_pair_cost=D("0.96"))


@pytest.fixture(autouse=True)
def controller_on(clean_env, monkeypatch):
    """After the executor module's env scrub: `decide` needs the switch."""
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")


def canon(o):
    return json.dumps(o, sort_keys=True, default=str)


def run(state, **kw):
    return C.decide(params=live_params(**dict(R2, **kw)), **state)


def inv(up=("0", "0"), down=("0", "0")):
    return {"UP": {"qty": up[0], "cost": up[1]},
            "DOWN": {"qty": down[0], "cost": down[1]}}


def leg(side, price, qty, age=5.0, oid=None):
    return {"id": oid or "%s-%s" % (side, price), "side": side,
            "price": D(price), "qty": D(qty), "age_s": age,
            "reason": "STRADDLE_LEG", "intent": "BUY"}


def legs(res, side=None):
    return [o for o in res["orders"] if o.get("op", "PLACE") == "PLACE"
            and o.get("reason") == "STRADDLE_LEG"
            and (side is None or o["side"] == side)]


def states(seed=7, n=600, flat=None):
    """Random book/inventory/resting states inside the live envelope."""
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        bid = D(rng.randint(1, 97)) / 100
        ask = bid + D(rng.choice((1, 1, 1, 2, 3))) / 100
        if ask > D("0.99"):
            continue
        is_flat = rng.random() < 0.5 if flat is None else flat
        if is_flat:
            iv = inv()
        else:
            qu = D(rng.choice((0, 0, 5, 10, 20))) / 100
            qd = D(rng.choice((0, 5, 10, 20))) / 100
            if qu == 0 and qd == 0:
                qd = D("0.10")
            iv = inv((str(qu), str((qu * bid).quantize(D("0.0001")))),
                     (str(qd), str((qd * (1 - ask)).quantize(D("0.0001")))))
        rest = []
        if rng.random() < 0.4:
            side = rng.choice(("UP", "DOWN"))
            own = bid if side == "UP" else 1 - ask
            px = own - D(rng.choice((0, 1, 2, 3))) / 100
            if px >= D("0.01"):
                rest.append(leg(side, str(px), "0.10",
                                age=rng.choice((5.0, 60.0, 250.0))))
        out.append(dict(book={"bid": bid, "ask": ask, "age_s": 0.1},
                        t_in_window_s=float(rng.randint(5, 290)),
                        inventory=iv, resting=rest, p_up=None,
                        p_source="VENUE_INDEX", p_age_s=1.0))
    return out


# ------------------------------------------------------------- 1. parsing

@pytest.mark.parametrize("raw,exp", [
    (None, 0), ("", 0), ("  ", 0), ("0", 0), ("1", 1), ("2", 2), ("3", 3),
    (" 2 ", 2), ("4", 0), ("-1", 0), ("2.0", 0), ("02", 0), ("two", 0),
    ("+2", 0), ("1e0", 0), ("９", 0)])
def test_env_reader_accepts_only_0_to_3(monkeypatch, raw, exp):
    if raw is None:
        monkeypatch.delenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, raising=False)
    else:
        monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, raw)
    assert X.straddle_open_offset_ticks() == exp


@pytest.mark.parametrize("bad", [True, False, -1, 4, 7, 2.0, "2", None,
                                 D("2")])
def test_a_params_value_outside_0_to_3_is_0(bad):
    p = live_params(straddle_open_offset_ticks=bad)
    assert C._open_offset_ticks(p) == 0


def test_default_param_is_off():
    assert C.Params().straddle_open_offset_ticks == 0


def test_effective_params_carry_the_env_value(monkeypatch, tmp_path):
    from tests.test_l5_btc5m_execution import Rig
    monkeypatch.setenv(X.ENTRY_MODE_ENV, "STRADDLE")
    for raw, exp in ((None, 0), ("2", 2), ("9", 0)):
        if raw is None:
            monkeypatch.delenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV,
                               raising=False)
        else:
            monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, raw)
        ex = Rig(tmp_path / str(raw)).ex
        assert ex.effective_params().straddle_open_offset_ticks == exp


# ---------------------------------------------------------------- 2. arms

def test_arm_is_off_unless_the_offset_is_configured(monkeypatch):
    monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_ARM_ENV, "ALTERNATE")
    for raw in (None, "", "0", "5", "x"):
        if raw is None:
            monkeypatch.delenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV,
                               raising=False)
        else:
            monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, raw)
        assert X.open_offset_arm("cpc-btc-updown-5m-2026-12-06-1505z") == {
            "mode": "OFF", "arm": None, "on": False, "ticks": 0}


def test_arm_alternates_by_window_and_falls_back_to_control(monkeypatch):
    monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, "2")
    monkeypatch.delenv(X.STRADDLE_OPEN_OFFSET_ARM_ENV, raising=False)
    base = "cpc-btc-updown-5m-2026-12-06-"
    assert X.open_offset_arm(base + "1500z") == {
        "mode": "ON", "arm": "T", "on": True, "ticks": 2}
    for v in ("alternate", "YES", "ALTERNATE ", " ALTERNATE"):
        monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_ARM_ENV, v)
        exp = v.strip() == "ALTERNATE"
        assert (X.open_offset_arm(base + "1500z")["mode"]
                == "ALTERNATE") is exp
    monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_ARM_ENV, "ALTERNATE")
    got = [X.open_offset_arm(base + hhmm + "z")
           for hhmm in ("1500", "1505", "1510", "1515", "2355")]
    assert [g["arm"] for g in got] == ["C", "T", "C", "T", "T"]
    assert [g["window_index"] for g in got] == [180, 181, 182, 183, 287]
    assert all(g["ticks"] == 2 for g in got)
    bad = X.open_offset_arm("not-a-slug")
    assert bad["arm"] == "C" and bad["on"] is False \
        and bad["why"] == "SLUG_UNPARSEABLE"
    #: the same parity as the no-averaging-down arm: T windows are G windows
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_TOL_ENV, "0")
    monkeypatch.setenv(X.STRADDLE_NO_AVG_DOWN_ARM_ENV, "ALTERNATE")
    for hhmm in ("1500", "1505", "2200", "2205"):
        m = base + hhmm + "z"
        assert X.open_offset_arm(m)["on"] == X.no_avg_down_arm(m)["on"]


# --------------------------------------------- 3. off is byte-identical

@pytest.mark.parametrize("off", [0, 7, -2, True, "2"])
def test_off_or_invalid_is_byte_identical_to_the_default(off):
    for s in states(seed=11, n=400):
        assert canon(run(s, straddle_open_offset_ticks=off)) \
            == canon(run(s)), s


def test_off_report_carries_no_new_key():
    for s in states(seed=12, n=100, flat=True):
        assert "open_offset" not in run(s)["evaluation"]


# ------------------------------------------- 4. only opening legs move

@pytest.mark.parametrize("k", [1, 2, 3])
def test_in_position_every_decision_is_identical(k):
    """Any inventory on either side: extensions, completions, recovery,
    guards, the lock and every cap see exactly the k=0 decision; only the
    reporting key differs."""
    n = 0
    for s in states(seed=13, n=600, flat=False):
        a, b = run(s), run(s, straddle_open_offset_ticks=k)
        rep = b["evaluation"].pop("open_offset")
        assert rep["applied"] is False and rep["ticks_applied"] == 0
        assert canon(a) == canon(b), s
        n += 1
    assert n > 400


def test_in_position_with_the_guard_and_evaluator_is_identical():
    kw = dict(straddle_no_avg_down_tol=D("0"), action_eval=True)
    for s in states(seed=14, n=120, flat=False):
        s = dict(s, last_fill_px={"UP": s["book"]["bid"]})
        a = run(s, **kw)
        b = run(s, straddle_open_offset_ticks=2, **kw)
        b["evaluation"].pop("open_offset")
        assert canon(a) == canon(b)


@pytest.mark.parametrize("k", [1, 2, 3])
def test_flat_opening_legs_rest_k_ticks_below_and_never_above_the_bid(k):
    moved = 0
    for s in states(seed=15, n=600, flat=True):
        a, b = run(s), run(s, straddle_open_offset_ticks=k)
        bid, ask = s["book"]["bid"], s["book"]["ask"]
        rep = b["evaluation"]["open_offset"]
        assert rep["flat"] is True and rep["ticks_applied"] == k
        for o in legs(b):
            own = bid if o["side"] == "UP" else 1 - ask
            assert o["price"] <= own - k * TICK
            assert o["price"] < own
            assert o["post_only"] is True
            #: same dollar clip: notional never above it
            assert o["qty"] * o["price"] <= D("0.05")
        pa = {o["side"]: o["price"] for o in legs(a)}
        pb = {o["side"]: o["price"] for o in legs(b)}
        for side in pb:
            if side in pa:
                assert pb[side] == pa[side] - k * TICK
                moved += 1
        #: the offset can REMOVE an opening leg (an unmakeable deep price),
        #: never add one
        assert set(pb) <= set(pa) or not pa
        assert len(legs(b)) <= max(len(legs(a)), 2)
    assert moved > 100


def test_a_worked_flat_example():
    s = dict(book={"bid": D("0.48"), "ask": D("0.50"), "age_s": 0.1},
             t_in_window_s=30.0, inventory=inv(), resting=[], p_up=None,
             p_source="VENUE_INDEX", p_age_s=1.0)
    a, b = run(s), run(s, straddle_open_offset_ticks=2)
    assert {(o["side"], o["price"]) for o in legs(a)} == {
        ("UP", D("0.48")), ("DOWN", D("0.50"))}
    assert {(o["side"], o["price"]) for o in legs(b)} == {
        ("UP", D("0.46")), ("DOWN", D("0.48"))}
    assert b["evaluation"]["open_offset"] == {
        "ticks": 2, "flat": True, "applied": True, "ticks_applied": 2,
        "touch": {"UP": "0.48", "DOWN": "0.50"},
        "rung": {"UP": "0.46", "DOWN": "0.48"}}


def test_one_sided_inventory_leaves_the_completion_at_its_k0_price():
    """UP held, DOWN empty: the DOWN leg is a COMPLETION, not an opening
    leg, so it is exactly where it is with k=0."""
    s = dict(book={"bid": D("0.48"), "ask": D("0.50"), "age_s": 0.1},
             t_in_window_s=60.0, inventory=inv(("0.10", "0.046")),
             resting=[], p_up=None, p_source="VENUE_INDEX", p_age_s=1.0)
    a, b = run(s), run(s, straddle_open_offset_ticks=3)
    b["evaluation"].pop("open_offset")
    assert canon(a) == canon(b)


def test_an_offset_below_the_price_floor_withholds_the_leg():
    s = dict(book={"bid": D("0.02"), "ask": D("0.03"), "age_s": 0.1},
             t_in_window_s=30.0, inventory=inv(), resting=[], p_up=None,
             p_source="VENUE_INDEX", p_age_s=1.0)
    b = run(s, straddle_open_offset_ticks=2)
    assert b["evaluation"]["open_offset"]["rung"]["UP"] is None
    assert not legs(b, "UP")


def test_a_touch_leg_resting_while_flat_is_requoted_down():
    """A leg at the touch with k=2 now sits 2 ticks above its target: the
    requote rule (price above target) cancels it, the same rule that
    cancels any leg left above its target."""
    s = dict(book={"bid": D("0.48"), "ask": D("0.50"), "age_s": 0.1},
             t_in_window_s=30.0, inventory=inv(),
             resting=[leg("UP", "0.48", "0.10", oid="u1")], p_up=None,
             p_source="VENUE_INDEX", p_age_s=1.0)
    a, b = run(s), run(s, straddle_open_offset_ticks=2)
    cx = lambda r: [o for o in r["orders"] if o.get("op") == "CANCEL"]
    assert not cx(a)
    assert [o.get("id") or o.get("order_id") for o in cx(b)] == ["u1"]


@pytest.mark.parametrize("k", [1, 2, 3])
def test_caps_and_limits_in_the_report_are_unchanged(k):
    """Nothing the offset touches is a cap: the side, unmatched, window-loss,
    exposure and pair limits the step reports are the k=0 values."""
    for s in states(seed=16, n=200, flat=True):
        a, b = run(s), run(s, straddle_open_offset_ticks=k)
        ea, eb = a["evaluation"], b["evaluation"]
        assert ea["entry"].get("cap_usd") == eb["entry"].get("cap_usd")
        assert ea["book_relative"]["pair_ceiling"] \
            == eb["book_relative"]["pair_ceiling"]
        assert ea.get("completion_reserve", {}).get("ceiling") \
            == eb.get("completion_reserve", {}).get("ceiling")
    p0, p2 = live_params(**R2), live_params(**dict(
        R2, straddle_open_offset_ticks=k))
    for f in ("clip_usd", "max_exposure_usd", "straddle_max_side_usd",
              "straddle_max_unmatched_usd", "straddle_max_window_loss_usd",
              "straddle_pair_ceiling", "straddle_max_completed_pair_cost",
              "taker_allowed", "completion_cross_enabled",
              "straddle_recovery_mode", "straddle_below_ticks",
              "straddle_join_ticks"):
        assert getattr(p0, f) == getattr(p2, f)


# ------------------------------------------- 5. executor and STEP report

def _exec_env(monkeypatch):
    monkeypatch.setenv(X.ENTRY_MODE_ENV, "STRADDLE")


@pytest.fixture
def ex_rig(tmp_path, monkeypatch, armed):
    from tests.test_l5_btc5m_execution import Rig
    _exec_env(monkeypatch)

    def make(name):
        return Rig(tmp_path / name, params=live_params())
    return make


def test_executor_off_sends_touch_and_reports_no_arm(ex_rig, monkeypatch):
    monkeypatch.delenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, raising=False)
    r = ex_rig("off")
    rep = r.step(bid="0.48", ask="0.50")
    assert "open_offset_arm" not in rep
    assert sorted(r.sent()) == [("DOWN", D("0.50"), D("0.10")),
                                ("UP", D("0.48"), D("0.10"))]


def test_executor_on_sends_k_below_and_reports_it(ex_rig, monkeypatch):
    monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, "2")
    monkeypatch.delenv(X.STRADDLE_OPEN_OFFSET_ARM_ENV, raising=False)
    r = ex_rig("on")
    rep = r.step(bid="0.48", ask="0.50")
    assert rep["open_offset_arm"] == {"mode": "ON", "arm": "T", "on": True,
                                      "ticks": 2, "ticks_applied": 2,
                                      "flat": True}
    assert sorted(r.sent()) == [("DOWN", D("0.48"), D("0.10")),
                                ("UP", D("0.46"), D("0.10"))]


def test_executor_control_window_runs_at_the_touch(ex_rig, monkeypatch):
    """12:00Z is window index 144 (even): arm C, offset 0 for the step."""
    monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, "2")
    monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_ARM_ENV, "ALTERNATE")
    r = ex_rig("alt")
    rep = r.step(bid="0.48", ask="0.50")
    assert rep["open_offset_arm"]["arm"] == "C"
    assert rep["open_offset_arm"]["window_index"] == 144
    assert rep["open_offset_arm"]["ticks_applied"] == 0
    assert rep["open_offset_arm"]["flat"] is True
    assert sorted(r.sent()) == [("DOWN", D("0.50"), D("0.10")),
                                ("UP", D("0.48"), D("0.10"))]


def test_executor_in_position_reports_not_flat_and_applies_nothing(
        ex_rig, monkeypatch):
    """After an opening fill the next step is in position: ticks_applied 0,
    flat False, and the step's orders are the k=0 orders."""
    monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, "2")
    monkeypatch.delenv(X.STRADDLE_OPEN_OFFSET_ARM_ENV, raising=False)
    r = ex_rig("pos")
    r.step(bid="0.48", ask="0.50")
    up = [oid for oid, i in r.venue.by_oid.items() if i["side"] == "UP"]
    r.venue.fill(up[0])
    r.tick(5)
    rep = r.step(bid="0.48", ask="0.50", t=35.0)
    assert rep["open_offset_arm"]["flat"] is False
    assert rep["open_offset_arm"]["ticks_applied"] == 0


def _run_session(tmp_path, monkeypatch, raw):
    from src import l5_btc5m_runner as RUN
    from tests.test_l5_btc5m_runner import Rig as RunRig
    if raw is None:
        monkeypatch.delenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, raising=False)
    else:
        monkeypatch.setenv(X.STRADDLE_OPEN_OFFSET_TICKS_ENV, raw)
    monkeypatch.delenv(RUN.STEP_LOG_EVAL_ENV, raising=False)
    rig = RunRig(tmp_path, monkeypatch, fill_at={12.0: ("v1", "0.05")},
                 venue_kw={"fee": "0", "settle_px": "1"})
    rig.session.run()
    return rig


def _strip(e):
    return {k: v for k, v in e.items() if k not in ("utc", "open_offset_arm")}


def test_step_line_is_unchanged_when_off_and_carries_the_arm_when_on(
        tmp_path, monkeypatch):
    off = _run_session(tmp_path / "off", monkeypatch, None)
    zero = _run_session(tmp_path / "zero", monkeypatch, "0")
    bad = _run_session(tmp_path / "bad", monkeypatch, "7")
    a = off.kinds("L5_BTC5M_STEP")
    assert a and all("open_offset_arm" not in s for s in a)
    for other in (zero, bad):
        b = other.kinds("L5_BTC5M_STEP")
        assert [{k: v for k, v in x.items() if k != "utc"} for x in a] \
            == [{k: v for k, v in x.items() if k != "utc"} for x in b]
    on = _run_session(tmp_path / "on", monkeypatch, "2")
    c = on.kinds("L5_BTC5M_STEP")
    assert c and all(s["open_offset_arm"]["ticks"] == 2 for s in c)
    assert all(s["open_offset_arm"]["ticks_applied"] in (0, 2) for s in c)
    #: the block itself is JSON-safe without a default
    json.dumps([s["open_offset_arm"] for s in c], sort_keys=True)
