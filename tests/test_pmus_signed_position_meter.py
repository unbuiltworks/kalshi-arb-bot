"""No live transport. Use the existing pilot book and venue fixtures."""
from decimal import Decimal as D

import pytest

from src import pmus_pilot_pnl as P
from src import pmus_crypto_rewards as C
from tests.test_pmus_pilot_pnl import _engine, mk, trade, res

S = "aec-r"


def result(y, n, net):
    m = mk(y, n, str(y * D(".40")), str(n * D(".55")))
    rows = [trade(S, q) for q in (y, n) if q]
    return P.meter({S: m}, rows, venue_net=net)


@pytest.mark.parametrize("y,n", [(5, 0), (0, 5), (2, 7), (7, 2)])
def test_exact_magnitude_wrong_direction_is_unconfirmed(y, n):
    r = result(y, n, {S: str(n - y)})
    assert r["unconfirmed"] == [S]
    assert r["by_market"][S]["status"] == "position_unconfirmed"
    assert D(r["realized_net_usd"]) == D(r["expected_cash_change_usd"]) == 0
    assert not result(y, n, {S: str(y - n)})["unconfirmed"]


@pytest.mark.parametrize("bad", [None, "", "?", "NaN", "Infinity", "-Infinity",
                                 "sNaN", False, {}, {"value": "bad"}])
def test_explicit_bad_value_cannot_prove_flat(bad):
    assert result(5, 5, {S: bad})["unconfirmed"] == [S]


@pytest.mark.parametrize("net", [{}, {S: "0"}, {S: {"value": "0"}}])
def test_complete_walk_can_prove_flat(net):
    r = result(5, 5, net)
    assert not r["unconfirmed"] and D(r["realized_net_usd"]) == D(".25")


def test_no_walk_does_not_claim_confirmation():
    assert not result(5, 5, None)["positions_checked"]


def test_no_fills_does_not_excuse_an_unexpected_position():
    m = mk(0, 0, "0", "0")
    m["orders"]["resting"] = dict(stage="rn1_open", filled="0")
    assert P.meter({S: m}, [], venue_net={S: "2"})["unconfirmed"] == [S]
    assert not P.meter({S: m}, [], venue_net={})["unconfirmed"]


def test_reversed_position_blocks_both_lanes(tmp_path, monkeypatch):
    _, engine = _engine(tmp_path, monkeypatch)
    m = {S: mk(2, 7, "1", "3.15")}
    rows = [trade(S, 2), trade(S, 7)]
    engine.pilot_meter(rows, m, venue_net={S: "5"})
    assert engine.pilot_block() == "pilot_fills_unconfirmed"
    engine._crypto_meter = P.meter(m, rows, venue_net={S: "5"})
    engine._crypto_meter_at = engine._pilot_at
    assert engine.crypto_meter_block() == "crypto_fills_unconfirmed"


@pytest.mark.parametrize("side", ["YES", "NO"])
@pytest.mark.parametrize("delta", [D(".50"), D("-.50")])
@pytest.mark.parametrize("left", [0, 1])
def test_unreconciled_closed_side_cash_cannot_disappear(side, delta, left):
    # A complete sale leaves cost on a side that now owns zero units.
    other = "NO" if side == "YES" else "YES"
    m = mk(0, 0, "0", "0")
    m["orders"] = {"buy": dict(stage="rn1_open", filled="2", side=side),
                   "sell": dict(action="SELL", filled="2", side=side)}
    m["cost"][side] = str(delta)
    rows = [trade(S, 2, fee=".01"), trade(S, 2)]
    if left:
        m["orders"]["rest"] = dict(side=other, filled="1")
        m["pos"][other], m["cost"][other] = "1", ".30"
        rows.append(trade(S, 1))
    net = {S: str(left if other == "YES" else -left)}
    r = P.meter({S: m}, rows, venue_net=net)
    assert r["unconfirmed"] == [S]
    assert r["by_market"][S]["why"] == "closed_side_cash_unresolved"
    # A reward elsewhere must not convert partial accounting into a PASS.
    both = {S: m, "second": mk(1, 1, ".50", ".50")}
    r = P.meter(both, rows + [trade("second", 1), trade("second", 1)], venue_net=net)
    assert D(r["execution"]["contracts"]) == 2
    assert C.net_report(r, {"credited_usd": "1", "pending_usd": "0"}, 0)["verdict"] == "INCOMPLETE"
    m["settle_px"] = "1"
    assert P.meter({S: m}, rows, venue_net=net)["unconfirmed"] == [S]
    r = P.meter({S: m}, rows + [res(S)], venue_net={})
    assert not r["unconfirmed"]
    assert D(r["settled_net_usd"]) == D(m["pos"]["YES"]) - delta - D(".30") * left - D(".01")


@pytest.mark.parametrize("net", [[], False, "", 0])
def test_missing_collection_cannot_count_as_a_complete_walk(net):
    with pytest.raises(ValueError, match="venue_net"):
        result(1, 1, net)


@pytest.mark.parametrize("bad", ["NaN", "sNaN", "Infinity", "0", "-Infinity"])
def test_bad_trade_size_cannot_certify_a_pair(bad):
    m = {S: mk(1, 1, ".40", ".50")}
    r = P.meter(m, [trade(S, 2), trade(S, bad)], venue_net={})
    assert r["unconfirmed"] == [S]


@pytest.mark.parametrize("qty", ["0.01", "0.0000001"])
def test_opposite_sign_is_never_rounding_dust(qty):
    m = {S: mk(qty, 0, "0", "0")}
    r = P.meter(m, [trade(S, qty)], venue_net={S: "-" + qty})
    assert r["unconfirmed"] == [S]


def test_mixed_market_sale_does_not_pass_the_sports_gate(tmp_path, monkeypatch):
    _, engine = _engine(tmp_path, monkeypatch)
    m = mk(0, 0, ".50", "0", fills=[1, 1])
    m["orders"]["o1"].update(side="YES", action="SELL")
    rows = [trade(S, 1), trade(S, 1)]
    engine.pilot_meter(rows, {S: m}, venue_net={})
    assert engine.pilot_block() == "pilot_fills_unconfirmed"
    assert not engine.b.d.get("pilot_loss_stop")


def test_zero_fills_with_book_inventory_is_unconfirmed():
    m = mk(1, 1, ".40", ".55")
    for o in m["orders"].values():
        o["filled"] = "0"
    assert P.meter({S: m}, [], venue_net={})["unconfirmed"] == [S]


@pytest.mark.parametrize("cash", [".0178", "-.0178"])
def test_taker_only_closed_cash_needs_resolution_and_verified_price(tmp_path, monkeypatch, cash):
    from tests.test_pmus_sports_audit_starvation import _settles
    _, e = _engine(tmp_path, monkeypatch)
    e.v.t = object()
    m = e.b.m(S)
    m.update(done=True, orders={
        "buy": dict(stage="edge_taker_open", side="YES", filled="1.78", open=False),
        "sell": dict(stage="edge_taker_exit", side="YES", filled="1.78", action="SELL", open=False)})
    m["cost"]["YES"] = cash
    rows = [trade(S, "1.78", fee=".01"), trade(S, "1.78")]
    table = {}
    seen = _settles(monkeypatch, table)
    assert P.book_worst_case({S: m}) == -D(cash)
    assert e.settle_lookups(1) == {"looked": 1, "found": 0}
    assert P.meter({S: m}, rows + [res(S)], venue_net={})["unconfirmed"] == [S]
    table[S] = {"final": True, "px": "0"}
    assert e.settle_lookups(1) == {"looked": 1, "found": 1}
    assert P.meter({S: m}, rows, venue_net={})["unconfirmed"] == [S]
    final = P.meter({S: m}, rows + [res(S)], venue_net={})
    assert final["unconfirmed"] == []
    assert D(final["settled_net_usd"]) == -D(cash) - D(".01")
    assert e.settle_lookups(1)["looked"] == 0
    assert seen == [S, S]
