#!/usr/bin/env python3
"""Read-only BTC5m campaign metrics from Railway log exports.

Input: JSON-lines of Railway log entries ({"timestamp", "message"}), holding the
BTC5m lane's L5_BTC5M_* lines and, for cash evidence, the account service's
L5_LIVE_CASH / L5_LIVE_SETTLED lines.

Per window it reports:
  boundary latency (window open -> L5_BTC5M_START), time to first working order
  (venue insertTime of the first resting order), time lost to execution
  blockers (L5_BTC5M_BLOCKED spans by reason; post-only rejects; book-unusable
  steps), active quoting time (union of venue order lifetimes), capital used,
  inventory, win/win completion, matched-pair profit, residual P&L, venue fees
  and settled net.
Per campaign it adds cash-balance evidence: available cash before the first
window and after the last settlement, compared with the settled sum.

Labels: settled = venue settlement arithmetic on venue-confirmed fills minus
venue commission. REALIZED only where the cash delta confirms the credit.
Rewards/rebates are reported only if a log line evidences them; never assumed.

Usage:
  l5_btc5m_campaign_metrics.py LOGS.jsonl --start 15:05 --end 17:00 \
      [--date 2026-12-04] [--json out.json] [--md out.md]
  l5_btc5m_campaign_metrics.py --compare base.json new.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from typing import Any, Dict, List, Optional, Tuple

WINDOW_S = 300.0
MARKET_RE = re.compile(r"cpc-btc-updown-5m-(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})z$")


def _ts(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    s = s.replace("Z", "+00:00")
    m = re.match(r"(.*\.\d{6})\d*(\+00:00)$", s)
    if m:
        s = m.group(1) + m.group(2)
    return datetime.fromisoformat(s)


def _parse(line: str) -> Optional[Tuple[str, str, Dict[str, Any]]]:
    try:
        row = json.loads(line)
    except ValueError:
        return None
    msg = row.get("message", "")
    i = msg.find("{")
    if i < 0:
        return None
    try:
        body = json.loads(msg[i:])
    except ValueError:
        return None
    return msg[:i].strip(), row.get("timestamp", ""), body


def window_start(market: str) -> Optional[datetime]:
    m = MARKET_RE.search(market or "")
    if not m:
        return None
    return datetime.fromisoformat(f"{m.group(1)}T{m.group(2)}:{m.group(3)}:00+00:00")


def _union(intervals: List[Tuple[float, float]]) -> float:
    total, cur = 0.0, None
    for a, b in sorted(intervals):
        if b <= a:
            continue
        if cur is None or a > cur[1]:
            if cur:
                total += cur[1] - cur[0]
            cur = [a, b]
        else:
            cur[1] = max(cur[1], b)
    if cur:
        total += cur[1] - cur[0]
    return total


def load(path: str, date: str, start: str, end: str) -> Dict[str, Any]:
    t0 = datetime.fromisoformat(f"{date}T{start}:00+00:00")
    t1 = datetime.fromisoformat(f"{date}T{end}:00+00:00")
    reports: Dict[str, Dict[str, Any]] = {}
    starts: Dict[str, Dict[str, Any]] = {}
    events: Dict[str, List[Tuple[datetime, str, Dict[str, Any]]]] = {}
    venue_pnl: Dict[str, D] = {}
    resolution: Dict[str, D] = {}
    cash: List[Tuple[datetime, D]] = []
    incentives: List[Tuple[str, str]] = []
    with open(path) as fh:
        for line in fh:
            p = _parse(line)
            if not p:
                continue
            label, ts, b = p
            if re.search(r"REBATE|REWARD", label):
                incentives.append((ts, label))
            if label == "L5_LIVE_CASH" and b.get("read_ok") and b.get("available_cash_usd"):
                cash.append((_ts(ts), D(b["available_cash_usd"])))
                continue
            if label == "L5_LIVE_SETTLED" and b.get("yes_value") is not None:
                resolution[b["market"]] = D(b["yes_value"])
                continue
            if label == "L5_BTC5M_MIDWINDOW_SETTLEMENT":
                for s in (b.get("settlement") or {}).get("settled") or []:
                    if s.get("settlement_pnl") is not None:
                        venue_pnl[s["market"]] = D(s["settlement_pnl"])
                continue
            mkt = b.get("market")
            ws = window_start(mkt) if mkt else None
            if ws is None or not (t0 <= ws <= t1):
                continue
            if label == "L5_BTC5M_SESSION_REPORT":
                prev = reports.get(mkt)
                if prev is None or (b.get("utc") or "") >= (prev.get("utc") or ""):
                    reports[mkt] = b
            elif label == "L5_BTC5M_START":
                starts.setdefault(mkt, b)
            elif label in ("L5_BTC5M_STEP", "L5_BTC5M_BLOCKED", "L5_BTC5M_CLOSE"):
                u = _ts(b.get("utc")) or _ts(ts)
                events.setdefault(mkt, []).append((u, label, b))
    return dict(t0=t0, t1=t1, reports=reports, starts=starts, events=events,
                venue_pnl=venue_pnl, resolution=resolution, cash=sorted(cash),
                incentives=incentives)


def window_metrics(mkt: str, L: Dict[str, Any]) -> Dict[str, Any]:
    ws = window_start(mkt)
    we = ws + timedelta(seconds=WINDOW_S)
    rep = L["reports"].get(mkt) or {}
    st = L["starts"].get(mkt) or {}
    evs = sorted(L["events"].get(mkt, []), key=lambda e: e[0])
    out: Dict[str, Any] = {"window": mkt[-5:], "market": mkt}

    su = _ts(st.get("utc"))
    out["boundary_latency_s"] = round((su - ws).total_seconds(), 2) if su else None

    orders = rep.get("orders") or []
    inserts, spans = [], []
    rejected = maker_fills = taker_fills = 0
    for o in orders:
        v = o.get("venue") or {}
        ins, last = _ts(v.get("insertTime")), _ts(v.get("lastTransactTime"))
        if o.get("venue_state") == "ORDER_STATE_REJECTED":
            rejected += 1
            continue
        if ins:
            inserts.append(ins)
            end = last if o.get("state") in ("FILLED", "CANCELLED") and last else we
            spans.append(((ins - ws).total_seconds(), min((end - ws).total_seconds(), WINDOW_S)))
        if D(o.get("filled_qty") or "0") > 0:
            quick = ins and last and (last - ins).total_seconds() <= 1.0
            if not o.get("sent_post_only") and quick:
                taker_fills += 1
            else:
                maker_fills += 1
    first = min(inserts) if inserts else None
    out["first_working_order_s"] = round((first - ws).total_seconds(), 2) if first else None
    out["active_quoting_s"] = round(_union(spans), 1)
    out["post_only_rejects"] = rejected
    out["maker_fills"] = maker_fills
    out["taker_fills"] = taker_fills
    out["submitted"] = rep.get("submitted")
    out["cancelled"] = rep.get("cancelled")

    # Blocker time: from each BLOCKED line until the next STEP/CLOSE (or window end).
    blocked: Dict[str, float] = {}
    book_unusable = 0
    for i, (u, label, b) in enumerate(evs):
        if label == "L5_BTC5M_STEP" and b.get("book_reason"):
            book_unusable += 1
        if label != "L5_BTC5M_BLOCKED":
            continue
        nxt = next((e[0] for e in evs[i + 1:] if e[1] != "L5_BTC5M_BLOCKED"), None)
        nb = evs[i + 1][0] if i + 1 < len(evs) else None
        stop = min([x for x in (nxt, nb, we) if x is not None])
        dur = max(0.0, min((stop - u).total_seconds(), 60.0))
        key = (b.get("reason") or "UNKNOWN") + ("/" + b["risk"]["why"].split(":")[0]
                                                 if (b.get("risk") or {}).get("why") else "")
        blocked[key] = blocked.get(key, 0.0) + dur
    out["blocked_s"] = {k: round(v, 1) for k, v in blocked.items()}
    out["blocked_total_s"] = round(sum(blocked.values()), 1)
    out["book_unusable_steps"] = book_unusable

    strat = (rep.get("by_strategy") or {}).get("STRADDLE") or {}
    up_q, dn_q = D(strat.get("up_qty") or "0"), D(strat.get("down_qty") or "0")
    ours = (rep.get("reconcile_after_settlement") or rep.get("reconcile") or {}).get("ours") or {}
    up_c = D((ours.get("UP") or {}).get("cost") or "0")
    dn_c = D((ours.get("DOWN") or {}).get("cost") or "0")
    if not up_q and not dn_q:
        up_q = D((ours.get("UP") or {}).get("qty") or "0")
        dn_q = D((ours.get("DOWN") or {}).get("qty") or "0")
    fees = sum((D(x) for x in ((rep.get("venue_fees") or {}).get("per_order") or {}).values()), D(0))
    cost = up_c + dn_c
    out.update(up_qty=str(up_q), down_qty=str(dn_q), up_cost=str(up_c), down_cost=str(dn_c),
               capital_usd=str(cost), venue_fees_usd=str(fees))
    out["payoff_if_up"] = str(up_q - cost - fees)
    out["payoff_if_down"] = str(dn_q - cost - fees)
    out["win_win"] = bool(up_q - cost - fees > 0 and dn_q - cost - fees > 0)
    m = min(up_q, dn_q)
    avg_u = up_c / up_q if up_q else D(0)
    avg_d = dn_c / dn_q if dn_q else D(0)
    matched = m * (1 - avg_u - avg_d) if m else D(0)
    out["matched_qty"] = str(m)
    out["matched_profit_usd"] = str(round(matched, 6))

    yes = L["resolution"].get(mkt)
    arith = None
    if yes is not None:
        arith = (up_q if yes == 1 else dn_q) - cost - fees
    vp = L["venue_pnl"].get(mkt)
    settled = vp if vp is not None else arith
    out["winner"] = None if yes is None else ("UP" if yes == 1 else "DOWN")
    out["settled_net_usd"] = None if settled is None else str(round(settled, 6))
    out["settled_source"] = ("VENUE_SETTLEMENT_PNL" if vp is not None
                             else "VENUE_RESOLUTION_ARITHMETIC" if arith is not None else "UNSETTLED")
    out["arith_check"] = None if (vp is None or arith is None) else str(round(vp - arith, 6))
    out["residual_pnl_usd"] = (None if settled is None
                               else str(round(settled + fees - matched, 6)))
    return out


def campaign(L: Dict[str, Any], cap_window: D) -> Dict[str, Any]:
    mkts = sorted(L["reports"])
    rows = [window_metrics(m, L) for m in mkts]
    def s(key):
        return sum((D(r[key]) for r in rows if r.get(key) is not None), D(0))
    def avg(key):
        xs = [r[key] for r in rows if r.get(key) is not None]
        return round(sum(xs) / len(xs), 2) if xs else None
    settled = s("settled_net_usd")
    # Cash evidence: last read before the first window opened; first read after the
    # last settlement that stays unchanged thereafter (the balance is then quiet).
    cash = L["cash"]
    before = [c for c in cash if c[0] <= L["t0"]]
    last_settle_after = L["t1"] + timedelta(seconds=WINDOW_S + 30)
    after = [c for c in cash if c[0] >= last_settle_after]
    cash_ev = None
    if before and after:
        delta = after[-1][1] - before[-1][1]
        cash_ev = dict(before_utc=before[-1][0].isoformat(), before_usd=str(before[-1][1]),
                       after_utc=after[-1][0].isoformat(), after_usd=str(after[-1][1]),
                       delta_usd=str(delta), settled_sum_usd=str(settled),
                       unexplained_usd=str(delta - settled),
                       credits_confirmed=(delta == settled))
    tot = dict(
        windows=len(rows),
        windows_traded=sum(1 for r in rows if D(r["capital_usd"]) > 0),
        boundary_latency_mean_s=avg("boundary_latency_s"),
        first_working_order_mean_s=avg("first_working_order_s"),
        first_working_order_max_s=max((r["first_working_order_s"] for r in rows
                                       if r["first_working_order_s"] is not None), default=None),
        blocked_total_s=round(sum(r["blocked_total_s"] for r in rows), 1),
        windows_blocked=sum(1 for r in rows if r["blocked_total_s"] > 0),
        post_only_rejects=sum(r["post_only_rejects"] for r in rows),
        book_unusable_steps=sum(r["book_unusable_steps"] for r in rows),
        active_quoting_s=round(sum(r["active_quoting_s"] for r in rows), 1),
        active_quoting_frac=round(sum(r["active_quoting_s"] for r in rows) / (WINDOW_S * max(len(rows), 1)), 3),
        capital_usd=str(s("capital_usd")),
        capital_utilization_vs_window_cap=str(round(s("capital_usd") / (cap_window * max(len(rows), 1)), 3)),
        maker_fills=sum(r["maker_fills"] for r in rows),
        taker_fills=sum(r["taker_fills"] for r in rows),
        submitted=sum(r["submitted"] or 0 for r in rows),
        win_win_windows=sum(1 for r in rows if r["win_win"]),
        matched_profit_usd=str(round(s("matched_profit_usd"), 6)),
        residual_pnl_usd=str(round(s("residual_pnl_usd"), 6)),
        venue_fees_usd=str(s("venue_fees_usd")),
        settled_net_usd=str(round(settled, 6)),
        losing_windows=sum(1 for r in rows if r["settled_net_usd"] and D(r["settled_net_usd"]) < 0),
        worst_window_usd=min((r["settled_net_usd"] for r in rows if r["settled_net_usd"]), key=D, default=None),
        unsettled_windows=[r["window"] for r in rows if r["settled_source"] == "UNSETTLED"],
        cash_evidence=cash_ev,
        rewards_rebates=("none evidenced in logs" if not L["incentives"]
                         else [f"{t} {l}" for t, l in L["incentives"]]),
    )
    return dict(totals=tot, windows=rows)


def to_md(res: Dict[str, Any], title: str) -> str:
    t = res["totals"]
    out = [f"## {title}", "", "| metric | value |", "|---|---|"]
    for k, v in t.items():
        out.append(f"| {k} | {json.dumps(v) if isinstance(v, (dict, list)) else v} |")
    out += ["", "| window | start lat s | 1st order s | blocked s | active s | rejects | capital | UP/DN qty | fills m/t | win/win | matched | residual | fees | settled | source |",
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in res["windows"]:
        out.append("| {window} | {boundary_latency_s} | {first_working_order_s} | {blocked_total_s} | "
                   "{active_quoting_s} | {post_only_rejects} | {capital_usd} | {up_qty}/{down_qty} | "
                   "{maker_fills}/{taker_fills} | {win_win} | {matched_profit_usd} | {residual_pnl_usd} | "
                   "{venue_fees_usd} | {settled_net_usd} | {settled_source} |".format(**r))
    return "\n".join(out) + "\n"


def compare(a: Dict[str, Any], b: Dict[str, Any]) -> str:
    ta, tb = a["totals"], b["totals"]
    out = ["| metric | baseline | new | delta |", "|---|---|---|---|"]
    for k in ta:
        va, vb = ta.get(k), tb.get(k)
        try:
            dv = str(D(str(vb)) - D(str(va)))
        except Exception:
            dv = ""
        if isinstance(va, (dict, list)) or isinstance(vb, (dict, list)):
            va, vb, dv = json.dumps(va), json.dumps(vb), ""
        out.append(f"| {k} | {va} | {vb} | {dv} |")
    return "\n".join(out) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="?")
    ap.add_argument("--date", default="2026-12-04")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--window-cap", default="0.20")
    ap.add_argument("--json")
    ap.add_argument("--md")
    ap.add_argument("--title", default="BTC5m campaign metrics")
    ap.add_argument("--compare", nargs=2)
    a = ap.parse_args(argv)
    if a.compare:
        x, y = (json.load(open(p)) for p in a.compare)
        sys.stdout.write(compare(x, y))
        return 0
    L = load(a.logs, a.date, a.start, a.end)
    res = campaign(L, D(a.window_cap))
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1, default=str)
    md = to_md(res, a.title)
    if a.md:
        open(a.md, "w").write(md)
    sys.stdout.write(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
