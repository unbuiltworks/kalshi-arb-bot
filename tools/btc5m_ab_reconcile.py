#!/usr/bin/env python3
"""Post-campaign A/B reconciliation for BTC5m alternating campaigns. OFFLINE, READ-ONLY.

Input: saved Railway log dumps (JSON). Accepted shapes, per file:
  * a list of {"timestamp", "message"} records;
  * a Railway get-logs wrapper {"deploy": [...]} / {"logs": [...]} / {"build": [...]};
  * plain text, one log line per row (no timestamp needed).
Only L5_BTC5M_SESSION_REPORT, L5_BTC5M_MIDWINDOW_SETTLEMENT and L5_BTC5M_STEP lines
are used. Duplicate lines across overlapping dumps are de-duplicated.

Output: per scheduled window and per arm (A / B) settled tables -- pair profit,
residual P&L, fees, adaptive-completion actions and their fill outcomes,
cheap-side (<= 0.12) imbalance-extending accumulation and its settled outcome,
net per scheduled window (no-trade windows count as 0), exposure and tail loss.

Arm assignment (what the lane actually ran, in this order):
  1. `adaptive_completion_arm.arm` logged on STEP / SESSION_REPORT lines;
  2. --arm-rule slug (default): odd 5-minute index since 00:00Z -> B, even -> A,
     i.e. the rule in src/l5_btc5m_execution.adaptive_completion_arm;
     --arm-rule accumulation: accumulation_arm.index even -> A, odd -> B.
  The source used per window is printed; disagreements between the logged arm and
  the rule are counted, never silently resolved.

Labels: SETTLED only where a venue settlement P&L (MIDWINDOW_SETTLEMENT or
report settled_net_usd) is present; otherwise the window is UNSETTLED and is
excluded from settled totals (listed, never imputed). Settlement-arithmetic
values from confirmed fills are shown next to the venue value as a check.
No order ids are ever written: they are used in memory only for joins.

Usage:
  python3 tools/btc5m_ab_reconcile.py DUMP.json [...] \
      [--start 2026-12-11T02:45Z --windows 24] [--arm-rule slug|accumulation] \
      [--json OUT.json] [--markdown OUT.md]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D, InvalidOperation
from typing import Any, Dict, Iterable, List, Optional, Tuple

TAGS = ("L5_BTC5M_SESSION_REPORT", "L5_BTC5M_MIDWINDOW_SETTLEMENT", "L5_BTC5M_STEP")
CHEAP_PX = D("0.12")
ZERO = D("0")
SLUG_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})z$")
#: anything that looks like a venue order id or an internal client id
ID_RE = re.compile(r"\b(?:E[0-9A-Z]{11}|b5m-[0-9a-f]{8,})\b")


# ---------------------------------------------------------------- loading
def _records(obj: Any) -> Iterable[Tuple[str, str]]:
    if isinstance(obj, dict):
        for k in ("deploy", "logs", "build", "http", "records"):
            if isinstance(obj.get(k), list):
                yield from _records(obj[k])
        return
    if isinstance(obj, list):
        for r in obj:
            if isinstance(r, dict) and isinstance(r.get("message"), str):
                yield str(r.get("timestamp") or ""), r["message"]
            elif isinstance(r, str):
                yield "", r


def load_lines(paths: List[str]) -> Dict[str, List[Tuple[str, dict]]]:
    out: Dict[str, List[Tuple[str, dict]]] = defaultdict(list)
    seen = set()
    for p in paths:
        raw = open(p, encoding="utf-8").read()
        try:
            recs = list(_records(json.loads(raw)))
        except json.JSONDecodeError:
            recs = [("", ln) for ln in raw.splitlines()]
        for ts, msg in recs:
            msg = msg.strip()
            tag = msg.split(" ", 1)[0]
            if tag not in TAGS or " " not in msg:
                continue
            h = hashlib.sha256(msg.encode()).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            try:
                body = json.loads(msg.split(" ", 1)[1])
            except json.JSONDecodeError:
                continue
            if isinstance(body, dict):
                out[tag].append((ts or str(body.get("utc") or ""), body))
    for v in out.values():
        v.sort(key=lambda x: x[0])
    return out


# ---------------------------------------------------------------- helpers
def d(x: Any) -> Optional[D]:
    if x is None:
        return None
    try:
        v = D(str(x))
    except (InvalidOperation, ValueError):
        return None
    return v if v.is_finite() else None


def slug_start(market: str) -> Optional[datetime]:
    m = SLUG_RE.search(market or "")
    if not m:
        return None
    y, mo, dd, hh, mi = map(int, m.groups())
    return datetime(y, mo, dd, hh, mi, tzinfo=timezone.utc)


def slug_index(market: str) -> Optional[int]:
    s = slug_start(market)
    return None if s is None else (s.hour * 60 + s.minute) // 5


def slug_for(t: datetime, template: str) -> str:
    base = template.rsplit("-", 4)[0] if SLUG_RE.search(template) else "cpc-btc-updown-5m"
    return "%s-%s" % (base, t.strftime("%Y-%m-%d-%H%Mz"))


def ts_s(s: str) -> Optional[float]:
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    if "." in s:
        a, b = s.split(".", 1)
        fr = "".join(c for c in b if c.isdigit())
        s = a + "." + fr[:6] + b[len(fr):]
    try:
        return datetime.fromisoformat(s).timestamp()
    except ValueError:
        return None


def q4(x: Optional[D]) -> Optional[str]:
    return None if x is None else str(x.quantize(D("0.0001")))


# ---------------------------------------------------------------- per window
def own_px(o: dict) -> Optional[D]:
    v = o.get("venue") if isinstance(o.get("venue"), dict) else {}
    ap = d(v.get("avgPx"))
    if ap is not None and ap > 0:
        return ap if o.get("side") == "UP" else D(1) - ap
    return d(o.get("price"))


def window_fills(rep: dict) -> List[dict]:
    t0 = slug_start(rep.get("market", ""))
    fills = []
    for o in rep.get("orders") or []:
        q = d(o.get("filled_qty")) or ZERO
        if q <= 0:
            continue
        v = o.get("venue") if isinstance(o.get("venue"), dict) else {}
        t = ts_s(v.get("lastTransactTime") or "")
        fills.append({"side": o.get("side"), "qty": q, "px": own_px(o),
                      "fee": d(o.get("venue_fees")) or ZERO,
                      "t": None if t is None or t0 is None else t - t0.timestamp(),
                      "_id": o.get("venue_order_id")})
    fills.sort(key=lambda f: (f["t"] is None, f["t"] or 0))
    return fills


def infer_winner(rep: dict, settled: Optional[D], fills: List[dict]) -> Tuple[Optional[str], str]:
    sr = rep.get("settle_recon") or {}
    if sr.get("outcome_venue") in ("UP", "DOWN"):
        return sr["outcome_venue"], "VENUE"
    cost = sum((f["qty"] * f["px"] + f["fee"] for f in fills), ZERO)
    up = sum((f["qty"] for f in fills if f["side"] == "UP"), ZERO)
    dn = sum((f["qty"] for f in fills if f["side"] == "DOWN"), ZERO)
    if settled is not None and fills and up != dn:
        pu, pd = up - cost, dn - cost
        if abs(settled - pu) < abs(settled - pd) and abs(settled - pu) <= D("0.005"):
            return "UP", "SETTLED_PNL_MATCH"
        if abs(settled - pd) < abs(settled - pu) and abs(settled - pd) <= D("0.005"):
            return "DOWN", "SETTLED_PNL_MATCH"
    if sr.get("outcome_own") in ("UP", "DOWN"):
        return sr["outcome_own"], "OWN_ORACLE_UNVERIFIED"
    return None, "UNKNOWN"


def decompose(fills: List[dict], winner: Optional[str]) -> Dict[str, Any]:
    up = [f for f in fills if f["side"] == "UP"]
    dn = [f for f in fills if f["side"] == "DOWN"]
    qu = sum((f["qty"] for f in up), ZERO)
    qd = sum((f["qty"] for f in dn), ZERO)
    cu = sum((f["qty"] * f["px"] for f in up), ZERO)
    cd = sum((f["qty"] * f["px"] for f in dn), ZERO)
    fees = sum((f["fee"] for f in fills), ZERO)
    m = min(qu, qd)
    au = cu / qu if qu else ZERO
    ad = cd / qd if qd else ZERO
    pair = m * (D(1) - au - ad)           # matched qty at average cost basis
    out = {"up_qty": qu, "down_qty": qd, "cost": cu + cd, "fees": fees,
           "matched": m, "unmatched": abs(qu - qd), "pair_profit": pair,
           "payoff_if_up": qu - cu - cd - fees, "payoff_if_down": qd - cu - cd - fees}
    out["worst_case"] = min(out["payoff_if_up"], out["payoff_if_down"]) if fills else ZERO
    if winner in ("UP", "DOWN"):
        tot = out["payoff_if_up"] if winner == "UP" else out["payoff_if_down"]
        out["arith_net"] = tot
        out["residual"] = tot - pair + fees  # residual before fees; fees shown apart
    else:
        out["arith_net"] = out["residual"] = None
    # peak filled exposure through the window (cost of inventory held)
    run, peak = ZERO, ZERO
    for f in fills:
        run += f["qty"] * f["px"]
        peak = max(peak, run)
    out["peak_cost"] = peak
    return out


def cheap_extends(fills: List[dict], winner: Optional[str]) -> Dict[str, Any]:
    held = {"UP": ZERO, "DOWN": ZERO}
    n = won = 0
    ct = val = ZERO
    for f in fills:
        oth = "DOWN" if f["side"] == "UP" else "UP"
        ext = held[f["side"]] >= held[oth]
        if ext and f["px"] is not None and f["px"] <= CHEAP_PX:
            n += 1
            ct += f["qty"]
            w = winner == f["side"]
            won += int(w)
            if winner in ("UP", "DOWN"):
                val += f["qty"] * ((D(1) if w else ZERO) - f["px"]) - f["fee"]
        held[f["side"]] += f["qty"]
    return {"n": n, "won": won, "ct": ct, "settled_value": val if winner else None}


def ac_from_steps(steps: List[dict], fills_by_id: Dict[str, dict]) -> Dict[str, Any]:
    acts: Counter = Counter()
    whys: Counter = Counter()
    placed_ids: List[str] = []
    for s in steps:
        tr = s.get("adaptive_completion")
        if not isinstance(tr, dict) or not tr.get("on"):
            continue
        acts[str(tr.get("action"))] += 1
        whys[str(tr.get("why"))] += 1
        if tr.get("action") == "REPRICE":
            for p in s.get("placed") or []:
                if isinstance(p, list) and len(p) >= 4 and \
                        d(p[1]) == d(tr.get("price")) and d(p[2]) == d(tr.get("qty")):
                    placed_ids.append(p[3])
    filled = [fills_by_id[i] for i in placed_ids if i in fills_by_id]
    return {"steps_on": sum(acts.values()), "actions": dict(acts), "whys": dict(whys),
            "reprice_orders": len(placed_ids), "reprice_filled": len(filled),
            "reprice_filled_qty": sum((f["qty"] for f in filled), ZERO),
            "_filled": filled}


# ---------------------------------------------------------------- main build
def build(lines: Dict[str, List[Tuple[str, dict]]], *, start: Optional[datetime] = None,
          windows: Optional[int] = None, arm_rule: str = "slug") -> Dict[str, Any]:
    reports: Dict[str, dict] = {}
    for _, r in lines.get("L5_BTC5M_SESSION_REPORT", []):
        if r.get("market"):
            reports[r["market"]] = r          # sorted by time: last wins
    settled: Dict[str, D] = {}
    for _, r in lines.get("L5_BTC5M_MIDWINDOW_SETTLEMENT", []):
        for s in (r.get("settlement") or {}).get("settled") or []:
            v = d(s.get("settlement_pnl"))
            if s.get("market") and v is not None:
                settled[s["market"]] = v
    steps: Dict[str, List[dict]] = defaultdict(list)
    for _, r in lines.get("L5_BTC5M_STEP", []):
        if r.get("market"):
            steps[r["market"]].append(r)
    markets = set(reports) | set(steps) | set(settled)
    if start is not None and windows:
        tmpl = next(iter(sorted(markets)), "cpc-btc-updown-5m-2000-01-01-0000z")
        sched = [slug_for(start + timedelta(minutes=5 * i), tmpl) for i in range(windows)]
    else:
        sched = sorted((m for m in markets if slug_start(m)), key=slug_start)
    rows = []
    for i, m in enumerate(sched):
        rep = reports.get(m) or {}
        st = steps.get(m, [])
        logged = Counter()
        acc_idx = None
        for s in st + ([rep] if rep else []):
            a = s.get("adaptive_completion_arm")
            if isinstance(a, dict) and a.get("arm") in ("A", "B"):
                logged[a["arm"]] += 1
            ac = s.get("accumulation_arm")
            if isinstance(ac, dict) and isinstance(ac.get("index"), int):
                acc_idx = ac["index"]
        if arm_rule == "accumulation":
            idx = acc_idx if acc_idx is not None else (i if start else None)
            rule_arm = None if idx is None else ("B" if idx % 2 else "A")
        else:
            si = slug_index(m)
            rule_arm = None if si is None else ("B" if si % 2 else "A")
        if logged:
            arm, src = logged.most_common(1)[0][0], "LOGGED"
        else:
            arm, src = rule_arm, "RULE_%s" % arm_rule.upper()
        fills = window_fills(rep) if rep else []
        sv = settled.get(m)
        if sv is None and d(rep.get("settled_net_usd")) is not None:
            sv = d(rep.get("settled_net_usd"))
        if sv is None and not fills and rep:
            sv = ZERO
        if not rep and not st:
            status = "NO_LOGS"
        elif not rep and any(x.get("fills") for x in st):
            status = "NO_REPORT"          # fills seen on STEPs, no report: never imputed
            sv = None
        elif not fills:
            status = "NO_TRADE"
            sv = ZERO
        else:
            status = "SETTLED" if sv is not None else "UNSETTLED"
        winner, wsrc = infer_winner(rep, sv, fills) if fills else (None, "-")
        dec = decompose(fills, winner)
        ac = ac_from_steps(st, {f["_id"]: f for f in fills if f.get("_id")})
        exp_hist = [d(s.get("hybrid_exec", {}).get("exposure_usd")) if isinstance(
            s.get("hybrid_exec"), dict) else None for s in st]
        rows.append({
            "window": m[-5:], "market": m, "arm": arm, "arm_source": src,
            "arm_rule": rule_arm, "arm_disagrees": bool(logged) and rule_arm is not None
            and logged.most_common(1)[0][0] != rule_arm, "accumulation_index": acc_idx,
            "status": status, "winner": winner, "winner_source": wsrc,
            "settled_net": sv, "fills": len(fills), **dec,
            "cheap": cheap_extends(fills, winner), "ac": ac,
            "steps": len(st),
            "max_logged_exposure": max([x for x in exp_hist if x is not None], default=None),
        })
    return {"rows": rows, "arms": summarize(rows)}


def summarize(rows: List[dict]) -> Dict[str, Any]:
    out = {}
    for arm in ("A", "B", None):
        rs = [r for r in rows if r["arm"] == arm]
        if not rs:
            continue
        st = [r for r in rs if r["status"] in ("SETTLED", "NO_TRADE")]
        nets = [r["settled_net"] for r in st]
        traded = [r for r in st if r["fills"]]
        ac_fills = sum(r["ac"]["reprice_filled"] for r in rs)
        acts: Counter = Counter()
        for r in rs:
            acts.update(r["ac"]["actions"])
        out[arm or "UNASSIGNED"] = {
            "scheduled": len(rs), "settled_or_no_trade": len(st),
            "traded": len(traded),
            "unsettled": [r["window"] for r in rs if r["status"] in ("UNSETTLED", "NO_REPORT")],
            "no_logs": [r["window"] for r in rs if r["status"] == "NO_LOGS"],
            "settled_net": sum(nets, ZERO),
            "net_per_scheduled_window": (sum(nets, ZERO) / len(st)) if st else None,
            "pair_profit": sum((r["pair_profit"] for r in traded), ZERO),
            "residual": sum((r["residual"] or ZERO for r in traded), ZERO),
            "fees": sum((r["fees"] for r in traded), ZERO),
            "arith_minus_venue": sum(((r["arith_net"] or ZERO) - r["settled_net"]
                                      for r in traded if r["arith_net"] is not None), ZERO),
            "positive_windows": sum(1 for n in nets if n > 0),
            "negative_windows": sum(1 for n in nets if n < 0),
            "worst_window": min(nets, default=None),
            "best_window": max(nets, default=None),
            "worst_case_floor_min": min((r["worst_case"] for r in traded), default=None),
            "peak_cost_max": max((r["peak_cost"] for r in traded), default=None),
            "cheap_extend_fills": sum(r["cheap"]["n"] for r in traded),
            "cheap_extend_won": sum(r["cheap"]["won"] for r in traded),
            "cheap_extend_ct": sum((r["cheap"]["ct"] for r in traded), ZERO),
            "cheap_extend_settled_value": sum((r["cheap"]["settled_value"] or ZERO
                                               for r in traded), ZERO),
            "ac_actions": dict(acts),
            "ac_reprice_orders": sum(r["ac"]["reprice_orders"] for r in rs),
            "ac_reprice_filled": ac_fills,
            "ac_reprice_filled_qty": sum((r["ac"]["reprice_filled_qty"] for r in rs), ZERO),
            "arm_disagreements": sum(1 for r in rs if r["arm_disagrees"]),
        }
    return out


# ---------------------------------------------------------------- output
def _j(x: Any) -> Any:
    if isinstance(x, D):
        return q4(x)
    if isinstance(x, dict):
        return {k: _j(v) for k, v in x.items() if not str(k).startswith("_")}
    if isinstance(x, list):
        return [_j(v) for v in x]
    return x


def to_json(res: Dict[str, Any]) -> str:
    s = json.dumps(_j(res), indent=1, sort_keys=True)
    assert not ID_RE.search(s), "order id leaked into output"
    return s


def f4(x: Any) -> str:
    return "-" if x is None else ("%+.4f" % float(x))


def to_markdown(res: Dict[str, Any]) -> str:
    L = ["## BTC5m A/B reconciliation (offline; settled = venue settlement P&L)", "",
         "| window | arm | src | status | winner | fills | up/down qty | pair | residual | fees "
         "| settled net | arith-venue | floor | peak cost | cheap ext (n/won, value) | AC actions | AC fills |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["rows"]:
        acts = ",".join("%s:%d" % kv for kv in sorted(r["ac"]["actions"].items())) or "-"
        diff = None if r["arith_net"] is None or r["settled_net"] is None \
            else r["arith_net"] - r["settled_net"]
        L.append("| %s | %s | %s | %s | %s | %d | %s/%s | %s | %s | %s | %s | %s | %s | %s | %d/%d, %s | %s | %d/%d |" % (
            r["window"], r["arm"] or "?", r["arm_source"], r["status"],
            "%s(%s)" % (r["winner"], r["winner_source"]) if r["winner"] else "-",
            r["fills"], r["up_qty"], r["down_qty"], f4(r["pair_profit"]),
            f4(r["residual"]), f4(r["fees"]), f4(r["settled_net"]), f4(diff),
            f4(r["worst_case"]), f4(r["peak_cost"]), r["cheap"]["n"], r["cheap"]["won"],
            f4(r["cheap"]["settled_value"]), acts,
            r["ac"]["reprice_filled"], r["ac"]["reprice_orders"]))
    L += ["", "| arm | scheduled | settled+no-trade | traded | settled net | net/sched window "
          "| pair | residual | fees | +/- windows | worst window | min floor | max peak cost "
          "| cheap ext n/won (value) | AC reprice filled/orders | unsettled | arm disagreements |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for a, s in res["arms"].items():
        L.append("| %s | %d | %d | %d | %s | %s | %s | %s | %s | %d/%d | %s | %s | %s | %d/%d (%s) | %d/%d | %s | %d |" % (
            a, s["scheduled"], s["settled_or_no_trade"], s["traded"], f4(s["settled_net"]),
            f4(s["net_per_scheduled_window"]), f4(s["pair_profit"]), f4(s["residual"]),
            f4(s["fees"]), s["positive_windows"], s["negative_windows"], f4(s["worst_window"]),
            f4(s["worst_case_floor_min"]), f4(s["peak_cost_max"]), s["cheap_extend_fills"],
            s["cheap_extend_won"], f4(s["cheap_extend_settled_value"]),
            s["ac_reprice_filled"], s["ac_reprice_orders"],
            ",".join(s["unsettled"] + s["no_logs"]) or "-", s["arm_disagreements"]))
    L += ["", "Labels: pair = matched qty x (1 - avg UP cost - avg DOWN cost); residual = "
          "settlement-arithmetic net before fees minus pair; settled net = venue settlement P&L "
          "(REALIZED once credited); no-trade windows count 0; UNSETTLED windows are excluded "
          "from totals. Rewards/rebates are not included (none source-accounted). "
          "Winner source OWN_ORACLE_UNVERIFIED is not venue-verified."]
    out = "\n".join(L) + "\n"
    assert not ID_RE.search(out), "order id leaked into output"
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("dumps", nargs="+")
    ap.add_argument("--start", help="first scheduled window start, e.g. 2026-12-11T02:45Z")
    ap.add_argument("--windows", type=int)
    ap.add_argument("--arm-rule", choices=("slug", "accumulation"), default="slug")
    ap.add_argument("--json")
    ap.add_argument("--markdown")
    a = ap.parse_args(argv)
    start = None
    if a.start:
        start = datetime.fromisoformat(a.start.replace("Z", "+00:00"))
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
    res = build(load_lines(a.dumps), start=start, windows=a.windows, arm_rule=a.arm_rule)
    md = to_markdown(res)
    if a.markdown:
        open(a.markdown, "w").write(md)
    if a.json:
        open(a.json, "w").write(to_json(res))
    sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
