"""WHAT ARE THE THREE ADD RULES WORTH? (OFFLINE; SIMULATED/REPLAY and MODELED; no live parity; analysis only: no
controller code, default or limit is changed -- every variant is an existing `L5_BTC5M_WW_INVENTORY_PARAMS` key.)

PRE-REGISTERED before any result was looked at (2026-12-15). Two bases, the existing controller at the approved core
0.50 and approved limits:
  D  default planner            {}
  C  bounded candidate          {"risk_budget_usd": "0.05"}            (default clip 0.25, 6 adds)
(C50 = {"risk_budget_usd": "0.05", "clip_max_qty": "0.50", "max_adds": 20} and OPEN_ONLY are the scaling-study arms
B05 / OPEN_ONLY, reused from scaling_replay.py.)
Variants, one rule at a time and all together, under each base:
  ladder_step      3 (base) -> 2 (LS2), 1 (LS1)
  max_depth_ticks  4 (base) -> 8 (MD8), 16 (MD16), 30 (MD30; 30 is the parameter's upper bound = "rest at the capped
                   price regardless of distance" for every distance up to 30 ticks)
  min_remaining_s  150 (base) -> 90 (MR90), 60 (MR60), 30 (MR30)
  ALL              ladder_step 1, max_depth_ticks 30, min_remaining_s 30
Primary measure: net vs the base, paired by window, window-bootstrap se; H1 = first 45 windows, H2 = last 46.

  L5_WWR_OUT=<dir> L5_WWR_SHARD=i/N python -m pytest -q -p tests.conftest \\
      analysis/l5/btc5m/winwin_inventory/rules_replay.py --basetemp=<private>
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal as D

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scaling_replay as S  # noqa: E402

RR, E, W = S.RR, S.E, S.W
OUT = os.environ.get("L5_WWR_OUT", "/tmp/claude-0/s/528723647497/scratchpad/ww/rules")
BASES = {"D": {}, "C": {"risk_budget_usd": "0.05"}}
VARIANTS = {"LS2": {"ladder_step": 2}, "LS1": {"ladder_step": 1},
            "MD8": {"max_depth_ticks": 8}, "MD16": {"max_depth_ticks": 16}, "MD30": {"max_depth_ticks": 30},
            "MR90": {"min_remaining_s": 90}, "MR60": {"min_remaining_s": 60}, "MR30": {"min_remaining_s": 30},
            "ALL": {"ladder_step": 1, "max_depth_ticks": 30, "min_remaining_s": 30}}
PARAMS = {"D": {}, "C": dict(BASES["C"])}
for _b, _bp in BASES.items():
    for _v, _vp in VARIANTS.items():
        PARAMS["%s_%s" % (_b, _v)] = dict(_bp, **_vp)
ARMS = {k: S._ww(v) for k, v in PARAMS.items()}
S.ARMS.update(ARMS)
for _k in ARMS:
    S.CLIP[_k] = D("0.25")

#: D is the scaling arm B0_DEFAULT (already run); it is rerun here only when asked, so the two can be compared
RUN = [a for a in ARMS if a != "D" or os.environ.get("L5_WWR_RERUN_D") == "1"]
ITEMS = [(a, m, w["slug"]) for a in RUN for m in ("THROUGH", "QUEUE") for w in RR.WS]
_sh = os.environ.get("L5_WWR_SHARD", "0/1").split("/")
ITEMS = [x for i, x in enumerate(ITEMS) if i % int(_sh[1]) == int(_sh[0])]


@pytest.mark.parametrize("arm,model,slug", ITEMS)
def test_replay(tmp_path, monkeypatch, arm, model, slug):
    w = RR.WBY[slug]
    RR._install_fills(monkeypatch, w, model)
    keep = {}
    try:
        res = E.run(tmp_path, monkeypatch, path=RR._path(w), arm="ON", extra_env=ARMS[arm],
                    pace=S.instrument(keep))
        m = S.measure(res, keep, arm, w["outcome"])
        m.pop("orders")
        err = None
    except Exception as exc:                                            # noqa: BLE001
        m, err = {}, "%s:%s" % (type(exc).__name__, str(exc)[:200])
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "rules_%s.jsonl" % os.environ.get("L5_WWR_SHARD", "0/1").replace("/", "of")),
              "a") as fh:
        fh.write(json.dumps(dict(m, arm=arm, model=model, slug=slug, outcome=w["outcome"], error=err),
                            default=str) + "\n")


def run_path(tmp_path, mp, name, arm):
    return S.run_path(tmp_path, mp, name, arm)
