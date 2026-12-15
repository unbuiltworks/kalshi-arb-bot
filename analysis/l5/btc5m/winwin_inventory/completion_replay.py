"""THE COMPLETION CEILING AT THE INVENTORY LEVEL (OFFLINE; SIMULATED/REPLAY; no live parity; analysis only: no
controller code, default or limit is changed -- the only thing varied is the existing maker-hybrid parameter
`completion_ceiling` of `L5_BTC5M_MAKER_HYBRID_PARAMS`).

PRE-REGISTERED before any result was looked at (2026-12-15). The existing controller, the C104 candidate planner
setting {"risk_budget_usd": "0.05"}, core 0.50, approved limits, the cycle taker as configured (45 s dwell, <= 0.98,
0.50 qty, $0.03 an order, 1 order a window), pair_ceiling 0.96 throughout, with
  CC96   completion_ceiling 0.96   (no relief: every completion, maker or taker, at an all-in pair <= 0.96)
  CC97   completion_ceiling 0.97
  CC98   completion_ceiling 0.98   (the configured value; the base)
0.99 and 1.00 are NOT run: the code admits completion_ceiling only in 0.80..0.98 (`_DECS` in
src/l5_btc5m_maker_hybrid.py), the cycle taker has a hard code ceiling of 0.98 (`CYCLE_TAKER_HARD_CEILING`), and
pair_ceiling is bounded at 0.96. Those bounds are not bypassed.
Primary measure: net vs CC98, paired by window, window-bootstrap se; H1 = first 45 windows, H2 = last 46.

  L5_WWC_OUT=<dir> L5_WWC_SHARD=i/N python -m pytest -q -p tests.conftest \\
      analysis/l5/btc5m/winwin_inventory/completion_replay.py --basetemp=<private>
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

RR, E = S.RR, S.E
OUT = os.environ.get("L5_WWC_OUT", "/tmp/claude-0/s/528723647497/scratchpad/ww/completion")
CEILINGS = {"CC96": "0.96", "CC97": "0.97", "CC98": "0.98"}
PLANNER = S._ww({"risk_budget_usd": "0.05"})
for _k in CEILINGS:
    S.CLIP[_k] = D("0.25")
ITEMS = [(a, m, w["slug"]) for a in CEILINGS for m in ("THROUGH", "QUEUE") for w in RR.WS]
_sh = os.environ.get("L5_WWC_SHARD", "0/1").split("/")
ITEMS = [x for i, x in enumerate(ITEMS) if i % int(_sh[1]) == int(_sh[0])]


def mh_params(ceiling):
    p = json.loads(E.MH_PARAMS)
    assert p["pair_ceiling"] == "0.96" and p["completion_ceiling"] == "0.98"
    p["completion_ceiling"] = ceiling
    return json.dumps(p)


@pytest.mark.parametrize("arm,model,slug", ITEMS)
def test_replay(tmp_path, monkeypatch, arm, model, slug):
    w = RR.WBY[slug]
    RR._install_fills(monkeypatch, w, model)
    monkeypatch.setattr(E, "MH_PARAMS", mh_params(CEILINGS[arm]))
    keep = {}
    try:
        res = E.run(tmp_path, monkeypatch, path=RR._path(w), arm="ON", extra_env=PLANNER, pace=S.instrument(keep))
        m = S.measure(res, keep, arm, w["outcome"])
        m.pop("orders")
        rows = res["orders"]
        m["taker_orders"] = len([r for r in rows if r["sent"] and r["post_only"] is not True])
        m["taker_filled_qty"] = str(sum((D(str(r["filled"] or "0")) for r in rows if r["post_only"] is not True),
                                        D(0)))
        m["rung_filled_qty"] = str(sum((D(str(r["filled"] or "0")) for r in rows
                                        if r["kind"] == S.MH.KIND_RUNG), D(0))) if hasattr(S.MH, "KIND_RUNG") else None
        m["fees_usd"] = str(res["fees_usd"])
        err = None
    except Exception as exc:                                            # noqa: BLE001
        m, err = {}, "%s:%s" % (type(exc).__name__, str(exc)[:200])
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "completion_%s.jsonl" % os.environ.get("L5_WWC_SHARD", "0/1").replace("/", "of")),
              "a") as fh:
        fh.write(json.dumps(dict(m, arm=arm, model=model, slug=slug, outcome=w["outcome"], error=err),
                            default=str) + "\n")
