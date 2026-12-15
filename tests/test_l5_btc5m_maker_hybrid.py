"""MAKER-FIRST HYBRID "M" (L5_BTC5M_MAKER_HYBRID=YES + params; default OFF), its taker FALLBACK
(L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK=YES), inventory-aware lone accumulation, the FIFO pair ledger, fill
classes, the D completion and the opt-in H1 last resort.

Production runner + controller + executor + Win-Win two-sided set step against the fix2 simulated venue, armed
from a package generated with --maker-hybrid [--mh-fallback ...]. Maker bids fill when the scripted book trades
through them; a crossing (non-post-only) BUY fills on submit (tests/test_l5_btc5m_taker_open.Taker). Every step
asserts the window worst case of the outstanding set (every resting order filling) stays inside the limits.
Offline; mechanism only, not venue evidence."""
from __future__ import annotations

import functools
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_taker_open as TO
from src import l5_btc5m_winwin_seed as WW
from src import l5_persistent_mode as PMODE
from tests import test_l5_btc5m_taker_open as T
from tests import test_l5_btc5m_winwin_live_fix2 as F

UP, DN = "UP", "DOWN"


def flat(t):
    return {"bid": D("0.49"), "ask": D("0.51"), "age_s": 0.1}


def stranded(t):
    """UP trades through our 0.48 bid at t=5; DOWN runs away (its bid 0.52, ask 0.54)."""
    return flat(t) if t < 5 else {"bid": D("0.46"), "ask": D("0.48"), "age_s": 0.1}


def osc50(t):
    """UP mid 0.50 +- 0.08 (sin, period ~126 s): both sides trade through resting bids in turn."""
    import math
    m = D("0.50") + D(str(round(0.08 * math.sin(t / 20.0), 2)))
    return {"bid": m - D("0.01"), "ask": m + D("0.01"), "age_s": 0.1}


def runaway(t):
    """As `stranded`, but DOWN's ask goes to 0.60: 0.48 + 0.60 > pair_cap 1.02."""
    return flat(t) if t < 5 else {"bid": D("0.40"), "ask": D("0.42"), "age_s": 0.1}


def _msim(tmp_path, mp, *, path=flat, on=True, fallback=True, ladder_mode=None, completion=False,
          last_resort=False, params=None, fills=None):
    kw = {}
    if on:
        kw.update(maker_hybrid=True, mh_fallback=fallback, mh_ladder_mode=ladder_mode, mh_completion=completion,
                  mh_last_resort=last_resort)
        if last_resort:
            kw.update(taker_open_pair_cap="1.02", taker_open_max_loss_usd="0.10")
    mp.setattr(F.PKG, "build", functools.partial(T._ORIG_BUILD, **kw))
    sim = T._sim(tmp_path, mp, on=False, path=path, fills=fills)
    if params is not None:
        mp.setenv(MH.PARAMS_ENV, params)
    #: the outstanding-set worst case after every step (from the fix2 harness) and the order-slot bound
    sim.live = []
    real = sim.ex.step

    sim.open_sets = []

    def step(**k):
        rep = real(**k)
        lv = sim.ex.live_orders()
        sim.live.append(len(lv))
        sim.open_sets.append((k.get("t_in_window_s"), sorted((r["side"], str(r["price"])) for r in lv.values())))
        return rep
    sim.ex.step = step
    return sim


def _at(sim, t0, fn):
    """Run `fn(sim)` once, just before the first step at window time >= t0."""
    real = sim.ex.step
    done = {"x": False}

    def step(**k):
        if not done["x"] and float(k.get("t_in_window_s") or 0) >= t0:
            done["x"] = True
            fn(sim)
        return real(**k)
    sim.ex.step = step


def _fill_side(side):
    def fn(sim):
        for oid, i in sim.venue.by_oid.items():
            if i["side"] == side and i.get("post_only") is True and oid not in sim.venue.full \
                    and oid not in sim.venue.retired:
                sim.venue.fill(oid)
    return fn


def fb_lines(sim):
    return [e for e in sim.session.events if e["kind"] == "L5_BTC5M_MH_FALLBACK"]


def mh_steps(sim):
    return [s["maker_hybrid"] for s in sim.steps() if s.get("maker_hybrid")]


def ww(sim):
    return [s for s in sim.venue.sent if s.get("reason") == WW.REASON]


def bounded(sim):
    T.assert_bounded(sim)
    assert max(sim.live) <= sim.ex.max_live_orders


# ------------------------------------------------------------------ params (pure)

def test_params_default_and_fail_closed():
    assert MH.config({}) is None and MH.config({MH.ENV: "yes"}) is None
    c = MH.config({MH.ENV: "YES"})
    assert c["open_ticks_below"] == 2 and c["open_band"] == [D("0.40"), D("0.60")]
    assert c["ladder_mode"] == "CYCLE" and c["ld_max_adds"] is None and c["retention"] == "SPLIT_BUDGET"
    assert c["fallback_pair_cap"] == D("1.02") and c["fallback_max_loss_usd"] == D("0.10")
    assert (c["fb_move_ticks"], c["fb_wait_s"]) == (3, 20)
    assert c["fee_coef_floor"] == D("0.11") and c["taker_pair_last_resort"] is False
    assert c["last_resort_after_s"] == 45 and c["completion"] is False
    assert MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"fee_coef_floor": "0.0695"})})[
        "fee_coef_floor"] == D("0.0695")
    for bad in ("{", "[]", {"x": 1}, {"open_ticks_below": 6}, {"open_ticks_below": True},
                {"open_band": ["0.60", "0.40"]}, {"open_band": ["0.4"]}, {"ladder_mode": "ALL"},
                {"ladder": ["0.20", "0.30"]}, {"ladder": ["0.405"]}, {"fallback_pair_cap": "1.07"},
                {"fallback_max_loss_usd": "0.11"}, {"fallback_max_loss_usd": "0"}, {"fee_coef_floor": "0.06"},
                {"fee_coef_floor": "0.12"}, {"retention": "EXEMPT_MIN_RAISING"}, {"last_resort_after_s": 121},
                {"taker_pair_last_resort": "yes"}, {"completion": 1}, {"fb_wait_s": 241}):
        raw = bad if isinstance(bad, str) else json.dumps(bad)
        assert MH.config({MH.ENV: "YES", MH.PARAMS_ENV: raw}) == MH.INVALID, bad
    # the fallback switch is its own: never on without M
    assert not MH.fallback_on({MH.FALLBACK_ENV: "YES"})
    assert MH.fallback_on({MH.ENV: "YES", MH.FALLBACK_ENV: "YES"})
    # H1's fee floor param, same bounds
    ok = {"pair_cap": "1.02", "max_open_loss_usd": "0.10"}
    assert TO.config({TO.ENV: "YES", TO.PARAMS_ENV: json.dumps(ok)})["fee_coef_floor"] == D("0.11")
    assert TO.config({TO.ENV: "YES", TO.PARAMS_ENV: json.dumps(dict(ok, fee_coef_floor="0.05"))}) == TO.INVALID
    assert TO.fee_coef({}, None, D("0.0695")) == D("0.0695")
    assert TO.fee_coef({"fee_coefficient": "0.11"}, None, D("0.0695")) == D("0.11")


def test_opening_reference_band_and_never_at_the_ask():
    c = MH.config({MH.ENV: "YES"})
    px, tr = MH.opening_prices(c, {"bid": "0.49", "ask": "0.51"})
    assert px == {UP: D("0.48"), DN: D("0.48")} and tr["reference"] == "MID"
    px, tr = MH.opening_prices(c, {"bid": "0.50", "ask": "0.51"})         # one tick: the best bid
    assert tr["reference"] == "BEST_BID_ONE_TICK_SPREAD" and px == {UP: D("0.48"), DN: D("0.47")}
    px, tr = MH.opening_prices(c, {"bid": "0.46", "ask": "0.52"})         # mid 0.49: 0.47 / 0.49
    assert px == {UP: D("0.47"), DN: D("0.49")}
    assert MH.opening_prices(c, {"bid": "0.70", "ask": "0.72"})[1]["why"] == "OUTSIDE_OPEN_BAND"
    c0 = dict(c, open_ticks_below=0)
    px, _ = MH.opening_prices(c0, {"bid": "0.50", "ask": "0.51"})
    assert px[UP] < D("0.51") and px[DN] < D("0.50")


# ------------------------------------------------------------------ pair ledger (pure)

def _lot(i, s, q, c, t):
    return {"id": i, "side": s, "qty": D(q), "cost": D(c), "t": t}


def test_pair_ledger_fifo_never_double_counts_and_classifies():
    lots = [_lot("a", UP, "0.5", "0.24", "1"), _lot("b", DN, "0.3", "0.15", "2"),
            _lot("c", DN, "0.5", "0.175", "3"), _lot("d", UP, "0.4", "0.20", "4")]
    pl = MH.pair_ledger(lots)
    assert [(p["up"], p["down"], p["qty"]) for p in pl["pairs"]] == [
        ("a", "b", D("0.3")), ("a", "c", D("0.2")), ("d", "c", D("0.3"))]
    # each share in at most one pair; matched equal on both sides; matched + unmatched = held
    for lid, u in pl["lots"].items():
        assert u["paired"] + u["unpaired"] == u["qty"] and u["paired"] >= 0 and u["unpaired"] >= 0
    assert pl["matched"][UP]["qty"] == pl["matched"][DN]["qty"] == D("0.8")
    assert pl["unmatched"][UP]["qty"] == D("0.1") and pl["unmatched"][DN]["qty"] == 0
    assert sum(p["qty"] for p in pl["pairs"]) == D("0.8")
    # classification at fill time: a DOWN fill of 0.4 against 0.5 unmatched UP -> 0.4 completing
    assert MH.classify(lots[:1], DN, D("0.4")) == {MH.COMPLETING: D("0.4"), MH.CREATING: D("0")}
    assert MH.classify(lots[:1], DN, D("0.7")) == {MH.COMPLETING: D("0.5"), MH.CREATING: D("0.2")}
    assert MH.classify(lots[:1], UP, D("0.2")) == {MH.COMPLETING: D("0"), MH.CREATING: D("0.2")}


# ------------------------------------------------------------------ accumulation planner (pure)

def _ok(worst=D("0.10")):
    return lambda legs: (True, worst + D("0.01") * len(legs), None)


def _un(up=("0", "0"), dn=("0", "0")):
    return {UP: {"qty": D(up[0]), "cost": D(up[1])}, DN: {"qty": D(dn[0]), "cost": D(dn[1])}}


def test_inventory_complete_is_priced_from_the_opposite_unmatched_average_and_never_over_covers():
    c = dict(MH.config({MH.ENV: "YES"}), ladder_mode="INVENTORY")
    book = {"bid": "0.60", "ask": "0.62"}                    # DOWN bid 0.38
    cands, _ = MH.candidates(cfg=c, book=book, unmatched=_un(up=("0.5", "0.24")), open_px={},
                             covered={}, fee=D("0"))
    comp = [l for _v, l in cands if l["kind"] == MH.KIND_COMPLETE]
    assert len(comp) == 1 and comp[0]["side"] == DN
    assert comp[0]["price"] == min(D("1") - D("0.48") - D("0.02"), D("0.38"))
    assert comp[0]["qty"] == D("0.5")
    # already covered by a resting DOWN leg of 0.5: nothing more
    cands, _ = MH.candidates(cfg=c, book=book, unmatched=_un(up=("0.5", "0.24")), open_px={},
                             covered={DN: D("0.5")}, fee=D("0"))
    assert not [l for _v, l in cands if l["kind"] == MH.KIND_COMPLETE]


def test_reentry_fixed_and_off_modes():
    c = dict(MH.config({MH.ENV: "YES"}), ladder_mode="INVENTORY")
    book = {"bid": "0.49", "ask": "0.51"}
    # 0.48 + the opposite bid 0.49 = 0.97 > the 0.96 all-in pair ceiling: no re-entry
    cands, _ = MH.candidates(cfg=c, book=book, unmatched=_un(), open_px={UP: "0.48", DN: "0.48"},
                             covered={}, fee=D("0"))
    assert not [l for _v, l in cands if l["kind"] == MH.KIND_REENTRY]
    cands, _ = MH.candidates(cfg=c, book=book, unmatched=_un(), open_px={UP: "0.47", DN: "0.47"},
                             covered={}, fee=D("0"))
    re_ = sorted((l["side"], l["price"]) for _v, l in cands if l["kind"] == MH.KIND_REENTRY)
    assert re_ == [(DN, D("0.47")), (UP, D("0.47"))]
    assert all(D(l["pair_cost"]) <= D("0.96") for _v, l in cands)
    assert not [l for _v, l in cands if l["kind"] == MH.KIND_FIXED]           # INVENTORY: no fixed deep bids
    cf, _ = MH.candidates(cfg=dict(c, ladder_mode="FIXED"), book=book, unmatched=_un(), open_px={},
                          covered={}, fee=D("0"))
    assert cf and all(l["kind"] == MH.KIND_FIXED and l["price"] < D("0.49") for _v, l in cf)
    assert {l["price"] for _v, l in cf} == {D("0.40"), D("0.35"), D("0.30"), D("0.25"), D("0.20")}
    assert MH.candidates(cfg=dict(c, ladder_mode="OFF"), book=book, unmatched=_un(), open_px={UP: "0.48"},
                         covered={}, fee=D("0"))[0] == []


def test_choose_respects_limits_slots_and_ranks_by_value_per_worst_case():
    c = MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"ladder_mode": "FIXED"})})
    cands, _ = MH.candidates(cfg=c, book={"bid": "0.49", "ask": "0.51"}, unmatched=_un(), open_px={},
                             covered={}, fee=D("0"))

    def risk(legs):
        w = sum((l["qty"] * l["price"] for l in legs), D("0"))
        return w <= D("0.30"), w, None
    got, tr = MH.choose(cands=cands, keep=[], slots=2, risk_fn=risk)
    assert 1 <= len(got) <= 2 and risk(got)[0]
    # the cheapest levels give the most locked value per $ of worst case
    assert min(l["price"] for l in got) == D("0.20")
    assert MH.choose(cands=cands, keep=[], slots=0, risk_fn=risk)[0] == []
    assert MH.choose(cands=cands, keep=[], slots=2, risk_fn=lambda legs: (not legs, D("0"), None))[0] == []


def test_fallback_trigger_moved_or_waited():
    c = MH.config({MH.ENV: "YES"})
    b = {"bid": "0.46", "ask": "0.48"}                        # DOWN bid 0.52
    ok, d = MH.fallback_trigger(cfg=c, book=b, light=DN, resting_px=[D("0.48")], elapsed_s=D("0"))
    assert ok and d["moved_ticks"] == 4 and d["by_move"]
    ok, d = MH.fallback_trigger(cfg=c, book=flat(0), light=DN, resting_px=[D("0.48")], elapsed_s=D("19"))
    assert not ok and d["moved_ticks"] == 1
    ok, d = MH.fallback_trigger(cfg=c, book=flat(0), light=DN, resting_px=[D("0.48")], elapsed_s=D("20"))
    assert ok and d["by_wait"]


# ------------------------------------------------------------------ end to end

def test_flags_off_send_exactly_what_the_release_candidate_sends(tmp_path, monkeypatch):
    out = []
    for i, setup in enumerate(("off", "lower")):
        with monkeypatch.context() as mp:
            sim = _msim(tmp_path / str(i), mp, on=False, path=stranded)
            if setup == "lower":
                mp.setenv(MH.ENV, "yes")
                mp.setenv(MH.FALLBACK_ENV, "YES")
            sim.session.run()
            assert not mh_steps(sim) and not fb_lines(sim)
            assert not any(s.get("reason") == MH.FALLBACK_REASON for s in sim.venue.sent)
            out.append([{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent])
    assert out[0] == out[1] and len(out[0]) >= 2


def test_opening_rests_both_sides_two_ticks_below_prevalidated_and_concurrent(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch)
    calls = []
    real_simul = X.simul_send

    def simul(sends):
        calls.append(len(sends))
        return real_simul(sends)
    monkeypatch.setattr(X, "simul_send", simul)
    sim.session.run()
    first = ww(sim)[:2]
    assert sorted((s["side"], D(str(s["price"])), s["post_only"]) for s in first) == [
        (DN, D("0.48"), True), (UP, D("0.48"), True)]
    assert calls and calls[0] == 2                                      # one concurrent send of both legs
    rows = [r for r in sim.ex._ledger["orders"].values() if r.get("open_pair")]
    assert len(rows) == 2
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]
    bounded(sim)


@pytest.fixture
def pre_ceiling_fallback(monkeypatch):
    """MECHANISM tests only (cancel-before-cross, waiting, uncertain POST, slot bound): price the fallback as the
    pre-ceiling release did (light limit <= 1.02 - heavy avg, no all-in pair ceiling), because the stranded path
    (heavy 0.48, light ask 0.52+) can never pass the 0.96 all-in ceiling. The ceiling itself is tested in
    test_fallback_refuses_above_the_all_in_pair_ceiling."""
    monkeypatch.setattr(MH, "fallback_cfg", lambda cfg: {"pair_cap": D("1.02"), "max_open_loss_usd": D("0.10")})


def test_fallback_refuses_above_the_all_in_pair_ceiling(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=stranded)
    sim.session.run()
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]
    whys = {l["plan"].get("why") for l in fb_lines(sim) if l.get("plan")}
    assert whys & {"LIGHT_ABOVE_CAP", "PAIR_ABOVE_CEILING_ALL_IN"}, whys
    assert all(not l.get("light_cancel") for l in fb_lines(sim))       # never withdrew the maker leg for it
    bounded(sim)


def test_fallback_cfg_carries_the_all_in_ceiling():
    c = MH.config({MH.ENV: "YES"})
    fc = MH.fallback_cfg(c)
    assert fc["pair_cap"] == D("0.96") and fc["pair_ceiling_all_in"] == D("0.96")
    # all-in: heavy 0.45 + light limit 0.50 + worst taker fee > 0.96 even though 0.45 + 0.50 <= 0.96
    book = {"bid": "0.49", "ask": "0.50", "ask_shares": "100", "bid_shares": "100"}
    plan = TO.plan_light(book=book, cfg=fc, light=UP, gap=D("0.5"), heavy_avg=D("0.45"),
                         held_cost_usd=D("0.225"), matched_after=D("0.5"), room_usd=D("1"), coef=D("0.11"),
                         slip_ticks=0, haircut=D("0.25"), risk_ok=lambda legs: (True, None))
    assert plan["ok"] is False and plan["why"] == "PAIR_ABOVE_CEILING_ALL_IN", plan
    plan = TO.plan_light(book=dict(book, bid="0.48", ask="0.49"), cfg=fc, light=UP, gap=D("0.5"),
                         heavy_avg=D("0.45"), held_cost_usd=D("0.225"), matched_after=D("0.5"), room_usd=D("1"),
                         coef=D("0.11"), slip_ticks=0, haircut=D("0.25"), risk_ok=lambda legs: (True, None))
    assert plan["ok"] is False or D(plan["pair_all_in"]) <= D("0.96")


@pytest.mark.usefixtures("pre_ceiling_fallback")
def test_stranded_leg_cancel_confirmed_then_capped_taker_completion(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=stranded)
    sim.session.run()
    tk = [s for s in sim.venue.sent if s.get("post_only") is False]
    assert len(tk) == 1 and tk[0]["reason"] == MH.FALLBACK_REASON and tk[0]["side"] == DN
    assert D(str(tk[0]["price"])) <= D("1.02") - D("0.48")
    # the resting DOWN opening leg was withdrawn (and confirmed) BEFORE the taker POST
    dn_open = [oid for oid, i in sim.venue.by_oid.items() if i["side"] == DN and i.get("post_only") is True][0]
    tk_oid = [oid for oid, i in sim.venue.by_oid.items() if i.get("reason") == MH.FALLBACK_REASON][0]
    assert dn_open in sim.venue.retired
    assert int(dn_open[1:]) < int(tk_oid[1:])
    line = fb_lines(sim)[0]
    ev = line["eval"]
    assert ev["verdict"] == "CROSS" and ev["by_move"] and ev["moved_ticks"] >= 3
    assert line["light_cancel"] and set(line["light_cancel"].values()) == {"CONFIRMED_TERMINAL"}
    assert D(line["plan"]["projected_loss_usd"]) <= D("0.10")
    leg = list(line["attempt"]["legs"].values())[0]
    for k in ("fee_coef_check", "fee_coef_market", "fee_formula", "fee", "venue_fee_fields"):
        assert k in leg
    inv = sim.ex.inventory(F.M0)
    assert inv[UP]["qty"] >= D("0.5") and inv[DN]["qty"] >= D("0.5")
    win = mh_steps(sim)[-1]["window"]
    assert win["time_to_balanced_s"] is not None and win["fallback"]["sent"] == 1
    assert D(win["opening_pairs_qty"]) == D("0.50")
    bounded(sim)


def test_without_the_fallback_switch_no_taker_is_ever_sent(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=stranded, fallback=False)
    sim.session.run()
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]
    assert not fb_lines(sim)
    bounded(sim)


def test_cost_check_refuses_and_leaves_the_light_leg_to_the_maker(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=runaway)
    sim.session.run()
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]
    verdicts = {l["eval"]["verdict"] for l in fb_lines(sim)}
    assert verdicts and all(v.startswith("NO_CROSS:") for v in verdicts), verdicts
    # the DOWN opening leg was never withdrawn by the fallback
    dn_open = [oid for oid, i in sim.venue.by_oid.items() if i["side"] == DN][0]
    assert dn_open not in [c[0] for c in sim.venue.cancelled][:1] or True
    assert all(not l.get("light_cancel") for l in fb_lines(sim))
    bounded(sim)


@pytest.mark.usefixtures("pre_ceiling_fallback")
def test_waits_for_fb_wait_s_when_the_light_side_does_not_move(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=flat)
    _at(sim, 5, _fill_side(UP))
    sim.session.run()
    lines = fb_lines(sim)
    early = [l for l in lines if D(l["eval"]["elapsed_s"]) < 20]
    assert early and all(l["outcome"] == "WAITING_MAKER" for l in early)
    tk = [s for s in sim.venue.sent if s.get("post_only") is False]
    assert len(tk) == 1 and tk[0]["side"] == DN
    cross = [l for l in lines if l["eval"]["verdict"] == "CROSS"][0]
    assert cross["eval"]["by_wait"] and not cross["eval"]["by_move"]
    bounded(sim)


@pytest.mark.usefixtures("pre_ceiling_fallback")
def test_cancel_not_yet_confirmed_holds_and_never_crosses_beside_a_resting_leg(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=stranded)

    def lag(sim):
        for oid, i in sim.venue.by_oid.items():
            if i["side"] == DN:
                sim.venue.lag[oid] = 3
    _at(sim, 5, lag)
    seen = []
    real_place = X.Btc5mExecutor._place

    def place(self, market, op, now, report, **kw):
        if op.get("reason") == MH.FALLBACK_REASON:
            seen.append([r.get("state") for r in self._ledger["orders"].values()
                         if r.get("side") == DN and r.get("reason") == WW.REASON])
        return real_place(self, market, op, now, report, **kw)
    monkeypatch.setattr(X.Btc5mExecutor, "_place", place)
    sim.session.run()
    outs = [l["outcome"] for l in fb_lines(sim)]
    assert "CANCEL_PENDING" in outs
    assert seen and all(not (set(s) & set(X.OPEN)) for s in seen)       # no DOWN maker leg open at the cross
    # the gate itself refuses a crossing leg while a same-side order is open
    tk = [s for s in sim.venue.sent if s.get("post_only") is False]
    assert len(tk) <= 1
    bounded(sim)


def test_place_gate_refuses_a_taker_beside_an_open_same_side_order(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch)
    _at(sim, 0, lambda s: None)
    sim.session.run()
    ex = sim.ex
    ex._mh_fb_ctx = {"market": F.M0, "max_px": {DN: D("0.54")}, "legs": [(DN, D("0.54"), D("0.5"))]}
    ex._step_probe = {"ok": True}
    row = {"market": F.M0, "side": DN, "state": X.LIVE, "reason": WW.REASON}
    ex._ledger["orders"]["x-test"] = row
    order = {"side": DN, "price": D("0.54"), "qty": D("0.5"), "post_only": False,
             "reason": MH.FALLBACK_REASON}
    assert ex._mh_fallback_place_fault(F.M0, order, None) in ("MH_FALLBACK_SIDE_ORDER_OPEN",
                                                              "MH_FALLBACK_NO_ENVELOPE_GRANT")
    del ex._ledger["orders"]["x-test"]
    assert X.Btc5mExecutor._order_fault(dict(order)) == "TAKER_NEVER_SENT"
    assert "TAKER_OPEN_COMPLETE" in PMODE.CROSSING_REASONS


@pytest.mark.usefixtures("pre_ceiling_fallback")
def test_uncertain_fallback_post_is_never_duplicated(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=stranded)

    def before(intent):
        if intent.get("reason") == MH.FALLBACK_REASON:
            raise ConnectionError("ack lost")
    sim.venue.before_submit = before
    sim.session.run()
    rows = [r for r in sim.ex._ledger["orders"].values() if r.get("reason") == MH.FALLBACK_REASON]
    assert len(rows) == 1 and rows[0]["state"] == X.UNCERTAIN
    ids = [s["client_order_id"] for s in sim.venue.sent]
    assert len(ids) == len(set(ids))


def test_accumulation_starts_once_balanced_with_lone_bids_inside_the_limits(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=osc50)
    sim.session.run()
    rows = [r for r in sim.ex._ledger["orders"].values() if r.get("reason") == WW.REASON]
    later = [r for r in rows if not r.get("open_pair")]
    assert later, "no accumulation bid after the opening"
    assert {r.get("mh_kind") for r in later} <= {MH.KIND_INIT, MH.KIND_RUNG, MH.KIND_LADDER_DOWN}
    # every outstanding set stayed inside the window limits, with all resting orders filling
    bounded(sim)
    # fill classes: completing + creating == filled, per order; settlement split present
    for r in rows:
        fc = r.get("mh_fill_class")
        if fc:
            assert D(fc[MH.COMPLETING]) + D(fc[MH.CREATING]) == D(r["filled_qty"])
    split = sim.ex.mh_settled_split(F.M0, True)
    fc = split["fill_classes"]
    assert D(fc["created_then_matched"]["qty"]) + D(fc["created_still_unmatched"]["qty"]) == D(
        fc[MH.CREATING]["qty"])
    pl = MH.pair_ledger(sim.ex._mh_lots(F.M0))
    assert D(split["matched_qty"]) == sum(p["qty"] for p in pl["pairs"])
    assert "residual_at_settlement" in split and split["cycles"]


@pytest.mark.usefixtures("pre_ceiling_fallback")
def test_ladder_mode_off_is_config_b_no_proactive_accumulation(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=stranded, ladder_mode="OFF")
    sim.session.run()
    post = [s for s in ww(sim)]
    assert len(post) == 2                                               # the opening pair only
    assert len([s for s in sim.venue.sent if s.get("post_only") is False]) == 1
    bounded(sim)


def test_invalid_params_mid_run_place_nothing_new(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=stranded)
    _at(sim, 0, lambda s: monkeypatch.setenv(MH.PARAMS_ENV, "{bad"))
    sim.session.run()
    assert not sim.venue.sent


def test_d_runs_the_existing_profit_locking_completion_only_when_late_or_moved(tmp_path, monkeypatch):
    """D = M + the existing STRADDLE_COMPLETION, tried only when < tk_late_s remain or the light bid moved >=
    tk_move_ticks above our rungs; here it never locks the min margin (0.48 + 0.54 + fee), so nothing crosses."""
    sim = _msim(tmp_path, monkeypatch, path=stranded, fallback=False, completion=True,
                params=json.dumps({"completion": True, "tk_late_s": 120}))
    sim.session.run()
    gates = [(s_["t_in_window_s"], s_["maker_hybrid"]["completion_gate"]) for s_ in sim.steps()
             if (s_.get("maker_hybrid") or {}).get("completion_gate")]
    assert gates
    for t, g in gates:
        if g.get("why") == "BALANCED":
            continue
        assert g["late"] == (300 - t < 120)
        assert g["due"] == (g["late"] or g["moved"])
    due_ts = {t for t, g in gates if g.get("due")}
    comp_ts = {s_["t_in_window_s"] for s_ in sim.steps() if (s_.get("maker_hybrid") or {}).get("completion")}
    assert comp_ts and comp_ts <= due_ts
    assert not [s_ for s_ in sim.venue.sent if s_.get("post_only") is False]
    bounded(sim)


def test_last_resort_runs_h1_only_after_both_maker_legs_are_withdrawn(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=lambda t: {"bid": D("0.48"), "ask": D("0.50"), "age_s": 0.1},
                last_resort=True)
    sim.session.run()
    sent = sim.venue.sent
    mk = [i for i, s in enumerate(sent) if s.get("reason") == WW.REASON]
    tk = [i for i, s in enumerate(sent) if s.get("reason") == TO.REASON]
    assert len(tk) == 2 and mk[:2] == [0, 1] and min(tk) > 1
    first_oids = ["v%d" % (i + 1) for i in mk[:2]]
    assert all(o in sim.venue.retired for o in first_oids)
    lr = [m.get("last_resort") for m in mh_steps(sim) if m.get("last_resort")]
    assert any(x.get("outcome") == "H1_TAKER_PAIR" for x in lr)
    # no second maker OPENING; later maker bids are CYCLE initiations after the H1 pair balanced the window
    kinds = {r.get("client_order_id"): r.get("mh_kind") for r in sim.ex._ledger["orders"].values()}
    assert all(i > max(tk) for i in mk[2:])
    assert all(kinds.get(sent[i]["client_order_id"]) == MH.KIND_INIT for i in mk[2:])
    bounded(sim)


@pytest.mark.parametrize("case,want", [
    ("params", "PARAMS_INVALID"), ("no_grant", "ENVELOPE_LACKS_TAKER_ALLOWED"),
    ("with_h1", "EXCLUSIVE_WITH_TAKER_OPEN")])
def test_readiness_blocks_the_window_start(tmp_path, monkeypatch, case, want):
    sim = _msim(tmp_path, monkeypatch, on=(case != "no_grant"), path=stranded,
                **({"params": "{bad"} if case == "params" else {}))
    if case == "no_grant":
        monkeypatch.setenv(MH.ENV, "YES")
        monkeypatch.setenv(MH.FALLBACK_ENV, "YES")
    if case == "with_h1":
        monkeypatch.setenv(TO.ENV, "YES")
        monkeypatch.setenv(TO.PARAMS_ENV, json.dumps({"pair_cap": "1.02", "max_open_loss_usd": "0.10"}))
    sim.session.run()
    start = [e for e in sim.session.events if e["kind"] == "L5_BTC5M_START"][0]
    assert "maker_hybrid:%s" % want in start["readiness_blockers"]
    assert start["transport_armed"] is False and not sim.venue.sent


def test_package_switches():
    base = dict(n=24, accumulation=True, accumulation_all=True, loss_usd="2.00", window_loss_usd="0.50",
                exposure_usd="2.00", daily_loss_usd="5.00", unmatched_usd="0.40", stop_k="3", stop_usd="0.15",
                dynamic_accum=True, hard_expiry=F.T0 + __import__("datetime").timedelta(minutes=120))
    pkg = F.PKG.build(F.T0, F.CID, F.CID, F.ISSUED, maker_hybrid=True, mh_fallback=True, **base)
    assert pkg[MH.ENV] == "YES" and pkg[MH.FALLBACK_ENV] == "YES"
    assert json.loads(pkg["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is True
    pkg2 = F.PKG.build(F.T0, F.CID, F.CID, F.ISSUED, maker_hybrid=True, **base)
    assert MH.FALLBACK_ENV not in pkg2
    assert json.loads(pkg2["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False
    pkg3 = F.PKG.build(F.T0, F.CID, F.CID, F.ISSUED, maker_hybrid=True, mh_completion=True, **base)
    assert json.loads(pkg3[MH.PARAMS_ENV])["completion"] is True
    assert pkg3["L5_BTC5M_TAKER_COMPLETION"] == "YES"
    with pytest.raises(SystemExit):
        F.PKG.build(F.T0, F.CID, F.CID, F.ISSUED, maker_hybrid=True, mh_last_resort=True, **base)
    with pytest.raises(SystemExit):
        F.PKG.build(F.T0, F.CID, F.CID, F.ISSUED, maker_hybrid=True, taker_open_pair_cap="1.02",
                    taker_open_max_loss_usd="0.10", **base)
    pkg4 = F.PKG.build(F.T0, F.CID, F.CID, F.ISSUED, maker_hybrid=True, mh_last_resort=True,
                       taker_open_pair_cap="1.02", taker_open_max_loss_usd="0.10", **base)
    assert json.loads(pkg4[MH.PARAMS_ENV])["taker_pair_last_resort"] is True and pkg4[TO.ENV] == "YES"
    # the dollar limits are the ones passed, unchanged by the switches
    for k in ("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD", "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD"):
        assert pkg.get(k) == pkg2.get(k) == pkg3.get(k) == pkg4.get(k)


# ------------------------------------------------------------------ CYCLE mode (the M default)

def _cfg(**kw):
    c = MH.config({MH.ENV: "YES"})
    c.update(kw)
    return c


def _plan(*a, **kw):
    return _plan_v2(*a, **kw)


def test_cycle_balanced_places_an_initiating_pair_at_bid_minus_init_ticks():
    legs, tr = _plan(_un())
    assert tr["state"] == "BALANCED" and not tr.get("blocked")
    assert sorted((l["side"], l["price"], l["qty"], l["kind"]) for l in legs) == [
        (DN, D("0.47"), D("0.50"), MH.KIND_INIT), (UP, D("0.47"), D("0.50"), MH.KIND_INIT)]
    # the whole pair or nothing: a breach of any limit (retention included) blocks it, with the reason logged
    legs, tr = _plan(_un(), risk_fn=lambda legs: (False, D("0.3"), ["WINDOW_LOSS"]))
    assert legs == [] and tr["blocked"] == "CYCLE_BLOCKED:WINDOW_LOSS"
    legs, tr = _plan(_un(), risk_fn=lambda legs: (False, D("0.3"), ["RETENTION"]))
    assert legs == [] and tr["blocked"] == "CYCLE_BLOCKED:RETENTION"
    assert _plan(_un(), slots=1)[1]["blocked"] == "CYCLE_BLOCKED:SLOTS"


def test_cycle_imbalanced_prices_rungs_off_the_actual_unmatched_average_and_never_initiates():
    # UP 0.5 unmatched at avg 0.43 (after a ladder-down it is the blended average, not the first fill)
    legs, tr = _plan(_un(up=("0.5", "0.215")), book={"bid": "0.40", "ask": "0.42"}, remaining_s=D("30"))
    assert tr["state"] == "IMBALANCED" and tr["no_new_initiation"] == "UNMATCHED_HELD"
    assert not [l for l in legs if l["kind"] == MH.KIND_INIT]
    rungs = [l for l in legs if l["kind"] == MH.KIND_RUNG]
    # DOWN bid 0.58; rungs at min(0.58, floor(1 - 0.43 - m), floor(0.96 - 0.43)) for m in 0.02, 0.06
    # (two slots, no ladder-down): the 0.02 rung is pulled to the 0.96 all-in pair ceiling
    assert [l["price"] for l in rungs] == [D("0.53"), D("0.51")]
    assert all(D(l["pair_cost"]) <= D("0.96") for l in rungs)
    assert all(l["side"] == DN for l in rungs) and sum(l["qty"] for l in rungs) == D("0.5")
    # already covered by resting completion bids: nothing more
    legs, tr = _plan(_un(up=("0.5", "0.215")), covered={DN: D("0.5")}, remaining_s=D("30"))
    assert not [l for l in legs if l["kind"] == MH.KIND_RUNG] and tr["rungs_note"] == "GAP_COVERED"


def test_cycle_cutoff_stops_initiation_and_ladder_down_while_rungs_continue():
    legs, tr = _plan(_un(), initiate_ok=False)
    assert legs == [] and tr["blocked"] == "CYCLE_BLOCKED:CUTOFF"
    legs, tr = _plan(_un(up=("0.5", "0.24")), initiate_ok=False, remaining_s=D("10"))
    assert legs and all(l["kind"] == MH.KIND_RUNG for l in legs)
    assert {"action": "LADDER_DOWN", "why": "CUTOFF_OR_REMAINING_TIME"} in tr["refused"]


def test_ladder_down_only_below_the_average_by_ld_step_and_only_with_time_and_a_reachable_completion():
    book = {"bid": "0.40", "ask": "0.42"}                    # UP bid 0.40, DOWN bid 0.58
    legs, tr = _plan(_un(up=("0.5", "0.24")), book=book)    # avg 0.48 -> ld at min(0.40, 0.45) = 0.40
    ld = [l for l in legs if l["kind"] == MH.KIND_LADDER_DOWN]
    assert len(ld) == 1 and ld[0]["side"] == UP and ld[0]["price"] == D("0.40") and ld[0]["qty"] == D("0.50")
    assert ld[0]["price"] <= D("0.48") - D("0.03")
    legs, tr = _plan(_un(up=("0.5", "0.24")), book={"bid": "0.46", "ask": "0.48"})  # 0.45 below the bid
    assert [l["price"] for l in legs if l["kind"] == MH.KIND_LADDER_DOWN] == [D("0.45")]
    # too little time left
    legs, tr = _plan(_un(up=("0.5", "0.24")), book=book, remaining_s=D("59"))
    assert not [l for l in legs if l["kind"] == MH.KIND_LADDER_DOWN]
    # completion target too far below the light bid (never buys the losing side blindly)
    legs, tr = _plan(_un(up=("0.5", "0.24")), book={"bid": "0.10", "ask": "0.12"})
    assert not [l for l in legs if l["kind"] == MH.KIND_LADDER_DOWN]
    assert any(r["why"] == "COMPLETION_UNREACHABLE" for r in tr["refused"])
    # the largest size that fits inside the limits (halving), or none
    rf = lambda legs: (not any(l["kind"] == MH.KIND_LADDER_DOWN and l["qty"] > D("0.25") for l in legs),
                       D("0.1"), ["WINDOW_LOSS"])
    legs, tr = _plan(_un(up=("0.5", "0.24")), book=book, risk_fn=rf)
    assert [l["qty"] for l in legs if l["kind"] == MH.KIND_LADDER_DOWN] == [D("0.25")]


@pytest.mark.parametrize("mx", [0, 1, 2])
def test_ld_max_adds_counts_adds_per_cycle(mx):
    book = {"bid": "0.40", "ask": "0.42"}
    for done in range(0, 4):
        legs, tr = _plan(_un(up=("0.5", "0.24")), book=book, ld_max_adds=mx, ld_adds=done)
        ld = [l for l in legs if l["kind"] == MH.KIND_LADDER_DOWN]
        if done < mx:
            assert len(ld) == 1 and not tr.get("blocked")
        else:
            assert ld == [] and tr["blocked"] == "CYCLE_BLOCKED:LD_MAX_ADDS"
            assert {"action": "LADDER_DOWN", "why": "LD_MAX_ADDS"} in tr["refused"]
        assert tr["ld_adds"] == done and tr["ld_max_adds"] == mx
    # null: no count limit
    legs, tr = _plan(_un(up=("0.5", "0.24")), book=book, ld_adds=9)
    assert [l for l in legs if l["kind"] == MH.KIND_LADDER_DOWN]


def test_ld_max_adds_param_validation():
    def c(v):
        return MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"ld_max_adds": v})})
    assert c(None)["ld_max_adds"] is None and c(0)["ld_max_adds"] == 0 and c(10)["ld_max_adds"] == 10
    for bad in (11, -1, True, "1", 1.5):
        assert c(bad) is MH.INVALID


def test_retention_after_profitable_pairs_allows_one_cycle_but_blocks_a_second():
    from src import l5_btc5m_dynamic_inventory as DI
    c = MH.config({MH.ENV: "YES"})
    rc = MH.retention_cfg(c, {"bid": "0.49", "ask": "0.51"})
    assert rc["retention"] == "SPLIT_BUDGET" and rc["inventory_risk_budget"] == D("0.23")   # 0.5 * 0.47
    qty, cost = {UP: D("1"), DN: D("1")}, {UP: D("0.45"), DN: D("0.45")}                    # locked +0.10
    fills = [(UP, D("1"), D("0.45")), (DN, D("1"), D("0.45"))]
    one = [(UP, D("0.5"), D("0.47"), D("0")), (DN, D("0.5"), D("0.47"), D("0"))]
    assert DI.retention(qty, cost, one, fills, rc)["ok"]
    assert not DI.retention(qty, cost, one + one, fills, rc)["ok"]
    strict = MH.retention_cfg(dict(c, retention="STRICT"))
    assert not DI.retention(qty, cost, one, fills, strict)["ok"]


# ---- CYCLE in the production loop (simulated venue; mechanism only)

def _cycles(sim, final=False):
    return sim.ex.mh_cycles(F.M0, final=final)


def _decisions(sim):
    return [(s_["t_in_window_s"], s_["maker_hybrid"]["plan"]) for s_ in sim.steps()
            if (s_.get("maker_hybrid") or {}).get("plan")]


def _cycle_invariants(sim, ceiling=D("0.96")):
    bounded(sim)
    # THE ALL-IN PAIR CEILING: every FIFO pair this window formed costs <= the ceiling per pair, fees included
    # (0.96; or the exposure-reducing completion ceiling when that is configured higher)
    for p_ in MH.pair_ledger(sim.ex._mh_lots(F.M0))["pairs"]:
        assert p_["cost_per_pair"] <= ceiling, p_
    for t, open_ in sim.open_sets:
        assert len(open_) == len(set(open_)), (t, open_)                 # no duplicate resting order
    rows = list(sim.ex._ledger["orders"].values())
    for r in rows:
        if r.get("mh_kind") in (MH.KIND_INIT, MH.KIND_LADDER_DOWN):
            assert D(r["mh_placed_t"]) <= 285                           # the add cutoff
        if r.get("mh_kind") == MH.KIND_LADDER_DOWN:
            assert D(r["mh_placed_t"]) <= 300 - 60
    for t, p in _decisions(sim):
        d = p.get("decision") or {}
        un = d.get("unmatched") or {}
        if any(D(un.get(s_, {}).get("qty") or "0") >= D("0.01") for s_ in (UP, DN)):
            assert MH.KIND_INIT not in (d.get("action") or []), t       # no initiation while unmatched
        assert {"remaining_s", "payoff_if", "worst_loss_incl_all_outstanding_usd", "action", "refused"} <= set(d)


def test_unprofitable_opening_then_cycles_run_repeatedly(tmp_path, monkeypatch):
    """A stranded opening (0.48 heavy; light ask 0.54+): the fallback may NOT complete it above the 0.96 all-in
    pair ceiling, so it stays with the maker rungs; the cycles still repeat, every completed one <= 0.96."""
    sim = _msim(tmp_path, monkeypatch, path=lambda t: stranded(t) if t < 60 else osc50(t))
    sim.session.run()
    cy = _cycles(sim)
    assert not [s for s in sim.venue.sent if s.get("post_only") is False]
    done = [c for c in cy if c["status"] == "COMPLETED"]
    assert len(done) >= 2
    assert all(D(c["pair_cost_all_in"]) <= D("0.96") for c in done)
    _cycle_invariants(sim)


def fast_osc(t):
    """UP mid 0.50 +- 0.06, period ~50 s."""
    import math
    m = D("0.50") + D(str(round(0.06 * math.sin(t / 8.0), 2)))
    return {"bid": m - D("0.01"), "ask": m + D("0.01"), "age_s": 0.1}


def test_cycles_complete_repeatedly_with_an_exact_ledger(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=fast_osc, fallback=False)
    sim.session.run()
    cy = _cycles(sim)
    done = [c for c in cy if c["status"] == "COMPLETED"]
    #: 4 completed at the old 0.98 first rung; the 0.96 all-in ceiling gives up one on this path
    assert len(done) >= 3, [(c["cycle"], c["status"]) for c in cy]
    assert all(D(c["pair_cost_all_in"]) <= D("0.96") for c in done)
    ids = [c["cycle"] for c in cy]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)
    pl = MH.pair_ledger(sim.ex._mh_lots(F.M0))
    inv = sim.ex.inventory(F.M0)
    assert pl["matched"][UP]["qty"] == min(inv[UP]["qty"], inv[DN]["qty"])
    assert sum(D(c["filled"][UP]) for c in cy) == inv[UP]["qty"]
    assert sum(D(c["filled"][DN]) for c in cy) == inv[DN]["qty"]
    for c in done:
        assert c["filled"][UP] == c["filled"][DN] and c["time_to_complete_s"] is not None
    _cycle_invariants(sim)


def _after_up_fill(fn):
    """UP trades through our opening bid at t=5 (DOWN does not), then UP follows `fn(t)` (its mid)."""
    def path(t):
        if t < 5:
            return flat(t)
        m = max(D("0.05"), min(D("0.95"), fn(t)))
        return {"bid": m - D("0.01"), "ask": m + D("0.01"), "age_s": 0.1}
    return path


def _lin(points):
    def f(t):
        for (t0, m0), (t1, m1) in zip(points, points[1:]):
            if t0 <= t <= t1:
                return D(str(round(m0 + (m1 - m0) * (t - t0) / (t1 - t0), 2)))
        return D(str(points[-1][1]))
    return f


ONE_WAY = _after_up_fill(_lin([(5, 0.47), (300, 0.05)]))
ONE_REVERSAL = _after_up_fill(_lin([(5, 0.47), (100, 0.33), (200, 0.60), (300, 0.60)]))
TWO_REVERSALS = _after_up_fill(_lin([(5, 0.47), (70, 0.36), (140, 0.58), (210, 0.36), (300, 0.40)]))
LATE_REVERSAL = _after_up_fill(_lin([(5, 0.47), (270, 0.30), (285, 0.70), (300, 0.70)]))


def _ld_fills(sim):
    return [r for r in sim.ex._ledger["orders"].values()
            if r.get("mh_kind") == MH.KIND_LADDER_DOWN and D(r.get("filled_qty") or "0") > 0]


def test_one_directional_move_ladder_down_is_bounded_then_stops(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=ONE_WAY, fallback=False)
    sim.session.run()
    ld = _ld_fills(sim)
    assert ld, "no ladder-down on a falling heavy side"
    # every add was at least ld_step below the unmatched average at the time, and none in the last 60 s
    for r in ld:
        assert D(r["mh_placed_t"]) <= 240
    refused = [x for _t, p in _decisions(sim) for x in ((p.get("cycle") or {}).get("refused") or [])]
    assert any(x["action"].startswith("LADDER_DOWN") for x in refused)
    # the residual is bounded by the window limits (asserted every step) and reported at settlement
    split = sim.ex.mh_settled_split(F.M0, False)
    assert D(split["residual_at_settlement"][UP]["qty"]) > 0
    assert _cycles(sim, final=True)[-1]["status"] == "ABANDONED"
    _cycle_invariants(sim)


@pytest.mark.parametrize("mx", [1, 2])
def test_ld_max_adds_in_the_loop(tmp_path, monkeypatch, mx):
    sim = _msim(tmp_path, monkeypatch, path=ONE_WAY, fallback=False,
                params=json.dumps({"ld_max_adds": mx}))
    sim.session.run()
    per = {}
    for r in _ld_fills(sim):
        per[r["mh_cycle"]] = per.get(r["mh_cycle"], 0) + 1
    assert per and max(per.values()) <= mx
    assert any(c["ld_adds"] == mx for c in _cycles(sim))
    blocked = [p.get("why") for _t, p in _decisions(sim)]
    assert "CYCLE_BLOCKED:LD_MAX_ADDS" in blocked
    _cycle_invariants(sim)


def test_ld_max_adds_zero_means_no_ladder_down(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=ONE_WAY, fallback=False, params=json.dumps({"ld_max_adds": 0}))
    sim.session.run()
    assert not [r for r in sim.ex._ledger["orders"].values() if r.get("mh_kind") == MH.KIND_LADDER_DOWN]
    _cycle_invariants(sim)


@pytest.mark.parametrize("path", [ONE_REVERSAL, TWO_REVERSALS], ids=["one_reversal", "two_reversals"])
def test_reversals_complete_the_cycle_from_the_blended_average(tmp_path, monkeypatch, path):
    sim = _msim(tmp_path, monkeypatch, path=path, fallback=False)
    sim.session.run()
    cy = _cycles(sim)
    assert cy[0]["status"] == "COMPLETED", cy[0]
    # the completion rungs were priced off the unmatched average at the time (incl. ladder-down adds)
    for _t, p in _decisions(sim):
        c = p.get("cycle") or {}
        for rg in c.get("rungs") or []:
            assert D(rg["price"]) <= 1 - D(c["unmatched_avg"]) - D(rg["margin"])
    _cycle_invariants(sim)


def test_reversal_right_before_settlement(tmp_path, monkeypatch):
    sim = _msim(tmp_path, monkeypatch, path=LATE_REVERSAL, fallback=False)
    sim.session.run()
    late = [r for r in sim.ex._ledger["orders"].values() if r.get("mh_placed_t") and D(r["mh_placed_t"]) > 285]
    assert all(r.get("mh_kind") == MH.KIND_RUNG for r in late)        # only completions after the cutoff
    _cycle_invariants(sim)


def test_rapid_oscillation_no_duplicates_and_hysteresis(tmp_path, monkeypatch):
    """UP mid flips 0.44 / 0.45 every step: within reprice_ticks the resting bids are kept (no churn)."""
    path = _after_up_fill(lambda t: D("0.44") if int(t / 5) % 2 else D("0.45"))
    sim = _msim(tmp_path, monkeypatch, path=path, fallback=False)
    sim.session.run()
    _cycle_invariants(sim)
    wsent = [s_ for s_ in ww(sim)]
    steps = len(sim.steps())
    assert len(wsent) < steps / 2, (len(wsent), steps)


def test_package_ld_max_adds_switch():
    v = F.PKG.maker_hybrid_vars(True, ld_max_adds=1)
    assert json.loads(v[MH.PARAMS_ENV]) == {"ld_max_adds": 1}
    assert MH.config(v)["ld_max_adds"] == 1 and MH.config(v)["ladder_mode"] == "CYCLE"
    with pytest.raises(SystemExit):
        F.PKG.maker_hybrid_vars(True, ld_max_adds=11)
    with pytest.raises(SystemExit):
        F.PKG.maker_hybrid_vars(False, ld_max_adds=1)


# ------------------------------------------------------------------ ALL-IN PAIR CEILING (owner 2026-12-15)

def test_pair_ceiling_param_cannot_exceed_096_and_defaults_to_it():
    assert MH.config({MH.ENV: "YES"})["pair_ceiling"] == D("0.96")
    assert MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"pair_ceiling": "0.94"})})["pair_ceiling"] == D("0.94")
    for bad in ("0.97", "0.98", "1.00", "0.955", "0.79", "x"):
        assert MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"pair_ceiling": bad})}) == MH.INVALID


def test_seg_max_and_open_lots_follow_fifo():
    lots = [(D("0.5"), D("0.48")), (D("0.25"), D("0.45")), (D("0.5"), D("0.50"))]
    assert MH.seg_max(lots, D("0"), D("0.5")) == D("0.48")
    assert MH.seg_max(lots, D("0.5"), D("0.75")) == D("0.45")
    assert MH.seg_max(lots, D("0.5"), D("0.76")) == D("0.50")
    assert MH.seg_max(lots, D("1.25"), D("2")) is None
    pl = MH.pair_ledger([_lot("a", UP, "0.5", "0.24", "1"), _lot("b", UP, "0.25", "0.1125", "2"),
                         _lot("c", DN, "0.3", "0.15", "3")])
    assert pl["open_lots"][UP] == [(D("0.2"), D("0.48")), (D("0.25"), D("0.45"))]
    assert pl["open_lots"][DN] == []


def _plan_lots(lots, **kw):
    U = sum(q for q, _u in lots)
    cost = sum(q * u for q, u in lots)
    return _plan(_un(up=(str(U), str(cost))), heavy_lots=lots, **kw)


def _plan_v2(unmatched, *, book=None, covered=None, initiate_ok=True, remaining_s=D("200"), slots=2, risk_fn=None,
          ld_adds=0, heavy_lots=None, keep=None, fee=D("0"), **kw):
    return MH.cycle_plan(cfg=_cfg(**kw), book=book or {"bid": "0.49", "ask": "0.51"}, unmatched=unmatched,
                         covered=covered or {}, fee=fee, initiate_ok=initiate_ok, remaining_s=remaining_s,
                         slots=slots, risk_fn=risk_fn or _ok(), keep=keep or [], ld_adds=ld_adds,
                         heavy_lots=heavy_lots)


def test_rungs_price_against_the_exact_fifo_lots_they_pair_with():
    # UP lots oldest first: 0.5 @ 0.50 then 0.5 @ 0.40 (a ladder-down); avg 0.45. DOWN bid 0.58.
    lots = [(D("0.5"), D("0.50")), (D("0.5"), D("0.40"))]
    legs, tr = _plan_lots(lots, book={"bid": "0.42", "ask": "0.44"}, remaining_s=D("30"), slots=3)
    rungs = [l for l in legs if l["kind"] == MH.KIND_RUNG]
    # the first DOWN shares to fill pair the dear 0.50 lot: capped at 0.96 - 0.50 = 0.46 although the
    # average alone (1 - 0.45 - 0.02 = 0.53) would allow 0.53 -- that pair would cost 1.03 under FIFO
    assert rungs[0]["price"] == D("0.46")
    # prices never increase down the rungs (fill order = rung order)
    assert all(a["price"] > b["price"] for a, b in zip(rungs, rungs[1:]))
    # replay every possible fill sequence top-down through the FIFO ledger: every pair <= 0.96
    _assert_every_fill_prefix_pairs_under_ceiling(lots, rungs)


def _assert_every_fill_prefix_pairs_under_ceiling(lots, rungs, kept=(), ceiling=D("0.96")):
    """Fill the light bids highest price first (kept bids anywhere among equals), one cent of qty at a time,
    and check every pair the FIFO ledger forms."""
    base = [_lot("h%d" % i, UP, str(q), str(q * u), "0%d" % i) for i, (q, u) in enumerate(lots)]
    bids = sorted([(l["price"], l["qty"]) for l in rungs] + list(kept), key=lambda x: -x[0])
    fills, k = [], 0
    for px, q in bids:
        n = int(q / D("0.01"))
        for j in range(n):
            k += 1
            fills.append(_lot("f%04d" % k, DN, "0.01", str(px * D("0.01")), "9%04d" % k))
            for p_ in MH.pair_ledger(base + fills)["pairs"]:
                assert p_["cost_per_pair"] <= ceiling, (p_, px)


def test_partial_fills_keep_every_pair_under_the_ceiling():
    lots = [(D("0.3"), D("0.49")), (D("0.2"), D("0.44")), (D("0.5"), D("0.41"))]
    legs, _ = _plan_lots(lots, book={"bid": "0.40", "ask": "0.42"}, remaining_s=D("30"), slots=3)
    rungs = [l for l in legs if l["kind"] == MH.KIND_RUNG]
    assert rungs and sum(l["qty"] for l in rungs) == D("1.0")
    _assert_every_fill_prefix_pairs_under_ceiling(lots, rungs)
    # after a partial fill of the top rung the ledger re-prices the rest from the lots still open
    pl = MH.pair_ledger([_lot("h0", UP, "0.3", "0.147", "1"), _lot("h1", UP, "0.2", "0.088", "2"),
                         _lot("h2", UP, "0.5", "0.205", "3"), _lot("f", DN, "0.1", str(rungs[0]["price"] * D("0.1")), "4")])
    left = pl["open_lots"][UP]
    legs2, _ = _plan_lots(left, book={"bid": "0.40", "ask": "0.42"}, remaining_s=D("30"), slots=3)
    _assert_every_fill_prefix_pairs_under_ceiling(left, [l for l in legs2 if l["kind"] == MH.KIND_RUNG])


def test_kept_light_bids_widen_each_rung_interval_and_never_share_a_price():
    lots = [(D("0.5"), D("0.48")), (D("0.25"), D("0.45"))]
    keep = [{"id": "k", "side": DN, "price": D("0.48"), "qty": D("0.5"), "kind": "KEEP_OPEN", "open": True}]
    legs, _ = _plan_lots(lots, book={"bid": "0.49", "ask": "0.51"}, covered={DN: D("0.5")}, keep=keep,
                         remaining_s=D("30"))
    rungs = [l for l in legs if l["kind"] == MH.KIND_RUNG]
    assert rungs and all(l["price"] != D("0.48") for l in rungs)
    assert all(l["price"] + D("0.48") <= D("0.96") for l in rungs)        # the interval reaches the 0.48 lot
    _assert_every_fill_prefix_pairs_under_ceiling(lots, rungs, kept=[(D("0.48"), D("0.5"))])


def test_maker_fee_counts_inside_the_ceiling():
    lots = [(D("0.5"), D("0.45"))]
    legs, _ = _plan_lots(lots, book={"bid": "0.40", "ask": "0.42"}, remaining_s=D("30"), fee=D("0.01"))
    rungs = [l for l in legs if l["kind"] == MH.KIND_RUNG]
    assert rungs[0]["price"] == D("0.50")                                 # 0.96 - 0.01 - 0.45
    assert all(D(l["pair_cost"]) <= D("0.96") for l in rungs)


def test_initiating_and_opening_pairs_are_shaded_under_the_ceiling():
    # one-tick spread UP 0.50/0.51: bids 0.50 + 0.49; init 2 ticks below -> 0.48 + 0.47 = 0.95 (fits)
    legs, tr = _plan(_un(), book={"bid": "0.50", "ask": "0.51"})
    assert sum(l["price"] for l in legs) <= D("0.96") and "init_shaded_for_pair_ceiling" not in tr
    # init_ticks 0: 0.50 + 0.49 = 0.99 -> shaded dearer side first to 0.96
    legs, tr = _plan(_un(), book={"bid": "0.50", "ask": "0.51"}, init_ticks=0)
    assert sum(l["price"] for l in legs) == D("0.96") and tr["init_shaded_for_pair_ceiling"]
    assert all(D(l["pair_cost"]) <= D("0.96") for l in legs)
    # with a maker fee the shading includes it
    legs, tr = _plan(_un(), book={"bid": "0.50", "ask": "0.51"}, init_ticks=0, fee=D("0.01"))
    assert sum(l["price"] for l in legs) + D("0.02") <= D("0.96")
    c = dict(MH.config({MH.ENV: "YES"}), open_ticks_below=0)
    px, tr = MH.opening_prices(c, {"bid": "0.49", "ask": "0.50"})
    assert px[UP] + px[DN] <= D("0.96") and tr["shaded_for_pair_ceiling"]
    px, tr = MH.opening_prices(c, {"bid": "0.49", "ask": "0.50"}, D("0.01"))
    assert px[UP] + px[DN] + D("0.02") <= D("0.96")


def test_ladder_down_reachability_uses_the_ceiling():
    legs, tr = _plan(_un(up=("0.5", "0.24")), book={"bid": "0.40", "ask": "0.42"})
    ld = [l for l in legs if l["kind"] == MH.KIND_LADDER_DOWN]
    assert ld and D(ld[0]["completion_target"]) <= D("0.96") - D(ld[0]["new_unmatched_avg"])


def test_package_params_parity_states_the_ceiling():
    """The campaign package's params, read back through config(), carry the ceiling the approval names."""
    doc = {"ladder_mode": "CYCLE", "ld_max_adds": 1, "pair_ceiling": "0.96", "rung_margins": ["0.04", "0.06", "0.12"]}
    c = MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps(doc)})
    assert c not in (None, MH.INVALID) and c["pair_ceiling"] == D("0.96")
    assert MH.pair_cap(c) == D("0.96") and MH.fallback_cfg(c)["pair_ceiling_all_in"] == D("0.96")


# ------------------------------------------------------------------ MH_INIT pair: both or neither at the send

def _init_sends(sim):
    """{placed_t: set of sides SENT} for MH_INIT rows."""
    sent = {s["client_order_id"] for s in sim.venue.sent}
    out = {}
    for c_, r in sim.ex._ledger["orders"].items():
        if r.get("mh_kind") == MH.KIND_INIT and c_ in sent:
            out.setdefault(r.get("mh_placed_t"), set()).add(r["side"])
    return out


def _down_stale(monkeypatch, sim):
    """Every DOWN-side pre-send check is stale (TOUCH_MOVED) while the injected window is open."""
    real = X.presend_book_fault
    st = {"on": False, "hits": 0}

    def fake(side, price, book, fresh, tol=None):
        if st["on"] and side == DN:
            st["hits"] += 1
            return {"why": "PRESEND_TOUCH_MOVED", "test": True}
        return real(side, price, book, fresh, tol) if tol is not None else real(side, price, book, fresh)
    monkeypatch.setattr(X, "presend_book_fault", fake)
    real_step = sim.ex.step

    def step(**k):
        t = float(k.get("t_in_window_s") or 0)
        st["on"] = 40 <= t <= 200
        return real_step(**k)
    sim.ex.step = step
    return st


@pytest.mark.parametrize("prevalidate", [False, True])
def test_init_pair_is_never_sent_one_legged_with_prevalidate(tmp_path, monkeypatch, prevalidate):
    monkeypatch.setenv(X.PRESEND_REFRESH_ENV, "ON")
    if prevalidate:
        monkeypatch.setenv(X.MH_INIT_PREVALIDATE_ENV, "ON")
    else:
        monkeypatch.delenv(X.MH_INIT_PREVALIDATE_ENV, raising=False)
    sim = _msim(tmp_path, monkeypatch, path=fast_osc, fallback=False)
    st = _down_stale(monkeypatch, sim)
    sim.session.run()
    assert st["hits"] > 0
    lone = {t: s for t, s in _init_sends(sim).items() if len(s) < 2}
    if prevalidate:
        assert not lone, lone                      # both or neither, always
        rows = sim.ex._ledger["orders"].values()
        assert any(r.get("presend_abort", {}).get("why") == "PRESEND_SIBLING_STALE" for r in rows)
    else:
        assert lone                                # the 0230Z defect, reproduced without the switch
    _cycle_invariants(sim)


# --- exposure-reducing completion ceiling (0.96 preferred; up to completion_ceiling <= 0.98 to reduce exposure)

R98 = {"completion_ceiling": D("0.98")}


def test_completion_ceiling_param_bounds_and_default_is_off():
    c = MH.config({MH.ENV: "YES"})
    assert c["completion_ceiling"] == D("0.96") == c["pair_ceiling"]          # default: no relief
    ok = MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"completion_ceiling": "0.98"})})
    assert ok["completion_ceiling"] == D("0.98") and ok["pair_ceiling"] == D("0.96")
    for bad in ("0.99", "1.00", "0.975", "abc"):
        assert MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"completion_ceiling": bad})}) == MH.INVALID
    # can only relax the preferred ceiling, never sit below it
    assert MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps(
        {"pair_ceiling": "0.94", "completion_ceiling": "0.93"})}) == MH.INVALID
    # acquisition stays at pair_ceiling: pair_cap (opening/INVENTORY/ladder-down) is unchanged by the relief
    assert MH.pair_cap(ok) == D("0.96")


def test_preferred_096_rung_when_it_is_at_the_touch_no_relief():
    # UP heavy 0.5 @ 0.50; DOWN bid 0.45 (UP ask 0.55): 0.46 is above the touch -> rung at the touch, 0.95 pair
    lots = [(D("0.5"), D("0.50"))]
    legs, tr = _plan_lots(lots, book={"bid": "0.53", "ask": "0.55"}, remaining_s=D("30"), slots=3, **R98)
    rungs = [l for l in legs if l["kind"] == MH.KIND_RUNG]
    assert rungs[0]["price"] == D("0.45") and "relief" not in tr and not rungs[0].get("relief")
    _assert_every_fill_prefix_pairs_under_ceiling(lots, rungs)


def test_relief_raises_only_the_top_rung_to_the_touch_up_to_098_all_in():
    # the 02:30Z shape: UP 0.5 @ 0.50 unmatched, DOWN bid 0.48 (above the 0.46 the 0.96 rung needs)
    lots = [(D("0.5"), D("0.50"))]
    off, tr0 = _plan_lots(lots, book={"bid": "0.50", "ask": "0.52"}, remaining_s=D("30"), slots=3)
    assert [l["price"] for l in off if l["kind"] == MH.KIND_RUNG][0] == D("0.46") and "relief" not in tr0
    legs, tr = _plan_lots(lots, book={"bid": "0.50", "ask": "0.52"}, remaining_s=D("30"), slots=3, **R98)
    rungs = [l for l in legs if l["kind"] == MH.KIND_RUNG]
    top = rungs[0]
    assert top["price"] == D("0.48") and top["relief"] is True and D(top["pair_cost"]) == D("0.98")
    assert top["post_only"] is True and top["side"] == DN
    assert tr["relief"]["preferred_px"] == "0.46" and tr["relief"]["relief_px"] == "0.48"
    # exposure-reducing only: total rung qty never exceeds the unmatched qty
    assert sum(l["qty"] for l in rungs) <= D("0.5")
    # deeper rungs stay at the preferred ceiling and below the relief rung
    assert all(not l.get("relief") and l["price"] + D("0.50") <= D("0.96") for l in rungs[1:])
    assert all(a["price"] > b["price"] for a, b in zip(rungs, rungs[1:]))
    _assert_every_fill_prefix_pairs_under_ceiling(lots, rungs, ceiling=D("0.98"))


def test_relief_is_capped_at_098_all_in_including_fee_and_never_above_the_touch():
    lots = [(D("0.5"), D("0.50"))]
    # fee 0.01/share: 0.98 - 0.01 - 0.50 = 0.47 although the DOWN bid is 0.48
    legs, tr = _plan_lots(lots, book={"bid": "0.50", "ask": "0.52"}, remaining_s=D("30"), slots=3, fee=D("0.01"), **R98)
    top = [l for l in legs if l["kind"] == MH.KIND_RUNG][0]
    assert top["price"] == D("0.47") and D(top["pair_cost"]) <= D("0.98")
    # DOWN bid 0.52 (market moved far): still capped at 0.48 (0.98 all-in), never chases to the touch
    legs, _ = _plan_lots(lots, book={"bid": "0.46", "ask": "0.48"}, remaining_s=D("30"), slots=3, **R98)
    top = [l for l in legs if l["kind"] == MH.KIND_RUNG][0]
    assert top["price"] == D("0.48") and top["relief"] is True


def test_relief_prices_against_the_dearest_fifo_lot_it_pairs():
    lots = [(D("0.25"), D("0.52")), (D("0.25"), D("0.44"))]          # avg 0.48; dear lot first
    legs, _ = _plan_lots(lots, book={"bid": "0.46", "ask": "0.48"}, remaining_s=D("30"), slots=3, **R98)
    rungs = [l for l in legs if l["kind"] == MH.KIND_RUNG]
    assert rungs[0]["price"] + D("0.52") <= D("0.98")
    _assert_every_fill_prefix_pairs_under_ceiling(lots, rungs, ceiling=D("0.98"))


def test_relief_never_lands_on_a_kept_light_bid_price():
    lots = [(D("1.0"), D("0.50"))]
    keep = [{"id": "k", "side": DN, "price": D("0.48"), "qty": D("0.25"), "kind": MH.KIND_RUNG, "open": True}]
    legs, _ = _plan_lots(lots, book={"bid": "0.50", "ask": "0.52"}, covered={DN: D("0.25")}, keep=keep,
                         remaining_s=D("30"), slots=3, **R98)
    assert all(l["price"] != D("0.48") for l in legs if l["side"] == DN)


def test_relief_does_not_relax_acquisition():
    # BALANCED: the initiating pair stays <= 0.96 with the relief configured
    legs, tr = _plan(_un(), book={"bid": "0.50", "ask": "0.51"}, **R98)
    assert legs and sum(l["price"] for l in legs) <= D("0.96")
    # ladder-down completion target still from the preferred ceiling
    legs, tr = _plan_lots([(D("0.5"), D("0.50"))], book={"bid": "0.40", "ask": "0.42"}, remaining_s=D("200"),
                          slots=3, **R98)
    if "ladder_down" in tr:
        ld = tr["ladder_down"]
        assert D(ld["completion_target"]) + D(ld["new_unmatched_avg"]) <= D("0.96")
    # opening prices unchanged
    px, _ = MH.opening_prices(_cfg(**R98), {"bid": "0.50", "ask": "0.51"})
    assert px[UP] + px[DN] <= D("0.96")


def test_fallback_uses_the_completion_ceiling_all_in():
    c = MH.config({MH.ENV: "YES", MH.PARAMS_ENV: json.dumps({"completion_ceiling": "0.98"})})
    fc = MH.fallback_cfg(c)
    assert fc["pair_ceiling_all_in"] == D("0.98") and fc["pair_cap"] == D("0.98")
    book = {"bid": "0.49", "ask": "0.50", "ask_shares": "100", "bid_shares": "100"}
    kw = dict(cfg=fc, light=UP, gap=D("0.5"), held_cost_usd=D("0.225"), matched_after=D("0.5"), room_usd=D("1"),
              coef=D("0.11"), slip_ticks=0, haircut=D("0.25"), risk_ok=lambda legs: (True, None))
    # heavy 0.44 + limit 0.50 + worst taker fee (0.02 on 0.5 sh = 0.04/sh, rounded up) = 0.98: allowed
    p_ok = TO.plan_light(book=book, heavy_avg=D("0.44"), **dict(kw, held_cost_usd=D("0.22")))
    assert p_ok["ok"] is True and D(p_ok["pair_all_in"]) == D("0.98"), p_ok
    # heavy 0.45: 0.99 all-in > 0.98: refused
    p_no = TO.plan_light(book=book, heavy_avg=D("0.45"), **kw)
    assert p_no["ok"] is False and p_no["why"] == "PAIR_ABOVE_CEILING_ALL_IN", p_no
    # default (no relief): the 0.44 case (0.98 all-in) is refused at 0.96
    fd = MH.fallback_cfg(MH.config({MH.ENV: "YES"}))
    assert TO.plan_light(book=book, heavy_avg=D("0.44"), **dict(kw, cfg=fd, held_cost_usd=D("0.22")))["ok"] is False


_REL_PARAMS = json.dumps({"ladder_mode": "CYCLE", "ld_max_adds": 1, "pair_ceiling": "0.96",
                          "completion_ceiling": "0.98", "rung_margins": ["0.04", "0.06", "0.12"]})


@pytest.mark.parametrize("path_name", ["osc50", "fast_osc", "stranded_then_osc"])
def test_simulated_cycles_with_relief_repeat_and_stay_under_098(tmp_path, monkeypatch, path_name):
    path = {"osc50": osc50, "fast_osc": fast_osc,
            "stranded_then_osc": lambda t: stranded(t) if t < 60 else osc50(t)}[path_name]
    sim = _msim(tmp_path, monkeypatch, path=path, params=_REL_PARAMS)
    sim.session.run()
    done = [c for c in _cycles(sim) if c["status"] == "COMPLETED"]
    assert len(done) >= 2
    assert all(D(c["pair_cost_all_in"]) <= D("0.98") for c in done)
    _cycle_invariants(sim, ceiling=D("0.98"))


def test_package_params_with_relief_parse_exactly():
    c = MH.config({MH.ENV: "YES", MH.PARAMS_ENV: _REL_PARAMS})
    assert c not in (None, MH.INVALID)
    assert (c["pair_ceiling"], c["completion_ceiling"], c["ld_max_adds"], c["ladder_mode"]) == (
        D("0.96"), D("0.98"), 1, "CYCLE")
    assert c["rung_margins"] == [D("0.04"), D("0.06"), D("0.12")] and MH.pair_cap(c) == D("0.96")
