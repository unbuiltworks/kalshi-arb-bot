"""PMUS_RN1_REFERENCE_ECON: reference entry economics replace the adaptive
edge (no added terms); default off leaves the adaptive edge as configured."""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROD = {"PMUS_RN1_ADAPTIVE_EDGE": "1", "PMUS_RN1_AE_BASE_USD": "0.01",
        "PMUS_RN1_AE_INV_USD": "0.01", "PMUS_RN1_AE_UNC_K": "1",
        "PMUS_RN1_AE_VOL_K": "1", "PMUS_RN1_TRADING_FIRST": "1"}
PROG = r"""
import json
from decimal import Decimal as D
from src import pmus_sports_two_sided as M
e = M.Engine.__new__(M.Engine)
e._fair_hist = {"s": [(0, "0.50"), (1, "0.56")]}
mk = {"pos": {"YES": 3, "NO": 0}}
prob = {"p": 0.55, "lo": 0.52, "hi": 0.58}
from src import pmus_directional_alloc as DA
DA.fair_for = lambda p, side, conservative: D("0.52") if conservative else D("0.55")
r = M.Engine.rn1_tf_need(e, mk, "YES", 2, prob, "s")
print(json.dumps({"ae": M.RN1_ADAPTIVE_EDGE, "ref": str(r["ref"]),
                  "need": str(r["need"]), "adaptive": "adaptive" in r}))
"""


def _run(extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("PMUS_")}
    env.update(PROD)
    env.update(extra)
    out = subprocess.run([sys.executable, "-c", PROG], cwd=ROOT, env=env,
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out.strip().splitlines()[-1])


def test_flag_off_keeps_adaptive_edge():
    r = _run({})
    assert r["ae"] is True and r["adaptive"]
    # 0.01 + 0.01*5 + unc 0.03 + vol 0.06
    assert r["ref"] == "0.55" and float(r["need"]) == 0.15


def test_reference_econ_replaces_adaptive_edge():
    r = _run({"PMUS_RN1_REFERENCE_ECON": "1"})
    assert r["ae"] is False and not r["adaptive"]
    assert r["ref"] == "0.52" and float(r["need"]) == 0.02


def test_reference_econ_honours_tf_edge():
    r = _run({"PMUS_RN1_REFERENCE_ECON": "1", "PMUS_RN1_TF_EDGE_USD": "0.03"})
    assert float(r["need"]) == 0.03
