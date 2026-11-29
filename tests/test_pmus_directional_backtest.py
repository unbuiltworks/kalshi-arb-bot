"""Mechanics of the offline backtest harness (synthetic books only)."""
from decimal import Decimal as D

from src import pmus_directional_backtest as B


def fr(t, bid, ask, ib=None, ia=None, bq=100, aq=100):
    return {"t": float(t), "yes_bid": D(bid), "yes_ask": D(ask),
            "bid_q": bq, "ask_q": aq, "state": "MARKET_STATE_OPEN",
            "ib": None if ib is None else D(ib),
            "ia": None if ia is None else D(ia), "ti": float(t)}


SIM = {"ladder_levels": 1, "latency_s": 3.0}


def mk(policy=None, fill="touch", outcome=1):
    s = dict(B.SIM_DEFAULTS)
    s.update(SIM, fill=fill)
    return B.Market("aec-x-a-b", D("0.01"), outcome,
                    policy or {"directional": False}, s)


def test_new_order_not_fillable_before_latency_and_touch_fills():
    m = mk()
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    yes = m.orders[("YES", 0)]
    assert yes["px"] == D("0.47") and yes["active_t"] == 3.0
    m.fills_at(fr(1, "0.46", "0.47"))          # before active: no fill
    assert m.pos["YES"] == 0
    m.fills_at(fr(3, "0.46", "0.47"))          # ask touches 0.47
    assert m.pos["YES"] == D(2)


def test_through_needs_the_ask_strictly_below_the_bid():
    m = mk(fill="through")
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    m.fills_at(fr(3, "0.46", "0.47"))
    assert m.pos["YES"] == 0
    m.fills_at(fr(6, "0.45", "0.46"))
    assert m.pos["YES"] == D(2)


def test_a_cancelled_order_stays_fillable_until_the_cancel_lands():
    m = mk()
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    m.fills_at(fr(3, "0.48", "0.50"))
    m._replace({}, 3.0)                        # cancel at t=3, lands t=6
    m.fills_at(fr(4, "0.45", "0.46"))          # runs over the stale bid
    assert m.pos["YES"] == D(2)


def test_guard_withholds_an_opening_above_the_international_fair():
    m = mk()
    m.decide(fr(0, "0.48", "0.50", "0.40", "0.42"), flip=False)
    assert ("YES", 0) not in m.orders          # YES 0.47 > 0.41 - 0.01
    assert ("NO", 0) in m.orders


def test_size_cap_and_settlement_accounting():
    m = mk(outcome=0)
    m.decide(fr(0, "0.48", "0.50", "0.49", "0.51"), flip=False)
    m.fills_at(fr(3, "0.46", "0.47", aq=1))    # only 1 displayed
    assert m.pos["YES"] == D(1)
    m.pos.update(YES=D(3), NO=D(2))
    m.cost.update(YES=D("1.41"), NO=D("0.98"))
    r = m.result()
    assert D(r["matched_qty"]) == D(2)
    assert D(r["matched_pnl"]) == D(2) - D(2) * (D("0.47") + D("0.49"))
    assert r["residual_side"] == "YES" and D(r["residual_pnl"]) == -D("0.47")


def test_align_intl_detects_flip():
    same = [fr(i, "0.60", "0.62", "0.60", "0.62") for i in range(20)]
    flip = [fr(i, "0.60", "0.62", "0.38", "0.40") for i in range(20)]
    bad = [fr(i, "0.60", "0.62", "0.10", "0.12") for i in range(20)]
    assert B.align_intl(same) is True
    assert B.align_intl(flip) is False
    assert B.align_intl(bad) is None


def test_run_reports_components_separately_and_labels_theoretical():
    frames = {"aec-x-a-b": [fr(i * 3, "0.48", "0.50", "0.49", "0.51")
                            for i in range(10)]}
    meta = {"aec-x-a-b": {"tick": "0.01", "outcome_yes": 1, "flip": False}}
    for pol in ({"directional": False},
                {"directional": True, "cfg": {"judge_openings": False}}):
        r = B.run(frames, meta, pol, SIM)
        assert r["label"].startswith("THEORETICAL")
        for k in ("1_settled_trading_pnl_after_fees_usd",
                  "2_confirmed_maker_rebates_usd",
                  "3_confirmed_liquidity_rewards_usd",
                  "4_total_realized_net_usd", "5_modelled_incentives_usd",
                  "6_matched_pnl_usd", "6_residual_pnl_usd",
                  "7_peak_capital_usd"):
            assert k in r


# ---- 29 Nov throughput levers (offline keys; all default off)
TF = {"directional": False, "require_fair": True, "edge_min": "0",
      "ev_fill_loss": "0.02"}


def test_conservative_fair_needs_a_settled_band():
    m = mk(dict(TF, tf_conservative=True))
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert not m.orders                         # band not settled yet
    for t in range(1, 12):
        m.decide(fr(t, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert ("YES", 0) in m.orders               # 0.50 - 0.39 >= 0.02


def test_join_rests_at_the_touch_only_when_the_edge_holds_there():
    m = mk(dict(TF, price_mode="join"))
    m.decide(fr(0, "0.40", "0.42", "0.49", "0.51"), flip=False)
    assert m.orders[("YES", 0)]["px"] == D("0.40")
    m2 = mk(dict(TF, price_mode="join"))
    m2.decide(fr(0, "0.48", "0.50", "0.51", "0.52"), flip=False)
    # touch 0.48 has 0.035 edge vs mid .515 -> joined; 0.47 default not used
    assert m2.orders[("YES", 0)]["px"] == D("0.48")


def test_pause_side_keeps_the_side_the_move_runs_away_from():
    pol = dict(TF, pause_side=True)
    m = mk(pol)
    m.sim["pauses"] = True
    m.decide(fr(0, "0.50", "0.52", "0.60", "0.62"), flip=False)
    m.decide(fr(1, "0.46", "0.48", "0.60", "0.62"), flip=False)  # YES fell
    assert m.move_dir == -1
    assert ("YES", 0) not in m.orders
    m0 = mk(TF)
    m0.sim["pauses"] = True
    m0.decide(fr(0, "0.50", "0.52", "0.40", "0.42"), flip=False)
    m0.decide(fr(1, "0.54", "0.56", "0.40", "0.42"), flip=False)  # YES rose
    assert not m0.orders                       # default: both pulled
    m1 = mk(pol)
    m1.sim["pauses"] = True
    m1.decide(fr(0, "0.50", "0.52", "0.40", "0.42"), flip=False)
    m1.decide(fr(1, "0.54", "0.56", "0.40", "0.42"), flip=False)
    assert ("NO", 0) not in m1.orders          # NO threatened when YES rises


def test_slot_limit_and_campaign_room():
    f1 = [fr(t, "0.40", "0.42", "0.49", "0.51") for t in range(0, 40)]
    frames = {"aec-x-a-b": f1, "aec-x-c-d": [dict(f, t=f["t"] + 0.1)
                                             for f in f1]}
    meta = {s: {"tick": "0.01", "outcome_yes": 1, "flip": False}
            for s in frames}
    one = B.run(frames, meta, TF, {"max_markets": 1, "ladder_levels": 1})
    both = B.run(frames, meta, TF, {"ladder_levels": 1})
    d1 = {x["slug"]: x["decisions"] for x in one["rows"]}
    assert d1["aec-x-a-b"].get("placed") and d1["aec-x-c-d"].get("no_slot")
    assert not any(x["decisions"].get("no_slot") for x in both["rows"])
    assert one["capital"]["slot_occupancy"] > 0
    none = B.run(frames, meta, TF, {"campaign_usd": "0.5",
                                    "ladder_levels": 1})
    assert all(not int(x["decisions"].get("placed", 0)) or
               x["decisions"].get("campaign_cap") for x in none["rows"])
