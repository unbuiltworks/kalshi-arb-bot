"""The publisher's `retired_markets` list is truncated (sorted by slug, last
400), so a market retired TODAY can be missing from it while it is present
in `retired_results_utc_day.results`. A reader must treat both as booked,
or it counts its own settled loss twice (2 Dec 03:36Z: -1.39 added on top of
the ledger's -1.42 for aec-nba-ind-cle-2026-12-01). No network."""
from src import l5_account_risk as AR


def _doc(retired, results):
    return {"account_risk": {"retired_markets": retired,
                             "retired_results_utc_day": results}}


def test_todays_results_count_as_retired():
    doc = _doc(["cpc-btc-updown-5m-x"],
               {"utc_day": "2026-12-02",
                "results": {"aec-nba-ind-cle-2026-12-01": "-1.42000000"}})
    got = AR.retired_markets(doc)
    assert "aec-nba-ind-cle-2026-12-01" in got
    assert "cpc-btc-updown-5m-x" in got


def test_missing_or_unreadable_results_change_nothing():
    for res in (None, {}, {"utc_day": "2026-12-02", "results": None},
                {"utc_day": "2026-12-02", "results": ["x"]}, "junk"):
        assert AR.retired_markets(_doc(["a"], res)) == {"a"}
    assert AR.retired_markets({}) == set()
    assert AR.retired_markets(None) == set()
