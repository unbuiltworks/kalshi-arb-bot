"""Proposed BTC hourly/daily coverage (analysis/l5/crypto_combo/
RECORDER_COVERAGE_PLAN.md, section 5) preserves every existing subscription.

Proposed variables (NOT applied):
  PMUS_WS_ADDON_SERIES=btc-strike-hourly,btc-range-hourly,btc-strike-daily,btc-range-daily
  PMUS_WS_SERIES_NEAR_MONEY=btc-strike-hourly:6,btc-range-hourly:6,btc-strike-daily:6,btc-range-daily:6
PMUS_WS_SERIES and PMUS_WS_MAX_MARKETS (160) unchanged.
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import time

from src import pmus_priority_queue as pq
from src import pmus_ws_evidence_recorder as R

PROPOSED = {
    "PMUS_WS_ADDON_SERIES":
        "btc-strike-hourly,btc-range-hourly,btc-strike-daily,btc-range-daily",
    "PMUS_WS_SERIES_NEAR_MONEY":
        "btc-strike-hourly:6,btc-range-hourly:6,btc-strike-daily:6,"
        "btc-range-daily:6",
}
SERIES = PROPOSED["PMUS_WS_ADDON_SERIES"].split(",")
CAP = 160
NOW = dt.datetime(2026, 12, 9, 14, 32, tzinfo=dt.timezone.utc)


def _event(name, start, n=104):
    # a ladder of n markets with mids sweeping 0.01..0.99
    ms = []
    for i in range(n):
        mid = 0.01 + 0.98 * i / (n - 1)
        ms.append({"slug": f"{name}-{start[11:13]}-{i:03d}",
                   "bestBidQuote": {"value": f"{max(0.0, mid - 0.01):.2f}"},
                   "bestAskQuote": {"value": f"{min(1.0, mid + 0.01):.2f}"}})
    return {"slug": f"{name}-ev-{start}", "closed": False,
            "startTime": start, "markets": ms}


def _patch(mp, sports_calls):
    sids = {name: str(i) for i, name in enumerate(SERIES)}
    events = {name: [_event(name, "2026-12-09T14:00:00Z"),
                     _event(name, "2026-12-09T15:00:00Z")] for name in SERIES}

    def fake_get(path):
        off = int(path.split("offset=")[1].split("&")[0]) if "offset=" in path else 0
        if path.startswith("/v1/series"):
            return {"series": [{"id": v, "slug": k} for k, v in sids.items()]
                    if off == 0 else []}
        if path.startswith("/v1/events?series_id="):
            sid = path.split("series_id=")[1].split("&")[0]
            name = [k for k, v in sids.items() if v == sid][0]
            return {"events": events[name] if off == 0 else []}
        sports_calls.append(path)
        return {}

    from src import pmus_sports_collector as col
    mp.setattr(col, "http_get_json", fake_get)

    class _DT(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW
    mp.setattr(dt, "datetime", _DT)


EXISTING = [{"slug": f"sports-{i:03d}", "why": "league", "league": "nba",
             "prop": False} for i in range(78)] + \
           [{"slug": f"cpc-btc-updown-15m-{i}", "why": "series"} for i in range(4)]


def _discover(mp, env):
    for k in ("PMUS_WS_ADDON_SERIES", "PMUS_WS_SERIES_NEAR_MONEY"):
        mp.delenv(k, raising=False)
    for k, v in env.items():
        mp.setenv(k, v)
    mp.setattr(R, "_discover_universe_base", lambda: [dict(t) for t in EXISTING])
    return R.discover_universe()


def test_unset_is_identical_to_today(monkeypatch):
    calls: list = []
    _patch(monkeypatch, calls)
    assert _discover(monkeypatch, {}) == EXISTING


def test_proposed_config_appends_bounded_near_money_set(monkeypatch):
    calls: list = []
    _patch(monkeypatch, calls)
    got = _discover(monkeypatch, PROPOSED)
    assert got[:len(EXISTING)] == EXISTING           # order and content kept
    added = got[len(EXISTING):]
    # 4 series x 1 live event x 6 (the next event joins only inside
    # SERIES_LEAD_S of its start: worst case 4 x 2 x 6 = 48)
    assert len(added) == 24
    assert len(EXISTING) + 48 <= CAP
    assert all(r["why"].startswith("addon_series:") for r in added)
    assert len(got) <= CAP


def test_every_existing_subscription_kept_under_cap(monkeypatch):
    calls: list = []
    _patch(monkeypatch, calls)
    before_t = _discover(monkeypatch, {})
    after_t = _discover(monkeypatch, PROPOSED)
    now = time.time()
    state = {t["slug"]: {"trades": [{"t": now - 60 * i, "p": 0.5, "q": 1}
                                    for i in range(5)]} for t in EXISTING}
    for st in (state, {}):
        a = pq.plan(before_t, st, CAP, 0, now=now)["subscribe"]
        b = pq.plan(after_t, st, CAP, 0, now=now)["subscribe"]
        assert len(a) == len(EXISTING)
        assert set(a) <= set(b)                       # nothing displaced
        assert len(b) == len(after_t)
    r_a = R.subscription_plan(before_t, state, CAP, 0)["subscribe"]
    r_b = R.subscription_plan(after_t, state, CAP, 0)["subscribe"]
    assert set(r_a) <= set(r_b)


def test_headroom_precondition_documented(monkeypatch):
    """Above the cap the planner rotates and the add-on DOES compete for
    seats: the config is safe only while existing + 48 <= cap."""
    big = [{"slug": f"s{i}"} for i in range(CAP)]
    add = [{"slug": f"k{i}"} for i in range(48)]
    now = time.time()
    a = pq.plan(big, {}, CAP, 0, now=now)["subscribe"]
    b = pq.plan(big + add, {}, CAP, 0, now=now)["subscribe"]
    assert not set(a) <= set(b)


# ------------------------------------------------- offline evaluation script
def test_evaluate_recorded_books_on_synthetic_tape(tmp_path):
    import importlib.util
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "analysis/l5/crypto_combo/evaluate_recorded_books.py"
    spec = importlib.util.spec_from_file_location("erb", p)
    erb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(erb)
    desc = ("in the last minute before 12:00PM ET, 60 BRTI prices are collected. The "
            "official and final value is the simple average of these prices, rounded "
            "to the nearest 2 decimal places.")

    def mkt(slug, k):
        return {"slug": slug, "description": desc, "feeCoefficient": 0.11,
                "orderPriceMinTickSize": 0.01,
                "assetPriceTerms": {"marketType": "ASSET_PRICE_MARKET_TYPE_ABOVE_BELOW",
                                    "indexSymbol": "BRTI", "asset": {"symbol": "btc"},
                                    "windowEnd": "2026-12-09T17:00:00Z",
                                    "strike": {"value": str(k)}}}
    (tmp_path / "markets.json").write_text(json.dumps([mkt("k1", 100), mkt("k2", 110)]))
    raw = tmp_path / "raw"
    raw.mkdir()
    rows = [
        # YES k1 (>=100) ask .30, NO k2 (<110) via YES k2 bid .80 -> NO ask .20
        {"kind": "ws", "t": "2026-12-09T14:00:00Z",
         "msg": {"marketData": {"marketSlug": "k1", "bids": [{"px": "0.25", "qty": "50"}],
                                "offers": [{"px": "0.30", "qty": "50"}]}}},
        {"kind": "ws", "t": "2026-12-09T14:00:30Z",
         "msg": {"marketData": {"marketSlug": "k2", "bids": [{"px": "0.80", "qty": "50"}],
                                "offers": [{"px": "0.85", "qty": "50"}]}}},
        {"kind": "status", "t": "2026-12-09T14:00:40Z"},
        "not json",
    ]
    with gzip.open(raw / "pmus_ws_20261209_14.jsonl.gz", "wt") as fh:
        for r in rows:
            fh.write((r if isinstance(r, str) else json.dumps(r)) + "\n")
    cs = erb.load_contracts(tmp_path / "markets.json")
    assert set(cs) == {"k1", "k2"}
    ev = erb.book_events(erb.tape_rows(tmp_path), set(cs))
    assert [s for _, s, _ in ev] == ["k1", "k2"]
    res = erb.evaluate(cs, ev, every_s=30)
    assert res["book_msgs"] == {"k1": 1, "k2": 1}
    assert res["labels"]["maker"] == "COUNTERFACTUAL"
    g = res["groups"][0]
    assert g["n_contracts"] == 2 and g["samples"] == 2
    assert g["samples_all_books"] == 1
    # YES k1 + NO k2 covers every state; .30 + .20 + taker fees < 1
    assert g["taker_positive"] == 1 and g["taker_best_net"] > 0
    # maker at bids: YES k1 .25 + NO k2 (1 - .85) = .40
    assert abs(g["maker_min_cover_cost"] - 0.40) < 1e-9
    out = tmp_path / "o.json"
    assert erb.main(["--root", str(tmp_path), "--markets",
                     str(tmp_path / "markets.json"), "--out", str(out)]) == 0
    assert json.loads(out.read_text())["groups"]
