"""PROFIT KEEP (L5_BTC5M_WW_PROFIT_KEEP, default OFF). OFFLINE.

Unit cases use the actual fills of the 2026-12-22 windows; the end-to-end cases are SIMULATED scripts over the
production runner / executor (mechanism evidence only, never fill or profit evidence)."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_profit_keep as PK
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_accum_e2e as A
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401  (autouse fixture)

UP, DOWN = "UP", "DOWN"
ON = dict(PK.DEFAULT)


def state(*fills):
    qty, cost = {UP: D(0), DOWN: D(0)}, {UP: D(0), DOWN: D(0)}
    rows = [(s, D(q), D(q) * D(p)) for s, q, p in fills]
    for s, q, c in rows:
        qty[s] += q
        cost[s] += c
    return dict(established=min(qty.values()) >= D(".5"), hw=WW.high_water(rows), qty=qty, cost=cost)


def leg(s, q, p):
    return (s, D(q), D(p), D(0))


W0455 = [(UP, ".5", ".34"), (DOWN, ".5", ".58")]                       # floor 0.04 (fee inside the price)


@pytest.mark.parametrize("raw,want", [
    ("", None), ("  ", None), ("on", PK.INVALID), ("1", PK.INVALID), ("ON", ON), ('{"retain":0.9}', dict(ON, retain=D("0.9"))),
    ('{"retain":0.49}', PK.INVALID), ('{"retain":1.1}', PK.INVALID), ('{"retain":true}', PK.INVALID),
    ('{"wait_s":4}', PK.INVALID), ('{"other":1}', PK.INVALID), ('{"recover":0}', PK.INVALID), ("[1]", PK.INVALID),
    ('{"retain":"NaN"}', PK.INVALID), ('{"recover":false}', dict(ON, recover=False))])
def test_config(raw, want):
    assert PK.config({PK.ENV: raw}) == want
    assert PK.config({}) is None


def test_the_0455z_purchase_that_halved_the_profit_is_refused_and_a_small_one_is_not():
    st = state(*W0455)
    v = PK.verdict(ON, pending=[], cand=[leg(UP, ".08", ".25")], **st)
    assert not v["ok"] and v["reason"] == PK.REFUSAL and D(v["detail"]["required"]) == D("0.03")
    assert PK.verdict(ON, pending=[], cand=[leg(UP, ".05", ".20")], **st)["ok"]             # exactly 0.03
    #: a resting order counts as filled where that hurts
    assert not PK.verdict(ON, pending=[leg(UP, ".05", ".10")], cand=[leg(UP, ".05", ".20")], **st)["ok"]


def test_completions_are_never_refused_even_when_unreadable_or_below_the_line():
    st = state(*W0455, (UP, ".08", ".25"))
    for cfg in (ON, PK.INVALID):
        assert PK.verdict(cfg, pending=[], cand=[leg(DOWN, ".08", ".95")], **st)["ok"]
    assert not PK.verdict(PK.INVALID, pending=[], cand=[leg(UP, ".05", ".01")], **st)["ok"]


@pytest.mark.parametrize("fills", [[], [(UP, ".5", ".34")], [(UP, ".2", ".3"), (DOWN, ".2", ".3")],
                                   [(UP, ".5", ".6"), (DOWN, ".5", ".5")]])
def test_it_does_not_apply_before_an_established_profitable_opening(fills):
    v = PK.verdict(ON, pending=[], cand=[leg(UP, ".5", ".60")], **state(*fills))
    assert v["ok"] and v["detail"]["applies"] is False


def test_shape_cuts_to_the_budget_then_drops_and_the_budget_grows_with_banked_profit():
    st = state(*W0455)
    kw = dict(pending=[], fee=D(0), min_qty=D(".05"))
    o = [dict(side=UP, qty=D(".12"), price=D(".10"), kind="LADDER_RUNG"),
         dict(side=UP, qty=D(".12"), price=D(".05"), kind="LADDER_RUNG")]
    out, tr = PK.shape(ON, o, **st, **kw)
    assert [(w["qty"], w["price"]) for w in out] == [(D(".10"), D(".10"))] and tr["why"] == "CHANGED"
    assert o[0]["qty"] == D(".12")
    more = state(*W0455, (UP, ".1", ".10"), (DOWN, ".1", ".70"))                             # +0.02 banked
    out, _ = PK.shape(ON, o, **more, **kw)
    assert [(w["qty"], w["price"]) for w in out] == [(D(".12"), D(".10")), (D(".06"), D(".05"))]
    assert PK.shape(PK.INVALID, o, **st, **kw)[0] == []
    comp = [dict(side=DOWN, qty=D(".08"), price=D(".75"), kind="COMPLEMENT")]
    assert PK.shape(ON, comp, **state(*W0455, (UP, ".08", ".25")), **kw)[0] == comp


def test_any_accepted_sequence_keeps_the_retained_share():
    """Every subset of fills of every accepted order, over many scripted purchases."""
    import itertools
    import random
    rng = random.Random(7)
    for _ in range(150):
        fills = list(W0455)
        for _step in range(4):
            st = state(*fills)
            raw = [dict(side=rng.choice((UP, DOWN)), qty=D(rng.randint(5, 14)) / 100,
                        price=D(rng.randint(3, 40)) / 100) for _i in range(2)]
            out, _ = PK.shape(ON, raw, pending=[], fee=D(0), min_qty=D(".05"), **st)
            for n in range(len(out) + 1):
                for sub in itertools.combinations(out, n):
                    got = state(*fills, *[(w["side"], w["qty"], w["price"]) for w in sub])
                    fl = min(got["qty"].values()) - sum(got["cost"].values())
                    assert fl >= D(".75") * st["hw"]
            if out:
                fills.append((out[0]["side"], out[0]["qty"], out[0]["price"]))


def lock(cfg=ON, **kw):
    d = dict(established=True, hw=D(".04"), strict_cap=D(".75"), bid=D(".81"), rest_px=D(".75"), waited_s=D(20))
    return PK.completion_lock(cfg, **dict(d, **kw))


def test_recovery_needs_a_waited_completion_the_market_has_passed():
    assert lock() == D(".03")
    for kw in (dict(waited_s=D(19)), dict(bid=D(".75")), dict(bid=None), dict(hw=D(0)),
               dict(established=False), dict(cfg=None), dict(cfg=PK.INVALID), dict(cfg=dict(ON, recover=False))):
        assert lock(**kw) == kw.get("hw", D(".04")), kw
    assert lock(rest_px=None) == D(".03")                              # the replacement keeps the new price
    assert lock(rest_px=D(".80"), waited_s=D(1)) == D(".03")            # already recovering: not withdrawn


def test_the_wait_restarts_on_a_fill_a_new_window_and_an_unreadable_clock():
    PK._SEEN.update(key=None, t=None)
    assert [PK.waited(k, t) for k, t in (("a", 100), ("a", 121), ("b", 125), ("b", 140), ("b", 3), ("b", 9))] \
        == [0, 21, 0, 15, 0, 6]
    assert PK.waited("b", None) == PK.waited("b", "NaN") == 0


def quote(monkeypatch, bid, rest_px, age, raw="ON"):
    PK._SEEN.update(key=None, t=None)
    monkeypatch.setenv(PK.ENV, raw)
    monkeypatch.setenv(WW.COMPLETION_PAYOFF_ENV, "ACCUMULATION")
    st = state(*W0455, (UP, ".06", ".16"))                                                    # floor 0.0304
    rows = [(s, D(q), D(q) * D(p)) for s, q, p in W0455 + [(UP, ".06", ".16")]]
    k = dict(side=DOWN, qty=st["qty"], cost=st["cost"], g=D(".06"), fee=D(0), T=D(".98"), budget=D(0), bid=D(bid),
             rest_px=D(rest_px))
    for t in (100, 100 + age):
        L = WW._completion_locked(fills=rows, cfg={"min_qty": D(".05"), "add_qty": D(".5")}, t=t, **k)
    return WW.payoff_completion_quote(base_px=D(0), locked=L, rest_age_s=age, **k)


def test_recovery_reprices_to_the_bid_and_the_floor_still_ends_above_the_line(monkeypatch):
    assert quote(monkeypatch, ".90", ".84", 25, raw="")[0] == D(".84")                         # today: rests
    assert quote(monkeypatch, ".90", ".84", 10)[0] == D(".84")
    px, _cls, tr = quote(monkeypatch, ".90", ".84", 25)
    after = min(D(v) for v in tr["payoff_if_filled"].values())
    assert px == D(".90") and D(".0304") < after < D(".04") and after >= D(".03")
    #: never at a price that would not improve the floor by the existing minimum
    assert D(quote(monkeypatch, ".99", ".84", 25)[2]["cap"]) < D(".99")


# ---------------------------------------------------------------- end to end, SIMULATED
def test_e2e_unset_changes_nothing_and_on_bounds_what_is_given_back(tmp_path, monkeypatch):
    base = A.run(tmp_path, monkeypatch, "BOTH", A.TWO_RUNGS, rows=A.NO_REVERSAL)
    monkeypatch.setenv(PK.ENV, "")
    same = A.run(tmp_path, monkeypatch, "BOTH", A.TWO_RUNGS, rows=A.NO_REVERSAL)
    assert same.ev == base.ev and len(base.ev) > 8
    monkeypatch.setenv(PK.ENV, "ON")
    sim = A.run(tmp_path, monkeypatch, "BOTH", A.TWO_RUNGS, rows=A.NO_REVERSAL)
    A.safe(sim)
    #: opening floor 0.05. Today two rungs leave 0.026; ON admits one full rung (0.012) and no remnant below 0.05
    assert min(A.payoff(base).values()) == D("0.026") and min(A.payoff(sim).values()) == D("0.038")
    assert all(D(e[4]) >= D("0.05") for e in A.sends(sim))


def test_e2e_a_completion_left_behind_follows_the_bid_once_and_fills_above_the_line(tmp_path, monkeypatch):
    """The live failure: the completion rests at the break-even cap while the bid runs past it."""
    monkeypatch.setenv(PK.ENV, "ON")
    fills = A.OPEN + [(40.0, UP), (140.0, DOWN)]
    sim = A.run(tmp_path, monkeypatch, "BOTH", fills, rows=A.NO_REVERSAL)
    A.safe(sim)
    down = [(e[1], D(e[3])) for e in A.sends(sim, lo=40, side=DOWN)]
    assert down[0][1] <= D(".90") and max(p for _, p in down) == D(".94")   # bid .95; the existing margin still caps it
    pay = A.payoff(sim)
    assert pay[UP] == pay[DOWN] and D("0.0375") <= pay[UP] < D("0.05") and pay[UP] > D("0.038")
    monkeypatch.setenv(PK.ENV, '{"recover": false}')
    off = A.run(tmp_path, monkeypatch, "BOTH", fills, rows=A.NO_REVERSAL)
    assert max(D(e[3]) for e in A.sends(off, lo=40, side=DOWN)) <= D(".90")


@pytest.mark.parametrize("rows", [A.REVERSAL, A.NO_REVERSAL])
def test_e2e_every_script_ends_at_or_above_the_retained_share(tmp_path, monkeypatch, rows):
    monkeypatch.setenv(PK.ENV, "ON")
    for fills in (A.OPEN, A.TWO_RUNGS, A.OPEN + [(40.0, UP), (60.0, UP), (80.0, UP), (130.0, DOWN), (160.0, DOWN)]):
        sim = A.run(tmp_path, monkeypatch, "BOTH", fills, rows=rows)
        A.safe(sim)
        assert min(A.payoff(sim).values()) >= D("0.0375"), (fills, A.payoff(sim))


def test_place_itself_refuses_when_the_proposal_was_not_shaped(tmp_path, monkeypatch):
    monkeypatch.setenv(PK.ENV, "ON")
    monkeypatch.setattr(PK, "shape", lambda cfg, orders, **k: (list(orders), {"why": "BYPASSED"}))
    sim = A.run(tmp_path, monkeypatch, "BOTH", A.TWO_RUNGS, rows=A.NO_REVERSAL)
    assert min(A.payoff(sim).values()) >= D("0.0375")
    assert PK.REFUSAL in str(A.IP.steps(sim))


def test_the_boot_line_reports_what_the_code_resolved(monkeypatch):
    from src import l5_btc5m_finished_loss as FL
    from src import l5_btc5m_runner as RUN
    for k in (FL.ENV, PK.ENV, RUN.PREV_WINDOW_READ_RETRY_ENV):
        monkeypatch.delenv(k, raising=False)
    assert RUN.newest_switches_doc() == {}
    monkeypatch.setenv(FL.ENV, "yes")
    monkeypatch.setenv(PK.ENV, "yes")
    assert RUN.newest_switches_doc()["newest_switches"] == {
        "finished_window_worst_case": False, "prev_window_read_retry": False, "profit_keep": "INVALID"}
    monkeypatch.setenv(FL.ENV, "ON")
    monkeypatch.setenv(PK.ENV, "ON")
    assert RUN.newest_switches_doc()["newest_switches"] == {
        "finished_window_worst_case": True, "prev_window_read_retry": False,
        "profit_keep": {"retain": "0.75", "wait_s": "20", "recover": True}}
