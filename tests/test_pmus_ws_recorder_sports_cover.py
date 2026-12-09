"""Bounded Sports cover set for the recorder (PMUS_WS_SPORTS_*,
PMUS_WS_LADDER_SPORTS, PMUS_WS_BOOK_LOG_MARKETS_PER_DOC).

Pins: everything unset is the previous behaviour; the set is exact and
bounded; moneylines only by default; BTC keeps its ladder, its seats and its
shadow-policy feed; the shadow evaluator never sees a Sports book.
"""
from __future__ import annotations

import json
import urllib.parse

import pytest

from src import pmus_ws_evidence_recorder as R


def _live_ev(slug, markets, declared=None):
    ev = {"slug": slug, "live": True,
          "markets": [{"slug": m} for m in markets]}
    if declared is not None:
        ev["marketCounts"] = {"numMarkets": declared}
    return ev


LIVE = [
    _live_ev("nba-lac-dal-2026-12-09",
             ["aec-nba-lac-dal-2026-12-09", "atc-nba-lac-dal-2026-12-09-pts"]),
    _live_ev("nba-bos-nyk-2026-12-09", ["aec-nba-bos-nyk-2026-12-09"]),
    _live_ev("nhl-tor-mtl-2026-12-09", ["aec-nhl-tor-mtl-2026-12-09"]),
    _live_ev("atp-aaa-bbb-2026-12-09", ["aec-atp-aaa-bbb-2026-12-09"]),
    _live_ev("nhl-noprog-2026-12-09", ["aec-nhl-noprog-2026-12-09"]),
]
NOT_ELIGIBLE = {"aec-nhl-noprog-2026-12-09"}


def _gateway(calls):
    def get(path):
        calls.append(path)
        if path.startswith("/v1/events?live=true"):
            return {"events": LIVE}
        if path.startswith("/v1/incentives?"):
            syms = [urllib.parse.unquote(x.split("=", 1)[1])
                    for x in path.split("?", 1)[1].split("&")]
            return {"programs": [
                {"marketSlug": s, "timePeriods": [
                    {"programType": "liquidityProgram", "status": "active"}]}
                for s in syms if s not in NOT_ELIGIBLE]}
        raise AssertionError("unexpected GET %s" % path)
    return get


ENVS = ("PMUS_WS_SPORTS_LEAGUES", "PMUS_WS_SPORTS_MAX", "PMUS_WS_SPORTS_PROPS",
        "PMUS_WS_LADDER_SPORTS", "PMUS_WS_BOOK_LOG_MARKETS_PER_DOC",
        "PMUS_WS_LADDER_MARKETS", "PMUS_WS_LADDER_ROLLING",
        "PMUS_WS_ADDON_LEAGUES", "PMUS_WS_BOOK_LOG",
        "PMUS_WS_BOOK_LOG_MARKETS", "L5_SHADOW_POLICY_EVAL")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for e in ENVS:
        monkeypatch.delenv(e, raising=False)
    monkeypatch.setattr(R.time, "sleep", lambda s: None)
    R.SPORTS_CACHE.update({"t": None, "rows": [], "diag": {}, "detail": {}})
    R.SPORTS_CACHE.pop("key", None)
    R.ADDON_CACHE.update({"t": None, "rows": [], "diag": {}, "detail": {}})
    R._BOOK_LOG_SEEN.clear()
    R._LADDER_LOG_SEEN.clear()
    yield
    R.SPORTS_CACHE.update({"t": None, "rows": [], "diag": {}, "detail": {}})


def _fill(monkeypatch, leagues="nba,nhl", **env):
    monkeypatch.setenv("PMUS_WS_SPORTS_LEAGUES", leagues)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    calls = []
    rows, diag = R.cached_sports_targets(now=1000.0, get_json=_gateway(calls))
    return rows, diag, calls


# -- default unchanged -------------------------------------------------------

def test_off_by_default():
    assert R.sports_leagues() == []
    assert R.cached_sports_targets() == ([], {})
    assert R.sports_cover_slugs() == []
    assert R.ladder_sports() is False
    base = [{"slug": "x"}]
    assert R._with_addon(base) is base
    assert R.book_log_markets_per_doc() == 8


def test_ladder_selection_unchanged_when_sports_ladder_off(monkeypatch):
    monkeypatch.setenv("PMUS_WS_LADDER_MARKETS", "cpc-btc-a,cpc-btc-b")
    _fill(monkeypatch)                     # cover set exists, ladder flag off
    assert R.ladder_markets() == frozenset({"cpc-btc-a", "cpc-btc-b"})


def test_addon_targets_default_keeps_props():
    rows, _ = R.addon_targets(_gateway([]), ["nba"], 0.0, sleep=lambda s: 0)
    assert "atc-nba-lac-dal-2026-12-09-pts" in [r["slug"] for r in rows]


# -- the cover set ------------------------------------------------------------

def test_cover_set_is_exact_moneylines_reward_eligible_league_ordered(
        monkeypatch):
    rows, diag, calls = _fill(monkeypatch)
    assert [r["slug"] for r in rows] == [
        "aec-nba-bos-nyk-2026-12-09", "aec-nba-lac-dal-2026-12-09",
        "aec-nhl-tor-mtl-2026-12-09"]
    assert all(r["why"] == "sports_cover" for r in rows)
    assert diag["sports_targets"] == 3
    assert not any(k.startswith("addon_") for k in diag)
    # the prop never reached the incentive read
    inc = [c for c in calls if c.startswith("/v1/incentives")]
    assert inc and not any("atc-nba" in c for c in inc)


def test_cover_set_is_bounded(monkeypatch):
    rows, diag, _ = _fill(monkeypatch, PMUS_WS_SPORTS_MAX="2")
    assert len(rows) == 2 and diag["sports_capped"] == 1
    assert len(R.sports_cover_slugs()) == 2


@pytest.mark.parametrize("raw,want", [("0", 12), ("-3", 12), ("x", 12),
                                      ("500", 32), ("7", 7), ("", 12)])
def test_max_parsing_is_bounded(monkeypatch, raw, want):
    monkeypatch.setenv("PMUS_WS_SPORTS_MAX", raw)
    assert R.sports_max() == want


def test_props_only_when_asked(monkeypatch):
    rows, _, _ = _fill(monkeypatch, leagues="nba", PMUS_WS_SPORTS_PROPS="1")
    assert "atc-nba-lac-dal-2026-12-09-pts" in [r["slug"] for r in rows]


def test_cache_means_no_get_inside_refresh(monkeypatch):
    _fill(monkeypatch)
    calls = []
    R.cached_sports_targets(now=1100.0, get_json=_gateway(calls))
    assert calls == []


def test_gateway_failure_degrades(monkeypatch):
    monkeypatch.setenv("PMUS_WS_SPORTS_LEAGUES", "nba")

    def boom(path):
        raise OSError("down")
    rows, diag = R.cached_sports_targets(now=1.0, get_json=boom)
    assert rows == [] and diag["sports_error"]


def test_cover_rides_next_to_series_and_addon(monkeypatch):
    monkeypatch.setenv("PMUS_WS_SPORTS_LEAGUES", "nhl")
    monkeypatch.setenv("PMUS_WS_ADDON_LEAGUES", "atp")
    from src import pmus_sports_collector as col
    monkeypatch.setattr(col, "http_get_json", _gateway([]))
    out = R._with_addon([{"slug": "cpc-btc-updown-5m-x"}])
    assert [r["slug"] for r in out] == [
        "cpc-btc-updown-5m-x", "aec-nhl-tor-mtl-2026-12-09",
        "aec-atp-aaa-bbb-2026-12-09"]
    assert R.DISCOVERY_DIAG["sports_targets"] == 1
    assert R.DISCOVERY_DIAG["addon_targets"] == 1


# -- ladders ------------------------------------------------------------------

def test_sports_ladder_adds_exactly_the_cover_set(monkeypatch):
    monkeypatch.setenv("PMUS_WS_LADDER_MARKETS", "cpc-btc-a")
    _fill(monkeypatch, PMUS_WS_LADDER_SPORTS="YES", PMUS_WS_SPORTS_MAX="2")
    got = R.ladder_markets()
    assert got == frozenset({"cpc-btc-a", "aec-nba-bos-nyk-2026-12-09",
                             "aec-nba-lac-dal-2026-12-09"})
    assert R.ladder_markets(sports=False) == frozenset({"cpc-btc-a"})


def _book(slug):
    return {"markets": [{"slug": slug, "kind": "book",
                         "bids": [{"px": "0.40", "qty": "10"}],
                         "asks": [{"px": "0.42", "qty": "12"}],
                         "best_bid": "0.40", "best_ask": "0.42"}]}


def test_sports_ladder_retained_and_emitted_btc_unaffected(monkeypatch,
                                                           capsys):
    monkeypatch.setenv("PMUS_WS_LADDER_MARKETS", "cpc-btc-a")
    _fill(monkeypatch, PMUS_WS_LADDER_SPORTS="YES")
    st: dict = {}
    for i in range(3):
        R.apply_events(st, _book("cpc-btc-a"), 100.0 + i)
        R.apply_events(st, _book("aec-nhl-tor-mtl-2026-12-09"), 100.5 + i)
        R.apply_events(st, _book("aec-atp-aaa-bbb-2026-12-09"), 100.7 + i)
    assert len(st["cpc-btc-a"]["ladder_history"]) == 3
    assert len(st["aec-nhl-tor-mtl-2026-12-09"]["ladder_history"]) == 3
    assert "ladder_history" not in st["aec-atp-aaa-bbb-2026-12-09"]
    capsys.readouterr()
    doc = R.emit_new_ladders(st, now=104.0)
    assert set(doc["markets"]) == {"cpc-btc-a", "aec-nhl-tor-mtl-2026-12-09"}
    for line in capsys.readouterr().out.splitlines():
        assert line.startswith("PMUS_LADDER_ROWS ")
        json.loads(line.split(" ", 1)[1])


def test_shadow_policy_never_sees_a_sports_book(monkeypatch):
    seen = []

    class FakeSPL:
        def observe_book(self, slug, h):
            seen.append(slug)
    monkeypatch.setattr(R, "shadow_policy_log", lambda: FakeSPL())
    monkeypatch.setenv("PMUS_WS_LADDER_MARKETS", "cpc-btc-a")
    _fill(monkeypatch, PMUS_WS_LADDER_SPORTS="YES")
    st: dict = {}
    R.apply_events(st, _book("cpc-btc-a"), 1.0)
    R.apply_events(st, _book("aec-nba-lac-dal-2026-12-09"), 1.1)
    assert seen == ["cpc-btc-a"]


# -- book log -----------------------------------------------------------------

def test_book_log_per_doc_bounded(monkeypatch):
    for raw, want in (("2", 2), ("0", 8), ("x", 8), ("50", 8), ("1", 1)):
        monkeypatch.setenv("PMUS_WS_BOOK_LOG_MARKETS_PER_DOC", raw)
        assert R.book_log_markets_per_doc() == want


def test_book_log_split_is_lossless(monkeypatch, capsys):
    monkeypatch.setenv("PMUS_WS_BOOK_LOG", "400")
    monkeypatch.setenv("PMUS_WS_BOOK_LOG_MARKETS", "btc-updown,aec-nba-")
    monkeypatch.setenv("PMUS_WS_BOOK_LOG_MARKETS_PER_DOC", "2")
    st: dict = {}
    slugs = ["cpc-btc-updown-5m-x", "aec-nba-a", "aec-nba-b", "aec-atp-z"]
    for i in range(4):
        for s in slugs:
            R.apply_events(st, _book(s), 10.0 + i + slugs.index(s) / 10)
    capsys.readouterr()
    R.emit_new_books(st, now=15.0)
    lines = capsys.readouterr().out.splitlines()
    docs = [json.loads(x.split(" ", 1)[1]) for x in lines
            if x.startswith("PMUS_BOOK_ROWS ")]
    assert all(len(d["markets"]) <= 2 for d in docs)
    got = {}
    for d in docs:
        got.update(d["markets"])
    assert set(got) == {"cpc-btc-updown-5m-x", "aec-nba-a", "aec-nba-b"}
    assert all(len(v) == 4 for v in got.values())
