"""Offline execution checks. Fills are scheduled events, never a performance forecast."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as W
from tests import test_l5_btc5m_accum_e2e as A
from tests import test_l5_btc5m_integrated_prod as I
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

UP, DOWN = "UP", "DOWN"


def bid(side, q, px):
    return dict(side=side, qty=D(q), price=D(px), post_only=True, kind="LADDER_RUNG")


def choose(orders, *, heavy=UP, total=".65", gap=".14", pending=(), fits=bool, fee="0"):
    light = DOWN if heavy == UP else UP
    return W.finish_gap(orders=orders, qty={heavy: D(".50") + D(gap), light: D(".50")},
                        cost={heavy: D(total), light: D(0)}, pending=pending,
                        cfg=dict(W.DEFAULTS, add_qty=D(".50"), min_qty=D(".01")), fee=D(fee), fits=fits)


@pytest.mark.parametrize("heavy,light", [(UP, DOWN), (DOWN, UP)])
def test_all_quotes_share_one_gap_including_other_pending_orders(heavy, light):
    pending = [(light, D(".03"), D(".25"), D("0"))]
    orders = [bid(light, ".08", ".24"), bid(light, ".12", ".21"), bid(heavy, ".09", ".75")]
    chosen, tr = choose(orders, heavy=heavy, pending=pending)
    assert [o["qty"] for o in chosen] == [D(".08"), D(".03")]
    assert all(o["side"] == light for o in chosen)
    assert orders[1]["qty"] == D(".12")
    assert tr["actions"] == ["CLIP_TO_GAP", "DEFER_HEAVY"]
    assert D(tr["payoff_all_fill"][UP]) == D(tr["payoff_all_fill"][DOWN]) < 0


@pytest.mark.parametrize("gap", [".009", ".01", ".03", ".14", ".24"])
def test_any_partial_fill_cannot_flip_the_gap(gap):
    orders = [bid(DOWN, ".12", ".38"), bid(DOWN, ".12", ".33")]
    out, _ = choose(orders, gap=gap, total=".47")
    assert sum(o["qty"] for o in out) == W._q(D(gap))
    assert all(o["qty"] >= D(".01") for o in out)


def test_reserved_profit_can_fund_a_ladder_but_debt_cannot_grow():
    orders = [bid(UP, ".04", ".10"), bid(DOWN, ".25", ".38")]
    assert choose(orders, total=".49")[0][0] == orders[0]
    assert choose(orders, total=".50")[0] == [bid(DOWN, ".14", ".38")]
    assert choose(orders, gap="0")[0] == orders  # ordinary next-cycle checks
    assert choose(orders, fits=lambda ws: False)[0] == []
    assert choose([bid(DOWN, ".12", ".99")], fee=".01")[0] == []


def run(tmp_path, mp, fills, rows, switch="ON", keep="1"):
    mp.setenv(W.FINISH_GAP_ENV, switch)
    mp.setenv(W.KEEP_VALID_RESTING_ENV, keep)
    sim = A.run(tmp_path, mp, "BOTH", fills, rows=rows, loop=True)
    assert sorted((s, q) for t, s, p, q in sim.posts if t == 0) == [(DOWN, D(".50")), (UP, D(".50"))]
    I.invariants(sim)
    assert all(ok for _, ok, _, _ in sim.risk)
    return sim


def test_replenish_and_complete_in_both_directions(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, A.TWO_RUNGS + [(150., DOWN), (165., DOWN), (205., UP)],
              A.REVERSAL + [(180., "0.3000", "0.3200")])
    A.safe(sim)
    assert [(s, D(p)) for t, s, p, oid in sim.filled[2:]] == [
        (UP, D(".10")), (UP, D(".10")), (DOWN, D(".38")), (DOWN, D(".38")), (UP, D(".30"))]
    # One full complement remains in the queue. Replenishment only after completion.
    assert [(s, p, q) for t, s, p, q in sim.posts if 120 <= t < 150] == [(DOWN, D(".38"), D(".24"))]
    assert I.qty(sim, UP) == I.qty(sim, DOWN) == D(".86")
    assert min(A.payoff(sim).values()) == D(".2132")


def test_partial_fill_recalculates_remaining_room(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, A.TWO_RUNGS + [(150., DOWN, ".10"), (165., DOWN), (180., DOWN)],
              A.REVERSAL)
    A.safe(sim)
    assert I.qty(sim, UP) == I.qty(sim, DOWN) == D(".74")
    assert any(r.get("finish_gap", {}).get("room") == "0.14"
               and "CLIP_TO_GAP" in r["finish_gap"]["actions"] for _, r in A.ps_traces(sim))


def test_no_reversal_keeps_protected_profit(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, A.TWO_RUNGS, A.NO_REVERSAL)
    A.safe(sim)
    assert I.qty(sim, UP) > I.qty(sim, DOWN)
    assert min(A.payoff(sim).values()) >= D(".025")


@pytest.mark.parametrize("reversal", [True, False])
def test_opening_recovery_then_a_single_repair_attempt(tmp_path, monkeypatch, reversal):
    rows = I.FLAT + [(55., "0.1000", "0.1200")]
    fills = [(7.4, DOWN), (75., UP)]
    if reversal:
        rows += [(120., "0.6000", "0.6200")]
        fills += [(150., DOWN)]
    sim = run(tmp_path, monkeypatch, fills, rows)
    assert len(I.W.takers(sim)) == 1
    assert any("DEFER_HEAVY" in r.get("finish_gap", {}).get("actions", [])
               for _, r in A.ps_traces(sim))
    assert not any(s == UP and t > 75 for t, s, p, q in sim.posts if t < 150)
    if reversal:
        assert I.qty(sim, UP) == I.qty(sim, DOWN) == D(".62")
        assert min(A.payoff(sim).values()) > 0
    else:
        assert I.qty(sim, UP) > I.qty(sim, DOWN)
        assert min(A.payoff(sim).values()) < 0  # cannot guarantee a profitable exit


def test_off_misspelt_and_missing_retention_do_not_change_orders(tmp_path, monkeypatch):
    for keep, switch in [("", "ON"), ("1", "on")]:
        old, new = [run(tmp_path, monkeypatch, A.TWO_RUNGS, A.REVERSAL, v, keep) for v in ("", switch)]
        assert sorted(old.posts[:2]) == sorted(new.posts[:2])
        assert old.posts[2:] == new.posts[2:] and old.inv == new.inv
        assert not any("finish_gap" in r for _, r in A.ps_traces(old))


def test_control_also_keeps_valid_quotes_but_oversubscribes_the_gap(tmp_path, monkeypatch):
    old = run(tmp_path, monkeypatch, A.TWO_RUNGS, A.REVERSAL, switch="")
    new = run(tmp_path, monkeypatch, A.TWO_RUNGS, A.REVERSAL)
    for sim, expected in [(old, ".36"), (new, ".24")]:
        A.safe(sim)
        assert I.qty(sim, UP) - I.qty(sim, DOWN) == D(".24")
        bids = [(p, q) for t, s, p, q in sim.posts if s == DOWN and 120 <= t < 150]
        assert (D(".38"), D(".24")) in bids
        assert sum(q for _, q in bids) == D(expected)


@pytest.mark.parametrize("first", [UP, DOWN])
def test_sibling_ack_during_live_count_never_loses_an_ack(tmp_path, monkeypatch, first):
    """Let worker two insert while worker one counts live orders after acceptance.
    The real dictionary iterator used to raise RuntimeError, losing the ACK.
    """
    import threading
    from tests import test_l5_btc5m_execution as T

    reading, inserted = threading.Event(), threading.Event()
    worker = threading.local()
    init, submit = T.Venue.__init__, T.Venue.submit

    class PauseAtMembership(set):
        def __contains__(self, key):
            if getattr(worker, "accepted", False) and not reading.is_set():
                reading.set()
                assert inserted.wait(5)
            return super().__contains__(key)

    def setup(v):
        init(v)
        v.full = PauseAtMembership()

    def overlap(v, intent):
        if intent["side"] != first:
            assert reading.wait(5)
        ack = submit(v, intent)
        if intent["side"] != first:
            inserted.set()
        else:
            worker.accepted = True
        return ack

    with monkeypatch.context() as mp:
        mp.setattr(T.Venue, "__init__", setup)
        mp.setattr(T.Venue, "submit", overlap)
        old = run(tmp_path, mp, A.TWO_RUNGS, A.REVERSAL, "", "")
    assert reading.is_set() and inserted.is_set()
    assert not old.steps()[0]["refused"] and not old.steps()[0]["cancelled"]
    ids = {r[3] for r in old.steps()[0]["placed"]}
    assert len(ids) == 2 and {old.venue.by_oid[k]["side"] for k in ids} == {UP, DOWN}
    new = run(tmp_path, monkeypatch, A.TWO_RUNGS, A.REVERSAL, "ON", "")
    assert sorted(old.posts[:2]) == sorted(new.posts[:2])
    assert old.posts[2:] == new.posts[2:] and old.inv == new.inv
