"""Venue scoring rules (docs.polymarket.us/incentives/liquidity.md and
api-reference/incentives/overview.md, re-read 2 Dec 2026) against
src/pmus_sports_rewards.py and src/pmus_reward_calibration.py.

Rules pinned here, quoted from the venue:
  * "each side of the book is walked from its best price outward, one whole
    price level at a time, until the resting size ... reaches targetSize.
    The price level that gets there is that side's size-adjusted price."
  * "The midpoint is halfway between the two size-adjusted prices -- not the
    best-bid/best-offer midpoint. A small order at the best price ... moves
    the size-adjusted price only when it is what carries the side to
    targetSize."
  * "Sitting exactly on the limit still pays: bids by 47c and asks by 54c
    put the midpoint at 50.5c and each side exactly 3.5c from it."
  * "a 'tick' is always one minimum price increment" (1c or 0.1c).
  * TimePeriod ``end``: "ISO 8601 end timestamp (optional; omitted for
    ongoing programs)".
  * polymarket.us/rewards: "Reward pool: The total amount paid out for a
    time period, shared across the program's markets -- never summed per
    market."
  * "Rewards under $1.00 are not paid out."
"""
from __future__ import annotations

import time

import pytest

from src import pmus_reward_calibration as RC
from src import pmus_sports_rewards as R


def _book(bids, asks):
    return {"bids": [{"px": {"value": str(p)}, "qty": str(q)} for p, q in bids],
            "offers": [{"px": {"value": str(p)}, "qty": str(q)}
                       for p, q in asks]}


# ------------------------------------------------ size-adjusted price

def test_size_adjusted_price_is_the_level_that_reaches_target_not_vwap():
    lv = [(0.50, 100.0), (0.49, 100.0), (0.48, 1000.0)]
    s = R.ladder_side_score(lv, [], 0.01, 0.5, 250.0, True, [])
    assert s["size_adj_px"] == pytest.approx(0.48)
    d = R.own_side_detail(lv, [], 0.01, 0.5, 250.0, True)
    assert d["size_adj_px"] == pytest.approx(0.48)
    w = R.walk_side(lv, 0.01, 0.5, 250.0)
    assert w["size_adj_px"] == pytest.approx(0.48)
    # asks: ascending from the best
    a = R.ladder_side_score([(0.55, 300.0), (0.52, 100.0), (0.53, 100.0)],
                            [], 0.01, 0.5, 250.0, False, [])
    assert a["best"] == pytest.approx(0.52)
    assert a["size_adj_px"] == pytest.approx(0.55)


# ------------------------------------------------ max spread

PER = {"df": 0.5, "targetSize": 1000.0, "maxSpread": 0.035,
       "pool_rate_usd_s": 1.0}


def test_max_spread_docs_example_on_the_limit_pays_despite_small_touch_order():
    # bids reach 1,000 at 0.47 (a 10-lot sits alone at 0.50); asks at 0.54.
    # Size-adjusted prices 0.47 / 0.54 -> exactly 3.5c each from 0.505: PAYS.
    # (The touch-mid reading, 0.52, with a VWAP bid ~0.4703, wrongly failed.)
    bk = _book([(0.50, 10), (0.47, 1000)], [(0.54, 1000)])
    est = R.quote_estimate(bk, PER, 0.47, 0.46, 10.0, 0.01)
    assert est["max_spread_ok"] is True
    assert est["size_adj_mid"] == pytest.approx(0.505)
    assert est["share"] > 0
    q = R.resting_qualification(bk, PER, [], [], 0.01, add_yes=[(0.47, 10)])
    assert q["max_spread_ok"] is True and q["share"] > 0
    qs = R.quote_shares(*R.book_sides(bk), 0.01, 0.5, 1000.0, 0.0, 0.035)
    assert qs["max_spread_ok"] is True


def test_max_spread_fails_when_size_adjusted_prices_are_too_far_apart():
    # 990 at the best bid then 20 at 0.40: the walk reaches 1,000 at 0.40.
    # Size-adjusted gap 0.40 -> 0.51 = 11c > 7c: nobody is paid, although
    # the touch mid and the size-weighted bid are close together.
    bk = _book([(0.50, 990), (0.40, 20)], [(0.51, 1000)])
    # (our NO bid 0.49 = a YES offer joining 0.51; a YES bid of ours would
    # itself carry the bid side to 1,000 at 0.50 and change the answer)
    est = R.quote_estimate(bk, PER, None, 0.49, 10.0, 0.01)
    assert est["max_spread_ok"] is False and est["share"] == 0.0
    q = R.resting_qualification(bk, PER, [], [], 0.01, add_no=[(0.49, 10)])
    assert q["max_spread_ok"] is False and q["share"] == 0.0
    qs = R.quote_shares(*R.book_sides(bk), 0.01, 0.5, 1000.0, 0.0, 0.035)
    assert qs["max_spread_ok"] is False


def test_no_max_spread_each_side_stands_alone():
    per = dict(PER, maxSpread=None)
    bk = _book([(0.50, 1000)], [(0.60, 5)])          # ask side below target
    est = R.quote_estimate(bk, per, 0.50, None, 10.0, 0.01)
    assert est["bid_share"] == pytest.approx(10 / 1010)
    assert est["ask_share"] == 0.0
    assert est["share"] == pytest.approx(0.5 * 10 / 1010)


# ------------------------------------------------ tick = market increment

def test_ticks_use_the_market_increment_not_a_fixed_cent():
    lv = [(0.500, 100.0), (0.499, 100.0)]
    s = R.ladder_side_score(lv, [(0.499, 10.0)], 0.001, 0.5, 1000.0, True, [])
    assert s["ticks_from_best"] == 1
    assert s["our_score"] == pytest.approx(0.5 * 10)
    s = R.ladder_side_score(lv, [(0.499, 10.0)], 0.01, 0.5, 1000.0, True, [])
    assert s["ticks_from_best"] == 0                 # same 1c tick


def test_ask_side_orientation_no_bid_is_a_yes_offer():
    # our NO bid at 0.45 is a YES offer at 0.55: best ask is 0.55, others at
    # 0.56 are one tick behind us.
    bk = _book([(0.50, 1000)], [(0.56, 100)])
    est = R.quote_estimate(bk, dict(PER, maxSpread=None, targetSize=100.0),
                           None, 0.45, 10.0, 0.01)
    assert est["ask_ticks_from_best"] == 0
    assert est["ask_share"] == pytest.approx(10 / (10 + 0.5 * 100))


# ------------------------------------------------ own-order displacement

def test_our_order_improving_the_best_discounts_others_and_can_push_them_out():
    # others 100 at 0.50, target 100. We bid 0.51 x 100: best moves to 0.51,
    # our level alone reaches target, so 0.50 is beyond the walk.
    s = R.ladder_side_score([(0.50, 100.0)], [(0.51, 100.0)], 0.01, 0.3,
                            100.0, True, [])
    assert s["share"] == pytest.approx(1.0)
    # with 50 we need the 0.50 level too, now one tick from best
    s = R.ladder_side_score([(0.50, 100.0)], [(0.51, 50.0)], 0.01, 0.3,
                            100.0, True, [])
    assert s["share"] == pytest.approx(50 / (50 + 0.3 * 100))


# ------------------------------------------------ period end

def test_period_end_is_a_known_field_and_stops_payment():
    now = time.time()
    tp = {"programId": "p", "programType": "liquidityProgram",
          "start": "2026-11-25T05:00:00Z", "rewardPool": 10,
          "status": "active", "discountFactor": 0.3, "targetSize": 100,
          "period": "daily_event", "createdAt": "2026-11-24T00:00:00Z",
          "end": "2026-11-26T05:00:00Z"}
    assert R.unknown_terms(tp) == []
    pm = R.build_program_map({"m": {"timePeriods": [tp]}})
    per = pm["m"]["periods"][0]
    paying, _secs, basis = R.period_pacing(per, None, now, True)
    assert paying is False and basis == "ended"


# ------------------------------------------------ pool scope

def test_event_key_groups_markets_of_one_event():
    assert R.event_key("astatc-nba-bkn-okc-2026-12-02-3pm-bensti-gte1") == \
        "nba-bkn-okc-2026-12-02"
    assert R.event_key("cpceth-eth-above-day-2026-12-02-1560") == \
        "eth-above-day-2026-12-02"
    assert R.event_key("aec-setkameua-kuzgre-chaboh-2026-12-02-dh2") == \
        "setkameua-kuzgre-chaboh-2026-12-02"
    assert R.event_key("no-date-here") == "no-date-here"


def test_program_map_counts_auto_event_sharing_and_period_rate_split():
    tp = {"programId": "props_live", "programType": "liquidityProgram",
          "start": "2026-11-25T05:00:00Z", "rewardPool": 500,
          "status": "active", "discountFactor": 0.35, "targetSize": 400,
          "period": "live"}
    found = {s: {"timePeriods": [tp]} for s in (
        "astatc-nba-bkn-okc-2026-12-02-3pm-a-gte1",
        "astatc-nba-bkn-okc-2026-12-02-3pm-a-gte2",
        "astatc-nba-bkn-okc-2026-12-02-3pm-b-gte1",
        "astatc-nba-lal-bos-2026-12-02-3pm-c-gte1")}
    pm = R.build_program_map(found)
    p = pm["astatc-nba-bkn-okc-2026-12-02-3pm-a-gte1"]["periods"][0]
    assert p["M_event"] == 1                         # unchanged default
    assert p["M_event_auto"] == 3 and p["M_program"] == 4
    pp = R.paying_period(pm["astatc-nba-bkn-okc-2026-12-02-3pm-a-gte1"],
                         now=time.time())
    assert pp["pool_rate_usd_s"] == pytest.approx(500 / 10800.0)
    assert pp["pool_rate_usd_s_event"] == pytest.approx(500 / 10800.0 / 3)
    est = R.quote_estimate(_book([(0.50, 1000)], [(0.52, 1000)]),
                           dict(pp, targetSize=100.0), 0.50, 0.48, 10.0, 0.01)
    assert est["rate_usd_s_event_shared"] == pytest.approx(
        est["rate_usd_s"] / 3)


# ------------------------------------------------ arithmetic / floor

def test_modeled_period_reward_grok_example_normalization():
    # $10 at 0.50 = 20 contracts at the best price; 50,000 competing score on
    # that side; $5,000 pool. One side is half the pool per second:
    # 20 / 50,020 x 5,000 x 0.5 = $0.9996 (not ~$2) at full uptime.
    r = R.modeled_period_reward(own_score=20.0, competing_score=50000.0,
                                pool_usd=5000.0, uptime=1.0)
    assert r == pytest.approx(20 / 50020 * 5000 * 0.5)
    assert R.modeled_period_reward(20.0, 50000.0, 5000.0, uptime=0.5,
                                   pool_divisor=10) == pytest.approx(
        20 / 50020 * 5000 * 0.5 * 0.5 / 10)


def test_payout_floor():
    assert R.payable_after_floor(0.99) == 0.0
    assert R.payable_after_floor(1.0) == 1.0
    assert R.payable_after_floor(3.2) == 3.2


def test_payout_floor_grouping_is_pluggable():
    items = [{"slug": "a", "date": "d", "programId": "P", "period": "live",
              "usd": 0.6},
             {"slug": "b", "date": "d", "programId": "P", "period": "live",
              "usd": 0.6}]
    assert R.payable_by_grouping(items, "row")["payable_usd"] == 0.0
    g = R.payable_by_grouping(items, "program_period_date")
    assert g["payable_usd"] == pytest.approx(1.2) and g["groups"] == 1
    c = R.payable_by_grouping(items, lambda r: r["slug"])
    assert c["payable_usd"] == 0.0 and c["grouping"] == "custom"


# ------------------------------------------------ calibration

def test_ledger_reconcile_reports_computed_amount_ratio_separately():
    # A SKIPPED row still carries the venue's computed reward: that is the
    # estimator test. PAID-only folds the $1 floor into the estimator error.
    store = {}
    RC.merge_rows(store, [
        {"marketSlug": "a", "date": "2026-11-27", "reward": 0.10,
         "status": "SKIPPED", "programType": "liquidityProgram"},
        {"marketSlug": "b", "date": "2026-11-27", "reward": 0.30,
         "status": "PAID", "programType": "liquidityProgram"}], seen=1)
    proj = {"2026-11-27": {"a": {"p1": {"cons_usd": "0.20"}},
                           "b": {"p1": {"cons_usd": "0.20"}}}}
    r = RC.ledger_reconcile(store, proj)
    c = r["calibration"]
    assert c["ratio_paid_over_projected"] == pytest.approx(0.75)
    assert c["ratio_computed_over_projected"] == pytest.approx(1.0)
    assert c["per_market_day_log_errors"] and len(
        c["per_market_day_log_errors"]) == 2
