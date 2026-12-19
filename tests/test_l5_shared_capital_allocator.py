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
        feed = Feed(pages)
        out, t = run_until_pass(ing, j, feed, t + 3600)
        if not out["pass"]["complete"]:
            #: the short pass that keeps running beside the complete walk
            #: is recorded first; the complete walk is under way and ends
            assert ing._walk is not None and ing._walk["full"] is True
            out, _ = run_until_pass(ing, j, feed, t)
        assert out["pass"]["complete"] is True
        assert out["pass"]["pages"] == len(pages)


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

    def test_ceiling_above_104_refuses(self):
        # Owner approval 2026-12-12: $85 -> $100; 2026-12-17: $100 -> $102;
        # 2026-12-19: $102 -> $104.
        assert LA.admit(lane=SP, add_usd="1", headroom_usd="10",
                        shares=self.SH, open_by_lane={}, ceiling_usd="104"
                        )["ok"]
        assert LA.admit(lane=SP, add_usd="1", headroom_usd="10",
                        shares=self.SH, open_by_lane={}, ceiling_usd="104.01"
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


# ------------------------------------------------- lane pre-submission gates
from tests import test_l5_venue_authoritative as TVA  # noqa: E402


def va_block(shares, at=None):
    b = TVA.build(lane_shares=shares)
    assert b["status"] == VA.OK, b
    if at is not None:
        b = VA.seal(dict(b, as_of_utc=VA.iso(at)))
    return b


@pytest.fixture()
def alloc_on(monkeypatch, tmp_path):
    monkeypatch.setenv(LA.PATH_ENV, str(tmp_path / "alloc.json"))


class TestLaneGate:

    def test_off_reads_nothing(self, monkeypatch):
        monkeypatch.delenv(LA.PATH_ENV, raising=False)
        g = LA.lane_gate(lane=BT, add_usd="1000", block=None,
                         open_by_lane={}, now=TVA.NOW)
        assert g["ok"] and g["off"]

    def test_on_admits_within_share(self, alloc_on):
        b = va_block("BTC5M=0.5,%s=0.5" % SP)
        room = D(b["headroom_usd"]) * D("0.5")
        g = LA.lane_gate(lane=BT, add_usd=room - 1, block=b,
                         open_by_lane={BT: 0}, now=TVA.NOW)
        assert g["ok"], g
        g = LA.lane_gate(lane=BT, add_usd=room + 1, block=b,
                         open_by_lane={BT: 0}, now=TVA.NOW)
        assert g["reason"] == "LANE_ALLOCATION:LANE_SHARE_EXCEEDED"

    def test_aggregate_includes_other_lanes(self, alloc_on):
        b = va_block("BTC5M=0.5,%s=0.5" % SP)
        h = D(b["headroom_usd"])
        g = LA.lane_gate(lane=BT, add_usd="1", block=b,
                         open_by_lane={BT: 0, "_OTHER": h}, now=TVA.NOW)
        assert g["reason"] == "LANE_ALLOCATION:AGGREGATE_HEADROOM_EXCEEDED"

    @pytest.mark.parametrize("block,why", [
        (None, "NOT_PUBLISHED"), ("stale", "STALE"),
        ("noshare", "NO_SHARE_FOR_LANE"), ("zero", "ACCOUNT_CUMULATIVE")])
    def test_fail_closed(self, alloc_on, block, why):
        if block == "stale":
            block = va_block("BTC5M=1",
                             at=TVA.NOW - dt.timedelta(seconds=60))
        elif block == "noshare":
            block = va_block("%s=1" % SP)
        elif block == "zero":
            block = va_block("BTC5M=0,%s=1" % SP)
        g = LA.lane_gate(lane=BT, add_usd="0.10", block=block,
                         open_by_lane={BT: 0}, now=TVA.NOW)
        assert not g["ok"] and why in g["reason"], g

    def test_reducing_passes_even_with_zero_share(self, alloc_on):
        g = LA.lane_gate(lane=BT, add_usd="5", block=None,
                         open_by_lane={}, now=TVA.NOW, reducing=True)
        assert g["ok"]


class TestBtc5mGateWiring:
    """The BTC5m executor's pre-submission path, with the real rig."""

    def _rig(self, tmp_path, monkeypatch):
        from tests import test_l5_btc5m_execution as TB
        for k in TB.ENV:
            monkeypatch.delenv(k, raising=False)
        TB.authorize_5m(monkeypatch, tmp_path, now_fn=lambda: TB.T0,
                        starts=(TB.W_1200, TB.W_1205))
        for k, v in TB.ARMED.items():
            monkeypatch.setenv(k, v)
        return TB, TB.Rig(tmp_path)

    def test_off_places_as_before(self, tmp_path, monkeypatch):
        monkeypatch.delenv(LA.PATH_ENV, raising=False)
        TB, rig = self._rig(tmp_path, monkeypatch)
        rep = rig.step()
        assert rig.sent() == [TB.FIRST], rep

    def test_on_without_block_refuses(self, tmp_path, monkeypatch):
        TB, rig = self._rig(tmp_path, monkeypatch)
        monkeypatch.setenv(LA.PATH_ENV, str(tmp_path / "a.json"))
        rep = rig.step()
        assert rig.venue.sent == []
        assert TB.reasons(rep) == [
            "LANE_ALLOCATION:VENUE_AUTHORITATIVE:NOT_PUBLISHED"]

    def test_on_with_share_places_then_switch_refuses(
            self, tmp_path, monkeypatch):
        TB, rig = self._rig(tmp_path, monkeypatch)
        monkeypatch.setenv(LA.PATH_ENV, str(tmp_path / "a.json"))
        rig.ex.lane_block = va_block("BTC5M=1", at=TB.T0)
        rep = rig.step()
        assert rig.sent() == [TB.FIRST], rep
        assert rep["exposure"]["lane_allocation"]["ok"]
        # the owner moves the whole share to sports: the next add refuses
        rig.tick(1)
        rig.ex.lane_block = va_block("BTC5M=0,%s=1" % SP, at=rig.now)
        TB.scripted(monkeypatch, TB.place(side="DOWN", price="0.30", qty="0.20"))
        rep = rig.step()
        assert any("LANE_ALLOCATION" in r for r in TB.reasons(rep)), (
            TB.reasons(rep), rep.get("would_submit"), rep.get("action"))
        assert len(rig.venue.sent) == 1


class TestSportsGateWiring:
    """FaithfulExecutor.lane_allocation_check with a minimal store."""

    class Store:
        def __init__(self, resid="0", out="0"):
            self.r, self.o = D(resid), D(out)

        def residual(self, m):
            return self.r

        def outstanding_residual(self, m):
            return self.o

    def _ex(self, store, block, open_usd):
        from src import l5_live_execution as LX
        ex = LX.FaithfulExecutor.__new__(LX.FaithfulExecutor)
        ex.store = store
        ex.lane_name = SP
        ex.lane_block_fn = lambda: block
        ex.lane_open_fn = lambda: {SP: D(open_usd)}
        return ex

    def _now_block(self, shares):
        return va_block(shares, at=dt.datetime.now(dt.timezone.utc))

    def test_off(self, monkeypatch):
        monkeypatch.delenv(LA.PATH_ENV, raising=False)
        from src import l5_live_execution as LX
        ex = LX.FaithfulExecutor.__new__(LX.FaithfulExecutor)
        assert ex.lane_allocation_check({})["off"]

    def test_add_admitted_and_refused(self, alloc_on):
        intent = {"market": "m", "side": "UP", "price": "0.40", "qty": "5"}
        ok = self._ex(self.Store(out="5"), self._now_block("%s=1" % SP), "2")
        assert ok.lane_allocation_check(intent)["ok"]
        no = self._ex(self.Store(out="5"),
                      self._now_block("BTC5M=1,%s=0" % SP), "2")
        assert not no.lane_allocation_check(intent)["ok"]

    def test_completion_passes_with_zero_share(self, alloc_on):
        intent = {"market": "m", "side": "DOWN", "price": "0.50", "qty": "5"}
        ex = self._ex(self.Store(resid="5", out="-5"),
                      self._now_block("BTC5M=1,%s=0" % SP), "2")
        assert ex.lane_allocation_check(intent)["ok"]

    def test_not_wired_or_unreadable_refuses(self, alloc_on):
        from src import l5_live_execution as LX
        intent = {"market": "m", "side": "UP", "price": "0.40", "qty": "5"}
        ex = LX.FaithfulExecutor.__new__(LX.FaithfulExecutor)
        ex.store = self.Store(out="5")
        assert ex.lane_allocation_check(intent)["reason"] == \
            "LANE_ALLOCATION:NOT_WIRED"
        ex = self._ex(self.Store(out="5"), self._now_block("%s=1" % SP), "2")

        def boom():
            raise ValueError("x")
        ex.lane_open_fn = boom
        assert "ERROR" in ex.lane_allocation_check(intent)["reason"]
