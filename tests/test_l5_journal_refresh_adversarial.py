"""Adversarial checks of the journal's short passes beside a long walk.

What must stay true whichever walks interleave (synthetic rows only; no
bound, constant or limit is changed here):

  (a) an OK venue-authoritative block never pairs cash with a journal that
      lacks a row the cash already contains;
  (b) no row is lost or counted twice, also when rows arrive mid-walk and
      shift every later page;
  (c) no recorded pass start ever moves backwards;
  (d) one step never costs more feed requests than it did before;
  (e) a complete walk that failed is never a complete pass;
  (f) the equity TransferWatch reads what it read before;
  and every staleness refusal still fires on evidence that is really stale.

The last section is the production timeline of 2026-12-08 (13:31Z restart
with RESUME, the pass that started 14:10:21Z and logged nothing).
"""
import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_account_journal as AJ
from src import l5_equity_feed as EF
from src import l5_venue_authoritative as VA
from src import l5_venue_authoritative_publish as VAP
from src import l5_venue_cost_attestation as VCA
from tests.test_l5_venue_cost_attestation import fill

M = "cpc-btc-updown-5m-2026-12-08-%04dz"
UTC = dt.timezone.utc
DAY = dt.datetime(2026, 12, 8, tzinfo=UTC)
DT = VCA.STEP_INTERVAL_S + 1
CASH_REASONS = ("CASH_STALE", "CASH_NOT_READ", "CASH_NEWER_THAN_JOURNAL_PASS")
SIZE = 5


def trade(i, t="2026-12-08T07:00:00Z", state="OPEN"):
    r = fill(M % (i % 10000), "UP", "0.09", "0.53", "T-%d" % i, "V-%d" % i,
             t=t)
    #: a field the venue restates later (what makes a held row a REVISION)
    r["trade"]["passiveExecution"]["order"]["state"] = state
    return r


def deposit(tid, amount, t):
    return {"type": "ACTIVITY_TYPE_ACCOUNT_DEPOSIT", "accountBalanceChange": {
        "transactionId": tid, "amount": {"value": amount, "currency": "USD"},
        "status": "COMPLETED", "time": t}}


class Flat:
    """The feed as one newest-first list, served SIZE rows a page.

    `offset`: the cursor is a row offset, so a row arriving at the top
    shifts every later page by one (the walk re-reads a row).
    `keyset`: the cursor names the last row served, so nothing shifts."""

    def __init__(self, rows, mode="offset"):
        self.rows = list(rows)
        self.mode = mode
        self.reads = []
        self.fail = None
        self.fail_from = None       # offsets at or beyond this raise
        self.truncate = False       # the last page carries no eof
        self.restate = False        # every serving restates a row a page
        self._serves = 0
        self._ids = {}

    def _get(self, path):
        self.reads.append(path)
        if not path.startswith("/v1/portfolio/activities"):
            return {"earnings": []}
        if self.fail is not None:
            raise self.fail
        off = 0
        if "cursor=" in path:
            c = path.split("cursor=")[1]
            if self.mode == "offset":
                off = int(c)
            else:
                last = self._ids[c]
                off = next(i for i, r in enumerate(self.rows)
                           if r is last) + 1
        if self.fail_from is not None and off >= self.fail_from:
            raise RuntimeError("venue")
        if self.restate and off < len(self.rows):
            self._serves += 1
            i = int(self.rows[off]["trade"]["id"].split("-")[1])
            self.rows[off] = trade(i, state="S%d" % self._serves)
        page = self.rows[off:off + SIZE]
        body = {"activities": page}
        if off + SIZE >= len(self.rows):
            if not self.truncate:
                body["eof"] = True
        elif self.mode == "offset":
            body["nextCursor"] = str(off + SIZE)
        else:
            c = "k%d" % len(self._ids)
            self._ids[c] = page[-1]
            body["nextCursor"] = c
        return body

    def feed_reads(self):
        return sum(1 for p in self.reads
                   if p.startswith("/v1/portfolio/activities"))


class Rig:
    """Journal, paced reader, the block's cash pairing and a venue whose
    cash is the anchor plus every deposit that has arrived: a correct block
    therefore always reports trading of exactly zero."""

    def __init__(self, tmp_path, n=1500, mode="offset",
                 start=dt.datetime(2026, 12, 8, 8, 0, tzinfo=UTC), dt_s=DT):
        self.dir = str(tmp_path / "j")
        self.t = 1000.0
        self.wall0 = start - dt.timedelta(seconds=self.t)
        self.dt = dt_s
        self.feed = Flat([trade(i) for i in range(n)], mode)
        self.deposits = D(0)
        self.arrived = []           # (wall, key)
        self.hooks = []
        self.outs = []
        self.per_step = []
        self._cash60 = None
        self.open()

    def open(self):
        """A process start: the journal is replayed from disk."""
        self.j = AJ.Journal(self.dir)
        self.ing = AJ.Ingest()
        self.ing.wall = self.wall
        self.ing.on_pass_start = self.cash
        self.va = VAP.State()
        self.track = []
        self._keys = len(self.j.by_key)

    def wall(self):
        return self.wall0 + dt.timedelta(seconds=self.t)

    def at(self, hh, mm, ss=0):
        """Move the clock to this time of the day (forwards only)."""
        t = (DAY.replace(hour=hh, minute=mm, second=ss)
             - self.wall0).total_seconds()
        assert t >= self.t
        self.t = t

    def cash(self, mono):
        self.hooks.append(mono)
        self.va.note_cash(self.wall(), str(VA.ANCHOR_CASH_USD + self.deposits),
                          key=mono)

    def arrive(self, row, cash=D(0)):
        self.feed.rows.insert(0, row)
        self.deposits += cash
        self.arrived.append((self.wall(), AJ.classify(row)["key"]))

    def step(self):
        self.t += self.dt
        #: the service's own 60 s cash read, between the pass-start reads
        if self._cash60 is None or self.t - self._cash60 >= 60.0:
            self._cash60 = self.t
            self.va.note_cash(self.wall(),
                              str(VA.ANCHOR_CASH_USD + self.deposits),
                              key=("tick", self.t))
        before = self.feed.feed_reads()
        out = self.ing.step(self.j, self.feed, self.t)
        self.per_step.append(self.feed.feed_reads() - before)
        self.outs.append(out)
        if "pass" in out:
            #: keys new to the journal since the pass before (the pass's
            #: own `new` also counts restated rows)
            out["pass"]["appended"] = len(self.j.by_key) - self._keys
            self._keys = len(self.j.by_key)
        c = self.j.cursor
        self.track.append((c.get("last_pass_utc") or "",
                           c.get("full_pass_utc") or "",
                           self.ing.last_pass_start_mono or 0.0))
        return out

    def until(self, pred, steps=4000):
        for _ in range(steps):
            out = self.step()
            if pred(out):
                return out
        raise AssertionError("never reached")

    def block(self):
        return VAP.build(self.va, journal=self.j, ceiling="85",
                         now=self.wall())

    def check(self):
        """THE INVARIANT of (a) and (b), for the block as published now."""
        b = self.block()
        if b["status"] != VA.OK:
            return b.get("reason")
        cash_t = VA.when(b["inputs"]["cash_read_utc"])
        pass_t = VA.when(b["inputs"]["journal_last_pass_utc"])
        assert cash_t <= pass_t
        missing = [k for (w, k) in self.arrived
                   if w <= cash_t and k not in self.j.by_key]
        assert not missing, missing
        assert D(b["trading_only_usd"]) == 0, b["trading_only_usd"]
        return None

    def boot(self):
        out = self.until(lambda o: "pass" in o)
        assert out["pass"]["complete"] is True
        out = self.until(lambda o: "pass" in o)
        assert out["pass"]["ended"] == "overlap_reached"
        assert self.check() is None
        return self

    def refresh_due(self):
        self.ing.last_full_mono = self.t - AJ.FULL_REFRESH_S

    def monotone(self):
        for a, b in zip(self.track, self.track[1:]):
            assert b[0] >= a[0] and b[1] >= a[1] and b[2] >= a[2], (a, b)


def hms(r):
    return r.wall().strftime("%H:%M:%S")


def run_refresh(r, events=()):
    """A complete refresh with rows arriving while it walks. `events` is
    {step index: callable}. Returns (reasons seen, passes)."""
    r.refresh_due()
    events = dict(events)
    reasons, passes = set(), []
    for i in range(6000):
        if i in events:
            events[i](r)
        out = r.step()
        reasons.add(r.check())
        if "pass" in out:
            passes.append(out["pass"])
            if out["pass"]["complete"]:
                return reasons, passes
    raise AssertionError("the refresh never completed")


# ------------------------------------------------- (a) (b) (c) (d) together

@pytest.mark.parametrize("mode", ["offset", "keyset"])
def test_rows_arriving_during_a_refresh_are_never_missing_from_an_ok_block(
        tmp_path, mode):
    r = Rig(tmp_path, mode=mode).boot()
    n0 = len(r.feed.rows)
    ev = {}
    for k, i in enumerate(range(15, 140, 7)):
        if k % 5 == 0:
            ev[i] = lambda r, k=k: r.arrive(
                deposit("DEP-%d" % k, "25", AJ._iso(r.wall())), cash=D(25))
        else:
            ev[i] = lambda r, k=k: r.arrive(
                trade(100000 + k, t=AJ._iso(r.wall())))
    reasons, passes = run_refresh(r, ev)
    #: the gate stayed open for the whole walk, and was right every time
    assert reasons == {None}, reasons
    assert len([p for p in passes if not p["complete"]]) >= 3
    r.until(lambda o: "pass" in o)
    assert r.check() is None
    # (b) every row once: nothing lost, nothing appended twice
    keys = [AJ.classify(x)["key"] for x in r.feed.rows]
    assert len(r.feed.rows) == n0 + len(ev) and len(set(keys)) == len(keys)
    assert set(keys) == set(r.j.by_key)
    assert len(r.j.events) == len(keys)                  # no revisions
    flows = AJ.cash_flows(r.j.current())["rows"]
    assert len(flows) == len([k for k in keys if k.startswith("cash:")])
    b = r.block()
    assert b["status"] == VA.OK and D(b["non_trade_flows_usd"]) == r.deposits
    # (c)
    r.monotone()
    # (d) never more than before: PAGES_PER_STEP feed requests a step
    assert max(r.per_step) == VCA.PAGES_PER_STEP
    #: one cash reading per pass start, never two for one instant
    assert len(r.hooks) == len(set(r.hooks))


def test_cash_newer_than_the_pass_start_is_never_chosen_and_still_refuses(
        tmp_path):
    r = Rig(tmp_path, n=600).boot()
    r.refresh_due()
    r.until(lambda o: "walking" in o and o["walking"]["full"]
            and o["walking"]["pages"] > 30)
    seen = 0
    for _ in range(60):
        r.step()
        pass_t = VA.when(r.j.cursor["last_pass_utc"])
        newer = [c for c in r.va.cash if c[0] > pass_t]
        seen += bool(newer)
        cash, cash_t = r.va.cash_before(pass_t)
        assert cash_t is not None and cash_t <= pass_t
        if newer:
            #: handed the newer reading anyway, the block refuses
            ji = VAP.journal_inputs(r.j)
            b = VA.compute(
                now=r.wall(), sequence=1, ceiling="85", cash_usd=newer[-1][1],
                cash_read_utc=newer[-1][0], flows=ji["flows"],
                unreadable_keys=ji["unreadable_keys"],
                paid_earnings_usd=ji["paid_earnings_usd"],
                journal=ji["journal"], register=r.va.register)
            assert b["status"] != VA.OK
            assert b["reason"] == "CASH_NEWER_THAN_JOURNAL_PASS"
    assert seen > 10


def test_a_deposit_between_two_short_passes_is_not_in_the_paired_cash(
        tmp_path):
    """The window the pairing exists for: cash read after the deposit, the
    journal not yet read. The block keeps the OLDER reading until a pass
    that started after the deposit has finished."""
    r = Rig(tmp_path, n=600).boot()
    r.refresh_due()
    r.until(lambda o: "pass" in o and not o["pass"]["complete"])
    r.until(lambda o: "walking" in o and o["walking"]["full"])
    r.arrive(deposit("DEP-X", "40", AJ._iso(r.wall())), cash=D(40))
    t_dep = r.wall()
    newer_held = False
    for _ in range(40):
        r.step()
        if "cash:DEP-X" in r.j.by_key:
            break
        newer_held |= any(D(c[1]) == VA.ANCHOR_CASH_USD + 40
                          for c in r.va.cash)
        b = r.block()
        assert b["status"] == VA.OK
        assert VA.when(b["inputs"]["cash_read_utc"]) < t_dep
        assert D(b["inputs"]["cash_usd"]) == VA.ANCHOR_CASH_USD
        assert D(b["trading_only_usd"]) == 0
    assert newer_held
    r.until(lambda o: "pass" in o)
    b = r.block()
    assert "cash:DEP-X" in r.j.by_key and b["status"] == VA.OK
    assert D(b["inputs"]["cash_usd"]) == VA.ANCHOR_CASH_USD + 40
    assert D(b["non_trade_flows_usd"]) == 40
    assert D(b["trading_only_usd"]) == 0


def test_the_request_budget_is_the_same_with_and_without_a_refresh(tmp_path):
    """Feed requests per step: 2 while a short pass runs alone, 2 while a
    refresh and a short pass are both active. Over a whole refresh the total
    is the refresh's pages plus the short passes' pages, nothing else."""
    r = Rig(tmp_path, n=1000).boot()
    alone = max(r.per_step)
    r.per_step.clear()
    reads0 = r.feed.feed_reads()
    steps0 = len(r.outs)
    reasons, passes = run_refresh(r)
    assert alone == VCA.PAGES_PER_STEP == max(r.per_step)
    both = [n for n, o in zip(r.per_step, r.outs[steps0:])
            if "walking" in o or "pass" in o]
    assert both and max(both) <= VCA.PAGES_PER_STEP
    assert r.feed.feed_reads() - reads0 == sum(p["pages"] for p in passes)
    assert passes[-1]["pages"] == 200


# ------------------------------------------------------------------- (e)

def test_a_truncated_complete_walk_is_not_a_complete_pass(tmp_path):
    r = Rig(tmp_path, n=600).boot()
    full, n_full = r.j.cursor["full_pass_utc"], r.j.cursor["full_passes"]
    r.refresh_due()
    r.feed.truncate = True                    # the feed ends with no eof
    out = r.until(lambda o: "walk_failed" in o)
    assert out == {"walk_failed": "full_pass_ended:no_cursor"}
    assert r.j.cursor["full_pass_utc"] == full
    assert r.j.cursor["full_passes"] == n_full
    assert r.ing._walk is None and r.ing._head is None
    assert r.ing.next_allowed == r.t + VCA.ERROR_BACKOFF_S
    r.monotone()


def test_a_refresh_that_keeps_failing_ends_in_complete_pass_stale(tmp_path):
    """Short passes keep the pass fresh while the complete walk fails deep
    in the feed. They never stand in for it: no complete pass is recorded,
    and past JOURNAL_FULL_MAX_AGE_S the block refuses for that reason."""
    r = Rig(tmp_path, n=600).boot()
    full, n_full = r.j.cursor["full_pass_utc"], r.j.cursor["full_passes"]
    r.refresh_due()
    r.feed.fail_from = 40
    fails = 0
    for _ in range(400):
        out = r.step()
        fails += "walk_failed" in out
        assert not (out.get("pass") or {}).get("complete")
    assert fails >= 3 and r.check() is None
    assert r.j.cursor["full_pass_utc"] == full
    assert r.j.cursor["full_passes"] == n_full
    r.t += VA.JOURNAL_FULL_MAX_AGE_S
    r.until(lambda o: "pass" in o)
    assert r.j.cursor["full_pass_utc"] == full
    b = r.block()
    assert b["status"] != VA.OK
    assert b["reason"] == "JOURNAL_COMPLETE_PASS_STALE"
    r.monotone()


# ------------------------------------------------ stale evidence still refuses

def test_stale_evidence_still_refuses(tmp_path):
    r = Rig(tmp_path, n=100).boot()
    assert r.block()["status"] == VA.OK
    start = r.t

    def at(age):
        r.t = start + age
        return r.block()["reason"]
    pass_age = (r.wall() - VA.when(r.j.cursor["last_pass_utc"])
                ).total_seconds()
    assert at(VA.CASH_MAX_AGE_S - pass_age - 1) is None
    assert at(VA.CASH_MAX_AGE_S - pass_age + 1) == "CASH_STALE"
    #: a NEWER cash reading does not rescue an old pass
    r.va.note_cash(r.wall(), "338.3456", key="late")
    assert at(VA.CASH_MAX_AGE_S + 60) == "CASH_STALE"
    assert at(VA.JOURNAL_PASS_MAX_AGE_S - pass_age - 1) == "CASH_STALE"
    assert at(VA.JOURNAL_PASS_MAX_AGE_S - pass_age + 1) == "JOURNAL_PASS_STALE"
    assert at(VA.JOURNAL_FULL_MAX_AGE_S + 1) == "JOURNAL_COMPLETE_PASS_STALE"


def test_a_stalled_reader_goes_stale_during_a_refresh_too(tmp_path):
    """The short passes are what keeps the gate open. If the venue stops
    answering mid-refresh nothing is recorded and the block refuses."""
    r = Rig(tmp_path, n=600).boot()
    r.refresh_due()
    r.until(lambda o: "walking" in o and o["walking"]["full"]
            and o["walking"]["pages"] > 20)
    r.feed.fail = RuntimeError("venue")
    last = r.j.cursor["last_pass_utc"]
    reasons = []
    for _ in range(int(VA.JOURNAL_PASS_MAX_AGE_S / DT) + 60):
        r.step()
        reasons.append(r.block()["reason"])
    assert r.j.cursor["last_pass_utc"] == last
    assert "CASH_STALE" in reasons and reasons[-1] == "JOURNAL_PASS_STALE"
    assert reasons.index("CASH_STALE") * DT <= VA.CASH_MAX_AGE_S + 2 * DT


# ------------------------------------------------------------------- (f)

def test_the_transfer_watch_reads_what_it_read_before(tmp_path):
    """Sharing a transport with the journal's two walks changes nothing the
    equity TransferWatch does: same requests a step, same result."""
    since = dt.datetime(2026, 12, 8, 0, 0, tzinfo=UTC)

    def rows():
        out = [trade(i) for i in range(300)]
        out.insert(40, deposit("DEP-A", "5", "2026-12-08T06:00:00Z"))
        out.insert(200, deposit("DEP-B", "7", "2026-12-08T05:00:00Z"))
        return out
    alone_feed = Flat(rows())
    alone = EF.TransferWatch()
    now, alone_steps = 1000.0, []
    while alone._seen is None:
        now += DT
        n = alone_feed.feed_reads()
        alone.step(alone_feed, since, now)
        alone_steps.append(alone_feed.feed_reads() - n)

    r = Rig(tmp_path, n=0)
    r.feed = Flat(rows())
    r.deposits = D(12)                        # already in the venue's cash
    r.boot()
    r.refresh_due()
    r.until(lambda o: "walking" in o and o["walking"]["full"])
    w, steps = EF.TransferWatch(), []
    while w._seen is None:
        r.step()
        n = r.feed.feed_reads()
        w.step(r.feed, since, r.t)
        steps.append(r.feed.feed_reads() - n)
    assert r.ing._walk is not None            # the refresh was still walking
    assert steps == alone_steps and max(steps) == EF.PAGES_PER_STEP
    a, b = alone.view(since, now), w.view(since, r.t)
    for k in ("complete_back_to", "rows", "by", "pages"):
        assert a[k] == b[k]
    assert b["by"] == "END_OF_FEED" and len(b["rows"]) == 2
    assert (EF.REFRESH_S, EF.STALE_S, EF.PAGES_PER_STEP, EF.MAX_PAGES) == (
        900.0, 2100.0, 2, 800)


# ------------------------------------- the production timeline of 2026-12-08

PAGES = 323


def production(tmp_path, monkeypatch):
    """12:13:00Z-12:37Z complete pass (previous process); restart 13:31:16Z
    with RESUME; short passes until 14:08Z."""
    monkeypatch.delenv(AJ.RESUME_ENV, raising=False)
    r = Rig(tmp_path, n=PAGES * SIZE,
            start=dt.datetime(2026, 12, 8, 12, 13, 0, tzinfo=UTC) - dt.timedelta(
                seconds=8.95), dt_s=8.95)
    out = r.until(lambda o: "pass" in o)
    assert out["pass"] == dict(out["pass"], complete=True, pages=PAGES)
    assert VA.when(r.j.cursor["full_pass_utc"]) == DAY.replace(hour=12,
                                                               minute=13)
    assert hms(r)[:5] == "12:37"
    r.until(lambda o: "pass" in o)
    monkeypatch.setenv(AJ.RESUME_ENV, "1")
    r.at(13, 31, 16)
    r.open()
    return r


def test_resume_at_1331z_puts_the_next_refresh_at_1813z(tmp_path,
                                                         monkeypatch):
    """`full_pass_utc` is the complete pass's START (12:13:00Z), so RESUME
    credits it as 4696 s old at 13:31:16Z and the refresh falls due six
    hours after that START: 18:13Z. It is NOT due at 14:10:21Z."""
    r = production(tmp_path, monkeypatch)
    out = r.until(lambda o: "pass" in o)
    assert out["pass"]["ended"] == "overlap_reached"
    assert out["pass"]["pages"] == AJ.OVERLAP_PAGES and out["pass"]["new"] == 0
    assert r.ing.resume["resumed"] is True
    assert abs(r.ing.resume["full_pass_age_s"] - 4696 - r.dt) < 1
    due = r.wall() + dt.timedelta(
        seconds=r.ing.last_full_mono + AJ.FULL_REFRESH_S - r.t)
    assert due == DAY.replace(hour=18, minute=13)
    r.at(14, 10, 21)
    assert r.t - r.ing.last_full_mono < AJ.FULL_REFRESH_S
    out = r.until(lambda o: "pass" in o)
    assert out["pass"]["ended"] == "overlap_reached"


def restate_below_the_top(r):
    """One row a page, below the pages a quiet short pass reads, restated
    by the venue since the journal read it (same key, new content)."""
    n = 0
    for i in range(SIZE * AJ.OVERLAP_PAGES, len(r.feed.rows), SIZE):
        r.feed.rows[i] = trade(i, state="SETTLED")
        n += 1
    return n


def test_1410z_fills_above_rows_the_venue_restated_since_the_last_refresh(
        tmp_path, monkeypatch):
    """THE 14:10:21Z PASS, and the 14:36Z one after it. Rows the journal
    holds were restated by the venue afterwards (a held key with new
    content: a REVISION). A quiet short pass never reaches them: it stops
    after OVERLAP_PAGES pages at the top. Then two fills arrive. The top
    page is not quiet, so the pass reads on, into the restated rows. When a
    REVISION reset the quiet count, no OVERLAP_PAGES consecutive pages were
    quiet from there to the venue's eof: a SHORT pass (`full` False) walked
    all 323 pages for ~25 min, nothing was recorded, and the block refused
    CASH_STALE. A pass now ends OVERLAP_PAGES pages after the last page
    that held a row the journal did not have."""
    r = production(tmp_path, monkeypatch)
    restated = restate_below_the_top(r)
    assert r.check() == "JOURNAL_PASS_STALE"   # until the first pass ends
    quiet = [r.until(lambda o: "pass" in o)["pass"]]
    assert hms(r) < "13:32:00"
    while hms(r) < "14:10:00":
        out = r.step()
        assert r.check() is None
        if "pass" in out:
            quiet.append(out["pass"])
    assert len(quiet) >= 15 and all(
        p["ended"] == "overlap_reached" and p["pages"] == AJ.OVERLAP_PAGES
        and p["new"] == 0 for p in quiet)
    assert not r.ing._walk
    reasons, passes = {}, []

    def run_to(stamp):
        while hms(r) < stamp:
            out = r.step()
            if r.ing._walk is not None:
                assert r.ing._walk["full"] is False      # NOT a refresh
            why = r.check()
            if why is not None:
                reasons.setdefault(why, hms(r))
            if "pass" in out:
                passes.append(dict(out["pass"], at=hms(r)))

    r.at(14, 10, 9)
    r.arrive(trade(900001, t="2026-12-08T14:10:09Z"))
    r.at(14, 10, 20)
    r.arrive(trade(900002, t="2026-12-08T14:10:20Z"))
    run_to("14:35:31")
    r.arrive(trade(900003, t="2026-12-08T14:35:31Z"))
    run_to("14:36:43")
    r.arrive(trade(900004, t="2026-12-08T14:36:43Z"))
    run_to("14:45:00")
    #: the gate stayed open (it refused CASH_STALE from 14:13:26Z and again
    #: by 14:40:10Z)
    assert reasons == {}, reasons
    assert all(p["ended"] == "overlap_reached" and not p["complete"]
               and p["pages"] <= 1 + AJ.OVERLAP_PAGES for p in passes), passes
    first = passes[0]
    assert first["at"] < "14:12:30" and first["pages"] == 1 + AJ.OVERLAP_PAGES
    #: the two fills, and the one restated row those four pages held
    assert first["new"] == 3 and first["appended"] == 2
    assert sum(p["appended"] for p in passes) == 4
    assert all("trade:T-%d" % i in r.j.by_key for i in range(900001, 900005))
    assert len(passes) >= 15
    r.monotone()
    assert max(r.per_step) == VCA.PAGES_PER_STEP
    #: the restated rows below are still to be read: by the complete
    #: refresh, as they were before, with the short passes beside it
    held = r.j.by_key["trade:T-1000"]["row"]
    assert held["trade"]["passiveExecution"]["order"]["state"] == "OPEN"
    events = len(r.j.events)
    r.refresh_due()
    reasons2 = set()
    for _ in range(600):
        out = r.step()
        reasons2.add(r.check())
        if "pass" in out and out["pass"]["complete"]:
            break
    else:
        raise AssertionError("the refresh never completed")
    assert reasons2 == {None}
    assert out["pass"]["pages"] == PAGES + 1 and out["pass"]["appended"] == 0
    assert len(r.j.events) - events == out["pass"]["new"] >= restated - 2
    held = r.j.by_key["trade:T-1000"]["row"]
    assert held["trade"]["passiveExecution"]["order"]["state"] == "SETTLED"
    #: each row once in the current view, whatever was restated
    assert len(r.j.by_key) == len(r.feed.rows) == len(r.j.current())
    r.monotone()


@pytest.mark.parametrize("k", [1, 5, 7, 23])
def test_new_rows_at_the_head_end_the_pass_within_a_bounded_number_of_pages(
        tmp_path, monkeypatch, k):
    """The worst feed for it: EVERY page served carries a row the venue has
    restated since it was last served, for ever. A short pass still ends
    OVERLAP_PAGES pages after the last page holding a row new to the
    journal -- never at the venue's eof."""
    r = production(tmp_path, monkeypatch)
    r.feed.restate = True
    out = r.until(lambda o: "pass" in o)
    assert out["pass"] == dict(out["pass"], ended="overlap_reached",
                               pages=AJ.OVERLAP_PAGES, appended=0,
                               new=AJ.OVERLAP_PAGES, complete=False)
    r.until(lambda o: o.get("idle") == "FRESH")
    for i in range(k):
        r.arrive(trade(800000 + i, t=AJ._iso(r.wall())))
    t0 = r.t
    out = r.until(lambda o: "pass" in o)
    with_new = -(-k // SIZE)                  # pages holding a new row
    assert out["pass"]["ended"] == "overlap_reached"
    assert out["pass"]["complete"] is False
    assert out["pass"]["appended"] == k
    assert out["pass"]["pages"] == with_new + AJ.OVERLAP_PAGES
    assert r.t - t0 < AJ.INCREMENTAL_REFRESH_S + 6 * r.dt
    assert r.check() is None
    assert all("trade:T-%d" % (800000 + i) in r.j.by_key for i in range(k))
    #: and it stays that way pass after pass
    for _ in range(5):
        out = r.until(lambda o: "pass" in o)
        assert out["pass"]["pages"] == AJ.OVERLAP_PAGES
        assert r.check() is None
    r.monotone()


def test_a_long_short_pass_still_reading_new_rows_is_not_interleaved(
        tmp_path, monkeypatch):
    """The other long short pass: one that is still finding rows the
    journal has NEVER held (a backlog). A pass recorded beside it would
    pair cash with a journal that lacks them, so none is: fail closed."""
    r = production(tmp_path, monkeypatch)
    r.until(lambda o: "pass" in o)
    r.until(lambda o: o.get("idle") == "FRESH")
    #: a backlog of 400 rows the journal has never seen, one a deposit that
    #: is 250 rows down
    for i in range(400):
        if i == 150:
            r.arrive(deposit("DEP-DEEP", "30", AJ._iso(r.wall())),
                     cash=D(30))
        else:
            r.arrive(trade(700000 + i, t="2026-12-08T13:40:00Z"))
    seen_missing, stale = False, False
    for _ in range(200):
        out = r.step()
        missing = "cash:DEP-DEEP" not in r.j.by_key
        seen_missing |= missing
        if missing:
            assert r.ing._head is None
            b = r.block()
            #: OK only on the pass (and cash) from BEFORE the backlog
            assert b["status"] != VA.OK or \
                D(b["inputs"]["cash_usd"]) == VA.ANCHOR_CASH_USD
        stale |= r.check() == "CASH_STALE"
        if "pass" in out:
            break
    assert seen_missing and stale and out["pass"]["appended"] == 400
    assert out["pass"]["pages"] == 400 // SIZE + AJ.OVERLAP_PAGES
    r.until(lambda o: "pass" in o)
    assert r.check() is None
    r.monotone()
