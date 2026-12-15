"""F1234 INTEGRATION: ALL-OFF PARITY WITH THE BASE COMMIT 0c14ada3.

The integrated branch merges five features, each behind its own switch, all default OFF:
  F1 maker-hybrid param `ld_dynamic` (default false), F2 L5_BTC5M_STALE_REFUSAL_RECOMPUTE (exact ON),
  F3 L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK (exact YES), F4 L5_BTC5M_MH_INIT_PARTIAL_RECOVERY (exact ON),
  RB L5_BTC5M_CAMPAIGN_RECON_ACCEPT_BOUND (unset).

This test runs the SAME driver (the production runner + controller + executor against the maker-hybrid simulated
venue) on (a) this tree with every switch unset, (b) this tree with every switch set to a non-enabling value, and
(c) the base commit 0c14ada3 extracted with `git archive` and run in a subprocess, and requires every venue send
(minus the client order id), every exact-id cancel and every per-step open-order set to be identical.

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

BASE_SHA = "0c14ada314eb76d6a7b2ef66104ead3a3c1d3c00"
ROOT = pathlib.Path(__file__).resolve().parent.parent

SWITCH_ENVS = ("L5_BTC5M_STALE_REFUSAL_RECOMPUTE", "L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK",
               "L5_BTC5M_MH_INIT_PARTIAL_RECOVERY", "L5_BTC5M_CAMPAIGN_RECON_ACCEPT_BOUND")
#: values that must NOT enable anything (the switches are exact ON / YES / a non-empty slug list)
NON_ENABLING = {"L5_BTC5M_STALE_REFUSAL_RECOMPUTE": "on", "L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK": "on",
                "L5_BTC5M_MH_INIT_PARTIAL_RECOVERY": "YES", "L5_BTC5M_CAMPAIGN_RECON_ACCEPT_BOUND": ""}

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
            sim.session.run()
            sends = [{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent]
            out[name] = json.loads(json.dumps({"sends": sends, "cancelled": sim.venue.cancelled_ids(),
                                               "open_sets": sim.open_sets}, default=str, sort_keys=True))
    return out


def test_dump(tmp_path, monkeypatch):
    with open(os.environ["F1234_PARITY_OUT"], "w") as fh:
        json.dump(run_all(tmp_path, monkeypatch), fh, sort_keys=True)
''' % {"switches": SWITCH_ENVS}


def _driver_ns():
    ns: dict = {}
    exec(compile(DRIVER, "<f1234_parity_driver>", "exec"), ns)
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
    (base / "tests" / "test_zz_f1234_parity_driver.py").write_text(DRIVER)
    out = tmp_path / "base_out.json"
    env = {k: v for k, v in os.environ.items() if k not in SWITCH_ENVS}
    env["F1234_PARITY_OUT"] = str(out)
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/test_zz_f1234_parity_driver.py"], cwd=base, env=env,
                       capture_output=True, text=True, timeout=1200)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    return json.loads(out.read_text())


def test_all_switches_off_sends_exactly_what_base_0c14ada3_sends(tmp_path, monkeypatch):
    ns = _driver_ns()
    unset = ns["run_all"](tmp_path / "unset", monkeypatch)
    non_enabling = ns["run_all"](tmp_path / "nonen", monkeypatch, extra_env=NON_ENABLING)
    # F1 off by its param explicitly too: ld_dynamic=false with every dynamic knob moved
    assert unset == non_enabling
    # the scenarios exercise real traffic (sends and cancels) on every path
    for name, r in unset.items():
        assert r["sends"], name
    assert any(r["cancelled"] for r in unset.values())
    base = _base_run(tmp_path)
    if base is None:
        pytest.skip("base commit 0c14ada3 not available to git here")
    assert sorted(base) == sorted(unset)
    for name in unset:
        assert unset[name] == base[name], name


def test_ld_dynamic_false_explicit_matches_unset(tmp_path, monkeypatch):
    """F1's switch is a maker-hybrid PARAM, not an env: explicit false (knobs moved) equals params without it."""
    ns = _driver_ns()
    H = __import__("tests.test_l5_btc5m_maker_hybrid", fromlist=["x"])
    outs = []
    for lab, params in (("a", {"ld_max_adds": 1}),
                        ("b", {"ld_max_adds": 1, "ld_dynamic": False, "ld_dynamic_max_adds": 5,
                               "ld_dynamic_min_edge": "0.01", "ld_dynamic_onesided_fills": 20})):
        with monkeypatch.context() as mp:
            for k in SWITCH_ENVS:
                mp.delenv(k, raising=False)
            sim = H._msim(tmp_path / lab, mp, path=H.TWO_REVERSALS, fallback=True, params=json.dumps(params))
            sim.session.run()
            outs.append(([{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent],
                         sim.venue.cancelled_ids(), sim.open_sets))
    assert outs[0][0] and outs[0] == outs[1]
    assert ns["SCENARIOS"]
