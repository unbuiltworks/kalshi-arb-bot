"""L5_BTC5M_OPEN_STALE_FRESH_RETRY (default OFF): a PRESEND_BOOK_STALE
refusal at the FLAT opening is followed, in the same step interval, by one
bounded wait for the next authenticated book frame and one early loop body
(the unchanged gates / pricing / `_place` / pre-send check).

Deterministic and offline, on the exact-clock rig of
tests/test_l5_btc5m_stale_recompute.py. Times are SIMULATED mechanism
figures, not venue or latency evidence.
"""
from __future__ import annotations

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_event_wakeup as EW
from tests import test_l5_btc5m_stale_recompute as SR

ENVS = SR.SRR_ENVS + (RUN.OPEN_STALE_RETRY_ENV, RUN.OPEN_STALE_RETRY_WAIT_ENV,
                      X.PRESEND_TOL_ENV, X.SIMUL_OPEN_ENV)
#: a size-only frame (same prices) 0.15 s in, seen by the 0.1 s slice at 0.2
FRAME_AT_02 = [(-100.0, EW.GOOD), (0.15, EW.GOOD)]


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)


def rig(tmp_path, monkeypatch, timeline=EW.QUIET, *, flag="ON", env=None,
        **kw):
    e = dict(env or {})
    if flag is not None:
        e[RUN.OPEN_STALE_RETRY_ENV] = flag
    return SR.rig(tmp_path, monkeypatch, timeline, srr=None, env=e, **kw)


class TestSwitch:

    @pytest.mark.parametrize("v,on", [(None, False), ("", False),
                                      ("on", False), ("1", False),
                                      ("true", False), ("ON", True),
                                      (" ON ", True)])
    def test_only_the_exact_spelling_enables_it(self, monkeypatch, v, on):
        if v is not None:
            monkeypatch.setenv(RUN.OPEN_STALE_RETRY_ENV, v)
        assert RUN.open_stale_retry_on() is on

    @pytest.mark.parametrize("raw,want", [(None, 0.5), ("x", 0.5),
                                          ("nan", 0.5), ("0", 0.1),
                                          ("0.3", 0.3), ("60", 2.0)])
    def test_the_wait_is_bounded(self, monkeypatch, raw, want):
        if raw is not None:
            monkeypatch.setenv(RUN.OPEN_STALE_RETRY_WAIT_ENV, raw)
        assert RUN.open_stale_retry_wait_s() == want


class TestUnsetParity:

    @pytest.mark.parametrize("timeline", [EW.QUIET, EW.busy(), EW.LATE],
                             ids=["quiet", "busy", "late"])
    @pytest.mark.parametrize("flag", [None, "", "on", "1", "OFF"])
    def test_unset_is_byte_identical(self, tmp_path, monkeypatch, timeline,
                                     flag):
        SR.stale_first(monkeypatch, 2)
        got = EW.fingerprint(rig(tmp_path / "branch", monkeypatch, timeline,
                                 flag=flag).trade())
        with monkeypatch.context() as mp:
            SR.original_srr(mp)
            SR.stale_first(mp, 2)
            want = EW.fingerprint(rig(tmp_path / "original", mp, timeline,
                                      flag=flag).trade())
        assert got == want
        assert any(e.get("refused") == [X.PRESEND_ABORT_REASON]
                   for e in got["events"]), "no stale refusal was compared"
        assert not any("stale_recompute" in e for e in got["events"])

    def test_the_older_switch_keeps_its_own_behaviour(self, tmp_path,
                                                      monkeypatch):
        """STALE_REFUSAL_RECOMPUTE=ON: this switch adds nothing."""
        SR.stale_first(monkeypatch, 1)
        a = EW.fingerprint(SR.rig(tmp_path / "a", monkeypatch,
                                  EW.QUIET).trade())
        SR.stale_first(monkeypatch, 1)
        b = EW.fingerprint(SR.rig(
            tmp_path / "b", monkeypatch, EW.QUIET,
            env={RUN.OPEN_STALE_RETRY_ENV: "ON"}).trade())
        assert a == b

    def test_on_without_a_stale_refusal_changes_nothing(self, tmp_path,
                                                        monkeypatch):
        off = rig(tmp_path / "off", monkeypatch, EW.busy(),
                  flag=None).trade()
        on = rig(tmp_path / "on", monkeypatch, EW.busy()).trade()
        assert on.calls == off.calls and on.venue.sent == off.venue.sent
        assert on.clock.sleeps == off.clock.sleeps
        assert on.ex.orders() == off.ex.orders()


class TestOpeningRetry:

    def test_simulated_before_after(self, tmp_path, monkeypatch):
        """SIMULATED: one stale refusal at t=0. Unset: the opening is sent
        a whole step later (5.0 s). ON, a frame at 0.2 s: sent at 0.2 s.
        ON, a silent book: sent after the 0.5 s bound."""
        SR.stale_first(monkeypatch, 1)
        off = rig(tmp_path / "off", monkeypatch, FRAME_AT_02,
                  flag=None).trade()
        SR.stale_first(monkeypatch, 1)
        on = rig(tmp_path / "on", monkeypatch, FRAME_AT_02).trade()
        SR.stale_first(monkeypatch, 1)
        silent = rig(tmp_path / "silent", monkeypatch, EW.QUIET).trade()
        assert off.times("submit")[0] == pytest.approx(RUN.STEP_S)
        assert on.times("submit")[0] == pytest.approx(0.2)
        assert silent.times("submit")[0] == pytest.approx(0.5)
        print("SIMULATED opening send after one stale refusal: unset %.1f s"
              "; ON with a frame at 0.2 s %.1f s; ON silent book %.1f s" % (
                  off.times("submit")[0], on.times("submit")[0],
                  silent.times("submit")[0]))
        # the same order, by the same pricing path
        assert on.sent()[0] == off.sent()[0] == silent.sent()[0]
        rc = SR.recomputes(on)
        assert len(rc) == 1
        assert rc[0]["stale_recompute"]["open_fresh_retry"] is True
        assert rc[0]["stale_recompute"]["fresh_frame"] is True
        assert SR.recomputes(silent)[0]["stale_recompute"][
            "fresh_frame"] is False
        # the reconciliation steps keep their times exactly
        assert SR.recon_times(on) == SR.recon_times(off)
        # the early body made the same account reads a step makes
        assert [k for t, k in on.calls if t == pytest.approx(0.2)] == [
            "open_orders", "positions", "submit"]
        assert len(on.risk_calls) == len(off.risk_calls) + 1
        assert len(on.halt_calls) == len(off.halt_calls) + 1

    def test_the_presend_check_still_refuses_the_retry(self, tmp_path,
                                                       monkeypatch):
        """Stale again inside the retry: nothing is sent until the next
        reconciliation step (one retry per step), which is refused too."""
        seen = SR.stale_first(monkeypatch, 3)
        r = rig(tmp_path, monkeypatch, EW.QUIET).trade()
        assert len(SR.aborted_rows(r)) == 3
        # refused at 0, at the retry (0.5), at the step (5.0); sent by the
        # second retry
        assert r.times("submit")[0] == pytest.approx(RUN.STEP_S + 0.5)
        assert seen["n"] >= 4
        assert len(set(SR.sent_coids(r))) == len(SR.sent_coids(r))
        assert not set(SR.sent_coids(r)) & set(SR.aborted_rows(r))

    def test_an_unreadable_refresh_is_never_retried(self, tmp_path,
                                                    monkeypatch):
        SR.stale_first(monkeypatch, 1, why="PRESEND_BOOK_UNREADABLE")
        r = rig(tmp_path, monkeypatch, EW.QUIET).trade()
        assert SR.recomputes(r) == []
        assert r.times("submit")[0] == pytest.approx(RUN.STEP_S)
        assert SR.srr_summary(r)["held"] == {"NOT_A_STALE_BOOK_REFUSAL": 1}

    def test_window_cap(self, tmp_path, monkeypatch):
        SR.stale_first(monkeypatch, 50)
        r = rig(tmp_path, monkeypatch, EW.QUIET).trade()
        assert len(SR.recomputes(r)) == \
            RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_DEFAULT
        assert SR.srr_summary(r)["held"].get("WINDOW_CAP", 0) > 0


class FakeEx:
    halted_reason = None

    def __init__(self, inv=None, live=None):
        self._inv = inv or {"UP": {"qty": "0"}, "DOWN": {"qty": "0"}}
        self._live = live or {}

    def inventory(self, market):
        return self._inv

    def live_orders(self):
        return self._live


class FakeSess:
    market = "m"

    def __init__(self, ex):
        self.ex = ex


class TestFlatOnly:

    def test_flat(self):
        assert RUN.open_stale_retry_not_flat(FakeSess(FakeEx())) is None

    def test_an_order_elsewhere_does_not_count(self):
        ex = FakeEx(live={"c": {"market": "other"}})
        assert RUN.open_stale_retry_not_flat(FakeSess(ex)) is None

    @pytest.mark.parametrize("ex", [
        FakeEx(inv={"UP": {"qty": "0.5"}, "DOWN": {"qty": "0"}}),
        FakeEx(live={"c": {"market": "m"}})])
    def test_inventory_or_a_working_order_is_not_an_opening(self, ex):
        assert RUN.open_stale_retry_not_flat(
            FakeSess(ex)) == "NOT_FLAT_OPENING"

    def test_unreadable(self):
        class Bad(FakeEx):
            def inventory(self, market):
                raise RuntimeError("x")
        assert RUN.open_stale_retry_not_flat(
            FakeSess(Bad())) == "LEDGER_UNREADABLE"

    def test_not_flat_end_to_end_waits_for_the_step(self, tmp_path,
                                                    monkeypatch):
        """A stale refusal when the window is no longer flat is left to the
        next step, exactly as with the switch unset."""
        monkeypatch.setattr(RUN, "open_stale_retry_not_flat",
                            lambda sess: "NOT_FLAT_OPENING")
        SR.stale_first(monkeypatch, 1)
        on = rig(tmp_path / "on", monkeypatch, EW.QUIET).trade()
        SR.stale_first(monkeypatch, 1)
        off = rig(tmp_path / "off", monkeypatch, EW.QUIET,
                  flag=None).trade()
        assert SR.recomputes(on) == []
        assert on.calls == off.calls and on.venue.sent == off.venue.sent
        assert on.clock.sleeps == off.clock.sleeps
        assert SR.srr_summary(on)["held"] == {"NOT_FLAT_OPENING": 1}
