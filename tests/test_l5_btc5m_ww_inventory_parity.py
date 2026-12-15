"""WIN-WIN INVENTORY PLANNER: SWITCH-OFF PARITY WITH BASE d21f04d7 (release c2c8bb95 + the default-OFF leg-fill log).

L5_BTC5M_WW_INVENTORY (exact "ON") must change nothing while unset or set to a non-enabling value -- also when its
PARAMS document is present. One driver, run (a) on this tree with the switch unset, (b) with non-enabling values
plus a params document, and (c) on base d21f04d7 via `git archive` in a subprocess, requiring identical venue
sends (minus the client order id), exact-id cancels and per-step open-order sets on the maker-hybrid sim scenarios,
and identical orders, `_place` traces, cancels, steps, plans, cycles and payoffs on every e2e acceptance-harness
scenario (a)-(h) on both arms, on the release arm under the LIVE C103 switches (opening state machine ON, cycle
guard LATE 150) and on the C103 18:30Z / 18:40Z sequences.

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

BASE_SHA = "d21f04d78608dc89f5433481b33829421220e83c"
ROOT = pathlib.Path(__file__).resolve().parent.parent

SWITCH_ENVS = ("L5_BTC5M_WW_INVENTORY", "L5_BTC5M_WW_INVENTORY_PARAMS")
NON_ENABLING = {"L5_BTC5M_WW_INVENTORY": "on",
                "L5_BTC5M_WW_INVENTORY_PARAMS": '{"risk_budget_usd": "0.40", "hold_ticks": 3}'}

#: shared verbatim by the in-tree run and the base-commit subprocess run (base APIs only)
DRIVER = r'''
import json
import os
from tests import test_l5_btc5m_maker_hybrid as H
from tests import l5_btc5m_e2e_acceptance_harness as E
from tests import test_l5_btc5m_cycle_leg_risk as CLR
from src import l5_btc5m_execution as X

SWITCH_ENVS = %(switches)r

SCENARIOS = [
    ("ONE_WAY", "ONE_WAY", False, {"ld_max_adds": 1}, False),
    ("ONE_WAY_FB", "ONE_WAY", True, {"ld_max_adds": 1}, False),
    ("TWO_REVERSALS", "TWO_REVERSALS", False, {"ld_max_adds": 1}, False),
    ("TWO_REVERSALS_FB", "TWO_REVERSALS", True, None, False),
    ("FAST_OSC_FB", "fast_osc", True, None, False),
    ("FLAT_CYCLE", "flat", False, {"ladder_mode": "CYCLE"}, False),
]
KEEP = ("orders", "places", "cancels", "steps", "payoff", "inventory", "cycles", "fees_usd", "plans")


def run_all(tmp_path, monkeypatch, extra_env=None):
    out = {}
    for name, path, fb, params, completion in SCENARIOS:
        with monkeypatch.context() as mp:
            for k in SWITCH_ENVS:
                mp.delenv(k, raising=False)
            for k, v in (extra_env or {}).items():
                mp.setenv(k, v)
            mp.setenv(X.PRESEND_REFRESH_ENV, "ON")
            sim = H._msim(tmp_path / name, mp, path=getattr(H, path), fallback=fb, completion=completion,
                          params=None if params is None else json.dumps(params))
            sim.session.run()
            sends = [{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent]
            out[name] = json.loads(json.dumps({"sends": sends, "cancelled": sim.venue.cancelled_ids(),
                                               "open_sets": sim.open_sets}, default=str, sort_keys=True))
    runs = [("e2e:%%s:%%s" %% (n, arm), arm, {}, E.SCENARIOS[n]()) for n in sorted(E.SCENARIOS) for arm in ("OFF", "ON")]
    runs += [("live:%%s" %% n, "ON", dict(CLR.LIVE), E.SCENARIOS[n]()) for n in sorted(E.SCENARIOS)]
    runs += [("live:1830z", "ON", dict(CLR.LIVE), CLR._sc_1830()), ("live:1840z", "ON", dict(CLR.LIVE), CLR._sc_1840())]
    for key, arm, env, spec in runs:
        with monkeypatch.context() as mp:
            for k in SWITCH_ENVS:
                mp.delenv(k, raising=False)
            res = E.run(tmp_path / key.replace(":", "_"), mp, arm=arm, extra_env=dict(env, **(extra_env or {})), **spec)
            out[key] = json.loads(json.dumps({k: res[k] for k in KEEP}, default=str, sort_keys=True))
    return out


def test_dump(tmp_path, monkeypatch):
    with open(os.environ["WWI_PARITY_OUT"], "w") as fh:
        json.dump(run_all(tmp_path, monkeypatch), fh, sort_keys=True)
''' % {"switches": SWITCH_ENVS}


def _driver_ns():
    ns: dict = {}
    exec(compile(DRIVER, "<wwi_parity_driver>", "exec"), ns)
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
    (base / "tests" / "test_zz_wwi_parity_driver.py").write_text(DRIVER)
    out = tmp_path / "base_out.json"
    env = {k: v for k, v in os.environ.items() if k not in SWITCH_ENVS}
    env["WWI_PARITY_OUT"] = str(out)
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "--basetemp", str(tmp_path / "base_tmp"), "tests/test_zz_wwi_parity_driver.py"],
                       cwd=base, env=env, capture_output=True, text=True, timeout=1200)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    return json.loads(out.read_text())


def test_switch_off_matches_base_d21f04d7(tmp_path, monkeypatch):
    ns = _driver_ns()
    unset = ns["run_all"](tmp_path / "unset", monkeypatch)
    non_enabling = ns["run_all"](tmp_path / "nonen", monkeypatch, extra_env=NON_ENABLING)
    assert unset == non_enabling
    for name, r in unset.items():
        assert r.get("sends") or r.get("orders") is not None, name
    assert any(r.get("cancelled") for r in unset.values())
    #: the driver exercises post-opening cycles (the code path the planner replaces)
    assert any(o["kind"] == "MH_INIT" and o["sent"] for o in unset["live:1830z"]["orders"])
    base = _base_run(tmp_path)
    if base is None:
        pytest.skip("base commit d21f04d7 not available to git here")
    assert sorted(base) == sorted(unset)
    for name in unset:
        assert unset[name] == base[name], name


@pytest.mark.parametrize("val", ["YES", " ON", "ON ", "1", "true", ""])
def test_other_non_enabling_values_match_unset(tmp_path, monkeypatch, val):
    from tests import l5_btc5m_e2e_acceptance_harness as E
    from tests import test_l5_btc5m_cycle_leg_risk as CLR
    out = []
    for env in ({}, {"L5_BTC5M_WW_INVENTORY": val, "L5_BTC5M_WW_INVENTORY_PARAMS": "not json"}):
        with monkeypatch.context() as mp:
            res = E.run(tmp_path / ("r%d" % len(out)), mp, arm="ON", extra_env=dict(CLR.LIVE, **env), **CLR._sc_1830())
            out.append(json.loads(json.dumps({k: res[k] for k in ("orders", "places", "cancels", "steps", "payoff",
                                                                    "plans")}, default=str, sort_keys=True)))
    assert out[0] == out[1]


def test_switch_on_changes_the_1830z_sequence(tmp_path, monkeypatch):
    """Sanity that the parity driver can see the planner: ON removes the 18:30Z initiating pair."""
    from tests import l5_btc5m_e2e_acceptance_harness as E
    from tests import test_l5_btc5m_cycle_leg_risk as CLR
    res = E.run(tmp_path, monkeypatch, arm="ON", extra_env=dict(CLR.LIVE, L5_BTC5M_WW_INVENTORY="ON"),
                **CLR._sc_1830())
    assert not [o for o in res["orders"] if o["kind"] == "MH_INIT"]
    assert [o for o in res["orders"] if o["kind"] == "MH_WW_ADD"]
