"""WHY IS ACCUMULATION SMALL, AND DOES SCALE FIX IT? (OFFLINE; SIMULATED/REPLAY and MODELED; no live parity; analysis
only: no controller code, default or limit is changed.)

The existing controller at 70146865, the 91 recorded windows of open_admission_v2 and the scripted paths C1, C2, D of
walkthrough.py, at the APPROVED core (0.50 a side) and the APPROVED limits, under the planner arms below. Each run
records, per step, every refused or reduced falling-side add with its rule and the quantity not bought, and the
capital actually used (cost outstanding, per-side cost, unmatched exposure, worst case).

Larger cores (1, 2, 5 a side) are NOT run through the executor: the approved limit package and the parameter bounds
(open_qty <= 2.00, clip_max_qty <= 0.50, risk_budget_usd <= 0.40) do not admit them without code/limit changes. They
are obtained in scaling_tables.py by the controller's homogeneity in quantity (every quantity, budget and dollar
limit x k), which tests/test_l5_btc5m_ww_inventory_scaling.py verifies on the planner itself.

  L5_WWS_OUT=<dir> L5_WWS_SHARD=i/N python -m pytest -q -p tests.conftest \\
      analysis/l5/btc5m/winwin_inventory/scaling_replay.py --basetemp=<private>
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal as D

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "open_admission_v2"))
sys.path.insert(0, HERE)
import replay_recorded as RR  # noqa: E402
import walkthrough as W  # noqa: E402
from src import l5_btc5m_completion_priority as CP  # noqa: E402
from src import l5_btc5m_cycle_profit_guard as CG  # noqa: E402
from src import l5_btc5m_maker_hybrid as MH  # noqa: E402
from src import l5_btc5m_ww_inventory as WWI  # noqa: E402
from tests import l5_btc5m_e2e_acceptance_harness as E  # noqa: E402

OUT = os.environ.get("L5_WWS_OUT", "/tmp/claude-0/s/528723647497/scratchpad/ww/scaling")
UP, DN = "UP", "DOWN"
LIVE = dict(W.LIVE)
WIDE = {"clip_max_qty": "0.50", "max_adds": 20}


def _ww(p):
    return dict(LIVE, **{WWI.ENV: "ON", WWI.PARAMS_ENV: json.dumps(p)})


#: risk budgets are dollars per window at the 0.50 core (all inside the planner's bound 0.40 = the unmatched limit)
ARMS = {
    "OPEN_ONLY": dict(LIVE, **{CG.MODE_ENV: "BOTH", CG.RETAIN_ENV: "0"}),
    "B0_DEFAULT": _ww({}),                                              # floor 0, clip_max 0.25, max_adds 6
    "B0_WIDE": _ww(dict(WIDE)),                                         # floor 0, clip_max 0.50, max_adds 20
    "B05": _ww(dict(WIDE, risk_budget_usd="0.05")),
    "B15": _ww(dict(WIDE, risk_budget_usd="0.15")),
    "B40": _ww(dict(WIDE, risk_budget_usd="0.40")),
}
CLIP = {"OPEN_ONLY": D("0"), "B0_DEFAULT": D("0.25")}
#: rule -> class
CLASSES = (("a_capital_limits", "per-side 1.20, exposure 2.00, window / daily / campaign loss"),
           ("b_unmatched_limit", "unmatched exposure 0.40"),
           ("c_locked_profit", "FLOOR on the matched lock (retain, risk budget), EXTEND_PROFIT_GUARD"),
           ("d_price_admission", "NOT_FALLEN (max_depth_ticks, ladder_step, pair ceiling), PRICE_INVALID"),
           ("e_execution_rules", "min_remaining_s / cutoff, live-order slots, max_adds, core not balanced"))


def klass(rule):
    r = str(rule)
    if r.startswith("LIMIT:"):
        return "b_unmatched_limit" if "UNMATCH" in r.upper() else "a_capital_limits"
    if r in ("FLOOR", "EXTEND_PROFIT_GUARD") or r.startswith("FLOOR"):
        return "c_locked_profit"
    if r in ("NOT_FALLEN", "PRICE_INVALID", "NO_INVENTORY_ON_SIDE"):
        return "d_price_admission"
    return "e_execution_rules"


def attribution(step_lines, clip):
    """Per falling-side candidate and step: intended = clip_max_qty; not bought = intended - admitted quantity,
    attributed to the rule that refused or reduced it. Returns {rule: [count, qty not bought]} and totals."""
    out, intended, admitted, steps = {}, D(0), D(0), 0

    def add(rule, q):
        x = out.setdefault(rule, [0, D(0)])
        x[0] += 1
        x[1] += q
    for s in step_lines:
        ww = ((((s.get("maker_hybrid") or {}).get("plan") or {}).get("cycle") or {}).get("ww_inventory"))
        if not ww:
            continue
        steps += 1
        if ww.get("why"):
            #: the planner did not run this step (one candidate's worth of intended quantity)
            intended += clip
            add(str(ww["why"]).split(":")[0], clip)
            continue
        for c in ww.get("candidates") or ():
            if c.get("action") != "FALLING_SIDE_ADD":
                continue
            intended += clip
            if c.get("admitted"):
                q = D(c["qty"])
                admitted += q
                if q < clip:
                    rule = c.get("why_size") or ("FLOOR" if D(str(c.get("qty_from_room"))) < clip else "CLIP")
                    add(rule, clip - q)
            else:
                rule = c.get("why")
                if rule == "SLOTS" or ww.get("slots_full"):
                    rule = "SLOTS"
                add(str(rule), clip)
    return {"rules": {k: [v[0], str(v[1])] for k, v in out.items()}, "intended": str(intended),
            "admitted": str(admitted), "planner_steps": steps}


def usage(states):
    """Capital actually used over the window (filled inventory + every resting order)."""
    m = {"max_cost_outstanding": D(0), "max_side_cost": D(0), "max_unmatched_cost": D(0), "min_worst": None,
         "min_worst_after_core": None}
    seen = False
    for s in states:
        q, c = s["qty"], s["cost"]
        side = {x: D(str(c[x])) for x in (UP, DN)}
        for p in s["pending"]:
            side[p[0]] += D(str(p[1])) * D(str(p[2]))
        m["max_cost_outstanding"] = max(m["max_cost_outstanding"], side[UP] + side[DN])
        m["max_side_cost"] = max(m["max_side_cost"], side[UP], side[DN])
        gap = D(str(q[UP])) - D(str(q[DN]))
        if gap != 0:
            h = UP if gap > 0 else DN
            m["max_unmatched_cost"] = max(m["max_unmatched_cost"], abs(gap) * D(str(c[h])) / D(str(q[h])))
        w = min(CP.worst_vector(q, c, s["pending"]).values())
        m["min_worst"] = w if m["min_worst"] is None else min(m["min_worst"], w)
        seen = seen or q[UP] == q[DN] > 0
        if seen:
            m["min_worst_after_core"] = w if m["min_worst_after_core"] is None else min(m["min_worst_after_core"], w)
    return {k: (None if v is None else str(v)) for k, v in m.items()}


def instrument(keep):
    def pace(sim):
        keep["sim"] = sim
        real = sim.ex.step

        def step(**k):
            rep = real(**k)
            st = sim.ex._profit_lock_state(E.M0)
            if st.get("ok"):
                keep.setdefault("states", []).append({"qty": dict(st["qty"]), "cost": dict(st["cost"]),
                                                      "pending": list(st["pending"])})
            return rep
        sim.ex.step = step
    return pace


def measure(res, keep, arm, outcome):
    rows = res["orders"]

    def fq(r):
        return D(str(r["filled"] or "0"))
    inv = res["inventory"]
    q = {s: D(inv[s]["qty"]) for s in (UP, DN)}
    c = {s: D(inv[s]["cost"]) for s in (UP, DN)}
    m = min(q.values())
    fee = D(res["fees_usd"])
    matched = D(0)
    if m > 0:
        matched = m * (1 - c[UP] / q[UP] - c[DN] / q[DN]) - fee * (2 * m / (q[UP] + q[DN]))
    net = None if not outcome else D(res["payoff"][outcome])
    core = sum((fq(r) for r in rows if r["kind"] == MH.KIND_OPEN), D(0))
    balanced = any(s["qty"][UP] == s["qty"][DN] > 0 for s in keep.get("states", []))
    clip = CLIP.get(arm, D("0.50"))
    return dict(usage(keep.get("states", [])), **attribution(keep["sim"].steps(), clip), **{
        "net": None if net is None else str(net), "matched_pnl": str(matched),
        "residual_pnl": None if net is None else str(net - matched), "core_qty": str(core),
        "core_balanced": balanced,
        "incremental_qty": str(sum((fq(r) for r in rows if r["kind"] != MH.KIND_OPEN), D(0))),
        "add_orders_sent": len([r for r in rows if r["kind"] == WWI.KIND_ADD and r["sent"]]),
        "add_orders_filled": len([r for r in rows if r["kind"] == WWI.KIND_ADD and fq(r) > 0]),
        "add_qty_filled": str(sum((fq(r) for r in rows if r["kind"] == WWI.KIND_ADD), D(0))),
        "max_add_qty": str(max([D(str(r["qty"])) for r in rows if r["kind"] == WWI.KIND_ADD and r["sent"]]
                               or [D(0)])),
        "gross_payout": {s: str(q[s]) for s in q}, "total_cost": str(c[UP] + c[DN]),
        "orders": [(r["kind"], r["side"], str(r["price"]), str(r["qty"]), r["t"]) for r in rows if r["sent"]],
        "resv_violations": len(res.get("resv_violations") or ())})


ITEMS = [(a, m, w["slug"]) for a in ARMS for m in ("THROUGH", "QUEUE") for w in RR.WS]
_sh = os.environ.get("L5_WWS_SHARD", "0/1").split("/")
ITEMS = [x for i, x in enumerate(ITEMS) if i % int(_sh[1]) == int(_sh[0])]


def _depth(w, orders):
    """Per sent order: (qty, smaller top-of-book size, smaller 5-level depth) of the recorded UP book at placement."""
    out = []
    for kind, _side, _px, qty, t in orders:
        bk = w["book"][min(299, max(0, int(float(t or 0))))]
        if bk is None:
            continue
        out.append((kind, qty, round(min(bk[2], bk[3]), 2), round(min(sum(bk[4].values()), sum(bk[5].values())), 2)))
    return out


@pytest.mark.parametrize("arm,model,slug", ITEMS)
def test_replay(tmp_path, monkeypatch, arm, model, slug):
    w = RR.WBY[slug]
    RR._install_fills(monkeypatch, w, model)
    keep = {}
    try:
        res = E.run(tmp_path, monkeypatch, path=RR._path(w), arm="ON", extra_env=ARMS[arm], pace=instrument(keep))
        m = measure(res, keep, arm, w["outcome"])
        m["depth"] = _depth(w, m.pop("orders"))
        err = None
    except Exception as exc:                                            # noqa: BLE001
        m, err = {}, "%s:%s" % (type(exc).__name__, str(exc)[:200])
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "scaling_%s.jsonl" % os.environ.get("L5_WWS_SHARD", "0/1").replace("/", "of")),
              "a") as fh:
        fh.write(json.dumps(dict(m, arm=arm, model=model, slug=slug, outcome=w["outcome"], error=err),
                            default=str) + "\n")


def run_path(tmp_path, mp, name, arm):
    """One scripted walk-through path (C1, C2, D) under `arm`; the same measurements."""
    keep = {}
    st = W.PATHS[name]
    res = E.run(tmp_path, mp, arm="ON", extra_env=ARMS[arm], pace=instrument(keep), path=W._path(st),
                hooks=[(st[0][1] + 0.4, E.fill_open(UP)), (st[0][1] + 0.4, E.fill_open(DN))])
    m = measure(res, keep, arm, W.SETTLES[name])
    m.pop("orders")
    m["payoff"] = {k: str(v) for k, v in res["payoff"].items()}
    return m
