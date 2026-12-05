#!/usr/bin/env python3
"""Per-window research dataset for the BTC5m "win-win straddle" maker lane.

Read-only / offline. Builds one row per LIVE (transport-armed) BTC 5-minute
up/down window on Polymarket US from the lane's own log lines, plus the public
gateway market record for that window and the six windows before it.

Inputs (all optional, defaults point at the session scratchpad):
  * JSON-lines log exports ({"timestamp", "message"}) -- --logs (globs)
  * Railway get-logs exports ({"deploy": [{timestamp, message}, ...]}) --
    --railway (globs) and --railway-list (a file listing paths)
  * cross-check metrics JSON ({"windows": [{market, settled_net_usd}]}) --
    --metrics (globs)
  * public gateway GET https://gateway.polymarket.us/v1/market/slug/<slug>,
    cached in <out>/gateway_cache.json (<= 2 req/s; --no-fetch = cache only)

Only lines whose label starts with L5_BTC5M_ (and L5_LIVE_SETTLED for
cross-checking) on cpc-btc-updown-5m-* markets are used. Lines are deduped
by (label, canonical JSON body), so overlapping exports are harmless.

A window is LIVE when it has a SESSION_REPORT with transport_armed=true and at
least one STEP that placed orders without arming_refusal=TRANSPORT_NOT_ARMED.
Windows that were armed only part-way (some TRANSPORT_NOT_ARMED steps) are
kept with id_armed="PARTIAL". Windows without a SESSION_REPORT (in progress)
or without STEP records are excluded and listed in the summary.

Outputs (in --out):
  windows.csv / windows.json  one row per live window. Column prefixes:
      id_   identity                     out_  outcome (POST by definition)
      pre_  knowable before the first opening order was sent      (PRE)
      post_ everything after (first fill, accumulation, opportunity, orders)
    windows.json also carries a column dictionary (group, PRE/POST tag, text).
  steps.csv.gz  one row per STEP of the live windows (book, p_up, inventory to
      date, payoffs, placed/fills).
  summary.json  inclusion/exclusion lists, reconciliation mismatches, totals.

LABELS: settled P&L is settlement arithmetic on venue-confirmed fills minus
venue fees; nothing in the opportunity columns is a fill (taker columns are
executable top-of-book prices only; MAKER_PRICE_ONLY columns are where a
maker would rest, not a fill).

Usage: python3 scripts/l5_btc5m_opening_dataset.py --out <dir> [--no-fetch]
"""
from __future__ import annotations

import argparse
import collections
import csv
import glob
import gzip
import json
import math
import os
import re
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from typing import Any, Dict, List, Optional, Tuple

SCR = ("/tmp/claude-0/-home-user-kalshi-arb-bot/"
       "28b833c0-379f-504e-93f3-11b00c905c6f/scratchpad")
TOOLRES = ("/root/.claude/projects/-home-user-kalshi-arb-bot/"
           "28b833c0-379f-504e-93f3-11b00c905c6f/tool-results")
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_LOGS = [SCR + "/logs/*.jsonl"]
DEFAULT_RAILWAY = [TOOLRES + "/mcp-Railway-get-logs-*.txt",
                   SCR + "/settled_old.json"]
DEFAULT_RAILWAY_LIST = SCR + "/r1_logfiles.txt"
DEFAULT_METRICS = [REPO + "/reports/l5_btc5m_*metrics*.json",
                   SCR + "/base1505.json", SCR + "/full1800.json"]
GATEWAY = "https://gateway.polymarket.us/v1/market/slug/"
SERIES = "cpc-btc-updown-5m-"
MRE = re.compile(r"^cpc-btc-updown-5m-(\d{4}-\d{2}-\d{2})-(\d{2})(\d{2})z$")
ZERO, ONE = D(0), D(1)
HORIZONS = (5, 15, 30, 60, 120)
TOL = D("0.0001")
NORM = statistics.NormalDist()


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def dd(x) -> Optional[D]:
    if x is None or x == "":
        return None
    try:
        return D(str(x))
    except Exception:
        return None


def fl(x) -> Optional[float]:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) else v


def r6(x) -> Optional[float]:
    v = fl(x)
    return None if v is None else round(v, 6)


def ts(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    s = str(s).replace("Z", "+00:00")
    m = re.match(r"^(.*?\.\d{1,6})\d*(\+00:00)?$", s)
    if m:
        s = m.group(1) + "+00:00"
    elif not s.endswith("+00:00"):
        s += "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def win_start(slug: str) -> Optional[datetime]:
    m = MRE.match(slug or "")
    if not m:
        return None
    return datetime.fromisoformat(
        f"{m.group(1)}T{m.group(2)}:{m.group(3)}:00+00:00")


def slug_at(t: datetime) -> str:
    return SERIES + t.strftime("%Y-%m-%d-%H%Mz")


def phi_inv(p) -> Optional[float]:
    p = fl(p)
    if p is None or not (0.0 < p < 1.0):
        return None
    return NORM.inv_cdf(p)


def other(side: str) -> str:
    return "DOWN" if side == "UP" else "UP"


# --------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------
def iter_rows(path: str):
    try:
        txt = open(path, encoding="utf-8", errors="replace").read()
    except OSError as e:
        yield ("ERR", str(e))
        return
    st = txt.lstrip()
    if st.startswith("{") and '"deploy"' in st[:2000] and "\n{" not in st[:5000]:
        try:
            d = json.loads(txt)
            for r in d.get("deploy") or []:
                yield r
            return
        except ValueError:
            pass
    for line in txt.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except ValueError:
            yield ("ERR", "bad json line")
            continue
        if isinstance(r, dict) and "deploy" in r and "message" not in r:
            for x in r.get("deploy") or []:
                yield x
        elif isinstance(r, dict):
            yield r


def load_events(paths: List[str]):
    seen = set()
    events = []
    per_file = collections.OrderedDict()
    problems = collections.Counter()
    for p in paths:
        n_new = n_all = 0
        for r in iter_rows(p):
            if isinstance(r, tuple):
                problems[f"{os.path.basename(p)}: {r[1]}"] += 1
                continue
            m = r.get("message") or ""
            if not (m.startswith("L5_BTC5M_") or m.startswith("L5_LIVE_SETTLED")):
                continue
            i = m.find("{")
            if i < 0:
                continue
            label = m[:i].strip()
            try:
                body = json.loads(m[i:])
            except ValueError:
                problems[f"{os.path.basename(p)}: unparseable {label} body"] += 1
                continue
            if label == "L5_LIVE_SETTLED" and not str(
                    body.get("market", "")).startswith(SERIES):
                continue
            n_all += 1
            k = (label, json.dumps(body, sort_keys=True))
            if k in seen:
                continue
            seen.add(k)
            n_new += 1
            events.append((r.get("timestamp") or "", label, body))
        per_file[p] = (n_all, n_new)
    return events, per_file, problems


def organise(events):
    W = collections.defaultdict(lambda: {
        "steps": [], "reports": [], "starts": [], "blocked": [], "close": []})
    mws_pnl: Dict[str, List[D]] = collections.defaultdict(list)
    live_settled: Dict[str, Dict[str, Any]] = {}
    for t, label, b in events:
        if label == "L5_BTC5M_MIDWINDOW_SETTLEMENT":
            for s in (b.get("settlement") or {}).get("settled") or []:
                v = dd(s.get("settlement_pnl"))
                if s.get("market") and v is not None:
                    if v not in mws_pnl[s["market"]]:
                        mws_pnl[s["market"]].append(v)
            continue
        if label == "L5_LIVE_SETTLED":
            live_settled.setdefault(b["market"], b)
            continue
        mk = b.get("market")
        if not mk or not str(mk).startswith(SERIES):
            continue
        u = ts(b.get("utc")) or ts(t)
        rec = (u, b)
        if label == "L5_BTC5M_STEP":
            W[mk]["steps"].append(rec)
        elif label == "L5_BTC5M_SESSION_REPORT":
            W[mk]["reports"].append(rec)
        elif label == "L5_BTC5M_START":
            W[mk]["starts"].append(rec)
        elif label == "L5_BTC5M_BLOCKED":
            W[mk]["blocked"].append(rec)
        elif label == "L5_BTC5M_CLOSE":
            W[mk]["close"].append(rec)
    for mk, d in W.items():
        for k in d:
            d[k].sort(key=lambda x: (x[0] or datetime.min.replace(
                tzinfo=timezone.utc)))
    return W, mws_pnl, live_settled


def load_metrics(patterns: List[str]) -> Dict[str, List[Tuple[str, D]]]:
    out = collections.defaultdict(list)
    for pat in patterns:
        for p in sorted(glob.glob(pat)):
            try:
                d = json.load(open(p))
            except (OSError, ValueError):
                continue
            ws = d.get("windows") if isinstance(d, dict) else None
            if not isinstance(ws, list):
                continue
            for w in ws:
                if not isinstance(w, dict):
                    continue
                v = dd(w.get("settled_net_usd"))
                if w.get("market") and v is not None:
                    out[w["market"]].append((os.path.basename(p), v))
    return out


# --------------------------------------------------------------------------
# gateway
# --------------------------------------------------------------------------
class Gateway:
    def __init__(self, cache_path: str, fetch: bool):
        self.path = cache_path
        self.fetch = fetch
        self.cache: Dict[str, Any] = {}
        if os.path.exists(cache_path):
            try:
                self.cache = json.load(open(cache_path))
            except ValueError:
                self.cache = {}
        self.last = 0.0
        self.n_fetched = 0
        self.errors: Dict[str, str] = {}

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(self.cache, fh, sort_keys=True)
        os.replace(tmp, self.path)

    def raw(self, slug: str) -> Optional[Dict[str, Any]]:
        c = self.cache.get(slug)
        if c is not None and c.get("_final"):
            return c.get("body")
        if not self.fetch:
            return c.get("body") if c else None
        wait = 0.55 - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
        try:
            with urllib.request.urlopen(GATEWAY + slug, timeout=20) as r:
                body = json.loads(r.read().decode())
            self.n_fetched += 1
        except urllib.error.HTTPError as e:
            self.errors[slug] = f"HTTP {e.code}"
            if e.code == 404:
                self.cache[slug] = {"_final": True, "body": None,
                                    "fetched_utc": datetime.now(
                                        timezone.utc).isoformat(),
                                    "error": "HTTP 404"}
            return None
        except Exception as e:  # network
            self.errors[slug] = type(e).__name__
            return c.get("body") if c else None
        m = (body or {}).get("market") or {}
        final = bool(m.get("closed")) and _outcome(m) is not None
        self.cache[slug] = {"_final": final, "body": body,
                            "fetched_utc": datetime.now(timezone.utc).isoformat()}
        if self.n_fetched % 20 == 0:
            self.save()
        return body

    def info(self, slug: str) -> Optional[Dict[str, Any]]:
        body = self.raw(slug)
        m = (body or {}).get("market")
        if not m:
            return None
        apt = m.get("assetPriceTerms") or {}
        strike = dd((apt.get("priceToBeat") or {}).get("value"))
        settle = dd((apt.get("settlementPrice") or {}).get("value"))
        up = _outcome(m)
        return {"slug": slug, "up_won": up, "strike": strike, "settle": settle,
                "move": (settle - strike) if (settle is not None
                                              and strike is not None) else None,
                "closed": m.get("closed"), "windowStart": apt.get("windowStart"),
                "windowEnd": apt.get("windowEnd")}


def _outcome(m) -> Optional[bool]:
    op = m.get("outcomePrices")
    if isinstance(op, str):
        try:
            op = json.loads(op)
        except ValueError:
            return None
    if not isinstance(op, list) or len(op) != 2:
        return None
    a, b = dd(op[0]), dd(op[1])
    if a == ONE and b == ZERO:
        return True
    if a == ZERO and b == ONE:
        return False
    return None


# --------------------------------------------------------------------------
# per-window construction
# --------------------------------------------------------------------------
def step_book(b) -> Dict[str, Any]:
    dep = b.get("depth_at_decision") or b.get("depth") or {}
    bid, ask = dd(b.get("bid")), dd(b.get("ask"))
    bs, as_ = dd(dep.get("bid_shares")), dd(dep.get("ask_shares"))
    return {"bid": bid, "ask": ask, "bid_shares": bs, "ask_shares": as_,
            "book_updates": fl(dep.get("book_updates")),
            "stream_age_s": fl(dep.get("stream_age_s")),
            "depth_source": ("depth_at_decision" if b.get("depth_at_decision")
                             else ("depth" if b.get("depth") else None))}


def side_mid(bk, side) -> Optional[D]:
    if bk["bid"] is None or bk["ask"] is None:
        return None
    m = (bk["bid"] + bk["ask"]) / 2
    return m if side == "UP" else ONE - m


def side_ask(bk, side) -> Tuple[Optional[D], Optional[D]]:
    """(best ask, shares at it) to BUY `side`."""
    if side == "UP":
        return bk["ask"], bk["ask_shares"]
    return (ONE - bk["bid"]) if bk["bid"] is not None else None, bk["bid_shares"]


def side_bid(bk, side) -> Tuple[Optional[D], Optional[D]]:
    """(best bid, shares) of `side`: where a maker buying `side` would rest."""
    if side == "UP":
        return bk["bid"], bk["bid_shares"]
    return (ONE - bk["ask"]) if bk["ask"] is not None else None, bk["ask_shares"]


def campaign_label(slug: str, exp: Optional[str], first_by_exp: Dict[str, str]):
    if exp and exp in first_by_exp:
        f = first_by_exp[exp]
        m = MRE.match(f)
        return f"{m.group(1)}_{m.group(2)}{m.group(3)}z"
    m = MRE.match(slug)
    return f"{m.group(1)}_unknown"


def build_window(mk: str, d: Dict[str, Any], gw: Gateway, mws_pnl, live_settled,
                 metrics, first_by_exp) -> Tuple[Dict[str, Any], List[Dict[str, Any]],
                                                 List[str]]:
    notes: List[str] = []
    ws = win_start(mk)
    rep = d["reports"][-1][1]
    steps = [b for _, b in d["steps"]]
    # duplicate step times (e.g. two processes) -> note
    tcount = collections.Counter(round(fl(b.get("t_in_window_s")) or -1, 2)
                                 for b in steps)
    if any(v > 1 for v in tcount.values()):
        notes.append("DUPLICATE_STEP_TIMES")
    steps.sort(key=lambda b: (fl(b.get("t_in_window_s")) or 0.0))
    tna = [b for b in steps if b.get("arming_refusal") == "TRANSPORT_NOT_ARMED"]
    armed = "YES" if not tna else "PARTIAL"
    exp = (rep.get("submission_budget") or {}).get("experiment")

    # ---- venue order table from SESSION_REPORT ---------------------------
    vorders: Dict[str, Dict[str, Any]] = {}
    for o in rep.get("orders") or []:
        oid = o.get("venue_order_id")
        if not oid:
            continue
        v = o.get("venue") or {}
        fq = dd(o.get("filled_qty")) or ZERO
        ap = dd(v.get("avgPx"))
        px = None
        if fq > 0 and ap is not None:
            px = ap if o.get("side") == "UP" else ONE - ap
        lt = ts(v.get("lastTransactTime"))
        it = ts(v.get("insertTime") or v.get("createTime"))
        vorders[oid] = {
            "side": o.get("side"), "price": dd(o.get("price")),
            "qty": dd(o.get("qty")), "filled": fq, "fill_px": px,
            "state": o.get("venue_state") or v.get("state"),
            "post_only": o.get("sent_post_only"),
            "fee": dd(o.get("venue_fees")) or ZERO,
            "t_last": (lt - ws).total_seconds() if lt else None,
            "t_insert": (it - ws).total_seconds() if it else None}

    # ---- walk STEPs -------------------------------------------------------
    inv = {"UP": [ZERO, ZERO], "DOWN": [ZERO, ZERO]}  # qty, cost
    fill_events = []  # dicts in reporting order
    step_rows = []
    placed_all = []
    stepped_cancel_ids = set()
    prev_t = 0.0
    per_oid_reported = collections.defaultdict(lambda: ZERO)
    per_oid_cost = collections.defaultdict(lambda: ZERO)
    per_oid_side: Dict[str, str] = {}
    opening_idx = None
    for i, b in enumerate(steps):
        t = fl(b.get("t_in_window_s")) or 0.0
        bk = step_book(b)
        is_tna = b.get("arming_refusal") == "TRANSPORT_NOT_ARMED"
        placed = b.get("placed") or []
        if opening_idx is None and placed and not is_tna:
            opening_idx = i
        for p in placed:
            try:
                placed_all.append({"t": t, "side": p[0], "price": dd(p[1]),
                                   "qty": dd(p[2]), "oid": p[3],
                                   "why": b.get("why"), "step": i})
            except (IndexError, TypeError):
                notes.append("BAD_PLACED_ENTRY")
        for c in b.get("cancelled") or []:
            stepped_cancel_ids.add(c if isinstance(c, str) else str(c))
        def _vt(f):
            try:
                t_ = (vorders.get(f[3]) or {}).get("t_last")
            except (IndexError, TypeError):
                t_ = None
            return 1e9 if t_ is None else t_
        # within one STEP, apply fills in venue-time order (STEP lists are
        # not guaranteed chronological)
        for f in sorted(b.get("fills") or [], key=_vt):
            try:
                side, q, px, oid = f[0], dd(f[1]), dd(f[2]), f[3]
            except (IndexError, TypeError):
                notes.append("BAD_FILL_ENTRY")
                continue
            if side not in inv or q is None or px is None:
                notes.append("BAD_FILL_ENTRY")
                continue
            per_oid_reported[oid] += q
            per_oid_cost[oid] += q * px
            per_oid_side[oid] = side
            vo = vorders.get(oid)
            t_v, src = None, "STEP_REPORTED"
            if vo and vo["t_last"] is not None and vo["state"] == \
                    "ORDER_STATE_FILLED" and per_oid_reported[oid] == vo["filled"]:
                if prev_t - 1.0 <= vo["t_last"] <= t + 1.0:
                    t_v, src = vo["t_last"], "VENUE_LAST_TRANSACT"
            inv[side][0] += q
            inv[side][1] += q * px
            fill_events.append({
                "side": side, "qty": q, "px": px, "oid": oid,
                "t_reported": t, "t_prev_step": prev_t, "step": i,
                "t_est": t_v if t_v is not None else t, "t_src": src,
                "inv_after": {s: list(v) for s, v in inv.items()}})
        cost = inv["UP"][1] + inv["DOWN"][1]
        pu, pd = inv["UP"][0] - cost, inv["DOWN"][0] - cost
        in_pos = inv["UP"][0] > 0 or inv["DOWN"][0] > 0
        step_rows.append({
            "slug": mk, "step": i, "t": t, "utc": b.get("utc"),
            "armed": not is_tna, "action": b.get("action"), "why": b.get("why"),
            "bid": bk["bid"], "ask": bk["ask"], "bid_shares": bk["bid_shares"],
            "ask_shares": bk["ask_shares"], "book_updates": bk["book_updates"],
            "stream_age_s": bk["stream_age_s"],
            "up_mid": side_mid(bk, "UP"),
            "p_up": fl(b.get("p_up")), "p_reason": b.get("p_reason"),
            "q_up": inv["UP"][0], "cost_up": inv["UP"][1],
            "q_down": inv["DOWN"][0], "cost_down": inv["DOWN"][1],
            "payoff_up": pu if in_pos else ZERO,
            "payoff_down": pd if in_pos else ZERO,
            "min_payoff": min(pu, pd) if in_pos else None,
            "win_win": bool(in_pos and min(pu, pd) >= 0),
            "placed": json.dumps(placed), "fills": json.dumps(b.get("fills") or []),
            "cancelled": json.dumps(b.get("cancelled") or []),
            "_bk": bk})
        prev_t = t

    R: Dict[str, Any] = collections.OrderedDict()
    # ---- id ------------------------------------------------------------
    R["id_slug"] = mk
    R["id_date"] = ws.strftime("%Y-%m-%d")
    R["id_window_start_utc"] = ws.strftime("%H:%Mz")
    R["id_campaign"] = campaign_label(mk, exp, first_by_exp)
    R["id_experiment"] = exp
    R["id_n_steps"] = len(steps)
    R["id_n_steps_not_armed"] = len(tna)
    R["id_armed"] = armed
    R["id_n_blocked_events"] = len(d["blocked"])
    R["id_blocked_reasons"] = ";".join(sorted(collections.Counter(
        str(b.get("reason")) for _, b in d["blocked"]))) or None
    R["id_n_book_unusable_steps"] = sum(1 for b in steps
                                        if b.get("why") == "BOOK_UNUSABLE")
    st0 = d["starts"][0][1] if d["starts"] else {}
    st_u = ts(st0.get("utc"))
    R["id_start_latency_s"] = r6((st_u - ws).total_seconds()) if st_u else None

    # ---- gateway ---------------------------------------------------------
    g = gw.info(mk)
    prev = [gw.info(slug_at(ws - timedelta(minutes=5 * k))) for k in range(1, 7)]
    up_won = g["up_won"] if g else None
    R["out_up_won"] = up_won
    R["out_strike"] = r6(g["strike"]) if g else None
    R["out_settle_px"] = r6(g["settle"]) if g else None
    R["out_btc_move"] = r6(g["move"]) if g else None
    if g and prev[0] and prev[0]["settle"] is not None and g["strike"] is not None:
        R["out_strike_eq_prev_settle"] = bool(prev[0]["settle"] == g["strike"])
    else:
        R["out_strike_eq_prev_settle"] = None
    if up_won is None:
        notes.append("NO_GATEWAY_OUTCOME")

    # ---- settled P&L -----------------------------------------------------
    fees = dd((rep.get("venue_fees") or {}).get("total_usd")) or ZERO
    R["out_venue_fees_usd"] = r6(fees)
    R["out_venue_fees_complete"] = (rep.get("venue_fees") or {}).get("complete")
    # (a) STEP fills
    s_q = {s: inv[s][0] for s in inv}
    s_c = {s: inv[s][1] for s in inv}
    # (b) venue-confirmed SESSION_REPORT orders at venue avgPx
    a_q = {"UP": ZERO, "DOWN": ZERO}
    a_c = {"UP": ZERO, "DOWN": ZERO}
    # (c) primary: venue-confirmed filled qty per order; cost at the STEP-
    # reported fill price(s) for the qty the STEPs reported, venue avgPx for
    # any remainder (fills that landed after the last STEP).
    v_q = {"UP": ZERO, "DOWN": ZERO}
    v_c = {"UP": ZERO, "DOWN": ZERO}
    late = []  # (side, qty, px, oid, t_last) not reported by any STEP
    n_px_diff = 0
    for oid, o in vorders.items():
        if o["filled"] <= 0 or o["side"] not in v_q:
            continue
        if o["fill_px"] is not None:
            a_q[o["side"]] += o["filled"]
            a_c[o["side"]] += o["filled"] * o["fill_px"]
        sq = per_oid_reported.get(oid, ZERO)
        sc = per_oid_cost.get(oid, ZERO)
        if sq > 0 and o["fill_px"] is not None and abs(sc / sq - o["fill_px"]) > D("0.000001"):
            n_px_diff += 1
        if sq >= o["filled"]:
            if sq > o["filled"]:
                notes.append("STEP_FILLS_EXCEED_VENUE_FILLED_QTY")
            v_q[o["side"]] += sq
            v_c[o["side"]] += sc
        else:
            rem = o["filled"] - sq
            px = o["fill_px"] if o["fill_px"] is not None else o["price"]
            v_q[o["side"]] += o["filled"]
            v_c[o["side"]] += sc + rem * px
            late.append((o["side"], rem, px, oid, o["t_last"]))
    for oid, sq in per_oid_reported.items():
        if oid not in vorders:
            notes.append("STEP_FILL_ORDER_NOT_IN_REPORT")
            s_ = per_oid_side[oid]
            v_q[s_] += sq
            v_c[s_] += per_oid_cost[oid]
    if n_px_diff:
        notes.append(f"STEP_FILL_PX_NE_VENUE_AVGPX:{n_px_diff}")
    ours = (rep.get("reconcile") or {}).get("ours") or {}
    l_q = {s: dd((ours.get(s) or {}).get("qty")) for s in ("UP", "DOWN")}
    l_c = {s: dd((ours.get(s) or {}).get("cost")) for s in ("UP", "DOWN")}
    inv_match = all(s_q[s] == v_q[s] and abs(s_c[s] - v_c[s]) <= TOL
                    for s in s_q)
    R["out_inventory_steps_eq_final"] = inv_match
    R["out_n_late_fills_after_last_step"] = len(late)
    R["out_late_fill_qty"] = r6(sum((x[1] for x in late), ZERO))
    if late:
        notes.append("FILLS_AFTER_LAST_STEP")
    lane_inv_match = all(l_q[s] is not None and l_q[s] == v_q[s]
                         and abs((l_c[s] or ZERO) - v_c[s]) <= TOL for s in s_q)
    R["out_inventory_final_eq_lane_reconcile"] = lane_inv_match
    if not lane_inv_match:
        notes.append("FINAL_INVENTORY_NE_LANE_RECONCILE")
    if late:
        # synthetic last row so the payoff path includes post-STEP fills
        tl = max([step_rows[-1]["t"] if step_rows else 0.0] +
                 [x[4] for x in late if x[4] is not None])
        cost = v_c["UP"] + v_c["DOWN"]
        pu, pd = v_q["UP"] - cost, v_q["DOWN"] - cost
        last = dict(step_rows[-1]) if step_rows else {}
        last.update({"step": len(step_rows), "t": tl, "utc": None,
                     "action": None, "why": "SYNTHETIC_VENUE_FINAL",
                     "q_up": v_q["UP"], "cost_up": v_c["UP"],
                     "q_down": v_q["DOWN"], "cost_down": v_c["DOWN"],
                     "payoff_up": pu, "payoff_down": pd, "min_payoff": min(pu, pd),
                     "win_win": min(pu, pd) >= 0, "placed": "[]",
                     "fills": json.dumps([[x[0], str(x[1]), str(x[2]), x[3]]
                                          for x in late]),
                     "cancelled": "[]"})
        nb = dict(last["_bk"])
        nb.update(bid=None, ask=None)
        last["_bk"] = nb
        last.update(bid=None, ask=None, up_mid=None, p_up=None, p_reason=None)
        step_rows.append(last)

    def settle_of(q, c):
        if up_won is None:
            return None
        return (q["UP"] if up_won else q["DOWN"]) - c["UP"] - c["DOWN"] - fees

    pnl_steps = settle_of(s_q, s_c)
    pnl_venue = settle_of(v_q, v_c)
    pnl_avgpx = settle_of(a_q, a_c)
    R["out_settled_pnl"] = r6(pnl_venue)
    R["out_settled_pnl_from_steps_only"] = r6(pnl_steps)
    R["out_settled_pnl_venue_avgpx"] = r6(pnl_avgpx)
    lane_vals: List[Tuple[str, D]] = []
    for v in mws_pnl.get(mk, []):
        lane_vals.append(("MIDWINDOW_SETTLEMENT", v))
    v = dd(rep.get("settled_net_usd"))
    if v is not None:
        lane_vals.append(("SESSION_REPORT.settled_net_usd", v))
    sv = rep.get("settlement") or {}
    if sv.get("settled") and dd(sv.get("settlement_pnl")) is not None:
        lane_vals.append(("SESSION_REPORT.settlement", dd(sv["settlement_pnl"])))
    for src, v in metrics.get(mk, []):
        lane_vals.append((f"metrics:{src}", v))
    ls = live_settled.get(mk)
    # L5_LIVE_SETTLED (account service) books the venue-NETTED position
    # (matched pairs read as zero there) -- reported, never reconciled against.
    R["out_account_service_settled_pnl_NETTED"] = r6(ls.get("settlement_pnl")) \
        if ls else None
    bs =((rep.get("by_strategy") or {}).get("STRADDLE") or {})
    if up_won is not None and bs:
        pv = dd(bs.get("payoff_if_up_usd" if up_won else "payoff_if_down_usd"))
        if pv is not None:
            lane_vals.append(("SESSION_REPORT.by_strategy.payoff_if_winner", pv))
    primary = None
    for pref in ("MIDWINDOW_SETTLEMENT", "SESSION_REPORT.settlement",
                 "SESSION_REPORT.settled_net_usd", "metrics:",
                 "SESSION_REPORT.by_strategy.payoff_if_winner"):
        for src, v in lane_vals:
            if src.startswith(pref):
                primary = (src, v)
                break
        if primary:
            break
    R["out_lane_settled_pnl"] = r6(primary[1]) if primary else None
    R["out_lane_settled_source"] = primary[0] if primary else None
    mism = []
    if pnl_venue is not None:
        for src, v in lane_vals:
            if abs(v - pnl_venue) > TOL:
                mism.append(f"{src}={v.normalize()}")
    R["out_settled_mismatch"] = bool(mism)
    R["out_settled_mismatch_detail"] = ";".join(mism) or None
    R["out_lane_values"] = ";".join(f"{s}={v.normalize()}" for s, v in lane_vals) or None
    lane_up = sv.get("up_won") if sv.get("settled") else None
    if lane_up is None and ls and ls.get("yes_value") is not None:
        lane_up = dd(ls["yes_value"]) == ONE
    R["out_lane_up_won"] = lane_up
    if lane_up is not None and up_won is not None and lane_up != up_won:
        notes.append("LANE_OUTCOME_NE_GATEWAY")

    # ---- PRE: previous windows --------------------------------------------
    for k in (1, 2, 3):
        p = prev[k - 1]
        R[f"pre_prev{k}_btc_move"] = r6(p["move"]) if p else None
        R[f"pre_prev{k}_up_won"] = p["up_won"] if p else None
    moves3 = [p["move"] for p in prev[:3] if p and p["move"] is not None]
    ups3 = [p["up_won"] for p in prev[:3] if p and p["up_won"] is not None]
    # chronological order oldest->newest: prev3, prev2, prev1
    seq = [prev[k]["up_won"] for k in (2, 1, 0)
           if prev[k] and prev[k]["up_won"] is not None]
    R["pre_prev3_n_up"] = sum(1 for x in ups3 if x) if len(ups3) == 3 else None
    R["pre_prev3_direction_changes"] = (sum(1 for a, b in zip(seq, seq[1:])
                                            if a != b) if len(seq) == 3 else None)
    # strike crossings: window k's settle on the other side of window k-1's
    # strike... equivalently sign changes of consecutive moves (strike(k) =
    # settle(k-1)); counted over prev3->prev2->prev1 and including the
    # (prev4 -> prev3) transition when available (0..3).
    seq4 = [prev[k]["move"] for k in (3, 2, 1, 0)
            if prev[k] and prev[k]["move"] is not None]
    R["pre_prev3_strike_crossings"] = (sum(1 for a, b in zip(seq4, seq4[1:])
                                           if (a > 0) != (b > 0))
                                       if len(seq4) == 4 else None)
    R["pre_prev1_abs_move"] = r6(abs(prev[0]["move"])) if prev[0] and \
        prev[0]["move"] is not None else None
    m6 = [float(p["move"]) for p in prev if p and p["move"] is not None]
    R["pre_prev6_n_available"] = len(m6)
    R["pre_prev6_move_std"] = r6(statistics.pstdev(m6)) if len(m6) >= 2 else None
    R["pre_prev6_mean_abs_move"] = r6(statistics.mean(abs(x) for x in m6)) if m6 else None
    R["pre_prev3_mean_abs_move"] = r6(statistics.mean(abs(float(x)) for x in moves3)) \
        if moves3 else None

    # ---- PRE: opening step -------------------------------------------------
    if opening_idx is None:
        notes.append("NO_ARMED_PLACED_STEP")
    ob = steps[opening_idx] if opening_idx is not None else {}
    obk = step_book(ob) if ob else {k: None for k in (
        "bid", "ask", "bid_shares", "ask_shares", "book_updates", "stream_age_s",
        "depth_source")}
    R["pre_open_step_index"] = opening_idx
    R["pre_open_t_in_window_s"] = r6(ob.get("t_in_window_s")) if ob else None
    R["pre_first_armed_step_t"] = r6(next((b.get("t_in_window_s") for b in steps
                                           if b.get("arming_refusal") !=
                                           "TRANSPORT_NOT_ARMED"), None))
    R["pre_open_why"] = ob.get("why") if ob else None
    R["pre_open_bid"] = r6(obk["bid"])
    R["pre_open_ask"] = r6(obk["ask"])
    R["pre_open_spread"] = r6(obk["ask"] - obk["bid"]) if obk["bid"] is not None \
        and obk["ask"] is not None else None
    R["pre_open_up_mid"] = r6((obk["ask"] + obk["bid"]) / 2) \
        if obk["bid"] is not None and obk["ask"] is not None else None
    R["pre_open_bid_shares"] = r6(obk["bid_shares"])
    R["pre_open_ask_shares"] = r6(obk["ask_shares"])
    if obk["bid_shares"] is not None and obk["ask_shares"] is not None and \
            (obk["bid_shares"] + obk["ask_shares"]) > 0:
        R["pre_open_imbalance"] = r6((obk["bid_shares"] - obk["ask_shares"]) /
                                     (obk["bid_shares"] + obk["ask_shares"]))
    else:
        R["pre_open_imbalance"] = None
    R["pre_open_book_updates"] = obk["book_updates"]
    R["pre_open_stream_age_s"] = obk["stream_age_s"]
    R["pre_open_depth_source"] = obk["depth_source"]
    R["pre_open_p_up"] = r6(ob.get("p_up")) if ob else None
    R["pre_open_p_up_available"] = bool(ob and ob.get("p_up") is not None)
    R["pre_open_p_reason"] = ob.get("p_reason") if ob else None
    R["pre_open_z"] = r6(phi_inv(ob.get("p_up"))) if ob else None
    # first p_up availability in the window (POST-ish timing info but it is a
    # property of the feed, recorded for planning)
    fp = next((b for b in steps if b.get("p_up") is not None), None)
    R["pre_first_p_up_t_in_window_s"] = r6(fp.get("t_in_window_s")) if fp else None
    legs = (ob.get("placed") or []) if ob else []
    R["pre_open_n_legs"] = len(legs)
    for side in ("UP", "DOWN"):
        lg = [l for l in legs if l[0] == side]
        R[f"pre_open_{side.lower()}_price"] = r6(lg[0][1]) if lg else None
        R[f"pre_open_{side.lower()}_qty"] = r6(lg[0][2]) if lg else None
    R["pre_open_orders"] = json.dumps([[l[0], l[1], l[2]] for l in legs]) if legs else None
    R["pre_open_price_sum"] = r6(sum(D(str(l[1])) for l in legs)) if legs else None
    R["pre_open_both_sides"] = len({l[0] for l in legs}) == 2
    # opening price relative to the book (ticks below own-side bid)
    if obk["bid"] is not None and obk["ask"] is not None and legs:
        for side in ("UP", "DOWN"):
            lg = [l for l in legs if l[0] == side]
            if lg:
                b_, _ = side_bid(obk, side)
                R[f"pre_open_{side.lower()}_px_minus_side_bid"] = r6(D(str(lg[0][1])) - b_)
            else:
                R[f"pre_open_{side.lower()}_px_minus_side_bid"] = None
    else:
        R["pre_open_up_px_minus_side_bid"] = None
        R["pre_open_down_px_minus_side_bid"] = None

    # ---- POST: first fill -------------------------------------------------
    ff = fill_events[0] if fill_events else None
    srows = step_rows

    def row_at_or_before(t):
        best = None
        for r in srows:
            if r["t"] <= t + 1e-9:
                best = r
        return best

    def row_book_at_or_after(t):
        for r in srows:
            if r["t"] >= t - 1e-9 and r["bid"] is not None and r["ask"] is not None:
                return r
        return None

    R["post_has_fill"] = ff is not None
    if ff:
        s1 = ff["side"]
        R["post_ff_side"] = s1
        R["post_ff_price"] = r6(ff["px"])
        R["post_ff_qty"] = r6(ff["qty"])
        R["post_ff_t_est"] = r6(ff["t_est"])
        R["post_ff_t_source"] = ff["t_src"]
        R["post_ff_t_reported_step"] = r6(ff["t_reported"])
        R["post_ff_t_prev_step"] = r6(ff["t_prev_step"])
        R["post_ff_after_open_s"] = r6(ff["t_est"] - fl(R["pre_open_t_in_window_s"])) \
            if R["pre_open_t_in_window_s"] is not None else None
        oo = {l[3] for l in legs}
        R["post_ff_is_opening_order"] = ff["oid"] in oo
        vo = vorders.get(ff["oid"]) or {}
        R["post_ff_order_post_only"] = vo.get("post_only")
        R["post_ff_order_limit_price"] = r6(vo.get("price"))
        same = [e for e in fill_events if e["step"] == ff["step"]]
        sides_same = {e["side"] for e in same}
        R["post_ff_step_sides"] = "+".join(sorted(sides_same))
        R["post_ff_both_sides_same_step"] = len(sides_same) == 2
        R["post_ff_only_leg_in_step"] = len(same) == 1
        rb = row_at_or_before(ff["t_est"])
        # state knowable at fill time: last step at/before the fill; if that
        # step has no p_up fall back to the reporting step
        p_src = "STEP_AT_OR_BEFORE_FILL"
        pu_ = rb["p_up"] if rb else None
        if pu_ is None:
            pu_ = srows[ff["step"]]["p_up"]
            p_src = "REPORTING_STEP" if pu_ is not None else None
        R["post_ff_p_up"] = r6(pu_)
        R["post_ff_p_up_source"] = p_src
        R["post_ff_z"] = r6(phi_inv(pu_))
        R["post_ff_p_filled_side"] = r6(pu_ if s1 == "UP" else (1 - pu_)) \
            if pu_ is not None else None
        R["post_ff_up_mid"] = r6(rb["up_mid"]) if rb else None
        R["post_ff_up_mid_step_t"] = r6(rb["t"]) if rb else None
        R["post_ff_side_mid"] = r6(side_mid(rb["_bk"], s1)) if rb else None
        for h in HORIZONS:
            tgt = ff["t_est"] + h
            r = row_book_at_or_after(tgt)
            if r is None or r["t"] > 300.0 + 5:
                R[f"post_ff_markout_{h}s"] = None
                R[f"post_ff_markout_{h}s_lag"] = None
            else:
                R[f"post_ff_markout_{h}s"] = r6(side_mid(r["_bk"], s1) - ff["px"])
                R[f"post_ff_markout_{h}s_lag"] = r6(r["t"] - tgt)
    else:
        for k in ("side", "price", "qty", "t_est", "t_source", "t_reported_step",
                  "t_prev_step", "after_open_s", "is_opening_order",
                  "order_post_only", "order_limit_price", "step_sides",
                  "both_sides_same_step", "only_leg_in_step", "p_up",
                  "p_up_source", "z", "p_filled_side", "up_mid",
                  "up_mid_step_t", "side_mid"):
            R[f"post_ff_{k}"] = None
        for h in HORIZONS:
            R[f"post_ff_markout_{h}s"] = None
            R[f"post_ff_markout_{h}s_lag"] = None

    # ---- POST: accumulation ------------------------------------------------
    if ff:
        s1 = ff["side"]
        s2 = other(s1)
        opp = next((e for e in fill_events if e["side"] == s2), None)
        R["post_acc_first_opp_fill_t_est"] = r6(opp["t_est"]) if opp else None
        R["post_acc_first_opp_fill_t_reported"] = r6(opp["t_reported"]) if opp else None
        R["post_acc_first_opp_fill_after_ff_s"] = r6(opp["t_est"] - ff["t_est"]) \
            if opp else None
        R["post_acc_first_opp_fill_price"] = r6(opp["px"]) if opp else None
        if opp:
            # inventory of s1 just before the opposite fill
            before = next((e for e in reversed(fill_events[:fill_events.index(opp)])
                           ), None)
            q1, c1 = before["inv_after"][s1] if before else (ZERO, ZERO)
            avg1 = c1 / q1 if q1 > 0 else None
            R["post_acc_first_match_qty"] = r6(min(q1, opp["qty"]))
            R["post_acc_first_match_pair_cost"] = r6(avg1 + opp["px"]) \
                if avg1 is not None else None
            R["post_acc_first_side_qty_at_opp_fill"] = r6(q1)
        else:
            R["post_acc_first_match_qty"] = None
            R["post_acc_first_match_pair_cost"] = None
            R["post_acc_first_side_qty_at_opp_fill"] = None
        R["post_acc_opp_qty_filled"] = r6(v_q[s2])
        R["post_acc_first_side_qty_final"] = r6(v_q[s1])
    else:
        for k in ("first_opp_fill_t_est", "first_opp_fill_t_reported",
                  "first_opp_fill_after_ff_s", "first_opp_fill_price",
                  "first_match_qty", "first_match_pair_cost",
                  "first_side_qty_at_opp_fill", "opp_qty_filled",
                  "first_side_qty_final"):
            R[f"post_acc_{k}"] = None
    for s in ("UP", "DOWN"):
        R[f"post_acc_q_{s.lower()}"] = r6(v_q[s])
        R[f"post_acc_cost_{s.lower()}"] = r6(v_c[s])
        R[f"post_acc_avg_{s.lower()}"] = r6(v_c[s] / v_q[s]) if v_q[s] > 0 else None
    mq = min(v_q["UP"], v_q["DOWN"])
    R["post_acc_matched_qty"] = r6(mq)
    if mq > 0:
        au, ad = v_c["UP"] / v_q["UP"], v_c["DOWN"] / v_q["DOWN"]
        mp = mq * (ONE - au - ad)
        R["post_acc_matched_pair_cost"] = r6(au + ad)
        R["post_acc_matched_pair_pnl"] = r6(mp)
    else:
        mp = ZERO
        R["post_acc_matched_pair_cost"] = None
        R["post_acc_matched_pair_pnl"] = 0.0
    R["post_acc_residual_qty"] = r6(abs(v_q["UP"] - v_q["DOWN"]))
    R["post_acc_residual_side"] = (None if v_q["UP"] == v_q["DOWN"] else
                                   ("UP" if v_q["UP"] > v_q["DOWN"] else "DOWN"))
    R["post_acc_residual_pnl"] = r6(pnl_venue - mp) if pnl_venue is not None else None
    R["post_acc_capital_usd"] = r6(v_c["UP"] + v_c["DOWN"])
    # win-win path (over STEP-reported inventory)
    inpos = [r for r in srows if r["min_payoff"] is not None]
    ww = [r for r in inpos if r["win_win"]]
    R["post_ww_any"] = bool(ww)
    R["post_ww_first_t"] = r6(ww[0]["t"]) if ww else None
    R["post_ww_n_steps"] = len(ww)
    R["post_ww_n_steps_in_position"] = len(inpos)
    R["post_ww_max_min_payoff"] = r6(max(r["min_payoff"] for r in inpos)) if inpos else None
    R["post_ww_max_min_payoff_t"] = r6(max(inpos, key=lambda r: r["min_payoff"])["t"]) \
        if inpos else None
    cf = v_c["UP"] + v_c["DOWN"]
    R["post_ww_final_min_payoff"] = r6(min(v_q["UP"] - cf, v_q["DOWN"] - cf)) \
        if (v_q["UP"] > 0 or v_q["DOWN"] > 0) else None
    R["post_ww_final_win_win"] = bool((v_q["UP"] > 0 or v_q["DOWN"] > 0)
                                      and min(v_q["UP"] - cf, v_q["DOWN"] - cf) >= 0)
    # lock damage: fills after the first win-win step that lowered min payoff
    if ww:
        t0 = ww[0]["step"]
        later = [r for r in inpos if r["step"] >= t0]
        runmax = None
        maxdrop = ZERO
        n_red = 0
        prevmin = None
        for r in later:
            if prevmin is not None and r["min_payoff"] < prevmin:
                n_red += 1
            runmax = r["min_payoff"] if runmax is None else max(runmax, r["min_payoff"])
            maxdrop = max(maxdrop, runmax - r["min_payoff"])
            prevmin = r["min_payoff"]
        R["post_ww_lock_reduced_later"] = n_red > 0
        R["post_ww_n_reducing_steps_after_lock"] = n_red
        R["post_ww_max_drop_after_lock"] = r6(maxdrop)
        R["post_ww_lock_broken"] = any(r["min_payoff"] < 0 for r in later)
    else:
        R["post_ww_lock_reduced_later"] = None
        R["post_ww_n_reducing_steps_after_lock"] = None
        R["post_ww_max_drop_after_lock"] = None
        R["post_ww_lock_broken"] = None

    # ---- POST: executable opposite opportunity after first fill -------------
    keys_opp = ("taker_min_pair_cost", "taker_min_pair_cost_t", "taker_min_depth",
                "taker_min_pair_cost_ffpx", "taker_first_le_096_t",
                "taker_first_le_096_depth", "taker_first_le_100_t",
                "taker_first_le_100_depth", "taker_min_pair_cost_before_opp_fill",
                "taker_n_steps", "maker_min_pair_cost_MAKER_PRICE_ONLY",
                "maker_min_pair_cost_t_MAKER_PRICE_ONLY",
                "maker_first_le_096_t_MAKER_PRICE_ONLY",
                "maker_pair_cost_at_ff_report_MAKER_PRICE_ONLY",
                "taker_pair_cost_at_ff_report")
    for k in keys_opp:
        R[f"post_opp_{k}"] = None
    if ff:
        s1, s2 = ff["side"], other(ff["side"])
        opp = next((e for e in fill_events if e["side"] == s2), None)
        best = None
        best_ff = None
        bmk = None
        before_opp = None
        n = 0
        for r in srows[ff["step"]:]:
            q1, c1 = r[f"q_{s1.lower()}"], r[f"cost_{s1.lower()}"]
            if q1 <= 0:
                continue
            avg1 = c1 / q1
            a, depth = side_ask(r["_bk"], s2)
            mb, _ = side_bid(r["_bk"], s2)
            if r["step"] == ff["step"]:
                R["post_opp_taker_pair_cost_at_ff_report"] = r6(avg1 + a) \
                    if a is not None else None
                R["post_opp_maker_pair_cost_at_ff_report_MAKER_PRICE_ONLY"] = \
                    r6(avg1 + mb) if mb is not None else None
            if mb is not None and (bmk is None or avg1 + mb < bmk[0]):
                bmk = (avg1 + mb, r["t"])
            if mb is not None and avg1 + mb <= D("0.96") and \
                    R["post_opp_maker_first_le_096_t_MAKER_PRICE_ONLY"] is None:
                R["post_opp_maker_first_le_096_t_MAKER_PRICE_ONLY"] = r6(r["t"])
            if a is None or not (ZERO < a < ONE):
                continue
            n += 1
            pc = avg1 + a
            if best is None or pc < best[0]:
                best = (pc, r["t"], depth)
            pcf = ff["px"] + a
            if best_ff is None or pcf < best_ff:
                best_ff = pcf
            if (opp is None or r["step"] < opp["step"]) and \
                    (before_opp is None or pc < before_opp):
                before_opp = pc
            if pc <= D("0.96") and R["post_opp_taker_first_le_096_t"] is None:
                R["post_opp_taker_first_le_096_t"] = r6(r["t"])
                R["post_opp_taker_first_le_096_depth"] = r6(depth)
            if pc <= ONE and R["post_opp_taker_first_le_100_t"] is None:
                R["post_opp_taker_first_le_100_t"] = r6(r["t"])
                R["post_opp_taker_first_le_100_depth"] = r6(depth)
        R["post_opp_taker_n_steps"] = n
        if best:
            R["post_opp_taker_min_pair_cost"] = r6(best[0])
            R["post_opp_taker_min_pair_cost_t"] = r6(best[1])
            R["post_opp_taker_min_depth"] = r6(best[2])
        R["post_opp_taker_min_pair_cost_ffpx"] = r6(best_ff)
        R["post_opp_taker_min_pair_cost_before_opp_fill"] = r6(before_opp)
        if bmk:
            R["post_opp_maker_min_pair_cost_MAKER_PRICE_ONLY"] = r6(bmk[0])
            R["post_opp_maker_min_pair_cost_t_MAKER_PRICE_ONLY"] = r6(bmk[1])

    # ---- POST: orders ---------------------------------------------------------
    for s in ("UP", "DOWN"):
        sl = s.lower()
        R[f"post_ord_placed_{sl}"] = sum(1 for p in placed_all if p["side"] == s)
        R[f"post_ord_filled_{sl}"] = sum(1 for o in vorders.values()
                                         if o["side"] == s and o["filled"] > 0)
        R[f"post_ord_cancelled_{sl}"] = sum(
            1 for o in vorders.values() if o["side"] == s
            and o["state"] == "ORDER_STATE_CANCELED")
        R[f"post_ord_rejected_{sl}"] = sum(
            1 for o in vorders.values() if o["side"] == s
            and o["state"] == "ORDER_STATE_REJECTED")
        R[f"post_ord_taker_fills_{sl}"] = sum(
            1 for o in vorders.values() if o["side"] == s and o["filled"] > 0
            and o["post_only"] is False)
    R["post_ord_submitted_report"] = rep.get("submitted")
    R["post_ord_filled_orders_report"] = rep.get("filled_orders")
    R["post_ord_cancelled_report"] = rep.get("cancelled")
    R["post_ord_step_cancel_ids"] = len(stepped_cancel_ids)
    rec = [p for p in placed_all if str(p["why"] or "").startswith("RECOVERY")]
    R["post_ord_recovery_orders"] = len(rec)
    R["post_ord_has_recovery"] = bool(rec)
    R["post_ord_recovery_filled"] = sum(1 for p in rec
                                        if (vorders.get(p["oid"]) or {}).get(
                                            "filled", ZERO) > 0)
    R["post_ord_placed_not_in_report"] = sum(1 for p in placed_all
                                             if p["oid"] not in vorders)
    R["post_ord_why_counts"] = json.dumps(dict(collections.Counter(
        p["why"] for p in placed_all)), sort_keys=True)
    R["id_notes"] = ";".join(sorted(set(notes))) or None

    # finalise step rows (to serialisable)
    out_steps = []
    for r in step_rows:
        rr = {k: v for k, v in r.items() if k != "_bk"}
        for k, v in list(rr.items()):
            if isinstance(v, D):
                rr[k] = r6(v)
        out_steps.append(rr)
    return R, out_steps, notes


# --------------------------------------------------------------------------
# column dictionary
# --------------------------------------------------------------------------
def column_dict(cols: List[str]) -> Dict[str, Dict[str, str]]:
    desc = {
        "id_slug": "market slug", "id_campaign": "date + first window of the "
        "experiment id (SESSION_REPORT.submission_budget.experiment)",
        "id_armed": "YES = every STEP armed; PARTIAL = some STEPs had "
        "arming_refusal TRANSPORT_NOT_ARMED (live only after arming)",
        "out_up_won": "gateway outcomePrices ['1','0'] -> True",
        "out_btc_move": "gateway settlementPrice - priceToBeat",
        "out_settled_pnl": "recomputed: qty(winning side) - total cost - venue "
        "fees. Qty = venue-confirmed filled_qty per order (SESSION_REPORT); "
        "cost = STEP-reported fill price for STEP-reported qty, venue avgPx "
        "(DOWN px = 1 - avgPx) for fills that landed after the last STEP",
        "out_settled_pnl_from_steps_only": "same arithmetic from STEP fills only "
        "(misses fills after the last STEP)",
        "out_settled_pnl_venue_avgpx": "same arithmetic with every order at "
        "venue avgPx",
        "out_account_service_settled_pnl_NETTED": "L5_LIVE_SETTLED "
        "settlement_pnl from the account service: venue-NETTED position only "
        "(matched pairs read as zero) -- not comparable, never reconciled",
        "out_lane_settled_pnl": "lane-reported settled P&L (priority: "
        "MIDWINDOW_SETTLEMENT, SESSION_REPORT settlement, metrics JSON, "
        "by_strategy payoff of winner, L5_LIVE_SETTLED)",
        "pre_open_p_up": "p_up at the STEP that sent the opening orders (often "
        "null: p_reason STRIKE_NOT_FETCHED_YET)",
        "pre_open_z": "Phi^-1(p_up) at open = vol-normalised strike distance",
        "pre_prev3_direction_changes": "changes of winner across prev3->prev2"
        "->prev1 (0..2)",
        "pre_prev3_strike_crossings": "sign changes of consecutive btc_move "
        "over prev4..prev1 (0..3)",
        "pre_first_p_up_t_in_window_s": "first STEP time with non-null p_up "
        "(feed property; value itself is not PRE unless <= open time)",
        "post_ff_t_est": "first fill time: venue lastTransactTime when the "
        "order completed in that STEP interval, else the reporting STEP time",
        "post_ff_markout_5s": "filled-side mid at first STEP >= t_fill+5s "
        "minus fill price (lag column = STEP t - target)",
        "post_ww_any": "min(payoff_up, payoff_down) >= 0 with inventory > 0 "
        "at any STEP (STEP-reported inventory)",
        "post_opp_taker_min_pair_cost": "min over STEPs (from the first-fill "
        "reporting STEP) of running avg cost of first side + opposite side's "
        "ask (DOWN ask = 1 - UP bid); executable top-of-book, not a fill",
        "post_opp_maker_min_pair_cost_MAKER_PRICE_ONLY": "same with the "
        "opposite side's best bid (where a maker would rest) - NOT a fill",
    }
    out = {}
    for c in cols:
        grp = c.split("_")[0]
        if c.startswith("post_"):
            grp = "post_" + c.split("_")[1]
        tag = "PRE" if c.startswith("pre_") else ("ID" if c.startswith("id_")
                                                  else "POST")
        out[c] = {"group": grp, "tag": tag, "desc": desc.get(c, "")}
    return out


# --------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--logs", nargs="*", default=DEFAULT_LOGS)
    ap.add_argument("--railway", nargs="*", default=DEFAULT_RAILWAY)
    ap.add_argument("--railway-list", default=DEFAULT_RAILWAY_LIST)
    ap.add_argument("--metrics", nargs="*", default=DEFAULT_METRICS)
    ap.add_argument("--gateway-cache", default=None)
    ap.add_argument("--no-fetch", action="store_true")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)

    paths: List[str] = []
    for pat in a.logs:
        paths += sorted(glob.glob(pat))
    if a.railway_list and os.path.exists(a.railway_list):
        paths += [l.strip() for l in open(a.railway_list) if l.strip()]
    for pat in a.railway:
        paths += sorted(glob.glob(pat))
    paths = [p for p in dict.fromkeys(paths) if os.path.exists(p)]
    events, per_file, problems = load_events(paths)
    W, mws_pnl, live_settled = organise(events)
    metrics = load_metrics(a.metrics)
    print(f"loaded {len(events)} unique events from {len(paths)} files",
          file=sys.stderr)

    # experiment -> first window (for campaign labels)
    first_by_exp: Dict[str, str] = {}
    for mk in sorted(W):
        for _, r in W[mk]["reports"]:
            e = (r.get("submission_budget") or {}).get("experiment")
            if e and (e not in first_by_exp or mk < first_by_exp[e]):
                if r.get("transport_armed") and W[mk]["steps"] and any(
                        b.get("placed") for _, b in W[mk]["steps"]):
                    first_by_exp[e] = mk

    live, excluded = [], []
    for mk in sorted(W):
        d = W[mk]
        st = [b for _, b in d["steps"]]
        reps = [b for _, b in d["reports"]]
        armed_rep = any(r.get("transport_armed") for r in reps)
        armed_placed = any(b.get("placed") and b.get("arming_refusal") !=
                           "TRANSPORT_NOT_ARMED" for b in st)
        any_placed = any(b.get("placed") for b in st)
        rep_activity = any((r.get("submitted") or 0) > 0 or
                           (r.get("filled_orders") or 0) > 0 for r in reps)
        if not reps:
            if st:
                excluded.append((mk, "NO_SESSION_REPORT_YET (in progress / "
                                 "report not exported)", len(st)))
            continue
        if not st:
            if armed_rep and rep_activity:
                excluded.append((mk, "ARMED_REPORT_BUT_NO_STEP_RECORDS", 0))
            continue
        if not armed_rep:
            if any_placed or rep_activity:
                excluded.append((mk, "REPORT_transport_armed_false", len(st)))
            continue
        if not armed_placed:
            if any_placed or rep_activity:
                excluded.append((mk, "NO_ARMED_STEP_PLACED_ORDERS", len(st)))
            continue
        live.append(mk)

    cache = a.gateway_cache or os.path.join(a.out, "gateway_cache.json")
    gw = Gateway(cache, fetch=not a.no_fetch)
    rows, steps_all = [], []
    allnotes = {}
    for mk in live:
        R, srows, notes = build_window(mk, W[mk], gw, mws_pnl, live_settled,
                                       metrics, first_by_exp)
        rows.append(R)
        steps_all += srows
        if notes:
            allnotes[mk] = notes
    gw.save()

    cols = list(rows[0].keys()) if rows else []
    for r in rows:
        for k in r:
            if k not in cols:
                cols.append(k)
    with open(os.path.join(a.out, "windows.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in cols})
    scols = ["slug", "step", "t", "utc", "armed", "action", "why", "bid", "ask",
             "bid_shares", "ask_shares", "book_updates", "stream_age_s", "up_mid",
             "p_up", "p_reason", "q_up", "cost_up", "q_down", "cost_down",
             "payoff_up", "payoff_down", "min_payoff", "win_win", "placed",
             "fills", "cancelled"]
    with gzip.open(os.path.join(a.out, "steps.csv.gz"), "wt", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=scols)
        w.writeheader()
        for r in steps_all:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in scols})

    # ---- summary ----------------------------------------------------------
    def s(vals):
        return round(sum(v for v in vals if v is not None), 6)
    by_c = collections.OrderedDict()
    for r in rows:
        c = by_c.setdefault(r["id_campaign"], {"windows": 0, "with_fill": 0,
                                               "settled_recomputed": [],
                                               "lane": [], "ww_any": 0,
                                               "partial_armed": 0})
        c["windows"] += 1
        c["with_fill"] += 1 if r["post_has_fill"] else 0
        c["settled_recomputed"].append(r["out_settled_pnl"])
        c["lane"].append(r["out_lane_settled_pnl"])
        c["ww_any"] += 1 if r["post_ww_any"] else 0
        c["partial_armed"] += 1 if r["id_armed"] == "PARTIAL" else 0
    for k, c in by_c.items():
        c["lane_missing"] = sum(1 for v in c["lane"] if v is None)
        c["settled_recomputed"] = s(c["settled_recomputed"])
        c["lane_settled_reported"] = s(c.pop("lane"))
    both = [r for r in rows if r["out_lane_settled_pnl"] is not None
            and r["out_settled_pnl"] is not None]
    summary = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "files": {p: {"l5_lines": n, "new_unique": u}
                  for p, (n, u) in per_file.items()},
        "parse_problems": dict(problems),
        "n_unique_events": len(events),
        "n_live_windows": len(rows),
        "by_campaign": by_c,
        "totals": {
            "settled_recomputed_all": s(r["out_settled_pnl"] for r in rows),
            "lane_reported_all_available": s(r["out_lane_settled_pnl"] for r in rows),
            "n_windows_with_lane_value": len(both),
            "settled_recomputed_on_lane_windows": s(r["out_settled_pnl"] for r in both),
            "lane_reported_on_lane_windows": s(r["out_lane_settled_pnl"] for r in both),
            "windows_win_win_any": sum(1 for r in rows if r["post_ww_any"]),
            "windows_win_win_final": sum(1 for r in rows if r["post_ww_final_win_win"]),
            "windows_with_fill": sum(1 for r in rows if r["post_has_fill"]),
            "open_p_up_available": sum(1 for r in rows if r["pre_open_p_up_available"]),
        },
        "settled_mismatches": [
            {"slug": r["id_slug"], "recomputed": r["out_settled_pnl"],
             "from_steps_only": r["out_settled_pnl_from_steps_only"], "venue_avgpx": r["out_settled_pnl_venue_avgpx"], "lane": r["out_lane_settled_pnl"],
             "detail": r["out_settled_mismatch_detail"]}
            for r in rows if r["out_settled_mismatch"]],
        "inventory_mismatches": [
            {"slug": r["id_slug"],
             "steps_eq_final": r["out_inventory_steps_eq_final"],
             "final_eq_lane_reconcile": r["out_inventory_final_eq_lane_reconcile"]}
            for r in rows if not (r["out_inventory_steps_eq_final"]
                                  and r["out_inventory_final_eq_lane_reconcile"])],
        "window_notes": allnotes,
        "excluded": [{"slug": m, "reason": why, "n_steps": n}
                     for m, why, n in excluded],
        "gateway": {"cache": cache, "fetched_this_run": gw.n_fetched,
                    "errors": gw.errors},
    }
    with open(os.path.join(a.out, "summary.json"), "w") as fh:
        json.dump(summary, fh, indent=1, default=str)
    with open(os.path.join(a.out, "windows.json"), "w") as fh:
        json.dump({"labels": "settled = settlement arithmetic on venue-confirmed "
                   "fills minus venue fees; opportunity columns are top-of-book "
                   "prices, not fills; MAKER_PRICE_ONLY is not a fill",
                   "columns": column_dict(cols), "windows": rows}, fh, indent=1,
                  default=str)
    print(json.dumps({"n_live_windows": len(rows), "by_campaign": by_c,
                      "totals": summary["totals"],
                      "n_settled_mismatches": len(summary["settled_mismatches"]),
                      "n_excluded": len(excluded)}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
