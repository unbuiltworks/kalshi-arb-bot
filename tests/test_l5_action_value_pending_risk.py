"""Pending fills may consume the same inventory deficit."""
from decimal import Decimal as D
from itertools import product
import random
from src import l5_action_value as AV

BOOK = {"bid": ".48", "ask": ".50", "bid_shares": "50", "ask_shares": "50"}
HELD = {AV.UP: (D(".10"), D(".045")), AV.DOWN: (D(0), D(0))}

def evaluate(working=(), limits=None):
    return AV.evaluate(inv=HELD, book=BOOK, working=list(working),
                       t=30., limits=limits or {}, top=1000)

def test_two_completions_can_create_new_excess():
    wk = [{"side": AV.DOWN, "price": ".40", "qty": ".10"}]
    r = evaluate(wk)
    c = next(c for c in r["top"] if c["kind"] == "MAKER"
             and c["side"] == AV.DOWN and D(c["qty"]) == D(".10")
             and D(c["price"]) == D(".50"))
    assert D(c["value"]["completed_qty"]) == D(".10")
    assert D(c["value"]["completion_qty_min_pending"]) == 0
    assert D(c["value"]["completion_qty_max_pending"]) == D(".10")
    assert D(c["worst_unmatched_after"][AV.DOWN]) == D(".045")
    limited = evaluate(wk, {"unmatched_cap_usd": ".03"})
    assert not any(x["kind"] == "MAKER" and x["side"] == AV.DOWN
                   and D(x["qty"]) == D(".10") and D(x["price"]) == D(".50")
                   for x in limited["top"])

def test_fee_reservation_in_side_cap():
    flat = {s: (D(0), D(0)) for s in AV.SIDES}
    def run(cap):
        return AV.evaluate(inv=flat, book=BOOK, working=[], t=30.,
                           limits={"side_cap_usd": cap}, top=1000)
    def has(r):
        return any(c["side"] == AV.UP and c["kind"] == "TAKER"
                   and D(c["qty"]) == D(".10") for c in r["top"])
    assert has(run(".055"))
    assert not has(run(".052"))

def test_invalid_working_order_fails_closed_in_report():
    assert evaluate([{"side": "UNKNOWN", "price": ".4", "qty": ".1"}])["why"] == "WORKING_ORDER_UNUSABLE"
    assert evaluate([{"side": AV.UP, "price": ".4", "qty": "-.1"}])["why"] == "WORKING_ORDER_UNUSABLE"

def test_stress_formula_matches_partial_fill_enumeration():
    rng = random.Random(42)
    for _ in range(100):
        inv = {}
        for s in AV.SIDES:
            q = D(rng.randrange(11))/100
            inv[s] = (q, q*D(rng.randrange(1,100))/100)
        wk = [(rng.choice(AV.SIDES), D(rng.randrange(1,100))/100,
               D(rng.randrange(1,11))/100) for _ in range(4)]
        observed = {s: D(0) for s in AV.SIDES}
        for fractions in product((D(0), D(".5"), D(1)), repeat=len(wk)):
            q = {s: inv[s][0] for s in AV.SIDES}
            c = {s: inv[s][1] for s in AV.SIDES}
            for (s, p, n), f in zip(wk, fractions):
                q[s] += n*f
                c[s] += p*n*f
            for s in AV.SIDES:
                if q[s]:
                    observed[s] = max(observed[s],
                        c[s]*max(D(0), q[s]-q[AV._other(s)])/q[s])
        assert AV.worst_unmatched_by_side(inv, wk) == observed
