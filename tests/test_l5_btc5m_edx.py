"""EVENT-DRIVEN EXECUTION (L5_BTC5M_EVENT_DRIVEN_EXEC), LATE DECISION (L5_BTC5M_EDX_LATE_DECISION) and PRE-OPEN
PREP (L5_BTC5M_PREOPEN_PREP): every switch default OFF.

The production runner + controller + executor + maker-hybrid set step, against the maker-hybrid simulated venue
(tests/test_l5_btc5m_maker_hybrid._msim) with a LATENCY MODEL added:

  * a private token bucket built like the process's read limiter (PMUS_RPS 1.5/s, PMUS_BURST 4) on the virtual
    clock: every signed read waits for a token; writes spend one without waiting (as `RateLimiter.before`);
  * round trips: signed GET 0.035 s (MEASURED p50 30-40 ms), POST to ack 0.11 s (MEASURED p50 0.109 s,
    SUBMIT_EVIDENCE 2026-12-13), cancel 0.10 s; the loop's pre-decision work 0.13 s (MEASURED p50 0.128 s, C4);
  * the bucket EMPTY at the window's open (INFERRED: the preflight/readiness reads just before it) and the
    preflight passing at t=3.8 s (MEASURED live 2026-12-15);
  * resting maker orders fill when the scripted book trades through them, checked every 0.05 s of virtual time
    whatever the loop does (so every arm sees the same fills for the same resting orders);
  * the authenticated socket's update counter advances only when the top changes.

FAST_OPEN reproduces the 1405z pattern: UP bid 0.45 at the open, 0.57 about 1.5 s later, then +-2-tick moves
every 0.35 s for the first minute (1405z: decided 0.44 vs bid 0.45, at send 0.57; 40 s later 0.58 vs 0.59, at
send 0.64). Offline; mechanism only. Every number here is SIMULATED, never venue evidence."""
from __future__ import annotations

import io
import json
import math
import os
import pathlib
import subprocess
import sys
import tarfile
from decimal import Decimal as D

import pytest

from src import l5_btc5m_edx as EDX
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_pmus_transport as PT
from tests import test_l5_btc5m_maker_hybrid as H
from tests import test_l5_btc5m_runner as TR
from tests import test_l5_btc5m_winwin_live_fix2 as F

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE_SHA = "2c69f7655ee24465118d12e65a737390700e9f93"
T0 = F.T0.timestamp()

SWITCHES = (EDX.ENV, EDX.LATE_ENV, EDX.PREOPEN_ENV, EDX.TIMING_ENV, EDX.MIN_GAP_ENV, EDX.MAX_PER_WINDOW_ENV)
NON_ENABLING = {EDX.ENV: "on", EDX.LATE_ENV: "YES", EDX.PREOPEN_ENV: "1", EDX.TIMING_ENV: "true",
                EDX.MIN_GAP_ENV: "0.1", EDX.MAX_PER_WINDOW_ENV: "5"}

RTT_READ, RTT_POST, RTT_CANCEL, PRE_DECISION = 0.035, 0.11, 0.10, 0.13
PREFLIGHT_PASS_T = 3.8
#: tokens in the read bucket at the open. INFERRED: live refused opening steps spent 1.2-1.4 s between decision and
#: the pre-send check for two legs (four account reads): two of them waited 0.67 s each, so ~2 tokens were left.
TOKENS_AT_OPEN = 2.0
FILL_GRID_S = 0.05


# ------------------------------------------------------------------ book paths (UP terms)

def _q(m, half=D("0.01")):
    m = max(D("0.03"), min(D("0.97"), m.quantize(D("0.01"))))
    return {"bid": m - half, "ask": m + half, "age_s": 0.1}


def _noise(k, amp):
    """Deterministic pseudo-noise in ticks, in [-amp, amp]."""
    return int(round(amp * math.sin(k * 12.9898) * math.cos(k * 4.1414)))


def fast_open(t):
    """1405z-like: 0.46 mid at the open, a 12-tick climb in ~1.5 s, then a noisy minute, then a slow swing."""
    if t < 4.6:
        return _q(D("0.46"))
    if t < 6.0:
        return _q(D("0.46") + D("0.115") * D(str((t - 4.6) / 1.4)))
    if t < 60:
        base = D("0.58") + D("0.06") * D(str((t - 6) / 54))
        return _q(base + D("0.01") * _noise(int(t / 0.35), 2))
    base = D("0.62") + D(str(round(0.10 * math.sin((t - 60) / 25.0), 2)))
    return _q(base + D("0.01") * _noise(int(t / 2.0), 1))


#: (path, maker-hybrid params, preflight pass time). FAST_OPEN opens as live did (preflight PASSED at 3.8 s); the
#: three existing paths keep their designed timing (they script the first fill at t=5 s), so they open at t=0.
SCENARIOS = {
    "FAST_OPEN": (fast_open, None, PREFLIGHT_PASS_T),
    "ONE_WAY": (H.ONE_WAY, {"ld_max_adds": 1}, 0.0),
    "TWO_REVERSALS": (H.TWO_REVERSALS, {"ld_max_adds": 1}, 0.0),
    "FAST_OSC": (H.fast_osc, None, 0.0),
}

PDA = {X.PREDECISION_ACCOUNT_ENV: "ON"}        # the baseline fix (dev/l5-btc5m-submission-regression)
ARMS = {
    "OFF": {},
    "PDA": dict(PDA),
    "PDA_F2": dict(PDA, L5_BTC5M_STALE_REFUSAL_RECOMPUTE="ON"),
    "PDA_EDX": dict(PDA, **{EDX.ENV: "ON"}),
    "PDA_LATE": dict(PDA, **{EDX.LATE_ENV: "ON"}),
    "PDA_PREOPEN": dict(PDA, **{EDX.PREOPEN_ENV: "ON"}),
    "PDA_EDX_LATE_PREOPEN": dict(PDA, **{EDX.ENV: "ON", EDX.LATE_ENV: "ON", EDX.PREOPEN_ENV: "ON"}),
    #: without the baseline fix: EDX's own in-step account prefetch (needs the step snapshot)
    "EDX": {EDX.ENV: "ON"},
    "EDX_LATE_PREOPEN": {EDX.ENV: "ON", EDX.LATE_ENV: "ON", X.STEP_ACCOUNT_SNAPSHOT_ENV: "1",
                         EDX.PREOPEN_ENV: "ON"},
}

#: the deployed 2026-12-15 execution switches that matter here (public flag values, no account data)
DEPLOYED = {X.PRESEND_REFRESH_ENV: "ON", X.PRESEND_TOL_ENV: "1,2", "L5_BTC5M_MH_INIT_PAIR_PREVALIDATE": "ON"}


# ------------------------------------------------------------------ latency model

class PathAuthBook:
    """The authenticated socket over a scripted path: counter advances on a top change only."""

    def __init__(self, clock, path, tradable_from=1.0):
        self.clock, self.path, self.tradable_from = clock, path, tradable_from
        self.n, self.last = 1, None

    def snapshot(self, slug):
        t = self.clock() - T0
        q = self.path(t)
        top = (str(q["bid"]), str(q["ask"]))
        if top != self.last:
            self.n += 1
            self.last = top
        return {"bid": q["bid"], "ask": q["ask"], "bid_shares": "1000", "ask_shares": "1000",
                "book_updates": str(self.n), "stream_age_s": "0.02",
                "market_state": ("MARKET_STATE_OPEN" if t >= self.tradable_from else "MARKET_STATE_PREOPEN"),
                "source": "authenticated_ws"}


class Latency:
    def __init__(self, sim, preflight_t=PREFLIGHT_PASS_T):
        self.sim, self.clock, self.v = sim, sim.clock, sim.venue
        self.lim = PT.RateLimiter(rps=1.5, burst=4, now_fn=self.clock, sleep_fn=self.advance)
        self.v.limiter = self.lim                      # instance dict: what EDX reads
        self.reads_t = []
        self.drained = False
        for name in ("order", "open_orders", "positions"):
            self._wrap_read(name)
        self._wrap_write("submit", RTT_POST)
        self._wrap_write("cancel", RTT_CANCEL)
        real_pf = self.v.preflight

        def preflight():
            if self.clock() < T0 + preflight_t:
                self.advance(T0 + preflight_t - self.clock())
            if not self.drained:
                self.lim.tokens, self.lim.last_t, self.drained = TOKENS_AT_OPEN, self.clock(), True
            return real_pf()
        self.v.preflight = preflight
        real_gates = sim.session.gates

        def gates():
            self.advance(PRE_DECISION)
            return real_gates()
        sim.session.gates = gates

    def _wrap_read(self, name):
        real = getattr(self.v, name)

        def f(*a, **k):
            self.lim.before(write=False)
            self.advance(RTT_READ)
            self.reads_t.append(self.clock())
            return real(*a, **k)
        setattr(self.v, name, f)

    def _wrap_write(self, name, rtt):
        real = getattr(self.v, name)

        def f(*a, **k):
            self.lim.before(write=True)
            self.advance(rtt / 2)
            out = real(*a, **k)
            self.advance(rtt / 2)
            return out
        setattr(self.v, name, f)

    def advance(self, s):
        s = max(0.0, float(s))
        end = self.clock.t + s
        while self.clock.t < end:
            self.clock.t = min(end, self.clock.t + FILL_GRID_S)
            self.fill_check()

    def fill_check(self):
        t = self.clock.t - T0
        if t < 0:
            return
        q = self.sim.path(t)
        bid, ask = D(q["bid"]), D(q["ask"])
        v = self.v
        for oid, intent in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired:
                continue
            px = D(str(intent["price"]))
            side_ask = ask if intent["side"] == "UP" else D(1) - bid
            side_bid = bid if intent["side"] == "UP" else D(1) - ask
            if side_ask <= px or side_bid < px:
                v.fill(oid)


def _exact_sleep(self, s):
    lat = getattr(self, "_lat", None)
    if lat is None:
        self.t += max(float(s), 0.001)
    else:
        lat.advance(max(float(s), 0.001))


def lat_sim(tmp_path, mp, scenario, arm_env):
    path, params, pf_t = SCENARIOS[scenario]
    for k in SWITCHES + ("L5_BTC5M_STALE_REFUSAL_RECOMPUTE", X.STEP_ACCOUNT_SNAPSHOT_ENV,
                         X.PREDECISION_ACCOUNT_ENV):
        mp.delenv(k, raising=False)
    for k, v in DEPLOYED.items():
        mp.setenv(k, v)
    mp.setenv(EDX.TIMING_ENV, "ON")                    # log only (proved below), so every arm is timed
    for k, v in arm_env.items():
        mp.setenv(k, v)
    mp.setattr(TR.Clock, "sleep", _exact_sleep)
    sim = H._msim(tmp_path, mp, path=path, fallback=False,
                  params=None if params is None else json.dumps(params))
    sim.venue.ws_book = PathAuthBook(sim.clock, path)
    sim.lat = Latency(sim, pf_t)
    sim.clock._lat = sim.lat
    return sim


# ------------------------------------------------------------------ metrics

def _edx_exec(s):
    return ((s.get("edx") or {}).get("exec") or {})


def metrics(sim):
    steps = sim.steps()
    sends = [x for x in sim.venue.sent]
    stale = [a for s in steps for a in (s.get("refused_detail") or []) if False]
    refusals = []
    for s in steps:
        for r in s.get("refused") or ():
            if r == X.PRESEND_ABORT_REASON:
                refusals.append(s["t_in_window_s"])
    dec_to_presend, dec_to_post, book_age = [], [], []
    for s in steps:
        tm = _edx_exec(s).get("t") or {}
        d = tm.get("decision")
        if d is None:
            continue
        for p in tm.get("presend") or ():
            dec_to_presend.append(round(p - d, 3))
        for p in tm.get("post") or ():
            dec_to_post.append(round(p - d, 3))
    first_post = None
    for s in steps:
        if s.get("placed"):
            first_post = s["t_in_window_s"]
            break
    summ = [e for e in sim.session.events if e["kind"] == "L5_BTC5M_EDX_SUMMARY"]
    inv = sim.ex.inventory(F.M0)
    lim = sim.lat.lim.metrics()
    # the most signed reads in any rolling 10 s (the bucket's ceiling: burst + 10 * rps)
    rt, roll = sorted(sim.lat.reads_t), 0
    j = 0
    for i, t in enumerate(rt):
        while rt[j] < t - 10.0:
            j += 1
        roll = max(roll, i - j + 1)
    return {
        "bodies": len(steps), "posts": len(sends),
        "presend_stale_refusals": len(refusals),
        "refusals_per_post": round(len(refusals) / max(1, len(sends)), 3),
        "refusals_first_60s": sum(1 for t in refusals if t < 60),
        "posts_first_60s": sum(1 for s in steps if s["t_in_window_s"] < 60 for _ in s.get("placed") or ()),
        "first_post_body_t": first_post,
        "decision_to_presend_s": _summ(dec_to_presend),
        "decision_to_post_s": _summ(dec_to_post),
        "cancels": len(sim.venue.cancelled),
        "fills_qty": {k: str(inv[k]["qty"]) for k in ("UP", "DOWN")},
        "cost": {k: str(inv[k]["cost"]) for k in ("UP", "DOWN")},
        "reads": lim["requests"], "limiter_waits": lim["throttled_waits"],
        "limiter_wait_s": lim["total_wait_s"], "max_reads_rolling_10s": roll,
        "edx": (summ[0] if summ else None),
    }


def _summ(v):
    if not v:
        return {"n": 0}
    s = sorted(v)

    def p(q):
        k = (len(s) - 1) * q
        f = int(k)
        c = min(f + 1, len(s) - 1)
        return round(s[f] + (s[c] - s[f]) * (k - f), 3)
    return {"n": len(s), "p50": p(0.5), "p95": p(0.95), "max": s[-1]}


def run_arm(tmp_path, mp, scenario, arm):
    with mp.context() as m:
        sim = lat_sim(tmp_path / ("%s_%s" % (scenario, arm)), m, scenario, ARMS[arm])
        sim.session.run()
        out = metrics(sim)
        H.bounded(sim)                                 # window worst case and order slots, every step
        out["_sim"] = sim
        return out


# ------------------------------------------------------------------ switches (pure)

def test_switches_exact_spelling_and_bounds(monkeypatch):
    for k in SWITCHES:
        monkeypatch.delenv(k, raising=False)
    assert not (EDX.on() or EDX.late_on() or EDX.preopen_on() or EDX.timing_on() or EDX.any_on())
    for k, v in NON_ENABLING.items():
        monkeypatch.setenv(k, v)
    assert not (EDX.on() or EDX.late_on() or EDX.preopen_on() or EDX.timing_on())
    monkeypatch.setenv(EDX.ENV, "ON")
    assert EDX.on() and EDX.timing_on()
    monkeypatch.setenv(EDX.MIN_GAP_ENV, "0.01")
    monkeypatch.setenv(EDX.MAX_PER_WINDOW_ENV, "999")
    c = EDX.config(5.0)
    assert c["min_gap_s"] == EDX.MIN_GAP_FLOOR_S and c["max_per_window"] == EDX.MAX_PER_WINDOW_CEILING
    monkeypatch.setenv(EDX.MIN_GAP_ENV, "nan")
    monkeypatch.setenv(EDX.MAX_PER_WINDOW_ENV, "-3")
    c = EDX.config(5.0)
    assert c["min_gap_s"] == EDX.MIN_GAP_DEFAULT_S and c["max_per_window"] == EDX.MAX_PER_WINDOW_DEFAULT
    monkeypatch.setenv(EDX.MIN_GAP_ENV, "60")
    assert EDX.config(5.0)["min_gap_s"] == 5.0


class _Lim:
    def __init__(self, tokens, cool=False):
        self.rps, self.burst, self.tokens, self.last_t = 1.5, 4.0, tokens, 100.0
        self.cool_until = 200.0 if cool else 0.0

    def _now(self):
        return 100.0


class _T:
    def __init__(self, lim):
        self.limiter = lim


def test_read_budget_peeks_without_taking_a_token():
    lim = _Lim(2.5)
    s = type("S", (), {})()
    s.t = _T(lim)
    assert EDX.read_budget(s) == {"known": True, "tokens": 2.5, "cooloff": False}
    assert lim.tokens == 2.5
    s.t = _T(_Lim(4.0, cool=True))
    assert EDX.read_budget(s)["cooloff"] is True
    s.t = object()
    assert EDX.read_budget(s) == {"known": False}


# ------------------------------------------------------------------ ALL-OFF PARITY

DRIVER = r'''
import json
import os
from tests import test_l5_btc5m_maker_hybrid as H
from tests import test_l5_btc5m_winwin_live_fix2 as F
from src import l5_btc5m_execution as X

SWITCHES = %(switches)r
SCEN = [("ONE_WAY", "ONE_WAY", {"ld_max_adds": 1}), ("TWO_REVERSALS", "TWO_REVERSALS", {"ld_max_adds": 1}),
        ("FAST_OSC", "fast_osc", None), ("FLAT", "flat", None)]


def run_all(tmp_path, monkeypatch, extra_env=None):
    out = {}
    for name, path, params in SCEN:
        with monkeypatch.context() as mp:
            for k in SWITCHES:
                mp.delenv(k, raising=False)
            for k, v in (extra_env or {}).items():
                mp.setenv(k, v)
            mp.setenv(X.PRESEND_REFRESH_ENV, "ON")
            sim = H._msim(tmp_path / name, mp, path=getattr(H, path), fallback=False,
                          params=None if params is None else json.dumps(params))
            sim.session.run()
            sends = [{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent]
            out[name] = json.loads(json.dumps({"sends": sends, "cancelled": sim.venue.cancelled_ids(),
                                               "open_sets": sim.open_sets}, default=str, sort_keys=True))
    return out


def test_dump(tmp_path, monkeypatch):
    with open(os.environ["EDX_PARITY_OUT"], "w") as fh:
        json.dump(run_all(tmp_path, monkeypatch), fh, sort_keys=True)
''' % {"switches": SWITCHES}


def _driver_ns():
    ns: dict = {}
    exec(compile(DRIVER, "<edx_parity_driver>", "exec"), ns)
    return ns


def _base_run(tmp_path):
    try:
        tar = subprocess.run(["git", "archive", "--format=tar", BASE_SHA, "src", "tests", "scripts", "config",
                              "pyproject.toml"], cwd=ROOT, capture_output=True, check=True, timeout=300).stdout
    except Exception:                                                   # noqa: BLE001
        return None
    base = tmp_path / "base"
    base.mkdir()
    with tarfile.open(fileobj=io.BytesIO(tar)) as tf:
        tf.extractall(base)                                             # noqa: S202 (our own commit)
    (base / "tests" / "test_zz_edx_parity_driver.py").write_text(DRIVER)
    out = tmp_path / "base_out.json"
    env = {k: v for k, v in os.environ.items() if k not in SWITCHES}
    env["EDX_PARITY_OUT"] = str(out)
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/test_zz_edx_parity_driver.py"], cwd=base, env=env,
                       capture_output=True, text=True, timeout=1200)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    return json.loads(out.read_text())


def test_all_off_sends_exactly_what_base_2c69f765_sends(tmp_path, monkeypatch):
    ns = _driver_ns()
    unset = ns["run_all"](tmp_path / "unset", monkeypatch)
    non_enabling = ns["run_all"](tmp_path / "nonen", monkeypatch, extra_env=NON_ENABLING)
    assert unset == non_enabling
    for name, r in unset.items():
        assert r["sends"], name
    assert any(r["cancelled"] for r in unset.values())
    base = _base_run(tmp_path)
    if base is None:
        pytest.skip("base commit 2c69f765 not available to git here")
    assert sorted(base) == sorted(unset)
    for name in unset:
        assert unset[name] == base[name], name


def test_timing_switch_is_log_only(tmp_path, monkeypatch):
    """EDX_TIMING alone adds stamps to the STEP line and changes no send, cancel or open set."""
    ns = _driver_ns()
    off = ns["run_all"](tmp_path / "off", monkeypatch)
    on = ns["run_all"](tmp_path / "on", monkeypatch, extra_env={EDX.TIMING_ENV: "ON"})
    assert off == on


# ------------------------------------------------------------------ the latency-model simulation

@pytest.mark.parametrize("arm", ["EDX_LATE_PREOPEN", "PDA_EDX_LATE_PREOPEN"])
@pytest.mark.parametrize("scenario", sorted(SCENARIOS))
def test_event_driven_keeps_every_limit_and_bound(tmp_path, monkeypatch, scenario, arm):
    r = run_arm(tmp_path, monkeypatch, scenario, arm)
    sim, edx = r["_sim"], r["edx"]
    assert edx is not None and edx["switches"] == {"event_driven": True, "late_decision": True,
                                                   "preopen_prep": True}
    #: the per-window cap on event-triggered bodies
    assert edx["event_bodies"] <= EDX.MAX_PER_WINDOW_DEFAULT
    #: the read limiter paced every read: never more than burst + 10 s x rps in any rolling 10 s
    assert r["max_reads_rolling_10s"] <= 4 + 15
    #: every event body started at least MIN_GAP after the previous body ended
    steps = sim.steps()
    for s in steps:
        w = (s.get("edx") or {}).get("wake") or {}
        if w.get("trigger") not in (None, EDX.T_CADENCE, EDX.T_STOP):
            assert w["waited_s"] >= EDX.MIN_GAP_DEFAULT_S - 1e-9, w
    #: every send went through `_place` (the ledger owns each venue order) and nothing is duplicated
    coids = [s["client_order_id"] for s in sim.venue.sent]
    assert len(coids) == len(set(coids)) and all(sim.ex.owns(c) for c in coids)
    #: post-only maker only (no fallback switch here)
    assert all(s.get("post_only") is True for s in sim.venue.sent)
    #: the ledger's inventory is exactly the venue's fills (fills booked only by the signed poll)
    filled = {"UP": D(0), "DOWN": D(0)}
    for oid, i in sim.venue.by_oid.items():
        filled[i["side"]] += D(sim.venue.cum[oid])
    inv = sim.ex.inventory(F.M0)
    assert inv["UP"]["qty"] == filled["UP"] and inv["DOWN"]["qty"] == filled["DOWN"]


def test_order_event_is_only_a_hint(tmp_path, monkeypatch):
    """A private-stream event for an order we own starts a reconciliation body early; an event naming an
    order we do not own wakes nothing; neither books anything (the poll does)."""
    r = run_arm(tmp_path, monkeypatch, "TWO_REVERSALS", "EDX")
    sim = r["_sim"]
    assert r["edx"]["triggers"].get(EDX.T_ORDER) is None
    with monkeypatch.context() as m:
        sim2 = lat_sim(tmp_path / "ev", m, "TWO_REVERSALS", ARMS["EDX"])
        real = sim2.ex.step
        fired = {"own": 0, "foreign": 0}

        def step(**k):
            rep = real(**k)
            live = sim2.ex.live_orders()
            for r_ in live.values():
                if r_.get("venue_order_id") and fired["own"] < 3:
                    sim2.session.note_order_event(r_["venue_order_id"], "order_update")
                    fired["own"] += 1
            sim2.session.note_order_event("NOT-OURS", "order_update")
            fired["foreign"] += 1
            return rep
        sim2.ex.step = step
        sim2.session.run()
        summ = [e for e in sim2.session.events if e["kind"] == "L5_BTC5M_EDX_SUMMARY"][0]
        assert summ["triggers"].get(EDX.T_ORDER, 0) >= 1
        assert summ["held"].get("UNOWNED_ORDER_EVENT", 0) >= 1
        H.bounded(sim2)


def test_window_cap_bounds_event_bodies(tmp_path, monkeypatch):
    with monkeypatch.context() as m:
        sim = lat_sim(tmp_path / "cap", m, "FAST_OPEN", ARMS["EDX"])
        m.setenv(EDX.MAX_PER_WINDOW_ENV, "3")          # read at the window's start
        sim.session.run()
        summ = [e for e in sim.session.events if e["kind"] == "L5_BTC5M_EDX_SUMMARY"][0]
        assert summ["event_bodies"] <= 3
        assert summ["held"].get("WINDOW_CAP", 0) >= 1


def test_halt_on_an_event_body_is_still_refused_by_the_gates(tmp_path, monkeypatch):
    """Every event body runs `gates()`: a shared halt raised mid-window blocks the event bodies too, and no
    event body follows a refused gate until the next cadence body."""
    with monkeypatch.context() as m:
        sim = lat_sim(tmp_path / "halt", m, "FAST_OPEN", ARMS["EDX"])
        halted = {"on": False}
        real_halt = sim.session.halt_fn

        def halt():
            if sim.clock() - T0 >= 30:
                halted["on"] = True
                return {"ok": False, "reason": "TEST_HALT"}
            return real_halt()
        sim.session.halt_fn = halt
        sim.session.run()
        after = [s for s in sim.steps() if s["t_in_window_s"] >= 30.2]
        assert halted["on"] and not after
        assert not [x for x in sim.venue.sent if False]
        blocked = [e for e in sim.session.events if e["kind"] == "L5_BTC5M_BLOCKED"]
        assert blocked


def test_fast_open_event_driven_late_decision_beats_off(tmp_path, monkeypatch):
    """The 1405z pattern: fewer pre-send refusals per POST and a shorter decision-to-presend time."""
    off = run_arm(tmp_path, monkeypatch, "FAST_OPEN", "OFF")
    on = run_arm(tmp_path, monkeypatch, "FAST_OPEN", "EDX_LATE_PREOPEN")
    assert off["presend_stale_refusals"] > 0
    assert on["refusals_per_post"] < off["refusals_per_post"]
    assert on["decision_to_presend_s"]["p95"] < off["decision_to_presend_s"]["p95"]
    #: the opening is decided at the first body instead of after refusals (PREOPEN_PREP + LATE_DECISION)
    assert on["first_post_body_t"] < off["first_post_body_t"]


def test_fast_open_on_the_predecision_baseline(tmp_path, monkeypatch):
    """With PREDECISION_ACCOUNT_READ=ON as the baseline: the baseline alone cuts decision->presend; the full
    EDX arm is no worse on decision->presend or on the opening body."""
    off = run_arm(tmp_path, monkeypatch, "FAST_OPEN", "OFF")
    base = run_arm(tmp_path, monkeypatch, "FAST_OPEN", "PDA")
    on = run_arm(tmp_path, monkeypatch, "FAST_OPEN", "PDA_EDX_LATE_PREOPEN")
    assert base["decision_to_presend_s"]["p95"] < off["decision_to_presend_s"]["p95"]
    assert on["decision_to_presend_s"]["p95"] <= base["decision_to_presend_s"]["p95"] + 0.05
    assert on["first_post_body_t"] <= base["first_post_body_t"]


def test_dump_simulation_table(tmp_path, monkeypatch):
    """EDX_SIM_OUT=<path>: write every scenario x arm (the report's table). Skipped otherwise."""
    out = os.environ.get("EDX_SIM_OUT")
    if not out:
        pytest.skip("set EDX_SIM_OUT to write the table")
    table = {}
    for sc in SCENARIOS:
        for arm in ARMS:
            r = run_arm(tmp_path, monkeypatch, sc, arm)
            r.pop("_sim")
            table["%s/%s" % (sc, arm)] = r
    with open(out, "w") as fh:
        json.dump(table, fh, indent=1, sort_keys=True, default=str)
