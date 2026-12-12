"""Phased Win-Win policy (L5_BTC5M_WINWIN_SEED_PARAMS phased=1; default 0 = unchanged). Synthetic only."""
from __future__ import annotations

import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    MARKET, armed, clean_env, place, rig, scripted)
from tests.test_l5_btc5m_winwin_seed import inv, cfg, _payoff_after, _random_pending

Z = D(0)
UP, DN = "UP", "DOWN"


def pcfg(**kw):
    base = dict(phased=1, mode="FLOOR0")
    base.update(kw)
    return cfg(**base)


def bk(up_bid):
    b = D(str(up_bid))
    return {"bid": str(b), "ask": str(b + D("0.02"))}


def prop(q, c, fl, book, t, c_, pend=()):
    return WW.propose(qty=q, cost=c, pending=list(pend), fills=fl, book=book, t_in_window_s=t, cfg=c_)


def test_params_default_off_and_validation():
    assert WW.DEFAULTS["phased"] == Z and not WW.phased(WW.config({}))
    ok = WW.config({WW.PARAMS_ENV: json.dumps({"phased": 1})})
    assert ok != WW.INVALID and WW.phased(ok)
    for bad in ({"phased": 3}, {"phased": "0.5"}, {"phased": 1, "early_until_s": 250, "late_from_s": 200},
                {"phased": 1, "late_from_s": 299, "complete_until_s": 290},
                {"phased": 1, "disc_early": 0.02, "disc_late": 0.1}, {"disc_late": 0}, {"disc_late": 0.6}):
        assert WW.config({WW.PARAMS_ENV: json.dumps(bad)}) == WW.INVALID, bad


def test_phase_transitions_and_discount_schedule():
    c_ = pcfg()
    assert [WW.phase_of(D(t), c_) for t in (0, 119, 120, 209, 210, 294, 295, 300)] == [
        "EARLY", "EARLY", "MIDDLE", "MIDDLE", "LATE_COMPLETION", "LATE_COMPLETION", "LATE", "LATE"]
    ds = [WW.discount(D(t), c_) for t in range(0, 300, 5)]
    assert ds[0] == D("0.20") and ds[-1] == D("0.02") and all(a >= b for a, b in zip(ds, ds[1:]))
    assert WW.discount(D(165), c_) == D("0.11")
    q, c, fl = inv((UP, 1, "0.50"), (DN, 1, "0.40"))
    states = [WW.state_of(q, c, [], fl, D(t), c_)[0] for t in (100, 250, 296)]
    assert states == [WW.PROTECTED_ACCUMULATION, WW.LATE_COMPLETION, WW.LATE]


def test_unphased_behavior_identical_to_default_policy():
    rnd = random.Random(7)
    for _ in range(300):
        q, c, fl = inv(*[(rnd.choice((UP, DN)), rnd.randint(0, 5), "0.%02d" % rnd.randint(5, 90))
                         for _ in range(rnd.randint(0, 3))])
        book, t = bk("0.%02d" % rnd.randint(3, 95)), rnd.randint(0, 300)
        a = prop(q, c, fl, book, t, cfg())
        b = prop(q, c, fl, book, t, cfg(phased=0, early_until_s=10, disc_late="0.3"))
        assert a == b


def test_early_seed_unchanged_then_repeated_acquisition_without_profitable_pair():
    c_ = pcfg()
    o, _ = prop({UP: Z, DN: Z}, {UP: Z, DN: Z}, [], bk("0.60"), 5, c_)
    assert o["kind"] == "ACQUIRE" and o["side"] == DN and o["price"] == D("0.38")   # cheaper side, at bid
    # after the seed window but EARLY: flat -> acquire again (no initial pair required), within the downside
    o, tr = prop({UP: Z, DN: Z}, {UP: Z, DN: Z}, [], bk("0.60"), 100, c_)
    assert o["kind"] == "ACQUIRE" and o["qty"] <= c_["add_qty"]
    # one-legged, unprotected (hw <= 0), MIDDLE: patient aggregate-margin completion of the light outcome
    q, c, fl = inv((UP, 1, "0.55"))
    o, tr = prop(q, c, fl, bk("0.62"), 150, c_)
    assert o["kind"] == "COMPLETE" and o["side"] == DN and o["price"] <= D("0.36")
    # replenishment: repeated adds keep the any-subset floor >= -seed_downside_usd
    q, c, fl = inv((UP, D("0.5"), "0.40"))
    pend = []
    for _ in range(10):
        o, tr = prop(q, c, fl, bk("0.40"), 60 + _, c_, pend)
        if o is None:
            break
        pend.append((o["side"], o["qty"], o["price"], Z))
        assert min(WW.reserved(q, c, pend).values()) >= -c_["seed_downside_usd"]


def test_middle_extend_on_swing_within_budget_no_acquire():
    c_ = pcfg(add_qty="2", mode="DOWNSIDE", downside_usd="0.5")
    q, c, fl = inv((UP, 2, "0.50"), (DN, 2, "0.40"))             # balanced
    o, tr = prop(q, c, fl, bk("0.45"), 150, c_)                  # no swing: middle never ACQUIREs
    assert o is None or o["kind"] != "ACQUIRE"
    o, tr = prop(q, c, fl, bk("0.25"), 150, c_)                  # UP swings to 0.25 (avg 0.50): extend
    assert o["side"] == UP and o["kind"] == "EXTEND" and o["post_only"] is True
    after = WW.reserved(q, c, [(UP, o["qty"], o["price"], Z)])
    assert min(after.values()) >= -D("0.5")


def test_late_completion_aggregate_more_aggressive_than_middle():
    c_ = pcfg()
    q, c, fl = inv((UP, 3, "0.55"), (DN, 1, "0.30"))             # payoff UP +0.05+..., DOWN light
    res = WW.reserved(q, c, [])
    om, _ = prop(q, c, fl, bk("0.10"), 130, c_)                  # DOWN bid 0.88: middle cap 1-d(130)
    ol, _ = prop(q, c, fl, bk("0.10"), 250, c_)                  # late cap 0.98
    assert om["kind"] == ol["kind"] == "COMPLETE" and om["price"] < ol["price"] <= D("0.88")
    assert ol["phase"] == "LATE_COMPLETION" and ol["qty"] <= res[UP] - res[DN]
    # paid ABOVE the per-pair <1 test vs DOWN's lots? irrelevant: the aggregate worst case improves
    assert WW.floor_if_filled(res, DN, ol["qty"], ol["price"], Z) > min(res.values())


def test_never_lowers_worst_case_or_expected_at_mid_with_fees():
    c_ = pcfg(maker_fee_per_share="0.01")
    q, c, fl = inv((UP, 2, "0.60"), fee_ps=D("0.01"))
    for t in range(91, 295, 7):
        for b in range(3, 97, 4):
            book = bk("0.%02d" % b)
            o, _ = prop(q, c, fl, book, t, c_)
            if o is None:
                continue
            assert o["price"] + D("0.01") <= WW.mid_of(o["side"], book)
            if o["kind"] == "COMPLETE":
                res = WW.reserved(q, c, [])
                assert WW.floor_if_filled(res, o["side"], o["qty"], o["price"], D("0.01")) > min(res.values())


def test_late_no_new_exposure_residual_held():
    c_ = pcfg()
    q, c, fl = inv((UP, 2, "0.40"), (DN, 2, "0.40"))             # balanced: nothing improves the floor
    for b in ("0.05", "0.50", "0.95"):
        o, tr = prop(q, c, fl, bk(b), 250, c_)
        assert o is None and tr["why"] == "NO_IMPROVING_ACTION_HOLD_RESIDUAL"
    o, tr = prop({UP: Z, DN: Z}, {UP: Z, DN: Z}, [], bk("0.5"), 250, c_)
    assert o is None and tr["why"] == "FLAT_NO_NEW_EXPOSURE"
    o, tr = prop(*inv((UP, 2, "0.70")), bk("0.80"), 296, c_)
    assert o is None and tr["why"] == "LATE"
    # late: only COMPLETE, never EXTEND/ACQUIRE, even on a deep swing
    q, c, fl = inv((UP, 2, "0.70"), (DN, 1, "0.20"))
    for b in range(3, 97, 3):
        o, _ = prop(q, c, fl, bk("0.%02d" % b), 250, c_)
        assert o is None or (o["kind"] == "COMPLETE" and o["side"] == DN)


def test_late_completion_qty_never_exceeds_imbalance_including_pending():
    c_ = pcfg()
    q, c, fl = inv((UP, 3, "0.50"), (DN, 1, "0.30"))
    for _ in range(3):
        o, _ = prop(q, c, fl, bk("0.70"), 260, c_)
        res = WW.reserved(q, c, [])
        assert o["qty"] <= res[UP] - res[DN]


@pytest.mark.parametrize("seed", range(30))
def test_property_floor_any_subset_partial_one_sided_adverse(seed):
    """phased proposals never take the any-subset reserved floor below the threshold (protected) or below
    -seed_downside_usd (unprotected), and a COMPLETE never lowers the reserved floor."""
    rnd = random.Random(500 + seed)
    c_ = pcfg(mode=rnd.choice(WW.MODES), add_qty="3", swing="0.05", downside_usd="0.5",
              maker_fee_per_share=rnd.choice(("0", "0.01")))
    fee = c_["maker_fee_per_share"]
    q, c, fl = inv((UP, 5, "0.45"), (DN, 5, "0.45"), fee_ps=fee)
    pend = []
    drift = rnd.choice((-1, 1, 0))
    b = D(rnd.randint(20, 80)) / 100
    for step in range(60):
        b = min(D("0.95"), max(D("0.03"), b + drift * D("0.01") * rnd.randint(0, 3)
                               + D(rnd.randint(-4, 4)) / 100))
        t = D(91 + step * 3)
        res_before = WW.reserved(q, c, pend)
        o, tr = prop(q, c, fl, bk(b), t, c_, pend)
        if o is not None:
            assert o["post_only"] is True and o["price"] <= WW.bid_of(o["side"], bk(b))
            assert WW.phase_of(t, c_) != "LATE"
            if WW.phase_of(t, c_) == "LATE_COMPLETION":
                assert o["kind"] == "COMPLETE"
            new = pend + [(o["side"], o["qty"], o["price"], o["qty"] * fee)]
            hw = WW.high_water(fl)
            prot = hw is not None and hw > 0 and all(q[s] > 0 for s in (UP, DN))
            thr = WW.threshold(c_, hw) if prot else -c_["seed_downside_usd"]
            if o["kind"] == "COMPLETE":
                assert WW.floor_if_filled(res_before, o["side"], o["qty"], o["price"], fee) > min(
                    res_before.values())
                thr = min(thr, min(res_before.values()))      # completion may start below an unprotected bound
            for _ in range(40):                                   # random subsets / partial quantities
                sub = [(s, x * (D(rnd.randint(0, 100)) / 100), px, f) for s, x, px, f in new]
                sub = [(s, x, px, x * fee) for s, x, px, f in sub]
                assert min(_payoff_after(q, c, sub).values()) >= thr - D("1e-9")
            pend = new
        nxt = []                                                  # adverse: non-paying side fills first
        for s, x, px, f in pend:
            part = x * D(rnd.choice((0, 25, 50, 100))) / 100
            if part > 0:
                q[s] += part; c[s] += part * (px + fee); fl.append((s, part, part * (px + fee)))
            if x - part > 0 and rnd.random() < 0.7:
                nxt.append((s, x - part, px, (x - part) * fee))
        pend = nxt


def test_executor_flag_off_and_phased_place_is_post_only(rig, armed, monkeypatch):
    monkeypatch.setenv(WW.ENV, "ON")
    monkeypatch.setenv(WW.PARAMS_ENV, json.dumps({"add_qty": 0.17, "phased": 1}))
    scripted(monkeypatch, place("UP", "0.58", "0.17"))
    rep = rig.step(bid="0.60", ask="0.62", t=5.0)
    assert any(x["reason"] == "WINWIN_MODE_OWNS_PLACEMENT" for x in rep["refused"])
    assert rig.sent() == [(DN, D("0.38"), D("0.17"))]
    assert all(s["post_only"] is True for s in rig.venue.sent)
    rig.venue.fill("v1"); rig.tick(1); rig.ex.poll()
    rep = rig.step(bid="0.60", ask="0.62", t=250.0)              # late: complete the light UP outcome at the bid
    assert rep["winwin"]["phase"] == "LATE_COMPLETION" and rep["winwin"].get("placed"), rep["winwin"]
    assert rig.sent()[-1] == (UP, D("0.60"), D("0.17"))
    assert all(s["post_only"] is True for s in rig.venue.sent)


def test_executor_caps_unchanged_with_phased(rig, armed, monkeypatch):
    monkeypatch.setenv(WW.ENV, "ON")
    monkeypatch.setenv(WW.PARAMS_ENV, json.dumps({"seed_qty": 9, "seed_downside_usd": 2, "phased": 1}))
    scripted(monkeypatch)
    rep = rig.step(bid="0.60", ask="0.62", t=5.0)
    assert not rep["winwin"].get("placed") or all(D(s["qty"]) * D(s["price"]) <= D("2.00")
                                                  for s in rig.venue.sent)


def _fill(q, c, fl, o, frac=D(1)):
    x = (o["qty"] * frac).quantize(D("0.01"))
    q[o["side"]] += x; c[o["side"]] += x * o["price"]; fl.append((o["side"], x, x * o["price"]))


def test_end_to_end_window_accumulates_multiple_lots_early_then_completes_late():
    """scripted window, a resting maker bid fills only when the side's bid trades down to it: active early
    (several lots), UP swings cheap in the middle, profitable completion by the close; never a lot sold."""
    c_ = pcfg(mode="PCT", add_qty="0.5", seed_downside_usd="0.6")
    q, c, fl = {UP: Z, DN: Z}, {UP: Z, DN: Z}, []
    path = ([(t, "0.55") for t in range(0, 120, 5)] + [(t, "0.35") for t in range(120, 210, 5)]
            + [(t, "0.45") for t in range(210, 295, 5)])
    kinds, od = [], None
    for t, b in path:
        if od is not None and od["price"] >= WW.bid_of(od["side"], bk(b)):
            _fill(q, c, fl, od)                                   # touched: fills (synthetic)
        od, tr = prop(q, c, fl, bk(b), t, c_)
        if od is not None:
            assert od["post_only"] is True and od["price"] <= WW.bid_of(od["side"], bk(b))
            kinds.append((WW.phase_of(D(t), c_), od["kind"], od["side"], od["price"]))
            assert min(WW.reserved(q, c, [(od["side"], od["qty"], od["price"], Z)]).values()) >= min(
                -c_["seed_downside_usd"], min(WW.reserved(q, c, []).values()))
    early_fills = [f for f in fl[:]]
    assert sum(1 for k in kinds if k[0] == "EARLY" and k[1] == "ACQUIRE") >= 3, kinds
    assert len(early_fills) >= 3
    assert any(k[1] == "COMPLETE" for k in kinds), kinds
    assert all(k[1] == "COMPLETE" for k in kinds if k[0] == "LATE_COMPLETION")
    assert WW.floor(q, c) > 0, (q, c, kinds)
    assert q[UP] > 0 and q[DN] > 0


def test_not_starved_on_a_normal_opening_book():
    c_ = pcfg()
    for b in ("0.45", "0.50", "0.55"):
        q, c, fl = {UP: Z, DN: Z}, {UP: Z, DN: Z}, []
        n = 0
        for t in range(0, 120, 3):
            o, _ = prop(q, c, fl, bk(b), t, c_)
            if o is not None:
                n += 1
                _fill(q, c, fl, o, D("0.5"))                     # partial fills
        assert n >= 3 and q[UP] + q[DN] >= D("1"), (b, n, q)       # several lots; asymmetry allowed
        assert min(WW.reserved(q, c, []).values()) >= -c_["seed_downside_usd"]


def test_middle_complement_on_swing_beyond_imbalance():
    c_ = pcfg(add_qty="1", mode="DOWNSIDE", downside_usd="1")
    q, c, fl = inv((UP, 2, "0.50"), (DN, 2, "0.40"))
    o, _ = prop(q, c, fl, bk("0.70"), 150, c_)                   # DOWN bid 0.28 + 0.50 <= 1 - d
    assert o["side"] == DN and o["kind"] == "COMPLEMENT"
    assert min(WW.reserved(q, c, [(DN, o["qty"], o["price"], Z)]).values()) >= -D("1")
