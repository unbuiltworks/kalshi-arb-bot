"""Hand-computed cases for src/pmus_reward_allocation (EXPECTED reward)."""
from datetime import datetime, timezone

import pytest

from src import pmus_reward_allocation as RA


def terms(**kw):
    base = dict(program_id="p", pool_usd=36.0, period_s=3600.0,
                discount_factor=0.5, target_size=100.0, tick=0.01)
    base.update(kw)
    return RA.ProgramTerms(**base)


def snap(bids, asks, own_bids=(), own_asks=(), dt=10.0, **kw):
    return RA.Snapshot(t=0.0, bids=bids, asks=asks, own_bids=own_bids,
                       own_asks=own_asks, dt_s=dt, **kw)


# --------------------------------------------------------------- two makers

def test_two_makers_share_and_budget():
    # bids: maker A 60 @ 0.50, us 40 @ 0.49 (visible in the public book).
    # walk: 60 (<100) then whole level 0.49 -> cum 100 -> stop.
    # total = 60 + 0.5*40 = 80, ours = 20 -> share 0.25.
    t = terms()
    al = RA.snapshot_allocation([(0.50, 60), (0.49, 40)], [(0.52, 100)],
                                [(0.49, 40)], [], t)
    assert al["bid"]["total_score"] == pytest.approx(80.0)
    assert al["bid_share"] == pytest.approx(0.25)
    assert al["ask_share"] == 0.0 and al["ask"]["qualifies"]
    # budget per side-second = 36 / 3600 / 1 * 0.5 = 0.005 -> 10 s x 0.25
    r = RA.expected_reward([snap([(0.50, 60), (0.49, 40)], [(0.52, 100)],
                                 [(0.49, 40)])], t)
    assert r["usd_central"] == pytest.approx(10 * 0.005 * 0.25)
    assert r["usd_lower"] == pytest.approx(r["usd_central"])
    assert r["label"] == RA.LABEL_EXPECTED


def test_hypothetical_quote_not_double_counted():
    # own_in_public False: our 40 is ADDED to a book that does not show it.
    t = terms()
    a = RA.side_walk([(0.50, 60)], [(0.49, 40)], t, True, own_in_public=False)
    b = RA.side_walk([(0.50, 60), (0.49, 40)], [(0.49, 40)], t, True,
                     own_in_public=True)
    assert a["share"] == pytest.approx(b["share"]) == pytest.approx(0.25)


def test_two_makers_both_sides_and_no_leg_orientation():
    # our NO bid at 0.48 is a YES offer at 0.52 (1 - 0.48)
    ob, oa = RA.own_from_yes_no(yes_bids=[(0.50, 50)], no_bids=[(0.48, 50)])
    assert oa == [(pytest.approx(0.52), 50.0)]
    t = terms()
    # each side: other maker 50 @ touch + us 50 @ touch -> share 0.5
    al = RA.snapshot_allocation([(0.50, 100)], [(0.52, 100)], ob, oa, t)
    assert al["bid_share"] == pytest.approx(0.5)
    assert al["ask_share"] == pytest.approx(0.5)
    r = RA.expected_reward([snap([(0.50, 100)], [(0.52, 100)], ob, oa,
                                 dt=1.0)], t)
    assert r["usd_central"] == pytest.approx(0.005 * 1.0)   # 2 x 0.5 x 0.005


# ----------------------------------------------------------- budget sharing

def test_budget_sharing_divisors():
    t = terms()
    assert RA.budget_per_side_second(t, 1) == pytest.approx(0.005)
    assert RA.budget_per_side_second(t, 2) == pytest.approx(0.0025)
    assert RA.sharing_divisor("market", 5, 50) == 1
    assert RA.sharing_divisor("event", 3, 50) == 3
    assert RA.sharing_divisor("program", 3, 50) == 50
    with pytest.raises(ValueError):
        RA.sharing_divisor("bogus")
    s = [snap([(0.50, 60), (0.49, 40)], [(0.52, 100)], [(0.49, 40)])]
    full = RA.expected_reward(s, t, divisor=1)["usd_central"]
    ev = RA.expected_reward(s, t, divisor=3)["usd_central"]
    assert ev == pytest.approx(full / 3)
    # per-snapshot override (time-varying number of paying markets)
    s2 = [snap([(0.50, 60), (0.49, 40)], [(0.52, 100)], [(0.49, 40)],
               n_sharing=4)]
    assert RA.expected_reward(s2, t, divisor=1)["usd_central"] == \
        pytest.approx(full / 4)


def test_actual_period_length_sets_the_rate():
    es = datetime(2026, 11, 18, 13, 0, tzinfo=timezone.utc)
    pe = datetime(2026, 11, 18, 13, 25, tzinfo=timezone.utc)
    assert RA.period_seconds("live", es, pe) == 1500.0
    assert RA.period_seconds("day_of") == 21600.0
    assert RA.period_seconds("live", es, None) is None      # never guessed
    short = terms(pool_usd=17.0, period_s=1500.0)
    long_ = terms(pool_usd=17.0, period_s=10800.0)
    assert RA.budget_per_side_second(short) / \
        RA.budget_per_side_second(long_) == pytest.approx(7.2)


# ------------------------------------------------------------ below minimum

def test_side_below_target_pays_nothing():
    t = terms()
    al = RA.snapshot_allocation([(0.50, 30), (0.49, 20)], [(0.52, 100)],
                                [(0.50, 30)], [], t)
    assert not al["bid"]["qualifies"] and al["bid_share"] == 0.0
    r = RA.expected_reward([snap([(0.50, 30), (0.49, 20)], [(0.52, 100)],
                                 [(0.50, 30)])], t)
    assert r["usd_central"] == 0.0
    assert r["seconds"]["unqualified_side"] == 10.0


def test_payout_floor_grouping_account_utc_period_end_day():
    items = [
        {"usd": 0.60, "period_end": "2026-11-26T02:02:00Z"},
        {"usd": 0.45, "period_end": "2026-11-26T21:48:00Z"},
        # ends 23:31Z on the 17th: its own UTC day, never carried
        {"usd": 0.49, "period_end": "2026-11-17T23:31:00Z"},
        {"usd": 0.30, "period_end": datetime(2026, 11, 18, 0, 25,
                                              tzinfo=timezone.utc)},
    ]
    g = RA.payable_by_period_end_day(items)
    assert g["days"]["2026-11-26"]["status_expected"] == "PAID"
    assert g["days"]["2026-11-26"]["payable_usd"] == pytest.approx(1.05)
    assert g["days"]["2026-11-17"]["payable_usd"] == 0.0
    assert g["days"]["2026-11-18"]["status_expected"] == "SKIPPED"
    assert g["payable_usd"] == pytest.approx(1.05)
    assert g["usd"] == pytest.approx(1.84)


# ----------------------------------------------- wide-spread disqualification

def test_max_spread_forfeits_the_second_for_everyone():
    # target 100; bids reach it at 0.45, asks at 0.52 -> gap 0.07 > 2 x 0.03
    t = terms(max_spread=0.03)
    al = RA.snapshot_allocation([(0.45, 100)], [(0.52, 100)],
                                [(0.45, 50)], [(0.52, 50)], t)
    assert al["forfeited"] and al["max_spread_ok"] is False
    assert al["bid_share"] == al["ask_share"] == 0.0
    r = RA.expected_reward([snap([(0.45, 100)], [(0.52, 100)],
                                 [(0.45, 50)], [(0.52, 50)])], t)
    assert r["usd_central"] == 0.0 and r["seconds"]["forfeited"] == 10.0


def test_max_spread_exact_limit_pays_and_uses_size_adjusted_prices():
    # gap exactly 2 x 0.035 = 0.07 pays (47c / 54c example of the docs)
    t = terms(max_spread=0.035)
    al = RA.snapshot_allocation([(0.47, 100)], [(0.54, 100)],
                                [(0.47, 50)], [], t)
    assert al["max_spread_ok"] and al["bid_share"] == pytest.approx(0.5)
    # a small order at a tight touch does not set the size-adjusted price:
    # touch 0.49/0.51 but the walk reaches target at 0.44 -> gap 0.07
    t2 = terms(max_spread=0.03)
    al2 = RA.snapshot_allocation([(0.49, 1), (0.44, 99)], [(0.51, 100)],
                                 [(0.49, 1)], [], t2)
    assert al2["bid"]["size_adj_px"] == pytest.approx(0.44)
    assert al2["forfeited"]


def test_no_max_spread_sides_stand_alone():
    t = terms()
    al = RA.snapshot_allocation([(0.50, 100)], [(0.60, 10)],
                                [(0.50, 50)], [], t)
    assert not al["forfeited"] and al["bid_share"] == pytest.approx(0.5)
    assert al["ask_share"] == 0.0


# ------------------------------------------------------- walk / level grouping

def test_order_beyond_target_walk_scores_zero():
    t = terms()
    al = RA.snapshot_allocation([(0.50, 150), (0.49, 40)], [(0.52, 100)],
                                [(0.49, 40)], [], t)
    assert al["bid"]["qualifies"] and not al["bid"]["own_inside"]
    assert al["bid_share"] == 0.0


def test_whole_boundary_level_scores():
    # others 80 @ 0.50, others 50 + us 10 @ 0.49; target 100 is crossed inside
    # 0.49, and the WHOLE level scores: total = 80 + 0.5 * 60 = 110, ours 5
    t = terms()
    al = RA.snapshot_allocation([(0.50, 80), (0.49, 60)], [(0.52, 100)],
                                [(0.49, 10)], [], t)
    assert al["bid"]["total_score"] == pytest.approx(110.0)
    assert al["bid_share"] == pytest.approx(5.0 / 110.0)


def test_our_better_price_moves_best_and_discount():
    # our 10 @ 0.51 improves the best; others 100 @ 0.50 are now 1 tick away
    t = terms()
    b = RA.side_walk([(0.51, 10), (0.50, 100)], [(0.51, 10)], t, True)
    assert b["total_score"] == pytest.approx(10 + 0.5 * 100)
    assert b["share"] == pytest.approx(10 / 60.0)


# ------------------------------------------------------- trajectory helpers

def test_hold_durations_and_unmeasured_seconds():
    hd = RA.hold_durations([0, 60, 300], t_end=330, max_hold_s=90)
    assert hd == [(60, 0), (90, 150), (30, 0)]
    t = terms()
    s = snap([(0.50, 100)], [(0.52, 100)], [(0.50, 50)], [], dt=60,
             dt_unmeasured_s=40)
    r = RA.expected_reward([s], t)
    assert r["usd_lower"] == pytest.approx(60 * 0.005 * 0.5)
    assert r["usd_central"] == pytest.approx(100 * 0.005 * 0.5)


def test_logged_share_inversion():
    assert RA.competing_from_logged_share(0.2, 10) == pytest.approx(40.0)
    assert RA.competing_from_logged_share(0.0, 10) is None
    # our score 5 against 40 competing -> 5 / 45; already counted -> 5 / 40
    assert RA.own_share_given_competing(5, 40) == pytest.approx(5 / 45)
    assert RA.own_share_given_competing(5, 40, True) == pytest.approx(0.125)
    assert RA.own_share_given_competing(5, None) == 0.0


def test_terms_validation():
    with pytest.raises(ValueError):
        terms(period_s=0)
    with pytest.raises(ValueError):
        terms(discount_factor=0)
    with pytest.raises(ValueError):
        terms(max_spread=0)


# ------------------------------------------------------ forecast vs venue

def test_compare_to_venue_separates_expected_and_actual():
    rows = [{"forecast_usd": 1.0, "venue_usd": 0.5, "status": "PAID"},
            {"forecast_usd": 0.1, "venue_usd": 0.2, "status": "SKIPPED"},
            {"forecast_usd": 0.001, "venue_usd": 0.01, "status": "PAID"}]
    c = RA.compare_to_venue(rows)
    assert c["forecast_usd"] == pytest.approx(1.101)
    assert c["venue_computed_usd"] == pytest.approx(0.71)
    assert c["venue_paid_usd"] == pytest.approx(0.51)
    assert c["aggregate_ratio"] == pytest.approx(0.71 / 1.101)
    # the 0.001 forecast is floored at the cent rounding (0.005): 2x
    assert c["within_2x"] == pytest.approx(1.0)


def test_cluster_bootstrap_is_deterministic():
    rows = [{"forecast_usd": 1, "venue_usd": v, "cluster": i % 3}
            for i, v in enumerate([0.5, 1.0, 2.0, 0.4, 0.9, 1.5])]
    a = RA.cluster_bootstrap_ratio(rows, n_boot=200, seed=1)
    b = RA.cluster_bootstrap_ratio(rows, n_boot=200, seed=1)
    assert a == b and a["lo90"] <= a["ratio"] <= a["hi90"]


# ------------------------------------------------ conservative net per hour

def test_conservative_net_per_capital_hour():
    r = RA.conservative_net_per_capital_hour(
        reward_expected_usd_h=1.0, matched_pair_usd_h=0.2,
        adverse_selection_usd_h=0.5, fees_usd_h=0.05, capital_usd=10.0,
        reward_lower_factor=0.4)
    assert r["reward_lower_usd_h"] == pytest.approx(0.4)
    assert r["net_usd_h"] == pytest.approx(0.4 + 0.2 - 0.5 - 0.05)
    assert r["net_usd_per_capital_hour"] == pytest.approx(0.005)
    nf = RA.conservative_net_per_capital_hour(1.0, 0.2, 0.5, 0.05, 10.0,
                                              0.4, floor_cleared=False)
    assert nf["reward_lower_usd_h"] == 0.0
    assert RA.conservative_net_per_capital_hour(
        1, 0, 0, 0, 0)["net_usd_per_capital_hour"] is None
