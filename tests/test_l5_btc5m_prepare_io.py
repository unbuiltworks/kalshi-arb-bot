"""Synthetic waits and real authorization/transport code. No network."""
import contextvars
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from src import l5_btc5m_c6_timing as L, l5_btc5m_execution as X
from src import l5_pmus_transport as T
from tests import test_l5_btc5m_preclaim_quote as P


def setup(mp):
    for env in (L.MEASURE_ENV, L.DETAIL_ENV, L.IO_DETAIL_ENV):
        mp.setenv(env, "ON")
    c = SimpleNamespace(us=0, calls=[])

    def advance(us):
        c.us += us

    def request(method, path, body, base):
        c.calls.append(method)
        advance(50000)
        return {"sensitive": "private"}

    mp.setattr(L, "time", SimpleNamespace(monotonic_ns=lambda: c.us * 1000,
                                          thread_time_ns=lambda: 0))
    mp.setattr(L, "wall", lambda: 100 + c.us / 1e6)
    limiter = T.RateLimiter(rps=2, burst=1, now_fn=lambda: c.us / 1e6,
                            sleep_fn=lambda s: advance(round(s * 1e6) + 3000))
    t = T.PmusTransport(market_slug="private", http=SimpleNamespace(request=request),
                        series="BTC5M", limiter=limiter)
    ex = SimpleNamespace(transport=t)
    L.begin_step(ex, "test")
    L.note_decision(ex)
    L.note_prepare(ex, "account_start", "UP")
    return ex, c, t


def test_measures_actual_wait_and_excludes_background(monkeypatch):
    ex, c, t = setup(monkeypatch)
    obs = []
    monkeypatch.setattr(T, "REQUEST_OBSERVER", lambda *a: obs.append(a))
    with L.prepare_io(ex, X.AUTH, X.RESV):
        assert t.account() == {"sensitive": "private"}
        with ThreadPoolExecutor(1) as pool:
            ctx = contextvars.copy_context()
            pool.submit(ctx.run, t.account).result(timeout=3)
        t.account()
    L.note_prepare(ex, "account_done", "UP", reused=False)
    ctx.run(t.account)  # a copied context cannot write after scope exit
    rec = L.end_step(ex)
    assert len(obs) == 4 and c.calls == ["GET"] * 4
    # Two scheduled waits in the process, one with 3ms oversleep here.
    assert rec["work_us"]["2"][3] == 900000
    assert rec["io_us"] == {"1": {"limiter": [2, 453000, 453000],
                                  "http": [2, 100000, 50000]}}
    line = json.dumps(L.step_fields({"latency": rec}))
    assert all(k not in line for k in ("private", "sensitive", "/v1/"))
    assert json.loads(line)["latency"]["io_us"] == rec["io_us"]


def test_http_failure_and_cooloff(monkeypatch):
    ex, c, t = setup(monkeypatch)

    def fail(*args):
        c.us += 731
        raise RuntimeError("HTTP 429 Too Many Requests")

    monkeypatch.setattr(t.http, "request", fail)
    with pytest.raises(RuntimeError, match="429"):
        with L.prepare_io(ex, X.AUTH, X.RESV):
            t.account()
    assert t.limiter.counts["http_429"] == 1
    assert all(s.get() is None for s in (X.AUTH.CLAIM_TIMING, X.RESV.LOCK_TIMING,
                                         T.PmusTransport.READ_TIMING))
    with L.prepare_io(ex, X.AUTH, X.RESV):
        with pytest.raises(T.VenueThrottled):
            t.account()
    assert L.end_step(ex)["io_us"]["1"] == {
        "limiter": [2, 0, 0], "http": [1, 731, 731]}


def test_failed_listing_and_lock_still_refuse(tmp_path, monkeypatch):
    ex, c, t = setup(monkeypatch)

    def denied(*args):
        c.us += 150
        raise PermissionError("private")

    with L.prepare_io(ex, X.AUTH, X.RESV):
        with monkeypatch.context() as mp:
            mp.setattr(X.AUTH.os, "listdir", denied)
            with pytest.raises(PermissionError):
                X.AUTH._claim_names(str(tmp_path / "test"))
        L.note_prepare(ex, "reserve", "UP")
        monkeypatch.setattr(X.RESV, "fcntl", SimpleNamespace(flock=denied, LOCK_EX=2))
        with X.RESV._Locked(str(tmp_path / "test")) as hold:
            assert hold.error == "PermissionError" and hold.fh is None
    assert L.end_step(ex)["io_us"] == {"1": {"list": [1, 150, 150]},
                                        "2": {"lock": [1, 150, 150]}}


@pytest.mark.parametrize("bad", [L.MEASURE_ENV, L.DETAIL_ENV, L.IO_DETAIL_ENV,
                                 "clock", "reverse", "bound"])
def test_inert_or_bad_sample(monkeypatch, bad):
    ex, c, t = setup(monkeypatch)
    if bad == "clock":
        monkeypatch.delattr(L.time, "monotonic_ns")
    elif bad == "reverse":
        monkeypatch.setattr(L.time, "monotonic_ns", iter([7, 6, 5, 4]).__next__)
    elif bad == "bound":
        for _ in range(70):
            L.note_prepare(ex, "start", "UP")
    else:
        monkeypatch.setenv(bad, "on")
    with L.prepare_io(ex, X.AUTH, X.RESV):
        assert t.account() == {"sensitive": "private"}
    assert "io_us" not in L.end_step(ex)


@pytest.mark.parametrize("preclaim", ["OFF", "ON"])
def test_retry_equivalence(tmp_path, monkeypatch, preclaim):
    results = []
    for flag in ("OFF", "ON"):
        with monkeypatch.context() as mp:
            sim, sc = P.start(tmp_path / flag, mp, [P.NEW]*4, on=preclaim)
            mp.setenv(L.IO_DETAIL_ENV, flag)
            for env in X.AUTH.CLASS_BUDGET_ENV.values():
                mp.setenv(env, "10")
            rep = P.first(sim, mp)
            rec = rep["latency"]
            assert len(P.pairs(sim)) == 2
            results.append((P.pairs(sim), len(P.RD.aborted(sim)), P.prewrites(rep),
                            [m["phase"] for m in rec["prepare"]]))
            if flag == "OFF":
                assert "io_us" not in rec
                continue
            by_phase = [(rec["prepare"][int(i)-1]["phase"], k)
                        for i, row in rec["io_us"].items() for k in row]
            assert ("claim", "list") in by_phase and ("reserve", "lock") in by_phase
            assert all(phase != "pair_dispatch" for phase, key in by_phase)
    assert results[0] == results[1]


@pytest.mark.parametrize("early,empty,saves,reads,wait_s", [
    ("OFF", False, 5, 4, 0), ("ON", False, 2, 0, 0),
    ("OFF", True, 5, 9, 6), ("ON", True, 2, 3, 2)])
def test_slow_saves_and_expired_account(tmp_path, monkeypatch, early, empty,
                                        saves, reads, wait_s):
    # One virtual second per changed ledger save. Same scripted move.
    # Empty before each read is stress, not an estimate of live contention.
    mp = monkeypatch
    sim, sc = P.start(tmp_path, mp, [P.NEW] * 4, on=early)
    mp.setenv(L.IO_DETAIL_ENV, "ON")
    mp.setenv(X.PREDECISION_ACCOUNT_ENV, "ON")
    mp.setenv(X.FOREIGN_EXPOSURE_ENV, "REPORTED")
    mp.setattr(L, "time", SimpleNamespace(time=sim.clock, thread_time_ns=lambda: 0,
        monotonic_ns=lambda: round(sim.clock() * 1e9)))

    def advance(seconds):
        sim.clock.t += seconds  # fixture sleep has a 250ms minimum

    limiter = T.RateLimiter(rps=1.5, burst=4, now_fn=sim.clock, sleep_fn=advance)
    http = SimpleNamespace(request=lambda *args: advance(.15))
    t = T.PmusTransport(market_slug="test", http=http, limiter=limiter, series="BTC5M")
    cls = type(sim.venue)
    mp.setattr(cls, "READ_TIMING", T.PmusTransport.READ_TIMING, raising=False)
    mp.setattr(cls, "account", lambda self: {"balances": [{"buyingPower": "99"}]},
               raising=False)
    mp.setattr(cls, "buying_power", staticmethod(T.PmusTransport.buying_power),
               raising=False)
    stamps = []
    for name in ("open_orders", "positions", "account"):
        def read(*args, op=name, fn=getattr(sim.venue, name), **kwargs):
            if empty:
                limiter.last_t, limiter.tokens = sim.clock(), 0.
            stamps.append(sim.clock())
            t._get("/synthetic/" + op)
            return fn(*args, **kwargs)
        mp.setattr(sim.venue, name, read)

    sim.ex._save()
    save = sim.ex._save
    marks = []

    def stall():
        before = sim.ex._on_disk
        save()
        if sim.ex._on_disk != before and not sim.venue.sent:
            advance(1)
            marks.append(sim.clock())

    mp.setattr(sim.ex, "_save", stall)
    rec = P.first(sim, mp)["latency"]
    dec = next(e[1] for e in sc.events if e[0] == "decision")
    sent = P.RD.first_submit(sc)[1]
    assert len(P.pairs(sim)) == 2 and len(marks) == saves
    assert sum(dec <= stamp < sent for stamp in stamps) == reads
    assert sent - dec == pytest.approx(saves + reads * .15 + wait_s, abs=.00001)
    for key, seconds in (("limiter", wait_s), ("http", reads * .15)):
        rows = [row[key] for row in rec["io_us"].values() if key in row]
        assert sum(r[0] for r in rows) == reads
        assert sum(r[1] for r in rows) == pytest.approx(seconds * 1e6, abs=12)
