"""READ-ONLY reconstruction of the owner's MANUAL Kalshi Sports Win-Win trades.

No safe credential-free path to the owner's Kalshi fills exists (the
/portfolio/* endpoints need the owner's key; this module never touches a
key or the network). It runs on exports the owner provides:

  fills.csv  (Kalshi fills; one row per fill)  REQUIRED columns, any alias:
     ticker | market_ticker          market ticker
     side                            yes / no
     action                          buy / sell      (default buy)
     count | quantity | contracts    contracts
     yes_price | no_price | price    cents (1-99) or dollars (0.01-0.99);
                                     `price` is the price of `side`
     created_time | ts | time        ISO-8601 or epoch seconds
   OPTIONAL: is_taker (true/false), fee | fee_cost (dollars), order_id
  orders.csv (Kalshi orders; one row per order, incl. cancelled/unfilled)
     order_id, ticker, side, action, yes_price|no_price|price,
     initial_count|count, fill_count|filled, status, created_time,
     last_update_time | cancelled_time (optional)
  settlements.csv (optional): ticker, market_result (yes/no/void)

Output: per-market reconstruction (inventory progression, matched/residual,
Kalshi fees, settled P&L, incomplete pairs, unfilled orders, time to pair)
written ONLY to a private directory (raw account data must never be
committed), plus an ANONYMIZED aggregate (no tickers, ids, balances).
Rewards are not in fills: reported as a separate, credited-only field.

    python3 -m src.sports_winwin_manual_ingest --fills F --orders O \
        [--settlements S] --out /private/dir
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Mapping, Optional

from src import sports_winwin_maker as W

ALIASES = {
    "ticker": ("ticker", "market_ticker", "market"),
    "side": ("side",),
    "action": ("action",),
    "count": ("count", "quantity", "contracts", "initial_count"),
    "time": ("created_time", "ts", "time", "timestamp"),
    "is_taker": ("is_taker", "taker"),
    "fee": ("fee", "fee_cost", "fees"),
    "order_id": ("order_id", "id"),
    "filled": ("fill_count", "filled", "filled_count"),
    "status": ("status",),
    "result": ("market_result", "result"),
}


def _get(r: Mapping[str, str], key: str) -> Optional[str]:
    for a in ALIASES[key]:
        v = r.get(a)
        if v not in (None, ""):
            return v.strip()
    return None


def _px(v: str) -> D:
    x = D(v)
    return x / 100 if x >= 1 else x


def side_price(r: Mapping[str, str]) -> D:
    side = (_get(r, "side") or "").lower()
    if r.get("price") not in (None, ""):
        return _px(r["price"])
    if side == "yes" and r.get("yes_price") not in (None, ""):
        return _px(r["yes_price"])
    if side == "no" and r.get("no_price") not in (None, ""):
        return _px(r["no_price"])
    if side == "no" and r.get("yes_price") not in (None, ""):
        return W.ONE - _px(r["yes_price"])
    if side == "yes" and r.get("no_price") not in (None, ""):
        return W.ONE - _px(r["no_price"])
    raise ValueError("row has no price")


def _ts(v: Optional[str]) -> float:
    if v is None:
        return 0.0
    try:
        return float(v)
    except ValueError:
        return dt.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()


def _truthy(v: Optional[str]) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "t")


def read_csv(path: Optional[str]) -> List[Dict[str, str]]:
    if not path:
        return []
    with open(path, newline="") as fh:
        return [{(k or "").strip().lower(): (v or "") for k, v in r.items()}
                for r in csv.DictReader(fh)]


def reconstruct(fills: Iterable[Mapping[str, str]],
                orders: Iterable[Mapping[str, str]] = (),
                results: Optional[Mapping[str, str]] = None,
                venue: W.Venue = W.KALSHI) -> Dict[str, Dict[str, Any]]:
    """Per-market reconstruction. Sells reduce inventory at average cost
    (realized trade P&L kept separately)."""
    results = results or {}
    by: Dict[str, List[Mapping[str, str]]] = {}
    for r in fills:
        by.setdefault(_get(r, "ticker") or "?", []).append(r)
    ords: Dict[str, List[Mapping[str, str]]] = {}
    for r in orders:
        ords.setdefault(_get(r, "ticker") or "?", []).append(r)
    out: Dict[str, Dict[str, Any]] = {}
    for tk in sorted(set(by) | set(ords)):
        inv = W.Inventory()
        sold = D(0)
        path, fifo, pair_dt = [], {"YES": [], "NO": []}, []
        maker = taker = D(0)
        for r in sorted(by.get(tk, []), key=lambda r: _ts(_get(r, "time"))):
            side = (_get(r, "side") or "").upper()
            q = D(_get(r, "count") or "0")
            px = side_price(r)
            t = _ts(_get(r, "time"))
            tkr = _truthy(_get(r, "is_taker"))
            fee_s = _get(r, "fee")
            fee = D(fee_s) if fee_s is not None else \
                (venue.taker_fee if tkr else venue.maker_fee)(px, q)
            if tkr:
                taker += q
            else:
                maker += q
            if (_get(r, "action") or "buy").lower() == "sell":
                a = inv.avg(side) or D(0)
                inv.qty[side] -= q
                inv.cost[side] -= a * q
                inv.fees += fee
                sold += (px - a) * q
            else:
                inv.add(side, px, q, fee)
                o = "NO" if side == "YES" else "YES"
                rem = q
                while rem > 0 and fifo[o]:
                    t0, k = fifo[o][0]
                    m = min(k, rem)
                    pair_dt.append(t - t0)
                    rem -= m
                    fifo[o][0] = (t0, k - m)
                    if fifo[o][0][1] == 0:
                        fifo[o].pop(0)
                if rem > 0:
                    fifo[side].append((t, rem))
            path.append({"t": t, "side": side, "px": str(px), "qty": str(q),
                         "yes": str(inv.qty["YES"]), "no": str(inv.qty["NO"]),
                         "floor": str(inv.floor())})
        res = (results.get(tk) or "").lower()
        oc = 1 if res == "yes" else 0 if res == "no" else None
        e = W.economics(inv, oc)
        e["trade_pnl_from_sells"] = sold
        if e.get("net") is not None:
            e["net"] += sold
        os_ = ords.get(tk, [])
        unfilled = [o for o in os_ if D(_get(o, "filled") or "0") == 0]
        e.update(
            path=path, maker_contracts=maker, taker_contracts=taker,
            orders=len(os_), unfilled_orders=len(unfilled),
            incomplete_pair=bool(e["residual_contracts"]),
            unsuccessful=(e.get("net") is not None and e["net"] < 0),
            median_time_to_pair_s=(sorted(pair_dt)[len(pair_dt) // 2]
                                   if pair_dt else None))
        out[tk] = e
    return out


def aggregate(rec: Mapping[str, Mapping[str, Any]]) -> Dict[str, Any]:
    """Anonymized totals: no tickers, ids, timestamps or balances."""
    def s(k):
        return float(sum((r.get(k) or D(0)) for r in rec.values()
                         if isinstance(r.get(k), D)))
    settled = [r for r in rec.values() if r.get("label") == "settled"]
    return {
        "markets": len(rec), "settled_markets": len(settled),
        "incomplete_pairs": sum(1 for r in rec.values() if r["incomplete_pair"]),
        "unsuccessful_markets": sum(1 for r in rec.values() if r["unsuccessful"]),
        "orders": sum(r["orders"] for r in rec.values()),
        "unfilled_orders": sum(r["unfilled_orders"] for r in rec.values()),
        "matched_contracts": s("matched_contracts"),
        "residual_contracts": s("residual_contracts"),
        "matched_gross_usd": s("matched_gross"),
        "residual_pnl_usd_settled": float(sum(r["residual_pnl"] for r in settled)),
        "fees_usd": s("fees"),
        "net_usd_settled": float(sum(r["net"] for r in settled)),
        "maker_share": (s("maker_contracts") /
                        max(1e-9, s("maker_contracts") + s("taker_contracts"))),
        "rewards_credited_usd": None,
        "rewards_note": "not in fills; supply credited reward rows separately",
        "label": "settled only where market_result supplied; rest unsettled",
    }


def _jsonable(x: Any) -> Any:
    if isinstance(x, D):
        return str(x)
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_jsonable(v) for v in x]
    return x


def main(argv: Optional[List[str]] = None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fills", required=True)
    ap.add_argument("--orders")
    ap.add_argument("--settlements")
    ap.add_argument("--out", required=True,
                    help="PRIVATE directory (never inside the repo)")
    a = ap.parse_args(argv)
    if os.path.abspath(a.out).startswith(os.path.abspath(".")):
        raise SystemExit("refusing: --out must be outside the repository")
    res = {(_get(r, "ticker") or "?"): (_get(r, "result") or "")
           for r in read_csv(a.settlements)}
    rec = reconstruct(read_csv(a.fills), read_csv(a.orders), res)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "per_market_PRIVATE.json"), "w") as fh:
        json.dump(_jsonable(rec), fh, indent=1)
    agg = aggregate(rec)
    with open(os.path.join(a.out, "aggregate_anonymized.json"), "w") as fh:
        json.dump(agg, fh, indent=1)
    print(json.dumps(agg, indent=1))


if __name__ == "__main__":
    main()
