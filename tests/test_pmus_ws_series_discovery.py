"""PMUS_WS_SERIES: rolling a recurring crypto series through WS discovery.

A recurring 15-minute series creates every window hours ahead and expires each
on a hard clock, so PMUS_WS_MARKETS cannot express "the one trading now": each
window is its own market, the list dies within fifteen minutes, and because
explicit discovery returns EARLY it takes the sports slate down with it while
it lives.

These tests pin the three properties that matter: the sports default is
untouched, the universe follows the wall clock, and nothing about the
recorder's read-only outbound contract changes.
"""
from __future__ import annotations

import datetime as dt

from src import pmus_ws_evidence_recorder as R

NOW = dt.datetime(2026, 9, 23, 14, 32, tzinfo=dt.timezone.utc)


def _ev(hhmm, closed=False):
    h, m = int(hhmm[:2]), int(hhmm[2:])
    return {"slug": "btc-updown-15m-%s" % hhmm, "closed": closed,
            "startTime": "2026-09-23T%02d:%02d:00Z" % (h, m),
            "markets": [{"slug": "cpc-btc-updown-15m-%s" % hhmm}]}


def _patch(monkeypatch, events, now=NOW):
    series = [{"id": "375", "slug": "btc-updown-15m"}]

    def fake_get(path):
        off = int(path.split("offset=")[1]) if "offset=" in path else 0
        if path.startswith("/v1/series"):
            return {"series": series if off == 0 else []}
        if path.startswith("/v1/events"):
            return {"events": events if off == 0 else []}
        return {}

    from src import pmus_sports_collector as col
    monkeypatch.setattr(col, "http_get_json", fake_get)

    class _DT(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(dt, "datetime", _DT)


def test_sports_discovery_is_the_default_and_is_untouched(monkeypatch):
    monkeypatch.delenv(R.SERIES_ENV, raising=False)
    monkeypatch.delenv(R.MARKETS_ENV, raising=False)
    called = {}

    def fake(*a, **k):
        called["sports"] = True
        return {}
    from src import pmus_sports_collector as col
    monkeypatch.setattr(col, "http_get_json", fake)
    R.discover_universe()
    assert called.get("sports") is True


def test_the_series_universe_is_the_window_trading_now(monkeypatch):
    monkeypatch.setenv(R.SERIES_ENV, "btc-updown-15m")
    _patch(monkeypatch, [_ev("1415", closed=True), _ev("1430"), _ev("1445")])
    got = [r["slug"] for r in R.discover_universe()]
    assert got == ["cpc-btc-updown-15m-1430"]


def test_a_closed_window_is_never_subscribed(monkeypatch):
    monkeypatch.setenv(R.SERIES_ENV, "btc-updown-15m")
    _patch(monkeypatch, [_ev("1400", closed=True), _ev("1415", closed=True),
                         _ev("1430")])
    assert [r["slug"] for r in R.discover_universe()] == [
        "cpc-btc-updown-15m-1430"]


def test_the_next_window_joins_inside_the_lead(monkeypatch):
    """At 14:44:30 the 14:45 window is about to open and must already be
    subscribed, or its first seconds are lost at rollover."""
    late = dt.datetime(2026, 9, 23, 14, 44, 30, tzinfo=dt.timezone.utc)
    monkeypatch.setenv(R.SERIES_ENV, "btc-updown-15m")
    _patch(monkeypatch, [_ev("1430"), _ev("1445")], now=late)
    assert [r["slug"] for r in R.discover_universe()] == [
        "cpc-btc-updown-15m-1430", "cpc-btc-updown-15m-1445"]


def test_rows_carry_their_provenance(monkeypatch):
    monkeypatch.setenv(R.SERIES_ENV, "btc-updown-15m")
    _patch(monkeypatch, [_ev("1430")])
    row = R.discover_universe()[0]
    assert row["why"] == "series:btc-updown-15m"
    assert row["market_meta"]["series"] == "btc-updown-15m"


def test_an_unknown_series_yields_nothing_not_the_sports_slate(monkeypatch):
    monkeypatch.setenv(R.SERIES_ENV, "no-such-series")
    _patch(monkeypatch, [_ev("1430")])
    assert R.discover_universe() == []


def test_explicit_markets_still_win(monkeypatch):
    monkeypatch.setenv(R.MARKETS_ENV, "aec-one,aec-two")
    monkeypatch.setenv(R.SERIES_ENV, "btc-updown-15m")
    assert [r["slug"] for r in R.discover_universe()] == ["aec-one", "aec-two"]


def test_the_read_only_outbound_contract_is_unchanged():
    """This change subscribes to different markets. It must not make the
    recorder capable of sending anything new."""
    assert R.OUTBOUND_FRAME_KEYS == frozenset(
        {"subscribe", "unsubscribe", "heartbeat"})
    for frame in R.subscribe_frames(["cpc-btc-updown-15m-1430"]):
        assert set(frame) <= R.OUTBOUND_FRAME_KEYS
        R.guard_outbound(frame)


def test_both_market_data_and_the_trade_tape_are_subscribed():
    types = {f["subscribe"]["subscription_type"]
             for f in R.subscribe_frames(["cpc-btc-updown-15m-1430"])}
    assert types == {R.SUB_MARKET_DATA, R.SUB_TRADE}


# ---------------- PMUS_WS_ADDON_LEAGUES: narrow sports add-on ----------------

def test_series_events_are_queried_open_only(monkeypatch):
    """The venue lists a series' events oldest first; without closed=false
    the 40-page cap never reached today's window (live: universe 0)."""
    monkeypatch.setenv(R.SERIES_ENV, "btc-updown-15m")
    monkeypatch.delenv(R.ADDON_LEAGUES_ENV, raising=False)
    paths = []
    _patch(monkeypatch, [_ev("1430")])
    from src import pmus_sports_collector as col
    inner = col.http_get_json

    def spy(path):
        paths.append(path)
        return inner(path)
    monkeypatch.setattr(col, "http_get_json", spy)
    R.discover_universe()
    assert any("series_id=375&closed=false" in p for p in paths)


def _live_ev(slug, markets, declared=None, live=True):
    return {"slug": slug, "live": live, "ended": False,
            "marketCounts": {"numMarkets": declared or len(markets)},
            "markets": [{"slug": s} for s in markets]}


LIVE = [
    _live_ev("atp-aaa-bbb-2026-12-05", ["aec-atp-aaa-bbb-2026-12-05"]),
    _live_ev("setkameua-ccc-ddd-2026-12-05",
             ["aec-setkameua-ccc-ddd-2026-12-05"], declared=4),
    _live_ev("cbb-eee-fff-2026-12-05", ["aec-cbb-eee-fff-2026-12-05"],
             declared=80),
]
TT_FULL = ["aec-setkameua-ccc-ddd-2026-12-05",
           "astatc-setkameua-ccc-ddd-2026-12-05-s1",
           "tsc-setkameua-ccc-ddd-2026-12-05-t",
           "astatc-setkameua-ccc-ddd-2026-12-05-noprog"]
ELIGIBLE = {"aec-atp-aaa-bbb-2026-12-05", "aec-setkameua-ccc-ddd-2026-12-05",
            "astatc-setkameua-ccc-ddd-2026-12-05-s1",
            "tsc-setkameua-ccc-ddd-2026-12-05-t",
            "aec-cbb-eee-fff-2026-12-05"}


def _gateway(calls):
    import urllib.parse

    def get(path):
        calls.append(path)
        if path.startswith("/v1/events?live=true"):
            return {"events": LIVE}
        if path.startswith("/v1/events/slug/setkameua-ccc-ddd"):
            return {"event": {"markets": [{"slug": s} for s in TT_FULL]}}
        if path.startswith("/v1/incentives?"):
            syms = [urllib.parse.unquote(x.split("=", 1)[1])
                    for x in path.split("?", 1)[1].split("&")]
            return {"programs": [
                {"marketSlug": s, "timePeriods": [
                    {"programType": "liquidityProgram", "status": "active"}]}
                for s in syms if s in ELIGIBLE]}
        raise AssertionError("unexpected GET %s" % path)
    return get


def test_addon_is_off_by_default_and_discovery_unchanged(monkeypatch):
    monkeypatch.delenv(R.ADDON_LEAGUES_ENV, raising=False)
    assert R.addon_leagues() == []
    assert R.cached_addon_targets() == ([], {})
    base = [{"slug": "x"}]
    assert R._with_addon(base) is base


def test_addon_targets_named_leagues_reward_eligible_only():
    calls, sleeps = [], []
    rows, diag = R.addon_targets(_gateway(calls), ["atp", "setkameua"],
                                 1000.0, sleep=sleeps.append)
    got = [r["slug"] for r in rows]
    # moneylines first, the un-programmed TT prop dropped, CBB never asked for
    assert got == ["aec-atp-aaa-bbb-2026-12-05",
                   "aec-setkameua-ccc-ddd-2026-12-05",
                   "astatc-setkameua-ccc-ddd-2026-12-05-s1",
                   "tsc-setkameua-ccc-ddd-2026-12-05-t"]
    assert all(r["market_meta"].get("reward_eligible") for r in rows)
    assert not any("cbb" in c for c in calls[1:])
    # detail fetched ONLY for the event whose live row under-embeds
    assert [c for c in calls if c.startswith("/v1/events/slug/")] == [
        "/v1/events/slug/setkameua-ccc-ddd-2026-12-05"]
    assert diag["addon_live_events"] == 2
    assert diag["addon_candidates"] == 5
    assert diag["addon_reward_eligible"] == 4
    # paced: every GET after the first waits, <= 2 GET/s
    assert len(sleeps) == len(calls) - 1 and set(sleeps) == {0.5}


def test_addon_cap_keeps_moneylines_first():
    rows, diag = R.addon_targets(_gateway([]), ["atp", "setkameua"], 0.0,
                                 cap=2, sleep=lambda s: None)
    assert [r["slug"] for r in rows] == ["aec-atp-aaa-bbb-2026-12-05",
                                         "aec-setkameua-ccc-ddd-2026-12-05"]
    assert diag["addon_capped"] == 2


def test_addon_detail_is_cached_between_refreshes():
    cache, calls = {}, []
    R.addon_targets(_gateway(calls), ["setkameua"], 0.0,
                    sleep=lambda s: None, detail_cache=cache)
    calls.clear()
    _, diag = R.addon_targets(_gateway(calls), ["setkameua"], 60.0,
                              sleep=lambda s: None, detail_cache=cache)
    assert not any(c.startswith("/v1/events/slug/") for c in calls)
    assert diag["addon_detail_cached"] == 1


def test_addon_gateway_failure_degrades_never_raises():
    def boom(path):
        raise OSError("gateway down")
    rows, diag = R.addon_targets(boom, ["atp"], 0.0, sleep=lambda s: None)
    assert rows == [] and diag["addon_error"]


def test_addon_rides_next_to_the_series(monkeypatch):
    monkeypatch.setenv(R.SERIES_ENV, "btc-updown-15m")
    monkeypatch.setenv(R.ADDON_LEAGUES_ENV, "atp")
    _patch(monkeypatch, [_ev("1430")])
    from src import pmus_sports_collector as col
    series_get = col.http_get_json
    gw = _gateway([])

    def both(path):
        if path.startswith(("/v1/series", "/v1/events?series_id")):
            return series_get(path)
        return gw(path)
    monkeypatch.setattr(col, "http_get_json", both)
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    R.ADDON_CACHE.update({"t": None, "rows": [], "diag": {}, "detail": {}})
    got = [r["slug"] for r in R.discover_universe()]
    assert got == ["cpc-btc-updown-15m-1430", "aec-atp-aaa-bbb-2026-12-05"]
    assert R.DISCOVERY_DIAG["addon_targets"] == 1


def test_addon_without_series_replaces_the_full_slate(monkeypatch):
    monkeypatch.delenv(R.SERIES_ENV, raising=False)
    monkeypatch.delenv(R.MARKETS_ENV, raising=False)
    monkeypatch.setenv(R.ADDON_LEAGUES_ENV, "setkameua")
    calls = []
    from src import pmus_sports_collector as col
    monkeypatch.setattr(col, "http_get_json", _gateway(calls))
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    R.ADDON_CACHE.update({"t": None, "rows": [], "diag": {}, "detail": {}})
    got = [r["slug"] for r in R.discover_universe()]
    assert got[0] == "aec-setkameua-ccc-ddd-2026-12-05" and len(got) == 3
    # no league listing, no /v1/markets enumeration: the full slate never ran
    assert not any(c.startswith(("/v2/", "/v1/markets")) for c in calls)
    # refresh cache: a second discovery inside the window issues no GET
    calls.clear()
    R.discover_universe()
    assert calls == []


def test_explicit_markets_still_win_over_the_addon(monkeypatch):
    monkeypatch.setenv(R.MARKETS_ENV, "aec-one")
    monkeypatch.setenv(R.ADDON_LEAGUES_ENV, "atp")
    assert [r["slug"] for r in R.discover_universe()] == ["aec-one"]
