"""CORE OPENING switch: SWITCH-OFF PARITY WITH BASE a6ab5825 (the C104 lane release).

L5_BTC5M_MH_OPEN_CORE_TAKER (exact "ON") must change nothing while unset or set to a non-enabling value -- also
with its WAIT_S / PAIR_CAP values present. One driver, run (a) on this tree with the switch unset, (b) with
non-enabling values plus wait/cap, and (c) on base a6ab5825 via `git archive` in a subprocess, requiring identical
venue sends (minus the client order id), exact-id cancels and per-step open-order sets on the maker-hybrid sim
scenarios, and identical orders, `_place` traces, cancels, steps, plans, cycles and payoffs on every e2e
acceptance-harness scenario on both arms, under the LIVE switches (opening state machine ON, cycle guard LATE 150)
with and without the Win-Win inventory planner at the C104 setting, and on the opening-recovery sequences (16:25Z
at the approved 0.98 cap and at the 1.12 study cap, partial openings, the deadline case).

Offline; synthetic books and ids; mechanism only, not venue evidence."""
from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile

import pytest

BASE_SHA = "a6ab58251585c57347afdc7c2eff9a2406967d6c"
ROOT = pathlib.Path(__file__).resolve().parent.parent

SWITCH_ENVS = ("L5_BTC5M_MH_OPEN_CORE_TAKER", "L5_BTC5M_MH_OPEN_CORE_WAIT_S", "L5_BTC5M_MH_OPEN_CORE_PAIR_CAP")
NON_ENABLING = {"L5_BTC5M_MH_OPEN_CORE_TAKER": "on", "L5_BTC5M_MH_OPEN_CORE_WAIT_S": "5",
                "L5_BTC5M_MH_OPEN_CORE_PAIR_CAP": "1.31"}

#: shared verbatim by the in-tree run and the base-commit subprocess run (base APIs only)
DRIVER = r'''
import json
import os
from tests import test_l5_btc5m_maker_hybrid as H
from tests import l5_btc5m_e2e_acceptance_harness as E
from tests import test_l5_btc5m_cycle_leg_risk as CLR
from tests import test_l5_btc5m_open_admission_v2 as OA
from src import l5_btc5m_execution as X

SWITCH_ENVS = %(switches)r
STATES = {"L5_BTC5M_MH_OPEN_STATES": "ON"}
WWI = dict(CLR.LIVE, L5_BTC5M_WW_INVENTORY="ON", L5_BTC5M_WW_INVENTORY_PARAMS='{"risk_budget_usd": "0.05"}')

SCENARIOS = [
    ("ONE_WAY", "ONE_WAY", False, {"ld_max_adds": 1}, False),
    ("ONE_WAY_FB", "ONE_WAY", True, {"ld_max_adds": 1}, False),
    ("TWO_REVERSALS", "TWO_REVERSALS", False, {"ld_max_adds": 1}, False),
    ("TWO_REVERSALS_FB", "TWO_REVERSALS", True, None, False),
    ("FAST_OSC_FB", "fast_osc", True, None, False),
    ("FLAT_CYCLE", "flat", False, {"ladder_mode": "CYCLE"}, False),
]
KEEP = ("orders", "places", "cancels", "steps", "payoff", "inventory", "cycles", "fees_usd", "plans")


def _slow(t):
    if t < 14.5:
        return E.q("0.46", "0.48")
    return E.mid_book(E.lin([(14.5, 0.42), (75, 0.30), (300, 0.30)])(t))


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
    slow = dict(path=_slow, hooks=[(14.5, E.fill_open("UP"))])
    runs = [("e2e:%%s:%%s" %% (n, arm), arm, {}, E.SCENARIOS[n]()) for n in sorted(E.SCENARIOS) for arm in ("OFF", "ON")]
    runs += [("live:%%s" %% n, "ON", dict(CLR.LIVE), E.SCENARIOS[n]()) for n in sorted(E.SCENARIOS)]
    runs += [("wwi:%%s" %% n, "ON", dict(WWI), E.SCENARIOS[n]()) for n in sorted(E.SCENARIOS)]
    for tag, env in (("live", dict(CLR.LIVE)), ("wwi", dict(WWI))):
        runs += [("%%s:1830z" %% tag, "ON", env, CLR._sc_1830()), ("%%s:1840z" %% tag, "ON", env, CLR._sc_1840()),
                 ("%%s:1625z" %% tag, "ON", env, OA._sc_1625()), ("%%s:slow" %% tag, "ON", env, slow),
                 ("%%s:slow_1.12" %% tag, "ON", dict(env, L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP="1.12"), slow),
                 ("%%s:1625z_1.12" %% tag, "ON", dict(env, L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP="1.12"),
                  OA._sc_1625())]
    runs += [("states:1625z", "ON", dict(STATES), OA._sc_1625()), ("nostates:1625z", "ON", {}, OA._sc_1625()),
             ("nostates:slow", "ON", {}, slow)]
    for key, arm, env, spec in runs:
        with monkeypatch.context() as mp:
            for k in SWITCH_ENVS:
                mp.delenv(k, raising=False)
            res = E.run(tmp_path / key.replace(":", "_"), mp, arm=arm, extra_env=dict(env, **(extra_env or {})), **spec)
            out[key] = json.loads(json.dumps({k: res[k] for k in KEEP}, default=str, sort_keys=True))
    return out


def test_dump(tmp_path, monkeypatch):
    with open(os.environ["CORE_OPEN_PARITY_OUT"], "w") as fh:
        json.dump(run_all(tmp_path, monkeypatch), fh, sort_keys=True)
''' % {"switches": SWITCH_ENVS}


def _driver_ns():
    ns: dict = {}
    exec(compile(DRIVER, "<core_open_parity_driver>", "exec"), ns)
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
    (base / "tests" / "test_zz_core_open_parity_driver.py").write_text(DRIVER)
    out = tmp_path / "base_out.json"
    env = {k: v for k, v in os.environ.items() if k not in SWITCH_ENVS}
    env["CORE_OPEN_PARITY_OUT"] = str(out)
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "--basetemp", str(tmp_path / "base_tmp"), "tests/test_zz_core_open_parity_driver.py"],
                       cwd=base, env=env, capture_output=True, text=True, timeout=1200)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    return json.loads(out.read_text())


def test_switch_off_matches_base_a6ab5825(tmp_path, monkeypatch):
    ns = _driver_ns()
    unset = ns["run_all"](tmp_path / "unset", monkeypatch)
    non_enabling = ns["run_all"](tmp_path / "nonen", monkeypatch, extra_env=NON_ENABLING)
    assert unset == non_enabling
    for name, r in unset.items():
        assert r.get("sends") or r.get("orders") is not None, name
    assert any(r.get("cancelled") for r in unset.values())
    #: the driver exercises the code path the switch changes: the recovery taker crosses (study cap) and is refused
    #: (approved cap) with the switch off
    assert [o for o in unset["live:slow_1.12"]["orders"] if o["kind"] == "FALLBACK" and o["sent"]]
    assert not [o for o in unset["live:1625z"]["orders"] if o["post_only"] is False and o["sent"]]
    assert any((p["fb"] or "").startswith("NO_CROSS") for p in unset["live:1625z"]["plans"])
    base = _base_run(tmp_path)
    if base is None:
        pytest.skip("base commit a6ab5825 not available to git here")
    assert sorted(base) == sorted(unset)
    for name in unset:
        assert unset[name] == base[name], name


@pytest.mark.parametrize("val", ["YES", " ON", "ON ", "1", "true", ""])
def test_other_non_enabling_values_match_unset(tmp_path, monkeypatch, val):
    from tests import l5_btc5m_e2e_acceptance_harness as E
    from tests import test_l5_btc5m_cycle_leg_risk as CLR
    from tests import test_l5_btc5m_open_admission_v2 as OA
    out = []
    for env in ({}, {"L5_BTC5M_MH_OPEN_CORE_TAKER": val, "L5_BTC5M_MH_OPEN_CORE_WAIT_S": "not a number",
                     "L5_BTC5M_MH_OPEN_CORE_PAIR_CAP": "9"}):
        with monkeypatch.context() as mp:
            res = E.run(tmp_path / ("r%d" % len(out)), mp, arm="ON",
                        extra_env=dict(CLR.LIVE, L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP="1.12", **env), **OA._sc_1625())
            out.append(json.loads(json.dumps({k: res[k] for k in ("orders", "places", "cancels", "steps", "payoff",
                                                                    "plans")}, default=str, sort_keys=True)))
    assert out[0] == out[1]


def test_switch_on_changes_the_recovery_timing(tmp_path, monkeypatch):
    """Sanity that the parity driver can see the switch: ON (same cap) delays the recovery taker."""
    ns = _driver_ns()
    from tests import l5_btc5m_e2e_acceptance_harness as E
    from tests import test_l5_btc5m_cycle_leg_risk as CLR
    spec = dict(path=ns["_slow"], hooks=[(14.5, E.fill_open("UP"))])
    t = []
    for i, env in enumerate(({"L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP": "1.12"},
                             {"L5_BTC5M_MH_OPEN_CORE_TAKER": "ON", "L5_BTC5M_MH_OPEN_CORE_PAIR_CAP": "1.12"})):
        with monkeypatch.context() as mp:
            res = E.run(tmp_path / str(i), mp, arm="ON", extra_env=dict(CLR.LIVE, **env), **spec)
            t.append([float(o["t"]) for o in res["orders"] if o["kind"] == "FALLBACK" and o["sent"]])
    assert len(t[0]) == len(t[1]) == 1 and t[0][0] < t[1][0] and t[1][0] >= 20
