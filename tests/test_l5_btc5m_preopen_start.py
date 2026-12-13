"""Split start-up: pre-open preparation + fresh at-open validation.

L5_BTC5M_PREOPEN_START=ON moves everything that does not need an open
market before the window open, and runs only a fresh, cheap validation at
the open before the arm. Default OFF is the unchanged start-up.

Offline and deterministic against the runner's scripted venue and a fake
clock (each fake venue read costs one 0.25 s fake sleep). Mechanism only:
nothing here is evidence about the real venue's latency.
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_runner as RUN
from src import l5_pmus_transport as TP
from tests import test_l5_btc5m_runner as TR
from tests.test_l5_btc5m_runner import M, WS

UTC = dt.timezone.utc
READ_S = 0.25          # simulated venue round trip per at-open read


class PreopenVenue(TR.LiveVenue):
    """The scripted venue plus the two split-start transport halves."""

    def __init__(self, clock, *, state_fn=None, slug=M, confirm_reads=4,
                 confirm_raises=None, **kw):
        super().__init__(clock, **kw)
        # before the open the venue reads CLOSED; from the open, OPEN
        self.state_fn = state_fn or (
            lambda t: "MARKET_STATE_OPEN" if t >= 0 else
            "MARKET_STATE_CLOSED")
        self.slug = slug
        self.confirm_reads = confirm_reads
        self.confirm_raises = confirm_raises
        self.calls = []
        self.preopen_report = None
        self.preflight_report = None

    def _t(self):
        return self.clock() - WS.timestamp()

    def preflight(self):                       # the unchanged full path
        self.calls.append(("full", round(self._t(), 2)))
        if not self.state_fn(self._t()).endswith("_OPEN"):
            self.pf = "FAILED"
            self.preflight_report = {"preflight": "FAILED", "checks": [
                {"check": "market_open_tradable", "passed": False}]}
            raise TP.PreflightFailed("{}")
        self.pf = "PASSED"
        return super().preflight()

    def preflight_preopen(self):
        self.calls.append(("preopen", round(self._t(), 2)))
        self.preopen_report = {"preflight": "PREOPEN_PASSED",
                               "market_slug": M, "t": self.clock()}
        return self.preopen_report

    def preflight_open_confirm(self, *, max_preopen_age_s):
        self.calls.append(("confirm", round(self._t(), 2)))
        for _ in range(self.confirm_reads):
            self.clock.sleep(READ_S)
        if self.confirm_raises is not None:
            raise self.confirm_raises
        checks = [
            {"check": "market_slug_matches", "passed": self.slug == M},
            {"check": "market_open_tradable",
             "passed": self.state_fn(self._t()).endswith("_OPEN")},
            {"check": "preopen_report_fresh_for_this_market",
             "passed": self.clock() - self.preopen_report["t"]
             <= max_preopen_age_s}]
        ok = all(c["passed"] for c in checks)
        self.pf = "PASSED" if ok else "FAILED"
        self.preflight_report = {"preflight": self.pf, "checks": checks}
        if not ok:
            raise TP.PreflightFailed(json.dumps(self.preflight_report))
        return self.preflight_report


class SplitBook(TR.MirrorAuthBook):
    """The authenticated socket, with a PER-MARKET update counter.

    `advance_after_open=False` models a book stuck on what it had before the
    open (no frame for this market since)."""

    def __init__(self, quote, clock, *, advance_after_open=True,
                 subscribed=True, stale_age=None):
        super().__init__(quote)
        self.clock, self.adv, self.sub = clock, advance_after_open, subscribed
        self.n = {M: 2}                     # pre-open frames for M
        self.stale_age = stale_age

    def window_report(self, slug):
        if slug not in self.n:
            return {}
        if self.adv and self.clock() >= WS.timestamp():
            self.n[slug] += 1
        return {"slug": slug, "book_updates": self.n[slug],
                "subscribed_before_open": self.sub}

    def snapshot(self, slug):
        s = super().snapshot(slug)
        if self.stale_age is not None:
            s["book_updates"] = "7"
            s["stream_age_s"] = str(self.stale_age)
        return s


def rig_for(tmp_path, monkeypatch, *, flag="ON", start_at=-40.0,
            book_kw=None, venue_kw=None, **rig_kw):
    if flag is None:
        monkeypatch.delenv(RUN.PREOPEN_START_ENV, raising=False)
    else:
        monkeypatch.setenv(RUN.PREOPEN_START_ENV, flag)
    rig = TR.Rig(tmp_path, monkeypatch, **rig_kw)
    rig.venue = v = PreopenVenue(rig.clock, **(venue_kw or {}))
    rig.ex.t = v if hasattr(rig.ex, "t") else None
    rig.clock.t = WS.timestamp() + start_at
    rig.session.t = v
    # the executor sends through the transport it was built with
    for name in ("transport", "t", "venue"):
        if getattr(rig.ex, name, None) is not None and \
                isinstance(getattr(rig.ex, name), TR.LiveVenue):
            setattr(rig.ex, name, v)
    v.ws_book = SplitBook(lambda: rig.book(rig.clock() - WS.timestamp()),
                          rig.clock, **(book_kw or {}))
    return rig


def flip_after_open(rig, attr, before, after):
    orig = getattr(rig.session, attr)

    def f(*a, **k):
        return before(*a, **k) if rig.clock() < WS.timestamp() \
            else after(*a, **k)
    setattr(rig.session, attr, f)
    return orig


# ----------------------------------------------------------------- 1
def test_arms_within_bound_after_open_and_nothing_before(tmp_path,
                                                         monkeypatch):
    rig = rig_for(tmp_path, monkeypatch)
    st = rig.session.start()
    v = rig.venue
    assert st["start_mode"] == "PREOPEN", st.get("preopen")
    assert st["transport_armed"] is True and st["preflight"] == "PASSED"
    # preparation ran before the open, the confirmation at/after it
    kinds = dict(v.calls)
    assert kinds["preopen"] == -RUN.PREOPEN_LEAD_S
    assert kinds["confirm"] >= 0.0
    assert "full" not in kinds
    # nothing submitted by start-up
    assert v.sent == []
    lat = st["open_latency_s"]["armed"]
    # simulated: 4 venue reads x 0.25 s at the open, plus the book look
    assert 0.0 <= lat <= 1.5, lat
    print("SIMULATED_OPEN_TO_ARMED_S", lat)


def test_full_session_reports_latency_milestones(tmp_path, monkeypatch):
    rig = rig_for(tmp_path, monkeypatch, fill_at={1.5: ("v1", "0.05")})
    rep = rig.session.run()
    assert rep["transport_armed"] is True
    marks = [e for e in rig.session.events
             if e["kind"] == "L5_BTC5M_OPEN_LATENCY"]
    names = [e["milestone"] for e in marks]
    assert names[:2] == ["first_submit", "first_ack"]
    lat = marks[-1]["latency_s"]
    assert lat["armed"] <= lat["first_submit"] <= lat["first_ack"]
    assert lat["first_submit"] < 8.0       # baseline live: ~8 s
    first_sent = min(e["utc"] for e in rig.session.events
                     if e["kind"] == "L5_BTC5M_STEP" and e.get("placed"))
    assert first_sent >= WS.isoformat()
    print("SIMULATED_LATENCY_S", lat)


# ----------------------------------------------------------------- 2
def test_market_still_closed_at_open_never_arms(tmp_path, monkeypatch):
    rig = rig_for(tmp_path, monkeypatch, venue_kw={
        "state_fn": lambda t: "MARKET_STATE_CLOSED"})
    st = rig.session.start()
    assert st["transport_armed"] is False and rig.venue.armed is False
    assert st["start_mode"] == "FULL_FALLBACK"
    assert st["preopen"]["fallback"] == "AT_OPEN_PREFLIGHT_FAILED"


def test_wrong_slug_at_open_stays_unarmed_without_fallback(tmp_path,
                                                           monkeypatch):
    rig = rig_for(tmp_path, monkeypatch,
                  venue_kw={"slug": "cpc-btc-updown-5m-2026-11-11-1205z"})
    st = rig.session.start()
    assert st["transport_armed"] is False and rig.venue.armed is False
    assert st["start_mode"] == "PREOPEN"
    assert st["preopen"]["refused"] == "MARKET_IDENTITY"
    assert "full" not in dict(rig.venue.calls)


def test_misaligned_window_is_not_prepared(tmp_path, monkeypatch):
    rig = rig_for(tmp_path, monkeypatch)
    rig.session.bounds_fn = lambda m: None     # venue window != slug's
    st = rig.session.start()
    assert st["start_mode"] == "FULL_FALLBACK"
    assert st["preopen"]["fallback"] == "WINDOW_BOUNDS_UNKNOWN"
    assert "preopen" not in dict(rig.venue.calls)


# ----------------------------------------------------------------- 3
def test_stale_previous_window_book_never_arms_split_path(tmp_path,
                                                          monkeypatch):
    rig = rig_for(tmp_path, monkeypatch,
                  book_kw={"advance_after_open": False})
    st = rig.session.start()
    assert st["start_mode"] == "FULL_FALLBACK"
    assert st["preopen"]["fallback"] == "BOOK_NOT_FRESH_AT_OPEN"
    assert "confirm" not in dict(rig.venue.calls)


def test_stale_book_gives_book_unusable_and_no_submit(tmp_path,
                                                      monkeypatch):
    rig = rig_for(tmp_path, monkeypatch, book_kw={"stale_age": 120})
    rep = rig.session.run()
    steps = [e for e in rig.session.events if e["kind"] == "L5_BTC5M_STEP"]
    assert steps and all(not e.get("placed") for e in steps)
    assert rig.venue.sent == [] and rep["submitted"] == 0


# ----------------------------------------------------------------- 4
@pytest.mark.parametrize("what", ["halt", "loss_room", "risk", "readiness"])
def test_change_between_preopen_and_open_leaves_unarmed(tmp_path,
                                                        monkeypatch, what):
    rig = rig_for(tmp_path, monkeypatch)
    s = rig.session
    if what == "halt":
        s.halt_fn = lambda: ({"ok": True} if rig.clock() < WS.timestamp()
                             else {"ok": False, "reason": "WATCHDOG"})
        want = "SHARED_HALT:WATCHDOG"
    elif what == "loss_room":
        s.risk_fn = lambda now, own: dict(TR.ok_risk(now, own),
                                          loss_room_usd="0")
        want = "LOSS_ROOM_EXHAUSTED"
    elif what == "risk":
        s.risk_fn = lambda now, own: {"ok": False,
                                      "reason": "DAILY_LOSS_HALT"}
        want = "ACCOUNT_RISK:DAILY_LOSS_HALT"
    else:
        flip_after_open(rig, "_readiness",
                        lambda: {"ready": True, "blockers": []},
                        lambda: {"ready": False, "blockers": [
                            "campaign_approval_window_closed",
                            "submission_budget_exhausted"]})
        want = "NOT_READY_AT_OPEN"
    st = s.start()
    assert st["start_mode"] == "PREOPEN"
    assert st["transport_armed"] is False and rig.venue.armed is False
    assert st["preopen"]["refused"] == want
    assert rig.venue.sent == []


# ----------------------------------------------------------------- 5
def test_restart_mid_window_takes_full_path(tmp_path, monkeypatch):
    rig = rig_for(tmp_path, monkeypatch, start_at=30.0)
    st = rig.session.start()
    assert st["start_mode"] == "FULL_FALLBACK"
    assert st["preopen"]["fallback"] == "LATE_START_OR_RESTART"
    assert st["transport_armed"] is True
    assert [k for k, _ in rig.venue.calls] == ["full"]


def test_slow_unavailable_venue_at_open_falls_back(tmp_path, monkeypatch):
    rig = rig_for(tmp_path, monkeypatch, venue_kw={
        "confirm_reads": 40, "confirm_raises": TimeoutError("venue")})
    st = rig.session.start()
    assert st["start_mode"] == "FULL_FALLBACK"
    assert st["preopen"]["fallback"] == "AT_OPEN_PREFLIGHT_FAILED"
    # the full path re-did everything fresh, after the slow confirm
    assert [k for k, _ in rig.venue.calls] == ["preopen", "confirm", "full"]
    assert dict(rig.venue.calls)["full"] >= 10.0


@pytest.mark.parametrize("start_at,mode", [
    (-RUN.PREOPEN_MIN_LEAD_S, "PREOPEN"),
    (-RUN.PREOPEN_MIN_LEAD_S + 0.01, "FULL_FALLBACK"),
    (0.0, "FULL_FALLBACK")])
def test_clock_at_open_boundary(tmp_path, monkeypatch, start_at, mode):
    rig = rig_for(tmp_path, monkeypatch, start_at=start_at)
    st = rig.session.start()
    assert st["start_mode"] == mode
    assert st["transport_armed"] is True
    calls = dict(rig.venue.calls)
    if mode == "PREOPEN":
        assert calls["confirm"] >= 0.0         # never before the open
    assert rig.venue.sent == []


# ----------------------------------------------------------------- 6
def _strike_missing_steps(tmp_path, monkeypatch, flag):
    rig = rig_for(tmp_path, monkeypatch, flag=flag)
    rig.session.p_fn = lambda m, ws, now: {
        "ok": False, "reason": "STRIKE_NOT_FETCHED_YET"}
    rig.session.run()
    return rig, [e for e in rig.session.events
                 if e["kind"] == "L5_BTC5M_STEP"]


def test_strike_missing_decisions_unchanged_by_split_start(tmp_path,
                                                           monkeypatch):
    """Strike-dependent logic is untouched: with no strike every step runs
    on p_up None (book-priced), the p_up-dependent entry refuses exactly as
    on the baseline start, and the decisions match the flag-OFF run."""
    on, s_on = _strike_missing_steps(tmp_path / "on", monkeypatch, "ON")
    off, s_off = _strike_missing_steps(tmp_path / "off", monkeypatch, None)
    assert on.session.events[0]["start_mode"] == "PREOPEN"
    assert s_on and all(e.get("p_up") is None for e in s_on)
    assert all(e.get("p_source") in (None, "BOOK") for e in s_on)
    # this rig's only entry needs p_up: it refuses, it never fakes one
    assert on.venue.sent == [] and off.venue.sent == []
    assert {(e["action"], e["why"]) for e in s_on} == \
        {(e["action"], e["why"]) for e in s_off}
    # and the same rig WITH a strike does trade after a split start
    rig = rig_for(tmp_path / "p", monkeypatch)
    assert rig.session.run()["submitted"] > 0


# ----------------------------------------------------------------- 7
def _run_events(tmp_path, monkeypatch, flag, plain_transport):
    rig = TR.Rig(tmp_path, monkeypatch, fill_at={12.0: ("v1", "0.05")})
    if flag is None:
        monkeypatch.delenv(RUN.PREOPEN_START_ENV, raising=False)
    else:
        monkeypatch.setenv(RUN.PREOPEN_START_ENV, flag)
    if not plain_transport:
        # give the plain venue the split halves; OFF must never call them
        def boom(*a, **k):
            raise AssertionError("split path used with the flag OFF")
        type(rig.venue).preflight_preopen = boom
        type(rig.venue).preflight_open_confirm = boom
    try:
        rep = rig.session.run()
    finally:
        for n in ("preflight_preopen", "preflight_open_confirm"):
            if n in vars(type(rig.venue)):
                delattr(type(rig.venue), n)
    return rep, rig.session.events


@pytest.mark.parametrize("flag", [None, "", "on", "1", "YES"])
def test_flag_off_is_baseline(tmp_path, monkeypatch, flag):
    base, ev0 = _run_events(tmp_path / "a", monkeypatch, None, True)
    rep, ev1 = _run_events(tmp_path / "b", monkeypatch, flag, False)

    def norm(evs):
        return [json.dumps({k: v for k, v in e.items()},
                           sort_keys=True, default=str)
                .replace(str(tmp_path / "a"), "R")
                .replace(str(tmp_path / "b"), "R") for e in evs]
    assert norm(ev1) == norm(ev0)
    st = [e for e in ev1 if e["kind"] == "L5_BTC5M_START"][0]
    assert "start_mode" not in st and "preopen" not in st
    assert not [e for e in ev1 if e["kind"] == "L5_BTC5M_OPEN_LATENCY"]
    assert RUN.preopen_start_on() is False


# ----------------------------------------------------------------- 8
# the real transport halves, against stubbed venue reads
class StubT(TP.PmusTransport):
    def __init__(self, clock, state="MARKET_STATE_CLOSED", slug=M,
                 oo=(), book_ok=True):
        super().__init__(market_slug=M, series="BTC5M",
                         now_fn=lambda: dt.datetime.fromtimestamp(
                             clock(), UTC))
        self.state, self.slug, self.oo = state, slug, list(oo)
        self.ws_book = type("B", (), {
            "readiness": lambda _s, slug, age: {
                "ok": book_ok, "slug": slug,
                "reason": None if book_ok else "STALE",
                "book_updates": 3}})()

    def account(self):
        return {"ok": 1}

    def account_binding(self, acct):
        return {"bound": True}

    def market(self, slug):
        return {"slug": self.slug, "seriesSlug": TP.BTC5M_SERIES,
                "state": self.state, "orderPriceMinTickSize": "0.01",
                "orderMinQuantity": "0.01"}

    def positions(self):
        return []

    def open_orders(self):
        return list(self.oo)

    def _managed_lane_ids(self):
        return set(), []


@pytest.fixture
def creds(monkeypatch):
    monkeypatch.setattr(TP.Q1, "has_credentials", lambda: True)


def test_transport_preopen_never_enables_arm(creds):
    c = TR.Clock(WS.timestamp() - 20)
    t = StubT(c)
    pre = t.preflight_preopen()
    assert pre["preflight"] == "PREOPEN_PASSED"
    assert t.preflight_report is None
    with pytest.raises(Exception):
        t.arm()


def test_transport_confirm_passes_only_when_open_and_fresh(creds,
                                                           monkeypatch):
    c = TR.Clock(WS.timestamp() - 20)
    t = StubT(c)
    t.preflight_preopen()
    c.t = WS.timestamp()
    with pytest.raises(TP.PreflightFailed):     # still CLOSED
        t.preflight_open_confirm()
    assert t.preflight_report["preflight"] == "FAILED"
    t.preflight_preopen()
    t.state = "MARKET_STATE_OPEN"
    rep = t.preflight_open_confirm()
    assert rep["preflight"] == "PASSED" and rep["mode"] == "AT_OPEN_CONFIRM"


@pytest.mark.parametrize("case", ["slug", "unopened", "book", "orders",
                                  "stale_preopen", "no_preopen"])
def test_transport_confirm_refuses(creds, case):
    c = TR.Clock(WS.timestamp() - 20)
    t = StubT(c, state="MARKET_STATE_OPEN")
    if case != "no_preopen":
        t.preflight_preopen()
    c.t = WS.timestamp()
    if case == "slug":
        t.slug = "cpc-btc-updown-5m-2026-11-11-1205z"
    elif case == "unopened":
        t.state = "MARKET_STATE_UNOPENED"
    elif case == "book":
        t.ws_book = type("B", (), {"readiness": lambda _s, s, a: {
            "ok": False, "reason": "STALE"}})()
    elif case == "orders":
        t.oo = [{"id": "foreign"}]
    elif case == "stale_preopen":
        c.t = WS.timestamp() + 120
    with pytest.raises(TP.PreflightFailed):
        t.preflight_open_confirm()
    assert t.preflight_report["preflight"] == "FAILED"
    assert t.armed is False
