"""REPLAY DIAGNOSTIC ONLY -- NOT EVIDENCE FOR PROMOTION.

Latency sensitivity of the BTC5m Win-Win treatment (winwin_apply over the
orders the Friday controller actually placed) versus the Friday controller as
run live (campaign btc5m-campaign-20261204-1505z, settled +$0.0312).

Mechanism. The treatment can only drop, shrink or lower the price of a PLACE
order (see src/l5_btc5m_controller.winwin_apply). For each live step that
placed orders, the treatment sees inventory built from the counterfactual
(kept) fills it would know about after an inventory-visibility latency L,
the live resting orders (minus orders it dropped), the step's book and p_up.
Fill model: a kept order fills exactly as live, scaled by kept/placed qty;
a price-lowered order is assumed NOT to fill (conservative); a dropped order
does not fill. No new order can be invented, no queue model, no market
impact, no re-decision between 5 s steps. Settlement uses the venue winner.

Known limits (see CLAUDE.md): an earlier offline replay failed parity with
this campaign and its sign depended on assumed latency. This table only
asks how the treatment's subtraction changes with L; it is not a P&L claim.
"""
from __future__ import annotations

import json
import os
import sys
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import latency_fixtures as FX  # noqa: E402
from src import l5_btc5m_controller as C  # noqa: E402

LAGS = ["live_step_seen", "0", "0.05", "0.5", "2.0", "5.2", "10.4"]
LABEL = "REPLAY DIAGNOSTIC; modeled fills; not settled evidence; not for promotion"


def settle_pnl(fills, settle, frac):
    out, n_kept = D(0), D(0)
    for f in fills:
        k = frac.get(f["order_id"], D(1))
        q = D(f["qty"]) * k
        win = settle[f["window"]]["winner"] == f["side"]
        out += (q if win else D(0)) - q * D(f["own_price"]) - D(f["venue_fee"] or 0) * k
        n_kept += k
    return out, n_kept


def run(lag):
    steps, fills, orders, settle = FX.friday_tables()
    prm = C.Params(**FX.FRIDAY_PARAMS)
    frac = {}
    stats = {"places": 0, "kept": 0, "shrunk": 0, "repriced": 0, "dropped": 0}
    for s in steps:
        if not s["placed"] or not s["yes_bid"]:
            continue
        t = float(s["t_s"])
        ids = s["placed_ids"].split(";")
        places = []
        for spec, oid in zip(s["placed"].split(";"), ids):
            side, rest = spec.split("@")
            px, q = rest.split("x")
            places.append({"op": "PLACE", "side": side, "price": D(px), "qty": D(q),
                           "post_only": True, "id": oid})
        inv = FX.inventory_at(fills, s["window"], t,
                              lag=None if lag == "live_step_seen" else float(lag), kept=frac)
        dropped = {k for k, v in frac.items() if v == 0}
        rest = FX.resting_at(orders, s["window"], t, exclude=set(ids) | dropped)
        res = {"action": s["action"], "why": s["why"], "orders": places, "evaluation": {}}
        out = C.winwin_apply(res, inventory=inv, resting=rest, params=prm,
                             p_up=(D(s["p_up"]) if s["p_up"] else None),
                             book={"bid": D(s["yes_bid"]), "ask": D(s["yes_ask"])})
        kept = {o["id"]: o for o in out["orders"] if o.get("op") == "PLACE"}
        for o in places:
            stats["places"] += 1
            k = kept.get(o["id"])
            if k is None:
                frac[o["id"]] = D(0); stats["dropped"] += 1
            elif k["price"] != o["price"]:
                frac[o["id"]] = D(0); stats["repriced"] += 1
            elif k["qty"] != o["qty"]:
                frac[o["id"]] = k["qty"] / o["qty"]; stats["shrunk"] += 1
            else:
                stats["kept"] += 1
    pnl, nk = settle_pnl(fills, settle, frac)
    return dict(stats, replay_settled_usd=str(pnl.quantize(D("0.0001"))),
                fill_equivalents_kept=str(nk.quantize(D("0.01"))))


def main():
    os.environ[C.CONTROLLER_ENV] = "ON"
    _, fills, _, settle = FX.friday_tables()
    base, _ = settle_pnl(fills, settle, {})
    venue = sum(D(r["settled_net_usd"]) for r in settle.values())
    table = {"label": LABEL,
             "friday_live_from_fills_usd": str(base.quantize(D("0.0001"))),
             "friday_venue_settlement_usd": str(venue.quantize(D("0.0001"))),
             "n_fills": len(fills), "treatment_by_inventory_latency_s": {}}
    for lag in LAGS:
        table["treatment_by_inventory_latency_s"][lag] = run(lag)
    print(json.dumps(table, indent=1))
    (Path(__file__).resolve().parent / "replay_latency_result.json").write_text(
        json.dumps(table, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
