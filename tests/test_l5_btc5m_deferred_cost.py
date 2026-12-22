"""Offline phase attribution. No real venue calls, latency targets or sleeps."""
import os
import stat
from types import SimpleNamespace

import pytest

from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_open_presend_redecide as RD


def run_pair(tmp_path, mp, *, detail=True, retry=True, link=False):
    mp.setenv(LAT.MEASURE_ENV, "ON")
    mp.setenv(LAT.DETAIL_ENV, "ON" if detail else "OFF")
    mp.setenv(X.OPEN_PAIR_LINK_ENV, "ON" if link else "OFF")
    mp.delenv(X.OPEN_PAIR_ABORT_ENV, raising=False)
    initial, fresh = RD.e2e_books()[0]
    sim, sc, _ = RD.run(tmp_path, mp, flag="ON", decisions=[initial],
                        presend=[fresh if retry else initial] * 4)
    assert len(sim.steps()[0]["placed"]) == 2
    return sim, sim.steps()[0]["latency"]


@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize("link", [False, True])
def test_cost_split(tmp_path, monkeypatch, retry, link):
    _, rec = run_pair(tmp_path, monkeypatch, retry=retry, link=link)
    assert rec["prepare"][-1]["phase"] == "pair_dispatch"
    dispatch = len(rec["prepare"])
    before = [r for r in rec["ledger_us"] if r["after"] < dispatch]
    after = [r for r in rec["ledger_us"] if r["after"] == dispatch]
    # First opening and possible abort plus replacement. Two ACK writes.
    assert len(before) == (3 - int(link)) * (1 + int(retry)) + 2 * int(retry)
    assert len(after) == 2
    for r in before + after:
        assert set(r) == {"after", "encode", "write_flush", "file_sync",
                          "close_replace", "directory", "bytes", "cpu"}
        assert all(type(x) is int and x >= 0 for x in r.values()) and r["bytes"] > 0
    assert [r["side"] for r in rec["deferred_us"]] == ["UP", "DOWN"]
    for r in rec["deferred_us"]:
        assert set(r) == {"side", "worker", "await_finish"}
        assert min(r["worker"], r["await_finish"]) >= 0


def test_local_processing_delay_is_not_worker_time(tmp_path, monkeypatch):
    # Advance only the measurement clock, once per ledger file sync.
    t = [0]
    monkeypatch.setattr(LAT, "cost_clock", lambda: t[0])
    sync = X.os.fsync
    original = X.Btc5mExecutor._save
    active = []

    def save(ex):
        active.append(True)
        try:
            return original(ex)
        finally:
            active.pop()

    monkeypatch.setattr(X.Btc5mExecutor, "_save", save)

    def controlled_sync(fd):
        if active and stat.S_ISREG(os.fstat(fd).st_mode):
            t[0] += 4000000000
        sync(fd)

    monkeypatch.setattr(X.os, "fsync", controlled_sync)
    _, rec = run_pair(tmp_path, monkeypatch)
    dispatch = len(rec["prepare"])
    assert sum(r["file_sync"] for r in rec["ledger_us"] if r["after"] < dispatch) == 32000000
    assert [r["worker"] for r in rec["deferred_us"]] == [0, 0]
    assert [r["await_finish"] for r in rec["deferred_us"]] == [0, 4000000]


def test_detail_off_and_faulty_meter_do_not_change_orders(tmp_path, monkeypatch):
    off, t = run_pair(tmp_path / "off", monkeypatch, detail=False)
    assert "ledger_us" not in t and "deferred_us" not in t

    def unavailable():
        raise OSError("injected")

    monkeypatch.setattr(LAT, "time", SimpleNamespace(monotonic_ns=unavailable, time=LAT.time.time))
    on, t = run_pair(tmp_path / "on", monkeypatch)
    assert "ledger_us" not in t and "deferred_us" not in t
    assert sorted((i["side"], i["price"], i["qty"]) for i in off.venue.sent) == sorted(
        (i["side"], i["price"], i["qty"]) for i in on.venue.sent)
    assert not off.ex.halted_reason and not on.ex.halted_reason


def test_bounds_and_reverse_clock(monkeypatch):
    rec = {"prepare": [None], "submit_legs": []}
    ex = SimpleNamespace(_lat={"step": rec})
    t = [9000]
    monkeypatch.setattr(LAT, "cost_clock", lambda: t[0])
    meter = LAT.save_meter(ex)
    t[0] = 8000
    meter("directory", 10)
    LAT.note_worker(ex, "DOWN", 0, 9000)
    assert "ledger_us" not in rec and "deferred_us" not in rec
    for _ in range(24):
        m = LAT.save_meter(ex)
        if m:
            m("directory", 10)
        LAT.note_worker(ex, "UP", 0, 6000)
    assert len(rec["ledger_us"]) == 16
    assert rec["deferred_us"] == [{"side": "UP", "worker": 6, "await_finish": 2}] * 8
