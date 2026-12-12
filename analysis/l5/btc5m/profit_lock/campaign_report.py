#!/usr/bin/env python3
"""BTC5m profit A/B/C campaign report (OFFLINE, read-only).

Inputs (any mix; each file is either a Railway get-logs JSON export with a
`deploy` list, or plain text with one `TAG {json}` line per row):
  * lane logs:      L5_BTC5M_STEP, L5_BTC5M_CLOSE, L5_BTC5M_SETTLE_RECON[_UNVERIFIED]
  * publisher logs: L5_LIVE_SETTLED (venue settlement), and reward/rebate
                    CREDIT records (L5_REWARD_CREDITED / L5_REBATE_CREDITED with
                    "credited": true). Nothing else counts as a reward or rebate.

Ids are sanitized on read: client/venue order ids are replaced by a short
sha256 so the report can be committed. Nothing is fetched; nothing is armed.

Output: per-arm blocks (A/B/C, and the FCV x ABC cells), each item SEPARATE:
  settled trading P&L (venue), matched, residual; confirmed rewards / rebates
  (or "unconfirmed"); capital deployed (peak, mean, capital-time); C activation
  frequency; incremental protected profit (floor gain from C's fills);
  incremental settled P&L of accumulation fills; markouts at 5/30/60 s after
  accumulation fills.

Usage: python3 campaign_report.py [--json] FILE...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal as D
from typing import Any, Dict, Iterable, List, Optional, Tuple

LABELS = (
    "EXECUTION VALIDATION, NOT PROOF OF PROFITABILITY: the first 24 windows "
    "validate execution of the A/B/C package; they do not establish that any "
    "arm is profitable or that an accumulation rule works.",
    "SMALL SAMPLE: 8 windows per arm (4 per FCV x ABC cell). Per-window "
    "results are dominated by residual settlement noise; differences between "
    "arms of a few cents per window are not distinguishable from zero.",
    "Labels: settled = venue settlement (L5_LIVE_SETTLED, VENUE_SETTLEMENT_PX); "
    "markouts and floor gains are MODELLED from logged books/fills, not P&L.",
)
TAGS = ("L5_BTC5M_STEP", "L5_BTC5M_CLOSE", "L5_BTC5M_SETTLE_RECON",
        "L5_BTC5M_SETTLE_RECON_UNVERIFIED", "L5_LIVE_SETTLED",
        "L5_REWARD_CREDITED", "L5_REBATE_CREDITED")
ID_KEYS = ("client_order_id", "venue_order_id", "order_id", "id")
ACCUM_REASONS = ("ACCUMULATE", "PROFIT_ACCUM")
HORIZONS = (5, 30, 60)
ZERO = D("0")


def _h(v: Any) -> str:
    return "h:" + hashlib.sha256(str(v).encode()).hexdigest()[:12]


def sanitize(o: Any) -> Any:
    if isinstance(o, dict):
        return {k: (_h(v) if k in ID_KEYS and v not in (None, "") and
                    not str(v).startswith("h:") else sanitize(v))
                for k, v in o.items()}
    if isinstance(o, list):
        return [sanitize(x) for x in o]
    return o


def _d(v: Any) -> Optional[D]:
    try:
        x = D(str(v))
        return x if x.is_finite() else None
    except Exception:                                          # noqa: BLE001
        return None


def _t(v: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:                                          # noqa: BLE001
        return None


def iter_lines(paths: Iterable[str]) -> Iterable[Tuple[str, dict]]:
    for p in paths:
        with open(p, encoding="utf-8") as fh:
            raw = fh.read()
        msgs: List[str] = []
        try:
            doc = json.loads(raw)
            if isinstance(doc, dict) and isinstance(doc.get("deploy"), list):
                msgs = [e.get("message", "") for e in doc["deploy"]]
            elif isinstance(doc, list):
                msgs = [e.get("message", "") if isinstance(e, dict) else str(e)
                        for e in doc]
        except ValueError:
            msgs = raw.splitlines()
        for m in msgs:
            tag, _, body = m.strip().partition(" ")
            if tag not in TAGS:
                continue
            try:
                yield tag, sanitize(json.loads(body))
            except ValueError:
                continue


def slot(market: str) -> Optional[int]:
    m = re.search(r"-(\d{2})(\d{2})z$", market or "")
    if not m:
        return None
    return (int(m.group(1)) * 60 + int(m.group(2))) // 5


class Window:
    def __init__(self, market: str):
        self.market = market
        self.abc: Optional[str] = None
        self.fcv: Optional[str] = None
        self.steps: List[dict] = []
        self.reason_by_coid: Dict[str, str] = {}
        self.fills: List[dict] = []
        self.seen_fill: set = set()
        self.c_proposed = 0
        self.c_placed = 0
        self.settled: Optional[dict] = None
        self.rewards = ZERO
        self.rebates = ZERO
        self.credit_rows = 0


def load(paths: Iterable[str], prefix: Optional[str] = None) -> Dict[str, Window]:
    ws: Dict[str, Window] = {}

    def w(m: str) -> Window:
        return ws.setdefault(m, Window(m))
    for tag, j in iter_lines(paths):
        mk = j.get("market") or ""
        if not mk.startswith("cpc-btc-updown-5m-"):
            continue
        if tag == "L5_BTC5M_STEP":
            win = w(mk)
            a = j.get("profit_abc_arm") or {}
            if a.get("arm") and win.abc is None:
                win.abc = a["arm"]
            f = j.get("winwin_fcv_arm") or {}
            if f.get("arm") and win.fcv is None:
                win.fcv = f["arm"]
            led = ((j.get("accumulation_eval") or {}).get("ledger") or {})
            win.steps.append({"t": _t(j.get("utc")), "bid": _d(j.get("bid")),
                              "ask": _d(j.get("ask")),
                              "cap": (_d(led.get("filled_cost_usd")) or ZERO)
                              + (_d(led.get("resting_cost_usd")) or ZERO)})
            for p in j.get("placed") or []:
                if p.get("client_order_id"):
                    win.reason_by_coid[p["client_order_id"]] = str(p.get("reason"))
            pa = j.get("profit_accum")
            if isinstance(pa, dict):
                if pa.get("placed_kind") or pa.get("kept"):
                    win.c_proposed += 1
                if pa.get("placed") is True:
                    win.c_placed += 1
            for fl in j.get("fills") or []:
                key = (fl.get("client_order_id"), str(fl.get("qty")),
                       str(fl.get("price")), str(fl.get("cost")))
                if key in win.seen_fill:
                    continue
                win.seen_fill.add(key)
                win.fills.append(dict(fl, t=_t(j.get("utc"))))
        elif tag == "L5_LIVE_SETTLED":
            if j.get("resolution_source") == "VENUE_SETTLEMENT_PX":
                w(mk).settled = j
        elif tag in ("L5_REWARD_CREDITED", "L5_REBATE_CREDITED"):
            if j.get("credited") is True and _d(j.get("amount_usd")) is not None:
                win = w(mk)
                win.credit_rows += 1
                if tag == "L5_REWARD_CREDITED":
                    win.rewards += _d(j["amount_usd"])
                else:
                    win.rebates += _d(j["amount_usd"])
    if prefix:
        ws = {k: v for k, v in ws.items() if k.startswith(prefix)}
    for win in ws.values():
        if win.abc is None:
            s = slot(win.market)
            win.abc = "A" if s is None else "ABC"[s % 3]
    return ws


def _payoff(inv: Dict[str, Tuple[D, D]]) -> Dict[str, D]:
    cost = inv["UP"][1] + inv["DOWN"][1]
    return {"UP": inv["UP"][0] - cost, "DOWN": inv["DOWN"][0] - cost}


def _mid_side(steps: List[dict], t: datetime, side: str) -> Optional[D]:
    best = None
    for s in steps:
        if s["t"] is None or s["bid"] is None or s["ask"] is None:
            continue
        if s["t"] >= t:
            best = s
            break
    if best is None:
        return None
    mid = (best["bid"] + best["ask"]) / 2
    return mid if side == "UP" else D(1) - mid


def window_metrics(win: Window) -> Dict[str, Any]:
    out: Dict[str, Any] = {"market": win.market, "abc": win.abc, "fcv": win.fcv}
    st = win.settled
    out["settled"] = st is not None
    out["settled_pnl"] = _d(st.get("settlement_pnl")) if st else None
    out["matched_pnl"] = _d(st.get("matched_pnl")) if st else None
    out["residual_pnl"] = _d(st.get("residual_pnl")) if st else None
    up_wins = None
    if st and _d(st.get("yes_value")) is not None:
        up_wins = _d(st.get("yes_value")) >= D("0.5")
    out["rewards_usd"] = win.rewards if win.credit_rows else None
    out["rebates_usd"] = win.rebates if win.credit_rows else None
    caps = [s["cap"] for s in win.steps]
    out["capital_peak"] = max(caps) if caps else ZERO
    out["capital_mean"] = (sum(caps) / len(caps)) if caps else ZERO
    ct = ZERO
    ts = [s for s in win.steps if s["t"] is not None]
    for a, b in zip(ts, ts[1:]):
        ct += a["cap"] * D(str((b["t"] - a["t"]).total_seconds()))
    out["capital_time"] = ct
    out["c_active"] = win.c_placed > 0
    inv = {"UP": (ZERO, ZERO), "DOWN": (ZERO, ZERO)}
    floor_gain = ZERO
    acc_pnl = ZERO
    n_acc = 0
    marks = {h: [] for h in HORIZONS}
    for fl in sorted(win.fills, key=lambda f: (f["t"] or datetime.min)):
        side = fl.get("side")
        q, px = _d(fl.get("qty")), _d(fl.get("price"))
        if side not in inv or q is None or px is None:
            continue
        c = _d(fl.get("cost")) or q * px
        before = min(_payoff(inv).values())
        inv[side] = (inv[side][0] + q, inv[side][1] + c)
        after = min(_payoff(inv).values())
        reason = win.reason_by_coid.get(fl.get("client_order_id"), "")
        if reason == "PROFIT_ACCUM":
            floor_gain += after - before
        if reason.startswith(ACCUM_REASONS):
            n_acc += 1
            if up_wins is not None:
                won = (side == "UP") == up_wins
                acc_pnl += (q if won else ZERO) - c
            if fl["t"] is not None:
                for h in HORIZONS:
                    m = _mid_side(win.steps, fl["t"] + timedelta(seconds=h), side)
                    if m is not None:
                        marks[h].append((m - px) * q)
    out["c_floor_gain"] = floor_gain
    out["accum_fills"] = n_acc
    out["accum_settled_pnl"] = acc_pnl if up_wins is not None else None
    for h in HORIZONS:
        out["markout_%ds" % h] = sum(marks[h]) if marks[h] else None
        out["markout_%ds_n" % h] = len(marks[h])
    return out


def _sum(rows, k):
    v = [r[k] for r in rows if r.get(k) is not None]
    return (sum(v), len(v)) if v else (None, 0)


def aggregate(rows: List[dict]) -> Dict[str, Any]:
    n = len(rows)
    agg: Dict[str, Any] = {"windows": n,
                           "settled_windows": sum(1 for r in rows if r["settled"])}
    for k in ("settled_pnl", "matched_pnl", "residual_pnl", "c_floor_gain",
              "accum_settled_pnl", "capital_time",
              "markout_5s", "markout_30s", "markout_60s"):
        agg[k] = _sum(rows, k)[0]
    rw, nr = _sum(rows, "rewards_usd")
    rb, _ = _sum(rows, "rebates_usd")
    agg["rewards"] = rw if nr else "unconfirmed"
    agg["rebates"] = rb if nr else "unconfirmed"
    agg["capital_peak"] = max((r["capital_peak"] for r in rows), default=ZERO)
    agg["capital_mean"] = (sum(r["capital_mean"] for r in rows) / n) if n else ZERO
    agg["accum_fills"] = sum(r["accum_fills"] for r in rows)
    agg["c_activation"] = "%d/%d" % (sum(1 for r in rows if r["c_active"]), n)
    if agg["settled_windows"]:
        agg["settled_pnl_per_window"] = agg["settled_pnl"] / agg["settled_windows"]
    return agg


def report(ws: Dict[str, Window]) -> Dict[str, Any]:
    rows = [window_metrics(w) for _, w in sorted(ws.items())]
    by: Dict[str, List[dict]] = defaultdict(list)
    cells: Dict[str, List[dict]] = defaultdict(list)
    for r in rows:
        by[r["abc"]].append(r)
        cells["%s/FCV-%s" % (r["abc"], r["fcv"])].append(r)
    return {"labels": list(LABELS), "arms": {a: aggregate(by[a]) for a in "ABC"},
            "cells": {k: aggregate(v) for k, v in sorted(cells.items())},
            "windows": rows}


def _fmt(v: Any) -> str:
    if isinstance(v, D):
        return "%+.4f" % v
    return "n/a" if v is None else str(v)


def render(rep: Dict[str, Any]) -> str:
    out = ["# BTC5m profit A/B/C campaign report", ""]
    out += ["> " + l for l in rep["labels"]] + [""]
    keys = ("windows", "settled_windows", "settled_pnl", "settled_pnl_per_window",
            "matched_pnl", "residual_pnl", "rewards", "rebates", "capital_peak",
            "capital_mean", "capital_time", "c_activation", "c_floor_gain",
            "accum_fills", "accum_settled_pnl", "markout_5s", "markout_30s",
            "markout_60s")
    out.append("| item | " + " | ".join("arm " + a for a in "ABC") + " |")
    out.append("|---|" + "---|" * 3)
    for k in keys:
        out.append("| %s | %s |" % (k, " | ".join(_fmt(rep["arms"][a].get(k))
                                               for a in "ABC")))
    out += ["", "## FCV x ABC cells (stratified)", "",
            "| cell | windows | settled | settled_pnl | matched | residual |",
            "|---|---|---|---|---|---|"]
    for k, a in rep["cells"].items():
        out.append("| %s | %d | %d | %s | %s | %s |" % (
            k, a["windows"], a["settled_windows"], _fmt(a["settled_pnl"]),
            _fmt(a["matched_pnl"]), _fmt(a["residual_pnl"])))
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rep = report(load(a.files))
    if a.json:
        print(json.dumps(rep, default=str, indent=1))
    else:
        sys.stdout.write(render(rep))
    return 0


if __name__ == "__main__":
    sys.exit(main())
