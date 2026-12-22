"""Synthetic controls. No venue identifiers or actual positions."""
from decimal import Decimal as D

import pytest
from analysis.l5.btc5m.position_build import settled_attribution as A


def report():
    # 0.5 each costs .45, plus .01 fee. Later .1 DOWN at .1 costs .01.
    rows = []
    for n, (side, qty, px, fee) in enumerate([
            ("UP", ".50", ".50", ".01"), ("DOWN", ".50", ".60", "0"),
            ("DOWN", ".10", ".90", "0")]):
        t = "2026-12-01T00:00:0%d.001Z" % n
        rows.append(dict(side=side, venue_order_id=str(n), state="FILLED", filled_qty=qty, venue_fees=fee,
                         venue=dict(avgPx=px, insertTime=t, lastTransactTime=t)))
    return dict(market="demo", filled_orders=3, fills_qty="1.10", fills_cost_usd=".46", submit_uncertain=0,
                close=dict(clean=True, unresolved=[]), orders=rows, venue_fees=dict(complete=True,
                per_order={"0": ".01", "1": "0", "2": "0"}, total_usd=".01"),
                reconcile=dict(agrees=True, read=True, venue_net="-.1", venue_rows=[dict(slug="demo", netPositionDecimal="-.1")],
                               ours_net_up_minus_down="-.1", ours={"UP":dict(qty=".5", cost=".26"),
                                                                  "DOWN":dict(qty=".6", cost=".21")}))


@pytest.mark.parametrize("net,receipt", [(".03", "0"), (".13", ".10")])
def test_one_residual_wins_only_one_outcome(net, receipt):
    r = report()
    r["orders"].reverse()
    t = A.audit([r], {"demo": net}, ".5")["total"]
    assert t["settled"] == D(net)
    assert t["opening"] == D(".04")
    assert t["later_residual_payout"] == D(receipt)
    assert t["later_residual_cost"] == D(".01")
    assert t["later_floor_change"] == D("-.01")
    assert t["floor"] == D(".03")
    assert t["fees"] == D(".01")


def test_netted_position_only_when_balanced():
    r = report()
    r["reconcile"].update(venue_rows=[], venue_net=None)
    with pytest.raises(ValueError):
        A.audit([r], {"demo": ".03"}, ".5")
    r["orders"].pop()
    r.update(filled_orders=2, fills_cost_usd=".45", fills_qty="1")
    del r["venue_fees"]["per_order"]["2"]
    r["reconcile"]["ours"]["DOWN"].update(qty=".50", cost=".20")
    r["reconcile"].update(ours_net_up_minus_down="0")
    t = A.audit([r], {"demo": ".04"}, ".5")["total"]
    assert t["empty_net_rows"] == 1 and t["floor"] == t["settled"] == D(".04")


def test_stranded_opening_does_not_become_an_add():
    r = report()
    r["orders"] = r["orders"][:1]
    r.update(filled_orders=1, fills_cost_usd=".25", fills_qty=".5")
    r["venue_fees"]["per_order"] = {"0":".01"}
    r["reconcile"]["ours"]["DOWN"].update(qty="0", cost="0")
    r["reconcile"].update(ours_net_up_minus_down=".5", venue_net=".5")
    r["reconcile"]["venue_rows"][0]["netPositionDecimal"] = ".5"
    for net in (".24", "-.26"):
        t = A.audit([r], {"demo":net}, ".5")["total"]
        assert t["opening"] == t["settled"] == D(net)
        assert t["later_net"] == 0 and t["opening_floor"] == D("-.26")


@pytest.mark.parametrize("corrupt", [
    lambda r: r["reconcile"]["venue_rows"][0].update(marketSlug="wrong"),
    lambda r: r["reconcile"]["venue_rows"][0].update(netPositionDecimal="0"),
    lambda r: r.update(fills_cost_usd=".47"), lambda r: r.update(fills_qty="1.11"),
    lambda r: r.update(submit_uncertain=1), lambda r: r["orders"][2].update(venue_order_id="1"),
    lambda r: r["orders"][2].update(state="UNCERTAIN"), lambda r: r["orders"][0].update(venue_fees=".02"),
    lambda r: r["orders"][2]["venue"].update(avgPx=".10"),
    lambda r: r["venue_fees"].update(complete=False), lambda r: r["venue_fees"].update(total_usd=".02"),
    lambda r: r["reconcile"].update(agrees=False), lambda r: r["reconcile"].update(venue_net=".1"),
    lambda r: r["reconcile"]["ours"]["UP"].update(cost=".25"), lambda r: r["close"].update(clean=False),
    lambda r: r["orders"][1]["venue"].update(lastTransactTime="2026-12-01T00:00:05Z"),
    lambda r: r["orders"][1]["venue"].update(lastTransactTime="2026-12-01T00:00:02.001Z")])
def test_inconsistent_or_unverifiable_reports_are_rejected(corrupt):
    r = report()
    corrupt(r)
    with pytest.raises(ValueError):
        A.audit([r], {"demo":".03"}, ".5")


def test_coverage_and_duplicate_ids_across_markets():
    a, b = report(), report()
    b["market"] = "another"
    for reports in ([a], [a, a], [a, b]):
        with pytest.raises(ValueError):
            A.audit(reports, {"demo":".13", "another":".13"}, ".5")
    with pytest.raises(ValueError):
        A.audit([a], {"demo":".04"}, ".5")
    with pytest.raises(ValueError):
        A.unique([("demo", ".03"), ("demo", ".03")])


def test_later_matched_and_residual_are_separate():
    r = report()
    r["orders"].append(dict(side="UP", venue_order_id="3", state="FILLED", filled_qty=".06", venue_fees="0",
         venue=dict(avgPx=".80", insertTime="2026-12-01T00:00:04Z", lastTransactTime="2026-12-01T00:00:04Z")))
    r.update(filled_orders=4, fills_qty="1.16", fills_cost_usd=".508")
    r["venue_fees"]["per_order"]["3"] = "0"
    r["reconcile"].update(ours_net_up_minus_down="-.04", venue_net="-.04")
    r["reconcile"]["ours"]["UP"].update(qty=".56", cost=".308")
    r["reconcile"]["venue_rows"][0]["netPositionDecimal"] = "-.04"
    t = A.audit([r], {"demo":".042"}, ".5")["total"]
    assert t["later_matched"] == D(".006")
    assert t["later_residual_cost"] == D(".004")
    assert t["later_net"] == t["later_floor_change"] == D(".002")
