"""CHEAP-SIDE LADDER (L5_BTC5M_WW_CHEAP_LADDER; default unset = nothing changes).

Owner 2026-12-16: after the opening pair, accumulate the cheaper side
through SEVERAL small resting maker bids anchored on the other side's actual
acquisition cost -- 48 -> 35 / 30 / 25 / 20 -- replenished as prices fall,
without counting a matched contract twice.

Unit tests of the pure rule, then the whole session on a SIMULATED venue
(recorded 2026-12-16 openings; with `through` a resting bid also fills when
the recorded ask reaches it -- a what-if, never a result) with the opening
taker recovery, the venue fee rounding and the 0.05 loss-opening budget ON.
"""
from __future__ import annotations

import functools
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as T

UP, DOWN = "UP", "DOWN"
CL = WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: "ON"})


def cfg():
    c = dict(WW.DEFAULTS)
    c.update(early_until_s=D("90"), late_from_s=D("210"), complete_until_s=D("285"), last_add_s=D("285"),
             add_qty=D("0.5"), min_qty=D("0.01"))
    return c


def book(up_bid):
    return {"bid": str(up_bid), "ask": str(D(str(up_bid)) + D("0.01"))}


def ladder(*, up_bid="0.59", qty=None, cost=None, own=(), slots=4, lots=None, fits=None, want=(), t=30,
           cl=CL):
    #: default inventory: 0.5 UP bought at 0.48, 0.5 DOWN at 0.50, all matched; DOWN bid = 1 - UP ask = 0.40
    qty = qty or {UP: D("0.5"), DOWN: D("0.5")}
    cost = cost or {UP: D("0.24"), DOWN: D("0.25")}
    return WW.cheap_ladder(want=list(want), qty=qty, cost=cost, own=list(own), book=book(up_bid),
                           t_in_window_s=t, cfg=cfg(), fee=D("0"), slots=slots,
                           open_lots=lots or {UP: [], DOWN: []}, fits=fits or (lambda o: True), cl=cl)


def px(out, side=DOWN):
    return [str(o["price"].normalize()) for o in out if o["side"] == side and o["kind"] == "LADDER_RUNG"]


# ------------------------------------------------------------------ the rule
def test_switch_parses_fail_closed():
    assert WW.cheap_ladder_config({}) is None
    assert WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: "ON"})["margins"] == [
        D("0.17"), D("0.22"), D("0.27"), D("0.32")]
    ok = WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: '{"margins":["0.10","0.20"],"rung_qty":"0.10"}'})
    assert ok["margins"] == [D("0.10"), D("0.20")] and ok["rung_qty"] == D("0.10")
    for bad in ("on", "YES", "[1]", '{"x":1}', '{"margins":[]}', '{"margins":["0.2","0.1"]}',
                '{"margins":["0.7"]}', '{"rung_qty":"0.6"}', '{"rung_qty":"0.02","min_rung_qty":"0.05"}',
                '{"margins":["0.1","0.2","0.3","0.4","0.5","0.6"]}', '{"margins":["0.105"]}'):
        assert WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: bad}) == WW.INVALID, bad


def test_owner_example_48_gives_35_30_25_20():
    out, tr = ladder()
    assert px(out) == ["0.35", "0.3", "0.25", "0.2"]
    assert {str(o["qty"]) for o in out} == {"0.12"} and all(o["post_only"] is True for o in out)
    assert tr["anchor"] == "0.4800" and tr["anchor_source"] == "AVERAGE_COST_ALL_MATCHED"
    #: every contract is already matched: each rung is NEW exposure, never called a complement
    assert {o["class"] for o in out} == {"NEW_EXPOSURE"}


def test_never_more_orders_than_the_live_order_bound():
    assert px(ladder(slots=2)[0]) == ["0.35", "0.3"]
    assert px(ladder(slots=1)[0]) == ["0.35"]
    out, tr = ladder(slots=0)
    assert out == [] and tr["why"] == "NO_SLOT"


def test_never_above_the_bid_and_steps_down_under_it():
    #: DOWN bid 0.28 (UP 0.71/0.72): under the first two levels
    assert px(ladder(up_bid="0.71")[0]) == ["0.28", "0.23", "0.18", "0.13"]
    #: DOWN bid 0.02: one rung, nothing under a cent
    assert px(ladder(up_bid="0.97")[0]) == ["0.02"]


def test_resting_rungs_are_kept_not_chased_and_filled_ones_replaced():
    own = [(DOWN, D("0.12"), D("0.35")), (DOWN, D("0.12"), D("0.30"))]
    #: the bid fell under both: they stay where they are
    assert px(ladder(up_bid="0.71", own=own, slots=2)[0]) == ["0.35", "0.3"]
    #: the 0.35 rung filled (now 0.62 DOWN, 0.12 of it unmatched): next free level one spacing away
    out, _ = ladder(up_bid="0.71", own=own[1:], slots=2, qty={UP: D("0.5"), DOWN: D("0.62")},
                    cost={UP: D("0.24"), DOWN: D("0.292")})
    assert px(out) == ["0.3", "0.23"]
    #: the market came back up: a higher level replaces the deepest stale rung
    own = [(DOWN, D("0.12"), D("0.13")), (DOWN, D("0.12"), D("0.08"))]
    assert px(ladder(own=own, slots=2)[0]) == ["0.35", "0.3"]


def test_anchor_is_the_unmatched_lot_and_matched_contracts_are_not_reused():
    #: 0.62 UP: the opening 0.5 @ 0.48 is matched by 0.5 DOWN; a later 0.12 UP @ 0.60 is unmatched
    out, tr = ladder(qty={UP: D("0.62"), DOWN: D("0.5")}, cost={UP: D("0.312"), DOWN: D("0.25")},
                     lots={UP: [(D("0.12"), D("0.60"))], DOWN: []})
    assert tr["anchor"] == "0.6000" and tr["anchor_source"] == "DEAREST_UNMATCHED_LOT"
    assert px(out) == ["0.23", "0.18", "0.13", "0.08"]
    #: only the first 0.12 pairs an unmatched contract; the rest is new exposure
    assert [o["class"] for o in out] == ["COMPLEMENT", "NEW_EXPOSURE", "NEW_EXPOSURE", "NEW_EXPOSURE"]


def test_sizes_come_from_the_callers_checks_budget_binds():
    def budget(b):
        return lambda orders: sum(o["qty"] * o["price"] for o in orders) <= D(b)
    out, tr = ladder(slots=2, fits=budget("0.05"))
    assert px(out) == ["0.35", "0.3"] and tr["rung_qty"] == "0.07"       # 0.07 * 0.65 = 0.0455
    #: four rungs do not fit at the minimum size: the deepest is dropped, the rest re-sized
    out, tr = ladder(slots=4, fits=budget("0.05"))
    assert px(out) == ["0.35", "0.3", "0.25"] and tr["rung_qty"] == "0.05"
    #: nothing fits: no rung; the controller's own cheap-side order only if IT fits
    base = {"side": DOWN, "price": D("0.39"), "qty": D("0.12"), "kind": "ACCUM_2S", "post_only": True}
    out, tr = ladder(slots=2, fits=budget("0.01"), want=[base])
    assert out == [] and tr["why"] == "NO_RUNG_FITS"


def test_dear_side_only_a_complement_is_placed():
    acc = {"side": UP, "price": D("0.59"), "qty": D("0.5"), "kind": "ACCUM_2S", "post_only": True}
    out, tr = ladder(want=[acc], slots=2)
    assert [o["side"] for o in out] == [DOWN, DOWN] and tr["dear_side_not_placed"][0]["kind"] == "ACCUM_2S"
    comp = dict(acc, kind="COMPLEMENT", qty=D("0.12"))
    out, _ = ladder(want=[comp], slots=2)
    assert out[0] is comp and px(out) == ["0.35"]                       # it uses one of the two places


@pytest.mark.parametrize("kw,why", [
    (dict(qty={UP: D("0.5"), DOWN: D("0.38")}), "OPENING_NOT_ESTABLISHED"),
    (dict(qty={UP: D("0.5"), DOWN: D("0")}), "OPENING_NOT_ESTABLISHED"),
    (dict(t=215), "LATE_PHASE"), (dict(t=290), "LATE_PHASE")])
def test_proposal_is_untouched_outside_the_accumulation_phase(kw, why):
    w = [{"side": DOWN, "price": D("0.39"), "qty": D("0.5"), "kind": "COMPLEMENT", "post_only": True}]
    out, tr = ladder(want=w, **kw)
    assert out == w and tr["why"] == why


def test_side_does_not_flip_near_even_money():
    own = [(UP, D("0.12"), D("0.33"))]
    #: UP 0.52/0.53 -> DOWN bid 0.47 is the lower bid, but UP already holds a resting rung
    out, tr = ladder(up_bid="0.52", own=own, cost={UP: D("0.24"), DOWN: D("0.25")})
    assert tr["side"] == UP and "0.33" in px(out, UP)
    #: far from even money the lower bid wins
    assert ladder(up_bid="0.70", own=own)[1]["side"] == DOWN


# ------------------------------------------------------- the whole session
ENV = {X.WW_OPEN_TAKER_FEE_ROUNDING_ENV: "VENUE", WW.LOSS_OPEN_RETAIN_ENV: "0.05"}
ON = dict(ENV, **{WW.CHEAP_LADDER_ENV: "ON"})
TAKER = {"0115z": ["SEND", 10.0, UP, "0.58", "0.50", False], "0140z": ["SEND", 5.0, DOWN, "0.74", "0.50", False]}
CHEAP = {"0115z": DOWN, "0140z": UP}


def run(tmp_path, mp, name, extra, through=False):
    T._N[0] += 1
    with mp.context() as m:
        m.setattr(F.PKG, "build", functools.partial(T._BUILD, maker_hybrid=True, mh_fallback=True))
        e = {MH.ENV: "", MH.FALLBACK_ENV: ""}
        e.update(T.terms("1.15", "0.08", **{P.KEY: "ON"}))
        e.update(extra)
        sim = P.IncidentSim(tmp_path / ("%s_%d" % (name, T._N[0])), m, name, e, through=through)
        sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
        sim.limits = dict(sim.ex._winwin_limits())
        sim.session.run()
        sim.inv = sim.ex.inventory(F.M0)
        return sim


def ladders(sim):
    """every step's ladder decision that placed / kept rungs: [(prices, rung qty)]"""
    out = []
    for st in sim.steps():
        cl = (st.get("winwin_dyn") or {}).get("cheap_ladder") or {}
        if cl.get("why") == "OK":
            out.append(([D(r["price"]) for r in cl["rungs"]], D(cl["rung_qty"])))
    return out


def never_slot_bound(sim):
    txt = str([st.get("refused") for st in sim.steps()]) + str([st.get("winwin_set") for st in sim.steps()])
    return "MAX_LIVE_ORDERS" not in txt and "SLOT_BOUND" not in txt


@pytest.mark.parametrize("name", sorted(TAKER))
def test_switch_unset_is_the_previous_candidate_exactly(tmp_path, monkeypatch, name):
    a = run(tmp_path, monkeypatch, name, ENV)
    b = run(tmp_path, monkeypatch, name, dict(ENV, **{WW.CHEAP_LADDER_ENV: ""}))
    assert a.ev == b.ev
    assert not any("cheap_ladder" in (s.get("winwin_dyn") or {}) for s in a.steps())


@pytest.mark.parametrize("name", sorted(TAKER))
def test_opening_and_taker_recovery_are_unchanged_then_two_rungs_rest(tmp_path, monkeypatch, name):
    a, b = run(tmp_path, monkeypatch, name, ENV), run(tmp_path, monkeypatch, name, ON)
    i = b.ev.index(TAKER[name])
    #: everything up to and including the one taker order is identical; fee by the venue rule
    assert b.ev[:i + 1] == a.ev[:i + 1] and len(T.takers(b)) == 1
    assert T.crossed(b)[0]["plan"]["fee_rounding"] == "VENUE"
    after = [e for e in b.ev[i + 1:] if e[0] == "SEND"]
    #: straight after the opening: two cheap-side maker rungs, 5 cents apart, small, same size
    first = after[:2]
    assert [e[1] for e in first] == [TAKER[name][1]] * 2
    assert {e[2] for e in first} == {CHEAP[name]} and all(e[5] is True for e in after)
    assert D(first[0][3]) - D(first[1][3]) == D("0.05") and first[0][4] == first[1][4]
    assert D(first[0][4]) <= D("0.12")
    #: anchored on the ACTUAL cost of the other side (incl. the taker): pair cost <= 1 - 0.17
    dear = UP if CHEAP[name] == DOWN else DOWN
    avg = b.inv[dear]["cost"] / b.inv[dear]["qty"]
    assert all(D(e[3]) + avg <= D("0.83") for e in after if e[2] == CHEAP[name])
    #: never the dear side, never more than two resting orders
    assert {e[2] for e in after} == {CHEAP[name]}
    assert ladders(b) and max(len(p_) for p_, _ in ladders(b)) == 2 and never_slot_bound(b)
    assert b.ex.max_live_orders == 2 == a.ex.max_live_orders and a.limits == b.limits


@pytest.mark.parametrize("name", sorted(TAKER))
def test_all_rungs_together_stay_inside_the_005_budget(tmp_path, monkeypatch, name):
    sim = run(tmp_path, monkeypatch, name, ON)
    i = sim.ev.index(TAKER[name])
    assert i and ladders(sim)
    for prices, q in ladders(sim):
        assert len(prices) <= 2 and sum(p_ * q for p_ in prices) <= D("0.05")


@pytest.mark.parametrize("name", sorted(TAKER))
def test_filled_rungs_spend_the_budget_once_and_are_complemented(tmp_path, monkeypatch, name):
    sim = run(tmp_path, monkeypatch, name, ON, through=True)
    c, d = CHEAP[name], (UP if CHEAP[name] == DOWN else DOWN)
    extra = sim.inv[c]["qty"] - D("0.5")
    assert extra > 0 and sim.inv[d]["qty"] == D("0.5")
    #: what the filled rungs cost is all the floor can have fallen by: within the budget
    opening_c = {"0115z": D("0.25"), "0140z": D("0.14")}[name]
    assert sim.inv[c]["cost"] - opening_c <= D("0.05")
    i = sim.ev.index(TAKER[name])
    after = [e for e in sim.ev[i + 1:] if e[0] == "SEND"]
    assert all(e[5] is True for e in after) and len(T.takers(sim)) == 1
    #: the dear side is quoted only to PAIR the new cheap contracts: never more than them, and under $1
    dear = [e for e in after if e[2] == d]
    assert dear and all(D(e[4]) <= extra for e in dear)
    cheap_avg = (sim.inv[c]["cost"] - opening_c) / extra
    assert all(D(e[3]) + cheap_avg < 1 for e in dear)
    assert max(len(p_) for p_, _ in ladders(sim)) <= 2 and never_slot_bound(sim)


@pytest.mark.parametrize("through", [False, True])
def test_profitable_opening_also_gets_the_ladder_inside_its_retention(tmp_path, monkeypatch, through):
    a = run(tmp_path, monkeypatch, "0050z", ENV, through)
    b = run(tmp_path, monkeypatch, "0050z", ON, through)
    assert T.takers(b) == [] and b.ev[:2] == a.ev[:2]
    after = [e for e in b.ev[2:] if e[0] == "SEND"]
    assert after and all(e[5] is True and D(e[4]) <= D("0.13") for e in after)
    assert max(len(p_) for p_, _ in ladders(b)) <= 2 and never_slot_bound(b) and a.limits == b.limits


def test_invalid_params_switch_the_ladder_off(tmp_path, monkeypatch):
    a = run(tmp_path, monkeypatch, "0140z", ENV)
    b = run(tmp_path, monkeypatch, "0140z", dict(ENV, **{WW.CHEAP_LADDER_ENV: "yes"}))
    assert a.ev == b.ev
    assert any((s.get("winwin_dyn") or {}).get("cheap_ladder", {}).get("why") == "PARAMS_INVALID_OFF"
               for s in b.steps())
