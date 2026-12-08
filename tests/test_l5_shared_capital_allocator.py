"""Checkpoint resume of the account journal, and the hot-reloadable shared
lane allocation over one account state. Offline only."""
from __future__ import annotations

import datetime as dt
import json
import os
import types
from decimal import Decimal as D

import pytest

from src import l5_account_journal as AJ
from src import l5_lane_allocation as LA
from src import l5_venue_authoritative as VA
from tests.test_l5_account_journal import NOW, base_rows, cash, fill
from tests.test_l5_venue_cost_attestation import Feed


# ------------------------------------------------------------ helpers
def many_pages(n=30):
    """A long, newest-first feed: n pages of one fill each."""
    return [[fill("cpc-btc-updown-5m-2026-11-16-%04dz" % i, "UP", "1",
                  "0.40", "T%d" % i, "V%d" % i,
                  t="2026-11-16T%02d:%02d:00Z" % (i // 60, i % 60))]
            for i in range(n, 0, -1)]


def run_until_pass(ing, j, feed, t=1000.0):
    out = {}
    while "pass" not in out:
        t += 10
        out = ing.step(j, feed, t)
        assert "walk_failed" not in out, out
    return out, t


def view(j):
    return sorted((e["key"], e["row_sha256"]) for e in j.current())


@pytest.fixture()
def resume(monkeypatch):
    monkeypatch.setenv(AJ.RESUME_ENV, "1")


# ------------------------------------------------- checkpoint resume
class TestCheckpointResume:

    def _first_boot(self, d, pages):
        ing, j = AJ.Ingest(), AJ.Journal(d)
        ing.wall = lambda: NOW
        out, _ = run_until_pass(ing, j, Feed(pages))
        assert out["pass"]["complete"]
        return j

    def test_resume_equals_full_replay(self, tmp_path, resume):
        pages = many_pages(30)
        d = str(tmp_path / "j")
        self._first_boot(d, pages)
        # while down, two new rows arrive at the top of the feed
        new = [[cash("DEPOSIT", "5", "N1", t="2026-11-16T11:00:00Z")],
               [fill("cpc-btc-updown-5m-2026-11-16-1100z", "UP", "1", "0.3",
                     "TN", "VN", t="2026-11-16T11:01:00Z")]]
        feed = Feed(new + pages)
        ing, j = AJ.Ingest(), AJ.Journal(d)
        ing.wall = lambda: NOW + dt.timedelta(minutes=30)
        out, _ = run_until_pass(ing, j, feed)
        assert ing.resume["resumed"] is True
        assert out["pass"]["complete"] is False          # a short pass
        assert len(feed.reads) <= 2 + AJ.OVERLAP_PAGES + 1
        # the full replay into a fresh journal holds exactly the same view
        ref = self._first_boot(str(tmp_path / "ref"), new + pages)
        assert view(j) == view(ref)
        # the persisted complete pass is still the one claimed (not moved)
        assert j.cursor["full_pass_utc"] == AJ._iso(NOW)

    def test_off_forces_full_pass(self, tmp_path, monkeypatch):
        monkeypatch.delenv(AJ.RESUME_ENV, raising=False)
        pages = many_pages(12)
        d = str(tmp_path / "j")
        self._first_boot(d, pages)
        ing, j = AJ.Ingest(), AJ.Journal(d)
        ing.wall = lambda: NOW
        out, _ = run_until_pass(ing, j, Feed(pages))
        assert out["pass"]["complete"] is True and out["pass"]["pages"] == 12
        assert ing.resume == {"resumed": False, "reason": "OFF",
                              "full_pass_age_s": None}

    def test_checkpoint_not_at_head_forces_full_pass(self, tmp_path, resume):
        pages = many_pages(8)
        d = str(tmp_path / "j")
        j = self._first_boot(d, pages)
        # killed between an append and note_pass
        j.ingest([cash("DEPOSIT", "1", "X")], now=NOW)
        ing, j2 = AJ.Ingest(), AJ.Journal(d)
        ing.wall = lambda: NOW
        out, _ = run_until_pass(ing, j2, Feed(pages))
        assert ing.resume["reason"] == "CHECKPOINT_NOT_AT_HEAD"
        assert out["pass"]["complete"] is True

    def test_old_checkpoint_forces_full_pass(self, tmp_path, resume):
        pages = many_pages(5)
        d = str(tmp_path / "j")
        self._first_boot(d, pages)
        ing, j = AJ.Ingest(), AJ.Journal(d)
        ing.wall = lambda: NOW + dt.timedelta(seconds=AJ.FULL_REFRESH_S + 1)
        out, _ = run_until_pass(ing, j, Feed(pages))
        assert ing.resume["reason"] == "CHECKPOINT_TOO_OLD"
        assert out["pass"]["complete"] is True

    def test_corrupt_or_no_pass_never_resumes(self, tmp_path, resume):
        d = str(tmp_path / "j")
        j = AJ.Journal(d)
        assert AJ.checkpoint_age_s(j, NOW)[1] == "NO_COMPLETE_PASS"
        j.corrupt = "x"
        assert AJ.checkpoint_age_s(j, NOW) == (None, "JOURNAL_CORRUPT")

    def test_full_refresh_still_due_on_clock(self, tmp_path, resume):
        pages = many_pages(4)
        d = str(tmp_path / "j")
        self._first_boot(d, pages)
        ing, j = AJ.Ingest(), AJ.Journal(d)
        ing.wall = lambda: NOW + dt.timedelta(hours=5)
        out, t = run_until_pass(ing, j, Feed(pages))
        assert out["pass"]["complete"] is False
        # one hour later (6 h after the persisted pass) a complete one is due
        out, _ = run_until_pass(ing, j, Feed(pages), t + 3600)
        assert out["pass"]["complete"] is True


# ------------------------------------------------- allocation document
def write_doc(path, shares, issued="2026-12-08T00:00:00Z", aid="a1",
              confirm=True, key=None):
    doc = LA.seal({"schema": LA.SCHEMA, "allocation_id": aid,
                   "issued_utc": issued,
                   "shares": {k: str(v) for k, v in shares.items()}})
    with open(path, "w") as fh:
        json.dump(doc, fh)
    cp = path + ".confirm"
    if confirm:
        with open(cp, "w") as fh:
            fh.write(LA.confirmation_for(doc["content_sha256"], key))
    elif os.path.exists(cp):
        os.remove(cp)
    return doc


BT, SP = "BTC5M", "pmus-sports-two-sided"


class TestHotSwitch:

    def test_switch_lanes_without_restart(self, tmp_path):
        p = str(tmp_path / "alloc.json")
        write_doc(p, {BT: 1})
        a = LA.Allocator(p)
        a.reload(0, force=True)
        assert a.effective == {BT: D(1)} and a.confirmed
        # owner moves everything to sports and confirms: takes effect
        write_doc(p, {BT: 0, SP: 1}, issued="2026-12-08T01:00:00Z", aid="a2")
        a.reload(10)
        assert a.effective == {BT: D(0), SP: D(1)}

    def test_unconfirmed_document_only_reduces(self, tmp_path):
        p = str(tmp_path / "alloc.json")
        write_doc(p, {BT: 1})
        a = LA.Allocator(p)
        a.reload(0, force=True)
        write_doc(p, {BT: 0, SP: 1}, issued="2026-12-08T01:00:00Z",
                  confirm=False)
        a.reload(10)
        # BTC5M lowered at once; sports NOT raised until confirmed
        assert a.effective == {BT: D(0), SP: D(0)}
        assert a.reason == "ALLOCATION_UNCONFIRMED_REDUCE_ONLY"
        # a stale confirm for the previous document does not confirm this one
        write_doc(p, {BT: 0, SP: 1}, issued="2026-12-08T01:00:00Z")
        a.reload(20)
        assert a.effective[SP] == D(1)

    def test_baseline_never_raised_without_confirmation(self, tmp_path):
        p = str(tmp_path / "alloc.json")
        write_doc(p, {BT: "0.5", SP: "0.5"}, confirm=False)
        a = LA.Allocator(p, baseline={BT: D("0.3")})
        a.reload(0, force=True)
        assert a.effective == {BT: D("0.3"), SP: D(0)}

    def test_hmac_confirmation(self, tmp_path):
        p = str(tmp_path / "alloc.json")
        write_doc(p, {SP: 1})                      # plain sha, not the HMAC
        a = LA.Allocator(p, hmac_key="k")
        a.reload(0, force=True)
        assert a.effective == {SP: D(0)}
        write_doc(p, {SP: 1}, key="k")
        a.reload(10)
        assert a.effective == {SP: D(1)}

    def test_publisher_sees_switch(self, tmp_path, monkeypatch):
        p = str(tmp_path / "alloc.json")
        monkeypatch.setenv(LA.PATH_ENV, p)
        monkeypatch.setenv("L5_ACCOUNT_LANE_SHARES", "BTC5M=1")
        write_doc(p, {BT: 1})
        holder = types.SimpleNamespace()
        assert VA.parse_shares(LA.current_shares(holder, 0)) == {BT: D(1)}
        write_doc(p, {BT: 0, SP: 1}, issued="2026-12-08T02:00:00Z")
        s = VA.parse_shares(LA.current_shares(holder, 10))
        assert s == {BT: D(0), SP: D(1)}

    def test_off_reads_env_as_before(self, monkeypatch):
        monkeypatch.delenv(LA.PATH_ENV, raising=False)
        monkeypatch.setenv("L5_ACCOUNT_LANE_SHARES", "BTC5M=1")
        assert LA.current_shares(types.SimpleNamespace(), 0) == "BTC5M=1"


class TestFailClosed:

    @pytest.fixture()
    def live(self, tmp_path):
        p = str(tmp_path / "alloc.json")
        write_doc(p, {BT: "0.4", SP: "0.6"})
        a = LA.Allocator(p)
        a.reload(0, force=True)
        return p, a

    def _zeroed(self, a, reason):
        assert all(v == 0 for v in a.effective.values()) and a.effective
        assert a.reason == reason

    def test_missing_file(self, live):
        p, a = live
        os.remove(p)
        a.reload(10)
        self._zeroed(a, "ALLOCATION_UNREADABLE")

    def test_garbage(self, live):
        p, a = live
        open(p, "w").write("{not json")
        a.reload(10)
        self._zeroed(a, "ALLOCATION_UNREADABLE")

    def test_tampered_seal(self, live):
        p, a = live
        doc = json.load(open(p))
        doc["shares"][SP] = "1"
        json.dump(doc, open(p, "w"))
        a.reload(10)
        self._zeroed(a, "ALLOCATION_SEAL_MISMATCH")

    def test_sum_over_one(self, live):
        p, a = live
        write_doc(p, {BT: "0.6", SP: "0.6"}, issued="2026-12-09T00:00:00Z")
        a.reload(10)
        self._zeroed(a, "ALLOCATION_SUM_OVER_ONE")

    def test_replayed_older_document(self, live):
        p, a = live
        write_doc(p, {BT: 1}, issued="2026-12-01T00:00:00Z")
        a.reload(10)
        self._zeroed(a, "ALLOCATION_OLDER_THAN_CURRENT")

    def test_recovery_needs_confirmation(self, live):
        p, a = live
        os.remove(p)
        a.reload(10)
        write_doc(p, {BT: "0.4", SP: "0.6"}, issued="2026-12-09T00:00:00Z",
                  confirm=False)
        a.reload(20)
        self._zeroed(a, "ALLOCATION_UNCONFIRMED_REDUCE_ONLY")

    def test_published_block_refuses_lanes(self, tmp_path, monkeypatch):
        p = str(tmp_path / "missing.json")
        monkeypatch.setenv(LA.PATH_ENV, p)
        monkeypatch.delenv("L5_ACCOUNT_LANE_SHARES", raising=False)
        s = VA.parse_shares(LA.current_shares(types.SimpleNamespace(), 0))
        assert isinstance(s, dict) and all(v == 0 for v in s.values())
        assert BT not in s        # a lane with no share refuses NO_SHARE


class TestAggregateCap:

    SH = {BT: D("0.4"), SP: D("0.6")}

    def test_lane_and_aggregate(self):
        ok = LA.admit(lane=SP, add_usd="10", headroom_usd="85",
                      shares=self.SH, open_by_lane={BT: "0", SP: "40"},
                      ceiling_usd="85")
        assert ok["ok"] and ok["lane_room_usd"] == "51.0000"
        assert LA.admit(lane=SP, add_usd="12", headroom_usd="85",
                        shares=self.SH, open_by_lane={SP: "40"},
                        ceiling_usd="85")["reason"] == "LANE_SHARE_EXCEEDED"

    def test_aggregate_binds_after_a_switch(self):
        # BTC5M still holds 30 opened under its old share of 1.0; sports now
        # has 0.6 x 40 = 24 of lane room, but only 10 of account room is left
        r = LA.admit(lane=SP, add_usd="20", headroom_usd="40",
                     shares={BT: D(0), SP: D("0.6")},
                     open_by_lane={BT: "30", SP: "0"}, ceiling_usd="85")
        assert r["reason"] == "AGGREGATE_HEADROOM_EXCEEDED"
        assert LA.admit(lane=SP, add_usd="10", headroom_usd="40",
                        shares={BT: D(0), SP: D("0.6")},
                        open_by_lane={BT: "30", SP: "0"},
                        ceiling_usd="85")["ok"]

    def test_ceiling_above_85_refuses(self):
        assert LA.admit(lane=SP, add_usd="1", headroom_usd="86",
                        shares=self.SH, open_by_lane={}, ceiling_usd="86"
                        )["reason"] == "CEILING_ABOVE_AUTHORIZED"
        assert LA.admit(lane=SP, add_usd="1", headroom_usd="86",
                        shares=self.SH, open_by_lane={}, ceiling_usd="85"
                        )["reason"] == "HEADROOM_ABOVE_CEILING"

    def test_unreadable_inputs_refuse(self):
        for kw in ({"add_usd": "x"}, {"add_usd": "-1"},
                   {"open_by_lane": {BT: "nan?"}}, {"lane": "OTHER"}):
            args = dict(lane=SP, add_usd="1", headroom_usd="10",
                        shares=self.SH, open_by_lane={}, ceiling_usd="85")
            args.update(kw)
            assert not LA.admit(**args)["ok"]

    def test_effective_shares_never_sum_over_one(self, tmp_path):
        p = str(tmp_path / "alloc.json")
        write_doc(p, {BT: 1})
        a = LA.Allocator(p)
        a.reload(0, force=True)
        for i, sh in enumerate(({SP: 1}, {BT: "0.5", SP: "0.5"}, {BT: 1})):
            write_doc(p, sh, issued="2026-12-08T0%d:00:00Z" % (i + 1),
                      confirm=bool(i % 2))
            a.reload(10 * (i + 1))
            assert sum(a.effective.values()) <= 1
