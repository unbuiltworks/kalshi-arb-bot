"""Imbalance and match-timing metrics in the L5 windows summary."""
from src.polymarket_l5.export import _path_metrics


def fill(ts, outcome, shares, price=0.5, side="BUY"):
    return {"timestamp": ts, "outcome": outcome, "shares": shares,
            "price": price, "dollars": shares * price, "side": side}


def test_single_fill_has_null_metrics_not_one():
    m = _path_metrics([fill(0, "Up", 10)], end_ts=300)
    assert m["imbalance_ratio_twmean_from_second_fill"] is None
    assert m["imbalance_ratio_peak_two_sided"] is None
    assert m["time_to_full_match_s"] is None


def test_one_sided_only_peak_is_null_twmean_is_one():
    m = _path_metrics([fill(0, "Up", 10), fill(10, "Up", 5)], end_ts=100)
    assert m["imbalance_ratio_peak_two_sided"] is None
    assert m["imbalance_ratio_twmean_from_second_fill"] == 1.0


def test_twmean_weights_by_time_from_second_fill():
    # After fill 2 (t=10): Up10/Down5 -> 1/3 for 40s; after fill 3 (t=50): 10/10 -> 0 for 50s.
    trades = [fill(0, "Up", 10), fill(10, "Down", 5), fill(50, "Down", 5)]
    m = _path_metrics(trades, end_ts=100)
    assert abs(m["imbalance_ratio_twmean_from_second_fill"] - round((1 / 3) * 40 / 90, 6)) < 1e-9
    assert abs(m["imbalance_ratio_peak_two_sided"] - round(1 / 3, 6)) < 1e-9
    assert m["time_to_full_match_s"] == 50


def test_full_match_tracks_first_side_growth():
    # Opposite fill at t=20 matches the original 10, but Up grew to 15 at t=10.
    trades = [fill(0, "Up", 10), fill(10, "Up", 5), fill(20, "Down", 10), fill(40, "Down", 5)]
    m = _path_metrics(trades, end_ts=60)
    assert m["time_to_full_match_s"] == 40


def test_never_fully_matched_is_null():
    m = _path_metrics([fill(0, "Down", 10), fill(5, "Up", 4)], end_ts=None)
    assert m["time_to_full_match_s"] is None
    assert m["imbalance_ratio_peak_two_sided"] == round(6 / 14, 6)
    # end unknown and only one post-second-fill state of zero duration -> plain mean
    assert m["imbalance_ratio_twmean_from_second_fill"] == round(6 / 14, 6)
