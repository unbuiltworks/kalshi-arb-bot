"""Default-off retention alarm/dir sizes, near-money series filter and the
additive PMUS_WS_ADDON_SERIES (deploy/RECORDER_RETENTION_PLAN.md).

Pinned: every knob unset leaves discovery and the retention row exactly as
before; PMUS_WS_ADDON_SERIES APPENDS to sports discovery instead of replacing
it (unlike PMUS_WS_SERIES); the near-money rule matches
src/pmus_crypto_combo.near_money on dev/l5-crypto-combo-scan (6609f3c2).
"""
from __future__ import annotations

import datetime as dt

from src import pmus_ws_evidence_recorder as R

NOW = dt.datetime(2026, 12, 9, 14, 32, tzinfo=dt.timezone.utc)
KNOBS = (R.SERIES_ENV, R.MARKETS_ENV, R.ADDON_SERIES_ENV,
         R.SERIES_NEAR_MONEY_ENV, R.ADDON_LEAGUES_ENV, R.SPORTS_LEAGUES_ENV,
         R.FREE_ALARM_ENV, R.DIR_SIZES_ENV)


def _clean(mp):
    for k in KNOBS:
        mp.delenv(k, raising=False)


def _m(slug, bid=None, ask=None):
    d = {"slug": slug}
    if bid is not None:
        d["bestBidQuote"] = {"value": str(bid)}
    if ask is not None:
        d["bestAskQuote"] = {"value": str(ask)}
    return d


HOURLY = [_m("k100", 0.97, 0.99), _m("k101", 0.60, 0.64), _m("k102", 0.45, 0.53),
          _m("k103", 0.20, 0.30), _m("k104", 0.01, 0.03), _m("k105")]


def _patch(mp, by_series, sports_calls=None):
    sids = {name: str(i) for i, name in enumerate(by_series)}

    def fake_get(path):
        off = int(path.split("offset=")[1]) if "offset=" in path else 0
        if path.startswith("/v1/series"):
            return {"series": [{"id": v, "slug": k} for k, v in sids.items()]
                    if off == 0 else []}
        if path.startswith("/v1/events?series_id="):
            sid = path.split("series_id=")[1].split("&")[0]
            name = [k for k, v in sids.items() if v == sid][0]
            return {"events": [{"slug": name + "-ev", "closed": False,
                                "startTime": "2026-12-09T14:00:00Z",
                                "markets": by_series[name]}]
                    if off == 0 else []}
        if sports_calls is not None:
            sports_calls.append(path)
        return {}

    from src import pmus_sports_collector as col
    mp.setattr(col, "http_get_json", fake_get)

    class _DT(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    mp.setattr(dt, "datetime", _DT)


# ---------------------------------------------------------------- near money
def test_near_money_picks_mids_closest_to_half():
    assert R.near_money(HOURLY, 2) == ["k102", "k101"]
    assert R.near_money(HOURLY, 0) == []
    assert R.near_money(HOURLY, 99) == ["k102", "k101", "k103", "k100",
                                        "k104"]   # k105 no quotes; .48 tie by slug


def test_near_money_one_sided_quote_and_tie_break():
    ms = [_m("b", bid=0.0), _m("a", ask=1.0), _m("c", 0.4, 0.6)]
    # bid-only 0 -> mid 0.5; ask-only 1 -> mid 0.5; ties break by slug
    assert R.near_money(ms, 3) == ["a", "b", "c"]


def test_near_money_parse():
    import os
    os.environ[R.SERIES_NEAR_MONEY_ENV] = "a:6, b-c:2,bad,x:y,:3,neg:-1"
    try:
        assert R.series_near_money() == {"a": 6, "b-c": 2}
    finally:
        del os.environ[R.SERIES_NEAR_MONEY_ENV]


def test_series_unfiltered_without_the_knob(monkeypatch):
    _clean(monkeypatch)
    _patch(monkeypatch, {"btc-strike-hourly": HOURLY})
    assert R.series_slugs("btc-strike-hourly") == [m["slug"] for m in HOURLY]


def test_series_filtered_only_for_listed_series(monkeypatch):
    _clean(monkeypatch)
    monkeypatch.setenv(R.SERIES_NEAR_MONEY_ENV, "btc-strike-hourly:2")
    other = [_m("u1", 0.9, 0.95), _m("u2")]
    _patch(monkeypatch, {"btc-strike-hourly": HOURLY, "btc-updown-15m": other})
    # payload order is kept, only membership changes
    assert R.series_slugs("btc-strike-hourly") == ["k101", "k102"]
    assert R.series_slugs("btc-updown-15m") == ["u1", "u2"]


# ------------------------------------------------------------- addon series
def test_addon_series_unset_is_identity(monkeypatch):
    _clean(monkeypatch)
    base = [{"slug": "x"}]
    assert R._with_addon_series(base) is base


def test_addon_series_appends_to_full_slate_and_keeps_sports(monkeypatch):
    _clean(monkeypatch)
    monkeypatch.setenv(R.ADDON_SERIES_ENV, "btc-strike-hourly")
    monkeypatch.setenv(R.SERIES_NEAR_MONEY_ENV, "btc-strike-hourly:2")
    calls: list = []
    _patch(monkeypatch, {"btc-strike-hourly": HOURLY}, sports_calls=calls)
    sports = [{"slug": "mlb-a", "why": "league"}, {"slug": "k101"}]
    monkeypatch.setattr(R, "_discover_universe_base", lambda: list(sports))
    got = R.discover_universe()
    assert [r["slug"] for r in got] == ["mlb-a", "k101", "k102"]
    assert got[0] is not None and got[0]["why"] == "league"
    assert got[2]["why"] == "addon_series:btc-strike-hourly"
    assert R.DISCOVERY_DIAG["addon_series_markets"] == 1


def test_addon_series_does_not_disable_league_discovery(monkeypatch):
    """PMUS_WS_SERIES replaces league discovery; PMUS_WS_ADDON_SERIES must not."""
    _clean(monkeypatch)
    monkeypatch.setenv(R.ADDON_SERIES_ENV, "btc-strike-hourly")
    calls: list = []
    _patch(monkeypatch, {"btc-strike-hourly": HOURLY}, sports_calls=calls)
    R.discover_universe()
    assert any(p.startswith("/v2/leagues") for p in calls)


def test_series_env_still_replaces_league_discovery(monkeypatch):
    """The documented hazard the plan designs around (unchanged behaviour)."""
    _clean(monkeypatch)
    monkeypatch.setenv(R.SERIES_ENV, "btc-strike-hourly")
    calls: list = []
    _patch(monkeypatch, {"btc-strike-hourly": HOURLY}, sports_calls=calls)
    R.discover_universe()
    assert not any(p.startswith("/v2/leagues") for p in calls)


# --------------------------------------------------------- alarm, dir sizes
def test_free_alarm_off_by_default(monkeypatch):
    _clean(monkeypatch)
    assert R.volume_free_alarm({"free": 1, "used": 2, "total": 3}) is None


def test_free_alarm_fires_below_threshold(monkeypatch):
    _clean(monkeypatch)
    monkeypatch.setenv(R.FREE_ALARM_ENV, "1000")
    assert R.volume_free_alarm({"free": 1000}) is None
    assert R.volume_free_alarm(None) is None
    a = R.volume_free_alarm({"free": 999, "used": 5, "total": 2000})
    assert a["kind"] == "volume_low_free" and a["alarm_below_bytes"] == 1000
    monkeypatch.setenv(R.FREE_ALARM_ENV, "junk")
    assert R.volume_free_alarm({"free": 1}) is None


def test_dir_sizes_reads_and_deletes_nothing(tmp_path, monkeypatch):
    _clean(monkeypatch)
    assert not R.dir_sizes_enabled()
    (tmp_path / "raw").mkdir()
    (tmp_path / "raw" / "a.jsonl").write_bytes(b"x" * 10)
    (tmp_path / "md" / "sub").mkdir(parents=True)
    (tmp_path / "md" / "sub" / "p.gz").write_bytes(b"y" * 7)
    (tmp_path / "heartbeat.json").write_bytes(b"{}")
    before = sorted(p.name for p in tmp_path.rglob("*"))
    got = R.dir_sizes(tmp_path)
    assert got == {"raw": 10, "md": 7, "heartbeat.json": 2}
    assert sorted(p.name for p in tmp_path.rglob("*")) == before
    assert R.dir_sizes(tmp_path, max_files=1).get("_truncated") is True
    monkeypatch.setenv(R.DIR_SIZES_ENV, "1")
    assert R.dir_sizes_enabled()


# ------------------------------------------- cleanup: dry-run and scope
def _tree(root):
    """A volume layout with closed raw parts plus essential records."""
    raw = root / "raw"
    raw.mkdir(parents=True)
    for h in ("00", "01", "02"):
        (raw / f"pmus_ws_20261208_{h}.jsonl").write_bytes(b"x" * 1000)
    (raw / "pmus_ws_20261207_23.jsonl.gz").write_bytes(b"z" * 1000)
    essential = {
        "l5_shadow_decisions.jsonl": b"d", "l5_shadow_policy.jsonl": b"p",
        "fills.jsonl": b"f", "settlements.jsonl": b"s",
        "campaigns/btc5m-campaign-20261204-1505z/evidence.jsonl": b"c",
        "md/pmus_md_0001.jsonl.gz": b"m",
        "raw/settlement_audit.jsonl": b"a",   # in raw/, but not a tape part
    }
    for rel, data in essential.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return essential


def _snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes()
            for p in root.rglob("*") if p.is_file()}


def _no_margins(mp):
    for k in ("PMUS_WS_RAW_SWEEP_TO_PCT", "PMUS_WS_RAW_MIN_FREE_BYTES",
              R.RAW_SWEEP_DRY_RUN_ENV):
        mp.delenv(k, raising=False)


def test_sweep_dry_run_deletes_nothing_and_reports_plan(tmp_path, monkeypatch):
    _no_margins(monkeypatch)
    monkeypatch.setenv(R.RAW_SWEEP_DRY_RUN_ENV, "1")
    _tree(tmp_path)
    before = _snapshot(tmp_path)
    out = R.sweep_raw_tapes(tmp_path, max_bytes=1500, now=NOW)
    assert _snapshot(tmp_path) == before
    assert out["dry_run"] is True and out["deleted"] == []
    assert out["freed_bytes"] == 0
    assert out["would_delete"] == ["pmus_ws_20261207_23.jsonl.gz",
                                   "pmus_ws_20261208_00.jsonl",
                                   "pmus_ws_20261208_01.jsonl"]
    assert out["would_free_bytes"] == 3000 and out["kept_bytes"] == 4000


def test_sweep_dry_run_min_free_floor(tmp_path, monkeypatch):
    _no_margins(monkeypatch)
    monkeypatch.setenv("PMUS_WS_RAW_MIN_FREE_BYTES", "2500")
    _tree(tmp_path)
    before = _snapshot(tmp_path)
    out = R.sweep_raw_tapes(tmp_path, max_bytes=0, now=NOW,
                            usage={"free": 1000, "used": 1, "total": 2},
                            dry_run=True)
    assert _snapshot(tmp_path) == before
    assert len(out["would_delete"]) == 2


def test_dry_run_off_by_default(monkeypatch):
    _no_margins(monkeypatch)
    assert R.raw_sweep_dry_run() is False
    monkeypatch.setenv(R.RAW_SWEEP_DRY_RUN_ENV, "yes")
    assert R.raw_sweep_dry_run() is False     # only "1" arms it


def test_real_sweep_never_touches_essential_records(tmp_path, monkeypatch):
    _no_margins(monkeypatch)
    monkeypatch.setenv("PMUS_WS_RAW_MIN_FREE_BYTES", str(10 ** 15))
    essential = _tree(tmp_path)
    cur = R.daily_path(tmp_path, NOW)          # the part being written now
    cur.write_bytes(b"now")
    out = R.sweep_raw_tapes(tmp_path, max_bytes=1, now=NOW,
                            usage={"free": 0, "used": 1, "total": 1})
    assert len(out["deleted"]) == 4            # every closed tape part
    assert cur.exists()
    for rel, data in essential.items():
        assert (tmp_path / rel).read_bytes() == data, rel
