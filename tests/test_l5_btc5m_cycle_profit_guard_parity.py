"""LATE-CYCLE PROFIT GUARD: SWITCH-OFF PARITY WITH BASE c557ccb5 (the release being armed).

L5_BTC5M_CYCLE_PROFIT_GUARD (exact "ON") must change nothing while unset or set to a non-enabling value -- also
when its MODE / RETAIN / LATE_S sub-settings are present. Same style as test_l5_btc5m_completion_priority_parity:
one driver, run (a) on this tree with the switch unset, (b) with non-enabling values plus every sub-setting, and
(c) on base c557ccb5 via `git archive` in a subprocess, requiring identical venue sends (minus the client order
id), exact-id cancels and per-step open-order sets on the seven maker-hybrid sim scenarios, and identical
orders, `_place` traces, cancels, steps and payoffs on every e2e acceptance-harness scenario (a)-(h) on BOTH of
its arms (OFF and the release arm ON).

Offline; mechanism only, not venue evidence."""
from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile

import pytest

BASE_SHA = "c557ccb56dda8c3ad759ac1ce7a5652e8980c37c"
ROOT = pathlib.Path(__file__).resolve().parent.parent

SWITCH_ENVS = ("L5_BTC5M_CYCLE_PROFIT_GUARD", "L5_BTC5M_CYCLE_PROFIT_GUARD_MODE",
               "L5_BTC5M_CYCLE_PROFIT_GUARD_RETAIN", "L5_BTC5M_CYCLE_PROFIT_GUARD_LATE_S")
#: the main switch at a value that must NOT enable it, with every sub-setting at its most restrictive
NON_ENABLING = {"L5_BTC5M_CYCLE_PROFIT_GUARD": "on", "L5_BTC5M_CYCLE_PROFIT_GUARD_MODE": "BOTH",
                "L5_BTC5M_CYCLE_PROFIT_GUARD_RETAIN": "1", "L5_BTC5M_CYCLE_PROFIT_GUARD_LATE_S": "300"}

#: shared verbatim by the in-tree run and the base-commit subprocess run (base APIs only)
DRIVER = r'''
import json
import os
import threading
from tests import test_l5_btc5m_maker_hybrid as H
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import l5_btc5m_e2e_acceptance_harness as E
from src import l5_btc5m_execution as X

SWITCH_ENVS = %(switches)r

SCENARIOS = [
    ("ONE_WAY", "ONE_WAY", False, {"ld_max_adds": 1}, False),
    ("ONE_WAY_FB", "ONE_WAY", True, {"ld_max_adds": 1}, False),
    ("TWO_REVERSALS", "TWO_REVERSALS", False, {"ld_max_adds": 1}, False),
    ("TWO_REVERSALS_FB", "TWO_REVERSALS", True, None, False),
    ("FAST_OSC_FB", "fast_osc", True, None, False),
    ("FLAT_COMPLETION", "flat", False, {"completion_ceiling": "0.98"}, True),
    ("FLAT_CYCLE", "flat", False, {"ladder_mode": "CYCLE"}, False),
]


def ordered_simul(mp):
    """`X.simul_send` posts its sends on one thread each, so the ORDER in which they reach the venue is
    genuinely unordered -- and the fake venue numbers its order ids by arrival, so under load the same run could
    record the two opening legs (and the ids later cancelled) in either order. Parity compares decisions, not
    thread scheduling: keep the real `simul_send` and its real threads, but let send i reach the venue only after
    send i-1 has returned. Every compared field stays exact. Base c557ccb5 gets the same wrapper."""
    real = X.simul_send

    def simul(sends):
        done = [threading.Event() for _ in sends]

        def turn(i, f):
            def go():
                if i:
                    done[i - 1].wait()
                try:
                    return f()
                finally:
                    done[i].set()
            return go
        return real([turn(i, f) for i, f in enumerate(sends)])
    mp.setattr(X, "simul_send", simul)


def run_all(tmp_path, monkeypatch, extra_env=None):
    out = {}
    for name, path, fb, params, completion in SCENARIOS:
        with monkeypatch.context() as mp:
            for k in SWITCH_ENVS:
                mp.delenv(k, raising=False)
            for k, v in (extra_env or {}).items():
                mp.setenv(k, v)
            mp.setenv(X.PRESEND_REFRESH_ENV, "ON")
            ordered_simul(mp)
            sim = H._msim(tmp_path / name, mp, path=getattr(H, path), fallback=fb, completion=completion,
                          params=None if params is None else json.dumps(params))
            sim.session.run()
            sends = [{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent]
            out[name] = json.loads(json.dumps({"sends": sends, "cancelled": sim.venue.cancelled_ids(),
                                               "open_sets": sim.open_sets}, default=str, sort_keys=True))
    for name in sorted(E.SCENARIOS):
        for arm in ("OFF", "ON"):
            with monkeypatch.context() as mp:
                for k in SWITCH_ENVS:
                    mp.delenv(k, raising=False)
                ordered_simul(mp)
                res = E.run(tmp_path / ("e2e_%%s_%%s" %% (name, arm)), mp, arm=arm,
                            extra_env=dict(extra_env or {}), **E.SCENARIOS[name]())
                keep = {k: res[k] for k in ("orders", "places", "cancels", "steps", "payoff", "inventory",
                                            "cycles", "fees_usd")}
                out["e2e:%%s:%%s" %% (name, arm)] = json.loads(json.dumps(keep, default=str, sort_keys=True))
    return out


def test_dump(tmp_path, monkeypatch):
    with open(os.environ["CPG_PARITY_OUT"], "w") as fh:
        json.dump(run_all(tmp_path, monkeypatch), fh, sort_keys=True)
''' % {"switches": SWITCH_ENVS}


def _driver_ns():
    ns: dict = {}
    exec(compile(DRIVER, "<cpg_parity_driver>", "exec"), ns)
    return ns


def _base_run(tmp_path):
    """Extract base src/ tests/ scripts/ config/ + pyproject.toml and run the driver there under pytest."""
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
    (base / "tests" / "test_zz_cpg_parity_driver.py").write_text(DRIVER)
    out = tmp_path / "base_out.json"
    env = {k: v for k, v in os.environ.items() if k not in SWITCH_ENVS}
    env["CPG_PARITY_OUT"] = str(out)
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "--basetemp", str(tmp_path / "base_tmp"), "tests/test_zz_cpg_parity_driver.py"],
                       cwd=base, env=env, capture_output=True, text=True, timeout=1200)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    return json.loads(out.read_text())


def test_switch_off_matches_base_c557ccb5(tmp_path, monkeypatch):
    ns = _driver_ns()
    unset = ns["run_all"](tmp_path / "unset", monkeypatch)
    non_enabling = ns["run_all"](tmp_path / "nonen", monkeypatch, extra_env=NON_ENABLING)
    assert unset == non_enabling
    for name, r in unset.items():
        assert r.get("sends") or r.get("orders") is not None, name
    assert any(r.get("cancelled") for r in unset.values())
    base = _base_run(tmp_path)
    if base is None:
        pytest.skip("base commit c557ccb5 not available to git here")
    assert sorted(base) == sorted(unset)
    for name in unset:
        assert unset[name] == base[name], name


@pytest.mark.parametrize("val", ["YES", " ON", ""])
def test_other_non_enabling_values_match_unset(tmp_path, monkeypatch, val):
    ns = _driver_ns()
    a = ns["run_all"](tmp_path / "u", monkeypatch)
    b = ns["run_all"](tmp_path / "n", monkeypatch, extra_env={"L5_BTC5M_CYCLE_PROFIT_GUARD": val,
                                                              "L5_BTC5M_CYCLE_PROFIT_GUARD_MODE": "SINGLE_LEG"})
    assert a == b


def test_switch_on_changes_the_release_arm_somewhere(tmp_path, monkeypatch):
    """Sanity that the parity driver can see the guard: ON changes scenario (a) of the harness."""
    ns = _driver_ns()
    a = ns["run_all"](tmp_path / "u", monkeypatch)
    b = ns["run_all"](tmp_path / "g", monkeypatch, extra_env={"L5_BTC5M_CYCLE_PROFIT_GUARD": "ON"})
    assert a["e2e:a_quiet_balanced:ON"] != b["e2e:a_quiet_balanced:ON"]
