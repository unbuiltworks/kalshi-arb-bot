"""PMUS_EDGE_ACCUM / PMUS_EDGE_REDUCE / PMUS_EDGE_JOINT / PMUS_CANDIDATE_LOG
(2 Dec 2026, dev, all default OFF), inside the existing favourite simple
best-bid path of the Engine.

* Edge-driven accumulation: a FRESH EXTERNAL fair whose conservative edge
  over the side's best bid clears the threshold makes the brain bid that
  side (also a side the favourite rule refuses) and keep adding after every
  fill while the edge persists; it stops when the edge fades. Adaptive size
  never above the clip; every cap unchanged.
* Selective reduction: held inventory whose fair falls below its average /
  bid is reduced by a post-only BUY of the other side inside the pair cap
  (never crossing, never a taker); the taker alternative is shadow-logged.
* Joint EV: rewards only enhance a positive trading EV after adverse
  selection; never promote / size up on reward alone.
* Candidate log: edge, reward, joint EV and the deciding gate, rate bounded.
No network, no orders, no money."""
import json
import random
from decimal import Decimal as D

import pytest

from src import pmus_directional_alloc as DA
from src import pmus_reward_adjusted as RWA
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from src import pmus_taker_shadow as TS
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder, _levels
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)

FLAGS = ("EDGE_ACCUM", "EDGE_REDUCE", "EDGE_JOINT", "REWARD_LED",
         "CANDIDATE_LOG")


def _prob(p, age="1", source="live:intl", band="0.01"):
    p, b = D(p), D(band)
    out = {"p": p, "lo": p - b, "hi": p + b, "source": source}
    if age is not None:
        out["age_s"] = str(age)
    return out


def _setup(bb, monkeypatch, accum=True, reduce=False, n=1, clip="0.2",
           pair=True, **kw):  # noqa: F811
    e, v, box = bb
    _ladder(monkeypatch, v, n=n, clip=clip, edge="0")
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", pair)
    monkeypatch.setattr(M, "EDGE_ACCUM", accum)
    monkeypatch.setattr(M, "EDGE_REDUCE", reduce)
    monkeypatch.setattr(M, "EDGE_CFG", DA.edge_cfg({}))
    for k, val in kw.items():
        monkeypatch.setattr(M, k, val)
    return e, v, box


def _fill_side(v, side):
    """Fill every resting bid of `side` (the book traded through)."""
    n = 0
    for o in v.orders.values():
        if o["open"] and o["side"] == side:
            o["filled"], o["open"] = o["qty"], False
            n += 1
    return n


def _sends(v, side=None):
    return [o for o in v.orders.values()
            if side is None or o["side"] == side]


def _cycle(e, v, side, k):
    """k passes; after each, every resting `side` bid fills."""
    fills = 0
    for _ in range(k):
        e.step_market(SLUG)
        fills += _fill_side(v, side)
    e.step_market(SLUG)
    return fills


# ------------------------------------------------------------- pure layer
def test_defaults_are_off_and_parameters_have_one_home():
    import os
    src = open(M.__file__).read()
    for f, a in (("PMUS_EDGE_ACCUM", "EDGE_ACCUM"),
                 ("PMUS_REWARD_LED", "REWARD_LED")):
        assert 'getenv("%s", "0")' % f in src
        if os.getenv(f) is None:
            assert getattr(M, a) is False
    # one switch: exit evaluation, total EV and candidate log follow it
    for a in ("EDGE_REDUCE", "EDGE_JOINT", "CANDIDATE_LOG"):
        assert "%s = EDGE_ACCUM" % a in src
    c = DA.edge_cfg({})
    assert c["threshold"] == D("0.02") and c["max_age_s"] == D("2")
    c = DA.edge_cfg({"PMUS_EDGE_PARAMS": '{"threshold": "0.015", '
                     '"max_band": "0.04", "nonsense": 1}',
                     "PMUS_EDGE_MAX_AGE_S": "3", "PMUS_EDGE_FULL_MULT": "x"},
                    json.loads)
    assert c["threshold"] == D("0.015") and c["max_band"] == D("0.04")
    assert c["max_age_s"] == D("3") and c["full_mult"] == D("2")
    assert DA.edge_cfg({"PMUS_EDGE_THRESHOLD": "-1"})["threshold"] == \
        D("0.02")


@pytest.mark.parametrize("prob, why", [
    (None, "no_fair"),
    (_prob("0.6", age=None), "fair_age_unknown"),
    (_prob("0.6", age="2.5"), "fair_stale"),
    (_prob("0.6", band="0.04"), "band_too_wide"),
    (_prob("0.6", source="market:book"), "market_derived_fair"),
    (_prob("0.6", source="hybrid:live:intl+market"), "market_derived_fair"),
    (_prob("0.6", source=""), "source_unknown"),
])
def test_stale_unknown_wide_or_market_derived_fair_is_never_usable(prob,
                                                                    why):
    s = DA.edge_signal(prob, "YES", "0.40")
    assert not s["ok"] and not s["active"] and s["why"] == why
    assert DA.edge_qty("0.2", s, "0.01") == D("0.2")   # never sized by it
    assert not DA.reduce_signal(prob, "YES", "0.9", "0.9")["trigger"]


def test_edge_signal_threshold_touch_and_one_tick_behind():
    s = DA.edge_signal(_prob("0.45"), "YES", "0.40")    # lo .44 -> .04
    assert s["ok"] and s["active"] and s["touch"] and s["edge"] == "0.04"
    assert DA.edge_price("0.40", "0.01", s) == D("0.40")
    s = DA.edge_signal(_prob("0.435"), "YES", "0.40")   # .025: moderate
    assert s["active"] and not s["touch"]
    assert DA.edge_price("0.40", "0.01", s) == D("0.39")
    assert DA.edge_price("0.40", "0.01", s, own_at_touch=True) == D("0.40")
    s = DA.edge_signal(_prob("0.42"), "YES", "0.40")    # .01 < .02
    assert s["ok"] and not s["active"]


def test_adaptive_size_property_bounded_by_clip_under_adversarial_inputs():
    rnd = random.Random(20261202)
    vals = ["-1", "0", "1e-9", "0.0001", "0.01", "0.02", "0.5", "1", "7",
            "1e6", "-0.3"]
    for _ in range(3000):
        clip = D(rnd.choice(["0.01", "0.05", "0.2", "1", "1.8", "3"]))
        mq = D(rnd.choice(["0.01", "0.05", "0.5", "1", "5"]))
        sig = {"active": rnd.random() < 0.9, "edge": rnd.choice(vals),
               "conf": rnd.choice(vals + [None, "nan"])}
        cfg = DA.edge_cfg({"PMUS_EDGE_THRESHOLD": rnd.choice(vals),
                           "PMUS_EDGE_FULL_MULT": rnd.choice(vals),
                           "PMUS_EDGE_CONF_FLOOR": rnd.choice(vals)})
        q = DA.edge_qty(clip, sig, mq, cfg)
        assert D(0) <= q <= clip, (clip, mq, sig, q)
        assert (q / D("0.01")) == (q / D("0.01")).to_integral_value()
    # monotone in edge and in confidence
    c = DA.edge_cfg({})
    a = [DA.edge_qty("1", {"active": True, "edge": str(e), "conf": "1"},
                     "0.01", c) for e in ("0.02", "0.03", "0.04", "0.08")]
    assert a == sorted(a) and a[0] == D("0.5") and a[-1] == D("1")
    assert DA.edge_qty("1", {"active": True, "edge": "0.04",
                             "conf": "0.5"}, "0.01", c) == D("0.5")


def test_reduce_signal_triggers_on_reversal_and_prices_at_fair():
    r = DA.reduce_signal(_prob("0.53"), "YES", "0.60", "0.52")
    assert r["trigger"] and r["why"] == "fair_below_avg_cost"
    assert r["other_limit"] == "0.46"        # sell YES >= its upper fair .54
    r = DA.reduce_signal(_prob("0.53"), "YES", "0.50", "0.56")
    assert r["trigger"] and r["why"] == "fair_below_bid"
    assert not DA.reduce_signal(_prob("0.60"), "YES", "0.55",
                                "0.55")["trigger"]
    assert not DA.reduce_signal(_prob("0.40", age="9"), "YES", "0.60",
                                "0.5")["trigger"]


def test_candidate_log_is_rate_bounded():
    out = []
    cl = DA.CandidateLog(min_s=30, per_min=3)

    def lg(kind, **f):
        out.append((kind, f))
    assert cl.emit(lg, 0, ("a",), "s1", x=1)
    assert not cl.emit(lg, 1, ("a",), "s1", x=1)        # same signature
    assert not cl.emit(lg, 5, ("a",), "s2", x=2)        # inside min_s
    assert cl.emit(lg, 31, ("a",), "s2", x=2)
    assert cl.emit(lg, 32, ("b",), "s", x=3)
    assert not cl.emit(lg, 33, ("c",), "s", x=4)        # per-minute cap
    assert cl.emit(lg, 95, ("c",), "s", x=4)
    assert out[-1][1]["rate_dropped"] == 1
    assert all(k == "CANDIDATE_EVAL" for k, _ in out)


# ----------------------------------------------------- engine: accumulate
def test_flags_off_never_reach_the_edge_layer(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch, accum=False)
    for f in FLAGS:
        monkeypatch.setattr(M, f, False)

    def boom(*a, **k):
        raise AssertionError("edge layer reached with every flag off")
    monkeypatch.setattr(e, "_ea_pass", boom)
    monkeypatch.setattr(e, "_cand_log", boom)
    v.bid, v.ask = D("0.40"), D("0.41")
    box["prob"] = _prob("0.45")
    _cycle(e, v, "YES", 3)
    assert "_ea_ctx" not in e.__dict__ and "_ea_last" not in e.__dict__


def test_accumulation_increases_same_side_adds_while_edge_persists_then_stops(
        bb, monkeypatch, capsys):  # noqa: F811
    """YES fair 0.45 (band .44-.46) while YES is bid 0.40: a 4c fresh
    external edge on the side the favourite rule REFUSES (NO is the
    favourite). Flag off: no YES bid at all. Flag on: YES is bid at the
    touch, refilled after every fill (averaging), inside the $1 residual
    cap; when the fair fades to the bid, the adds stop and the resting add
    is cancelled; nothing is sold."""
    def run(on):
        e, v, box = _setup(bb, monkeypatch, accum=on)
        v.orders.clear()
        mk = e.b.m(SLUG)
        mk["orders"].clear()
        mk["pos"].update(YES=D(0), NO=D(0))
        mk["cost"].update(YES=D(0), NO=D(0))
        mk.pop("acq_fav", None)
        v.bid, v.ask = D("0.40"), D("0.41")
        box["prob"] = _prob("0.45")
        fills = _cycle(e, v, "YES", 6)
        return e, v, box, fills
    e0, v0, _b, f_off = run(False)
    off_yes = len(_sends(v0, "YES"))
    e1, v1, box, f_on = run(True)
    on_yes = len(_sends(v1, "YES"))
    assert off_yes == 0 and f_off == 0
    assert on_yes >= 4 and f_on >= 4, (on_yes, f_on)
    mk = e1.b.m(SLUG)
    assert D(str(mk["pos"]["YES"])) > 0 and D(str(mk["pos"]["NO"])) == 0
    c = R.committed(mk["pos"], mk["cost"], [
        (o["side"], D(str(o["px"])), D(str(o["qty"])) - D(str(o["filled"])),
         False) for o in v1.orders.values() if o["open"]])
    assert c["unmatched"] <= R.RESIDUAL_CAP_USD
    assert all(D(str(o["px"])) == D("0.40") for o in _sends(v1, "YES"))
    # the edge fades: fair YES 0.41 -> conservative 0.40 = the bid, edge 0
    e1.step_market(SLUG)
    before = len(_sends(v1, "YES"))
    held = D(str(mk["pos"]["YES"]))
    box["prob"] = _prob("0.41")
    capsys.readouterr()
    for _ in range(3):
        e1.step_market(SLUG)
        _fill_side(v1, "YES")
    assert len(_sends(v1, "YES")) == before       # no new add
    assert not _levels(v1, "YES")                  # resting add cancelled
    assert D(str(mk["pos"]["YES"])) <= held + D("0.2")   # never sold
    out = capsys.readouterr().out
    assert "edge_accum:below_threshold" in out


def test_large_edge_touch_moderate_edge_one_tick_behind(bb, monkeypatch):
    e, v, box = _setup(bb, monkeypatch)                # noqa: F811
    v.bid, v.ask = D("0.40"), D("0.41")
    box["prob"] = _prob("0.435")                       # edge .025 at touch
    e.step_market(SLUG)
    assert set(_levels(v, "YES")) == {D("0.39")}
    for o in v.orders.values():
        o["open"] = False
    e.b.m(SLUG)["orders"].clear()
    box["prob"] = _prob("0.46")                        # edge .05: touch
    e.step_market(SLUG)
    assert set(_levels(v, "YES")) == {D("0.40")}


def test_size_scales_with_edge_and_confidence_never_above_clip(
        bb, monkeypatch):  # noqa: F811
    got = {}
    for p, band in (("0.4325", "0.01"), ("0.44", "0.01"), ("0.47", "0.01"),
                    ("0.47", "0.03")):
        e, v, box = _setup(bb, monkeypatch, clip="0.2")
        v.orders.clear()
        e.b.m(SLUG)["orders"].clear()
        v.bid, v.ask = D("0.40"), D("0.41")
        box["prob"] = _prob(p, band=band)
        e.step_market(SLUG)
        got[(p, band)] = sum(_levels(v, "YES").values(), D(0))
    q = list(got.values())
    assert all(D("0.01") <= x <= D("0.2") for x in q), got
    assert got[("0.4325", "0.01")] < got[("0.44", "0.01")] <= \
        got[("0.47", "0.01")] == D("0.2")
    assert got[("0.47", "0.03")] < got[("0.47", "0.01")]   # wider = smaller


@pytest.mark.parametrize("prob", [
    _prob("0.45", age="5"), _prob("0.45", age=None),
    _prob("0.45", source="market:book"),
    _prob("0.45", source="hybrid:live:intl+market"),
    _prob("0.45", band="0.05")])
def test_stale_or_market_derived_fair_never_drives_accumulation(
        bb, monkeypatch, prob):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    v.bid, v.ask = D("0.40"), D("0.41")
    box["prob"] = prob
    _cycle(e, v, "YES", 3)
    assert not _sends(v, "YES"), "an unusable fair opened the edge side"
    assert not any(s_.get("active") for s_ in
                   (e._ea_ctx or {}).get("sides", {}).values())


def test_cooldown_and_offset_bypassed_only_while_edge_persists(
        bb, monkeypatch):  # noqa: F811
    """The owner's ladder rule (1 tick behind, refill cooldown): with a
    large fresh edge on the FAVOURED side the brain bids the touch and
    refills right after each fill; without the flag it waits."""
    def run(on):
        e, v, box = _setup(bb, monkeypatch, accum=on, n=1,
                           BEST_BID_ACQ_OFFSET_TICKS=1,
                           BEST_BID_ACQ_COOLDOWN_S=600.0)
        v.orders.clear()
        mk = e.b.m(SLUG)
        mk["orders"].clear()
        mk["pos"].update(YES=D(0), NO=D(0))
        mk["cost"].update(YES=D(0), NO=D(0))
        mk.pop("acq_ladder", None)
        mk.pop("acq_fav", None)
        mk.pop("last_fill_t", None)
        v.bid, v.ask = D("0.55"), D("0.57")
        box["prob"] = _prob("0.62")                   # YES fav, edge .06
        f = _cycle(e, v, "YES", 5)
        return f, {D(str(o["px"])) for o in _sends(v, "YES")}
    f0, px0 = run(False)
    f1, px1 = run(True)
    assert f1 > f0 >= 1, (f0, f1)
    assert px0 == {D("0.54")} and px1 == {D("0.55")}


def test_caps_hold_every_pass_under_random_edges_and_fills(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch, reduce=True, clip="0.3")
    monkeypatch.setattr(M, "CANDIDATE_LOG", True)
    rnd = random.Random(7)
    for i in range(120):
        b = D(rnd.choice(["0.30", "0.40", "0.45", "0.50", "0.55", "0.60"]))
        v.bid, v.ask = b, b + D(rnd.choice(["0.01", "0.02", "0.03"]))
        p = b + D(rnd.choice(["-0.1", "-0.03", "0", "0.03", "0.06",
                              "0.12"]))
        box["prob"] = _prob(str(p), age=rnd.choice(["0.5", "1", "3", None]),
                            source=rnd.choice(["live:intl", "live:kalshi",
                                               "market:book"]))
        e.step_market(SLUG)
        for s_ in ("YES", "NO"):
            if rnd.random() < 0.5:
                _fill_side(v, s_)
        mk = e.b.m(SLUG)
        legs = [(o["side"], D(str(o["px"])),
                 D(str(o["qty"])) - D(str(o["filled"])), False)
                for o in v.orders.values() if o["open"]]
        c = R.committed(mk["pos"], mk["cost"], legs)
        assert c["unmatched"] <= R.RESIDUAL_CAP_USD + D("0.000001"), i
        assert c["spend"] <= R.PER_MARKET_USD + D("0.000001"), i
        for o in v.orders.values():
            assert D(str(o["qty"])) <= D("0.3") or o["side"] in ("YES",
                                                                 "NO")
    assert not getattr(v, "taker", []), "a non-post-only send"
    opens = [o for o in v.orders.values()]
    assert opens


# --------------------------------------------------------- engine: reduce
def _hold_yes(e, qty="1.0", cost="0.60"):
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D(qty), D(cost)
    mk["acq_fav"] = "YES"


def test_reduce_is_a_maker_bid_inside_the_pair_cap_reducing_residual(
        bb, monkeypatch, capsys):  # noqa: F811
    """YES held 1.0 @ 0.60; the fresh external fair falls to 0.53 (< avg -
    1c). Pair admit OFF, so without the flag nothing reduces the YES
    residual. With it: a post-only NO bid at the highest tick <= min(NO
    touch .46, NO conservative fair .46, pair cap .97 - .60 = .37), sized
    to the unpaired quantity; it never crosses; when it fills the residual
    falls. No taker send; the taker exit appears in shadow only."""
    def run(on):
        e, v, box = _setup(bb, monkeypatch, accum=on, reduce=on,
                           pair=False)
        v.orders.clear()
        mk = e.b.m(SLUG)
        mk["orders"].clear()
        mk["pos"].update(NO=D(0))
        mk["cost"].update(NO=D(0))
        _hold_yes(e)
        v.bid, v.ask = D("0.52"), D("0.54")
        box["prob"] = _prob("0.53")
        e.step_market(SLUG)
        return e, v, box
    e0, v0, _b = run(False)
    assert not _sends(v0, "NO")
    capsys.readouterr()
    e, v, box = run(True)
    out = capsys.readouterr().out
    no = _sends(v, "NO")
    assert len(no) == 1 and D(str(no[0]["px"])) == D("0.37")
    assert D(str(no[0]["qty"])) == D("1.0")
    assert D(str(no[0]["px"])) < 1 - v.bid             # never crosses
    assert not _sends(v, "YES"), "added to the side being reduced"
    assert '"kind":"EDGE_REDUCE"' in out
    assert '"intent":"edge_reduce"' in out and '"TAKER_SHADOW"' in out
    assert not getattr(v, "taker", [])
    mk = e.b.m(SLUG)
    before = R.committed(mk["pos"], mk["cost"], [])["unmatched"]
    _fill_side(v, "NO")
    e.step_market(SLUG)
    after = R.committed(mk["pos"], mk["cost"], [])["unmatched"]
    assert after < before and D(str(mk["pos"]["NO"])) == D("1.0")
    assert D(str(mk["pos"]["YES"])) == D("1.0")         # nothing sold


def test_reduce_never_prices_above_fair_or_pair_cap_and_holds_when_edge_holds(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch, accum=False, reduce=True,
                       pair=False)
    _hold_yes(e, "1.0", "0.40")                          # avg .40
    v.bid, v.ask = D("0.52"), D("0.54")
    box["prob"] = _prob("0.45")                          # < .52 - .01
    e.step_market(SLUG)
    no = _sends(v, "NO")
    # NO limit = 1 - .46 = .54 (fair), cap .97 - .40 = .57; touch .46
    assert len(no) == 1 and D(str(no[0]["px"])) == D("0.46")
    for o in v.orders.values():
        o["open"] = False
    e.b.m(SLUG)["orders"].clear()
    box["prob"] = _prob("0.56")                          # edge holds again
    e.step_market(SLUG)
    assert not [o for o in v.orders.values()
                if o["open"] and o["side"] == "NO"]


def test_reduce_never_pushes_an_existing_hedge_deeper(bb, monkeypatch):
    """Pair admit ON: the unchanged pairing rule already bids NO inside the
    pair cap; the reduction leaves it as is and only blocks new YES."""
    e, v, box = _setup(bb, monkeypatch, accum=True, reduce=True, pair=True)
    # a 10c reduce edge would price the reduction at .37, below the touch
    monkeypatch.setattr(M, "EDGE_CFG", DA.edge_cfg(
        {"PMUS_EDGE_REDUCE_EDGE": "0.10"}, json.loads))
    _hold_yes(e, "1.0", "0.40")
    v.bid, v.ask = D("0.56"), D("0.58")                 # NO touch .42
    box["prob"] = _prob("0.52")                         # < bid - 1c
    e.step_market(SLUG)
    no = _sends(v, "NO")
    assert len(no) == 1 and D(str(no[0]["px"])) == D("0.42")   # unchanged
    assert not _sends(v, "YES")                         # held side blocked
    assert e._ea_ctx["reduce"] == {} and "YES" in e._ea_ctx["reducing"]


# --------------------------------------------- total net EV (pure)
P = DA.edge_cfg({})


def _row(edge_hint=None, qty=1.0, cap=0.5, cal=0.43):
    return {"status": "ok", "reward_payable_usd_h": 0.0, "qty": qty,
            "capital_usd": cap, "fills_basis": "ASSUMED",
            "fills_per_contract_h": 0.5, "risk_usd_h": 0.01,
            "calibration": cal, "trade_edge_usd_per_contract": edge_hint,
            "joint_ev_per_capital_h": 9.0, "joint_low_ev_per_capital_h": 9.0}


FRESH = "external_fresh"
REL = {"cons_usd_h": 0.40, "p_clear": 0.9}         # reliable reward


def _judge(edge, reward, basis=FRESH, modes=("trading", "reward"),
           **kw):
    r = _row(**kw)
    RWA.edge_joint_row(r, None if edge is None else
                       {"side": "YES", "edge": edge, "basis": basis},
                       P, reward, modes)
    return r


def test_reward_led_admitted_when_trading_cost_small_and_reward_reliable():
    # edge 0.005 < adverse 0.01: cost 0.005/contract (<= 0.01 bound);
    # trade EV = -0.005 x 0.5 x 1 = -0.0025/h; offset = 0.5 x (0.40 x 0.9
    # x 0.5) = 0.09/h -> total +0.0875/h
    r = _judge("0.005", REL)
    assert r["edge_mode"] == "reward_led" and RWA.promotable_edge(r)
    assert r["trade_ev_usd_h"] < 0 < r["edge_total_usd_h"]
    assert r["reward_counted_usd_h"] == pytest.approx(0.09)
    # the reward-led mode is its own flag: trading-led alone rejects it
    r = _judge("0.005", REL, modes=("trading",))
    assert r["edge_mode"] is None and not RWA.promotable_edge(r)
    assert RWA.worse_edge(r)


@pytest.mark.parametrize("reward, kw, why", [
    (None, {}, "reward_led:reward_unreliable"),
    ({"cons_usd_h": 0.4, "p_clear": None}, {},
     "reward_led:reward_unreliable"),
    ({"cons_usd_h": 0.4, "p_clear": 0.3}, {},
     "reward_led:p_clear_below_min"),
    (REL, {"cal": None}, "reward_led:reward_unreliable"),
])
def test_reward_led_rejected_when_reward_unreliable(reward, kw, why):
    r = _judge("0.005", reward, **kw)
    assert r["edge_mode"] is None and r["edge_reject"] == why
    assert not RWA.promotable_edge(r) and not RWA.confident_edge(r)


def test_reward_led_rejected_when_fair_not_fresh_external():
    r = _judge("0.005", REL, basis="listing_hint")
    assert r["edge_reject"] == "reward_led:fair_not_fresh_external"
    assert _judge(None, REL)["edge_reject"] == "edge_unknown"


def test_rejected_when_trading_loss_large_even_with_big_modelled_reward():
    big = {"cons_usd_h": 50.0, "p_clear": 1.0}
    r = _judge("-0.05", big)                  # 6c expected loss/contract
    assert r["edge_mode"] is None
    assert r["edge_reject"] == "reward_led:trading_loss_too_large"
    assert not RWA.promotable_edge(r) and RWA.worse_edge(r)


def test_total_ev_nonpositive_rejected():
    # cost inside the bound but the reliable reward is too small
    r = _judge("0.0", {"cons_usd_h": 0.005, "p_clear": 0.9})
    assert r["edge_reject"] == "reward_led:total_ev_nonpositive"
    assert not RWA.promotable_edge(r)
    # trading-led needs positive trading EV after adverse selection
    r = _judge("0.01", None, modes=("trading",))       # = adverse
    assert r["edge_mode"] is None and not RWA.promotable_edge(r)


def test_trading_led_rewards_add_on_top_and_ranking():
    rows = {"t_rich": _row(), "t_poor": _row(), "r_led": _row(),
            "loss_big": _row(), "unknown": _row()}
    edges = {"t_rich": {"side": "YES", "edge": "0.04", "basis": FRESH},
             "t_poor": {"side": "NO", "edge": "0.05", "basis": FRESH},
             "r_led": {"side": "YES", "edge": "0.005", "basis": FRESH},
             "loss_big": {"side": "YES", "edge": "-0.2", "basis": FRESH}}
    rw = {"t_rich": {"cons_usd_h": 2.0, "p_clear": 0.9},
          "r_led": REL, "loss_big": {"cons_usd_h": 99.0, "p_clear": 1.0}}
    RWA.edge_joint(rows, edges, P, rw, ("trading", "reward"))
    assert rows["t_rich"]["edge_mode"] == "trading_led"
    assert rows["t_rich"]["reward_counted_usd_h"] == pytest.approx(0.9)
    assert rows["t_poor"]["edge_mode"] == "trading_led"
    assert rows["r_led"]["edge_mode"] == "reward_led"
    assert rows["loss_big"]["edge_mode"] is None
    out = [r[2] for r in RWA.rank_edge([(0, 0, s) for s in rows], rows)]
    assert out[0] == "t_rich" and set(out[:3]) == {"t_rich", "t_poor",
                                                   "r_led"}
    assert out[3:] == ["loss_big", "unknown"]
    b = RWA.allocate_redistribute(
        ["loss_big", "t_rich"], rows, {"loss_big": D("2"),
                                       "t_rich": D("2")}, D("12"), D("10"),
        conf_fn=RWA.confident_edge, worse_fn=RWA.worse_edge)
    assert b["loss_big"] == D("2") and b["t_rich"] > D("2")


def test_listing_hint_used_when_no_fresh_external_edge():
    rows = {"a": _row(edge_hint=-0.02), "b": _row(edge_hint=0.05)}
    RWA.edge_joint(rows, {}, P, {}, ("trading", "reward"))
    assert rows["a"]["edge_basis"] == "listing_hint"
    assert not RWA.promotable_edge(rows["a"])
    assert RWA.promotable_edge(rows["b"])


# --------------------------------------- exit decision (edge disappears)
def test_exit_decision_hold_maker_taker_compared_never_auto_liquidate():
    pr = _prob("0.53")
    d = DA.exit_decision(pr, "YES", "1", "0.60", "0.37", "0.52")
    # maker: sell YES at .63 > fair .53 -> beats holding
    assert d["act"] == "maker_exit" and d["choice"] in ("maker_exit",
                                                         "taker_exit")
    assert D(d["maker"]) > D(d["hold"])
    assert d["taker_rebate_counted"] is False and D(d["taker_fee_pc"]) > 0
    # a remaining reward accrual worth more than the exit premium -> HOLD
    d = DA.exit_decision(pr, "YES", "1", "0.60", "0.37", "0.52",
                         hold_reward_pc="0.5")
    assert d["act"] == "hold" and d["choice"] == "hold"
    # a maker price below fair (sell YES at .40 with fair .53) -> HOLD
    d = DA.exit_decision(pr, "YES", "1", "0.60", "0.60", "0.52")
    assert d["act"] == "hold"
    # unusable fair -> no decision (nothing done)
    d = DA.exit_decision(_prob("0.53", age="9"), "YES", "1", "0.6",
                         "0.37", "0.52")
    assert d["choice"] is None


def test_reduce_holds_when_hold_beats_maker_exit(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch, accum=False, reduce=True,
                       pair=False)
    monkeypatch.setattr(e, "_ea_hold_reward_pc", lambda slug: D("0.5"))
    _hold_yes(e)
    v.bid, v.ask = D("0.52"), D("0.54")
    box["prob"] = _prob("0.53")
    e.step_market(SLUG)
    assert not _sends(v, "NO"), "liquidated although holding was better"


# ------------------------------------------------------- candidate log
def test_candidate_log_has_edge_reward_joint_and_reason(
        bb, monkeypatch, capsys):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "CANDIDATE_LOG", True)
    v.bid, v.ask = D("0.40"), D("0.41")
    box["prob"] = _prob("0.45")
    # a cached reward row (as the allocator leaves it)
    e._rwadj = {"log_t": 0, "rank_rows": {SLUG: dict(
        _row(), reward_payable_usd_h=0.3, programId="tt_live",
        reward_model_usd_h=0.7, floor_ok=False)}}
    capsys.readouterr()
    e.step_market(SLUG)
    rows = logged(capsys, "CANDIDATE_EVAL")
    by = {r["side"]: r for r in rows if r["stage"] == "admit"}
    y, n = by["YES"], by["NO"]
    assert y["decision"] == "quote" and y["reason"] == "edge_accum"
    assert y["edge"]["edge"] == "0.04" and y["edge"]["source"] == "live:intl"
    assert y["edge"]["age_s"] == "1" and y["edge"]["band"] == "0.02"
    assert y["reward"]["reward_payable_usd_h"] == 0.3
    assert y["reward"]["calibration"] == 0.43
    assert y["joint"]["trade_ev_usd_h"] is not None
    assert "edge_mode" in y["joint"] and "reward_p_clear" in y["joint"]
    assert n["decision"] == "rejected"
    assert n["reason"].startswith("edge_accum:below_threshold") or \
        n["reason"].startswith("acq")
    # rate bounded: an identical pass logs nothing new
    e.step_market(SLUG)
    assert not [r for r in logged(capsys, "CANDIDATE_EVAL")
                if r["stage"] == "admit"]


def test_candidate_log_in_selection(eng, monkeypatch, capsys):  # noqa
    e, v = eng
    monkeypatch.setattr(M, "CANDIDATE_LOG", True)
    monkeypatch.setattr(M, "RN1_TF_SELECT", "first")
    monkeypatch.setattr(e, "rn1_has_independent_fair",
                        lambda s: s != "c-nofair")
    ed = {"c-pos": D("0.03"), "c-neg": D("-0.02"), "c-unk": None}
    monkeypatch.setattr(e, "rn1_tf_listing_edge", lambda s: ed.get(s))
    scored = [(0, 0, "c-neg"), (0, 0, "c-unk"), (0, 0, "c-pos"),
              (0, 0, "c-nofair")]
    capsys.readouterr()
    out = e.rn1_tf_select(scored)
    assert [r[2] for r in out] == ["c-pos", "c-unk", "c-neg", "c-nofair"]
    rows = {r["slug"]: r for r in logged(capsys, "CANDIDATE_EVAL")}
    assert rows["c-pos"]["reason"] == "listing_edge_nonneg"
    assert rows["c-pos"]["edge"]["listing_edge"] == "0.03"
    assert rows["c-neg"]["reason"] == "listing_edge_negative"
    assert rows["c-unk"]["reason"] == "listing_edge_unknown"
    assert rows["c-nofair"]["reason"] == "no_independent_fair"
    assert rows["c-pos"]["rank"] == 0


# ------------------------------------------------------------ no taker
def test_no_taker_send_is_possible_from_the_edge_layer():
    import inspect
    for fn in (M.Engine._ea_pass, M.Engine._ea_qty, M.Engine._ea_side,
               M.Engine._ea_reduce_ok, TS.reduce_pass):
        src = inspect.getsource(fn)
        assert "post_only=False" not in src
        assert ".place(" not in src, fn.__name__
    src = inspect.getsource(TS)
    assert "post_only=False" not in src and "v.place" not in src
