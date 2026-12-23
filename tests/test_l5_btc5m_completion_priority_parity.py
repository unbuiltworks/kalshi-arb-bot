"""COMPLETION PRIORITY / EXTEND PROFIT GUARD / RESERVATION PRE-CHECK: ALL-OFF PARITY WITH BASE 64a31756.

The three switches added on dev/l5-btc5m-completion-priority (exact "ON" each) must change nothing while unset or
set to a non-enabling value: the SAME driver as the F1234 / pre-decision parity tests (production runner +
controller + executor against the maker-hybrid simulated venue, seven scenarios) on (a) this tree with every
switch unset, (b) non-enabling values, and (c) base 64a31756 via `git archive`, requiring every venue send (minus
the client order id), every exact-id cancel and every per-step open-order set to be identical.
Only within a proven concurrent maker pair, express the two venue IDs in proposal order. Never reorder cancels. A further run with
ALL switches ON checks (SIMULATED) that every send stays inside the sim's caps.

Offline; mechanism only, not venue evidence."""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import tarfile
import io

import pytest

BASE_SHA = "64a31756d2440907c69416c25e23d53d346ff1a4"
ROOT = pathlib.Path(__file__).resolve().parent.parent

SWITCH_ENVS = ("L5_BTC5M_COMPLETION_BUDGET_PRIORITY", "L5_BTC5M_EXTEND_PROFIT_GUARD",
               "L5_BTC5M_EXTEND_PROFIT_GUARD_RETAIN", "L5_BTC5M_RESV_PRECHECK_BEFORE_CLAIM")
#: values that must NOT enable anything (the switches are exact ON / YES / a non-empty slug list)
NON_ENABLING = {"L5_BTC5M_COMPLETION_BUDGET_PRIORITY": "on", "L5_BTC5M_EXTEND_PROFIT_GUARD": "YES",
                "L5_BTC5M_RESV_PRECHECK_BEFORE_CLAIM": " ON"}
ALL_ON = {"L5_BTC5M_COMPLETION_BUDGET_PRIORITY": "ON", "L5_BTC5M_EXTEND_PROFIT_GUARD": "ON",
          "L5_BTC5M_RESV_PRECHECK_BEFORE_CLAIM": "ON"}

#: shared verbatim by the in-tree run and the base-commit subprocess run (base APIs only)
DRIVER = r'''
import json
import os
from tests import test_l5_btc5m_maker_hybrid as H
from tests import test_l5_btc5m_winwin_live_fix2 as F
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH

SWITCH_ENVS = %(switches)r

SCENARIOS = [
    ("ONE_WAY", "ONE_WAY", False, {"ld_max_adds": 1}, False, False),
    ("ONE_WAY_FB", "ONE_WAY", True, {"ld_max_adds": 1}, False, False),
    ("TWO_REVERSALS", "TWO_REVERSALS", False, {"ld_max_adds": 1}, False, False),
    ("TWO_REVERSALS_FB", "TWO_REVERSALS", True, None, False, False),
    ("FAST_OSC_FB", "fast_osc", True, None, False, False),
    ("FAST_OSC_INIT_FAULT", "fast_osc", False, None, True, False),
    ("FLAT_COMPLETION", "flat", False, {"completion_ceiling": "0.98"}, False, True),
]


def _stale_down_init(mp, sim):
    real = X.presend_book_fault
    st = {"on": False}

    def fake(side, price, book, fresh, tol=None):
        if st["on"] and side == "DOWN":
            want = (getattr(sim.ex, "_mh_last_want", {}) or {}).get(F.M0) or []
            if any(w[0] == "DOWN" and w[2] == MH.KIND_INIT for w in want):
                return {"why": "PRESEND_TOUCH_MOVED", "test": True}
        return real(side, price, book, fresh, tol) if tol is not None else real(side, price, book, fresh)
    mp.setattr(X, "presend_book_fault", fake)
    real_step = sim.ex.step

    def step(**k):
        st["on"] = 40 <= float(k.get("t_in_window_s") or 0) <= 200
        return real_step(**k)
    sim.ex.step = step


def _capture_pairs(mp, venue):
    # The simulator numbers orders in arrival order. simul_send returns
    # acknowledgements in proposal order, regardless of worker scheduling.
    original = X.simul_send
    pairs = []

    def dispatch(sends):
        start = len(venue.sent)
        result = original(sends)
        if len(sends) == 2 and len(venue.sent) == start + 2:
            batch = venue.sent[start:]
            if (all(s.get("post_only") is True for s in batch)
                    and {s["side"] for s in batch} == {"UP", "DOWN"}
                    and len({s["market"] for s in batch}) == 1):
                assert len(result) == 2
                assert all(exc is None for ack, exc in result)
                pairs.append((start, [ack["order_id"] for ack, exc in result]))
        return result

    mp.setattr(X, "simul_send", dispatch)
    return pairs


def _trace(venue, pairs, open_sets):
    # Verify a one-to-one map before relabelling anything. Use the actual
    # cancel list, with duplicates and the original sequence intact.
    ids = ["v" + str(i + 1) for i in range(len(venue.sent))]
    assert set(venue.by_oid) == set(ids)
    assert all(venue.by_oid[oid] == s for oid, s in zip(ids, venue.sent))
    order = ids.copy()
    starts = []
    for start, proposals in pairs:
        assert not starts or start >= starts[-1] + 2
        assert start >= 0 and len(proposals) == 2
        assert set(proposals) == set(ids[start:start+2])
        order[start:start+2] = proposals
        starts.append(start)
    aliases = dict(zip(order, ids))
    sends = [{k: v for k, v in venue.by_oid[oid].items() if k != "client_order_id"}
             for oid in order]
    return json.loads(json.dumps({"sends": sends, "pairs": starts,
                                  "cancelled": [aliases[x] for x in venue.cancelled_ids()],
                                  "open_sets": open_sets}, default=str, sort_keys=True))


def run_all(tmp_path, monkeypatch, extra_env=None):
    out = {}
    for name, path, fb, params, fault, completion in SCENARIOS:
        with monkeypatch.context() as mp:
            for k in SWITCH_ENVS:
                mp.delenv(k, raising=False)
            for k, v in (extra_env or {}).items():
                mp.setenv(k, v)
            mp.setenv(X.PRESEND_REFRESH_ENV, "ON")
            sim = H._msim(tmp_path / name, mp, path=getattr(H, path), fallback=fb, completion=completion,
                          params=None if params is None else json.dumps(params))
            if fault:
                _stale_down_init(mp, sim)
            pairs = _capture_pairs(mp, sim.venue)
            sim.session.run()
            ledger = sim.ex.orders()
            for oid, intent in sim.venue.by_oid.items():
                assert ledger[intent["client_order_id"]]["venue_order_id"] == oid
            out[name] = _trace(sim.venue, pairs, sim.open_sets)
    return out


def test_dump(tmp_path, monkeypatch):
    with open(os.environ["CPR_PARITY_OUT"], "w") as fh:
        json.dump(run_all(tmp_path, monkeypatch), fh, sort_keys=True)
''' % {"switches": SWITCH_ENVS}


def _driver_ns():
    ns: dict = {}
    exec(compile(DRIVER, "<cpr_parity_driver>", "exec"), ns)
    return ns


def _base_run(tmp_path):
    """Extract base src/ tests/ scripts/ config/ + pyproject.toml and run the driver there under pytest (its conftest)."""
    try:
        tar = subprocess.run(["git", "archive", "--format=tar", BASE_SHA, "src", "tests", "scripts", "config",
                              "pyproject.toml"],
                             cwd=ROOT, capture_output=True, check=True, timeout=300).stdout
    except Exception:                                                   # noqa: BLE001
        return None
    base = tmp_path / "base"
    base.mkdir()
    with tarfile.open(fileobj=io.BytesIO(tar)) as tf:
        tf.extractall(base)                                             # noqa: S202 (our own commit)
    (base / "tests" / "test_zz_cpr_parity_driver.py").write_text(DRIVER)
    out = tmp_path / "base_out.json"
    env = {k: v for k, v in os.environ.items() if k not in SWITCH_ENVS}
    env["CPR_PARITY_OUT"] = str(out)
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/test_zz_cpr_parity_driver.py"], cwd=base, env=env,
                       capture_output=True, text=True, timeout=1200)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    return json.loads(out.read_text())


def test_switch_off_sends_exactly_what_base_64a31756_sends(tmp_path, monkeypatch):
    ns = _driver_ns()
    unset = ns["run_all"](tmp_path / "unset", monkeypatch)
    non_enabling = ns["run_all"](tmp_path / "nonen", monkeypatch, extra_env=NON_ENABLING)
    assert unset == non_enabling
    # the scenarios exercise real traffic (sends and cancels) on every path
    for name, r in unset.items():
        assert r["sends"], name
    assert any(r["cancelled"] for r in unset.values())
    base = _base_run(tmp_path)
    if base is None:
        pytest.skip("base commit 64a31756 not available to git here")
    assert sorted(base) == sorted(unset)
    for name in unset:
        assert unset[name] == base[name], name


@pytest.mark.parametrize("val", ["1", "YES", "true", "ON2", "on"])
def test_other_non_enabling_values_match_unset(tmp_path, monkeypatch, val):
    ns = _driver_ns()
    a = ns["run_all"](tmp_path / "u", monkeypatch)
    b = ns["run_all"](tmp_path / "n", monkeypatch, extra_env={k: val for k in ALL_ON})
    assert a == b


def test_all_on_stays_inside_the_sim_caps(tmp_path, monkeypatch):
    """SIMULATED: with every switch ON the seven scenarios still trade, and every send is a post-only maker
    buy no larger than the sim's own sends with the switches off (no limit is raised by the switches)."""
    ns = _driver_ns()
    off = ns["run_all"](tmp_path / "off", monkeypatch)
    on = ns["run_all"](tmp_path / "on", monkeypatch, extra_env=ALL_ON)
    assert sorted(on) == sorted(off)
    tot_on = tot_off = 0
    for name in off:
        for s_ in on[name]["sends"]:
            assert float(s_["qty"]) <= max(float(x["qty"]) for x in off[name]["sends"]) + 1e-9, name
        tot_on += len(on[name]["sends"])
        tot_off += len(off[name]["sends"])
    assert tot_on > 0


def test_flat_completion_both_worker_orders(tmp_path, monkeypatch):
    """Replay the cancel-ID swap on the real driver, with both workers."""
    import threading
    ns = _driver_ns()
    ns["SCENARIOS"] = [s for s in ns["SCENARIOS"] if s[0] == "FLAT_COMPLETION"]
    original = ns["X"].simul_send
    capture = ns["_trace"]
    receipts = []

    def observe(venue, pairs, open_sets):
        receipts.append((venue.cancelled_ids(), [venue.by_oid[i]["side"]
                                                for i in venue.cancelled_ids()]))
        return capture(venue, pairs, open_sets)

    ns["_trace"] = observe
    runs = []
    for first in (0, 1):
        with monkeypatch.context() as mp:
            def ordered(sends):
                assert len(sends) == 2
                accepted = threading.Event()

                def wrap(i, submit):
                    def worker():
                        if i != first:
                            assert accepted.wait(5)
                        try:
                            return submit()
                        finally:
                            accepted.set()
                    return worker

                return original([wrap(i, f) for i, f in enumerate(sends)])

            mp.setattr(ns["X"], "simul_send", ordered)
            runs.append(ns["run_all"](tmp_path / str(first), mp))
    assert receipts == [(["v2", "v1"], ["DOWN", "UP"]),
                        (["v1", "v2"], ["DOWN", "UP"])]
    assert runs[0] == runs[1]


def test_trace_keeps_exact_cancels_prices_and_serial_order():
    from types import SimpleNamespace
    trace = _driver_ns()["_trace"]

    def record(ids=("v2", "v1"), cancel=("v1", "v2"), px=".48", paired=True):
        rows = [{"side": "DOWN", "price": ".48"}, {"side": "UP", "price": px}]
        venue = SimpleNamespace(sent=rows, by_oid=dict(zip(["v1","v2"], rows)),
                                cancelled_ids=lambda: cancel)
        return trace(venue, [(0, list(ids))] if paired else [], [])

    expected = record()
    assert expected["cancelled"] == ["v2", "v1"]
    assert record(cancel=("v2", "v1")) != expected
    assert record(cancel=("v1", "v1")) != expected
    assert record(cancel=("v1",)) != expected
    assert record(px=".49") != expected
    assert record(paired=False)["sends"] != expected["sends"]
    assert record(ids=("v1", "v2")) != expected
    with pytest.raises(AssertionError):
        record(ids=("v1", "v1"))
    with pytest.raises(KeyError):
        record(cancel=("v99",))
