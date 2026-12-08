"""The journal's complete REFRESH must not starve the short passes.

Observed 2026-12-08 14:10Z: a pass started, no L5_ACCOUNT_JOURNAL line for
10+ minutes, and the venue-authoritative block refused CASH_STALE because
the cash it pairs with the last FINISHED pass start aged past
CASH_MAX_AGE_S. Synthetic rows only; no bound is changed here.
"""
import datetime as dt

import pytest

from src import l5_account_journal as AJ
from src import l5_venue_authoritative as VA
from src import l5_venue_authoritative_publish as VAP
from src import l5_venue_cost_attestation as VCA
from tests.test_l5_venue_cost_attestation import Feed, fill

M = "cpc-btc-updown-5m-2026-12-08-%04dz"
WALL0 = dt.datetime(2026, 12, 8, 8, 0, tzinfo=dt.timezone.utc)
DT = VCA.STEP_INTERVAL_S + 1
#: enough pages that a complete walk outlasts the cash bound several times
PAGES = 400
CASH_REASONS = ("CASH_STALE", "CASH_NOT_READ", "CASH_NEWER_THAN_JOURNAL_PASS")


def row(i):
    return fill(M % i, "UP", "0.09", "0.53", "T-%d" % i, "V-%d" % i,
                t="2026-12-08T07:00:00Z")


class Rig:
    """A journal, its paced reader and the block's cash pairing, on one
    clock: wall time advances exactly as the monotonic time does."""

    def __init__(self, tmp_path, pages=PAGES):
        self.t = 1000.0
        self.j = AJ.Journal(str(tmp_path / "j"))
        self.ing = AJ.Ingest()
        self.ing.wall = self.wall
        self.va = VAP.State()
        self.hooks = []
        self.ing.on_pass_start = self.cash
        self.feed = Feed([[row(i)] for i in range(pages)])
        self.outs = []

    def wall(self):
        return WALL0 + dt.timedelta(seconds=self.t)

    def cash(self, mono):
        self.hooks.append(mono)
        self.va.note_cash(self.wall(), "100", key=mono)

    def step(self):
        self.t += DT
        out = self.ing.step(self.j, self.feed, self.t)
        self.outs.append(out)
        return out

    def until(self, pred, steps=2000):
        for _ in range(steps):
            out = self.step()
            if pred(out):
                return out
        raise AssertionError("never reached")

    def reason(self):
        b = VAP.build(self.va, journal=self.j, ceiling="85", now=self.wall())
        return b.get("reason")

    def boot(self):
        """The first complete pass, then one short pass."""
        out = self.until(lambda o: "pass" in o)
        assert out["pass"]["complete"] is True
        out = self.until(lambda o: "pass" in o)
        assert out["pass"]["ended"] == "overlap_reached"
        assert self.reason() not in CASH_REASONS
        return self

    def refresh_due(self):
        self.ing.last_full_mono = self.t - AJ.FULL_REFRESH_S


def test_cash_stays_paired_through_a_complete_refresh(tmp_path):
    """THE REPRODUCTION. Before the fix the refresh walked alone: no pass
    was recorded for its whole length and the block refused CASH_STALE."""
    r = Rig(tmp_path).boot()
    before_full = r.j.cursor["full_pass_utc"]
    r.refresh_due()
    reasons, passes = set(), []
    for _ in range(4000):
        out = r.step()
        reasons.add(r.reason())
        if "pass" in out:
            passes.append(out["pass"])
            if out["pass"]["complete"]:
                break
    else:
        raise AssertionError("the refresh never completed")
    assert not reasons & set(CASH_REASONS), reasons
    # the complete walk really was longer than the cash bound
    assert r.t - r.hooks[2] > 2 * VA.CASH_MAX_AGE_S
    assert passes[-1]["complete"] is True and passes[-1]["pages"] == PAGES
    short = [p for p in passes if not p["complete"]]
    assert len(short) >= 3
    assert all(p["ended"] == "overlap_reached"
               and p["pages"] == AJ.OVERLAP_PAGES for p in short)
    # the refresh is recorded as complete from ITS start ...
    assert r.j.cursor["full_pass_utc"] > before_full
    # ... and does not drag the short-pass record back to that start
    assert r.j.cursor["last_pass_utc"] > r.j.cursor["full_pass_utc"]
    assert r.reason() not in CASH_REASONS
    # one cash reading per pass start, never two for one instant
    assert len(r.hooks) == len(set(r.hooks))
    # the ordinary cadence resumes: no immediate extra pass
    assert r.step().get("idle") in ("FRESH", "PACED")


def test_a_fill_during_the_refresh_is_journaled_by_the_short_pass(tmp_path):
    r = Rig(tmp_path).boot()
    r.refresh_due()
    r.until(lambda o: "walking" in o and o["walking"]["full"]
            and o["walking"]["pages"] > 20)
    n = len(r.j.events)
    r.feed.pages.insert(0, [fill(M % 1410, "DOWN", "0.09", "0.42", "T-NEW",
                                 "V-NEW", t="2026-12-08T14:10:20Z")])
    out = r.until(lambda o: "pass" in o)
    assert out["pass"]["complete"] is False and out["pass"]["new"] == 1
    assert len(r.j.events) == n + 1 and "trade:T-NEW" in r.j.by_key
    assert r.ing._walk is not None and r.ing._walk["full"]


def test_the_first_complete_pass_is_not_interleaved(tmp_path):
    """Nothing is claimed before this process holds a complete pass."""
    r = Rig(tmp_path, pages=80)
    out = r.until(lambda o: "pass" in o)
    assert out["pass"]["complete"] is True
    assert r.j.cursor["passes"] == 1 and len(r.hooks) == 1
    assert r.j.cursor["last_pass_utc"] == r.j.cursor["full_pass_utc"]


def test_a_failed_short_pass_keeps_the_complete_walk(tmp_path):
    r = Rig(tmp_path).boot()
    r.refresh_due()
    r.until(lambda o: "walking" in o and o["walking"]["full"]
            and o["walking"]["pages"] > 20)
    at = r.ing._walk["pages"]
    r.until(lambda o: r.ing._head is not None)
    r.feed.fail = RuntimeError("venue")
    out = r.until(lambda o: "walk_failed" in o)
    assert out == {"walk_failed": "error:RuntimeError"}
    assert r.ing._head is None and r.ing._walk["pages"] >= at
    assert r.ing.next_allowed == r.t + VCA.ERROR_BACKOFF_S
    r.feed.fail = None
    out = r.until(lambda o: "pass" in o and o["pass"]["complete"], 4000)
    assert out["pass"]["pages"] == PAGES


def test_a_failed_complete_walk_is_still_not_a_pass(tmp_path):
    r = Rig(tmp_path).boot()
    r.refresh_due()
    full = r.j.cursor["full_pass_utc"]
    r.until(lambda o: "walking" in o and o["walking"]["full"])
    r.feed.fail = RuntimeError("venue")
    assert "walk_failed" in r.until(lambda o: "walk_failed" in o)
    assert r.ing._walk is None and r.ing._head is None
    assert r.j.cursor["full_pass_utc"] == full


def test_an_ingest_error_is_reported_and_not_retried_for_ever(tmp_path):
    """Before the fix the exception escaped `step` with the walk in place
    and its cursor not advanced: the same page failed on every step, with
    no line logged and no back-off."""
    r = Rig(tmp_path).boot()
    passes = r.j.cursor["passes"]
    r.t += AJ.INCREMENTAL_REFRESH_S

    def boom(rows, now=None):
        raise OSError("disk")
    r.j.ingest = boom
    out = r.step()
    assert out == {"walk_failed": "ingest:OSError"}
    assert r.ing._walk is None and r.ing.last_error == "ingest:OSError"
    assert r.ing.next_allowed == r.t + VCA.ERROR_BACKOFF_S
    assert r.j.cursor["passes"] == passes          # nothing claimed
    reads = len(r.feed.reads)
    assert r.step() == {"idle": "PACED"} and len(r.feed.reads) == reads


def test_note_pass_never_moves_the_pass_start_backwards(tmp_path):
    j = AJ.Journal(str(tmp_path / "j"))
    late, early = WALL0 + dt.timedelta(minutes=10), WALL0
    j.note_pass(complete=False, started_at=late, ended="overlap_reached",
                pages=3)
    j.note_pass(complete=True, started_at=early, ended="eof", pages=300)
    assert j.cursor["last_pass_utc"] == AJ._iso(late)
    assert j.cursor["last_pass_ended"] == "overlap_reached"
    assert j.cursor["full_pass_utc"] == AJ._iso(early)
    assert j.cursor["passes"] == 2 and j.cursor["full_passes"] == 1
    j.note_pass(complete=True, started_at=late + dt.timedelta(seconds=1),
                ended="eof", pages=300)
    assert j.cursor["last_pass_ended"] == "eof"


def test_bounds_unchanged():
    assert VA.CASH_MAX_AGE_S == 300.0
    assert VA.JOURNAL_PASS_MAX_AGE_S == 1800.0
    assert VA.JOURNAL_FULL_MAX_AGE_S == 86400.0
    assert AJ.OVERLAP_PAGES == 3 and AJ.INCREMENTAL_REFRESH_S == 120.0
    assert AJ.FULL_REFRESH_S == 6 * 3600.0
