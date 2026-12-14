"""Durable async settlement retry (src/l5_btc5m_settle_retry.py)."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_settle_retry as SR
from src import l5_btc5m_runner as R

M1 = "btc-updown-5m-a"
M2 = "btc-updown-5m-b"


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeEx:
    """Minimal executor: pending derived from `settled`; idempotent settle,
    the other outcome raises (as Btc5mExecutor.settle does)."""

    def __init__(self, pending, provisional=()):
        self.pend = set(pending)
        self.settled = {}
        self.provisional = set(provisional)
        self.settle_calls = []
        self.syncs = 0

    def pending_settlement(self):
        return sorted(m for m in self.pend if m not in self.settled)

    def settle(self, m, up_won):
        self.settle_calls.append((m, up_won))
        if m in self.provisional:
            return {"provisional": True}
        if m in self.settled:
            if self.settled[m] != up_won:
                raise ValueError("already settled the other way")
            return {"already_settled": True, "settlement_pnl": "0"}
        self.settled[m] = up_won
        return {"settlement_pnl": "1.00"}

    def sync_reservation(self):
        self.syncs += 1
        return {"freed": True}


def terminal(px):
    return {"terminal": True, "settlement_px": D(px)}


NOT_YET = {"terminal": False, "not_terminal_reason": "STATE_NOT_TERMINAL"}


def mk(tmp_path, reads, clock, public=None, own=None, log=None):
    calls = []

    def read(m):
        calls.append(m)
        r = reads[m].pop(0) if isinstance(reads[m], list) else reads[m]
        if isinstance(r, Exception):
            raise r
        return r
    w = SR.SettleRetry(str(tmp_path / "s.json"), read_settlement=read,
                       read_public=public, own_outcome=own, clock=clock,
                       log=log)
    return w, calls


def test_delayed_publication_backoff_then_release(tmp_path):
    clk, ex = Clock(), FakeEx([M1])
    reads = {M1: [NOT_YET, NOT_YET, NOT_YET, terminal("1")]}
    w, calls = mk(tmp_path, reads, clk)
    w.apply(ex)
    t0 = clk.t
    for dt_ in range(0, 200):
        clk.t = t0 + dt_
        w.poll()
        w.apply(ex)
        if ex.settled:
            break
    # backoff 5, 10, 20 -> fourth read at +35 s
    assert len(calls) == 4 and clk.t == t0 + 35
    assert ex.settled == {M1: True} and ex.syncs == 1
    assert w.state == {}


def test_backoff_bounded():
    assert [SR.backoff_s(n) for n in (1, 2, 3, 4, 5, 50)] == \
        [5, 10, 20, 30, 30, 30]


def test_transient_read_failures_never_release(tmp_path):
    clk, ex = Clock(), FakeEx([M1])
    reads = {M1: [OSError("x"), TimeoutError(), terminal("0")]}
    w, calls = mk(tmp_path, reads, clk)
    w.apply(ex)
    w.poll(); w.apply(ex)
    assert not ex.settle_calls and ex.syncs == 0
    assert w.state[M1]["last_why"].startswith("READ_FAILED")
    clk.t += 5; w.poll(); w.apply(ex)
    assert not ex.settle_calls
    clk.t += 10; w.poll(); w.apply(ex)
    assert ex.settled == {M1: False}


def test_restart_mid_retry_resumes_backoff(tmp_path):
    clk, ex = Clock(), FakeEx([M1])
    reads = {M1: [NOT_YET, NOT_YET]}
    w, calls = mk(tmp_path, reads, clk)
    w.apply(ex); w.poll(); clk.t += 5; w.poll()
    assert w.state[M1]["attempts"] == 2
    # "restart": a new instance over the same state file and ledger
    reads2 = {M1: [terminal("1")]}
    w2, calls2 = mk(tmp_path, reads2, clk)
    assert w2.state[M1]["attempts"] == 2
    w2.apply(ex)
    w2.poll()
    assert calls2 == []                 # not due until +10 s
    clk.t += 10
    w2.poll(); w2.apply(ex)
    assert ex.settled == {M1: True}


def test_duplicate_events_are_idempotent(tmp_path):
    clk, ex = Clock(), FakeEx([M1])
    w, _ = mk(tmp_path, {M1: terminal("1")}, clk)
    w.apply(ex); w.poll()
    w.state[M1]["verdict"] = {"up_won": True, "settlement_px": "1"}
    w.apply(ex); w.apply(ex)
    assert ex.settle_calls == [(M1, True)] and ex.syncs == 1
    # elsewhere-settled (midwindow path) then a stale verdict: no rebook
    ex2 = FakeEx([M2]); ex2.settled[M2] = True
    w2, _ = mk(tmp_path, {M2: terminal("1")}, clk)
    w2.apply(ex2); w2.poll(); w2.apply(ex2)
    assert ex2.settle_calls == []


@pytest.mark.parametrize("own,pub", [("DOWN", None), (None, "DOWN"),
                                     ("UP", "DOWN")])
def test_conflict_holds_reserve_and_flags(tmp_path, own, pub, monkeypatch):
    clk, ex, logs = Clock(), FakeEx([M1]), []
    w, _ = mk(tmp_path, {M1: terminal("1")}, clk,
              public=lambda m: pub, own=lambda m: own,
              log=lambda k, r: logs.append((k, r)))
    w.apply(ex); w.poll(); out = w.apply(ex)
    assert out["held"] == [M1] and not ex.settle_calls and ex.syncs == 0
    assert any(k == SR.CONFLICT_EVENT for k, _ in logs)
    # every other settle path skips the held market
    monkeypatch.setattr(SR, "ACTIVE", w)

    class T:
        def settlement(self, m):
            return terminal("1")
    rec = R.reconcile_pending(ex, T())
    assert rec["settled"] == [] and rec["pending"][0]["why"] == \
        "SETTLE_CONFLICT_HELD"
    # hold survives restart
    w2, _ = mk(tmp_path, {M1: terminal("1")}, clk)
    assert M1 in w2.held()
    w2.apply(ex); w2.poll(); w2.apply(ex)
    assert not ex.settle_calls


def test_ledger_refuses_other_side_is_a_held_conflict(tmp_path):
    clk, ex = Clock(), FakeEx([M1])
    ex.pend.add(M1)
    ex.settle = lambda m, up: (_ for _ in ()).throw(ValueError("other way"))
    w, _ = mk(tmp_path, {M1: terminal("0")}, clk)
    w.apply(ex); w.poll(); out = w.apply(ex)
    assert out["held"] == [M1] and w.state[M1]["conflict"]["settle_refused"]


def test_release_only_on_authoritative_confirmation(tmp_path):
    clk, ex = Clock(), FakeEx([M1])
    # public says UP, own says UP, authoritative not terminal: nothing
    reads = {M1: [NOT_YET, {"terminal": True, "settlement_px": D("0.5")},
                  terminal("1")]}
    w, _ = mk(tmp_path, reads, clk, public=lambda m: "UP",
              own=lambda m: "UP")
    w.apply(ex); w.poll(); w.apply(ex)
    clk.t += 5; w.poll(); w.apply(ex)
    assert not ex.settle_calls and ex.syncs == 0
    clk.t += 10; w.poll(); w.apply(ex)
    assert ex.settled == {M1: True} and ex.syncs == 1


def test_provisional_settle_stays_pending(tmp_path):
    clk, ex = Clock(), FakeEx([M1], provisional=[M1])
    w, _ = mk(tmp_path, {M1: terminal("1")}, clk)
    w.apply(ex); w.poll(); out = w.apply(ex)
    assert out["pending"] == [M1] and ex.syncs == 0
    assert M1 in ex.pending_settlement()


def test_flag_default_off_and_no_holds_when_inactive(monkeypatch):
    assert SR.enabled({}) is False
    assert SR.enabled({SR.ENV: "ON"}) is True
    monkeypatch.setattr(SR, "ACTIVE", None)
    assert SR.held_markets() == frozenset()


def test_outcome_helpers():
    doc = {"market": {"slug": M1, "assetPriceTerms": {
        "settlementPrice": "100.5", "priceToBeat": "100"}}}
    assert SR.public_outcome(doc, M1) == "UP"
    assert SR.public_outcome({}, M1) is None
    assert SR.own_outcome([(99, 10.0), (399, 9.0)], 100, 400) == "DOWN"
    assert SR.own_outcome([], 100, 400) is None
