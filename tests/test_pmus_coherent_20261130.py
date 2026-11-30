"""dev/l5-coherent (30 Nov): coherent controller pass. Every flag default
off. Real engine (eng fixture): single uncertainty charge in adaptive
sizing, size trace, activity-aware selection + inactive yield, elastic
distant cap, reward-led fair-first and cross-lane attribution, and
replenishment after partial / full fills with the flags on."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)
from tests.test_pmus_rn1_live_first_slots import (
    DIST, DIST2, LIVE, _hold, _rows, _setup)

FLAGS = ("RN1_AS_SINGLE_UNC", "RN1_SIZE_TRACE", "RN1_ACTIVITY_SELECT",
         "RN1_DISTANT_ELASTIC", "RN1_RL_FAIR_FIRST",
         "RN1_RL_ATTRIB_ALL_LANES")


def test_new_flags_default_off():
    import os
    src = open(M.__file__).read()
    for f in FLAGS:
        env = "PMUS_" + f
        assert os.getenv(env) is None or not getattr(M, f)
        assert 'getenv("%s"' % env in src
    assert M.RN1_ACTIVITY_S == 900.0 or os.getenv("PMUS_RN1_ACTIVITY_S")


# ------------------------------------------------ single uncertainty
def _as(e, monkeypatch, single):
    for n, v_ in (("RN1_TRADING_FIRST", True), ("RN1_ADAPTIVE_EDGE", True),
                  ("RN1_AE_BASE_USD", D("0.01")),
                  ("RN1_AE_INV_USD", D("0.005")), ("RN1_AE_UNC_K", D("1")),
                  ("RN1_AE_VOL_K", D("1")), ("RN1_AS_SINGLE_UNC", single),
                  ("RN1_TF_WEAKEN_USD", D("0")),
                  ("RN1_TF_FALLING_TICKS", 0)):
        monkeypatch.setattr(M, n, v_)
    e.guard = None
    mk = e.b.m(SLUG)
    prob = {"p": D("0.55"), "lo": D("0.53"), "hi": D("0.57"),
            "source": "intl"}
    return e.rn1_adaptive_size(SLUG, mk, "YES", D("0.50"), D("0.01"),
                               prob, 0, [], D("1"), 1)


def test_flag_off_sizing_charges_the_band_twice(eng, monkeypatch):
    e, v = eng
    got = _as(e, monkeypatch, False)
    # mid 0.55 - px 0.50 = 0.05 >= need 0.01 + 0.005q + 0.02 (the gate
    # admits), but min(lo, mid) - px - need < 0 for every size
    assert got["why"] == "no_ev_positive_size" and got["qty"] == D("1")


def test_flag_on_sizing_uses_the_gate_reference(eng, monkeypatch):
    e, v = eng
    got = _as(e, monkeypatch, True)
    assert got["qty"] >= 2, got
    for r in got["rows"]:
        if r.get("eligible"):
            assert D(r["trading_ev"]) > 0


# ------------------------------------------------------------ size trace
def test_size_meta_off_is_empty_and_on_reports_chain(eng, monkeypatch):
    e, v = eng
    mk = {"_sz": {"rn1_qty": "5", "phase_qty": "2", "quote_qty": "2",
                  "paused": False,
                  "adaptive": {"YES": {"base": "2", "qty": "3",
                                       "why": "max_trading_ev"}},
                  "after_caps": {"YES": "3", "NO": None}},
          "_sz_ladder": [{"side": "YES", "px": "0.48", "qty": "2"}]}
    monkeypatch.setattr(M, "RN1_SIZE_TRACE", False)
    assert e.rn1_size_meta(mk, "YES", "0.50", "3", "rn1_open") == {}
    monkeypatch.setattr(M, "RN1_SIZE_TRACE", True)
    t = e.rn1_size_meta(mk, "YES", "0.50", "3", "rn1_open")["size_trace"]
    assert t["rn1_qty"] == "5" and t["phase_qty"] == "2"
    assert t["adaptive_qty"] == "3" and t["decision_qty"] == "3"
    assert t["submitted_qty"] == "3" and t["ladder_qty"] is None
    t2 = e.rn1_size_meta(mk, "YES", "0.48", "2", "rn1_open")["size_trace"]
    assert t2["ladder_qty"] == "2"
    assert e.rn1_size_meta(mk, "NO", "0.5", "1", "rn1_complete") == {}


def test_size_trace_on_the_order_line(eng, monkeypatch, capsys):
    e, v = eng
    monkeypatch.setattr(M, "RN1_SIZE_TRACE", True)
    e.guard = None
    e.step_market(SLUG)
    rows = [r for r in _rows(capsys, "ORDER")
            if str(r.get("stage")).startswith("rn1_")]
    assert rows
    for r in rows:
        tr = r["size_trace"]
        assert tr["submitted_qty"] == str(r["qty"])
        assert D(tr["submitted_qty"]) == \
            D(tr["submitted_qty"]).to_integral_value()


# --------------------------------------------------------- activity
def test_activity_states(eng):
    e, v = eng
    t0 = 1_000_000.0
    e.act_note("a", "0.40", "0.45", now=t0)
    assert e.act_state("a", t0 + 10) == "unknown"
    assert e.act_state("a", t0 + M.RN1_ACTIVITY_S + 1) == "inactive"
    e.act_note("a", "0.41", "0.45", now=t0 + 950)
    assert e.act_state("a", t0 + 960) == "active"
    assert e.act_state("a", t0 + 950 + M.RN1_ACTIVITY_S + 1) == "inactive"
    # traded count from a /bbo read the engine made anyway
    e.act_note("b", "0.40", "0.45", now=t0)
    v._traded = {"b": (t0, 10)}
    e.act_note("b", "0.40", "0.45", now=t0 + 1)
    v._traded = {"b": (t0 + 5, 11)}
    e.act_note("b", "0.40", "0.45", now=t0 + 5)
    assert e.act_state("b", t0 + 6) == "active"
    assert e.act_state("never", t0) == "unknown"


def test_activity_rank_is_a_stable_partition(eng, monkeypatch):
    e, v = eng
    now = time.time()
    e._act = {"x": {"first": now - 2000, "chg": None, "bbo": ("1", "2")},
              "y": {"first": now - 2000, "chg": now - 5, "bbo": ("1", "2")}}
    out = e.act_rank([(1, 0, "x"), (2, 0, "z"), (3, 0, "y")])
    assert [r[2] for r in out] == ["y", "z", "x"]


def test_flag_on_inactive_flat_holder_yields_to_active(eng, monkeypatch,
                                                       capsys):
    e, v = eng
    monkeypatch.setattr(M, "RN1_ACTIVITY_SELECT", True)
    _setup(e, v, monkeypatch, {LIVE: 0.2, DIST: 0.3, DIST2: 0.3})
    _hold(e, v, DIST)
    _hold(e, v, DIST2)
    now = time.time()
    e._act = {DIST: {"first": now - 5000, "chg": None, "bbo": ("a", "b")},
              DIST2: {"first": now - 10, "chg": now - 5, "bbo": ("a", "b")},
              LIVE: {"first": now - 100, "chg": now - 3, "bbo": ("c", "d")}}
    monkeypatch.setattr(e, "act_note", lambda *a, **k: None)
    e.select(v.account())
    act = e.active()
    assert LIVE in act and DIST2 in act and DIST not in act
    rel = [r for r in _rows(capsys, "released_flat_market")
           if r.get("why") == "activity_yield"]
    assert rel and rel[0]["slug"] == DIST


def test_flag_on_holder_with_inventory_never_yields(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "RN1_ACTIVITY_SELECT", True)
    monkeypatch.setattr(M, "RN1_SLOTS_COUNT_INVENTORY", True)
    _setup(e, v, monkeypatch, {LIVE: 0.2, DIST: 0.3, DIST2: 0.3})
    _hold(e, v, DIST, pos=("1", "0"))
    _hold(e, v, DIST2, pos=("1", "0"))
    now = time.time()
    e._act = {s: {"first": now - 5000, "chg": None, "bbo": ("a", "b")}
              for s in (DIST, DIST2)}
    e._act[LIVE] = {"first": now - 100, "chg": now - 3, "bbo": ("c", "d")}
    monkeypatch.setattr(e, "act_note", lambda *a, **k: None)
    e.select(v.account())
    assert DIST in e.active() and DIST2 in e.active()
    assert D(str(e.b.m(DIST)["pos"]["YES"])) == 1


def test_flag_off_no_activity_yield(eng, monkeypatch):
    e, v = eng
    _setup(e, v, monkeypatch, {LIVE: 0.2, DIST: 0.3, DIST2: 0.3})
    _hold(e, v, DIST)
    _hold(e, v, DIST2)
    e.select(v.account())
    assert DIST in e.active() and DIST2 in e.active()


# --------------------------------------------------- elastic distant
def test_flag_on_distant_takes_a_free_slot_without_live(eng, monkeypatch,
                                                         capsys):
    e, v = eng
    monkeypatch.setattr(M, "RN1_LIVE_FIRST", True)
    monkeypatch.setattr(M, "RN1_DISTANT_ELASTIC", True)
    _setup(e, v, monkeypatch, {DIST: 0.41, DIST2: 0.30})
    e.select(v.account())
    assert sorted(e.active()) == sorted([DIST, DIST2])
    assert _rows(capsys, "RN1_DISTANT_ELASTIC")


def test_flag_on_distant_beyond_cap_waits_for_a_live_candidate(
        eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "RN1_LIVE_FIRST", True)
    monkeypatch.setattr(M, "RN1_DISTANT_ELASTIC", True)
    # the live candidate can take the free slot: the cap holds
    _setup(e, v, monkeypatch, {DIST: 0.41, DIST2: 0.30, LIVE: -0.1})
    _hold(e, v, DIST)
    monkeypatch.setattr(e, "rank_by_reward_share",
                        lambda sc, rw: sorted(
                            sc, key=lambda r: [DIST, DIST2, LIVE].index(
                                r[2])))
    e.select(v.account())
    assert DIST2 not in e.active()


def test_flag_on_excess_distant_yields_to_live(eng, monkeypatch, capsys):
    e, v = eng
    monkeypatch.setattr(M, "RN1_LIVE_FIRST", True)
    monkeypatch.setattr(M, "RN1_DISTANT_ELASTIC", True)
    _setup(e, v, monkeypatch, {LIVE: -0.1, DIST: 0.41, DIST2: 0.30})
    _hold(e, v, DIST)
    _hold(e, v, DIST2)
    # LIVE has no positive reward estimate (the existing yield needs one);
    # under trading-first it is a candidate on its independent fair
    monkeypatch.setattr(e, "rank_by_reward_share", lambda sc, rw: sc)
    e.select(v.account())
    assert LIVE in e.active()
    assert len([s for s in (DIST, DIST2) if s in e.active()]) == 1
    assert any(r.get("why") == "live_first_yield"
               for r in _rows(capsys, "released_flat_market"))


def test_flag_off_excess_distant_never_held(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "RN1_LIVE_FIRST", True)
    _setup(e, v, monkeypatch, {DIST: 0.41, DIST2: 0.30})
    e.select(v.account())
    assert e.active() == [DIST]


# ------------------------------------------------------ reward-led
def _rl_mk(e, yes_px):
    mk = e.b.m(SLUG)
    mk.pop("reward", None)
    mk.pop("rl_metrics", None)
    mk["orders"] = {
        "a": {"side": "YES", "px": yes_px, "qty": "2", "filled": "0",
              "open": True, "stage": "rn1_open"},
        "b": {"side": "NO", "px": "0.49", "qty": "2", "filled": "0",
              "open": True, "stage": "rn1_open"}}
    e._rl_pers = {SLUG: {"maxSpread": 0.03}}
    return mk


@pytest.mark.parametrize("on", [False, True])
def test_attrib_trading_led_programme_market(eng, monkeypatch, on):
    e, v = eng
    monkeypatch.setattr(M, "RN1_RL_ATTRIB_ALL_LANES", on)
    bbo = {"bid": D("0.48"), "ask": D("0.51")}
    # outside the programme's maxSpread (0.40 vs mid 0.495)
    mk = _rl_mk(e, "0.40")
    e.rl_observe(SLUG, mk, bbo, D("0.01"), 1000.0)
    # off: no programme on the record -> counted as qualifying anyway
    assert mk["rl_metrics"]["qual"] is (not on)
    # inside it: qualifying either way; on, the time is reported per market
    mk = _rl_mk(e, "0.48")
    e.rl_observe(SLUG, mk, bbo, D("0.01"), 1010.0)
    e.rl_observe(SLUG, mk, bbo, D("0.01"), 1030.0)
    m = mk["rl_metrics"]
    assert m["qual"] and m["lane"] == "trading_led"
    assert m["lanes"]["trading_led"]["qual_s"] == pytest.approx(20.0)
    rep = e.rl_metrics()
    row = [r for r in rep["markets"] if r["slug"] == SLUG]
    assert bool(row) is on
    if on:
        assert row[0]["lane"] == "trading_led" and m["programme"]
    assert rep["lanes"]["reward_led"]["qualifying_s"] == 0.0


# ------------------------------------------------------ replenishment
def _fill(v, side, part=None):
    for oid, o in v.orders.items():
        if o["open"] and o["side"] == side:
            if part is None:
                o["filled"], o["open"] = o["qty"], False
            else:
                o["filled"] = D(str(part))
            return oid
    raise AssertionError("no resting %s bid" % side)


def _cool(e):
    lf = e.b.m(SLUG).setdefault("last_fill_t", {})
    for s_ in list(lf):
        lf[s_] = float(lf[s_]) - 60


@pytest.mark.parametrize("part", [None, "1"], ids=["full", "partial"])
def test_replenishment_and_asymmetric_accumulation_flags_on(
        eng, monkeypatch, part):
    e, v = eng
    for f in FLAGS:
        monkeypatch.setattr(M, f, True)
    e.guard = None
    monkeypatch.setattr(M, "SLATE", "live")
    monkeypatch.setattr(M, "RN1_LIVE_QTY", D("2"))
    monkeypatch.setattr(R, "REFILL_COOLDOWN_S", 10.0)
    e.step_market(SLUG)
    assert any(s == "YES" for s, _p, _q in resting(v))
    _fill(v, "YES", part)
    e.step_market(SLUG)
    _cool(e)
    e.step_market(SLUG)
    pos = D(str(e.b.m(SLUG)["pos"]["YES"]))
    assert pos == (D("2") if part is None else D("1"))
    # same side keeps working: a YES bid rests again (asymmetric inventory
    # inside the caps), every limit still holds
    assert any(s == "YES" for s, _p, _q in resting(v))
    x = e.rn1_campaign_exposure()
    assert x["unmatched"] <= R.TOTAL_UNMATCHED_USD
