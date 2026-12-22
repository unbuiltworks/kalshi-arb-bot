"""Decode recorded SDK messages locally. No connection, keys, order API or ledger writes."""
from __future__ import annotations

import json
from collections import Counter

from polymarket_us.websocket.markets import MarketsWebSocket
from polymarket_us.websocket.private import PrivateWebSocket
from src import l5_btc5m_order_stream as stream
from src import pmus_private_ws as private


def _one(ws, record, names):
    # 2.4.1 exposes no standalone decoder. Use the pinned receive dispatcher
    # with inert inputs, never connect(). Refuse ambiguous event envelopes.
    if not isinstance(record, dict) or record.get("error") or "heartbeat" in record:
        raise ValueError("not a data frame")
    if sum(field in record for field in names) != 1:
        raise ValueError("ambiguous/unsupported envelope")
    seen = []
    client = ws(key_id="", secret_key="")
    for kind in set(names.values()):
        client.on(kind, lambda msg, k=kind: seen.append((k, msg)))
    client._handle_message(json.dumps(record, allow_nan=False))
    if len(seen) != 1:
        raise ValueError("SDK dispatch failed")
    return seen[0]


def direction(side):
    if isinstance(side, str):
        return {"BUY": "BUY", "ORDER_SIDE_BUY": "BUY",
                "SELL": "SELL", "ORDER_SIDE_SELL": "SELL"}.get(side.upper().strip())
    return None


def _v(x):
    return x.get("value") if isinstance(x, dict) else x


def public_row(frame, received):
    """Raw SDK book or public print -> same fields as BTC5m calibration."""
    kind, obj = _one(MarketsWebSocket, frame,
                     {"trade": "trade", "marketData": "market_data"})
    data = obj["trade" if kind == "trade" else "marketData"]
    out = {"recv_t": received, "slug": data["marketSlug"]}
    if kind == "trade":
        side = (data.get("taker") or {}).get("side")
        sides = {direction(x) for x in (side, data.get("side"), data.get("takerSide"),
                                        data.get("taker_side")) if x is not None}
        taker = next(iter(sides)) if len(sides) == 1 else None
        maker = (data.get("maker") or {}).get("side")
        if maker is not None and direction(maker) != {"BUY": "SELL", "SELL": "BUY"}.get(taker):
            taker = None
        return dict(out, kind="trade", public=True, price=_v(data["price"]),
                    qty=_v(data["quantity"]), taker_side=taker, event_time=data.get("tradeTime"))
    def levels(key):
        return [[_v(x["px"]), _v(x["qty"])] for x in data[key][:5]]
    return dict(out, kind="depth", bids=levels("bids"), asks=levels("offers"))


def check_updates(frames, owned):
    """Count unique owned execution hints. Never promote hints to fills.

    owned maps exact venue IDs to a market slug. Private frames do not
    enter the market simulator or appear in the returned aggregate.
    """
    stats, seen = Counter(), set()
    aliases = {"orderSubscriptionSnapshot": "order_snapshot", "ordersSnapshot": "order_snapshot",
               "orderSubscriptionUpdate": "order_update", "orderUpdate": "order_update"}
    for frame in frames:
        try:
            kind, obj = _one(PrivateWebSocket, frame, aliases)
            if stream.frame_type(obj) != kind:
                stats["disagreement"] += 1
                continue
            if kind == "order_snapshot":
                stats["snapshots"] += 1
                continue
            oid, (xid, _) = next(iter(stream._update_meta(obj).items()))
            ex = (obj.get("orderSubscriptionUpdate") or obj["orderUpdate"])["execution"]
            row = ex["order"]
            if not xid or not oid or row.get("id") != oid or not row.get("marketSlug"):
                raise ValueError("missing identity")
            if oid not in owned or owned[oid] != row["marketSlug"]:
                stats["foreign"] += 1
                continue
            if (oid, xid) in seen:
                stats["duplicate"] += 1
                continue
            seen.add((oid, xid))
            stats["owned_hints"] += 1
            if private.row_filled(row) is None:
                stats["unreadable_quantity"] += 1
        except (AttributeError, TypeError, ValueError, KeyError, StopIteration):
            stats["invalid"] += 1
    return dict(stats)
