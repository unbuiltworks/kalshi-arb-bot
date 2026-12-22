"""Bounded optional duration measurements. No real venue or sleep."""
import json
from types import SimpleNamespace

import pytest

from src import l5_btc5m_c6_timing as L
from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_open_presend_redecide as RD


def prepare(mp):
    mp.setenv(L.MEASURE_ENV, "ON")
    mp.setenv(L.DETAIL_ENV, "ON")
    clock = SimpleNamespace(t=100.0, elapsed=0, cpu=0)
    mp.setattr(L, "wall", lambda: clock.t)
    mp.setattr(L, "time", SimpleNamespace(monotonic_ns=lambda: clock.elapsed,
                                           thread_time_ns=lambda: clock.cpu))
    limiter = SimpleNamespace(total_wait_s=0.5)
    ex = SimpleNamespace(transport=SimpleNamespace(limiter=limiter),
                         _step_acct_rows=(98., ["private"], ["sensitive"]))
    L.begin_step(ex, "test")
    L.note_decision(ex)
    return ex, clock, limiter


def test_clock_cpu_shared_pacer_and_last_sample_age(monkeypatch):
    x, c, p = prepare(monkeypatch)
    L.note_prepare(x, "account_start", "UP")
    c.elapsed, c.cpu, p.total_wait_s = 265000000, 3000000, .75
    L.note_prepare(x, "account_done", "UP", reused=False)
    L.note_prepare(x, "claim", "UP")
    c.elapsed, c.cpu = 565000000, 9000000
    L.note_prepare(x, "reserve", "UP")
    c.elapsed, c.cpu = 620000000, 10000000
    L.note_prepare(x, "ledger", "UP")
    c.t = 102.25
    L.note_prepare(x, "pair_dispatch")
    result = L.end_step(x)
    assert result["work_us"] == {"2": [265000, 3000, False, 250000],
                                 "4": [300000, 6000], "5": [55000, 1000]}
    assert result["dispatch_rows_age_ms"] == [4250]
    log = json.dumps(L.step_fields({"latency": result}))
    assert all(k not in log for k in ("private", "sensitive", "_prep_start"))


@pytest.mark.parametrize("which", ["missing", "reset", "other_side", "other_decision",
                                    "reversed", "bad_clock", "incomplete"])
def test_no_misattribution(monkeypatch, which):
    x, c, p = prepare(monkeypatch)
    if which == "missing":
        del x.transport.limiter
    L.note_prepare(x, "account_start", "UP")
    if which == "reset":
        p.total_wait_s = 0
    elif which == "other_decision":
        L.note_decision(x)
    elif which == "reversed":
        c.elapsed = -10
    elif which == "bad_clock":
        del L.time.thread_time_ns
    if which != "incomplete":
        L.note_prepare(x, "account_done", "DOWN" if which == "other_side" else "UP",
                       reused=True)
    x._step_acct_rows = (c.t + 0.1, (), ())
    L.note_prepare(x, "pair_dispatch")
    result = L.end_step(x)
    assert "_prep_start" not in result and "dispatch_rows_age_ms" not in result
    if which in ("missing", "reset"):
        assert result["work_us"]["2"] == [0, 0, True, None]
    else:
        assert "work_us" not in result


@pytest.mark.parametrize("detail,snapshot", [(True,True), (True,False), (False,True)])
def test_synthetic_account_sources(tmp_path, monkeypatch, detail, snapshot):
    for k, v in ((L.MEASURE_ENV,"ON"), (L.DETAIL_ENV,"ON" if detail else "OFF"),
                 (X.STEP_ACCOUNT_SNAPSHOT_ENV, "1" if snapshot else "0"),
                 (X.PREDECISION_ACCOUNT_ENV, "OFF")):
        monkeypatch.setenv(k, v)
    dec, fr = RD.e2e_books()[0]
    sim, sc, _ = RD.run(tmp_path, monkeypatch, flag="ON", decisions=[dec],
                        presend=[fr]*4)
    rec = sim.steps()[0]["latency"]
    assert len(sim.steps()[0]["placed"]) == 2
    if not detail:
        assert "work_us" not in rec and "dispatch_rows_age_ms" not in rec
        return
    rows = [(rec["prepare"][int(k)-1]["phase"], v) for k,v in rec["work_us"].items()]
    assert [p for p,_ in rows] == ["account_done","reserve","ledger"]*4
    assert [v[2] for p,v in rows if p=="account_done"] == [False]+[snapshot]*3
    assert all(0 <= v[0] and 0 <= v[1] for _,v in rows)
    assert "_prep_start" not in rec
