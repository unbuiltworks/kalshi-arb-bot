"""Offline supplemental activity check for the .50 maker review.
From the repo root, python -m tests.l5_btc5m_prepair_activity < proposal.json
Use the proposed offline lane map with the admission harness service defaults.
Uses the test harness's fictional account, identifiers and clock. No changes
to the map. Does not validate a release or replace any admission check.
"""
import json
import os
import sys
import tempfile
from decimal import Decimal as D

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as W
from tests import l5_btc5m_admission_check as A

LOT = D(".50")
START = [(0, .50), (8, .50), (20, .34), (75, .34)]
SWINGS = START + [(100, .60), (110, .60), (140, .31), (170, .65), (200, .30), (300, .55)]


def require(ok, label):
    if not ok:
        raise ValueError(label)


def flags(env):
    for name in ("WINWIN_SEED", "C6_INTEGRATED", "WW_PREPAIR_ACCUM", "WHOLEPOS_SIZING",
                 "WW_CHEAP_LADDER", "WW_PAYOFF_SLOTS", "WW_FILL_REASSESS", "SIMUL_OPEN",
                 "OPEN_PAIR_OR_SKIP", "OPEN_PAIR_PREVALIDATE", "DYNAMIC_ACCUM"):
        require(env.get("L5_BTC5M_" + name) == "ON", name)
    policy = DI.engine_config(env)
    require(policy != DI.INVALID and policy["speculative"] == "ON" and
            policy["replenish"] == "OFF", "INVENTORY_POLICY")
    require(env.get("L5_BTC5M_ACCUMULATION") == "ALL" and
            env.get(W.FINISH_GAP_ENV) == "REPAIR" and W.two_sided(W.config(env)), "TWO_SIDED_REPAIR")
    require(env.get(X.WW_OPEN_TAKER_ENV) in (None, "", "OFF") and
            env.get("L5_BTC5M_TAKER_COMPLETION") == "NO" and
            json.loads(env["L5_PERSISTENT_ENVELOPE"])["taker_allowed"] is False and
            not X.blocked_open_experiments(env), "MAKER_ONLY")
    cap = A.campaign_cap(env)
    require(D(env[W.OPEN_QTY_ENV]) == LOT and cap is not None and 0 < cap <= LOT,
            "REVIEW_LIMITS")


def run(env, heavy, light):
    def inspect(sim, out):
        flags(os.environ)
        require(not sim.ex.live_orders(), "WORKING_AT_CLOSE")
        filled = []
        for intent in sim.venue.sent:
            cid = intent["client_order_id"]
            row = sim.ex._ledger["orders"][cid]
            oid = row["venue_order_id"]
            require(sim.venue.by_oid[oid]["client_order_id"] == cid and
                    D(sim.venue.cum[oid]) == D(row["filled_qty"]), "FILL_MISMATCH")
            filled.append(D(row["filled_qty"]))
        out["filled"] = filled
        out["coverage"] = [v for s in sim.steps()
                           if (v := (s.get("winwin_set") or {}).get("prepair_coverage"))]

    path = SWINGS if heavy == "UP" else [(t, round(1-m, 3)) for t, m in SWINGS]
    with tempfile.TemporaryDirectory() as tmp:
        r = A.run_scenario(env, "maker", path, conservative=D(".7604"),
                           venue=D("20.7"), workdir=tmp, inspect=inspect)
    require(not r.get("error") and r["preflight"] == "PASSED" and
            r["reconcile"]["qty_match"] and not r["first_reservation_refusal"] and
            D(r["peak_reserved_gross_usd"]) <= 1 and D(r["peak_worst_case_loss_usd"]) <= A.campaign_cap(env),
            "SIMULATION")
    orders, filled = r["orders"], r["filled"]
    require(len(orders) == len(filled) >= 6 and not r["recovery_check"]["attempts"] and
            all(o["post_only"] is True and 0 < D(o["qty"]) <= LOT for o in orders), "MAKER_ORDERS")
    opening = {o["side"]: D(o["price"]) for o in orders[:2]}
    require(set(opening) == {heavy, light} and
            sum(f for o, f in zip(orders[:2], filled[:2]) if o["side"] == heavy) == LOT and
            all(o["t"] == 0 and D(o["qty"]) == LOT for o in orders[:2]), "OPENING")
    add = orders[2]
    extra = filled[2]
    require(add["side"] == heavy and D(add["price"]) < opening[heavy] and
            D(add["inv_before"][heavy]) == LOT and not D(add["inv_before"][light]) and
            0 < extra == D(add["qty"]) and extra * D(add["price"]) <= W.PREPAIR_INCREMENT_USD,
            "DISCOUNTED_FILL")
    require(any(v["side"] == light and D(v["gap"]) == LOT+extra and
                D(v["quoted"]) == LOT and D(v["residual"]) == extra
                for v in r["coverage"]), "GAP_AFTER_ADD")
    # The opening partner can reprice, and the remaining deficit may be
    # split across makers. Demand actual balance before any further growth.
    i = next((i for i in range(3, len(orders))
              if set(map(D, orders[i]["inv_before"].values())) == {LOT+extra}), None)
    require(i is not None and all(o["side"] == light for o in orders[3:i]) and
            any(D(o["inv_before"][heavy]) == LOT+extra and D(o["inv_before"][light]) == LOT
                for o in orders[3:i]) and
            sum(f for o, f in zip(orders[:i], filled[:i]) if o["side"] == light) == LOT+extra,
            "REBALANCE")
    q = r["reconcile"]["ledger_qty"]
    require({o["side"] for o, f in zip(orders[i:], filled[i:]) if f > 0} == {heavy, light}
            and D(q[heavy]) == D(q[light]) > LOT+extra, "LATER_TWO_SIDED_FILLS")
    return dict(orders=len(orders), fills=sum(f > 0 for f in filled), discounted_qty=str(extra),
                rebalanced_qty=str(LOT+extra), final_qty_each=q[heavy])


def check(env):
    flags(env)
    return {h: run(env, h, l) for h, l in (("UP", "DOWN"), ("DOWN", "UP"))}


if __name__ == "__main__":
    try:
        print(json.dumps(check(json.load(sys.stdin)), sort_keys=True))
    except Exception:
        sys.exit("OFFLINE_PREPAIR_ACTIVITY_UNPROVEN")
