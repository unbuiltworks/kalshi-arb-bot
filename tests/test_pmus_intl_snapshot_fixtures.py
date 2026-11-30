"""PMUS_INTL_SNAPSHOT_REFRESH against REAL CLOB /book responses
(tests/fixtures/clob_book_20261130.json, fetched with curl 2026-11-30).

The /book `timestamp` is the book's LAST-CHANGE time: quiet table-tennis
books read hours old, so it can never be the only freshness test. An
UNCHANGED book (best bid and ask equal to what we hold) is verified at the
fetch time; a CHANGED book needs a recent exchange timestamp."""
import json
import os

from src import pmus_sports_xv as XV

FX = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures",
                                 "clob_book_20261130.json")))["books"]
BY = {b["market"]: b for b in FX}
PLACEHOLDER = [m for m in BY if m.startswith("setkamecz-")] + \
    ["setkameua-dukhove-eduard-2026-11-30"]
QUIET = ["setkameua-mykh-hryhor-2026-11-30",
         "setkameua-salivon-maslovs-2026-11-30",
         "cfb-ndkst-nmx-2026-12-04-spread-home-6pt5",
         "idn2-pk-psm-2026-11-30-psm"]
ACTIVE = ["cs2-mouzn-skr2-2026-11-30", "setkameua-salivon-hryhor-2026-11-30"]


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def _top(b):
    r = b["response"]
    return (max(float(x["price"]) for x in r["bids"]),
            min(float(x["price"]) for x in r["asks"]))


def _guard(b, held=True, shift=0.0):
    """A guard holding (held=True) the same top the snapshot shows, fed by
    the ws 30 s before the fetch (so the ws copy alone is stale)."""
    ck = Clock(b["observed_ts"] - 30.0)
    g = XV.IntlGuard(lambda p: {}, lambda p: {}, max_age_s=20.0)
    g.intl = XV.IntlBook(clock=ck)
    g.resolved[b["market"]] = b["token"]
    g.track([b["market"]])
    if held:
        bb, ba = _top(b)
        g.intl.ingest({"event_type": "book", "asset_id": b["token"],
                       "bids": [{"price": str(round(bb + shift, 4)),
                                 "size": "5"}],
                       "asks": [{"price": str(round(ba + shift, 4)),
                                 "size": "5"}]})
    ck.t = b["observed_ts"]
    g.snapshot_get = lambda tok: json.loads(json.dumps(b["response"]))
    return g, ck


def _reason(b, **kw):
    g, _ = _guard(b, **kw)
    return g.snapshot_check(b["token"], b["response"], b["observed_ts"])[1]


def test_fixture_shape_is_production():
    for b in FX:
        assert b["headers"]["cf-cache-status"] == ["dynamic"]
        assert not b["headers"]["age"]
        assert set(b["response"]) >= {"asset_id", "timestamp", "bids",
                                      "asks", "hash"}
    # quiet setkamecz books: last change hours before the fetch
    for m in PLACEHOLDER[:3]:
        assert BY[m]["observed_ts"] - \
            float(BY[m]["response"]["timestamp"]) / 1000 > 10000


def test_quiet_valid_unchanged_book_is_verified_at_fetch_time():
    for m in QUIET:
        b = BY[m]
        g, ck = _guard(b)
        assert float(b["observed_ts"]) - \
            float(b["response"]["timestamp"]) / 1000 > 15   # old exchange ts
        assert g.intl.fresh(b["token"], 20) is None          # ws copy stale
        assert g.snapshot_once() == 1, m
        top = g.intl.top[b["token"]]
        assert top["t"] == b["observed_ts"] and top["src"] == "snapshot"
        assert top["exchange_ts"] == float(b["response"]["timestamp"]) / 1000
        assert g.intl.fresh(b["token"], 20) is not None
        assert g.stats["snap_unchanged"] == 1
        ck.t += 21                                           # 20 s rule
        assert g.intl.fresh(b["token"], 20) is None


def test_placeholder_books_are_refused():
    for m in PLACEHOLDER:
        g, _ = _guard(BY[m])
        assert g.snapshot_once() == 0
        assert g.stats["snap_reject_placeholder"] == 1, m
        assert g.intl.fresh(BY[m]["token"], 20) is None


def test_changed_quiet_book_is_never_dated_by_fetch_time():
    for m in QUIET:
        assert _reason(BY[m], shift=0.01) == "changed_stale_ts"
        assert _reason(BY[m], held=False) == "changed_stale_ts"


def test_active_book_changed_is_accepted_by_its_exchange_ts():
    for m in ACTIVE:
        b = BY[m]
        assert b["observed_ts"] - float(b["response"]["timestamp"]) / 1000 \
            < 15
        g, _ = _guard(b, held=False)
        assert g.snapshot_once() == 1
        top = g.intl.top[b["token"]]
        assert top["t"] == float(b["response"]["timestamp"]) / 1000
        assert g.stats["snap_changed"] == 1


def test_wrong_asset_crossed_conflict_are_refused():
    b = BY[QUIET[0]]
    bad = dict(b, response=dict(b["response"], asset_id=BY[QUIET[1]]
                                ["token"]))
    assert _reason(bad) == "wrong_asset"
    r = json.loads(json.dumps(b["response"]))
    r["bids"].append({"price": "0.99", "size": "1"})
    assert _reason(dict(b, response=r), held=False) == "crossed"
    assert _reason(b, shift=0.20) == "conflict"
    r = dict(b["response"], asks=[])
    assert _reason(dict(b, response=r), held=False) == "one_sided"


def test_reject_counts_and_rate_limited_log():
    logs = []
    b = BY[PLACEHOLDER[0]]
    g, ck = _guard(b)
    g.log = lambda kind, **kw: logs.append((kind, kw))
    for _ in range(5):
        ck.t += 7
        g.snapshot_once()
    assert g.stats["snap_reject_placeholder"] == 5
    rej = [kw for k, kw in logs if k == "INTL_SNAPSHOT_REJECT"]
    assert len(rej) == 1 and rej[0]["reason"] == "placeholder"
    assert rej[0]["slug"] == b["market"] and rej[0]["token"] == b["token"]
    assert "snap_reject_placeholder" in g.status()


def test_cached_response_is_refused():
    assert XV.snapshot_cached({"Age": "3"})
    assert XV.snapshot_cached({"CF-Cache-Status": "HIT"})
    assert XV.snapshot_cached({"cf-cache-status": "STALE"})
    assert not XV.snapshot_cached({"cf-cache-status": "DYNAMIC"})
    assert not XV.snapshot_cached({})
    b = BY[QUIET[0]]
    g, _ = _guard(b)

    def cached(tok):
        raise XV.SnapshotCached(tok)
    g.snapshot_get = cached
    assert g.snapshot_once() == 0
    assert g.stats["snap_reject_cached"] == 1
    assert g.intl.fresh(b["token"], 20) is None


def test_priority_resting_then_want_then_age_budget_unchanged():
    calls = []
    ck = Clock(1.8e9)
    g = XV.IntlGuard(lambda p: {}, lambda p: {}, max_age_s=20.0)
    g.intl = XV.IntlBook(clock=ck)
    slugs = ["s%d" % i for i in range(8)]
    g.resolved.update({s: "t" + s for s in slugs})
    g.track(slugs)
    g.snapshot_get = lambda tok: calls.append(tok) or {}
    g.snap_priority = lambda: (["s6"], ["s3", "s6"])
    g.snapshot_once()
    assert calls[:2] == ["ts6", "ts3"] and len(calls) == 3
    g.snap_priority = lambda: 1 / 0                 # errors: age order
    ck.t += 7
    calls.clear()
    g.snapshot_once()
    assert len(calls) == 3
