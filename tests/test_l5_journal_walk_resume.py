"""A complete journal walk survives a transport fault (opt-in, 2026-12-15).

Observed 2026-12-15 00:33-00:36Z on the publisher: a boot COMPLETE walk
(~405 pages, no short passes beside it) was dropped and restarted from page
1 three times -- once on its own HTTP 429 and twice on VenueThrottled, the
limiter refusing locally during a cool-off another walker's 429 had started.
With L5_ACCOUNT_JOURNAL_WALK_RESUME=1 the walk keeps its cursor and retries
the SAME page after the back-off. Off, nothing changes. Synthetic rows only.
"""
import pytest

from src import l5_account_journal as AJ
from src import l5_pmus_transport as T
from src import l5_venue_cost_attestation as VCA
from tests.test_l5_journal_refresh_pass import PAGES, Rig, row


class FlakyFeed:
    """The Rig's feed, failing page `i` the next `n` times it is read."""

    def __init__(self, feed):
        self.inner = feed
        self.fail_on = {}
        self.exc = RuntimeError("HTTP Error 429: Too Many Requests")

    @property
    def reads(self):
        return self.inner.reads

    def _get(self, path):
        i = int(path.split("cursor=")[1]) if "cursor=" in path else 0
        if self.fail_on.get(i, 0) > 0:
            self.fail_on[i] -= 1
            self.inner.reads.append(path)
            raise self.exc
        return self.inner._get(path)


def feed_reads(r):
    """Activity-feed reads only (a complete pass also reads earnings)."""
    return [p for p in r.feed.reads
            if p.startswith("/v1/portfolio/activities")]


def rig(tmp_path, monkeypatch, on=True, pages=PAGES):
    if on:
        monkeypatch.setenv(AJ.WALK_RESUME_ENV, "1")
    else:
        monkeypatch.delenv(AJ.WALK_RESUME_ENV, raising=False)
    r = Rig(tmp_path, pages=pages)
    r.feed = FlakyFeed(r.feed)
    return r


def test_flag_parsing():
    assert AJ.walk_resume_on({AJ.WALK_RESUME_ENV: "1"}) is True
    for v in ("", "0", "true", "yes", " 1", "ON"):
        assert AJ.walk_resume_on({AJ.WALK_RESUME_ENV: v}) is False
    assert AJ.walk_resume_on({}) is False


@pytest.mark.parametrize("exc", [
    RuntimeError("HTTP Error 429: Too Many Requests"),
    T.VenueThrottled("venue rate limit: 2.1s of cool-off remaining"),
    ConnectionError("reset")])
def test_the_boot_walk_resumes_at_the_failed_page(tmp_path, monkeypatch,
                                                   exc):
    """THE REPRODUCTION, fixed: three faults mid-walk, as at 00:33-00:36Z."""
    r = rig(tmp_path, monkeypatch)
    r.feed.exc = exc
    r.feed.fail_on = {150: 1, 151: 2}
    fails, out = [], None
    for _ in range(4000):
        out = r.step()
        if "walk_failed" in out:
            fails.append(out)
            assert r.ing._walk is not None                    # kept
            assert r.ing.next_allowed == r.t + VCA.ERROR_BACKOFF_S
        if "pass" in out:
            break
    assert out["pass"]["complete"] is True and out["pass"]["pages"] == PAGES
    assert [f["resumes_at_page"] for f in fails] == [151, 152, 152]
    assert [f["consecutive_errors"] for f in fails] == [1, 1, 2]
    #: the failed pages were read again; no page was skipped or read twice
    #: beyond its failures
    reads = feed_reads(r)
    assert len(reads) == PAGES + 3
    assert sum(p.endswith("cursor=150") for p in reads) == 2
    assert sum(p.endswith("cursor=151") for p in reads) == 3
    assert r.j.cursor["passes"] == 1 and r.j.cursor["full_pass_utc"]


def test_identical_journal_with_and_without_faults(tmp_path, monkeypatch):
    clean = rig(tmp_path / "a", monkeypatch)
    clean.until(lambda o: "pass" in o)
    flaky = rig(tmp_path / "b", monkeypatch)
    flaky.feed.fail_on = {0: 1, 37: 3, PAGES - 1: 2}
    flaky.until(lambda o: "pass" in o, 4000)
    assert sorted(flaky.j.by_key) == sorted(clean.j.by_key)
    assert len(flaky.j.events) == len(clean.j.events)


def test_off_is_exactly_the_old_behaviour(tmp_path, monkeypatch):
    r = rig(tmp_path, monkeypatch, on=False)
    r.feed.fail_on = {150: 1}
    out = r.until(lambda o: "walk_failed" in o)
    assert out == {"walk_failed": "error:RuntimeError"}
    assert r.ing._walk is None                              # dropped
    out = r.until(lambda o: "pass" in o, 4000)
    assert out["pass"]["complete"] is True
    #: restarted from page 1: the first 150 pages were read twice
    assert sum(p.endswith("activities") or p.endswith("cursor=1")
               for p in r.feed.reads) >= 2
    assert len(feed_reads(r)) == PAGES + 151


def test_repeated_faults_of_one_page_still_drop_the_walk(tmp_path,
                                                         monkeypatch):
    r = rig(tmp_path, monkeypatch)
    r.feed.fail_on = {40: AJ.WALK_RESUME_MAX_ERRORS}
    fails = []
    out = None
    for _ in range(4000):
        out = r.step()
        if "walk_failed" in out:
            fails.append(out)
            if out.get("walk_discarded"):
                break
    assert len(fails) == AJ.WALK_RESUME_MAX_ERRORS
    assert fails[-1] == {"walk_failed": "error:RuntimeError",
                         "consecutive_errors": AJ.WALK_RESUME_MAX_ERRORS,
                         "walk_discarded": True}
    assert r.ing._walk is None
    assert r.j.cursor.get("passes", 0) == 0                 # nothing claimed
    out = r.until(lambda o: "pass" in o, 4000)              # starts over
    assert out["pass"]["complete"] is True


def test_a_success_resets_the_consecutive_count(tmp_path, monkeypatch):
    r = rig(tmp_path, monkeypatch)
    r.feed.fail_on = {i: AJ.WALK_RESUME_MAX_ERRORS - 1
                      for i in (10, 20, 30)}
    out = r.until(lambda o: "pass" in o, 8000)
    assert out["pass"]["complete"] is True


def test_no_pass_is_recorded_while_resuming(tmp_path, monkeypatch):
    """A resumed walk is complete only when the venue ends it."""
    r = rig(tmp_path, monkeypatch)
    r.feed.fail_on = {100: 2}
    r.until(lambda o: "walk_failed" in o)
    assert r.j.cursor.get("passes", 0) == 0
    assert r.reason() is not None                  # the block still refuses
    out = r.until(lambda o: "pass" in o, 4000)
    #: recorded from the walk's ORIGINAL start (older, never newer)
    assert out["pass"]["complete"] is True
    assert r.j.cursor["full_pass_utc"] <= r.j.cursor["last_pass_utc"]


def test_an_ingest_error_still_drops_the_walk(tmp_path, monkeypatch):
    r = rig(tmp_path, monkeypatch)
    r.until(lambda o: "walking" in o and o["walking"]["pages"] > 10)
    real = r.j.ingest

    def boom(rows, now=None):
        raise OSError("disk")
    r.j.ingest = boom
    out = r.until(lambda o: "walk_failed" in o)
    assert out == {"walk_failed": "ingest:OSError"}
    assert r.ing._walk is None
    r.j.ingest = real


def test_a_failed_short_pass_is_unchanged(tmp_path, monkeypatch):
    """Short passes are cheap and are still dropped on a fault."""
    r = rig(tmp_path, monkeypatch, pages=60)
    r.until(lambda o: "pass" in o)
    r.t += AJ.INCREMENTAL_REFRESH_S
    r.feed.fail_on = {0: 1}
    out = r.until(lambda o: "walk_failed" in o)
    assert out == {"walk_failed": "error:RuntimeError"}
    assert r.ing._walk is None


def test_a_refresh_walk_resumes_and_short_passes_keep_running(tmp_path,
                                                              monkeypatch):
    r = rig(tmp_path, monkeypatch)
    r.until(lambda o: "pass" in o)
    r.until(lambda o: "pass" in o)
    r.refresh_due()
    r.until(lambda o: "walking" in o and o["walking"]["full"]
            and o["walking"]["pages"] > 30)
    at = r.ing._walk["pages"]
    r.feed.fail_on = {at: 1}
    while True:
        out = r.step()
        if "walk_failed" in out and r.ing._head is None \
                and out.get("resumes_at_page"):
            break
        if "walk_failed" in out:
            r.feed.fail_on = {r.ing._walk["pages"]: 1}
    assert r.ing._walk is not None and r.ing._walk["pages"] >= at
    out = r.until(lambda o: "pass" in o and o["pass"]["complete"], 8000)
    assert out["pass"]["pages"] == PAGES
