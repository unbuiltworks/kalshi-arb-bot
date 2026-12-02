"""Shadow mode of the incremental attestation, the live-mode clearance gate
and the index freshness / rebuilt-base rules.

`L5_INCREMENTAL_ATTESTATION=shadow`: the index is built and kept exactly as
live, the index path evaluates every market at the bound on a THROWAWAY
copy of the store, and the full walk stays the only writer. When the full
walk evaluates the same market, one `L5_INCREMENTAL_ATTEST_SHADOW` line
compares the two.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from decimal import Decimal as D

import pytest

from src import l5_activity_index as AIX
from src import l5_live_execution as LX
from src import l5_venue_cost_attestation as VCA
from tests.test_l5_incremental_attestation import (
    MA, Clock, LogFeed, attested, base_rows, build_index, drive, new_store,
    noise, settle, _pace)  # noqa: F401
from tests.test_l5_venue_cost_attestation import fill

WRITERS = ("save", "attest_retired_market_cost", "attest_retired_round_trip",
           "note_venue_cost_attempt", "confirm_sibling_feed_settlement",
           "note_sibling_feed_confirm_attempt")
TS = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(\+00:00|Z)?")


@pytest.fixture()
def shadow(monkeypatch):
    monkeypatch.setenv(AIX.ENV, AIX.SHADOW_TOKEN)
    monkeypatch.delenv(AIX.CLEARED_ENV, raising=False)


@pytest.fixture()
def lines(monkeypatch):
    got = []
    monkeypatch.setattr(VCA, "_emit", lambda k, d: got.append(
        (k, json.loads(json.dumps(d, default=str)))))
    return got


def _shadow_lines(lines):
    return [d for k, d in lines if k == VCA.SHADOW_LINE]


def _guard_writers(monkeypatch, store):
    """Every store writer raises when called on THIS store object."""
    for name in WRITERS:
        orig = getattr(LX.InventoryStore, name)

        def guarded(self, *a, _orig=orig, _name=name, **k):
            if self is store:
                raise AssertionError("shadow wrote to the store: " + _name)
            return _orig(self, *a, **k)
        monkeypatch.setattr(LX.InventoryStore, name, guarded)


def _corr(s, m):
    return [r for r in s.state.get("cost_basis_corrections") or []
            if r.get("market") == m]


# --------------------------------------------------------------- the switch

class TestSwitch:

    def test_modes(self, monkeypatch):
        monkeypatch.delenv(AIX.ENV, raising=False)
        monkeypatch.delenv(AIX.CLEARED_ENV, raising=False)
        assert AIX.mode() == AIX.OFF and not AIX.maintained()
        monkeypatch.setenv(AIX.ENV, " shadow ")
        assert AIX.mode() == AIX.SHADOW and AIX.maintained()
        assert not AIX.enabled()          # shadow never writes
        for v in ("Shadow", "shadow1", "SHADOW"):
            monkeypatch.setenv(AIX.ENV, v)
            assert AIX.mode() == AIX.OFF

    def test_live_refuses_without_the_cleared_count(self, monkeypatch):
        monkeypatch.setenv(AIX.ENV, AIX.TOKEN)
        for bad in (None, "", "0", "-3", "abc", "1.5"):
            if bad is None:
                monkeypatch.delenv(AIX.CLEARED_ENV, raising=False)
            else:
                monkeypatch.setenv(AIX.CLEARED_ENV, bad)
            assert AIX.mode() == AIX.OFF, bad
            assert not AIX.enabled() and AIX.refused()
        monkeypatch.setenv(AIX.CLEARED_ENV, "25")
        assert AIX.mode() == AIX.LIVE and AIX.enabled()
        assert AIX.shadow_cleared() == 25 and not AIX.refused()

    def test_refused_live_runs_exactly_as_off(self, tmp_path, monkeypatch,
                                              lines):
        monkeypatch.setenv(AIX.ENV, AIX.TOKEN)
        monkeypatch.delenv(AIX.CLEARED_ENV, raising=False)

        def boom(*a, **k):
            raise AssertionError("incremental code ran while refused")
        monkeypatch.setattr(AIX, "ActivityIndex", boom)
        monkeypatch.setattr(AIX, "FeedWalk", boom)
        s = new_store(tmp_path)
        settle(s, MA)
        feed = LogFeed([fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                             t="2026-11-13T16:06:00Z")] + noise(9))
        att = VCA.Attestor()
        drive(att, s, feed, Clock(),
              until=lambda o: o.get("idle") == "NO_CANDIDATES")
        assert attested(s, MA)
        assert _corr(s, MA)[0]["activity_walk"]["by"] == "END_OF_FEED"
        assert not (tmp_path / AIX.FILE_NAME).exists()
        assert att.heartbeat(s)["incremental"] == {
            "mode": AIX.REFUSED, "missing": AIX.CLEARED_ENV}
        assert [k for k, _ in lines] == [VCA.REFUSED_LINE]


# ------------------------------------------------------------ shadow writes

class TestShadowNeverWrites:

    def test_the_index_half_is_computed_with_every_writer_raising(
            self, tmp_path, shadow, monkeypatch, lines):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"), *noise(2))
        settle(s, MA)
        before = json.dumps(s.state, sort_keys=True, default=str)
        disk = (tmp_path / "inv.json").read_text()
        with monkeypatch.context() as mp:
            _guard_writers(mp, s)
            drive(att, s, feed, clock,
                  until=lambda o: "index" in (att._shadow.get(MA) or {}))
            ix = att._shadow[MA]["index"]
            assert ix["outcome"] == "attested"
            assert D(ix["pnl"]) == D("-0.40")
            # the full walk is still reading: nothing written anywhere
            assert isinstance(att.walk, VCA.Walk)
        assert json.dumps(s.state, sort_keys=True, default=str) == before
        assert (tmp_path / "inv.json").read_text() == disk
        assert not _corr(s, MA)
        assert not (s.state.get(VCA.STATE_KEY) or {}).get("markets")
        # the full walk then decides, and is the writer
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MA)
        assert _corr(s, MA)[0]["activity_walk"]["by"] == "END_OF_FEED"
        sh = _shadow_lines(lines)
        assert len(sh) == 1, lines
        line = sh[0]
        assert line["market"] == MA and line["agree"] is True
        assert line["index_outcome"] == line["full_outcome"] == "attested"
        assert D(line["index_pnl"]) == D(line["full_pnl"]) == D("-0.40")
        assert line["live_would_write_differently"] is False
        assert line["index_latency_s"] <= line["full_latency_s"]
        hb = att.heartbeat(s)["incremental"]
        assert hb["mode"] == AIX.SHADOW
        assert hb["shadow"]["compared"] == 1 and hb["shadow"]["agree"] == 1
        assert len(json.dumps(hb)) < 600          # small

    def test_an_index_refusal_spends_no_attempt(self, tmp_path, shadow,
                                                lines):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        feed.push(fill(MA, "UP", "4", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"))
        settle(s, MA, qty="5")
        drive(att, s, feed, clock,
              until=lambda o: "index" in (att._shadow.get(MA) or {}))
        assert att._shadow[MA]["index"]["outcome"] == \
            "refused:%s" % VCA.QTY_REASON
        assert not (s.state.get(VCA.STATE_KEY) or {}).get("markets")
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        # one attempt, the full walk's
        assert s.state[VCA.STATE_KEY]["markets"][MA]["attempts"] == 1
        line = _shadow_lines(lines)[0]
        assert line["agree"] is True
        assert line["full_outcome"] == "refused:%s" % VCA.QTY_REASON


def _record_saves(monkeypatch, sink):
    orig = LX.InventoryStore.save

    def save(self):
        sink.append(TS.sub("T", json.dumps(self.state, sort_keys=True,
                                           default=str)))
        return orig(self)
    monkeypatch.setattr(LX.InventoryStore, "save", save)


def _pair_below_boundary(tmp, *, index):
    s = new_store(tmp)
    feed = LogFeed(base_rows())
    att, clock = VCA.Attestor(), Clock()
    if index:
        build_index(att, s, feed, clock)
    feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                   t="2026-11-13T16:06:00Z"))
    feed.rows.insert(20, fill(MA, "UP", "3", "0.40", "T-P1", "V-P1",
                              t="2026-11-13T16:05:00Z"))
    feed.rows.insert(21, fill(MA, "DOWN", "3", "0.40", "T-P2", "V-P2",
                              t="2026-11-13T16:05:00Z"))
    settle(s, MA, qty="5")
    drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
    return s, att


def _corrected_in_place(tmp, *, index):
    s = new_store(tmp)
    rows = base_rows()
    rows.insert(15, fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                         t="2026-11-13T16:06:00Z"))
    feed = LogFeed(rows)
    att, clock = VCA.Attestor(), Clock()
    if index:
        build_index(att, s, feed, clock)
    i = next(i for i, r in enumerate(feed.rows)
             if r.get("trade", {}).get("id") == "T-A")
    feed.rows[i] = fill(MA, "UP", "5", "0.30", "T-A", "V-A",
                        t="2026-11-13T16:06:00Z")
    settle(s, MA)
    drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
    return s, att


def _head_only(tmp, *, index):
    s = new_store(tmp)
    feed = LogFeed(base_rows())
    att, clock = VCA.Attestor(), Clock()
    if index:
        build_index(att, s, feed, clock)
    feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                   t="2026-11-13T16:06:00Z"), *noise(2))
    settle(s, MA)
    drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
    return s, att


SCENARIOS = {"pair_below_boundary": _pair_below_boundary,
             "corrected_in_place": _corrected_in_place,
             "head_only": _head_only}


class TestShadowWritesWhatOffWrites:

    @pytest.mark.parametrize("name", sorted(SCENARIOS))
    def test_every_store_save_is_identical_to_off(self, tmp_path,
                                                  monkeypatch, name):
        """The same scenario, switch off and shadow (shadow first builds
        and verifies its index on idle ticks, which write no store state):
        the sequence of saved store states is the same, timestamps aside."""
        run = SCENARIOS[name]
        off, sh = [], []
        a, b = tmp_path / "off", tmp_path / "shadow"
        a.mkdir()
        b.mkdir()
        with monkeypatch.context() as mp:
            mp.delenv(AIX.ENV, raising=False)
            _record_saves(mp, off)
            s_off, _ = run(a, index=False)
        with monkeypatch.context() as mp:
            mp.setenv(AIX.ENV, AIX.SHADOW_TOKEN)
            _record_saves(mp, sh)
            s_sh, _ = run(b, index=True)
        assert off and [x.replace(str(b), str(a)) for x in sh] == off
        assert s_off.state["retired_markets"][MA]["settlement_pnl"] == \
            s_sh.state["retired_markets"][MA]["settlement_pnl"]


# ------------------------------------------------- shadow on the two defects

class TestShadowComparisons:

    def test_pair_inserted_below_boundary_disagrees(self, tmp_path, shadow,
                                                    lines):
        s, att = _pair_below_boundary(tmp_path, index=True)
        line = _shadow_lines(lines)[0]
        assert line["agree"] is False
        assert line["index_outcome"] == line["full_outcome"] == "attested"
        assert D(line["index_pnl"]) != D(line["full_pnl"])
        assert line["live_would_write_differently"] is True
        # the store holds the FULL walk's figure only
        assert D(s.state["retired_markets"][MA]["settlement_pnl"]) == \
            D(line["full_pnl"])
        assert _corr(s, MA)[0]["activity_walk"]["by"] == "END_OF_FEED"
        # the full walk's eof verified the index and latched it: logged
        ev = [d for k, d in lines if k == VCA.INDEX_EVENT_LINE]
        assert ev and ev[-1]["latched"] is True
        assert ev[-1]["anomaly"]["reason"] == "ROW_INSERTED_BELOW_BOUNDARY"
        hb = att.heartbeat(s)["incremental"]
        assert hb["anomaly"] == "ROW_INSERTED_BELOW_BOUNDARY"
        assert hb["shadow"]["disagree"] == 1 and hb["shadow"]["unsafe"] == 1

    def test_trade_corrected_in_place_disagrees(self, tmp_path, shadow,
                                                lines):
        s, att = _corrected_in_place(tmp_path, index=True)
        line = _shadow_lines(lines)[0]
        assert line["agree"] is False
        assert D(line["index_pnl"]) == D("-0.40")     # the stale price
        assert D(line["full_pnl"]) == D("-1.50")      # the venue's word
        assert D(s.state["retired_markets"][MA]["settlement_pnl"]) == \
            D("-1.50")
        ev = [d for k, d in lines if k == VCA.INDEX_EVENT_LINE]
        assert ev and ev[-1]["anomaly"]["reason"] == \
            "ROW_CHANGED_BELOW_BOUNDARY"

    def test_head_only_agrees(self, tmp_path, shadow, lines):
        s, att = _head_only(tmp_path, index=True)
        sh = _shadow_lines(lines)
        assert len(sh) == 1 and sh[0]["agree"] is True
        assert not [d for k, d in lines if k == VCA.INDEX_EVENT_LINE]
        assert att._idx.usable()

    def test_no_comparison_while_the_index_is_unusable(self, tmp_path,
                                                       shadow, lines):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"))
        settle(s, MA)
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MA)
        assert not _shadow_lines(lines)
        assert att.shadow_counts["full_without_index"] == 1


# ------------------------------------------------ live-mode contributing fix

class TestFreshnessAndRebase:

    def _idx(self, tmp_path):
        idx = AIX.ActivityIndex(str(tmp_path / "i.json"))
        w = AIX.FeedWalk("full", epoch=1, head=[],
                         started_at=dt.datetime.now(dt.timezone.utc))
        for r in noise(8):
            w.add(r)
        w.ended = "eof"
        assert idx.install_base(w)
        return idx

    def test_usable_needs_a_recent_verification(self, tmp_path):
        idx = self._idx(tmp_path)
        now = dt.datetime.now(dt.timezone.utc)
        idx.data["verified"] = 1
        idx.data["last_verified_at"] = now.isoformat()
        assert idx.usable()
        idx.data["last_verified_at"] = (
            now - dt.timedelta(seconds=2 * AIX.REBASE_S - 30)).isoformat()
        assert idx.usable()
        idx.data["last_verified_at"] = (
            now - dt.timedelta(seconds=2 * AIX.REBASE_S + 30)).isoformat()
        assert not idx.usable()
        idx.data["last_verified_at"] = None
        assert not idx.usable()
        idx.data["last_verified_at"] = "garbage"
        assert not idx.usable()

    def test_a_rebuilt_base_starts_unverified(self, tmp_path):
        idx = self._idx(tmp_path)
        idx.data["verified"] = 7
        idx.data["last_verified_at"] = \
            dt.datetime.now(dt.timezone.utc).isoformat()
        assert idx.usable()
        w = AIX.FeedWalk("full", epoch=9, head=[],
                         started_at=dt.datetime.now(dt.timezone.utc))
        for r in noise(8):
            w.add(r)
        w.ended = "eof"
        assert idx.install_base(w)
        assert idx.data["verified"] == 0
        assert idx.data["last_verified_at"] is None
        assert not idx.usable()

    def test_live_with_a_stale_verification_uses_the_full_walk(
            self, tmp_path, monkeypatch):
        monkeypatch.setenv(AIX.ENV, AIX.TOKEN)
        monkeypatch.setenv(AIX.CLEARED_ENV, "1")
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        att._idx.data["last_verified_at"] = (
            dt.datetime.now(dt.timezone.utc)
            - dt.timedelta(seconds=2 * AIX.REBASE_S + 60)).isoformat()
        assert not att._idx.usable()
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"))
        settle(s, MA)
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MA)
        assert _corr(s, MA)[0]["activity_walk"]["by"] == "END_OF_FEED"
        # and that full walk was a fresh verification
        assert att._idx.usable()
