"""The equity-baseline transfer walk's PACE (2026-12-14).

The feed reached ~400 pages; at two pages a tick a full read took ~60 min
against a 35-min STALE_S, so the baseline refused for much of every hour.
These tests pin the opt-in fix: more pages per step, an optional background
walker, every extra page gated behind trading traffic, resume-at-cursor on a
failed page -- and that NONE of it changes what a read concludes, STALE_S,
REFRESH_S or the default behaviour.
"""
from __future__ import annotations

import datetime as dt
import threading
import types
from collections import Counter
from decimal import Decimal as D

import pytest

from src import l5_equity_baseline as EB
from src import l5_equity_feed as EF
from src import l5_pmus_live_runner as R
from src import l5_pmus_transport as T

from tests.test_l5_venue_cost_attestation import Feed, fill

SINCE = dt.datetime(2026, 11, 20, 0, 30, tzinfo=dt.timezone.utc)
M = "cpc-btc-updown-5m-2026-11-20-0100z"


def trade(t):
    return fill(M, "UP", "1", "0.5", "T" + t, "V" + t, t=t)


def dep(t, kind="activity_type_account_deposit"):
    return {"type": kind, "accountBalanceChange": {"time": t, "amount": "1"}}


def pages_of(n, *, with_dep_at=None):
    out = [[trade("2026-11-19T%02d:%02d:00Z" % (i // 60 % 24, i % 60))]
           for i in range(n)]
    if with_dep_at is not None:
        out[with_dep_at] = out[with_dep_at] + [dep("2026-10-01T00:00:00Z")]
    return out


def walk(feed, **kw):
    w = EF.TransferWatch()
    now, steps = 1000.0, 0
    while w.view(SINCE, now)["by"] == "NOT_READ_YET" and steps < 10_000:
        now += 1
        steps += 1
        w.step(feed, SINCE, now, **kw)
    return w, now, steps


# ---------------------------------------------------------------- the knob
def test_unchanged_thresholds():
    assert EF.STALE_S == 2100.0 and EF.REFRESH_S == 900.0
    assert EF.PAGES_PER_STEP == 2 and EF.MAX_PAGES == 800


def test_default_is_two_pages_a_step():
    _, _, steps = walk(Feed(pages_of(20)))
    assert steps == 10


def test_more_pages_a_step_reads_the_same_feed_faster_and_identically():
    a, na, sa = walk(Feed(pages_of(40, with_dep_at=30)))
    b, nb, sb = walk(Feed(pages_of(40, with_dep_at=30)), pages=8)
    assert sa == 20 and sb == 5
    va, vb = a.view(SINCE, na), b.view(SINCE, nb)
    assert va["by"] == vb["by"] == "END_OF_FEED"
    assert va["rows"] == vb["rows"] and va["pages"] == vb["pages"] == 40
    assert EB.net_transfers(vb, SINCE)["net_usd"] == D(0)


@pytest.mark.parametrize("asked,taken", [(0, 1), (-3, 1), (8, 8), (16, 16),
                                         (100, 16)])
def test_pages_per_step_is_bounded(asked, taken):
    feed = Feed(pages_of(50))
    w = EF.TransferWatch()
    w.step(feed, SINCE, 1000.0, pages=asked)
    assert len(feed.reads) == taken


@pytest.mark.parametrize("raw,n", [(None, 2), ("", 2), ("x", 2), ("0", 2),
                                   ("-1", 2), ("1", 1), ("8", 8),
                                   ("16", 16), ("99", 16)])
def test_env_parsing(raw, n):
    env = {} if raw is None else {R.EQUITY_FEED_PAGES_ENV: raw}
    assert R.equity_feed_pages(env) == n


def test_background_is_opt_in():
    assert R.equity_feed_background_on({}) is False
    assert R.equity_feed_background_on(
        {R.EQUITY_FEED_BACKGROUND_ENV: "yes"}) is False
    assert R.equity_feed_background_on(
        {R.EQUITY_FEED_BACKGROUND_ENV: "1"}) is True


# ------------------------------------------------------------ the gate
def test_a_declined_page_is_not_read_and_the_walk_continues_later():
    feed = Feed(pages_of(10))
    w = EF.TransferWatch()
    w.step(feed, SINCE, 1000.0, pages=8, may_continue=lambda i: i < 3)
    assert len(feed.reads) == 3 and w.yields == 1
    w.step(feed, SINCE, 1001.0, pages=8)
    w.step(feed, SINCE, 1002.0, pages=8)
    v = w.view(SINCE, 1002.0)
    assert v["by"] == "END_OF_FEED" and v["pages"] == 10
    assert len(feed.reads) == 10            # every page exactly once


def test_a_gate_that_raises_is_a_no():
    feed = Feed(pages_of(4))
    w = EF.TransferWatch()

    def boom(i):
        raise RuntimeError("x")
    w.step(feed, SINCE, 1000.0, pages=4, may_continue=boom)
    assert feed.reads == [] and w.yields == 1


def test_gated_walk_is_byte_identical_to_an_ungated_one():
    import random
    rnd = random.Random(7)
    a, na, _ = walk(Feed(pages_of(60, with_dep_at=45)))
    feed = Feed(pages_of(60, with_dep_at=45))
    w, now = EF.TransferWatch(), 1000.0
    while w.view(SINCE, now)["by"] == "NOT_READ_YET":
        now += 1
        w.step(feed, SINCE, now, pages=8,
               may_continue=lambda i: rnd.random() < 0.6)
    assert w.view(SINCE, now)["rows"] == a.view(SINCE, na)["rows"]
    assert len(feed.reads) == 60


# ------------------------------------------- completeness and duplicates
def test_a_cursor_served_twice_is_incomplete_at_once():
    class Loop(Feed):
        def _get(self, path):
            body = super()._get(path)
            if "nextCursor" in body and body["nextCursor"] == "3":
                body["nextCursor"] = "1"
            return body
    feed = Loop(pages_of(10))
    w, now, _ = walk(feed, pages=8)
    assert w.view(SINCE, now)["by"] == "INCOMPLETE"
    assert len(feed.reads) < 10
    assert EB.net_transfers(w.view(SINCE, now), SINCE)["net_usd"] is None


def test_a_duplicated_deposit_row_still_refuses_and_is_never_summed():
    p = pages_of(6)
    p[2] = p[2] + [dep("2026-11-20T00:45:00Z")]
    p[3] = p[3] + [dep("2026-11-20T00:45:00Z")]          # same row again
    w, now, _ = walk(Feed(p), pages=8)
    v = EB.net_transfers(w.view(SINCE, now), SINCE)
    assert v["why"] == "MONEY_MOVED_SINCE_BASELINE" and v["net_usd"] is None


def test_eof_is_still_the_only_completion():
    w, now, _ = walk(Feed(pages_of(9), eof=False), pages=8)
    assert w.view(SINCE, now)["by"] == "INCOMPLETE"


def test_max_pages_still_binds(monkeypatch):
    monkeypatch.setattr(EF, "MAX_PAGES", 5)
    feed = Feed(pages_of(9), eof=False)
    w, now, _ = walk(feed, pages=16)
    assert w.view(SINCE, now)["by"] == "INCOMPLETE" and len(feed.reads) == 5


# ------------------------------------- interrupted reads and retries
class Flaky(Feed):
    def __init__(self, pages, fail_on):
        super().__init__(pages)
        self.fail_on = dict(fail_on)          # page index -> failures left

    def _get(self, path):
        i = int(path.split("cursor=")[1]) if "cursor=" in path else 0
        if self.fail_on.get(i, 0) > 0:
            self.fail_on[i] -= 1
            self.reads.append(path)
            raise ConnectionError("reset")
        return super()._get(path)


def test_resume_retries_the_same_page_and_keeps_the_partial_walk():
    clean, nc, _ = walk(Feed(pages_of(30, with_dep_at=20)))
    feed = Flaky(pages_of(30, with_dep_at=20), {12: 2})
    w, now = EF.TransferWatch(), 1000.0
    while w.view(SINCE, now)["by"] == "NOT_READ_YET":
        now += 1
        w.step(feed, SINCE, now, pages=8, resume_on_error=True)
    v = w.view(SINCE, now)
    assert v["by"] == "END_OF_FEED" and v["pages"] == 30
    assert v["rows"] == clean.view(SINCE, nc)["rows"]       # no duplicates
    assert len(feed.reads) == 32               # 30 pages + 2 retries
    assert sum("cursor=12" in r for r in feed.reads) == 3
    #: backed off: 5 s, then 10 s (RESUME_BACKOFF_S doubling)
    assert now - 1000.0 >= EF.RESUME_BACKOFF_S * 3


def test_resume_backoff_escalates_and_is_capped_at_the_original():
    feed = Flaky(pages_of(10), {3: EF.RESUME_MAX_ERRORS})
    w, now, gaps = EF.TransferWatch(), 1000.0, []
    while w.view(SINCE, now)["by"] == "NOT_READ_YET" and now < 5000:
        now += 1
        before = len(feed.reads)
        w.step(feed, SINCE, now, pages=8, resume_on_error=True)
        if len(feed.reads) > before and w.page_errors:
            gaps.append(w.next_allowed - now)
    assert gaps == [min(EF.ERROR_BACKOFF_S, EF.RESUME_BACKOFF_S * 2 ** k)
                    for k in range(EF.RESUME_MAX_ERRORS)]
    assert max(gaps) <= EF.ERROR_BACKOFF_S
    assert w.view(SINCE, now)["by"] == "END_OF_FEED"


def test_the_default_path_still_backs_off_error_backoff_s():
    feed = Flaky(pages_of(10), {3: 1})
    w = EF.TransferWatch()
    w.step(feed, SINCE, 1000.0, pages=8)
    assert w.next_allowed == 1000.0 + EF.ERROR_BACKOFF_S == 1060.0
    assert w.progress(1000.0)["walking"] is False         # walk dropped


def test_resume_gives_up_after_the_limit_and_starts_over():
    feed = Flaky(pages_of(10), {5: EF.RESUME_MAX_ERRORS + 1})
    w, now = EF.TransferWatch(), 1000.0
    while w.view(SINCE, now)["by"] == "NOT_READ_YET" and now < 3000:
        now += 1
        w.step(feed, SINCE, now, pages=8, resume_on_error=True)
    assert w.view(SINCE, now)["by"] == "END_OF_FEED"
    #: the dropped walk's first five pages were read twice
    assert sum(r.endswith("activities") for r in feed.reads) == 2


def test_without_resume_an_error_still_drops_the_walk():
    feed = Flaky(pages_of(10), {5: 1})
    w = EF.TransferWatch()
    w.step(feed, SINCE, 1000.0, pages=8)
    assert w.progress(1000.0)["walking"] is False
    assert w.view(SINCE, 1000.0)["by"] == "NOT_READ_YET"


def test_a_walk_replaced_while_a_page_was_in_flight_discards_that_page():
    newer = SINCE + dt.timedelta(hours=1)
    w = EF.TransferWatch()
    inner = Feed(pages_of(2))

    class Racing(Feed):
        def _get(self, path):
            body = super()._get(path)
            if len(self.reads) == 2:
                w.step(inner, newer, 1000.5, pages=8)   # baseline moved
            return body
    outer = Racing(pages_of(10))
    w.step(outer, SINCE, 1000.0, pages=8)
    assert len(outer.reads) == 2               # stopped at the swap
    assert w.view(newer, 1000.5)["by"] == "END_OF_FEED"
    assert w.view(SINCE, 1000.5)["by"] == "NOT_READ_YET"


def test_refresh_and_stale_clocks_are_untouched():
    feed = Feed(pages_of(4))
    w, now, _ = walk(feed, pages=8)
    n = len(feed.reads)
    w.step(feed, SINCE, now + EF.REFRESH_S - 1, pages=8)
    assert len(feed.reads) == n                 # not before REFRESH_S
    assert w.view(SINCE, now + EF.STALE_S + 1)["by"] == "STALE"


def test_progress_reports_pace():
    w, now, _ = walk(Feed(pages_of(16)), pages=8)
    assert set(w.progress(now)) == {"walking", "pages_this_walk",
                                    "reads_completed", "backing_off_s",
                                    "last_error"}           # unchanged
    p = w.pace(now)
    assert p["last_walk_pages"] == 16 and p["last_walk_s"] is not None
    assert p["read_age_s"] == 0.0 and p["yields"] == 0


# --------------------------------------------------- the limiter
def old_before(lim, write):
    """The pre-change algorithm, for equivalence."""
    now = lim._now()
    lim.counts["demanded"] += 1
    if now < lim.cool_until:
        raise T.VenueThrottled("x")
    lim._refill()
    if write:
        lim.tokens = max(0.0, lim.tokens - 1.0)
        return
    if lim.tokens < 1.0:
        lim._sleep((1.0 - lim.tokens) / lim.rps)
        lim._refill()
    lim.tokens = max(0.0, lim.tokens - 1.0)


def test_single_threaded_pacing_is_unchanged():
    import random
    rnd = random.Random(3)
    plan = [(rnd.random() < 0.15, rnd.choice([0, 0.1, 0.3, 0.7, 2.0]))
            for _ in range(400)]

    def run(fn):
        clock = [0.0]
        sleeps = []
        lim = T.RateLimiter(rps=1.5, burst=4, now_fn=lambda: clock[0],
                            sleep_fn=lambda s: (s > 1e-6 and sleeps.append(round(s, 6)),
                                                clock.__setitem__(
                                                    0, clock[0] + s)))
        send_times = []
        for write, gap in plan:
            clock[0] += gap
            fn(lim, write)
            send_times.append(round(clock[0], 6))
        return sleeps, send_times
    assert run(old_before) == run(lambda l, w: l.before(write=w))


def test_spare_never_spends_or_waits():
    clock = [0.0]
    lim = T.RateLimiter(rps=1.5, burst=4, now_fn=lambda: clock[0],
                        sleep_fn=lambda s: pytest.fail("slept"))
    assert lim.spare(1.0) is True
    assert lim.counts["demanded"] == 0 and lim.tokens == 4.0
    for _ in range(3):
        lim.before(write=False)
    assert lim.spare(1.0) is False            # one token left: reserved
    lim.on_429()
    clock[0] += 1000
    assert lim.spare(1.0) is False            # a 429 is outstanding
    lim.on_success()
    assert lim.spare(1.0) is True


def test_limiter_bookkeeping_is_thread_safe():
    lim = T.RateLimiter(rps=1e6, burst=1e6)
    def hammer():
        for _ in range(5000):
            lim.before(write=False)
            lim.on_success()
    ths = [threading.Thread(target=hammer) for _ in range(4)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    m = lim.metrics()
    assert m["requests"] == m["demanded"] == 20000


# --------------------------------------------- the runner's gate and loop
def fake_runner(*, armed=False, live=0, pending=(), cooling=False,
                tokens=4.0):
    clock = [0.0]
    lim = T.RateLimiter(rps=1.5, burst=4, now_fn=lambda: clock[0],
                        sleep_fn=lambda s: None)
    lim.tokens = tokens
    if cooling:
        lim.cool_until = 10.0
    store = types.SimpleNamespace(live_order_count=lambda: live,
                                  pending_terminal=lambda: list(pending))
    tr = types.SimpleNamespace(armed=armed, limiter=lim)
    r = types.SimpleNamespace(transport=tr, store=store, stats=Counter())
    for name in ("equity_feed_may_fetch", "equity_feed_background_loop",
                 "equity_feed_bg_gate"):
        setattr(r, name, types.MethodType(getattr(R.Runner, name), r))
    return r


@pytest.mark.parametrize("kw,ok", [({}, True), ({"armed": True}, False),
                                   ({"live": 1}, False),
                                   ({"pending": ["x"]}, False),
                                   ({"cooling": True}, False),
                                   ({"tokens": 1.5}, False),
                                   ({"tokens": 2.0}, True)])
def test_trading_traffic_always_goes_first(kw, ok):
    assert fake_runner(**kw).equity_feed_may_fetch() is ok


def test_no_transport_or_a_broken_store_is_a_no():
    r = fake_runner()
    r.transport = None
    assert r.equity_feed_may_fetch() is False
    r = fake_runner()
    r.store = types.SimpleNamespace()
    assert r.equity_feed_may_fetch() is False


def test_background_loop_steps_the_walk_and_survives_errors(monkeypatch):
    monkeypatch.setattr(EB, "read_document",
                        lambda: {"state": "ON", "at_utc": SINCE})
    monkeypatch.setattr(R, "EQUITY_FEED_BG_STEP_S", 0.0)
    monkeypatch.setattr(R, "EQUITY_FEED_BG_MIN_PAGE_INTERVAL_S", 0.0)
    monkeypatch.setenv(R.EQUITY_FEED_PAGES_ENV, "8")
    feed = Feed(pages_of(20))
    feed.limiter = T.RateLimiter(rps=1e6, burst=1e6)
    feed.armed = False
    r = fake_runner()
    r.transport = feed
    w = EF.TransferWatch()
    r.equity_feed_background_loop(w, max_iterations=3)
    import time as _t
    assert w.view(SINCE, _t.time())["by"] == "END_OF_FEED"
    assert len(feed.reads) == 20
    monkeypatch.setattr(EB, "read_document",
                        lambda: (_ for _ in ()).throw(ValueError("x")))
    r.equity_feed_background_loop(w, max_iterations=2)
    assert r.stats["equity_feed_background_error:ValueError"] == 2


def test_background_loop_reads_nothing_while_armed(monkeypatch):
    monkeypatch.setattr(EB, "read_document",
                        lambda: {"state": "ON", "at_utc": SINCE})
    monkeypatch.setattr(R, "EQUITY_FEED_BG_STEP_S", 0.0)
    feed = Feed(pages_of(5))
    feed.limiter = T.RateLimiter(rps=1e6, burst=1e6)
    feed.armed = True
    r = fake_runner()
    r.transport = feed
    r.equity_feed_background_loop(EF.TransferWatch(), max_iterations=5)
    assert feed.reads == []


# --------------------------- budget and continuous freshness (MODELLED)
def simulate(*, background, pages, feed_pages=420, hours=3.0,
             main_burst=12, main_latency=0.15, main_idle=12.0,
             page_latency=0.5, seed=1, window_s=300.0, settle_burst=0,
             blocked_s=0.0, p_page_err=0.0, p_settle_429=0.0):
    """An event simulation of ONE publisher process sharing ONE RateLimiter
    (rps 1.5, burst 4) between the tick's own reads and the feed walk.

    CALIBRATED to the 2026-12-14 23:00Z heartbeat (807 requests in 1097 s =
    0.735/s; 425 of them waited, 0.5 s mean) and to the observed walk pace
    at two pages a tick (6-8 pages a minute, ~60 min for ~400 pages): each
    tick fires `main_burst` reads back to back at `main_latency`, then
    spends `main_idle` on everything else. In-tick mode reads its pages
    INSIDE the tick; background mode reads them on its own actor, every page
    gated by `spare(EQUITY_FEED_TOKEN_RESERVE)`, up to `pages` a step and
    EQUITY_FEED_BG_STEP_S between steps.

    CAMPAIGN CONDITIONS (all off by default, so the calibration above is
    untouched): every `window_s` the tick adds `settle_burst` reads back to
    back (settlement, fills, position refresh); with `p_settle_429` one of
    them draws a venue 429 from account-level contention (the lane and the
    watchdog share the account) and the whole process sits out the
    limiter's cool-off; for the first `blocked_s` of every window the
    publisher itself is treated as armed / holding live or pending orders,
    so the walker's gate refuses; each page read fails with `p_page_err`
    (counted as a 429 on the shared limiter) and is retried at its cursor
    ERROR_BACKOFF_S later."""
    import random
    rnd = random.Random(seed)
    t = [0.0]
    slept = [0.0]
    lim = T.RateLimiter(rps=1.5, burst=4, now_fn=lambda: t[0],
                        sleep_fn=lambda s: slept.__setitem__(0, slept[0] + s))
    busy = [0.0]

    class Tr(Feed):
        def _get(self, path):
            slept[0] = 0.0
            lim.before(write=False)
            busy[0] += slept[0] + page_latency
            if p_page_err and rnd.random() < p_page_err:
                lim.on_429()
                stats["page_429"] += 1
                raise RuntimeError("HTTP 429")
            return super()._get(path)
    stats = Counter()
    feed = Tr(pages_of(feed_pages))
    w = EF.TransferWatch()
    last_page = [-1e9]

    def gate(i):
        #: the walker WAITS out its interval (on its own thread)
        rest = R.EQUITY_FEED_BG_MIN_PAGE_INTERVAL_S - (t[0] - last_page[0])
        if rest > 0:
            t[0] += rest
            busy[0] += rest
        if blocked_s and (t[0] % window_s) < blocked_s:
            stats["gate_blocked"] += 1          # publisher armed / orders
            return False
        if not lim.spare(R.EQUITY_FEED_TOKEN_RESERVE):
            return False
        last_page[0] = t[0]
        return True
    end = hours * 3600
    main_next, bg_next = 0.0, (0.5 if background else float("inf"))
    left = main_burst
    main_waits, ages, first_done, next_sample = [], [], None, 0.0
    in_step = 0
    next_settle, settle_left, settle_waits = window_s, 0, []
    while min(main_next, bg_next) < end:
        #: state is constant between events: sample it up to the next one
        te = min(main_next, bg_next)
        while first_done is not None and next_sample < te:
            if next_sample >= first_done:
                v = w.view(SINCE, next_sample)
                ages.append(v.get("age_s") if v["by"] == "END_OF_FEED"
                            else None)
            next_sample += 10.0
        if main_next <= bg_next:
            t[0] = main_next
            cool = 0.0
            if t[0] < lim.cool_until:           # the tick sits out a 429
                cool = lim.cool_until - t[0]
                t[0] = lim.cool_until
            if settle_burst and t[0] >= next_settle:
                next_settle += window_s
                settle_left += settle_burst
                left += settle_burst
            slept[0] = 0.0
            lim.before(write=False)
            if settle_left and p_settle_429 and \
                    rnd.random() < p_settle_429 / settle_burst:
                lim.on_429()
                stats["settle_429"] += 1
            else:
                lim.on_success()
            main_waits.append(slept[0] + cool)
            if settle_left:
                settle_left -= 1
                settle_waits.append(slept[0] + cool)
            main_next = t[0] + slept[0] + main_latency
            left -= 1
            if left <= 0:
                left = max(1, int(round(rnd.gauss(main_burst, 2))))
                if not background:
                    t[0] = main_next
                    busy[0] = 0.0
                    w.step(feed, SINCE, t[0], pages=pages)
                    main_next += busy[0]
                main_next += max(0.5, rnd.gauss(main_idle, 2))
        else:
            t[0] = bg_next
            busy[0] = 0.0
            n = len(feed.reads)
            w.step(feed, SINCE, t[0], pages=1, may_continue=gate,
                   resume_on_error=True)
            fetched = len(feed.reads) > n
            in_step = in_step + 1 if fetched else 0
            if fetched and in_step < pages:
                bg_next = t[0] + busy[0]
            else:
                in_step = 0
                bg_next = t[0] + busy[0] + R.EQUITY_FEED_BG_STEP_S
        if first_done is None and w.reads:
            first_done = t[0]
            next_sample = first_done
    waited = [x for x in main_waits if x > 0]
    return {"main_waits": main_waits, "ages": ages, "first_done": first_done,
            "walk_s": w.last_walk_s, "reads": w.reads,
            "rps": lim.counts["requests"] / end,
            "waited_frac": len(waited) / max(1, len(main_waits)),
            "mean_wait": sum(main_waits) / max(1, len(main_waits)),
            "settle_waits": settle_waits, "stats": stats,
            "page_errors_total": lim.counts["http_429"]}


def test_the_model_reproduces_production_today():
    out = simulate(background=False, pages=2, hours=2.0)
    assert 0.6 <= out["rps"] <= 0.95
    assert 0.3 <= out["waited_frac"] <= 0.8
    assert 45 * 60 <= out["walk_s"] <= 75 * 60      # observed ~60 min
    assert None in out["ages"]                      # and it goes stale


def test_modelled_eight_pages_in_the_tick_is_still_not_enough():
    out = simulate(background=False, pages=8)
    assert None in out["ages"]


@pytest.mark.parametrize("kw", [{}, {"page_latency": 1.5},
                                {"page_latency": 0.2},
                                {"main_burst": 16}, {"feed_pages": 600}])
def test_modelled_background_8_pages_is_continuously_fresh(kw):
    out = simulate(background=True, pages=8, **kw)
    assert out["first_done"] is not None and out["first_done"] < 1800
    assert out["ages"] and None not in out["ages"]          # never stale
    assert max(out["ages"]) < EF.STALE_S - 120
    assert out["walk_s"] < EF.STALE_S - EF.REFRESH_S
    assert out["rps"] <= 1.5


#: CAMPAIGN CONDITIONS, 3 h (36 windows, i.e. a 24-window campaign with an
#: hour to spare). OBSERVED: publisher heartbeats through the 19:00Z live
#: BTC5m campaign showed armed False, 0 live / 0 pending orders and no new
#: 429; the walk itself was only ever paced by the tick. The scenarios below
#: are deliberately WORSE than that: settlement bursts every window, venue
#: 429s from account-level contention (the lane and the watchdog share the
#: account), failed pages, slow pages, a longer feed, and the publisher
#: itself armed / holding orders (the gate refuses) for part of every window.
CAMPAIGN = {
    "settle_bursts": dict(settle_burst=10),
    "settle_429s": dict(settle_burst=10, p_settle_429=0.05),
    "page_errors_1pct": dict(settle_burst=10, p_page_err=0.01),
    "publisher_orders_30s": dict(settle_burst=10, p_settle_429=0.05,
                                 p_page_err=0.01, blocked_s=30),
    "all_of_it_slow": dict(settle_burst=20, p_settle_429=0.2,
                           p_page_err=0.02, blocked_s=60, page_latency=1.0),
}


@pytest.mark.parametrize("seed", [1, 2, 3])
@pytest.mark.parametrize("name", sorted(CAMPAIGN))
def test_campaign_conditions_keep_the_read_continuously_fresh(name, seed):
    kw = CAMPAIGN[name]
    out = simulate(background=True, pages=8, seed=seed, **kw)
    assert out["first_done"] is not None and out["first_done"] < 1800
    assert out["ages"] and None not in out["ages"]          # never stale
    assert max(out["ages"]) < EF.STALE_S - 60
    assert out["rps"] <= 1.5            # the process ceiling, unchanged


@pytest.mark.parametrize("name", sorted(CAMPAIGN))
def test_campaign_conditions_barely_touch_the_tick(name):
    kw = dict(CAMPAIGN[name])
    kw.pop("feed_pages", None)
    base = simulate(background=True, pages=8, feed_pages=1, seed=4, **kw)
    walk = simulate(background=True, pages=8, seed=4, **kw)
    assert walk["mean_wait"] - base["mean_wait"] < 0.1
    sw = [sum(o["settle_waits"]) / max(1, len(o["settle_waits"]))
          for o in (base, walk)]
    assert sw[1] - sw[0] < 0.1          # the settlement burst, too


def test_the_envelope_is_the_feed_length_under_every_stress_at_once():
    """Where it stops holding, stated rather than hidden: with every stress
    above at once, a feed of ~600 pages (today ~420) walks for longer than
    STALE_S - REFRESH_S. Stale is fail-closed (EQUITY_TRANSFERS_NOT_ESTABLISHED
    refuses new exposure); `pace.last_walk_s` in the heartbeat is the number
    to watch against that 1200 s."""
    out = simulate(background=True, pages=8, seed=1, feed_pages=600,
                   **CAMPAIGN["all_of_it_slow"])
    assert out["walk_s"] > EF.STALE_S - EF.REFRESH_S
    assert None in out["ages"]


def test_the_old_flat_retry_would_not_have_held_under_campaign_errors(
        monkeypatch):
    """The reason RESUME_BACKOFF_S exists: with a flat ERROR_BACKOFF_S per
    failed page, page errors alone push a walk past STALE_S - REFRESH_S."""
    monkeypatch.setattr(EF, "RESUME_BACKOFF_S", EF.ERROR_BACKOFF_S)
    stale = 0
    for seed in (1, 2, 3):
        out = simulate(background=True, pages=8, seed=seed,
                       settle_burst=10, p_page_err=0.02, page_latency=1.0)
        stale += sum(a is None for a in out["ages"])
    assert stale > 0


def test_modelled_background_walk_barely_touches_the_tick():
    base = simulate(background=True, pages=8, feed_pages=1, hours=2.0)
    walk = simulate(background=True, pages=8, hours=2.0)
    assert walk["mean_wait"] - base["mean_wait"] < 0.1
    assert walk["waited_frac"] - base["waited_frac"] < 0.15


def test_the_background_walker_has_its_own_page_ceiling(monkeypatch):
    clock = [100.0]
    waited = []
    monkeypatch.setattr(R.time, "monotonic", lambda: clock[0])

    def sleep(s):
        waited.append(round(s, 6))
        clock[0] += s
    monkeypatch.setattr(R.time, "sleep", sleep)
    r = fake_runner()
    assert r.equity_feed_bg_gate() is True and waited == []
    clock[0] += R.EQUITY_FEED_BG_MIN_PAGE_INTERVAL_S / 4
    assert r.equity_feed_bg_gate() is True
    assert waited == [round(R.EQUITY_FEED_BG_MIN_PAGE_INTERVAL_S * 3 / 4, 6)]
    r.transport.armed = True
    clock[0] += 10
    assert r.equity_feed_bg_gate() is False


def test_a_stop_request_ends_the_interval_wait():
    r = fake_runner()
    r._equity_bg_last_page_t = R.time.monotonic()
    r._equity_bg_stop = threading.Event()
    r._equity_bg_stop.set()
    assert r.equity_feed_bg_gate() is False


def test_modelled_walker_rate_stays_under_its_ceiling():
    out = simulate(background=True, pages=8, main_burst=1, main_idle=60.0,
                   hours=1.0)
    #: with the tick nearly idle the bucket would allow 1.5/s; the walker
    #: takes at most 1/EQUITY_FEED_BG_MIN_PAGE_INTERVAL_S
    assert out["rps"] <= 1.0 / R.EQUITY_FEED_BG_MIN_PAGE_INTERVAL_S + 0.05


# ------------------------------------------------ the tick's own path
class LimFeed(Feed):
    """A feed whose every page goes through the transport's limiter."""

    def _get(self, path):
        self.limiter.before(write=False)
        return super()._get(path)


def tick_runner(monkeypatch, feed, **env):
    monkeypatch.setattr(EB, "read_document",
                        lambda: {"state": "ON", "at_utc": SINCE})
    for k in (R.EQUITY_FEED_PAGES_ENV, R.EQUITY_FEED_BACKGROUND_ENV):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    r = fake_runner()
    feed.limiter, feed.armed = r.transport.limiter, False
    r.transport = feed
    for name in ("maybe_watch_equity_transfers",
                 "ensure_equity_feed_background"):
        setattr(r, name, types.MethodType(getattr(R.Runner, name), r))
    return r


def test_default_tick_reads_exactly_two_pages_ungated(monkeypatch):
    feed = Feed(pages_of(10))
    r = tick_runner(monkeypatch, feed)
    r.transport.armed = True        # the original path never asked
    r.maybe_watch_equity_transfers(1000.0)
    assert len(feed.reads) == 2
    assert getattr(r, "_equity_bg_thread", None) is None


def test_in_tick_extra_pages_are_gated_and_time_boxed(monkeypatch):
    feed = LimFeed(pages_of(30))
    r = tick_runner(monkeypatch, feed,
                    **{R.EQUITY_FEED_PAGES_ENV: "8"})
    feed.limiter.tokens = 4.0
    r.maybe_watch_equity_transfers(1000.0)
    #: tokens 4 -> two base pages take 2, the third needs 1 + reserve 1
    assert len(feed.reads) == 3
    feed2 = LimFeed(pages_of(30))
    r2 = tick_runner(monkeypatch, feed2, **{R.EQUITY_FEED_PAGES_ENV: "8"})
    feed2.limiter = T.RateLimiter(rps=1e6, burst=1e6)
    clock = [0.0]

    def mono():
        clock[0] += 1.0
        return clock[0]
    monkeypatch.setattr(R.time, "monotonic", mono)
    r2.maybe_watch_equity_transfers(1000.0)
    #: two base pages, then the 2 s budget is spent
    assert 2 <= len(feed2.reads) < 8


def test_in_tick_extra_pages_stop_while_armed(monkeypatch):
    feed = Feed(pages_of(30))
    r = tick_runner(monkeypatch, feed, **{R.EQUITY_FEED_PAGES_ENV: "8"})
    feed.limiter = T.RateLimiter(rps=1e6, burst=1e6)
    feed.armed = True
    r.maybe_watch_equity_transfers(1000.0)
    assert len(feed.reads) == 2            # the base pages only


def test_background_mode_takes_the_walk_off_the_tick(monkeypatch):
    feed = Feed(pages_of(30))
    r = tick_runner(monkeypatch, feed,
                    **{R.EQUITY_FEED_BACKGROUND_ENV: "1"})
    started = []
    r.equity_feed_background_loop = (lambda w, max_iterations=None:
                                     started.append(w))
    r.maybe_watch_equity_transfers(1000.0)
    r._equity_bg_thread.join(2)
    assert len(started) == 1 and feed.reads == []
    r.maybe_watch_equity_transfers(1001.0)       # thread finished: restart
    r._equity_bg_thread.join(2)
    assert len(started) == 2 and feed.reads == []
