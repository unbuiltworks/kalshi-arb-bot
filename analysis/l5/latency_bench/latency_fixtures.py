"""Deterministic decision fixtures for the latency bench and equivalence tests.

OFFLINE ONLY. BTC5m states come from the Friday campaign step records
(btc5m-campaign-20261204-1505z, copied from analysis/l5/btc5m/friday_reference/data
on dev/l5-btc5m-friday-reference); inventory = fills the step had seen, resting =
orders live at the step's time. Sports states come from the historical fills in
analysis/l5/sports/counterfactual_20261202/fills_classified.csv with seeded
outstanding orders and a book around the fill price.
"""
from __future__ import annotations

import collections
import csv
import random
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DATA = Path(__file__).resolve().parent / "data"
ZERO = D(0)

#: Friday ran STRADDLE mode (steps record STRADDLE_RESTING / TRAJECTORY_ADD).
FRIDAY_PARAMS = dict(entry_mode="STRADDLE", clip_usd=D("0.40"), hedge_enabled=False,
                     reserve_mode="NONE", max_exposure_usd=D("3.00"),
                     straddle_price=D("0.08"), straddle_p_pair_natural=D("0.070"),
                     straddle_p_complete=D("0.131"), straddle_p_lone_win=D("0.0981"))


def _rows(name):
    with open(DATA / name) as f:
        return list(csv.DictReader(f))


def friday_tables():
    steps = _rows("steps.csv")
    fills = _rows("fills.csv")
    orders = _rows("orders.csv")
    settle = {r["window"]: r for r in _rows("settlement.csv")}
    return steps, fills, orders, settle


def inventory_at(fills, window, t, lag=None, kept=None):
    """Inventory from fills of `window`. lag=None: fills the step reported
    (step_seen_t_s <= t). lag=L: fills with venue time <= t - L.
    kept: optional {order_id: qty_fraction} to scale fills (counterfactual)."""
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}
    for f in fills:
        if f["window"] != window:
            continue
        if lag is None:
            seen = f["step_seen_t_s"] and float(f["step_seen_t_s"]) <= t
        else:
            seen = float(f["t_fill_s"]) <= t - lag
        if not seen:
            continue
        k = D(1) if kept is None else kept.get(f["order_id"], D(1))
        q = D(f["qty"]) * k
        inv[f["side"]][0] += q
        inv[f["side"]][1] += q * D(f["own_price"]) + D(f["venue_fee"] or 0) * k
    return {s: {"qty": v[0], "cost": v[1]} for s, v in inv.items()}


def resting_at(orders, window, t, exclude=()):
    out = []
    for o in orders:
        if o["window"] != window or o["order_id"] in exclude:
            continue
        if float(o["t_insert_s"]) <= t < float(o["t_last_s"] or 1e9):
            rem = D(o["qty"]) - D(o["filled_qty"] or 0)
            if rem > 0:
                out.append({"id": o["order_id"], "side": o["side"],
                            "price": D(o["limit_own"]), "qty": rem,
                            "age_s": t - float(o["t_insert_s"])})
    return out


def btc5m_fixtures():
    """One decide() kwargs dict per Friday step that had a book (n ~ 866)."""
    from src import l5_btc5m_controller as C
    steps, fills, orders, _ = friday_tables()
    prm = C.Params(**FRIDAY_PARAMS)
    out = []
    for s in steps:
        if not s["yes_bid"] or not s["yes_ask"]:
            continue
        t = float(s["t_s"])
        out.append(dict(book={"bid": D(s["yes_bid"]), "ask": D(s["yes_ask"]), "age_s": 0.03},
                        t_in_window_s=t,
                        inventory=inventory_at(fills, s["window"], t),
                        resting=resting_at(orders, s["window"], t),
                        params=prm, p_up=(D(s["p_up"]) if s["p_up"] else None),
                        p_source="MODEL" if s["p_up"] else None))
    return out


def sports_fixtures(seed=251, max_outstanding=4):
    """(pos, cost, kwargs) per historical sports fill state, with 0..max
    seeded outstanding maker orders and a two-sided book near the fill."""
    rng = random.Random(seed)
    with open(ROOT / "analysis/l5/sports/counterfactual_20261202/fills_classified.csv") as f:
        rows = sorted(csv.DictReader(f), key=lambda r: r["t"])
    pos = collections.defaultdict(lambda: {"YES": ZERO, "NO": ZERO})
    cost = collections.defaultdict(lambda: {"YES": ZERO, "NO": ZERO})
    out = []
    for r in rows:
        slug, side, px, q = r["slug"], r["side"], D(r["px"]), D(r["qty"])
        py = px if side == "YES" else 1 - px
        bid = max(D("0.02"), min(D("0.97"), py))
        book = {"YES": {"bids": [[bid - D("0.01"), "40"], [bid - D("0.02"), "80"]],
                        "asks": [[bid, "25"], [bid + D("0.01"), "60"]]},
                "NO": {"bids": [[D(1) - bid - D("0.01"), "30"]],
                       "asks": [[D(1) - bid + D("0.01"), "35"], [D(1) - bid + D("0.02"), "70"]]}}
        outstanding = [{"side": rng.choice(("YES", "NO")),
                        "px": D(rng.randint(5, 95)) / 100,
                        "qty": D(rng.randint(1, 50)) / 10}
                       for _ in range(rng.randint(0, max_outstanding))]
        fair = None
        if r.get("fair_d"):
            fv = px + D(r["fair_d"])
            fy = fv if side == "YES" else 1 - fv
            fair = (fy - D("0.02"), fy + D("0.02"))
        out.append((dict(pos[slug]), dict(cost[slug]),
                    dict(outstanding=outstanding, book=book, fair=fair, clip="5")))
        pos[slug][side] += q
        cost[slug][side] += q * px
    return out
