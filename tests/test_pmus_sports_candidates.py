"""Sports candidate set shared with the full-book recorder."""
import json

import pytest

from src import pmus_sports_candidates as SC


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    SC._last_write.update(t=-1e18, sig=None)
    for k in (SC.WRITE_ENV, SC.READ_ENV, SC.MAX_AGE_ENV, SC.MAX_ENV):
        monkeypatch.delenv(k, raising=False)


def test_off_by_default(tmp_path):
    assert SC.write(["aec-a"]) is False
    assert SC.recorder_targets() is None and SC.protected() == []
    assert SC.recorder_cap(31) == 31


def test_roundtrip_tracked_first_and_bounded(tmp_path, monkeypatch):
    p = tmp_path / "c.json"
    assert SC.write(["aec-a", "aec-b", "aec-a", "bad slug!"], ["aec-z"],
                    path=str(p), now=1000.0)
    doc = json.loads(p.read_text())
    assert doc["candidates"] == ["aec-a", "aec-b"] and doc["tracked"] == ["aec-z"]
    t = SC.recorder_targets(str(p), now=1010.0)
    assert [x["slug"] for x in t] == ["aec-z", "aec-a", "aec-b"]
    assert t[0]["why"] == "sports_tracked" and t[1]["why"] == "sports_candidate"
    assert SC.protected(str(p), now=1010.0) == ["aec-z"]
    assert SC.recorder_cap(2, str(p), now=1010.0) == 3
    monkeypatch.setenv(SC.MAX_ENV, "2")
    assert len(SC.recorder_targets(str(p), now=1010.0)) == 2


def test_stale_or_malformed_falls_back(tmp_path):
    p = tmp_path / "c.json"
    SC.write(["aec-a"], path=str(p), now=1000.0)
    assert SC.recorder_targets(str(p), now=1000.0 + 601) is None
    p.write_text("{not json")
    assert SC.recorder_targets(str(p), now=1000.0) is None


def test_write_throttled_unless_changed(tmp_path):
    p = str(tmp_path / "c.json")
    assert SC.write(["aec-a"], path=p, now=1000.0)
    assert not SC.write(["aec-a"], path=p, now=1005.0)      # same, < gap
    assert SC.write(["aec-a", "aec-b"], path=p, now=1005.0)  # changed
    assert SC.write(["aec-a", "aec-b"], path=p, now=1040.0)  # gap passed


def test_recorder_discovery_uses_fresh_candidate_file(tmp_path, monkeypatch):
    from src import pmus_ws_evidence_recorder as R
    p = tmp_path / "c.json"
    SC.write(["aec-a", "aec-b"], ["aec-z"], path=str(p), force=True)
    monkeypatch.setenv(SC.READ_ENV, str(p))
    monkeypatch.delenv(R.MARKETS_ENV, raising=False)
    got = R.discover_universe()
    assert [t["slug"] for t in got] == ["aec-z", "aec-a", "aec-b"]
    # explicit operator list still wins
    monkeypatch.setenv(R.MARKETS_ENV, "aec-x")
    assert [t["slug"] for t in R.discover_universe()] == ["aec-x"]


def test_sports_select_publishes_candidates(tmp_path, monkeypatch):
    from decimal import Decimal as D
    from tests.test_pmus_sports_two_sided import FakeVenue
    from src import pmus_sports_two_sided as M
    p = tmp_path / "c.json"
    monkeypatch.setenv(SC.WRITE_ENV, str(p))
    monkeypatch.setenv(M.ENABLED_ENV, "YES")
    e = M.Engine(FakeVenue(), M.Book(tmp_path / "s.json"))
    monkeypatch.setattr(e, "slate_targets", lambda: [
        {"slug": "aec-a", "market_meta": {}}, {"slug": "aec-b", "market_meta": {}}])
    monkeypatch.setattr(e, "full", lambda: False)
    try:
        e.select({})
    except Exception:
        pass                       # only the publication is under test
    doc = json.loads(p.read_text())
    assert doc["candidates"] == ["aec-a", "aec-b"]
