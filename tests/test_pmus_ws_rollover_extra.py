"""PMUS_WS_ROLLOVER_EXTRA: additional fixed-period series forced like BTC15m.
Off by default; unset must be byte-for-byte the previous behaviour."""
from datetime import datetime, timezone

from src import pmus_ws_evidence_recorder as R

T = datetime(2026, 12, 6, 2, 7, 30, tzinfo=timezone.utc).timestamp()   # 02:07:30Z


def _base(monkeypatch):
    monkeypatch.setenv(R.ROLLOVER_SLUG_ENV, "cpc-btc-updown-15m-")
    monkeypatch.setenv(R.ROLLOVER_ENV, "900")


def test_unset_is_previous_behaviour(monkeypatch):
    _base(monkeypatch)
    monkeypatch.delenv(R.ROLLOVER_EXTRA_ENV, raising=False)
    assert R.rollover_extra() == []
    assert R.rolling_window_slugs(T) == ["cpc-btc-updown-15m-2026-12-06-0200z",
                                         "cpc-btc-updown-15m-2026-12-06-0215z"]
    assert R.next_window_boundary(T) == datetime(2026, 12, 6, 2, 15, tzinfo=timezone.utc).timestamp()


def test_btc5m_extra_adds_live_and_next_window(monkeypatch):
    _base(monkeypatch)
    monkeypatch.setenv(R.ROLLOVER_EXTRA_ENV, "cpc-btc-updown-5m-:300")
    assert R.rolling_window_slugs(T) == ["cpc-btc-updown-15m-2026-12-06-0200z",
                                         "cpc-btc-updown-15m-2026-12-06-0215z",
                                         "cpc-btc-updown-5m-2026-12-06-0205z",
                                         "cpc-btc-updown-5m-2026-12-06-0210z"]
    # earliest boundary of either series: the 5m window at 02:10
    assert R.next_window_boundary(T) == datetime(2026, 12, 6, 2, 10, tzinfo=timezone.utc).timestamp()


def test_explicit_period_ignores_extra(monkeypatch):
    """Callers that pass period_s get exactly the old single-series answer."""
    _base(monkeypatch)
    monkeypatch.setenv(R.ROLLOVER_EXTRA_ENV, "cpc-btc-updown-5m-:300")
    assert R.rolling_window_slugs(T, period_s=900) == ["cpc-btc-updown-15m-2026-12-06-0200z",
                                                       "cpc-btc-updown-15m-2026-12-06-0215z"]
    assert R.next_window_boundary(T, period_s=900) == datetime(2026, 12, 6, 2, 15, tzinfo=timezone.utc).timestamp()


def test_extra_works_without_main_series(monkeypatch):
    monkeypatch.delenv(R.ROLLOVER_SLUG_ENV, raising=False)
    monkeypatch.delenv(R.ROLLOVER_ENV, raising=False)
    monkeypatch.setenv(R.ROLLOVER_EXTRA_ENV, "cpc-btc-updown-5m-:300")
    assert R.rolling_window_slugs(T) == ["cpc-btc-updown-5m-2026-12-06-0205z",
                                         "cpc-btc-updown-5m-2026-12-06-0210z"]


def test_malformed_entries_add_nothing(monkeypatch):
    _base(monkeypatch)
    for bad in ("cpc-btc-updown-5m-", "cpc-btc-updown-5m-:abc", "cpc-btc-updown-5m-:30",
                "cpc-btc-updown-5m-:310", "CPC BTC:300", "cpc-btc-updown-5m:300",
                "cpc-btc-updown-5m-:-300", "cpc-btc-updown-5m-:100000", ":300", ","):
        monkeypatch.setenv(R.ROLLOVER_EXTRA_ENV, bad)
        assert R.rollover_extra() == [], bad
        assert len(R.rolling_window_slugs(T)) == 2, bad


def test_bounded_and_deduplicated(monkeypatch):
    _base(monkeypatch)
    monkeypatch.setenv(R.ROLLOVER_EXTRA_ENV, ",".join(
        ["cpc-btc-updown-5m-:300"] * 3 + ["a-:300", "b-:300", "c-:300", "d-:300", "e-:300"]))
    x = R.rollover_extra()
    assert len(x) == R.ROLLOVER_EXTRA_MAX
    assert x[0] == ("cpc-btc-updown-5m-", 300.0)
    # a series identical to the main one does not duplicate slugs
    monkeypatch.setenv(R.ROLLOVER_EXTRA_ENV, "cpc-btc-updown-15m-:900")
    assert len(R.rolling_window_slugs(T)) == 2


def test_ladder_rolling_includes_extra_when_enabled(monkeypatch):
    _base(monkeypatch)
    monkeypatch.setenv(R.ROLLOVER_EXTRA_ENV, "cpc-btc-updown-5m-:300")
    monkeypatch.setenv(R.LADDER_MARKETS_ENV, "")
    monkeypatch.setenv(R.LADDER_ROLLING_ENV, "YES")
    got = R.ladder_markets(T)
    assert "cpc-btc-updown-5m-2026-12-06-0205z" in got
    assert "cpc-btc-updown-15m-2026-12-06-0200z" in got
