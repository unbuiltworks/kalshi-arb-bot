"""Feature 2: EVENT_WAKEUP validation + L5_BTC5M_STALE_REFUSAL_RECOMPUTE.

Deterministic and offline: the exact-clock rig of
tests/test_l5_btc5m_event_wakeup.py (scripted venue, ledger, authorization,
fake authenticated feed) and the production runner + executor. The pre-send
guard's verdict is scripted where a STALE refusal must be produced on demand
(`stale_first`); everything else -- `_place`, the claim, the budgets, the
ledger, the loop -- is the production code. Mechanism only; nothing here is
venue or latency evidence.

Part A VALIDATES what L5_BTC5M_EVENT_WAKEUP does today around a pre-send
stale refusal, and pins its gaps:
  * a stale refusal is NOT a wake trigger: on an unchanged book the order
    is re-priced only at the next reconciliation step (STEP_S later);
  * it re-decides early only incidentally, when the book changes again and
    nothing of ours rests;
  * while any order of ours rests it never decides early (OWN_ORDERS_OPEN).

Part B proves the new, default-OFF recompute: OFF parity, one coalesced
recompute per step, the per-step / per-window caps and backoff, no
duplicate order, the pre-send guard still applied to the recomputed order,
the submission budget charged, and every fail-closed refusal.
"""
from __future__ import annotations

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_event_wakeup as EW
from tests import test_l5_btc5m_exec_corrections as EC

GOOD = EW.GOOD
QUIET = EW.QUIET
#: the book changes once, at t = 2.0 (a size-only churn: same prices)
ONE_CHANGE = [(-100.0, GOOD), (2.0, GOOD)]
SRR_ENVS = (RUN.STALE_RECOMPUTE_ENV, RUN.STALE_RECOMPUTE_MAX_PER_STEP_ENV,
            RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_ENV,
            RUN.STALE_RECOMPUTE_BACKOFF_ENV)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    for k in SRR_ENVS + (X.PRESEND_TOL_ENV, X.SIMUL_OPEN_ENV):
        monkeypatch.delenv(k, raising=False)


def stale_first(monkeypatch, n_stale, why="PRESEND_TOUCH_MOVED"):
    """The first `n_stale` pre-send checks refuse as `why`; the rest run the
    real guard. Returns the call counter."""
    seen = {"n": 0}
    real = X.presend_book_fault

    def fake(side, price, book, fresh, tol=None):
        seen["n"] += 1
        if seen["n"] <= n_stale:
            return {"why": why, "test": True}
        return real(side, price, book, fresh)
    monkeypatch.setattr(X, "presend_book_fault", fake)
    return seen


def rig(tmp_path, monkeypatch, timeline=QUIET, *, wake=None, srr="ON",
        presend="ON", env=None, **kw):
    e = dict(env or {})
    if srr is not None:
        e[RUN.STALE_RECOMPUTE_ENV] = srr
    if presend is not None:
        e[X.PRESEND_REFRESH_ENV] = presend
    else:
        monkeypatch.delenv(X.PRESEND_REFRESH_ENV, raising=False)
    return EW.Rig(tmp_path, monkeypatch, timeline, flag=wake, env=e, **kw)


def recomputes(r):
    return [e for e in r.steps() if "stale_recompute" in e]


def srr_summary(r):
    s = r.kinds("L5_BTC5M_STALE_RECOMPUTE_SUMMARY")
    return s[-1] if s else None


def aborted_rows(r):
    return {c: x for c, x in r.ex.orders().items() if x.get("presend_abort")}


def sent_coids(r):
    return [s["client_order_id"] for s in r.venue.sent]


def recon_times(r):
    return [e["t_in_window_s"] for e in r.steps()
            if "stale_recompute" not in e
            and (e.get("wake") or {}).get("decide") is not True]


# ======================================================================
# A. EVENT_WAKEUP TODAY (validation; the recompute switch is OFF)
# ======================================================================
class TestEventWakeupToday:

    def test_a_stale_refusal_is_not_a_wake_trigger(self, tmp_path,
                                                   monkeypatch):
        """GAP 1: unchanged book, EVENT_WAKEUP=ON: the stale-refused order
        waits a whole STEP_S for the next reconciliation step."""
        stale_first(monkeypatch, 1)
        r = rig(tmp_path, monkeypatch, QUIET, wake="ON", srr=None).trade()
        first = r.steps()[0]
        assert first["refused"] == [X.PRESEND_ABORT_REASON]
        assert r.early() == []
        assert r.summary()["wakes"] == 0
        assert r.times("submit")[0] == pytest.approx(RUN.STEP_S)
        assert srr_summary(r) is None

    def test_it_re_decides_early_only_if_the_book_changes_again(
            self, tmp_path, monkeypatch):
        """What it DOES cover: nothing of ours rests after the abort, so a
        LATER book change wakes an early decision (>= the 1 s minimum
        interval after the step), which re-prices the order."""
        stale_first(monkeypatch, 1)
        r = rig(tmp_path, monkeypatch, ONE_CHANGE, wake="ON",
                srr=None).trade()
        assert len(r.early()) == 1
        e = r.early()[0]
        assert e["wake"]["kind"] == RUN.WAKE_BOOK
        assert e["t_in_window_s"] == pytest.approx(2.0, abs=0.11)
        assert r.times("submit")[0] == pytest.approx(e["t_in_window_s"])

    def test_no_early_decision_while_an_order_of_ours_rests(
            self, tmp_path, monkeypatch):
        """GAP 2: once an order rests, a busy book wakes the loop but no
        early decision is taken (OWN_ORDERS_OPEN): a stale refusal of a
        second leg beside a resting first leg would wait for the step."""
        r = rig(tmp_path, monkeypatch, EW.busy(), wake="ON", srr=None,
                presend=None).trade()
        assert r.venue.sent
        assert r.summary()["held"].get("OWN_ORDERS_OPEN", 0) > 0
        polls = {round(t, 2) for t in r.times("order")}
        assert polls <= {e["t_in_window_s"] for e in r.steps("RECONCILE")}

    def test_wake_flags_off_wake_wait_is_one_plain_sleep(self, tmp_path,
                                                         monkeypatch):
        r = rig(tmp_path, monkeypatch, QUIET, wake=None, srr=None).trade()
        assert RUN.WAKE_SLICE_S not in r.clock.sleeps
        assert not r.kinds("L5_BTC5M_WAKE_SUMMARY")


# ======================================================================
# B1. SWITCH AND BOUNDS
# ======================================================================
class TestSwitch:

    def test_only_the_exact_spelling_enables_it(self, monkeypatch):
        for v, on in (("ON", True), (" ON ", True), ("on", False),
                      ("1", False), ("", False), ("YES", False)):
            monkeypatch.setenv(RUN.STALE_RECOMPUTE_ENV, v)
            assert RUN.stale_recompute_on() is on
        monkeypatch.delenv(RUN.STALE_RECOMPUTE_ENV)
        assert RUN.stale_recompute_on() is False

    @pytest.mark.parametrize("env,key,want", [
        ({}, "max_per_step", 1),
        ({}, "max_per_window", 3),
        ({}, "backoff_s", 0.25),
        ({RUN.STALE_RECOMPUTE_MAX_PER_STEP_ENV: "9"}, "max_per_step", 2),
        ({RUN.STALE_RECOMPUTE_MAX_PER_STEP_ENV: "0"}, "max_per_step", 0),
        ({RUN.STALE_RECOMPUTE_MAX_PER_STEP_ENV: "-1"}, "max_per_step", 1),
        ({RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_ENV: "500"},
         "max_per_window", 10),
        ({RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_ENV: "x"}, "max_per_window", 3),
        ({RUN.STALE_RECOMPUTE_BACKOFF_ENV: "0"}, "backoff_s", 0.1),
        ({RUN.STALE_RECOMPUTE_BACKOFF_ENV: "-5"}, "backoff_s", 0.1),
        ({RUN.STALE_RECOMPUTE_BACKOFF_ENV: "nan"}, "backoff_s", 0.25),
        ({RUN.STALE_RECOMPUTE_BACKOFF_ENV: "fast"}, "backoff_s", 0.25),
        ({RUN.STALE_RECOMPUTE_BACKOFF_ENV: "inf"}, "backoff_s", 2.0),
        ({RUN.STALE_RECOMPUTE_BACKOFF_ENV: "0.5"}, "backoff_s", 0.5),
    ])
    def test_bounds_cannot_be_configured_looser(self, monkeypatch, env, key,
                                                want):
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        assert RUN.stale_recompute_config()[key] == want


# ======================================================================
# B2. OFF PARITY
# ======================================================================
def original_srr(mp):
    """Put the original statements back where the recompute calls stand."""
    mp.setattr(RUN, "stale_recompute_begin", lambda sess: None)
    mp.setattr(RUN, "stale_recompute_public_book",
               lambda sess, wk, read: RUN.wake_public_book(sess, wk, read))
    mp.setattr(RUN, "stale_recompute_log_fields", lambda sess, wk: {})
    mp.setattr(RUN, "stale_recompute_end", lambda sess: None)
    mp.setattr(RUN, "stale_recompute_wait",
               lambda sess, stop_at, prev=None, g=None, rep=None:
               RUN.wake_wait(sess, stop_at, prev, g))


class TestOffParity:

    @pytest.mark.parametrize("timeline", [QUIET, EW.busy(), EW.LATE],
                             ids=["quiet", "busy", "late"])
    @pytest.mark.parametrize("wake", [None, "ON"])
    @pytest.mark.parametrize("flag", [None, "", "on", "1", "OFF"])
    def test_off_is_byte_identical(self, tmp_path, monkeypatch, timeline,
                                   wake, flag):
        stale_first(monkeypatch, 2)
        got = EW.fingerprint(rig(tmp_path / "branch", monkeypatch, timeline,
                                 wake=wake, srr=flag).trade())
        with monkeypatch.context() as mp:
            original_srr(mp)
            stale_first(mp, 2)
            want = EW.fingerprint(rig(tmp_path / "original", mp, timeline,
                                      wake=wake, srr=flag).trade())
        assert got == want
        assert got["events"]
        assert any(e.get("refused") == [X.PRESEND_ABORT_REASON]
                   for e in got["events"]), "no stale refusal was compared"
        assert not any("stale_recompute" in e for e in got["events"])
        assert not any(e["kind"] == "L5_BTC5M_STALE_RECOMPUTE_SUMMARY"
                       for e in got["events"])

    def test_off_matches_the_pre_wake_original_loop(self, tmp_path,
                                                    monkeypatch):
        """Both features off: the loop as it was before either existed."""
        stale_first(monkeypatch, 1)
        got = EW.fingerprint(rig(tmp_path / "b", monkeypatch, QUIET,
                                 srr=None).trade())
        with monkeypatch.context() as mp:
            EW.original_loop(mp)
            original_srr(mp)
            stale_first(mp, 1)
            want = EW.fingerprint(rig(tmp_path / "o", mp, QUIET,
                                      srr=None).trade())
        assert got == want

    def test_on_without_a_stale_refusal_changes_nothing(self, tmp_path,
                                                        monkeypatch):
        """ON but nothing refused stale: same calls, sends and ledger; the
        only difference is the window summary line."""
        off = rig(tmp_path / "off", monkeypatch, EW.busy(),
                  srr=None).trade()
        on = rig(tmp_path / "on", monkeypatch, EW.busy()).trade()
        assert on.calls == off.calls and on.venue.sent == off.venue.sent
        assert on.clock.sleeps == off.clock.sleeps
        assert on.ex.orders() == off.ex.orders()
        assert recomputes(on) == []
        assert srr_summary(on)["recomputes"] == 0


# ======================================================================
# B3. THE RECOMPUTE
# ======================================================================
class TestRecompute:

    def test_one_stale_refusal_is_re_planned_at_once(self, tmp_path,
                                                     monkeypatch):
        stale_first(monkeypatch, 1)
        off = rig(tmp_path / "off", monkeypatch, QUIET, srr=None).trade()
        stale_first(monkeypatch, 1)
        on = rig(tmp_path / "on", monkeypatch, QUIET).trade()
        rc = recomputes(on)
        assert len(rc) == 1
        assert rc[0]["t_in_window_s"] == pytest.approx(
            RUN.STALE_RECOMPUTE_BACKOFF_DEFAULT_S)
        assert rc[0]["stale_recompute"]["refused"] == ["PRESEND_TOUCH_MOVED"]
        # the order the OFF loop sent a whole step later, sent now
        assert on.times("submit")[0] == pytest.approx(0.25)
        assert off.times("submit")[0] == pytest.approx(RUN.STEP_S)
        assert on.sent()[0] == off.sent()[0]
        # the reconciliation steps keep their times exactly
        assert recon_times(on) == recon_times(off)
        # the recompute sent no polling read (nothing rested)
        assert [k for t, k in on.calls if t == pytest.approx(0.25)] == [
            "open_orders", "positions", "submit"]
        s = srr_summary(on)
        assert s["recomputes"] == 1 and s["held"] == {}

    def test_with_event_wakeup_on_too(self, tmp_path, monkeypatch):
        stale_first(monkeypatch, 1)
        off = rig(tmp_path / "off", monkeypatch, QUIET, wake="ON",
                  srr=None).trade()
        stale_first(monkeypatch, 1)
        on = rig(tmp_path / "on", monkeypatch, QUIET, wake="ON").trade()
        assert len(recomputes(on)) == 1
        assert on.times("submit")[0] == pytest.approx(0.25)
        # never MORE reconciliation steps or polls than with it off
        assert on.summary()["reconciliation_steps"] <= \
            off.summary()["reconciliation_steps"]
        # the recompute itself polled nothing (nothing rested). Over the
        # window there can be one MORE poll than off: the order rests from
        # 0.25 s instead of 5 s, so one more reconciliation step finds it
        assert not [k for t, k in on.calls
                    if t == pytest.approx(0.25) and k == "order"]
        assert on.n("order") <= off.n("order") + 1


# ======================================================================
# B4. COALESCING (a two-leg opening set, both legs refused in one step)
# ======================================================================
class TestCoalescing:

    def test_one_recompute_for_a_whole_refused_set(self, tmp_path,
                                                   monkeypatch):
        monkeypatch.setenv(RUN.STALE_RECOMPUTE_ENV, "ON")
        sim, calls = EC._sim(tmp_path, monkeypatch, presend=True, simul=True)
        EC._stale_first(monkeypatch, 1)        # leg 1 stale -> set aborted
        sim.session.run()
        rows = sim.ex._ledger["orders"]
        aborted = [c for c, r in rows.items() if r.get("presend_abort")]
        assert len(aborted) == 2
        rc = [e for e in sim.steps() if "stale_recompute" in e]
        first = rc[0]["stale_recompute"]
        assert first["n"] == 1 and first["coalesced_refusals"] == 2
        assert set(first["client_order_ids"]) == set(aborted)
        assert set(first["refused"]) == {"PRESEND_TOUCH_MOVED",
                                         "PRESEND_SIBLING_STALE"}
        summ = [e for e in sim.session.events
                if e["kind"] == "L5_BTC5M_STALE_RECOMPUTE_SUMMARY"][0]
        assert summ["recomputes"] == 1
        assert summ["refusals_coalesced"] == 1
        # the set was re-proposed by the recompute, with NEW ids
        sent = [c["intent"]["client_order_id"] for c in calls]
        assert calls and not (set(aborted) & set(sent))
        assert len(sent) == len(set(sent))


# ======================================================================
# B5. CAPS AND BACKOFF (every pre-send check refuses stale)
# ======================================================================
class TestCaps:

    def test_window_cap_step_cap_and_backoff(self, tmp_path, monkeypatch):
        seen = stale_first(monkeypatch, 10 ** 6)
        r = rig(tmp_path, monkeypatch, QUIET).trade()
        rc = recomputes(r)
        s = srr_summary(r)
        assert len(rc) == s["recomputes"] == 3
        assert s["backoff_s"] == [0.25, 0.5, 1.0]
        # a recompute never chains (the third one's refusal is the window
        # cap, checked first)
        assert s["held"]["STEP_CAP"] == 2
        assert s["held"]["WINDOW_CAP"] > 0
        assert all(e["stale_recompute"]["chain"] == 1 for e in rc)
        # nothing was ever sent; every attempt went through the guard
        assert r.venue.sent == []
        assert seen["n"] == len(aborted_rows(r))

    def test_window_cap_is_configurable_down(self, tmp_path, monkeypatch):
        stale_first(monkeypatch, 10 ** 6)
        r = rig(tmp_path, monkeypatch, QUIET, env={
            RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_ENV: "1"}).trade()
        assert len(recomputes(r)) == 1

    def test_zero_disables_recomputes(self, tmp_path, monkeypatch):
        stale_first(monkeypatch, 10 ** 6)
        r = rig(tmp_path, monkeypatch, QUIET, env={
            RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_ENV: "0"}).trade()
        assert recomputes(r) == []

    def test_per_step_two_allows_one_chain_of_two(self, tmp_path,
                                                  monkeypatch):
        stale_first(monkeypatch, 10 ** 6)
        r = rig(tmp_path, monkeypatch, QUIET, env={
            RUN.STALE_RECOMPUTE_MAX_PER_STEP_ENV: "2"}).trade()
        rc = recomputes(r)
        assert [e["stale_recompute"]["chain"] for e in rc] == [1, 2, 1]
        # the chain's two recomputes: 0.25 then 0.5 s of backoff after it
        assert rc[0]["t_in_window_s"] == pytest.approx(0.25)
        assert rc[1]["t_in_window_s"] == pytest.approx(0.75)

    def test_recomputes_never_add_reconciliation_steps(self, tmp_path,
                                                       monkeypatch):
        stale_first(monkeypatch, 10 ** 6)
        off = rig(tmp_path / "off", monkeypatch, QUIET, srr=None).trade()
        stale_first(monkeypatch, 10 ** 6)
        on = rig(tmp_path / "on", monkeypatch, QUIET).trade()
        assert recon_times(on) == recon_times(off)
        assert len(on.risk_calls) == len(off.risk_calls) + 3


# ======================================================================
# B6. NO DUPLICATE ORDER, GUARD STILL APPLIED, BUDGET CHARGED
# ======================================================================
class TestSafety:

    def test_no_duplicate_order(self, tmp_path, monkeypatch):
        stale_first(monkeypatch, 1)
        r = rig(tmp_path, monkeypatch, QUIET).trade()
        ab = aborted_rows(r)
        assert len(ab) == 1
        sent = sent_coids(r)
        assert sent and len(sent) == len(set(sent))
        assert not (set(ab) & set(sent))
        (row,) = ab.values()
        assert row["state"] == X.CANCELLED and not row["venue_order_id"]
        # at the recompute instant exactly one order was sent
        assert r.n("submit") == len(sent)
        assert r.times("submit").count(pytest.approx(0.25)) == 1

    def test_the_presend_guard_applies_to_the_recomputed_order(
            self, tmp_path, monkeypatch):
        """Two stale verdicts: the step's order AND the recompute's order
        are refused (nothing sent); the next step's order passes."""
        seen = stale_first(monkeypatch, 2)
        r = rig(tmp_path, monkeypatch, QUIET).trade()
        rc = recomputes(r)
        assert rc[0]["refused"] == [X.PRESEND_ABORT_REASON]
        assert len(aborted_rows(r)) == 2
        assert r.times("submit")[0] == pytest.approx(RUN.STEP_S)
        assert seen["n"] >= 3
        assert srr_summary(r)["held"]["STEP_CAP"] == 1

    def test_the_guard_uses_the_recomputes_own_decision_book(
            self, tmp_path, monkeypatch):
        books = []
        real = X.presend_book_fault
        n = {"k": 0}

        def spy(side, price, book, fresh, tol=None):
            n["k"] += 1
            books.append(dict(book or {}))
            if n["k"] == 1:
                return {"why": "PRESEND_TOUCH_MOVED"}
            return real(side, price, book, fresh)
        monkeypatch.setattr(X, "presend_book_fault", spy)
        r = rig(tmp_path, monkeypatch, QUIET).trade()
        assert len(recomputes(r)) == 1 and len(books) >= 2
        assert books[1].get("bid") is not None

    def test_the_recomputed_order_is_charged_to_the_replace_budget(
            self, tmp_path, monkeypatch):
        stale_first(monkeypatch, 1)
        r = rig(tmp_path, monkeypatch, QUIET).trade()
        rows = r.ex.orders()
        sent = sent_coids(r)
        assert rows[sent[0]]["klass"] == "REPLACE"

    def test_the_recompute_spends_a_replace_ticket(self, tmp_path,
                                                   monkeypatch):
        """REPLACE budget of 1: the recompute's order takes it, so the
        controller's later requote is refused REPLACE_BUDGET_EXHAUSTED."""
        stale_first(monkeypatch, 1)
        r = rig(tmp_path, monkeypatch, QUIET,
                env={"L5_LIVE_AUTH_MAX_REPLACE": "1"}).trade()
        assert len(recomputes(r)) == 1 and r.n("submit") == 1
        assert any("REPLACE_BUDGET_EXHAUSTED" in str(x)
                   for e in r.steps() for x in e["refused"])

    def test_an_exhausted_budget_binds_after_a_recompute(self, tmp_path,
                                                         monkeypatch):
        """A refused (aborted) recompute still spent its claim: with one
        REPLACE ticket nothing more is ever sent."""
        stale_first(monkeypatch, 2)
        r = rig(tmp_path, monkeypatch, QUIET,
                env={"L5_LIVE_AUTH_MAX_REPLACE": "1"}).trade()
        assert len(recomputes(r)) == 1
        assert r.venue.sent == []
        assert r.steps()[2]["refused"] == [
            "AUTHORIZATION:REPLACE_BUDGET_EXHAUSTED"]

    def test_the_window_order_cap_refuses_the_recompute(self, tmp_path,
                                                        monkeypatch):
        """REWRITTEN (parent 199982dff made the cap count only orders that
        were SENT, which left this test failing and the aborted attempts
        unbounded). The rule now pinned:
          * an order aborted before sending does not spend the send cap, so
            with cap 1 the recompute after ONE abort may send that one order;
          * the send cap itself still refuses everything after it;
          * aborted attempts have their own per-window bound
            (X.WINDOW_ABORT_LIMIT): a recompute is permitted only inside it
            and refused WINDOW_PRESEND_ABORT_CAP beyond it (next test)."""
        stale_first(monkeypatch, 1)
        r = rig(tmp_path, monkeypatch, QUIET,
                env={X.WINDOW_ORDER_CAP_ENV: "1"}).trade()
        rc = recomputes(r)
        assert len(rc) == 1 and not rc[0]["refused"]
        assert len(aborted_rows(r)) == 1
        assert len(r.venue.sent) == 1
        sent = [x for x in r.ex.orders().values() if not x.get("presend_abort")]
        assert len(sent) == 1
        refused = [w for e in r.steps() for w in (e.get("refused") or ())]
        assert "WINDOW_PRESEND_ABORT_CAP" not in refused

    def test_recomputes_stop_at_the_window_abort_bound(self, tmp_path,
                                                       monkeypatch):
        """Every pre-send check refuses: nothing is ever sent, and the
        attempts stop at the abort bound whatever the recompute settings
        allow (their own ceiling is 10 per window, above the bound)."""
        stale_first(monkeypatch, 10 ** 6)
        r = rig(tmp_path, monkeypatch, QUIET,
                env={X.WINDOW_ORDER_CAP_ENV: "1",
                     RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_ENV: "10",
                     RUN.STALE_RECOMPUTE_MAX_PER_STEP_ENV: "2"}).trade()
        assert r.venue.sent == []
        assert len(aborted_rows(r)) == X.WINDOW_ABORT_LIMIT == 6
        assert len(r.ex.orders()) == X.WINDOW_ABORT_LIMIT
        refused = [w for e in r.steps() for w in (e.get("refused") or ())]
        assert "WINDOW_PRESEND_ABORT_CAP" in refused
        assert "WINDOW_ORDER_CAP" not in refused
        # recomputes ran, and none of them sent or exceeded the bound
        assert recomputes(r)


# ======================================================================
# B7. FAIL CLOSED
# ======================================================================
class FakeEx:
    def __init__(self, live=None, rows=None, halted=None):
        self._live, self._rows, self.halted_reason = (
            live or {}, rows or {}, halted)

    def live_orders(self):
        return self._live

    def orders(self):
        return self._rows


class FakeSess:
    def __init__(self, ex, t=100.0):
        self.ex, self.t = ex, t

    def clock(self):
        return self.t


OK_ROW = {"state": X.CANCELLED, "venue_order_id": None, "filled_qty": "0",
          "presend_abort": {"why": "PRESEND_TOUCH_MOVED"}}
ABORT = [{"why": "PRESEND_TOUCH_MOVED", "client_order_id": "c1"}]


def verdict(monkeypatch, *, ex=None, aborts=ABORT, g=None, rep=None,
            stop_at=200.0, n=0, chain=0, public=True):
    monkeypatch.setenv(RUN.STALE_RECOMPUTE_ENV, "ON")
    st = {"cfg": RUN.stale_recompute_config(), "n": n, "chain": chain,
          "public": {"bid": 1} if public else None}
    ex = ex or FakeEx(rows={"c1": dict(OK_ROW)})
    return RUN.stale_recompute_refusal(
        FakeSess(ex), st, stop_at, {"ok": True} if g is None else g,
        rep or {}, aborts, 0.25)


class TestFailClosed:

    def test_baseline_allows(self, monkeypatch):
        assert verdict(monkeypatch) is None

    @pytest.mark.parametrize("aborts", [
        [{"why": "PRESEND_BOOK_UNREADABLE", "client_order_id": "c1"}],
        [{"why": "PRESEND_DECISION_BOOK_UNREADABLE",
          "client_order_id": "c1"}],
        [{"why": "PRESEND_PRICE_UNREADABLE", "client_order_id": "c1"}],
        [{"why": "PRESEND_SIBLING_STALE", "client_order_id": "c1"}],
        ABORT + [{"why": "PRESEND_BOOK_UNREADABLE",
                  "client_order_id": "c1"}],
    ])
    def test_only_stale_book_refusals_recompute(self, monkeypatch, aborts):
        assert verdict(monkeypatch, aborts=aborts) == \
            "NOT_A_STALE_BOOK_REFUSAL"

    def test_unreadable_refresh_end_to_end_is_not_recomputed(
            self, tmp_path, monkeypatch):
        stale_first(monkeypatch, 1, why="PRESEND_BOOK_UNREADABLE")
        r = rig(tmp_path, monkeypatch, QUIET).trade()
        assert recomputes(r) == []
        assert srr_summary(r)["held"] == {"NOT_A_STALE_BOOK_REFUSAL": 1}

    @pytest.mark.parametrize("kw,want", [
        ({"g": {"ok": False}}, "GATES_REFUSED"),
        ({"rep": {"halted_reason": "X"}}, "EXECUTOR_REFUSED"),
        ({"rep": {"arming_refusal": "X"}}, "EXECUTOR_REFUSED"),
        ({"n": 3}, "WINDOW_CAP"),
        ({"chain": 1}, "STEP_CAP"),
        ({"stop_at": 104.0}, "LAST_INTERVAL"),
        ({"public": False}, "NO_PUBLIC_RECORD"),
        ({"ex": FakeEx(rows={"c1": dict(OK_ROW)}, halted="H")},
         "LEDGER_HALTED"),
        ({"ex": FakeEx(live={"o": {"state": X.UNCERTAIN,
                                   "venue_order_id": "v"}},
                       rows={"c1": dict(OK_ROW)})}, "ORDER_STATE_UNKNOWN"),
        ({"ex": FakeEx(live={"o": {"state": X.LIVE,
                                   "venue_order_id": None}},
                       rows={"c1": dict(OK_ROW)})}, "ORDER_STATE_UNKNOWN"),
        ({"ex": FakeEx(live={"o": {"state": X.LIVE, "venue_order_id": "v",
                                   "cancel_requested": True}},
                       rows={"c1": dict(OK_ROW)})}, "CANCEL_PENDING"),
        ({"ex": FakeEx(rows={})}, "ABORT_NOT_CONFIRMED"),
        ({"ex": FakeEx(rows={"c1": dict(OK_ROW, state=X.LIVE)})},
         "ABORT_NOT_CONFIRMED"),
        ({"ex": FakeEx(rows={"c1": dict(OK_ROW, venue_order_id="v")})},
         "ABORT_NOT_CONFIRMED"),
        ({"ex": FakeEx(rows={"c1": dict(OK_ROW, filled_qty="1")})},
         "ABORT_NOT_CONFIRMED"),
    ])
    def test_every_doubt_is_a_no(self, monkeypatch, kw, want):
        assert verdict(monkeypatch, **kw) == want

    def test_a_resting_live_order_with_a_venue_id_does_not_block(
            self, monkeypatch):
        ex = FakeEx(live={"o": {"state": X.LIVE, "venue_order_id": "v"}},
                    rows={"c1": dict(OK_ROW)})
        assert verdict(monkeypatch, ex=ex) is None

    def test_unreadable_ledger(self, monkeypatch):
        class Boom(FakeEx):
            def live_orders(self):
                raise RuntimeError("x")
        assert verdict(monkeypatch, ex=Boom()) == "LEDGER_UNREADABLE"

    def test_a_halted_window_takes_no_recompute(self, tmp_path,
                                                monkeypatch):
        stale_first(monkeypatch, 10 ** 6)
        r = rig(tmp_path, monkeypatch, QUIET,
                halt=lambda: {"ok": False, "reason": "TEST"}).trade()
        assert recomputes(r) == []
        assert r.venue.sent == []
