"""LOT-PRICED COMPLEMENT (L5_BTC5M_WW_LOT_COMPLEMENT_CEILING; default unset = nothing changes).

Live 2026-12-16 14:30Z: three DOWN rungs bought at 0.03 were to be paired by UP bids capped at 0.68-0.78
(pair target less the AVERAGE cost of all DOWN, matched opening contracts included) while UP traded
0.93-0.98; none filled. With the switch a complement the controller proposes is priced from the pair
ledger's UNMATCHED lots alone, under a pair ceiling of its own (0.96 / 0.98 / 0.99 evaluated here).

Unit tests of the pure rule, then whole sessions on a SIMULATED venue (recorded 2026-12-16 openings; with
`through` a resting bid also fills when the recorded ask reaches it -- a what-if, never a result).
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_cheap_ladder as L
from tests import test_l5_btc5m_ww_open_taker as T
from tests.btc5m_opening_trace import opening_trace

UP, DOWN = "UP", "DOWN"
RUNGS = [(D("0.12"), D("0.03"))] * 3      # 14:30Z: three DOWN rungs at 3 cents, unmatched


def comp(price="0.75", qty="0.36", kind="COMPLEMENT", side=UP):
    return {"side": side, "price": D(price), "qty": D(qty), "post_only": True, "kind": kind}


def rule(ceiling, *, up_bid="0.97", want=None, lots=None, own=(), fee="0", fits=None, qty=None):
    return WW.lot_complement(
        want=[comp()] if want is None else list(want), qty=qty or {UP: D("0.5"), DOWN: D("0.86")},
        own=list(own), book=L.book(up_bid), cfg=L.cfg(), fee=D(fee),
        open_lots={UP: [], DOWN: RUNGS} if lots is None else lots,
        fits=fits or (lambda o: True), ceiling=D(ceiling))


def test_switch_parses_fail_closed():
    f = lambda v: WW.lot_complement_ceiling({WW.LOT_COMPLEMENT_ENV: v})
    assert f("") is None and WW.lot_complement_ceiling({}) is None
    assert [f(v) for v in ("0.96", "0.98", "0.99", "0.90")] == [D("0.96"), D("0.98"), D("0.99"), D("0.90")]
    assert all(f(v) == WW.INVALID for v in ("1", "1.00", "0.995", "0.89", "ON", "-0.96", "abc"))


@pytest.mark.parametrize("ceiling,px", [("0.96", "0.93"), ("0.98", "0.95"), ("0.99", "0.96")])
def test_1430z_complement_is_priced_from_the_3_cent_lots(ceiling, px):
    out, tr = rule(ceiling)
    assert tr["why"] == "OK" and tr["unmatched_unit_cost"] == "0.0300" and tr["controller_price"] == "0.75"
    assert [(o["side"], o["price"], o["qty"], o["post_only"]) for o in out] == [(UP, D(px), D("0.36"), True)]
    #: each such fill is a pair under the ceiling on its own
    assert D(tr["pair_cost"]) == D(px) + D("0.03") <= D(ceiling)


def test_never_above_the_own_bid_and_never_below_the_controller():
    assert rule("0.99", up_bid="0.94")[0][0]["price"] == D("0.94")          # cap 0.96, bid 0.94: joins the bid
    out, tr = rule("0.96", want=[comp(price="0.93")])
    assert out[0]["price"] == D("0.93") and tr["why"] == "NOT_ABOVE_CONTROLLER"
    out, tr = rule("0.96", up_bid="0.60")                                   # bid under the controller's own price
    assert out[0]["price"] == D("0.75") and tr["why"] == "NOT_ABOVE_CONTROLLER"


def test_cost_is_the_weighted_cost_of_the_unmatched_lots_only():
    lots = {UP: [], DOWN: [(D("0.12"), D("0.03")), (D("0.24"), D("0.09"))]}
    out, tr = rule("0.99", lots=lots)
    assert tr["unmatched_unit_cost"] == "0.0700" and out[0]["price"] == D("0.92")
    #: the matched opening (0.5 DOWN at 0.32) is in no lot: it changes nothing, whatever the side average is
    assert rule("0.99", lots=lots, qty={UP: D("0.5"), DOWN: D("5")})[0] == out


def test_matched_inventory_is_never_paired_again():
    #: nothing unmatched (every contract already in a pair): the proposal stands as it is
    out, tr = rule("0.99", lots={UP: [], DOWN: []})
    assert out == [comp()] and tr["why"] == "NO_UNMATCHED_LOT"
    #: never more than the unmatched quantity
    out, _ = rule("0.99", want=[comp(qty="0.50")])
    assert out[0]["qty"] == D("0.36")
    out, _ = rule("0.99", want=[comp(qty="0.12")])
    assert out[0]["qty"] == D("0.12")


def test_fee_is_inside_the_ceiling():
    out, tr = rule("0.99", fee="0.01")
    assert out[0]["price"] == D("0.95") and D(tr["pair_cost"]) == D("0.99")


def test_the_callers_whole_set_check_decides():
    seen = []
    out, tr = rule("0.99", fits=lambda o: seen.append(o) or False)
    assert out == [comp()] and tr["why"] == "DOES_NOT_FIT" and seen[0][0]["price"] == D("0.96")


def test_only_a_proposed_complement_is_touched():
    rung = {"side": DOWN, "price": D("0.03"), "qty": D("0.12"), "post_only": True, "kind": "LADDER_RUNG"}
    out, tr = rule("0.99", want=[rung])
    assert out == [rung] and tr["why"] == "NO_COMPLEMENT_PROPOSED"
    out, _ = rule("0.99", want=[rung, comp(kind="COMPLETE")])
    assert out[0] == rung and out[1]["price"] == D("0.96") and out[1]["kind"] == "COMPLETE"
    #: an EXTEND / ACQUIRE on that side is not a complement
    ext = comp(kind="EXTEND")
    assert rule("0.99", want=[ext])[0] == [ext]


def test_opening_not_established_is_left_to_the_opening_path():
    out, tr = rule("0.99", qty={UP: D("0"), DOWN: D("0.5")}, lots={UP: [], DOWN: [(D("0.5"), D("0.32"))]})
    assert out == [comp()] and tr["why"] == "OPENING_NOT_ESTABLISHED"


def test_a_resting_bid_one_tick_under_the_touch_is_kept_not_chased():
    assert rule("0.99", up_bid="0.95", own=[(UP, D("0.36"), D("0.94"))])[0][0]["price"] == D("0.94")
    #: further away, or above the cap, it is repriced
    assert rule("0.99", up_bid="0.95", own=[(UP, D("0.36"), D("0.90"))])[0][0]["price"] == D("0.95")
    assert rule("0.96", up_bid="0.97", own=[(UP, D("0.36"), D("0.96"))])[0][0]["price"] == D("0.93")


# ------------------------------------------------------- the whole session
def on(c):
    return dict(L.ON, **{WW.LOT_COMPLEMENT_ENV: c})


def traces(sim):
    out = []
    for st in sim.steps():
        t = ((st.get("winwin_dyn") or {}).get("cheap_ladder") or {}).get("lot_complement")
        if t:
            out.append(t)
    return out


def payoff(sim):
    c = sim.inv[UP]["cost"] + sim.inv[DOWN]["cost"]
    return {s: sim.inv[s]["qty"] - c for s in (UP, DOWN)}


@pytest.mark.parametrize("name", sorted(L.TAKER))
@pytest.mark.parametrize("through", [False, True])
def test_switch_unset_or_invalid_is_the_ladder_candidate_exactly(tmp_path, monkeypatch, name, through):
    a = L.run(tmp_path, monkeypatch, name, L.ON, through)
    for v in ("", "1.00", "ON"):
        b = L.run(tmp_path, monkeypatch, name, on(v), through)
        assert a.ev == b.ev and traces(b) == []


@pytest.mark.parametrize("name", sorted(L.TAKER))
def test_without_the_ladder_the_switch_does_nothing(tmp_path, monkeypatch, name):
    a = L.run(tmp_path, monkeypatch, name, L.ENV, True)
    b = L.run(tmp_path, monkeypatch, name, dict(L.ENV, **{WW.LOT_COMPLEMENT_ENV: "0.99"}), True)
    assert a.ev == b.ev


@pytest.mark.parametrize("name", sorted(L.TAKER))
@pytest.mark.parametrize("ceiling", ["0.96", "0.98", "0.99"])
def test_session_complements_are_lot_priced_maker_and_inside_every_limit(tmp_path, monkeypatch, name, ceiling):
    a = L.run(tmp_path, monkeypatch, name, L.ON, True)
    b = L.run(tmp_path, monkeypatch, name, on(ceiling), True)
    i = b.ev.index(L.TAKER[name])
    #: opening and the one taker order are untouched; everything after is post-only
    assert opening_trace(b.ev[:i + 1]) == opening_trace(a.ev[:i + 1])
    assert len(T.takers(b)) == 1
    after = [e for e in b.ev[i + 1:] if e[0] == "SEND"]
    assert after and all(e[5] is True for e in after)
    ok = [t for t in traces(b) if t["why"] == "OK"]
    assert ok
    for t in ok:
        assert D(t["pair_cost"]) <= D(ceiling) < 1 and D(t["price"]) <= D(t["bid"])
        assert D(t["price"]) > D(t["controller_price"]) and D(t["qty"]) <= D(t["unmatched_qty"])
    #: the dear side is bid higher than without the switch, at prices the trace priced
    dear = UP if L.CHEAP[name] == DOWN else DOWN
    hi = lambda s: max(D(e[3]) for e in s.ev[i + 1:] if e[0] == "SEND" and e[2] == dear)
    assert hi(b) > hi(a) and hi(b) in {D(t["price"]) for t in ok}
    #: ladder, slot bound and hard limits as before
    assert max(len(p_) for p_, _ in L.ladders(b)) <= 2 and L.never_slot_bound(b)
    assert b.ex.max_live_orders == 2 and a.limits == b.limits
    #: 0.05 budget: what the opening locked can have fallen by no more than the budget
    open_floor = min(payoff(L.run(tmp_path, monkeypatch, name, L.ENV)).values())
    assert min(payoff(b).values()) >= min(open_floor, min(payoff(a).values())) - D("0.05")


@pytest.mark.parametrize("ceiling", ["0.96", "0.99"])
def test_0115z_what_if_filled_complements_pair_the_rungs_and_rungs_keep_replenishing(tmp_path, monkeypatch, ceiling):
    a = L.run(tmp_path, monkeypatch, "0115z", L.ON, True)
    b = L.run(tmp_path, monkeypatch, "0115z", on(ceiling), True)
    #: SIMULATED: more of the cheap rungs get paired, and the ladder goes on buying after each pairing
    assert b.inv[UP]["qty"] > a.inv[UP]["qty"] == D("0.5") and b.inv[DOWN]["qty"] > a.inv[DOWN]["qty"]
    assert min(payoff(b).values()) > min(payoff(a).values())
