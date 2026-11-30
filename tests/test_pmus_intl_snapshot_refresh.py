"""PMUS_INTL_SNAPSHOT_REFRESH: bounded, validated intl book snapshots."""
from src import pmus_sports_xv as XV

T0 = 1.8e9


class Clock:
    t = T0

    def __call__(self):
        return self.t


def _g(get=None):
    ck = Clock()
    g = XV.IntlGuard(lambda p: {}, lambda p: {}, max_age_s=20.0)
    g.intl = XV.IntlBook(clock=ck)
    g.resolved["s"] = "tok"
    g.track(["s"])
    g.snapshot_get = get
    return g, ck


def _bk(tok="tok", bid="0.52", ask="0.54", ts=T0, **kw):
    b = {"asset_id": tok, "timestamp": str(int(ts * 1000)),
         "bids": [{"price": bid, "size": "10"}],
         "asks": [{"price": ask, "size": "10"}]}
    b.update(kw)
    return b


def _ws(g, ck):
    g.intl.ingest(dict(_bk(ts=ck.t), event_type="book"))


def test_quiet_book_is_reconfirmed_by_snapshot():
    g, ck = _g()
    g.snapshot_get = lambda tok: _bk(ts=ck.t)
    _ws(g, ck)
    ck.t += 25                                   # ws silent: book stale
    assert g.verdict("s", {"YES": 0.50}, "0.01")["why"] == "no_fresh_intl"
    assert g.snapshot_once() == 1
    v = g.verdict("s", {"YES": 0.50}, "0.01")
    assert v["ok"] and v["why"] == "intl_confirms"
    assert g.stats["snap_unchanged"] == 1


def test_fresh_book_is_not_polled():
    calls = []
    g, ck = _g(lambda tok: calls.append(tok) or _bk(ts=ck.t))
    _ws(g, ck)
    ck.t += 3
    assert g.snapshot_once() == 0 and not calls


def test_heartbeat_or_cached_price_never_refreshes_age():
    g, ck = _g()
    _ws(g, ck)
    ck.t += 25
    g.intl.ingest("PONG")
    g.intl.ingest({"event_type": "tick_size_change", "asset_id": "tok"})
    assert g.intl.fresh("tok", 20) is None


def test_failures_fail_closed():
    for bad in (lambda tok: (_ for _ in ()).throw(OSError("x")),
                lambda tok: _bk(tok="other", ts=T0 + 25),          # identity
                lambda tok: _bk(ts=T0 + 25, asks=[]),               # one-sided
                lambda tok: _bk(bid="0.60", ask="0.55", ts=T0 + 25),  # crossed
                lambda tok: _bk(bid="0.30", ask="0.50", ts=T0 + 25),  # spread
                lambda tok: _bk(bid="0.51", ask="0.54",
                                ts=T0 - 100),            # CHANGED, old ts
                lambda tok: {k: v for k, v in _bk(ts=T0 + 25).items()
                             if k != "timestamp"},                 # no ts
                lambda tok: _bk(bid="0.82", ask="0.84", ts=T0 + 25)):  # jump
        g, ck = _g(bad)
        _ws(g, ck)
        ck.t += 25
        assert g.snapshot_once() == 0
        assert g.verdict("s", {"YES": 0.5}, "0.01")["ok"] is False


def test_budget_per_cycle_and_min_gap():
    calls = []
    g, ck = _g(lambda tok: calls.append(tok) or _bk(tok=tok, ts=ck.t))
    g.resolved.update({"s%d" % i: "t%d" % i for i in range(10)})
    g.track(["s%d" % i for i in range(10)])
    g.snap_cfg = dict(g.snap_cfg, per_cycle=3, min_gap_s=6.0)
    g.snapshot_once()
    assert len(calls) == 3
    ck.t += 1
    g.snapshot_once()
    assert len(calls) == 6 and len(set(calls)) == 6


def test_moved_book_snapshot_updates_and_guard_judges_it():
    g, ck = _g(lambda tok: _bk(bid="0.45", ask="0.47", ts=ck.t))
    _ws(g, ck)
    ck.t += 25
    assert g.snapshot_once() == 1
    v = g.verdict("s", {"YES": 0.50}, "0.01")
    assert v["ok"] is False and v["why"] == "intl_says_not_cheap"


def test_flag_off_no_thread_no_snapshot():
    g, ck = _g(None)
    assert g.snapshot_once() == 0


def test_changed_snapshot_age_is_its_own_timestamp():
    g, ck = _g()
    _ws(g, ck)
    ck.t += 25
    g.snapshot_get = lambda tok: _bk(bid="0.51", ts=ck.t - 12)  # moved
    assert g.snapshot_once() == 1
    assert abs((ck.t - g.intl.top["tok"]["t"]) - 12) < 1e-6
    ck.t += 9                                         # 21 s: stale again
    assert g.intl.fresh("tok", 20) is None
