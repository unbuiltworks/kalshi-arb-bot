"""WIN-WIN INVENTORY PLANNER vs current C103 vs opening-only on recorded BTC5m windows (OFFLINE; SIMULATED/REPLAY;
not venue evidence; no live parity shown for this replay).

Same full-controller replay as analysis/l5/btc5m/open_admission_v2/replay_recorded.py (production runner +
controller + executor + maker-hybrid step on the e2e harness; recorded public book and trade tape; THROUGH / QUEUE
fill models; settlement on the recorded outcome). Every arm: L5_BTC5M_MH_OPEN_STATES=ON, opening taker fallback on,
recovery cap 0.98, band 0.40/0.60, open_by_s 60, CYCLE, ld_max_adds 1, cycle taker on (harness MH_PARAMS/LIVE_ENV).

The planner arms' parameters were fixed BEFORE any replay result was seen (see REPORT.md).

  L5_WWI_OUT=<dir> L5_WWI_SHARD=i/N python -m pytest -q -p tests.conftest \\
      analysis/l5/btc5m/winwin_inventory/replay_ww.py --basetemp=<private>
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal as D

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "open_admission_v2"))
import replay_recorded as RR  # noqa: E402
from src import l5_btc5m_cycle_profit_guard as CG  # noqa: E402
from src import l5_btc5m_maker_hybrid as MH  # noqa: E402
from src import l5_btc5m_ww_inventory as WWI  # noqa: E402
from tests import l5_btc5m_e2e_acceptance_harness as E  # noqa: E402

OUT = os.environ.get("L5_WWI_OUT", "/tmp/claude-0/s/528723647497/scratchpad/ww/replay")
LIVE = {MH.OPEN_STATES_ENV: "ON", CG.GUARD_ENV: "ON", CG.MODE_ENV: "LATE", CG.LATE_ENV: "150"}


def _ww(params):
    return dict(LIVE, **{WWI.ENV: "ON", WWI.PARAMS_ENV: json.dumps(params)})


CONFIGS = {
    "A_C103_LATE150": dict(LIVE),                                                      # as live (campaign C103)
    "B_OPENING_ONLY": dict(LIVE, **{CG.MODE_ENV: "BOTH", CG.RETAIN_ENV: "0"}),         # guard BOTH: no cycles
    "W1_STRICT": _ww({}),
    "W2_STRICT_HOLD": _ww({"hold_ticks": 3}),
    "W3_B05_HOLD": _ww({"risk_budget_usd": "0.05", "clip_frac": "0.5", "hold_ticks": 3}),
    "W4_B15_HOLD": _ww({"risk_budget_usd": "0.15", "clip_frac": "0.34", "hold_ticks": 3}),
}
#: OPENING-ADMISSION EVALUATION arms (research only; the live band and its default are NOT changed): the existing
#: default-OFF admission switches of open_admission_v2 applied to three controllers. "@a40_60" is the base arm.
ADM = {"b30_70": {MH.OPEN_BAND_LO_ENV: "0.30", MH.OPEN_BAND_HI_ENV: "0.70"},
       "c20_80": {MH.OPEN_BAND_LO_ENV: "0.20", MH.OPEN_BAND_HI_ENV: "0.80"},
       "d_paircost": {MH.OPEN_ADMISSION_ENV: "PAIR_COST"}}
for _c in ("A_C103_LATE150", "B_OPENING_ONLY", "W1_STRICT"):
    for _a, _e in ADM.items():
        CONFIGS["%s@%s" % (_c, _a)] = dict(CONFIGS[_c], **_e)
ITEMS = [(c, m, w["slug"]) for c in CONFIGS for m in ("THROUGH", "QUEUE") for w in RR.WS
         if not os.environ.get("L5_WWI_ONLY") or c in os.environ["L5_WWI_ONLY"].split(",")]
_sh = os.environ.get("L5_WWI_SHARD", "0/1").split("/")
ITEMS = [x for i, x in enumerate(ITEMS) if i % int(_sh[1]) == int(_sh[0])]
ADD_KINDS = (WWI.KIND_ADD, MH.KIND_INIT, MH.KIND_LADDER_DOWN)


def _census(sim):
    """Per step and falling-side candidate of the planner: admitted, or the reason it was not (binding
    constraints); steps where the planner did not run are counted by their own reason."""
    out = {}
    for s in sim.steps():
        ww = ((((s.get("maker_hybrid") or {}).get("plan") or {}).get("cycle") or {}).get("ww_inventory"))
        if not ww:
            continue
        if ww.get("why"):
            out[ww["why"]] = out.get(ww["why"], 0) + 1
        for c in ww.get("candidates") or ():
            if c.get("action") != "FALLING_SIDE_ADD":
                continue
            k = "ADMITTED" if c.get("admitted") else str(c.get("why"))
            if c.get("admitted") and c.get("why_size"):
                k = "ADMITTED_REDUCED:%s" % c["why_size"]
            out[k] = out.get(k, 0) + 1
            if c.get("admitted") and c.get("held"):
                out["ADMITTED_HELD"] = out.get("ADMITTED_HELD", 0) + 1
        if ww.get("slot_reserved_for_add"):
            out["SLOT_RESERVED_FOR_ADD"] = out.get("SLOT_RESERVED_FOR_ADD", 0) + 1
        if ww.get("slots_full"):
            out["SLOTS_FULL_AND_NOT_ADMISSIBLE"] = out.get("SLOTS_FULL_AND_NOT_ADMISSIBLE", 0) + 1
    return out


def _extra(res, w):
    rows = res["orders"]

    def fq(r):
        return D(str(r["filled"] or "0"))
    adds = [r for r in rows if r["kind"] in ADD_KINDS and fq(r) > 0]
    inv = res["inventory"]
    q = {s: D(inv[s]["qty"]) for s in ("UP", "DOWN")}
    c = {s: D(inv[s]["cost"]) for s in ("UP", "DOWN")}
    fee = D(res["fees_usd"])
    m = min(q.values())
    matched = D(0)
    if m > 0:
        #: average-cost convention: matched shares x (1 - avg UP - avg DOWN) less their share of the taker fees
        matched = m * (1 - c["UP"] / q["UP"] - c["DOWN"] / q["DOWN"]) - fee * (2 * m / (q["UP"] + q["DOWN"]))
    out = w["outcome"]
    net = D(res["payoff"][out]) if out else None
    kinds = {}
    for r in rows:
        if r["sent"]:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    return {"orders_by_kind": kinds, "final_cost": {x: str(c[x]) for x in c},
            "avg_cost": {x: (None if q[x] == 0 else str((c[x] / q[x]).quantize(D("0.0001")))) for x in q},
            "adds_sent": len([r for r in rows if r["kind"] in ADD_KINDS and r["sent"]]),
            "adds_filled": len(adds), "adds_filled_qty": str(sum((fq(r) for r in adds), D(0))),
            "adds_filled_usd": str(sum((fq(r) * D(str(r["price"])) for r in adds), D(0))),
            "rungs_filled_qty": str(sum((fq(r) for r in rows if r["kind"] == MH.KIND_RUNG), D(0))),
            "filled_qty": str(sum((fq(r) for r in rows), D(0))),
            "matched_qty": str(m), "matched_pnl": str(matched),
            "residual_pnl": None if net is None else str(net - matched),
            "max_orders_sent": len([r for r in rows if r["sent"]])}


@pytest.mark.parametrize("cfg,model,slug", ITEMS)
def test_replay(tmp_path, monkeypatch, cfg, model, slug):
    w = RR.WBY[slug]
    RR._install_fills(monkeypatch, w, model)
    try:
        keep = {}
        res = E.run(tmp_path, monkeypatch, path=RR._path(w), arm="ON", extra_env=CONFIGS[cfg],
                    pace=lambda sim: keep.setdefault("sim", sim))
        m = dict(RR._metrics(res, w), census=_census(keep["sim"]), **_extra(res, w))
        err = None
    except Exception as exc:                                            # noqa: BLE001
        m, err = {}, "%s:%s" % (type(exc).__name__, str(exc)[:200])
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "replay_%s.jsonl" % os.environ.get("L5_WWI_SHARD", "0/1").replace("/", "of")),
              "a") as fh:
        fh.write(json.dumps(dict(m, cfg=cfg, model=model, slug=slug, outcome=w["outcome"], error=err),
                            default=str) + "\n")
