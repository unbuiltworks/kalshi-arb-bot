"""OPENING ADMISSION: ALL-OFF PARITY WITH THE BASE COMMIT 2c69f765.

`L5_BTC5M_MH_OPEN_ADMISSION` (exact PAIR_ECON enables; DEFAULT OFF). This test runs the SAME driver (production
runner + controller + executor against the maker-hybrid simulated venue) on (a) this tree with the switch unset,
(b) this tree with non-enabling values, and (c) the base commit 2c69f765 extracted with `git archive` and run in a
subprocess, and requires every venue send (minus the client order id), every exact-id cancel and every per-step
open-order set to be identical -- including windows whose book is OUTSIDE the open band (where the switch, when on,
would change behaviour). Offline; mechanism only, not venue evidence."""
from __future__ import annotations

import io
import json
import os
import pathlib
import subprocess
import sys
import tarfile

import pytest

BASE_SHA = "2c69f7655ee24465118d12e65a737390700e9f93"
ROOT = pathlib.Path(__file__).resolve().parent.parent
SWITCH = "L5_BTC5M_MH_OPEN_ADMISSION"
NON_ENABLING = ("pair_econ", "PAIR_ECON ", "YES", "BAND")

#: shared verbatim by the in-tree run and the base-commit subprocess run (base APIs only)
DRIVER = r'''
import json
import os
from decimal import Decimal as D
from tests import test_l5_btc5m_maker_hybrid as H
from src import l5_btc5m_execution as X

SWITCH = %(switch)r


def skew(t):
    b = D("0.71") if t < 20 else D("0.68")
    return {"bid": b, "ask": b + D("0.01"), "age_s": 0.1}


def leaves_band(t):
    """Inside the band for 8 s, then UP runs to 0.75 (the 2026-12-15 1400z shape), dipping back at 40 s."""
    m = D("0.50") if t < 8 else (D("0.75") if t < 40 else D("0.70"))
    return {"bid": m - D("0.01"), "ask": m + D("0.01"), "age_s": 0.1}


SCENARIOS = [
    ("ONE_WAY_FB", "ONE_WAY", True, {"ld_max_adds": 1}),
    ("TWO_REVERSALS", "TWO_REVERSALS", False, {"ld_max_adds": 1}),
    ("FAST_OSC_FB", "fast_osc", True, None),
    ("SKEW_FB", skew, True, {"ladder_mode": "CYCLE", "ld_max_adds": 1, "pair_ceiling": "0.96",
                             "completion_ceiling": "0.98", "rung_margins": ["0.04", "0.06", "0.12"]}),
    ("LEAVES_BAND_FB", leaves_band, True, {"ladder_mode": "CYCLE", "ld_max_adds": 1}),
]


def run_all(tmp_path, monkeypatch, value=None):
    out = {}
    for name, path, fb, params in SCENARIOS:
        with monkeypatch.context() as mp:
            mp.delenv(SWITCH, raising=False)
            if value is not None:
                mp.setenv(SWITCH, value)
            mp.setenv(X.PRESEND_REFRESH_ENV, "ON")
            fn = getattr(H, path) if isinstance(path, str) else path
            sim = H._msim(tmp_path / name, mp, path=fn, fallback=fb,
                          params=None if params is None else json.dumps(params))
            sim.session.run()
            sends = [{k: v for k, v in s.items() if k != "client_order_id"} for s in sim.venue.sent]
            out[name] = json.loads(json.dumps({"sends": sends, "cancelled": sim.venue.cancelled_ids(),
                                               "open_sets": sim.open_sets}, default=str, sort_keys=True))
    return out


def test_dump(tmp_path, monkeypatch):
    with open(os.environ["OA_PARITY_OUT"], "w") as fh:
        json.dump(run_all(tmp_path, monkeypatch), fh, sort_keys=True)
''' % {"switch": SWITCH}


def _driver_ns():
    ns: dict = {}
    exec(compile(DRIVER, "<oa_parity_driver>", "exec"), ns)
    return ns


def _base_run(tmp_path):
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
    (base / "tests" / "test_zz_oa_parity_driver.py").write_text(DRIVER)
    out = tmp_path / "base_out.json"
    env = {k: v for k, v in os.environ.items() if k != SWITCH}
    env["OA_PARITY_OUT"] = str(out)
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        "tests/test_zz_oa_parity_driver.py"], cwd=base, env=env,
                       capture_output=True, text=True, timeout=1200)
    assert r.returncode == 0, r.stdout[-4000:] + r.stderr[-2000:]
    return json.loads(out.read_text())


def test_switch_off_sends_exactly_what_base_2c69f765_sends(tmp_path, monkeypatch):
    ns = _driver_ns()
    unset = ns["run_all"](tmp_path / "unset", monkeypatch)
    for i, val in enumerate(NON_ENABLING):
        assert ns["run_all"](tmp_path / ("nonen%d" % i), monkeypatch, value=val) == unset, val
    # the in-band scenarios trade; the out-of-band ones send nothing with the switch off (the band refuses)
    for name in ("ONE_WAY_FB", "TWO_REVERSALS", "FAST_OSC_FB", "LEAVES_BAND_FB"):
        assert unset[name]["sends"], name
    assert unset["SKEW_FB"]["sends"] == []
    assert any(r["cancelled"] for r in unset.values())
    base = _base_run(tmp_path)
    if base is None:
        pytest.skip("base commit 2c69f765 not available to git here")
    assert sorted(base) == sorted(unset)
    for name in unset:
        assert unset[name] == base[name], name


def test_switch_on_changes_only_the_out_of_band_admission(tmp_path, monkeypatch):
    """The switch is live where it should be: SKEW opens with it on; an in-band start is unchanged."""
    ns = _driver_ns()
    off = ns["run_all"](tmp_path / "off", monkeypatch)
    on = ns["run_all"](tmp_path / "on", monkeypatch, value="PAIR_ECON")
    assert off["SKEW_FB"]["sends"] == [] and on["SKEW_FB"]["sends"]
    #: the opening placed in-band at t~0 is the same order either way
    for name in ("ONE_WAY_FB", "TWO_REVERSALS", "FAST_OSC_FB"):
        assert on[name]["sends"][:2] == off[name]["sends"][:2], name
