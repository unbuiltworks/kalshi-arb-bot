"""src/pmus_l5_payoff: two-outcome inventory economics (pure)."""
from decimal import Decimal as D

import pytest

from src import pmus_l5_payoff as PO
from src import pmus_fees as FEES

CFG = {"risk": D("0.25"), "keep": D("0.5"), "hedge_max_cost": D("0.02"),
       "min_gain": D(0)}
# the owner's example: 15 YES @ 0.45, 18 NO @ 0.50
POS = {"YES": D(15), "NO": D(18)}
COST = {"YES": D("6.75"), "NO": D("9.00")}


def test_outcomes_owner_example():
    st = PO.state(POS, COST)
    assert st["pnl_yes"] == D("-0.75")
    assert st["pnl_no"] == D("2.25")
    assert st["short"] == "YES" and st["gap"] == D(3)
    assert not st["locked"]
    lk = PO.lock_price(POS, COST)
    assert lk["side"] == "YES" and lk["qty"] == D(3)
    assert lk["max_px"] == D("0.75")      # any YES price < 0.75 locks


def test_owner_example_buys_three_yes_at_30c_and_locks():
    # YES at 0.30 with a fair-neutral edge of 0: the plan buys exactly the
    # 3-contract gap and both outcomes become +1.35
    r = PO.buy_plan(POS, COST, "YES", "0.30", 10, D(0), CFG, step=1)
    assert r["qty"] == D(3)
    assert r["after"]["pnl_yes"] == D("1.35")
    assert r["after"]["pnl_no"] == D("1.35")
    assert r["locks"] and r["why"] == "locks_both_outcomes"


def test_positive_edge_extends_past_lock_only_when_it_out_earns_risk():
    # past equalisation each YES adds 0.05 EV and costs 0.25 x 0.30 of the
    # worst outcome: stop at the lock
    r = PO.buy_plan(POS, COST, "YES", "0.30", 10, D("0.05"), CFG, step=1)
    assert r["qty"] == D(3)
    # pure conservative EV (risk 0) takes the whole size
    r0 = PO.buy_plan(POS, COST, "YES", "0.30", 10, D("0.05"),
                     dict(CFG, risk=D(0)), step=1)
    assert r0["qty"] == D(10)


def test_realized_exit_in_cost_and_fees_lower_both_outcomes():
    # SELL proceeds come off cost (engine accounting): 10 YES bought 0.40,
    # 4 sold 0.55 -> held 6, cost 4.00 - 2.20 = 1.80
    st = PO.state({"YES": 6, "NO": 0}, {"YES": "1.80", "NO": 0}, fees="0.10")
    assert st["pnl_yes"] == D("4.10") and st["pnl_no"] == D("-1.90")


def test_no_fair_fails_closed_to_caller():
    r = PO.buy_plan(POS, COST, "YES", "0.30", 3, None, CFG)
    assert r["qty"] is None and r["why"] == "no_fair"


def test_open_risk_separate_from_inventory_risk():
    flat = {"YES": 0, "NO": 0}
    # opening clip: the engine admission decides (open_risk 0)
    r = PO.buy_plan(flat, flat, "YES", "0.50", "0.2", D("0.01"), CFG)
    assert r["qty"] == D("0.2")
    # a second clip ahead of it is NOT an opening: risk 0.25 x 0.5 > 0.01
    r2 = PO.buy_plan(flat, flat, "YES", "0.49", "0.2", D("0.01"), CFG,
                     ahead=[("YES", "0.50", "0.2")])
    assert r2["qty"] == 0
    r3 = PO.buy_plan(flat, flat, "YES", "0.50", "0.2", D("0.01"),
                     dict(CFG, open_risk=D("0.25")))
    assert r3["qty"] == 0


def test_no_blind_averaging_down_heavy_side():
    # heavy NO side, small positive edge: risk charge refuses the add
    pos, cost = {"YES": 0, "NO": 5}, {"YES": 0, "NO": "3.00"}
    r = PO.buy_plan(pos, cost, "NO", "0.50", 2, D("0.02"), CFG, step=1)
    assert r["qty"] == 0
    # pure EV (risk 0) admits it: the charge is what stops it
    r0 = PO.buy_plan(pos, cost, "NO", "0.50", 2, D("0.02"),
                     dict(CFG, risk=D(0)), step=1)
    assert r0["qty"] == 2


def test_negative_edge_never_adds_to_heavy_side_or_flat():
    r = PO.buy_plan({"YES": 0, "NO": 0}, {"YES": 0, "NO": 0}, "YES", "0.5",
                    2, D("-0.001"), CFG)
    assert r["qty"] == 0 and r["why"] == "negative_edge_not_a_hedge"


def test_expensive_hedge_refused_cheap_hedge_sized_to_gap():
    pos, cost = {"YES": 4, "NO": 0}, {"YES": "2.00", "NO": 0}
    bad = PO.buy_plan(pos, cost, "NO", "0.45", 10, D("-0.10"), CFG, step=1)
    assert bad["qty"] == 0 and bad["why"] == "hedge_too_expensive"
    ok = PO.buy_plan(pos, cost, "NO", "0.45", 10, D("-0.01"), CFG, step=1)
    assert ok["qty"] == 4          # never past equalisation
    assert ok["after"]["pnl_yes"] == ok["after"]["pnl_no"]


def test_protect_locked_profit():
    # locked +1.00 both ways; a positive-edge add may not take the worse
    # outcome below keep x 1.00 = 0.50
    pos, cost = {"YES": 10, "NO": 10}, {"YES": "4.50", "NO": "4.50"}
    r = PO.buy_plan(pos, cost, "YES", "0.50", 10, D("0.03"),
                    dict(CFG, risk=D(0)), step=1)
    assert r["qty"] == 1 and r["after"]["worst"] >= D("0.50")
    r2 = PO.buy_plan(pos, cost, "YES", "0.50", 10, D("0.03"),
                     dict(CFG, risk=D(0), keep=D(1)), step=1)
    assert r2["qty"] == 0 and r2["why"] == "protect_locked_profit"


def test_ahead_bids_counted_before_this_one():
    # two resting YES bids ahead already close the gap: nothing more
    r = PO.buy_plan(POS, COST, "YES", "0.30", 5, D("-0.005"), CFG, step=1,
                    ahead=[("YES", "0.31", 3)])
    assert r["qty"] == 0


def test_taker_fee_reduces_both_outcomes():
    fee = lambda p, q: sum(FEES.taker_fee_order([(p, q)]), D(0))  # noqa
    r = PO.buy_plan(POS, COST, "YES", "0.30", 3, D(0), CFG, fee_fn=fee,
                    step=1)
    f = fee(D("0.30"), D(3))
    assert r["qty"] == 3
    assert r["after"]["pnl_yes"] == D("1.35") - f


@pytest.mark.parametrize("risk", ["0", "0.1", "0.25", "1"])
def test_never_exceeds_max_qty_and_monotone_value(risk):
    for side in ("YES", "NO"):
        for px in ("0.05", "0.3", "0.5", "0.8", "0.97"):
            for e in ("-0.02", "0", "0.01", "0.1"):
                r = PO.buy_plan(POS, COST, side, px, "2.37", D(e),
                                dict(CFG, risk=D(risk)))
                assert r["qty"] is not None and D(0) <= r["qty"] <= D("2.37")
                if r["qty"] > 0:
                    assert r["dj"] > 0


def test_config_bounded():
    c = PO.config({"PMUS_L5_PAYOFF_RISK": "99", "PMUS_L5_PAYOFF_KEEP": "-1",
                   "PMUS_L5_PAYOFF_HEDGE_MAX_COST": "x"})
    assert c["risk"] == D(5) and c["keep"] == D(0)
    assert c["hedge_max_cost"] == D("0.02")   # unreadable -> default
    d = PO.config({})
    assert d["risk"] == D("0.25") and d["keep"] == D("0.5")


def test_flat_market_is_not_locked_and_opens_on_edge():
    flat = {"YES": 0, "NO": 0}
    st = PO.state(flat, flat)
    assert not st["locked"]
    r = PO.buy_plan(flat, flat, "YES", "0.50", "0.2", D("0.01"),
                    dict(CFG, risk=D(0)))
    assert r["qty"] == D("0.2") and r["why"] == "positive_value"
    # zero edge, risk 0: no value, nothing bought
    r0 = PO.buy_plan(flat, flat, "YES", "0.50", "0.2", D(0),
                     dict(CFG, risk=D(0)))
    assert r0["qty"] == 0 and r0["why"] == "no_positive_value"


def test_best_bid_finds_lock_on_side_legacy_would_not_quote():
    # owner example: YES touch 0.31, fair 0.33 -> a lock on YES at the
    # touch (both outcomes positive after)
    edge = lambda p: D("0.33") - p                     # noqa: E731
    b = PO.best_bid(POS, COST, "YES", ["0.31", "0.30", "0.29"], edge, 10,
                    CFG, step=1)
    assert b is not None and b["qty"] == D(3) and b["locks"]
    assert b["after"]["pnl_yes"] > 0 and b["after"]["pnl_no"] > 0


def test_best_bid_none_without_fair_or_value():
    assert PO.best_bid(POS, COST, "YES", ["0.31"], lambda p: None, 10,
                       CFG) is None
    flat = {"YES": 0, "NO": 0}
    assert PO.best_bid(flat, flat, "YES", ["0.5"], lambda p: D("-0.01"),
                       1, CFG) is None


def test_best_bid_weighs_depth():
    flat = {"YES": 0, "NO": 0}
    # same edge per tick deeper +1c: decay 0.5 keeps the touch
    edge = lambda p: D("0.52") - p                     # noqa: E731
    b = PO.best_bid(flat, flat, "YES", ["0.50", "0.49"], edge, 1,
                    dict(CFG, risk=D(0)), step=1)
    assert b["k"] == 0


def _edge_c(c):
    return lambda p: D(c) - D(str(p))


def test_retain_ignores_touch_move_without_material_change():
    flat = {"YES": 0, "NO": 0}
    cfg = dict(CFG, risk=D(0))
    best = PO.best_bid(flat, flat, "YES", ["0.51", "0.50"], _edge_c("0.53"),
                       "0.2", cfg, step="0.01")
    # resting at 0.50 (one tick behind the new touch 0.51): keep queue
    r = PO.retain(flat, flat, "YES", "0.50", "0.2", best, _edge_c("0.53"),
                  cfg, k_rest=1)
    assert r["keep"]


def test_retain_reprices_when_value_gone_or_excess_or_materially_better():
    flat = {"YES": 0, "NO": 0}
    cfg = dict(CFG, risk=D(0))
    assert PO.retain(flat, flat, "YES", "0.50", "0.2", None,
                     _edge_c("0.49"), cfg)["why"] == "no_value_at_rest"
    assert PO.retain(flat, flat, "YES", "0.50", "0.2", None,
                     lambda p: None, cfg)["why"] == "no_fair"
    # owner example: resting 10 YES @0.30 when only 3 lock -> excess
    assert PO.retain(POS, COST, "YES", "0.30", 10, None, _edge_c("0.30"),
                     CFG, step=1)["why"] == "excess_qty"
    best = {"score": D("1.0"), "qty": D(1), "px": D("0.40")}
    assert PO.retain(flat, flat, "YES", "0.50", "0.2", best,
                     _edge_c("0.53"), cfg)["why"] == "materially_better"


def test_retain_replenishes_after_partial_fill():
    pos, cost = {"YES": 0, "NO": 3}, {"YES": 0, "NO": "1.50"}
    best = PO.best_bid(pos, cost, "YES", ["0.40"], _edge_c("0.40"), 3, CFG,
                       step=1)
    assert best["qty"] == 3
    r = PO.retain(pos, cost, "YES", "0.40", 1, best, _edge_c("0.40"), CFG,
                  step=1)
    assert not r["keep"] and r["why"] == "replenish"


def test_sequence_accumulates_both_sides_replenishes_and_improves_both():
    """a price path: YES cheap, then NO cheap, then YES cheap again. Each
    pass the plan is recomputed from the CURRENT inventory, partially
    filled bids are replenished, multiple contracts build on either side
    and the worst outcome improves monotonically once hedging starts."""
    pos = {"YES": D(0), "NO": D(0)}
    cost = {"YES": D(0), "NO": D(0)}
    cfg = dict(CFG, risk=D("0.02"))
    path = [("YES", "0.40", "0.45"), ("YES", "0.40", "0.45"),
            ("NO", "0.45", "0.55"), ("NO", "0.44", "0.55"),
            ("YES", "0.38", "0.45"), ("NO", "0.43", "0.55")]
    worst = []
    for side, px, fair in path:
        edge = (lambda p, f=D(fair): f - D(str(p)))
        b = PO.best_bid(pos, cost, side, [px], edge, 3, cfg, step=1)
        if PO.state(pos, cost)["locked"]:
            # once both outcomes are positive, protect the locked profit
            assert b is None
            continue
        assert b is not None
        fill = min(b["qty"], D(2))                 # partial fill
        pos[side] += fill
        cost[side] += fill * D(px)
        worst.append(PO.state(pos, cost)["worst"])
    assert pos["YES"] >= 2 and pos["NO"] >= 2
    st = PO.state(pos, cost)
    assert st["pnl_yes"] > 0 and st["pnl_no"] > 0     # both outcomes up
    assert worst[-1] > worst[1] and pos == {"YES": 4, "NO": 4}


def test_floor_abs_allows_continued_accumulation_without_touching_floor():
    # locked asymmetric: pnl_yes 2.00, pnl_no 1.00. A YES buy lowers the
    # NO outcome by px per contract: with the full floor 1.00 nothing can
    # be added on YES; a NO buy raises NO and lowers YES (2.00 -> floor)
    pos, cost = {"YES": 10, "NO": 9}, {"YES": "4.00", "NO": "4.00"}
    st = PO.state(pos, cost)
    assert (st["pnl_yes"], st["pnl_no"]) == (D(2), D(1))
    cfg = dict(CFG, risk=D(0), floor_abs=D(1))
    y = PO.buy_plan(pos, cost, "YES", "0.40", 5, D("0.05"), cfg, step=1)
    assert y["qty"] == 0
    n = PO.buy_plan(pos, cost, "NO", "0.40", 5, D("0.05"), cfg, step=1)
    assert n["qty"] > 0 and n["after"]["worst"] >= D(1)
    # every partial fill also keeps the floor
    for q in range(0, int(n["qty"]) + 1):
        pp, cc = PO.after_buy(pos, cost, "NO", "0.40", q)
        assert PO.state(pp, cc)["worst"] >= D(1)


def _tfee(fills):
    return sum(FEES.taker_fee_order(fills), D(0))


def test_taker_complete_owner_example_locks_after_fees():
    # 15 YES @0.45 / 18 NO @0.50: YES asks 0.30 x2, 0.31 x5
    r = PO.taker_complete(POS, COST, "YES", [("0.30", 2), ("0.31", 5)],
                          _tfee, 10, step=1)
    assert r["qty"] == 3 and r["limit"] == D("0.31")
    assert r["after"]["worst"] > 0
    assert r["after"]["worst"] == min(r["after"]["pnl_yes"],
                                      r["after"]["pnl_no"])


def test_taker_complete_refuses_when_no_lock_and_respects_depth():
    # pair too expensive: held NO avg 0.60, YES ask 0.45 -> no lock
    pos, cost = {"YES": 0, "NO": 2}, {"YES": 0, "NO": "1.20"}
    r = PO.taker_complete(pos, cost, "YES", [("0.45", 5)], _tfee, 5, step=1)
    assert r["qty"] == 0 and r["why"] == "no_profitable_lock"
    # held NO avg 0.40, only 1 YES visible at 0.50: cannot lock 2
    pos, cost = {"YES": 0, "NO": 2}, {"YES": 0, "NO": "0.80"}
    r = PO.taker_complete(pos, cost, "YES", [("0.50", 1)], _tfee, 5, step=1)
    assert r["qty"] == 0
