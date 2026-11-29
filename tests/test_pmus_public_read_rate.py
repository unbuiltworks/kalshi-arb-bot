"""PMUS_TWO_SIDED_PUBLIC_RPS_MAX (default 0 = off): keyless gateway reads of
the last 60 s are metered and selection pauses while they are above the
value. Tracked markets are never touched. Offline only."""
import time

from src import pmus_sports_two_sided as M


class GW:
    def http_get_json(self, path):
        return {}


def venue():
    v = M.Venue.__new__(M.Venue)
    v.gw, v.ws = GW(), None
    return v


def test_off_by_default_nothing_is_metered_or_reported():
    assert M.PUBLIC_RPS_MAX == 0
    v = venue()
    for _ in range(5):
        v.gget("/v1/markets/a/bbo")
    rep = v.gateway_report()
    assert rep["sent"] == 5 and "recent_rps" not in rep
    assert "recent" not in v.__dict__["_gw_stats"]
    assert v.public_recent_rps() is None


def test_recent_rate_and_routes_are_reported_when_set(monkeypatch):
    monkeypatch.setattr(M, "PUBLIC_RPS_MAX", 8.0)
    v = venue()
    v.gget("/v1/markets/a/bbo")
    v.__dict__["_gw_stats"]["t0"] -= 100          # running for 100 s
    for i in range(119):
        v.gget("/v1/markets/m%d/bbo" % i if i % 2 else "/v1/markets/x/book")
    rep = v.gateway_report()
    assert rep["recent_rps"] == 2.0 and rep["rps_max"] == 8.0
    assert sum(rep["recent_by_route"].values()) == 120
    assert len(rep["recent_by_route"]) == 2
    # reads older than the window drop out
    st = v.__dict__["_gw_stats"]
    st["recent"].clear()
    st["recent"].extend((time.monotonic() - 61, "old") for _ in range(50))
    assert v.public_recent_rps() == 0.0


class Book:
    def total_unmatched(self):
        return 0


def _engine(monkeypatch, rps):
    monkeypatch.setenv(M.ENABLED_ENV, "YES")
    e = M.Engine.__new__(M.Engine)
    e.b = Book()
    calls = []

    class V:
        def public_recent_rps(self):
            return rps
    e.v = V()
    e.full = lambda: False
    e.slate_targets = lambda: calls.append(1) or (_ for _ in ()).throw(
        RuntimeError("stop here"))
    return e, calls


def test_selection_pauses_only_while_the_rate_is_above_the_cap(
        monkeypatch, capsys):
    monkeypatch.setattr(M, "PUBLIC_RPS_MAX", 8.0)
    e, calls = _engine(monkeypatch, 8.5)
    e.select({})
    e.select({})
    assert calls == [] and e.v.__dict__["_pub_paused"] == 2
    out = capsys.readouterr().out
    assert out.count("select_paused_public_read_rate") == 1   # once a minute
    e2, calls2 = _engine(monkeypatch, 8.0)
    e2.select({})
    assert calls2 == [1]                           # at the cap: not paused


def test_selection_is_untouched_when_off(monkeypatch):
    e, calls = _engine(monkeypatch, 99.0)
    e.select({})
    assert calls == [1]
