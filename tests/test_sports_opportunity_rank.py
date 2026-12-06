"""The ranker's load-bearing conventions, pinned.

Each of these encodes a mistake that is easy to make silently and that would
disqualify or mis-rank the whole universe rather than one market.
"""
from __future__ import annotations

import pytest

from src import pmus_sports_opportunity_rank as R


# --------------------------------------------------- the spread IS the margin
def test_maker_pair_cost_is_one_minus_the_spread():
    """bid 0.40 / ask 0.41 -> a maker holding both touches pays 0.99."""
    assert R.maker_pair_cost(0.40, 0.41) == pytest.approx(0.99)
    assert R.maker_pair_cost(0.77, 0.84) == pytest.approx(0.93)


def test_a_wider_spread_is_a_cheaper_pair():
    tight = R.maker_pair_cost(0.50, 0.51)
    wide = R.maker_pair_cost(0.46, 0.55)
    assert wide < tight, "more spread must mean more matched-pair margin"


def test_a_one_sided_book_has_NO_pair_cost_not_a_zero_one():
    """A missing side must not read as a free or perfect pair -- that is how
    an uncompletable market would rank first."""
    assert R.maker_pair_cost(0.40, None) is None
    assert R.maker_pair_cost(None, 0.41) is None


def test_touch_reports_an_absent_side_as_None_never_0():
    assert R.touch([]) == (None, None)
    assert R.touch(None) == (None, None)
    px, qty = R.touch([{"px": {"value": "0.4000"}, "qty": "10502.01"}])
    assert (px, qty) == (0.40, 10502.01)


# ------------------------------------------------------------- flow is real
def test_flow_is_traded_notional_per_minute():
    a = {"notional_traded": "1000", "transact_time": "2026-09-10T18:00:00Z"}
    b = {"notional_traded": "3000", "transact_time": "2026-09-10T18:10:00Z"}
    assert R.flow_usd_per_min(a, b) == pytest.approx(200.0)


def test_unmeasurable_flow_is_None_not_zero():
    """'we could not establish it' and 'nothing traded' must never collapse:
    the first is ignorance, the second is evidence."""
    a = {"transact_time": "2026-09-10T18:00:00Z"}
    b = {"notional_traded": "3000", "transact_time": "2026-09-10T18:10:00Z"}
    assert R.flow_usd_per_min(a, b) is None
    same = {"notional_traded": "1", "transact_time": "2026-09-10T18:00:00Z"}
    assert R.flow_usd_per_min(same, same) is None, "a zero window is not a rate"


def test_a_genuinely_quiet_market_reports_zero_flow():
    a = {"notional_traded": "500", "transact_time": "2026-09-10T18:00:00Z"}
    b = {"notional_traded": "500", "transact_time": "2026-09-10T18:10:00Z"}
    assert R.flow_usd_per_min(a, b) == 0.0


# -------------------------------------------------------- hour-shape and band
def _hist(pairs):
    return [{"longPrice": a, "shortPrice": b} for a, b in pairs]


def test_hour_shape_reads_the_venues_long_short_convention():
    """long = YES ask, short = 1 - YES bid. bid 0.35 / ask 0.355 -> mid
    0.3525 and spread 0.005."""
    out = R.hour_shape(_hist([(0.355, 0.65)] * 4))
    assert out["median_spread"] == pytest.approx(0.005)
    assert out["in_band_fraction"] == 1.0


def test_band_occupancy_counts_only_the_R5F_band():
    out = R.hour_shape(_hist([(0.90, 0.11), (0.50, 0.51),
                              (0.50, 0.51), (0.05, 0.96)]))
    assert out["in_band_fraction"] == pytest.approx(0.5)


def test_empty_history_yields_None_shape_not_a_confident_zero():
    out = R.hour_shape([])
    assert out["points"] == 0
    assert out["in_band_fraction"] is None and out["mid_stdev"] is None


# ------------------------------------------------------- games, not futures
def test_futures_are_excluded_by_TYPE_not_by_date():
    """A season future carries a gameStartTime like any game, so a date-based
    filter would let it through."""
    fut = {"sportsMarketTypeV2": "SPORTS_MARKET_TYPE_FUTURE",
           "gameStartTime": "2026-09-10T00:00:00Z"}
    game = {"sportsMarketTypeV2": "SPORTS_MARKET_TYPE_MONEYLINE",
            "gameStartTime": "2027-01-01T00:00:00Z"}
    assert R.is_game(fut) is False
    assert R.is_game(game) is True


# ------------------------------------------------------------- eligibility
def _row(**kw):
    base = {"state": "MARKET_STATE_OPEN", "bid": 0.40, "ask": 0.41,
            "maker_pair_cost": 0.99, "in_band_fraction": 1.0,
            "flow_usd_per_min": 100.0,
            "slug": "aec-atp-a-b-2026-09-10",
            "now": __import__("datetime").datetime(
                2026, 9, 10, 21, 0,
                tzinfo=__import__("datetime").timezone.utc)}
    base.update(kw)
    return base


def test_an_eligible_row_passes_every_gate():
    out = R.eligibility(_row())
    assert out["eligible"] and out["failed"] == []


@pytest.mark.parametrize("kw,expected", [
    ({"state": "MARKET_STATE_EXPIRED"}, {"state_open"}),
    # a missing side fails BOTH gates, and should: there is no pair cost
    # either. Asserting one name here would have been asserting a bug.
    ({"ask": None, "maker_pair_cost": None},
     {"two_sided", "pair_at_or_below_ceiling"}),
    ({"maker_pair_cost": 1.02}, {"pair_at_or_below_ceiling"}),
    ({"in_band_fraction": 0.1}, {"in_band"}),
    ({"flow_usd_per_min": 0.0}, {"flow_observed"}),
])
def test_each_gate_names_itself_when_it_fails(kw, expected):
    """An empty ranking must say WHICH gate emptied it."""
    out = R.eligibility(_row(**kw))
    assert not out["eligible"]
    assert set(out["failed"]) == expected


def test_unmeasured_flow_is_not_eligible():
    assert not R.eligibility(_row(flow_usd_per_min=None))["eligible"]


# ------------------------------------------------------------------ ranking
def test_rank_orders_by_contemporaneous_flow_and_drops_ineligible():
    rows = [_row(slug=f"aec-x-quiet-2026-09-10", flow_usd_per_min=5.0),
            _row(slug=f"aec-x-busy-2026-09-10", flow_usd_per_min=5000.0),
            _row(slug=f"aec-x-oob-2026-09-10", flow_usd_per_min=9e9,
                 in_band_fraction=0.0)]
    got = [r["slug"] for r in R.rank(rows)]
    assert got == [f"aec-x-busy-2026-09-10", f"aec-x-quiet-2026-09-10"], \
        "out_of_band is unenterable however busy"


def test_ranking_ignores_incentive_program_entirely():
    """OWNER: do not optimize for liquidity rewards. Carrying the flag must
    not move a market."""
    a = _row(slug="aec-x-a-2026-09-10", flow_usd_per_min=10.0,
             incentive_program=True)
    b = _row(slug="aec-x-b-2026-09-10", flow_usd_per_min=20.0,
             incentive_program=False)
    assert [r["slug"] for r in R.rank([a, b])] == ["aec-x-b-2026-09-10",
                                                   "aec-x-a-2026-09-10"]


def test_ranking_does_not_reward_attempt_count():
    """Nothing in the ordering key counts sessions or attempts."""
    import inspect
    src = inspect.getsource(R.rank)
    for token in ("session", "attempt", "count", "reward", "pool"):
        assert token not in src.split('"""')[2], f"{token} leaked into ordering"


# ---------------------------------------- settlement horizon (the cricket gate)
import datetime as _dt  # noqa: E402

_NOW = _dt.datetime(2026, 9, 10, 21, 0, tzinfo=_dt.timezone.utc)


def test_the_county_cricket_market_is_refused():
    """THE CASE THIS GATE EXISTS FOR. aec-county-not-ham-2026-09-08 held the
    only acquisition slot for 5h20m, outside the band, unworkable. It was
    already ~48h old when the engine admitted it, and nothing was reading
    that."""
    assert R.market_age_hours("aec-county-not-ham-2026-09-08", _NOW) == 69.0
    assert R.within_settlement_horizon(
        "aec-county-not-ham-2026-09-08", _NOW) is False


def test_every_market_that_settled_cleanly_is_still_admitted():
    """The gate must not cost us the markets that were fine. All 17 of the
    day's markets that EXPIRED pass, including the 45h-old one."""
    for slug in ("aec-atp-enrval-stetra-2026-09-10",
                 "aec-setkamecz-mulpat-holtom-2026-09-10",
                 "aec-cs2-ica-ff-2026-09-10",
                 "aec-itfme-dannun-andsou-2026-09-09"):
        assert R.within_settlement_horizon(slug, _NOW) is True, slug


def test_a_future_dated_market_is_pregame_not_old():
    """Age is negative for a pre-game listing; negative is not old."""
    assert R.market_age_hours("aec-nfl-chi-car-2026-09-13", _NOW) == -51.0
    assert R.within_settlement_horizon("aec-nfl-chi-car-2026-09-13", _NOW)


def test_an_undated_slug_is_refused_not_assumed_young():
    """None is not young. A slug with no date says nothing about the format's
    length, and the ranker has thousands of alternatives."""
    assert R.market_age_hours("no-date-here", _NOW) is None
    assert R.within_settlement_horizon("no-date-here", _NOW) is False


def test_the_horizon_is_a_named_eligibility_gate():
    row = _row(slug="aec-county-not-ham-2026-09-08", now=_NOW)
    out = R.eligibility(row)
    assert not out["eligible"]
    assert out["failed"] == ["within_settlement_horizon"]


def test_the_threshold_admits_38h_and_refuses_48h():
    """The calibration margin, pinned: 24h would have refused a market that
    settled fine at 38h; cricket was ~48h at admission. Thin, and the module
    docstring says so."""
    assert R.MAX_MARKET_AGE_H == 48.0
    base = _dt.datetime(2026, 9, 10, 14, 0, tzinfo=_dt.timezone.utc)
    assert R.within_settlement_horizon("x-2026-09-09", base) is True   # 38h
    assert R.within_settlement_horizon("x-2026-09-08", base) is False  # 62h


def test_a_date_followed_by_an_outcome_suffix_still_parses():
    """THE REGRESSION. An end-anchored pattern parsed every UCL slug as
    UNDATED -- and undated is refused -- which emptied the entire live slate:
    32 of 32 eligible markets dropped."""
    for slug in ("atc-ucl-fen-rom-2026-09-10-rom",
                 "astatc-ucl-mnu-sab1-2026-09-10-cor-all-gt9pt5",
                 "tsc-ucl-bay-bog-2026-09-10-fh-1pt5",
                 "asc-ucl-bay-bog-2026-09-10-neg-2pt5"):
        assert R.market_age_hours(slug, _NOW) == 21.0, slug
        assert R.within_settlement_horizon(slug, _NOW) is True, slug


def test_the_last_date_in_a_slug_wins():
    """A slug carrying two dates: the market's own date is the later one."""
    assert R.market_age_hours("x-2026-09-08-y-2026-09-10-z", _NOW) == 21.0


# ------------------- DEFAULT-OFF conservative net $ per capital-hour (#251)
def _econ(**kw):
    base = {"reward_expected_usd_h": 0.0, "matched_pair_usd_h": 0.0,
            "adverse_selection_usd_h": 0.0, "fees_usd_h": 0.0,
            "capital_usd": 10.0}
    base.update(kw)
    return base


def test_net_rank_is_off_by_default_and_flow_order_is_unchanged(monkeypatch):
    monkeypatch.delenv(R.NET_RANK_ENV, raising=False)
    busy = _row(slug="aec-x-busy-2026-09-10", flow_usd_per_min=5000.0,
                **_econ(matched_pair_usd_h=-1.0))
    rich = _row(slug="aec-x-rich-2026-09-10", flow_usd_per_min=5.0,
                **_econ(matched_pair_usd_h=1.0))
    assert [r["slug"] for r in R.rank([rich, busy])] == [
        "aec-x-busy-2026-09-10", "aec-x-rich-2026-09-10"]


def test_net_rank_orders_by_conservative_net_per_capital_hour(monkeypatch):
    monkeypatch.setenv(R.NET_RANK_ENV, "1")
    # a: (0.56 x 1.0 + 0.1 - 0.3 - 0) / 10 = +0.036 /h per $
    a = _row(slug="aec-x-a-2026-09-10", flow_usd_per_min=1.0,
             reward_floor_cleared=True,
             **_econ(reward_expected_usd_h=1.0, matched_pair_usd_h=0.1,
                     adverse_selection_usd_h=0.3))
    # b: big volume but net (0 + 0.5 - 0.6 - 0.05) / 5 = -0.03
    b = _row(slug="aec-x-b-2026-09-10", flow_usd_per_min=9000.0,
             **_econ(matched_pair_usd_h=0.5, adverse_selection_usd_h=0.6,
                     fees_usd_h=0.05, capital_usd=5.0))
    # c: economics unknown -> after every known row, whatever its flow
    c = _row(slug="aec-x-c-2026-09-10", flow_usd_per_min=1e6)
    got = R.rank([b, c, a])
    assert [r["slug"] for r in got] == ["aec-x-a-2026-09-10",
                                        "aec-x-b-2026-09-10",
                                        "aec-x-c-2026-09-10"]
    assert got[0]["net_usd_per_capital_hour"] == pytest.approx(0.036)
    assert got[1]["net_usd_per_capital_hour"] == pytest.approx(-0.03)
    assert got[2]["net_usd_per_capital_hour"] is None


def test_net_rank_reward_counts_only_when_floor_cleared():
    r = _row(**_econ(reward_expected_usd_h=1.0, capital_usd=2.0))
    assert R.net_per_capital_hour(r) == pytest.approx(0.0)
    r["reward_floor_cleared"] = True
    assert R.net_per_capital_hour(r) == pytest.approx(
        R.REWARD_LOWER_FACTOR * 1.0 / 2.0)
    assert R.net_per_capital_hour(r, reward_lower_factor=1.0) == \
        pytest.approx(0.5)


def test_net_rank_keeps_eligibility_gates_and_rejects_unknown_mode():
    bad = _row(slug="aec-x-oob-2026-09-10", in_band_fraction=0.0,
               reward_floor_cleared=True,
               **_econ(reward_expected_usd_h=100.0))
    ok = _row(slug="aec-x-ok-2026-09-10", **_econ())
    assert [r["slug"] for r in R.rank([bad, ok],
                                      by="net_per_capital_hour")] == [
        "aec-x-ok-2026-09-10"]
    with pytest.raises(ValueError):
        R.rank([ok], by="volume")


def test_net_rank_zero_or_missing_capital_is_unknown_not_infinite():
    assert R.net_per_capital_hour(_row(**_econ(capital_usd=0.0))) is None
    assert R.net_per_capital_hour(_row(**_econ(capital_usd=None))) is None


# ------------- DEFAULT-OFF reward-aware single-slot allocation (6 Dec 2026)
def _cand(slug, **kw):
    base = dict(_econ(capital_usd=2.0), slug=slug, q=1, family_pass=True,
                reward_floor_cleared=True, residual_shares=0.0)
    base.update(kw)
    return base


def test_slot_allocator_picks_highest_conservative_net_usd_h():
    # a: 0.28 x 2.0 - 0.3 = +0.26 $/h on $4; b: 0.28 x 1.0 - 0.1 = +0.18 on $1
    a = _cand("a", reward_expected_usd_h=2.0, adverse_selection_usd_h=0.3,
              reward_lower_factor=0.28, capital_usd=4.0)
    b = _cand("b", reward_expected_usd_h=1.0, adverse_selection_usd_h=0.1,
              reward_lower_factor=0.28, capital_usd=1.0)
    got = R.allocate_single_slot([b, a], capital_usd=10, per_market_cap_usd=7.5)
    assert got["decision"] == "ALLOCATE" and got["slug"] == "a"
    assert got["net_usd_h"] == pytest.approx(0.26)
    assert got["net_per_capital_h"] == pytest.approx(0.065)
    assert [r["slug"] for r in got["ranked"]] == ["a", "b"]


def test_slot_allocator_respects_capital_and_per_market_cap():
    big = _cand("big", reward_expected_usd_h=10.0, capital_usd=8.0)
    small = _cand("small", reward_expected_usd_h=1.0, capital_usd=2.0)
    got = R.allocate_single_slot([big, small], capital_usd=50,
                                 per_market_cap_usd=7.5)
    assert got["slug"] == "small"
    got = R.allocate_single_slot([big, small], capital_usd=1.5,
                                 per_market_cap_usd=7.5)
    assert got["decision"] == "NO_SLOT"
    assert "capital" in got["best_blocked"]["blocked_by"]


def test_slot_allocator_requires_family_pass_and_positive_net():
    unproven = _cand("u", reward_expected_usd_h=5.0, family_pass=False)
    negative = _cand("n", reward_expected_usd_h=1.0,
                     adverse_selection_usd_h=1.0)       # 0.56 - 1.0 < 0
    unknown = _cand("x", adverse_selection_usd_h=None)
    got = R.allocate_single_slot([unproven, negative, unknown], 10, 7.5)
    assert got["decision"] == "NO_SLOT" and got["slug"] is None
    reasons = {c["slug"]: c for c in [got["best_blocked"]]}
    assert reasons["u"]["blocked_by"].startswith("family has not passed")


def test_slot_allocator_reward_needs_floor_cleared():
    c = _cand("f", reward_expected_usd_h=1.0, reward_floor_cleared=False)
    got = R.allocate_single_slot([c], 10, 7.5)
    assert got["decision"] == "NO_SLOT"
    c["reward_floor_cleared"] = True
    assert R.allocate_single_slot([c], 10, 7.5)["slug"] == "f"


def test_slot_allocator_open_residual_keeps_the_slot():
    held = _cand("held", adverse_selection_usd_h=5.0, residual_shares=3.0,
                 family_pass=False)
    better = _cand("better", reward_expected_usd_h=9.0)
    got = R.allocate_single_slot([better, held], 10, 7.5)
    assert got["decision"] == "KEEP_RESIDUAL" and got["slug"] == "held"


def test_slot_allocator_incumbent_hysteresis():
    inc = _cand("inc", reward_expected_usd_h=1.0)            # 0.56
    ch = _cand("ch", reward_expected_usd_h=1.1)              # 0.616
    got = R.allocate_single_slot([inc, ch], 10, 7.5, incumbent="inc",
                                 switch_margin_usd_h=0.1)
    assert got["slug"] == "inc" and "incumbent" in got["reason"]
    got = R.allocate_single_slot([inc, ch], 10, 7.5, incumbent="inc",
                                 switch_margin_usd_h=0.01)
    assert got["slug"] == "ch"


def test_slot_recommendation_is_off_by_default_and_keeps_gates(monkeypatch):
    monkeypatch.delenv(R.SLOT_ALLOC_ENV, raising=False)
    ok = _row(**_cand("aec-x-ok-2026-09-10", reward_expected_usd_h=1.0))
    assert R.slot_recommendation([ok], 10, 7.5) is None
    monkeypatch.setenv(R.SLOT_ALLOC_ENV, "1")
    bad = _row(in_band_fraction=0.0,
               **_cand("aec-x-oob-2026-09-10", reward_expected_usd_h=100.0))
    got = R.slot_recommendation([bad, ok], 10, 7.5)
    assert got["slug"] == "aec-x-ok-2026-09-10"
    # flow ranking is untouched by the allocator
    monkeypatch.delenv(R.NET_RANK_ENV, raising=False)
    assert [r["slug"] for r in R.rank([ok])] == ["aec-x-ok-2026-09-10"]
