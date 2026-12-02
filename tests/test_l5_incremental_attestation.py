"""Incremental venue-cost attestation from a durable activity index.

Offline: a fake newest-first feed with a STABLE cursor (the position of the
last row served, counted from the oldest row), a real InventoryStore in a
temp dir, and the real settlement path. `L5_INCREMENTAL_ATTESTATION` is set
per test; off is the default and is tested to change nothing.
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_activity_index as AIX
from src import l5_live_execution as LX
from src import l5_venue_cost_attestation as VCA
from tests.test_l5_venue_cost_attestation import Feed, fill, retire

MA = "cpc-btc-updown-5m-2026-11-13-1605z"
MB = "cpc-btc-updown-5m-2026-11-13-1610z"
MC = "cpc-btc-updown-5m-2026-11-13-1615z"


@pytest.fixture(autouse=True)
def _pace(monkeypatch):
    monkeypatch.setattr(VCA, "RETRY_S", 0.0)
    monkeypatch.setattr(VCA, "SETTLE_AGE_S", 0.0)


@pytest.fixture()
def on(monkeypatch):
    monkeypatch.setenv(AIX.ENV, AIX.TOKEN)
    monkeypatch.setenv(AIX.CLEARED_ENV, "1")


class LogFeed:
    """Newest first, `size` rows a page. The cursor is the bottom position
    of the last row served, so rows added at the head never shift a read
    that is already under way (and rows can be put anywhere by a test)."""

    def __init__(self, rows, *, size=4):
        self.rows = list(rows)            # newest first
        self.size = size
        self.reads = []

    def push(self, *rows):                # newest first, at the head
        self.rows[0:0] = list(rows)

    def _get(self, path):
        self.reads.append(path)
        assert path.startswith("/v1/portfolio/activities"), path
        n = len(self.rows)
        start = 0
        if "cursor=" in path:
            c = int(path.split("cursor=")[1])
            start = n - c
        page = self.rows[start:start + self.size]
        last_pos = n - 1 - (start + len(page) - 1)
        body = {"activities": [json.loads(json.dumps(r)) for r in page]}
        if not page or last_pos <= 0:
            body["eof"] = True
        else:
            body["nextCursor"] = str(last_pos)
        return body


def noise(n, *, start=0):
    """Non-trading rows, each with its own id."""
    return [{"type": "activity_type_account_deposit",
             "accountBalanceChange": {
                 "time": "2026-11-13T10:%02d:00Z" % ((start + i) % 60),
                 "amount": "1", "id": "N-%d" % (start + i)}}
            for i in range(n)]


def new_store(tmp_path, name="inv.json"):
    s = LX.InventoryStore(str(tmp_path / name))
    for k in ("realized_attributed", "realized_unattributed",
              "realized_today"):
        s.state.setdefault(k, "0")
    return s


class Clock:
    def __init__(self):
        self.now = 1_000.0

    def tick(self):
        self.now += VCA.STEP_INTERVAL_S + 1
        return self.now


def drive(att, store, feed, clock, *, steps=400, until=None):
    outs = []
    for _ in range(steps):
        out = att.step(store, feed, clock.tick())
        outs.append(out)
        if until is not None and until(out):
            break
    return outs


def build_index(att, store, feed, clock):
    """No candidates: the idle pass reads the base, then verifies it."""
    drive(att, store, feed, clock, until=lambda o: att._idx is not None
          and att._idx.usable())
    assert att._idx is not None and att._idx.usable(), att._idx.summary()


def settle(store, market, qty="5", t="2026-11-13T16:20:00+00:00"):
    return retire(store, market, up=qty, yes="0", t=t)


def attested(store, market):
    return store.state["retired_markets"][market].get(
        "pnl_provenance") == "VENUE_ATTESTED_COST"


def base_rows():
    rows = noise(30)
    rows.insert(7, fill(MC, "UP", "3", "0.20", "T-C", "V-C",
                        t="2026-11-13T09:00:00Z"))
    return rows


# --------------------------------------------------------------- the flag

class TestFlagOff:

    def test_off_is_the_default_and_touches_nothing(self, tmp_path,
                                                    monkeypatch):
        monkeypatch.delenv(AIX.ENV, raising=False)

        def boom(*a, **k):
            raise AssertionError("incremental code ran with the flag off")
        monkeypatch.setattr(AIX, "ActivityIndex", boom)
        monkeypatch.setattr(AIX, "FeedWalk", boom)
        s = new_store(tmp_path)
        settle(s, MA)
        feed = LogFeed([fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                             t="2026-11-13T16:06:00Z")] + noise(9))
        att = VCA.Attestor()
        outs = drive(att, s, feed, Clock(),
                     until=lambda o: o.get("idle") == "NO_CANDIDATES")
        assert attested(s, MA)
        rec = [r for r in s.state["cost_basis_corrections"]
               if r["market"] == MA][0]
        assert rec["activity_walk"]["by"] == "END_OF_FEED"
        assert not (tmp_path / AIX.FILE_NAME).exists()
        assert "incremental" not in att.heartbeat(s)
        assert all("incremental" not in json.dumps(o, default=str)
                   for o in outs)

    def test_any_other_value_is_off(self, monkeypatch):
        for v in ("true", "yes", " 2", "on"):
            monkeypatch.setenv(AIX.ENV, v)
            assert not AIX.enabled()
        monkeypatch.setenv(AIX.ENV, " 1 ")
        monkeypatch.setenv(AIX.CLEARED_ENV, "3")
        assert AIX.enabled()


# ----------------------------------------------------- head-only attestation

class TestHeadOnly:

    def test_a_settlement_reads_only_the_new_pages(self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())       # 31 rows: 8 pages
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        full = len(feed.reads)
        assert full >= 16                 # base + one verification
        # the owner trades MA by hand, it settles at the bound
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"), *noise(2, start=100))
        settle(s, MA)
        before = len(feed.reads)
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MA)
        assert len(feed.reads) - before <= 2      # 3 new rows + boundary
        assert D(s.state["retired_markets"][MA]["settlement_pnl"]) == \
            D("-0.40")
        rec = [r for r in s.state["cost_basis_corrections"]
               if r["market"] == MA][0]
        assert rec["activity_walk"]["by"] == VCA.INCREMENTAL_PROOF
        assert rec["activity_walk"]["sufficient"] is True

    def test_a_market_whose_fills_are_deep_in_the_base(self, tmp_path, on):
        """MC's only fill is in the BASE, 25 rows down: never re-read."""
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        feed.push(*noise(3, start=200))
        settle(s, MC, qty="3")
        before = len(feed.reads)
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MC)
        assert len(feed.reads) - before <= 2

    def test_quantity_still_decides(self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        feed.push(fill(MA, "UP", "4", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"))
        settle(s, MA, qty="5")            # the ledger held 5, venue says 4
        outs = drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        first = outs[-1]["evaluated"][0]
        assert first["attested"] is False
        assert first["reason"] == VCA.QTY_REASON
        # the index's refusal spends nothing: the full walk decides
        assert first["deferred_to_full_walk"] is True
        assert not (s.state.get(VCA.STATE_KEY) or {}).get("markets", {})
        outs = drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert outs[-1]["evaluated"][0]["reason"] == VCA.QTY_REASON
        assert "deferred_to_full_walk" not in outs[-1]["evaluated"][0]
        assert s.state[VCA.STATE_KEY]["markets"][MA]["attempts"] == 1
        row = s.state["retired_markets"][MA]
        assert row["pnl_provenance"] == "UNKNOWN_COST_UPPER_BOUND"


# ------------------------------------------------------- non-monotonic feed

class TestNonMonotonic:

    def test_time_order_is_never_used(self, tmp_path, on):
        """Rows served newest-first by INSERTION, with their own times out
        of order (as live: `monotonic: false`). The index closes on row
        keys, not times, and attests from the head."""
        s = new_store(tmp_path)
        rows = base_rows()
        rows[3]["accountBalanceChange"]["time"] = "2026-11-01T00:00:00Z"
        rows[20]["accountBalanceChange"]["time"] = "2026-11-20T00:00:00Z"
        feed = LogFeed(rows)
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        # an old-dated fill arrives at the head (late insertion by time)
        feed.push(*noise(1, start=300),
                  fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T00:01:00Z"))
        settle(s, MA)
        before = len(feed.reads)
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MA)
        assert len(feed.reads) - before <= 2


# ---------------------------------------------------------- gaps fail closed

class TestGapsFailClosed:

    def test_boundary_gone_breaks_the_chain_and_spends_nothing(
            self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        head = list(att._idx.data["head"])
        # the venue no longer serves the boundary rows: a gap
        feed.rows = feed.rows[len(head):]
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"))
        settle(s, MA)
        out = drive(att, s, feed, clock,
                    until=lambda o: "incremental_chain_broken" in o)[-1]
        assert "incremental_chain_broken" in out
        assert not attested(s, MA)
        assert not att._idx.usable()
        rec = (s.state.get(VCA.STATE_KEY) or {}).get("markets", {}).get(MA)
        assert not rec or not rec.get("attempts")     # no attempt spent
        # the full walk then serves, exactly as without the switch
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MA)
        rec = [r for r in s.state["cost_basis_corrections"]
               if r["market"] == MA][0]
        assert rec["activity_walk"]["by"] == "END_OF_FEED"

    def test_a_fill_inserted_below_the_boundary_keeps_the_bound_and_latches(
            self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        # 2 of the 5 shares arrive at the head; 3 are inserted DEEP
        feed.push(fill(MA, "UP", "2", "0.08", "T-A1", "V-A",
                       t="2026-11-13T16:06:00Z"))
        feed.rows.insert(20, fill(MA, "UP", "3", "0.08", "T-A2", "V-A",
                                  t="2026-11-13T16:05:00Z"))
        settle(s, MA, qty="5")
        out = drive(att, s, feed, clock,
                    until=lambda o: "evaluated" in o)[-1]
        # the index saw 2 of 5: the quantity rule refuses, the bound stays
        assert out["evaluated"][0]["reason"] == VCA.QTY_REASON
        assert out["evaluated"][0]["deferred_to_full_walk"] is True
        assert not attested(s, MA)
        assert s.state["retired_markets"][MA]["pnl_provenance"] == \
            "UNKNOWN_COST_UPPER_BOUND"
        # the full walk then reads all 5 and attests; reaching `eof`, it
        # also verifies the index, finds the deep row and latches it off
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MA)
        rec = [r for r in s.state["cost_basis_corrections"]
               if r["market"] == MA][0]
        assert rec["activity_walk"]["by"] == "END_OF_FEED"
        assert att._idx.data["anomaly"]["reason"] == \
            "ROW_INSERTED_BELOW_BOUNDARY"
        assert not att._idx.usable()
        # latched survives a restart
        assert AIX.ActivityIndex(att._idx.path).latched()

    def test_a_known_row_reordered_above_the_boundary_latches(
            self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        old = feed.rows.pop(12)
        feed.push(old)                    # served again, unchanged, on top
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"))
        settle(s, MA)
        out = drive(att, s, feed, clock,
                    until=lambda o: "incremental_latched" in o
                    or "evaluated" in o)[-1]
        assert "incremental_latched" in out
        assert not attested(s, MA)
        # fallback: the full walk
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MA)

    def test_not_used_before_a_clean_verification(self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        drive(att, s, feed, clock,
              until=lambda o: att._idx is not None and att._idx.has_base())
        assert att._idx.has_base() and not att._idx.usable()
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"))
        settle(s, MA)
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s, MA)
        rec = [r for r in s.state["cost_basis_corrections"]
               if r["market"] == MA][0]
        assert rec["activity_walk"]["by"] == "END_OF_FEED"
        # and that full walk was the verification
        assert att._idx.usable()

    def test_a_transport_fault_spends_nothing(self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        settle(s, MA)
        bad = Feed([[]], fail=TimeoutError("x"))
        out = att.step(s, bad, clock.tick())
        assert out.get("walk_failed", "").startswith("error")
        assert not (s.state.get(VCA.STATE_KEY) or {}).get(
            "markets", {}).get(MA, {}).get("attempts")
        assert att._idx.usable()


# ------------------------------------------------------ retired mid-walk

class TestRetiredMidWalk:

    def test_picked_up_by_the_next_head_walk(self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        # 21 new rows: a head walk of 6 pages, 3 steps
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"), *noise(20, start=400))
        settle(s, MA)
        out = att.step(s, feed, clock.tick())
        assert "walking" in out
        # MB settles while MA's head walk is under way
        feed.push(fill(MB, "UP", "5", "0.08", "T-B", "V-B",
                       t="2026-11-13T16:11:00Z"))
        settle(s, MB, t="2026-11-13T16:21:00+00:00")
        before = len(feed.reads)
        drive(att, s, feed, clock,
              until=lambda o: attested(s, MA) and attested(s, MB))
        assert attested(s, MA) and attested(s, MB)
        # MA's walk finished (5 more pages) and MB needed one head walk
        # (2 pages) -- not a second full walk of the feed (14 pages)
        assert len(feed.reads) - before <= 7
        assert len(feed.rows) // feed.size >= 13


    def test_a_full_walk_in_flight_does_not_block_a_new_settlement(
            self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows() + noise(40, start=600))
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        # MA does not reconcile from the index: deferred to a full walk
        feed.push(fill(MA, "UP", "4", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"))
        settle(s, MA, qty="5")
        out = drive(att, s, feed, clock,
                    until=lambda o: "evaluated" in o)[-1]
        assert out["evaluated"][0]["deferred_to_full_walk"] is True
        out = att.step(s, feed, clock.tick())
        assert "walking" in out and isinstance(att.walk, VCA.Walk)
        # MB settles while that full walk is under way
        feed.push(fill(MB, "UP", "5", "0.08", "T-B", "V-B",
                       t="2026-11-13T16:11:00Z"))
        settle(s, MB, t="2026-11-13T16:21:00+00:00")
        before = len(feed.reads)
        drive(att, s, feed, clock, until=lambda o: attested(s, MB))
        assert attested(s, MB)
        assert len(feed.reads) - before <= 2
        # and the parked full walk resumes and decides MA
        drive(att, s, feed, clock, until=lambda o: "evaluated" in o)
        assert s.state[VCA.STATE_KEY]["markets"][MA]["attempts"] == 1
        assert not attested(s, MA)


# ----------------------------------------------------------------- restart

class TestRestart:

    def test_the_index_survives_a_restart(self, tmp_path, on):
        s = new_store(tmp_path)
        feed = LogFeed(base_rows())
        att, clock = VCA.Attestor(), Clock()
        build_index(att, s, feed, clock)
        s.save()
        # restart: a new store from the same file and a new pass
        s2 = new_store(tmp_path)
        att2 = VCA.Attestor()
        feed.push(fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                       t="2026-11-13T16:06:00Z"), *noise(5, start=500))
        settle(s2, MA)
        before = len(feed.reads)
        drive(att2, s2, feed, clock, until=lambda o: "evaluated" in o)
        assert attested(s2, MA)
        assert len(feed.reads) - before <= 3
        assert att2._idx.usable()

    def test_an_unreadable_file_is_latched_not_trusted(self, tmp_path, on):
        p = tmp_path / AIX.FILE_NAME
        p.write_text("{not json")
        idx = AIX.ActivityIndex(str(p))
        assert idx.latched() and not idx.usable()
        s = new_store(tmp_path)
        settle(s, MA)
        feed = LogFeed([fill(MA, "UP", "5", "0.08", "T-A", "V-A",
                             t="2026-11-13T16:06:00Z")] + noise(9))
        att = VCA.Attestor()
        drive(att, s, feed, Clock(), until=lambda o: "evaluated" in o)
        rec = [r for r in s.state["cost_basis_corrections"]
               if r["market"] == MA][0]
        assert rec["activity_walk"]["by"] == "END_OF_FEED"


# ------------------------------------------------------ the index itself

class TestIndex:

    def _walk(self, rows, mode="full", head=(), epoch=1):
        w = AIX.FeedWalk(mode, epoch=epoch, head=list(head),
                         started_at=dt.datetime(2026, 11, 13,
                                                tzinfo=dt.timezone.utc))
        for r in rows:
            w.add(r)
        return w

    def test_an_updated_trade_at_the_head_replaces_its_old_version(
            self, tmp_path):
        idx = AIX.ActivityIndex(str(tmp_path / "i.json"))
        a = fill(MA, "UP", "5", "0.08", "T-A", "V-A")
        base = self._walk(noise(6) + [a])            # `a` below the boundary
        base.ended = "eof"
        assert idx.install_base(base)
        a2 = json.loads(json.dumps(a))
        a2["trade"]["state"] = "TRADE_STATE_BUSTED"
        head = idx.new_walk("head")
        for r in [a2] + noise(6):
            head.add(r)
        head._boundary_check(eof=False)
        assert head.closed_at == 1
        got = idx.merge_head(head)
        assert got["superseded"] == 1 and not idx.latched()
        rows = idx.rows_for([MA])
        assert len(rows) == 1 and rows[0]["trade"]["state"] == \
            "TRADE_STATE_BUSTED"

    def test_a_boundary_row_changed_in_place_breaks_and_latches(
            self, tmp_path):
        idx = AIX.ActivityIndex(str(tmp_path / "i.json"))
        a = fill(MA, "UP", "5", "0.08", "T-A", "V-A")
        base = self._walk([a] + noise(6))
        base.ended = "eof"
        assert idx.install_base(base)
        a2 = json.loads(json.dumps(a))
        a2["trade"]["state"] = "TRADE_STATE_BUSTED"
        head = idx.new_walk("head")
        for r in [a2] + noise(6):                    # same place, new body
            head.add(r)
        head._boundary_check(eof=False)
        assert head.broken == "BOUNDARY_ROW_CHANGED"
        idx.break_chain(head.broken)
        assert idx.latched() and not idx.usable()

    def test_boundary_needs_every_row_consecutively(self):
        rows = noise(10)
        keys = [AIX.row_key(r) for r in rows]
        w = self._walk(rows[:3] + rows[4:], mode="head", head=keys[2:7])
        w._boundary_check(eof=False)
        assert w.broken == "BOUNDARY_SEQUENCE_MISMATCH"
        w = self._walk(rows[:4], mode="head", head=keys[2:7])
        w._boundary_check(eof=False)
        assert w.closed_at is None and w.broken is None   # read more
        w._boundary_check(eof=True)
        assert w.broken == "BOUNDARY_SEQUENCE_MISMATCH"
