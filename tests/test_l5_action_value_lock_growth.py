"""Regression tests: conditional lock growth is not realized or guaranteed."""
from decimal import Decimal as D
import json
from src import l5_action_value as AV

BOOK = {"bid": ".48", "ask": ".50", "bid_shares": "50", "ask_shares": "50"}
HELD = {AV.UP: (D(".10"), D(".045")), AV.DOWN: (D(0), D(0))}

def evaluate(working=(), **model):
    return AV.evaluate(inv=HELD, book=BOOK, working=list(working),
                       t=30., limits={}, model=model, top=1000)

def test_maker_can_report_conditional_win_win():
    r = evaluate()
    c = r["lock_growing"]
    assert c is not None and c["kind"] == "MAKER"
    assert c["side"] == AV.DOWN
    assert D(c["worst_if_filled"]) > 0
    assert D(c["worst_after"]) == D(r["worst_before"])
    assert c["floor_preserved_if_no_fill_or_fill"]
    assert r["best"]["kind"] == "HOLD"  # conditional certainty is not EV
    json.dumps(r)

def test_ioc_miss_cannot_raise_unconditional_floor():
    r = evaluate()
    c = next(c for c in r["top"] if c["kind"] == "TAKER"
             and c["side"] == AV.DOWN and D(c["qty"]) == D(".10"))
    assert D(c["worst_if_filled"]) > D(r["worst_before"])
    assert D(c["worst_after"]) == D(r["worst_before"])

def test_pending_order_can_eliminate_conditional_win_win():
    r = evaluate([{"side": AV.UP, "price": ".50", "qty": ".20"}])
    assert r["lock_growing"] is None

def test_risk_floor_accounts_for_no_fill_and_all_pending_vertices():
    working = [{"side": AV.UP, "price": ".50", "qty": ".05"},
               {"side": AV.DOWN, "price": ".44", "qty": ".03"}]
    r = evaluate(working)
    for c in r["top"]:
        if c["kind"] not in ("MAKER", "TAKER"):
            continue
        wk = [(o["side"], D(o["price"]), D(o["qty"])) for o in working]
        extra = [(c["side"], D(c["price"]) + D(c["fee_per_share"]), D(c["qty"]))]
        f = AV.worst_over_fills(HELD, wk, extra)
        assert D(c["worst_if_filled"]) == f
        assert D(c["worst_after"]) == min(f, D(r["worst_before"]))
        assert c["lock_growing"] == (f > D(r["worst_before"]) and f >= 0)
