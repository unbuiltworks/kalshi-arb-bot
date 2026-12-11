#!/usr/bin/env python3
"""Reconstruct, offline, what adaptive completion (arm B) could have done.

OFFLINE ONLY. Reads saved Railway log dumps -- JSON files shaped
{"deploy": [{"timestamp": ..., "message": "<KIND> <json>"}, ...]} -- and
never fetches anything. On release ccd2b79e the STEP line did not carry
`adaptive_completion_arm` or the `adaptive_completion` trace, and the
`placed` tuples carry no order reason, so an AC order and a core-controller
order with the same side/price/qty are INDISTINGUISHABLE in those logs.

ARM RULE (as coded, src/l5_btc5m_execution.adaptive_completion_arm with
L5_BTC5M_ADAPTIVE_COMPLETION=ALTERNATE): 5-minute window index since 00:00Z
parsed from the slug, odd -> B, even -> A. NOT the campaign ordinal: a
campaign started at 03:15Z (idx 39) runs B, A, B, A ... from its first
window. `--arm-mode ON` treats every window as B, `OFF` every window as A.

Per window it lists every order the STEP lines show placed (side, price,
qty, created time from the STEP line's utc, end state from the
SESSION_REPORT order table or else from STEP fills/cancels) and labels it:

  CORE                 arm A window: AC was off, the core controller placed it
  CORE_NOT_AC_PATTERN  arm B, but it cannot be an AC reprice (wrong side,
                       qty != unmatched, price not at bid / bid-1 tick, or
                       no unmatched inventory)
  AC_PATTERN_UNOBSERVABLE
                       arm B and it matches an AC reprice exactly (buy of
                       the light side for exactly the unmatched qty at the
                       side's bid or one tick below). The core controller
                       can place the same order; the log cannot say which.
  UNOBSERVABLE         inventory or book at placement time unknown

AC decisions that place nothing (HOLD, KEEP, DWELL, NO_ADMISSIBLE) and
the EV comparison behind every decision are UNOBSERVABLE on ccd2b79e.
Post-only is taken from the SESSION_REPORT `sent_post_only` when present.
Venue order ids are printed only as a short, non-reversible tag.

Usage: l5_btc5m_ac_reconstruct.py [--arm-mode ALTERNATE|ON|OFF] [--json]
       DUMP.json [DUMP.json ...]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional

TICK = Decimal("0.01")
SLUG_PREFIX = "cpc-btc-updown-5m-"


def _d(v: Any) -> Optional[Decimal]:
    try:
        x = Decimal(str(v))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return x if x.is_finite() else None


def slug_index(market: Any) -> Optional[int]:
    """Same rule as src/l5_btc5m_execution._slug_window_index."""
    if not isinstance(market, str) or len(market) < 17:
        return None
    t = market[-17:]
    if t[0] != "-" or t[5] != "-" or t[8] != "-" or t[11] != "-" \
            or t[-1] != "z":
        return None
    hhmm = t[12:16]
    if not hhmm.isdigit():
        return None
    hh, mm = int(hhmm[:2]), int(hhmm[2:])
    if hh > 23 or mm > 59:
        return None
    return hh * 12 + mm // 5


def arm_of(market: str, mode: str = "ALTERNATE") -> str:
    if mode == "ON":
        return "B"
    if mode == "OFF":
        return "A"
    i = slug_index(market)
    return "A" if i is None or i % 2 == 0 else "B"


def tag(vid: Any) -> Optional[str]:
    if vid is None:
        return None
    return "o-" + hashlib.sha256(str(vid).encode()).hexdigest()[:8]


def side_bid(side: str, bid: Optional[Decimal], ask: Optional[Decimal]
             ) -> Optional[Decimal]:
    """Book prices are YES (UP) terms; the DOWN bid is 1 - UP ask."""
    if side == "UP":
        return bid
    return None if ask is None else Decimal(1) - ask


def read_lines(paths: Iterable[str]) -> List[Dict[str, Any]]:
    """Every parseable L5_BTC5M_* line across the dumps, de-duplicated
    (overlapping dumps) and ordered by its own utc / log timestamp."""
    seen, out = set(), []
    for p in paths:
        with open(p) as fh:
            doc = json.load(fh)
        rows = doc.get("deploy") if isinstance(doc, dict) else doc
        for r in rows or ():
            msg = (r or {}).get("message") or ""
            kind, _, body = msg.partition(" ")
            if not kind.startswith("L5_BTC5M_"):
                continue
            try:
                d = json.loads(body)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            key = (kind, body)
            if key in seen:
                continue
            seen.add(key)
            out.append({"kind": kind, "ts": d.get("utc") or r.get("timestamp"),
                        "doc": d})
    out.sort(key=lambda x: str(x["ts"]))
    return out


def reconstruct(lines: List[Dict[str, Any]], arm_mode: str = "ALTERNATE"
                ) -> List[Dict[str, Any]]:
    windows: Dict[str, Dict[str, Any]] = {}
    for ln in lines:
        d = ln["doc"]
        m = d.get("market")
        if not isinstance(m, str) or not m.startswith(SLUG_PREFIX):
            continue
        w = windows.setdefault(m, {
            "market": m, "window_index": slug_index(m),
            "arm": arm_of(m, arm_mode), "inv": {"UP": Decimal(0),
                                                "DOWN": Decimal(0)},
            "inv_known": True, "orders": {}, "report": None, "steps": 0,
            "logged_ac": False})
        if ln["kind"] == "L5_BTC5M_SESSION_REPORT":
            w["report"] = d
            continue
        if ln["kind"] != "L5_BTC5M_STEP":
            continue
        w["steps"] += 1
        if "adaptive_completion_arm" in d or "adaptive_completion" in d:
            w["logged_ac"] = True
        bid, ask = _d(d.get("bid")), _d(d.get("ask"))
        for f in d.get("fills") or ():
            try:
                side, q, vid = f[0], _d(f[1]), f[3]
            except (IndexError, TypeError):
                w["inv_known"] = False
                continue
            if q is None or side not in w["inv"]:
                w["inv_known"] = False
                continue
            w["inv"][side] += q
            o = w["orders"].get(str(vid))
            if o is not None:
                o["filled_qty"] = str(_d(o["filled_qty"]) + q)
                o["state"] = "FILLED" if _d(o["filled_qty"]) >= _d(
                    o["qty"] or 0) else "PARTIAL"
        # the executor polls fills (and runs cancels) BEFORE it decides and
        # places, so a placement is judged on inventory AFTER this step's
        # fills. A fill that races a cancel issued after placement would be
        # counted one step early; it cannot be told apart in the log.
        inv = dict(w["inv"])
        for p in d.get("placed") or ():
            try:
                side, px, qty, vid = p[0], _d(p[1]), _d(p[2]), p[3]
            except (IndexError, TypeError, KeyError):
                continue
            o = {"tag": tag(vid), "_vid": vid, "side": side,
                 "price": None if px is None else str(px),
                 "qty": None if qty is None else str(qty),
                 "created_utc": d.get("utc"),
                 "t_in_window_s": d.get("t_in_window_s"),
                 "step_action": d.get("action"), "step_why": d.get("why"),
                 "inv_up": str(inv["UP"]), "inv_down": str(inv["DOWN"]),
                 "state": "LIVE?", "filled_qty": "0"}
            o["label"], o["note"] = classify(w["arm"], side, px, qty, inv,
                                             bid, ask, w["inv_known"])
            w["orders"][str(vid)] = o
        for c in d.get("cancelled") or ():
            o = w["orders"].get(str(c))
            if o is not None and o["state"] == "LIVE?":
                o["state"] = "CANCEL_SENT"
    out = []
    for m in sorted(windows):
        w = windows[m]
        rep = w["report"] or {}
        for r in rep.get("orders") or ():
            o = w["orders"].get(str(r.get("venue_order_id")))
            if o is None:
                continue
            o["state"] = r.get("state") or o["state"]
            o["filled_qty"] = r.get("filled_qty") or o["filled_qty"]
            o["post_only"] = r.get("sent_post_only")
            if o["label"] == "AC_PATTERN_UNOBSERVABLE" \
                    and r.get("sent_post_only") is False:
                o["label"], o["note"] = ("CORE_NOT_AC_PATTERN",
                                         "not post-only")
        orders = sorted(w["orders"].values(),
                        key=lambda o: str(o["created_utc"]))
        for o in orders:
            o.pop("_vid", None)
        #: the inventory above is rebuilt from STEP fills; a dump that
        #: misses lines under-counts it. Check against the venue-confirmed
        #: total when the SESSION_REPORT is present.
        tot = _d(rep.get("fills_qty"))
        got = w["inv"]["UP"] + w["inv"]["DOWN"]
        check = ("NO_SESSION_REPORT" if tot is None else
                 "OK" if tot == got else "MISMATCH(report %s, steps %s): "
                 "labels in this window may be wrong" % (tot, got))
        out.append({
            "inventory_check": check,
            "market": m, "window_index": w["window_index"], "arm": w["arm"],
            "steps": w["steps"], "session_report": bool(w["report"]),
            "ac_trace_logged": w["logged_ac"],
            "end_inventory": {k: str(v) for k, v in w["inv"].items()},
            "orders": orders,
            "non_placing_ac_decisions": (
                "LOGGED" if w["logged_ac"] else
                "UNOBSERVABLE (no AC trace on this release)"
                if w["arm"] == "B" else "N/A (arm A)")})
    return out


def classify(arm, side, px, qty, inv, bid, ask, inv_known):
    if arm == "A":
        return "CORE", "arm A: adaptive completion off"
    if not inv_known or px is None or qty is None:
        return "UNOBSERVABLE", "inventory or order fields unreadable"
    sb = side_bid(side, bid, ask)
    if sb is None:
        return "UNOBSERVABLE", "book at placement not logged"
    up, dn = inv["UP"], inv["DOWN"]
    unmatched = abs(up - dn)
    if unmatched <= 0:
        return "CORE_NOT_AC_PATTERN", "no unmatched inventory"
    light = "DOWN" if up > dn else "UP"
    if side != light:
        return "CORE_NOT_AC_PATTERN", "heavy side (light is %s)" % light
    # the AC floors U to the venue quantity step; compare at 2dp
    if qty.quantize(TICK) != unmatched.quantize(TICK):
        return "CORE_NOT_AC_PATTERN", "qty %s != unmatched %s" % (
            qty, unmatched)
    if px not in (sb, sb - TICK):
        return "CORE_NOT_AC_PATTERN", "price %s not at side bid %s or -1" % (
            px, sb)
    return ("AC_PATTERN_UNOBSERVABLE",
            "light side, qty == unmatched, at %s; core could place the "
            "same order" % ("bid" if px == sb else "bid-1tick"))


def render(windows: List[Dict[str, Any]]) -> str:
    rows = []
    for w in windows:
        rows.append("%s idx=%s arm=%s steps=%d report=%s end_inv=%s" % (
            w["market"], w["window_index"], w["arm"], w["steps"],
            "yes" if w["session_report"] else "no", w["end_inventory"]))
        rows.append("  inventory check: %s" % w["inventory_check"])
        rows.append("  non-placing AC decisions: %s"
                    % w["non_placing_ac_decisions"])
        for o in w["orders"]:
            rows.append("  %s %-4s %s x %s  t=%s state=%s filled=%s "
                        "inv(U/D)=%s/%s  %s  [%s]" % (
                            o["created_utc"], o["side"], o["price"],
                            o["qty"], o["t_in_window_s"], o["state"],
                            o["filled_qty"], o["inv_up"], o["inv_down"],
                            o["label"], o["note"]))
        if not w["orders"]:
            rows.append("  (no orders placed)")
    return "\n".join(rows)


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("dumps", nargs="+")
    ap.add_argument("--arm-mode", default="ALTERNATE",
                    choices=("ALTERNATE", "ON", "OFF"))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    ws = reconstruct(read_lines(a.dumps), a.arm_mode)
    if a.json:
        print(json.dumps(ws, indent=1, sort_keys=True, default=str))
    else:
        print(render(ws))
    return 0


if __name__ == "__main__":
    sys.exit(main())
