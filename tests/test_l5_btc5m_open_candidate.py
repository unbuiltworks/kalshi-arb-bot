"""OPENING CANDIDATE (2026-12-16; every switch DEFAULT OFF):

  L5_BTC5M_OPEN_MIN_DELAY_S        minimum entry delay of the opening
  L5_BTC5M_OPEN_MAX_SPREAD_TICKS   fresh, tight opening book (+ _MAX_BOOK_AGE_S)
  L5_BTC5M_FB_FAST_CANCEL_CONFIRM  the opening taker recovery proceeds in the
                                   wake that CONFIRMS its light-leg cancel
  L5_BTC5M_OPEN_ATTRIBUTION        log only

Pure decision functions (src/l5_btc5m_maker_hybrid.py) and scenarios on the
production runner + executor over the simulated venue (the Win-Win seed
controller with its opening taker recovery, as deployed: cap 1.15 all-in,
0.08 allowance, one taker, 20 s / 3 ticks). Offline and SIMULATED on an
exact clock with zero request time: mechanism evidence, never venue,
latency or profit evidence.
"""
from __future__ import annotations

import functools
from decimal import Decimal as D

import pytest

from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_execution as T5
from tests import test_l5_btc5m_runner as TR
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as W
from tests.btc5m_opening_trace import opening_trace

DELAY, SPREAD, AGE = (MH.OPEN_MIN_DELAY_ENV, MH.OPEN_MAX_SPREAD_ENV,
                      MH.OPEN_MAX_BOOK_AGE_ENV)
FAST, ATTR = MH.FB_FAST_CONFIRM_ENV, MH.OPEN_ATTRIBUTION_ENV
WAIT, MOVE = MH.OPEN_PATIENT_WAIT_ENV, MH.OPEN_MOVE_FROM_FILL_ENV
NEW = (DELAY, SPREAD, AGE, FAST, ATTR, WAIT, MOVE)
UP, DOWN = "UP", "DOWN"
#: the deployed opening taker recovery terms (unchanged by this candidate)
TERMS = W.terms("1.15", "0.08")
GOLD = P.FX["golden_switch_unset_a6ab5825"]


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    for k in NEW + (LAT.EVENT_LOOP_ENV, LAT.EVENT_LOOP_MIN_INTERVAL_ENV,
                    LAT.EVENT_LOOP_HEARTBEAT_ENV):
        monkeypatch.delenv(k, raising=False)


def book(bid, ask, age=0.1):
    return {"bid": bid, "ask": ask, "age_s": age}


# ====================================================================
# 1. pure decision functions
# ====================================================================
class TestConfig:

    def test_unset_is_none(self):
        assert MH.open_gate_config({}) is None
        assert MH.open_gate({}.get("x"), 0, book("0.5", "0.9")) is None
        assert MH.open_candidate_doc({}) is None
        assert not MH.fb_fast_confirm_on({}) and not MH.open_attribution_on({})

    def test_zero_delay_is_off(self):
        assert MH.open_gate_config({DELAY: "0"}) is None
        assert MH.open_gate_config({DELAY: " "}) is None

    @pytest.mark.parametrize("raw", ["x", "-1", "30.5", "31", "nan", "inf",
                                     "1e9", "ten"])
    def test_unreadable_delay_is_off_and_named(self, raw):
        c = MH.open_gate_config({DELAY: raw})
        assert c["min_delay_s"] == 0 and c["invalid"] == [DELAY]
        assert MH.open_gate(c, 0, book("0.5", "0.9")) is None
        assert MH.open_candidate_doc({DELAY: raw})["invalid"] == [DELAY]

    @pytest.mark.parametrize("raw", ["0", "21", "2.5", "-2", "x", "1e1"])
    def test_unreadable_spread_is_off_and_named(self, raw):
        c = MH.open_gate_config({SPREAD: raw})
        assert c["max_spread_ticks"] is None and c["invalid"] == [SPREAD]
        assert MH.open_gate(c, 0, book("0.5", "0.9")) is None

    def test_valid_values(self):
        c = MH.open_gate_config({DELAY: "10", SPREAD: "2"})
        assert c == {"min_delay_s": D("10"), "max_spread_ticks": 2,
                     "max_book_age_s": D("3.0"), "invalid": [],
                     "quiet_confirm": False}
        assert MH.open_gate_config({DELAY: "7.5"})["min_delay_s"] == D("7.5")
        assert MH.open_gate_config({DELAY: "30"})["min_delay_s"] == D("30")
        c = MH.open_gate_config({SPREAD: "2", AGE: "1"})
        assert c["max_book_age_s"] == D("1")

    @pytest.mark.parametrize("raw", ["0.1", "3.1", "x"])
    def test_unreadable_age_keeps_the_default_bound(self, raw):
        c = MH.open_gate_config({SPREAD: "2", AGE: raw})
        assert c["max_book_age_s"] == D("3.0") and c["invalid"] == [AGE]

    def test_the_switches_are_independent(self):
        c = MH.open_gate_config({DELAY: "x", SPREAD: "2"})
        assert c["min_delay_s"] == 0 and c["max_spread_ticks"] == 2
        c = MH.open_gate_config({DELAY: "10", SPREAD: "x"})
        assert c["min_delay_s"] == 10 and c["max_spread_ticks"] is None
        #: the age bound is only read with the spread gate
        assert MH.open_gate_config({AGE: "1"}) is None

    def test_only_the_exact_spelling_enables_the_on_switches(self):
        for v in ("on", "YES", "1", " ON", "true"):
            assert not MH.fb_fast_confirm_on({FAST: v})
            assert not MH.open_attribution_on({ATTR: v})
            assert MH.open_candidate_doc({FAST: v})["invalid"] == [FAST]
        assert MH.fb_fast_confirm_on({FAST: "ON"})
        assert MH.open_attribution_on({ATTR: "ON"})

    def test_the_config_line(self):
        d = MH.open_candidate_doc({DELAY: "10", SPREAD: "2", AGE: "1",
                                   FAST: "ON"})
        #: set-but-inert reporting: nothing here enables an opening recovery
        assert set(d.pop("inert")) == {FAST}
        assert d.pop("open_book_quiet_confirm") is False
        assert d == {"open_min_delay_s": "10", "open_max_spread_ticks": 2,
                     "open_max_book_age_s": "1",
                     "fb_fast_cancel_confirm": True,
                     "open_attribution": False, "open_patient_wait_s": None,
                     "open_move_from_fill": False, "invalid": []}


class TestGate:
    BOTH = {"min_delay_s": D("10"), "max_spread_ticks": 2,
            "max_book_age_s": D("1"), "invalid": []}

    def g(self, t, bk, **kw):
        return MH.open_gate(dict(self.BOTH, **kw), t, bk)

    def test_spread_ticks(self):
        assert MH.spread_ticks(book("0.50", "0.52")) == 2
        assert MH.spread_ticks(book("0.50", "0.51")) == 1
        assert MH.spread_ticks(book("0.10", "0.49")) == 39
        #: a fraction of a tick never passes as the lower integer
        assert MH.spread_ticks(book("0.50", "0.525")) == 3
        for bad in (book(None, "0.5"), book("0.5", None), book("0.6", "0.5"),
                    book("0", "0.5"), book("0.5", "1"), None, {}):
            assert MH.spread_ticks(bad) is None

    def test_delay(self):
        ok = book("0.50", "0.52")
        assert self.g(0, ok)["hold"] == MH.HELD_MIN_DELAY
        assert self.g("9.99", ok)["hold"] == MH.HELD_MIN_DELAY
        assert self.g(10, ok)["hold"] is None
        assert self.g(89.9, ok)["hold"] is None
        #: unreadable time with the delay on holds (fail closed)
        assert self.g(None, ok)["hold"] == MH.HELD_TIME
        assert self.g("x", ok)["hold"] == MH.HELD_TIME

    def test_the_delay_is_checked_before_the_spread(self):
        assert self.g(3, book("0.40", "0.60"))["hold"] == MH.HELD_MIN_DELAY

    def test_spread(self):
        assert self.g(10, book("0.50", "0.53"))["hold"] == MH.HELD_SPREAD
        assert self.g(10, book("0.50", "0.52"))["hold"] is None
        assert self.g(10, book("0.50", "0.51"))["hold"] is None
        d = self.g(10, book("0.10", "0.49"))
        assert d["hold"] == MH.HELD_SPREAD and d["spread_ticks"] == 39

    def test_freshness(self):
        assert self.g(10, book("0.50", "0.52", 1.0))["hold"] is None
        assert self.g(10, book("0.50", "0.52", 1.01))["hold"] == MH.HELD_STALE
        assert self.g(10, book("0.50", "0.52", None))["hold"] == MH.HELD_STALE
        assert self.g(10, book("0.50", "0.52", -1))["hold"] == MH.HELD_STALE
        assert self.g(10, book(None, None))["hold"] == MH.HELD_BOOK

    def test_each_gate_alone(self):
        only_delay = dict(self.BOTH, max_spread_ticks=None)
        assert MH.open_gate(only_delay, 10, book("0.1", "0.9", 99))[
            "hold"] is None
        only_spread = dict(self.BOTH, min_delay_s=D("0"))
        assert MH.open_gate(only_spread, 0, book("0.50", "0.52"))[
            "hold"] is None
        assert MH.open_gate(only_spread, None, book("0.50", "0.54"))[
            "hold"] == MH.HELD_SPREAD


# ====================================================================
# 2. the executor's backstop in `_place` and the limits beside it (g)
# ====================================================================
class TestPlaceBackstopAndLimits:

    def test_a_flat_window_is_held_then_placed(self, tmp_path, armed,
                                               monkeypatch):
        monkeypatch.setenv(DELAY, "10")
        r = T5.Rig(tmp_path)
        T5.scripted(monkeypatch, T5.place())
        rep = r.step(t=4.0)
        assert T5.reasons(rep) == [MH.HELD_MIN_DELAY] and r.venue.sent == []
        assert rep["open_gate"]["hold"] == MH.HELD_MIN_DELAY
        rep = r.tick().step(t=10.0)
        assert len(rep["placed"]) == 1 and rep["open_gate"]["hold"] is None

    def test_stale_and_wide_books_hold(self, tmp_path, armed, monkeypatch):
        monkeypatch.setenv(SPREAD, "2")
        monkeypatch.setenv(AGE, "1")
        r = T5.Rig(tmp_path)
        T5.scripted(monkeypatch, T5.place(price="0.50"))

        def step(bid, ask, age):
            r.tick()
            return r.ex.step(market=T5.MARKET, book=book(bid, ask, age),
                             t_in_window_s=20.0, p_up="0.75", p_source="T")
        assert T5.reasons(step("0.60", "0.62", 5.0)) == [MH.HELD_STALE]
        assert T5.reasons(step("0.55", "0.62", 0.1)) == [MH.HELD_SPREAD]
        assert r.venue.sent == []
        assert len(step("0.60", "0.62", 0.1)["placed"]) == 1

    def test_never_held_once_the_window_has_started(self, tmp_path, armed,
                                                    monkeypatch):
        """A resting order of ours, or inventory, ends the hold: completion,
        re-price and recovery orders are never blocked by the gates."""
        monkeypatch.setenv(SPREAD, "1")
        r = T5.Rig(tmp_path)
        T5.scripted(monkeypatch, T5.place())
        assert len(r.step(bid="0.60", ask="0.61")["placed"]) == 1
        #: resting, unfilled; the book is now wide -> still not held
        T5.scripted(monkeypatch, T5.place(side="DOWN", price="0.35"))
        rep = r.tick().step(bid="0.55", ask="0.62")
        assert rep["open_gate"]["hold"] == MH.HELD_SPREAD
        assert len(rep["placed"]) == 1 and T5.reasons(rep) == []
        r.venue.fill("v1")
        r.venue.fill("v2")
        #: inventory, nothing resting -> not held either
        T5.scripted(monkeypatch, T5.place(side="DOWN", price="0.33"))
        rep = r.tick().step(bid="0.55", ask="0.62")
        assert len(rep["placed"]) == 1 and T5.reasons(rep) == []

    def test_the_live_order_limit_refuses_as_before(self, tmp_path, armed,
                                                    monkeypatch):
        monkeypatch.setenv(DELAY, "10")
        monkeypatch.setenv(SPREAD, "2")
        r = T5.Rig(tmp_path)
        assert r.ex.max_live_orders == 2
        T5.scripted(monkeypatch, T5.place(),
                    T5.place(side="DOWN", price="0.35"),
                    T5.place(side="DOWN", price="0.34"))
        rep = r.step(t=12.0)
        assert len(rep["placed"]) == 2
        assert T5.reasons(rep) == ["MAX_LIVE_ORDERS"]
        assert len(r.venue.sent) == 2

    def test_the_exposure_cap_refuses_as_before(self, tmp_path, armed,
                                                monkeypatch):
        monkeypatch.setenv(DELAY, "10")
        monkeypatch.setenv(SPREAD, "2")
        r = T5.Rig(tmp_path)
        T5.scripted(monkeypatch, T5.place(qty="9"))
        rep = r.step(t=12.0)
        assert T5.reasons(rep) == ["BTC5M_EXPOSURE_CAP"]
        assert r.venue.sent == []

    def test_an_unreachable_shared_reservation_refuses_as_before(
            self, tmp_path, armed, monkeypatch):
        #: (the base refusal, tests/test_l5_btc5m_execution.py: the same)
        monkeypatch.setenv(DELAY, "10")
        monkeypatch.setenv(SPREAD, "2")
        r = T5.Rig(tmp_path)
        T5.scripted(monkeypatch, T5.place())
        monkeypatch.delenv("L5_SHARED_RESERVATION")
        rep = r.step(t=12.0)
        assert rep["open_gate"]["hold"] is None
        assert T5.reasons(rep) == [
            "SHARED_RESERVATION:RESERVATION_PATH_UNSET"]
        assert r.venue.sent == []

    def test_a_held_step_claims_and_reserves_nothing(self, tmp_path, armed,
                                                     monkeypatch):
        monkeypatch.setenv(DELAY, "10")
        r = T5.Rig(tmp_path)
        T5.scripted(monkeypatch, T5.place())
        r.step(t=2.0)
        assert r.ex.live_orders() == {}
        assert r.ex._ledger["orders"] == {}
        assert X.RESV.aggregate()["usd"] == 0


@pytest.fixture
def armed(monkeypatch, tmp_path):
    T5.authorize_5m(monkeypatch, tmp_path, now_fn=lambda: T5.T0,
                    starts=(T5.W_1200, T5.W_1205))
    for k, v in T5.ARMED.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("L5_SHARED_RESERVATION",
                       str(tmp_path / "shared_reservation.json"))


# ====================================================================
# 3. scenarios through the simulated session (seed controller + its
#    opening taker recovery, as deployed)
# ====================================================================
class ExactClock:
    """Advances by exactly what is slept; runs scripted callbacks when
    their window time is reached (as another thread would)."""

    def __init__(self, t):
        self.t, self.at = float(t), []

    def __call__(self):
        return self.t

    def sleep(self, s):
        end = self.t + (float(s) if s > 0 else 1e-3)
        for item in sorted(self.at, key=lambda x: x[0]):
            due = F.T0.timestamp() + item[0]
            if due <= end:
                #: the callback runs AT its time, inside a longer sleep
                self.t = max(self.t, due)
                self.at.remove(item)
                item[1]()
        self.t = end


_N = [0]


def sim_run(tmp_path, mp, rows, env=None, *, exact=False, fill_at=None,
            cancel_lag=0, name=None, fills=()):
    """The production session over a scripted book. `rows`: [(t, bid,
    ask)]. `fill_at` = (t, side): the venue fills our resting order of that
    side at t and the private stream's hand-off is given the event (read
    only by the event loop). `cancel_lag`: reads for which a cancelled
    maker order still shows open."""
    _N[0] += 1
    with mp.context() as m:
        m.setattr(F.PKG, "build", functools.partial(
            W._BUILD, maker_hybrid=True, mh_fallback=True))
        if exact:
            m.setattr(TR, "Clock", ExactClock)
        if name is None:
            name = "cand%d" % _N[0]
            m.setitem(P.FX["incidents"], name, {
                "steps": [[t, b, a, 0.5, t] for t, b, a in rows],
                "fills": [list(f) for f in fills]})
        e = {MH.ENV: "", MH.FALLBACK_ENV: ""}
        e.update(TERMS)
        e.update(env or {})
        for k in NEW:
            if k not in e:
                m.delenv(k, raising=False)
        sim = P.IncidentSim(tmp_path / ("%s_%d" % (name, _N[0])), m, name, e)
        sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
        v = sim.venue
        if cancel_lag:
            rc = v.cancel

            def cancel(oid, market_slug=None):
                out = rc(oid, market_slug)
                if v.by_oid[oid].get("post_only") is True:
                    v.lag[oid] = cancel_lag
                return out
            v.cancel = cancel
        sim.filled = []
        for ft, fside in ([fill_at] if isinstance(fill_at, tuple)
                          else list(fill_at or ())):
            def fill(fside=fside):
                for oid, it in v.by_oid.items():
                    if it["side"] == fside and oid not in v.retired \
                            and oid not in v.full \
                            and it.get("post_only") is True:
                        v.fill(oid)
                        sim.filled_t = round(sim._t(), 3)
                        sim.filled.append((sim.filled_t, fside,
                                           str(it["price"])))
                        sim.session.note_order_event(oid, "FILL")
                        return
            sim.clock.at.append((ft, fill))
        sim.live_max, sim.side_live_max = [0], [0]
        rs = v.submit

        def submit(intent):
            ack = rs(intent)
            live = [v.by_oid[o]["side"] for o in v.by_oid
                    if o not in v.full and o not in v.retired]
            sim.live_max[0] = max(sim.live_max[0], len(live))
            sim.side_live_max[0] = max(sim.side_live_max[0],
                                       live.count(UP), live.count(DOWN))
            return ack
        v.submit = submit
        sim.session.run()
        sim.inv = sim.ex.inventory(F.M0)
        return sim


def sends(sim, before=None):
    return [e for e in sim.ev if e[0] == "SEND"
            and (before is None or e[1] < before)]


def held(sim):
    return [(s["t_in_window_s"], s["open_gate"]["hold"]) for s in sim.steps()
            if (s.get("open_gate") or {}).get("hold")]


def attr(sim):
    return [s["open_attr"] for s in sim.steps() if s.get("open_attr")][-1]


TIGHT = [(0.0, "0.4800", "0.5000")]
#: wide for the first 12 s (8 ticks), then two ticks
WIDE_THEN_TIGHT = [(0.0, "0.4400", "0.5200"), (12.0, "0.4800", "0.5000")]
WIDE_ALL = [(0.0, "0.4400", "0.5200")]


class TestParity:
    """(a) every new switch unset = the base, to the order."""

    @pytest.mark.parametrize("name", sorted(GOLD))
    def test_unset_is_the_recorded_golden(self, tmp_path, monkeypatch, name):
        sim = P.run(tmp_path, monkeypatch, name)
        assert opening_trace(sim.ev) == opening_trace(GOLD[name])
        for s in sim.steps():
            assert "open_gate" not in s and "open_attr" not in s

    @pytest.mark.parametrize("env", [
        {DELAY: "0"}, {DELAY: "x"}, {SPREAD: "0"}, {SPREAD: "99"},
        {AGE: "1"}, {FAST: "on"}, {DELAY: "-5", SPREAD: "x", FAST: "YES"},
        {WAIT: "91"}, {WAIT: "x"}, {WAIT: "-1"}, {WAIT: "20.5"},
        {MOVE: "on"}, {MOVE: "YES"}])
    def test_off_or_unreadable_values_change_no_order(self, tmp_path,
                                                      monkeypatch, env):
        base = sim_run(tmp_path, monkeypatch, None, name="0115z")
        sim = sim_run(tmp_path, monkeypatch, None, env, name="0115z")
        assert sim.ev == base.ev
        assert all("open_gate" not in s for s in sim.steps())

    def test_attribution_alone_changes_no_order(self, tmp_path, monkeypatch):
        for name in ("0115z", "0050z"):
            base = sim_run(tmp_path, monkeypatch, None, name=name)
            sim = sim_run(tmp_path, monkeypatch, None, {ATTR: "ON"},
                          name=name)
            assert sim.ev == base.ev
            a = attr(sim)
            assert a["opening_ready_t"] == "0.00"
            assert a["opening_sent_t"] == "0.00" and a["opening_held"] == {}
            assert a["fill_seen_t"] is not None

    def test_the_fast_confirm_switch_alone_changes_nothing_when_the_cancel_is_immediate(
            self, tmp_path, monkeypatch):
        for name in ("0115z", "0140z"):
            base = sim_run(tmp_path, monkeypatch, None, name=name)
            sim = sim_run(tmp_path, monkeypatch, None, {FAST: "ON"},
                          name=name)
            assert sim.ev == base.ev


class TestDelayOnly:
    """(b)"""

    def test_nothing_is_sent_before_the_delay(self, tmp_path, monkeypatch):
        base = sim_run(tmp_path, monkeypatch, TIGHT)
        sim = sim_run(tmp_path, monkeypatch, TIGHT, {DELAY: "10"})
        assert [e[1] for e in sends(base)][:2] == [0.0, 0.0]
        assert sends(sim, before=10.0) == []
        first = sends(sim)[:2]
        assert [e[1] for e in first] == [10.0, 10.0]
        assert {e[2] for e in first} == {UP, DOWN}
        #: the dynamic opening prices are the unchanged rule on that book
        assert [e[2:] for e in first] == [e[2:] for e in sends(base)[:2]]
        assert held(sim) == [(0.0, MH.HELD_MIN_DELAY),
                             (5.0, MH.HELD_MIN_DELAY)]
        a = attr(sim)
        assert a["opening_ready_t"] == "0.00"
        assert a["opening_sent_t"] == "10.00"
        assert a["opening_held_s"] == "10.00"
        assert a["opening_held"] == {MH.HELD_MIN_DELAY: 2}
        assert a["spread_at_entry_ticks"] == 2

    def test_a_delay_between_steps_waits_for_the_next_step(self, tmp_path,
                                                           monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, TIGHT, {DELAY: "7.5"})
        assert sends(sim, before=10.0) == []
        assert sends(sim)[0][1] == 10.0

    def test_the_wide_book_is_not_judged(self, tmp_path, monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, WIDE_THEN_TIGHT, {DELAY: "5"})
        base = sim_run(tmp_path, monkeypatch, WIDE_THEN_TIGHT)
        #: whatever the base does on the wide book at 0 s, the delayed run
        #: does on it at 5 s: the delay adds no spread condition
        assert sends(sim, before=5.0) == []
        assert [e[2:] for e in sends(sim)[:2]] == \
            [e[2:] for e in sends(base)[:2]]
        assert sends(sim)[0][1] == 5.0


class TestSpreadOnly:
    """(c)"""

    def test_waits_for_a_tight_book(self, tmp_path, monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, WIDE_THEN_TIGHT, {SPREAD: "2"})
        assert sends(sim, before=15.0) == []
        first = sends(sim)[:2]
        assert [e[1] for e in first] == [15.0, 15.0]
        assert {e[2] for e in first} == {UP, DOWN}
        assert held(sim) == [(0.0, MH.HELD_SPREAD), (5.0, MH.HELD_SPREAD),
                             (10.0, MH.HELD_SPREAD)]
        a = attr(sim)
        assert a["spread_at_entry_ticks"] == 2
        assert a["opening_held"] == {MH.HELD_SPREAD: 3}

    def test_a_tight_book_opens_at_once(self, tmp_path, monkeypatch):
        base = sim_run(tmp_path, monkeypatch, TIGHT)
        sim = sim_run(tmp_path, monkeypatch, TIGHT, {SPREAD: "2"})
        assert sim.ev == base.ev and held(sim) == []

    def test_a_stale_book_holds(self, tmp_path, monkeypatch):
        #: the simulated authenticated stream is 0.05 s old; a bound that
        #: cannot be met is refused by the parser (kept at the default), so
        #: the stale path is driven through the executor in section 2.
        sim = sim_run(tmp_path, monkeypatch, TIGHT, {SPREAD: "2", AGE: "0.2"})
        assert held(sim) == [] and sends(sim)[0][1] == 0.0


class TestDelayAndSpread:
    """(d) wide for the whole window: the window is not opened. (In this
    harness's reference configuration the controller's own last opening
    step is 205 s; in the deployed one it is the 90 s limit. The gate reads
    neither: it only holds, and the controller's cutoff decides.)"""

    def test_never_opens_and_places_nothing(self, tmp_path, monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, WIDE_ALL,
                      {DELAY: "10", SPREAD: "2"})
        assert sim.venue.sent == [] and sim.ev == []
        assert all(D(str(sim.inv[s]["qty"])) == 0 for s in (UP, DOWN))
        h = held(sim)
        assert h[:2] == [(0.0, MH.HELD_MIN_DELAY), (5.0, MH.HELD_MIN_DELAY)]
        assert {w for t, w in h if t >= 10.0} == {MH.HELD_SPREAD}
        a = attr(sim)
        assert a["opening_sent_t"] is None and a["opening_ready_t"] == "0.00"

    @pytest.mark.parametrize("t_ok", [85.0, 205.0, 215.0])
    def test_the_opening_cutoff_is_not_shifted(self, tmp_path, monkeypatch,
                                               t_ok):
        """A book that becomes acceptable at `t_ok`: the gated run opens
        exactly when (and whether) the base controller opens on a book that
        was simply unusable until then."""
        base = sim_run(tmp_path, monkeypatch,
                       [(0.0, None, None), (t_ok, "0.4800", "0.5000")])
        sim = sim_run(tmp_path, monkeypatch,
                      [(0.0, "0.4400", "0.5200"), (t_ok, "0.4800", "0.5000")],
                      {DELAY: "10", SPREAD: "2"})
        assert sends(sim) == sends(base)
        assert (sends(base) == []) == (t_ok > 210.0)

    def test_both_gates_then_open(self, tmp_path, monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, WIDE_THEN_TIGHT,
                      {DELAY: "10", SPREAD: "2"})
        assert sends(sim, before=15.0) == []
        assert [e[1] for e in sends(sim)[:2]] == [15.0, 15.0]
        assert sim.live_max[0] <= 2


# the 17:00Z shape: both bids rest from 0 s on 0.48/0.50; the DOWN bid
# fills at 7.4 s as UP runs to 0.51/0.53 (3 ticks: the unchanged trigger);
# the UP ask stays 0.53 until 10.6 s, then runs away to 0.72.
SHAPE = [(0.0, "0.4800", "0.5000"), (7.4, "0.5100", "0.5300"),
         (10.6, "0.7000", "0.7200")]
LOOP = {LAT.EVENT_LOOP_ENV: "ON"}


def fb_outcomes(sim):
    return [(s["t_in_window_s"], f["outcome"]) for s in sim.steps()
            for f in [(s.get("maker_hybrid") or {}).get("fallback")]
            if f and f.get("outcome") not in ("NO_OPENING", "FLAT")]


def pair_all_in(sim):
    q = {s: D(str(sim.inv[s]["qty"])) for s in (UP, DOWN)}
    assert q[UP] == q[DOWN] > 0
    return sum(D(str(sim.inv[s]["cost"])) for s in (UP, DOWN)) / q[UP]


class TestFillReaction1700zShape:
    """(e) SIMULATED. The venue confirms a cancel one read late."""

    def test_switches_off_is_refused_as_today(self, tmp_path, monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, SHAPE, exact=True,
                      fill_at=(7.4, DOWN), cancel_lag=1)
        assert sim.filled_t == pytest.approx(7.4, abs=0.06)
        oc = fb_outcomes(sim)
        #: seen by the 10 s step, 2.6 s late; the cancel is not confirmed
        #: by its own read; the next step is 5 s later, after the run-away
        assert oc[0] == (10.0, "CANCEL_PENDING")
        assert oc[1][0] == 15.0 and oc[1][1].startswith("NO_CROSS")
        assert W.takers(sim) == []
        assert D(str(sim.inv[DOWN]["qty"])) == D("0.5")
        assert D(str(sim.inv[UP]["qty"])) < D("0.5")       # one-sided

    def test_switches_on_completes_inside_three_seconds(self, tmp_path,
                                                        monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, SHAPE, dict(LOOP, **{FAST: "ON"}),
                      exact=True, fill_at=(7.4, DOWN), cancel_lag=1)
        (tk,) = W.takers(sim)
        assert tk["side"] == UP and tk["reason"] == X.TAKER_OPEN_COMPLETE_REASON
        a = attr(sim)
        done = D(a["completion_t"])
        assert D("7.4") <= done <= D("10.4")
        #: the fill woke the loop: seen, evaluated, cancel confirmed and
        #: completed in ONE step, at most the 1 s minimum interval later
        assert D(a["fill_seen_t"]) <= D("8.4")
        assert a["fill_seen_t"] == a["fallback_eval_t"] == \
            a["cancel_confirm_t"] == a["completion_t"]
        assert pair_all_in(sim) <= D("1.15")
        step = [s for s in sim.steps()
                if str(s["t_in_window_s"]) == str(float(done))
                or D(str(s["t_in_window_s"])) == done][0]
        assert step["event_loop"]["reason"] == LAT.WAKE_ORDER_HINT
        f = step["maker_hybrid"]["fallback"]
        assert f["outcome"] == "FILLED"
        assert list(f["light_cancel_second_read"].values()) == [True]
        assert set(f["light_cancel"].values()) == {"CONFIRMED_TERMINAL"}
        #: unchanged taker terms: the same trigger, cap and single order
        assert f["eval"]["by_move"] is True and f["eval"]["by_wait"] is False
        assert f["plan"]["pair_cap"] == "1.15"
        assert f["plan"]["max_open_loss_usd"] == "0.08"
        assert sim.live_max[0] <= 2

    def test_each_piece_alone(self, tmp_path, monkeypatch):
        """Entry timing aside, the reaction has two parts; SIMULATED times
        of the completion (None = never completed):
          loop off, fast off   refused (above)
          loop off, fast on    the 10 s step sees the fill and completes
          loop on,  fast off   fill seen <= 1 s later, cancel pending, one
                               more wake (CANCEL_PENDING) completes
          loop on,  fast on    one wake"""
        def done(env):
            sim = sim_run(tmp_path, monkeypatch, SHAPE, env, exact=True,
                          fill_at=(7.4, DOWN), cancel_lag=1)
            assert len(W.takers(sim)) <= 1 and sim.live_max[0] <= 2
            t = attr(sim)["completion_t"] if env else None
            return None if t is None else D(t)
        fast_only = done({FAST: "ON"})
        loop_only = done(dict(LOOP, **{ATTR: "ON"}))
        both = done(dict(LOOP, **{FAST: "ON"}))
        assert fast_only == D("10")
        assert both < loop_only <= D("10.4")
        assert loop_only - both <= D("1.1")

    def test_a_slower_venue_confirmation_never_crosses_unconfirmed(
            self, tmp_path, monkeypatch):
        """The cancel shows open for 3 reads. Nothing crosses in the step
        that sent the cancel (two reads, both open); the next wake's poll
        still sees it open and the recovery's own read confirms it -> the
        SAME wake re-enters once and crosses. Never while unconfirmed."""
        sim = sim_run(tmp_path, monkeypatch, SHAPE, dict(LOOP, **{FAST: "ON"}),
                      exact=True, fill_at=(7.4, DOWN), cancel_lag=3)
        oc = fb_outcomes(sim)
        assert oc[0][1] == "CANCEL_PENDING" and oc[1][1] == "FILLED"
        assert oc[1][0] - oc[0][0] <= 1.1
        st = [s for s in sim.steps() if s["t_in_window_s"] == oc[1][0]][0]
        f = st["maker_hybrid"]["fallback"]
        assert f["fast_cancel_confirm"]["path"] == "LATER_STEP_READ"
        assert st["event_loop"]["reason"] == LAT.WAKE_CANCEL_PENDING
        #: the taker was POSTed only after the light maker read terminal
        order = [(e[0], e[2], e[5] if e[0] == "SEND" else None)
                 for e in sim.ev[:4]]
        assert order[2] == ("CANCEL", UP, None)
        assert order[3] == ("SEND", UP, False)
        assert len(W.takers(sim)) == 1 and pair_all_in(sim) <= D("1.15")
        #: the same venue with the switch off: the confirming read ends the
        #: step and the crossing waits for a later one
        off = sim_run(tmp_path, monkeypatch, SHAPE, dict(LOOP, **{ATTR: "ON"}),
                      exact=True, fill_at=(7.4, DOWN), cancel_lag=2)
        assert "CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP" in [
            w for _t, w in fb_outcomes(off)]

    def test_a_cancel_that_never_confirms_never_crosses(self, tmp_path,
                                                        monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, SHAPE, dict(LOOP, **{FAST: "ON"}),
                      exact=True, fill_at=(7.4, DOWN), cancel_lag=10 ** 6)
        assert W.takers(sim) == []
        assert {w for _t, w in fb_outcomes(sim)} <= {
            "CANCEL_PENDING", "REFUSED:ORDER_UNCERTAIN"} or all(
                not w.startswith("FILLED") for _t, w in fb_outcomes(sim))

    def test_a_fill_that_beats_the_cancel_sends_no_taker(self, tmp_path,
                                                         monkeypatch):
        """The light maker fills as it is cancelled: the opening is
        complete, and the recovery re-derives that and sends nothing."""
        with monkeypatch.context() as m:
            real = P.IncidentSim.__init__

            def init(self, *a, **k):
                real(self, *a, **k)
                v, rc = self.venue, self.venue.cancel

                def cancel(oid, market_slug=None):
                    if v.by_oid[oid]["side"] == UP \
                            and v.by_oid[oid].get("post_only") is True:
                        v.fill_on_cancel.add(oid)
                    return rc(oid, market_slug)
                v.cancel = cancel
            m.setattr(P.IncidentSim, "__init__", init)
            sim = sim_run(tmp_path, m, SHAPE, dict(LOOP, **{FAST: "ON"}),
                          exact=True, fill_at=(7.4, DOWN))
        assert W.takers(sim) == []
        assert D(str(sim.inv[UP]["qty"])) == D(str(sim.inv[DOWN]["qty"])) \
            == D("0.5")


class TestCandidateTogether:
    """Delay + spread + event loop + fast confirm on one window."""

    ROWS = [(0.0, "0.4400", "0.5200"), (8.0, "0.4800", "0.5000"),
            (17.4, "0.5100", "0.5300"), (20.6, "0.7000", "0.7200")]
    ENV = dict(LOOP, **{DELAY: "10", SPREAD: "2", AGE: "1", FAST: "ON"})

    def test_held_then_opened_then_recovered(self, tmp_path, monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, self.ROWS, self.ENV, exact=True,
                      fill_at=(17.4, DOWN), cancel_lag=1)
        assert sends(sim, before=10.0) == []
        first = sends(sim)[:2]
        assert all(10.0 <= e[1] <= 12.1 for e in first)
        assert {e[2] for e in first} == {UP, DOWN}
        a = attr(sim)
        assert set(a["opening_held"]) == {MH.HELD_MIN_DELAY}
        assert a["spread_at_entry_ticks"] == 2
        assert D(a["completion_t"]) <= D("20.4")
        assert len(W.takers(sim)) == 1 and pair_all_in(sim) <= D("1.15")
        assert sim.live_max[0] <= 2

    def test_limits_are_unchanged_by_the_switches(self, tmp_path,
                                                  monkeypatch):
        base = sim_run(tmp_path, monkeypatch, self.ROWS)
        sim = sim_run(tmp_path, monkeypatch, self.ROWS, self.ENV)
        assert sim.ex._winwin_limits() == base.ex._winwin_limits()
        assert sim.ex.max_live_orders == base.ex.max_live_orders == 2
        assert X.ww_open_taker_cfg() is None        # env restored
        assert X.TAKER_BOOK_MAX_AGE_S == 3.0 and C.SIDES == (UP, DOWN)


# ====================================================================
# 4. PATIENT MAKER + MOVE FROM FILL
# ====================================================================
class TestPatientFunctions:

    def test_wait_parse(self):
        assert MH.open_patient_wait_s({}) is None
        for raw, want in (("1", 1), ("20", 20), ("90", 90), (" 45 ", 45)):
            assert MH.open_patient_wait_s({WAIT: raw}) == want
        #: 0 is OFF (S3); non-ASCII digits fail OFF, never raise (S2)
        for raw in ("0", "91", "-1", "x", "20.5", "1e1", "", "\u00b2",
                    "\u0663\u0660", "4\u00b2"):
            assert MH.open_patient_wait_s({WAIT: raw}) is None
        assert MH.open_candidate_doc({WAIT: "91"})["invalid"] == [WAIT]
        assert MH.open_candidate_doc({WAIT: "45", MOVE: "ON"})[
            "open_patient_wait_s"] == 45

    def test_move_switch_exact_spelling(self):
        assert MH.open_move_from_fill_on({MOVE: "ON"})
        for v in ("on", "YES", "1", " ON"):
            assert not MH.open_move_from_fill_on({MOVE: v})

    def test_trigger_inputs_off_are_untouched(self):
        cfg, px = {"fb_wait_s": 20, "fb_move_ticks": 3}, [D("0.44")]
        c2, p2 = MH.patient_trigger_inputs(cfg, px, wait_s=None,
                                           move_from_fill=False,
                                           fill_ref_bid=D("0.51"))
        assert c2 is cfg and p2 is px

    def test_trigger_with_the_switches(self):
        cfg = {"fb_wait_s": 20, "fb_move_ticks": 3}
        bk = book("0.51", "0.53")

        def trig(elapsed, **kw):
            c2, px = MH.patient_trigger_inputs(cfg, [D("0.44")], **kw)
            return MH.fallback_trigger(cfg=c2, book=bk, light=UP,
                                       resting_px=px,
                                       elapsed_s=D(str(elapsed)))
        #: today: 7 ticks above the old reference -> true at once
        ok, d = trig(0, wait_s=None, move_from_fill=False, fill_ref_bid=None)
        assert ok and d["by_move"] and d["moved_ticks"] == 7
        #: from the fill: no movement since -> not yet; the wait decides
        kw = dict(wait_s=45, move_from_fill=True, fill_ref_bid=D("0.51"))
        ok, d = trig(0, **kw)
        assert not ok and d["moved_ticks"] == 0
        assert not trig(44.9, **kw)[0]
        ok, d = trig(45, **kw)
        assert ok and d["by_wait"] and not d["by_move"]
        #: a genuine move after the fill (3 ticks) fires inside the wait
        kw["fill_ref_bid"] = D("0.48")
        ok, d = trig(1, **kw)
        assert ok and d["by_move"] and d["moved_ticks"] == 3
        kw["fill_ref_bid"] = D("0.49")
        assert not trig(1, **kw)[0]
        #: no reference: never the old distance rule, the wait alone
        kw["fill_ref_bid"] = None
        ok, d = trig(1, **kw)
        assert not ok and d["moved_ticks"] is None
        assert trig(45, **kw)[0]
        #: the wait alone keeps the old move reference
        ok, d = trig(0, wait_s=45, move_from_fill=False, fill_ref_bid=None)
        assert ok and d["by_move"]

    def test_patient_keep(self):
        k = MH.patient_keep
        assert k("0.44", "0.5", "0.47", "0.5", 10, 45)
        assert k("0.44", "0.3", "0.47", "0.5", 0, 45)
        assert not k("0.44", "0.5", "0.47", "0.5", 45, 45)      # wait over
        assert not k("0.44", "0.5", "0.44", "0.5", 10, 45)      # same px
        assert not k("0.44", "0.5", "0.40", "0.5", 10, 45)      # lower: go
        assert not k("0.44", "0.5", "0.47", "0.3", 10, 45)      # smaller
        assert not k("0.44", "0.5", "0.47", "0.5", None, 45)    # unknown
        assert not k("0.44", "0.5", "0.47", "0.5", 10, None)    # off
        assert not k("0.44", "0.5", "0.47", "0.5", -1, 45)
        assert not k("x", "0.5", "0.47", "0.5", 10, 45)


#: both bids rest from 0 s on 0.48/0.50 (UP 0.44, DOWN 0.46 = 0.90); the
#: DOWN bid fills at 7.4 s as UP moves to 0.51/0.53, then the market is flat
FLAT_AFTER = [(0.0, "0.4800", "0.5000"), (7.4, "0.5100", "0.5300")]
RUN_3 = FLAT_AFTER + [(22.0, "0.5500", "0.5700")]
RUN_FAR = FLAT_AFTER + [(22.0, "0.7500", "0.7700")]
PATIENT = {WAIT: "60", MOVE: "ON"}


def up_maker_events(sim):
    return [e for e in sim.ev if e[2] == UP and (e[0] == "CANCEL"
                                                 or e[5] is True)]


def crossing_step(sim):
    return [(s["t_in_window_s"], s["maker_hybrid"]["fallback"])
            for s in sim.steps()
            if ((s.get("maker_hybrid") or {}).get("fallback") or {}).get(
                "outcome") == "FILLED"][0]


class TestPatientMaker:

    def test_today_the_move_is_true_at_the_first_decision(self, tmp_path,
                                                          monkeypatch):
        """(1)/(5) baseline: unset, the first evaluation after the fill
        already crosses (move measured from the placement-time bid)."""
        sim = sim_run(tmp_path, monkeypatch, FLAT_AFTER, exact=True,
                      fill_at=(7.4, DOWN))
        assert fb_outcomes(sim)[0] == (10.0, "FILLED")
        (tk,) = W.takers(sim)
        assert D(str(tk["price"])) == D("0.54")
        assert pair_all_in(sim) >= D("1.00")
        assert all("oc_fill_ref" not in r
                   for r in sim.ex._ledger["orders"].values())

    def test_the_old_condition_no_longer_fires(self, tmp_path, monkeypatch):
        """(5) the same window with the switch on: no movement since the
        fill -> WAITING_MAKER, by_move False."""
        sim = sim_run(tmp_path, monkeypatch, FLAT_AFTER, {MOVE: "ON"},
                      exact=True, fill_at=(7.4, DOWN))
        st = [s for s in sim.steps() if s["t_in_window_s"] == 10.0][0]
        f = st["maker_hybrid"]["fallback"]
        assert f["outcome"] == "WAITING_MAKER"
        assert f["eval"]["by_move"] is False and f["eval"]["moved_ticks"] == 0
        assert D(f["patient"]["fill_ref_bid"]) == D("0.51")
        assert D(f["patient"]["fill_seen_t"]) == 10
        #: MOVE alone keeps the existing 20 s wait: it crosses at 30 s
        assert len(W.takers(sim)) == 1 and crossing_step(sim)[0] == 30.0
        #: stamped once on the opening's durable rows
        refs = [r["oc_fill_ref"] for r in sim.ex._ledger["orders"].values()
                if r.get("oc_fill_ref")]
        assert refs and all(D(d["bid"]) == D("0.51") and d["light"] == UP
                            for d in refs)

    def test_patient_wait_completes_maker_maker(self, tmp_path, monkeypatch):
        """(2) flat market, the missing leg fills as maker at its ORIGINAL
        price 40 s after the first fill: no taker, no re-price."""
        sim = sim_run(tmp_path, monkeypatch, FLAT_AFTER, PATIENT, exact=True,
                      fill_at=[(7.4, DOWN), (47.4, UP)])
        assert W.takers(sim) == []
        assert [(round(t, 1), s_, D(p)) for t, s_, p in sim.filled] == [
            (7.4, DOWN, D("0.46")), (47.4, UP, D("0.44"))]
        #: the UP opening bid: sent once at 0 s, never cancelled or re-sent
        #: before its own fill
        assert [e for e in up_maker_events(sim) if e[1] < 47.4] == [
            ["SEND", 0.0, UP, "0.44", "0.50", True]]
        assert pair_all_in(sim) == D("0.90")
        oc = [w for t, w in fb_outcomes(sim) if t < 47.4]
        assert set(oc) == {"WAITING_MAKER"}
        assert sim.side_live_max[0] <= 1 and sim.live_max[0] <= 2

    def test_a_genuine_move_inside_the_wait_fires_early(self, tmp_path,
                                                        monkeypatch):
        """(3) 4 ticks above the missing side's bid at the fill, 15 s in."""
        sim = sim_run(tmp_path, monkeypatch, RUN_3, PATIENT, exact=True,
                      fill_at=(7.4, DOWN))
        assert len(W.takers(sim)) == 1
        t_x, f = crossing_step(sim)
        assert t_x == 25.0
        assert f["eval"]["by_move"] is True and f["eval"]["by_wait"] is False
        assert f["eval"]["moved_ticks"] == 4
        assert D(f["eval"]["elapsed_s"]) < 60
        assert f["plan"]["pair_cap"] == "1.15"
        assert f["plan"]["max_open_loss_usd"] == "0.08"
        assert pair_all_in(sim) <= D("1.15")
        assert set(f["light_cancel"].values()) == {"CONFIRMED_TERMINAL"}

    def test_a_run_away_past_the_cap_sends_no_taker(self, tmp_path,
                                                    monkeypatch):
        """(4) the cap refuses: the maker leg is NOT withdrawn by the
        recovery; no taker; the window ends one-sided."""
        sim = sim_run(tmp_path, monkeypatch, RUN_FAR, PATIENT, exact=True,
                      fill_at=(7.4, DOWN))
        assert W.takers(sim) == []
        fbs = [f for s in sim.steps()
               for f in [(s.get("maker_hybrid") or {}).get("fallback")] if f]
        assert all("light_cancel" not in f for f in fbs)
        no = [f["outcome"] for f in fbs if "eval" in f
              and f["eval"]["trigger"]]
        assert no and all(o.startswith("NO_CROSS") for o in no)
        assert D(str(sim.inv[DOWN]["qty"])) == D("0.5")
        assert D(str(sim.inv[UP]["qty"])) == 0
        #: the UP opening bid rested at its original price until the move
        assert [e for e in up_maker_events(sim) if e[1] < 22.0] == [
            ["SEND", 0.0, UP, "0.44", "0.50", True]]
        base = sim_run(tmp_path, monkeypatch, RUN_FAR)
        assert sim.ex._winwin_limits() == base.ex._winwin_limits()

    def test_after_the_wait_the_recovery_is_the_existing_one(self, tmp_path,
                                                             monkeypatch):
        sim = sim_run(tmp_path, monkeypatch, FLAT_AFTER,
                      {WAIT: "30", MOVE: "ON"}, exact=True,
                      fill_at=(7.4, DOWN))
        assert len(W.takers(sim)) == 1
        t_x, f = crossing_step(sim)
        assert t_x == 40.0                      # seen at 10 s + 30 s
        assert f["eval"]["by_wait"] is True and f["eval"]["by_move"] is False
        assert pair_all_in(sim) <= D("1.15")

    def test_fill_wake_and_confirmed_cancel_ordering(self, tmp_path,
                                                     monkeypatch):
        """(6) event loop + fast confirm + patient: the taker is POSTed only
        after the maker leg's cancel read terminal; never two live orders
        for one leg; never more than two live orders."""
        env = dict(LOOP, **{FAST: "ON", WAIT: "20", MOVE: "ON"})
        for lag in (0, 1, 3):
            sim = sim_run(tmp_path, monkeypatch, RUN_3, env, exact=True,
                          fill_at=(7.4, DOWN), cancel_lag=lag)
            assert len(W.takers(sim)) == 1
            i_c = sim.ev.index(next(e for e in sim.ev if e[0] == "CANCEL"
                                    and e[2] == UP))
            i_t = sim.ev.index(next(e for e in sim.ev if e[0] == "SEND"
                                    and e[5] is False))
            assert i_c < i_t
            assert sim.side_live_max[0] <= 1 and sim.live_max[0] <= 2
            a = attr(sim)
            assert D(a["fill_seen_t"]) <= D("8.5")
            assert D("22") <= D(a["completion_t"]) <= D("25.5")
            assert pair_all_in(sim) <= D("1.15")

    def test_a_never_confirmed_cancel_never_crosses_with_patient(
            self, tmp_path, monkeypatch):
        env = dict(LOOP, **{FAST: "ON", WAIT: "20", MOVE: "ON"})
        sim = sim_run(tmp_path, monkeypatch, RUN_3, env, exact=True,
                      fill_at=(7.4, DOWN), cancel_lag=10 ** 6)
        assert W.takers(sim) == []


class TestPatientHoldOfTheUpwardReprice:
    """The executor's hold, driven by a proposer that (SYNTHETIC) wants the
    missing opening leg `bump` dearer/cheaper once the other leg has filled
    -- what the recovery-class completion re-price does live. The taker
    recovery is ON but can never cross here (pair cap 0.80), to isolate the
    maker path: the hold exists only while that recovery can still come
    (review S1), so with it OFF nothing is held (NO_RECOVERY below)."""

    OFF = W.terms("0.80", "0.08")
    NO_RECOVERY = {X.WW_OPEN_TAKER_ENV: ""}

    def run(self, tmp_path, mp, rows, env, bump="0.03", fill_t=7.4):
        from src import l5_btc5m_dynamic_inventory as DI
        with mp.context() as m:
            real = DI.engine

            def engine(**kw):
                want, tr = real(**kw)
                q = kw["qty"]
                if (q[UP] > 0) != (q[DOWN] > 0):
                    lt = UP if q[UP] == 0 else DOWN
                    want = [dict(w, price=w["price"] + D(bump))
                            if w["side"] == lt else w for w in want]
                return want, tr
            m.setattr(DI, "engine", engine)
            return sim_run(tmp_path, m, rows, dict(self.OFF, **env),
                           exact=True, fill_at=(fill_t, DOWN))

    def first_up_cancel(self, sim):
        return next((e[1] for e in sim.ev if e[0] == "CANCEL"
                     and e[2] == UP), None)

    def kept(self, sim):
        return [(s["t_in_window_s"], k) for s in sim.steps()
                for k in s.get("open_patient_kept") or ()]

    def test_unset_the_leg_is_repriced_up_at_once(self, tmp_path,
                                                  monkeypatch):
        sim = self.run(tmp_path, monkeypatch, FLAT_AFTER, {})
        assert self.first_up_cancel(sim) == 10.0 and self.kept(sim) == []

    def test_held_at_its_original_price_for_the_wait(self, tmp_path,
                                                     monkeypatch):
        sim = self.run(tmp_path, monkeypatch, FLAT_AFTER, {WAIT: "45"})
        k = self.kept(sim)
        assert k[0][0] == 10.0 and k[-1][0] == 50.0     # seen 10 s + < 45
        assert all(x["side"] == UP and D(x["resting_px"]) == D("0.44")
                   for _t, x in k)
        #: the first re-price is the first step at or after the wait
        assert self.first_up_cancel(sim) == 55.0
        assert [e for e in up_maker_events(sim) if e[1] < 55.0] == [
            ["SEND", 0.0, UP, "0.44", "0.50", True]]
        assert sim.side_live_max[0] <= 1 and sim.live_max[0] <= 2

    def test_a_post_fill_move_releases_the_hold(self, tmp_path, monkeypatch):
        sim = self.run(tmp_path, monkeypatch, RUN_3, {WAIT: "90"})
        assert self.first_up_cancel(sim) == 25.0        # the move at 22 s
        assert self.kept(sim)[-1][0] == 20.0

    def test_a_lower_reprice_is_never_held(self, tmp_path, monkeypatch):
        base = self.run(tmp_path, monkeypatch, FLAT_AFTER, {}, bump="-0.03")
        sim = self.run(tmp_path, monkeypatch, FLAT_AFTER, {WAIT: "90"},
                       bump="-0.03")
        assert self.first_up_cancel(base) == 10.0
        assert opening_trace(sim.ev) == opening_trace(base.ev)
        assert self.kept(sim) == []

    def test_zero_wait_holds_nothing(self, tmp_path, monkeypatch):
        base = self.run(tmp_path, monkeypatch, FLAT_AFTER, {})
        sim = self.run(tmp_path, monkeypatch, FLAT_AFTER, {WAIT: "0"})
        assert opening_trace(sim.ev) == opening_trace(base.ev)

    @pytest.mark.parametrize("fill_t", [150.0, 200.0, 265.0])
    def test_a_first_fill_after_the_taker_deadline_holds_nothing(
            self, tmp_path, monkeypatch, fill_t):
        """(S1) First fill after the recovery's deadline (120 s from the
        placement): no taker can come, so nothing is held -- the controller's
        210 s late completion and every cutoff are exactly the base's."""
        rows = [(0.0, "0.4800", "0.5000"), (fill_t, "0.5100", "0.5300")]
        base = sim_run(tmp_path, monkeypatch, rows, dict(self.OFF),
                       exact=True, fill_at=(fill_t, DOWN))
        sim = sim_run(tmp_path, monkeypatch, rows,
                      dict(self.OFF, **{WAIT: "90"}), exact=True,
                      fill_at=(fill_t, DOWN))
        assert opening_trace(sim.ev) == opening_trace(base.ev)
        assert self.kept(sim) == []
        assert sim.ex.live_orders() == {} and base.ex.live_orders() == {}
        assert sim.side_live_max[0] <= 1 and sim.live_max[0] <= 2

    def test_the_hold_ends_at_the_taker_deadline(self, tmp_path,
                                                 monkeypatch):
        """(S1) First fill seen at 100 s, wait 90: held only while the
        recovery can still come (t <= 120 s), released by the next step."""
        sim = self.run(tmp_path, monkeypatch,
                       [(0.0, "0.4800", "0.5000"), (97.4, "0.5100", "0.5300")],
                       {WAIT: "90"}, fill_t=97.4)
        k = self.kept(sim)
        assert k[0][0] == 100.0 and k[-1][0] == 120.0
        assert self.first_up_cancel(sim) == 125.0

    def test_the_hold_never_reaches_the_late_completion(self, tmp_path,
                                                        monkeypatch):
        """(S1) deadline moved to 240 s: the hold still ends at the
        controller's late completion start (210 s)."""
        env = {WAIT: "90", X.WW_OPEN_TAKER_DEADLINE_ENV: "240"}
        sim = self.run(tmp_path, monkeypatch,
                       [(0.0, "0.4800", "0.5000"),
                        (172.4, "0.5100", "0.5300")], env, fill_t=172.4)
        k = self.kept(sim)
        assert k and k[-1][0] == 205.0
        assert self.first_up_cancel(sim) == 210.0

    def test_no_recovery_no_hold(self, tmp_path, monkeypatch):
        """(S1) the recovery off, or its parameters invalid: nothing held."""
        for off in (self.NO_RECOVERY, W.terms("9.99", "0.08")):
            base = self.run(tmp_path, monkeypatch, FLAT_AFTER, off)
            sim = self.run(tmp_path, monkeypatch, FLAT_AFTER,
                           dict(off, **{WAIT: "45"}))
            assert opening_trace(sim.ev) == opening_trace(base.ev)
            assert self.kept(sim) == []
            assert self.first_up_cancel(sim) == 10.0


class TestComposesWithTheExistingSwitches:
    """Pre-window preparation, concurrent opening submission and the event
    loop with every candidate switch on: one opening pair, after the hold,
    inside the live-order limit; the reaction path unchanged."""

    ENV = dict(LOOP, **{
        X.SIMUL_OPEN_ENV: "ON", RUN.NEXT_WINDOW_PREP_ENV: "ON",
        RUN.PREPARED_PREFLIGHT_ENV: "ON",
        DELAY: "10", SPREAD: "2", AGE: "1", FAST: "ON",
        WAIT: "20", MOVE: "ON"})
    ROWS = [(0.0, "0.4400", "0.5200"), (8.0, "0.4800", "0.5000"),
            (17.4, "0.5100", "0.5300"), (32.0, "0.5500", "0.5700")]

    @pytest.mark.parametrize("preopen", ["", "ON"])
    def test_all_on(self, tmp_path, monkeypatch, preopen):
        env = dict(self.ENV, **{RUN.PREOPEN_ENV: preopen})
        sim = sim_run(tmp_path, monkeypatch, self.ROWS, env, exact=True,
                      fill_at=(17.4, DOWN), cancel_lag=1)
        assert sends(sim, before=10.0) == []
        first = sends(sim)[:2]
        assert {e[2] for e in first} == {UP, DOWN}
        assert all(10.0 <= e[1] <= 12.1 and e[5] is True for e in first)
        assert first[0][1] == first[1][1]            # one step, both legs
        a = attr(sim)
        assert set(a["opening_held"]) == {MH.HELD_MIN_DELAY}
        assert a["spread_at_entry_ticks"] == 2
        #: patient until the post-fill move (32 s), then one capped taker
        assert len(W.takers(sim)) == 1
        t_x, f = crossing_step(sim)
        assert 32.0 <= t_x <= 34.1 and f["eval"]["by_move"] is True
        assert pair_all_in(sim) <= D("1.15")
        assert sim.side_live_max[0] <= 1 and sim.live_max[0] <= 2
