#!/usr/bin/env python3
"""Keyless, read-only prospective sampler for the PMUS_EDGE_TAKER entry rule.

For the currently LIVE PMUS sports moneylines (cbb, cfb, nba, nhl, atp, wta,
itf) that map to an international Polymarket market, poll both public books
(PMUS gateway /v1/markets/{slug}/book and CLOB /book) every CYCLE seconds and
evaluate the executor's FROZEN default entry rule (EDGE_TAKER_CFG defaults in
src/pmus_sports_two_sided.py at 09425965d) on each sample:

  fair  = intl mid; band half-width = intl half-spread + 0.005 + 0.001 x age
          (src/pmus_sports_live_fair.combine, intl only); usable iff
          hi - lo <= 0.05, intl spread <= 0.06 and age <= 10 s (_et_fair);
  side  = YES (buy at ask) or NO (buy at 1 - bid);
  q0    = min(2, 1 / ask) floored to 0.01;
  fee   = src.pmus_fees.taker_fee_order (theta 0.0695, banker's per fill);
  edge  = side fair - ask - fee/contract >= 3c (US) / 2c (tennis);
  rt    = (bid + 0.6 (fair - mid) - 0.005) - ask - entry fee - exit fee
          >= 0.005.

An "entry" is counted when the rule passes on a market that has had no
counted entry in the previous HOLD_S seconds (one position at a time,
the replay's ~30 s hold). NOTHING here places, previews or cancels an
order; no credential is read. Output: JSONL samples + a summary JSON.

Usage: et_prospective_sampler.py OUT_DIR MINUTES [MAX_MARKETS]
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from decimal import Decimal as D, ROUND_DOWN

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from src import pmus_fees as FEES  # noqa: E402

GW = "https://gateway.polymarket.us"
GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"
LEAGUES = ("cbb", "cfb", "nba", "nhl", "atp", "wta")
US = ("nba", "nfl", "nhl", "mlb", "cfb", "cbb", "wnba")
TENNIS = ("atp", "wta", "itfme", "itfwo")
CYCLE = float(os.getenv("ET_SAMPLER_CYCLE_S", "4"))
HOLD_S = 30.0
UA = {"User-Agent": "research-sampler/1.0"}


def gj(url: str, timeout: float = 8.0):
    req = urllib.request.Request(url, headers=UA)
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = json.loads(r.read().decode())
    return body, time.time() - t0


def live_markets(max_n: int):
    out = []
    for lg in LEAGUES:
        try:
            d, _ = gj(f"{GW}/v2/leagues/{lg}/events?limit=200", 20)
        except Exception:                                 # noqa: BLE001
            continue
        for e in d.get("events") or []:
            if not e.get("live") or e.get("ended") or e.get("closed"):
                continue
            for m in e.get("markets") or []:
                s = str(m.get("slug") or "")
                if s.startswith("aec-") and m.get("active") and \
                        not m.get("closed") and \
                        m.get("marketType") == "moneyline":
                    out.append((lg, s, m))
    return out[:max_n * 3]


def yes_names(m):
    names = []
    po = m.get("outcomes")
    if isinstance(po, str):
        try:
            po = json.loads(po)
        except ValueError:
            po = None
    if po:
        names.append(str(po[0]))
    for sd in m.get("marketSides") or []:
        if sd.get("long"):
            names.append(str(sd.get("description") or ""))
            tm = sd.get("team") or {}
            for k in ("name", "safeName", "alias", "abbreviation"):
                if tm.get(k):
                    names.append(str(tm[k]))
    return [" ".join(n.lower().split()) for n in names if n]


def intl_token(slug: str, m) -> str | None:
    base = slug[4:]
    try:
        rows, _ = gj(f"{GAMMA}/markets?slug={base}")
    except Exception:                                     # noqa: BLE001
        return None
    if not rows:
        return None
    r = rows[0]
    try:
        outs = json.loads(r.get("outcomes") or "[]")
        toks = json.loads(r.get("clobTokenIds") or "[]")
    except ValueError:
        return None
    if len(outs) != 2 or len(toks) != 2:
        return None
    yn = yes_names(m)
    o0, o1 = " ".join(outs[0].lower().split()), " ".join(outs[1].lower().split())
    hit0 = any(n and (n in o0 or o0 in n) for n in yn)
    hit1 = any(n and (n in o1 or o1 in n) for n in yn)
    if hit0 and not hit1:
        return str(toks[0])
    return None                      # reversed / ambiguous: refuse


def pm_top(slug: str):
    d, lat = gj(f"{GW}/v1/markets/{slug}/book")
    md = d.get("marketData") or {}
    bids = [(D(x["px"]["value"]), D(str(x["qty"]))) for x in md.get("bids") or []]
    asks = [(D(x["px"]["value"]), D(str(x["qty"]))) for x in md.get("offers") or []]
    if not bids or not asks:
        return None, lat
    b = max(bids, key=lambda x: x[0])
    a = min(asks, key=lambda x: x[0])
    return {"bid": b[0], "bid_qty": b[1], "ask": a[0], "ask_qty": a[1]}, lat


def intl_top(tok: str):
    d, lat = gj(f"{CLOB}/book?token_id={tok}")
    obs = time.time()
    bids = [(D(x["price"]), D(x["size"])) for x in d.get("bids") or [] if D(x["size"]) > 0]
    asks = [(D(x["price"]), D(x["size"])) for x in d.get("asks") or [] if D(x["size"]) > 0]
    if not bids or not asks:
        return None, lat
    ts = float(d.get("timestamp") or 0)
    ts = ts / 1000.0 if ts > 1e11 else ts
    return {"bid": max(b for b, _ in bids), "ask": min(a for a, _ in asks),
            "exchange_ts": ts, "observed": obs}, lat


def fee_pc(px: D, q: D) -> D:
    if q <= 0:
        return D(0)
    return sum(FEES.taker_fee_order([(px, q)]), D(0)) / q


def decide(lg: str, pm, it, age_s: float):
    """The executor's frozen default entry rule; returns a dict."""
    thr = D("0.03") if lg in US else D("0.02") if lg in TENNIS else None
    sp = it["ask"] - it["bid"]
    if sp > D("0.06") or age_s > 10:
        return {"usable": False, "why": "intl_spread_or_age"}
    p = (it["ask"] + it["bid"]) / 2
    half = sp / 2 + D("0.005") + D("0.001") * D(str(round(age_s, 1)))
    if 2 * half > D("0.05"):
        return {"usable": False, "why": "band_gt_5c", "band": str(2 * half)}
    bid, ask = pm["bid"], pm["ask"]
    best = None
    for side in ("YES", "NO"):
        ax = ask if side == "YES" else 1 - bid
        bx = bid if side == "YES" else 1 - ask
        if not (D(0) < bx < ax < 1):
            continue
        f = p if side == "YES" else 1 - p
        q0 = min(D(2), D(1) / ax).quantize(D("0.01"), rounding=ROUND_DOWN)
        fee = fee_pc(ax, q0)
        e = f - ax - fee
        mid = (ax + bx) / 2
        xb = min(D("0.99"), bx + D("0.6") * (f - mid) - D("0.005"))
        xfee = fee_pc(xb, q0) if xb > 0 else D(0)
        rt = xb - ax - fee - xfee
        dq = (pm["ask_qty"], pm["bid_qty"]) if side == "YES" else \
            (pm["bid_qty"], pm["ask_qty"])
        if best is None or rt > best["rt"]:
            best = {"side": side, "edge": e, "rt": rt, "ax": ax, "q0": q0,
                    "fee_pc": fee, "depth_entry": dq[0], "depth_exit": dq[1]}
    if best is None:
        return {"usable": True, "why": "no_side"}
    ok = thr is not None and best["edge"] >= thr and best["rt"] >= D("0.005")
    return {"usable": True, "ok": ok, **{k: str(v) for k, v in best.items()}}


def main():
    out_dir, minutes = sys.argv[1], float(sys.argv[2])
    max_n = int(sys.argv[3]) if len(sys.argv) > 3 else 10
    os.makedirs(out_dir, exist_ok=True)
    cands = live_markets(max_n)
    mk = []
    for lg, s, m in cands:
        tok = intl_token(s, m)
        if tok:
            mk.append((lg, s, tok))
        if len(mk) >= max_n:
            break
    meta = {"started": time.time(), "markets": mk, "cycle_s": CYCLE,
            "candidates_live": len(cands)}
    fh = open(os.path.join(out_dir, "samples.jsonl"), "a")
    last_entry = {}
    prev_intl = {}
    stats = {"samples": 0, "usable": 0, "entries": 0, "by_market": {},
             "pm_lat": [], "intl_lat": [], "intl_unchanged_age": [],
             "intl_changed_exch_age": [], "errors": 0, "edges": []}
    end = time.time() + minutes * 60
    while time.time() < end:
        t_cycle = time.time()
        for lg, s, tok in mk:
            try:
                pm, l1 = pm_top(s)
                it, l2 = intl_top(tok)
            except Exception:                             # noqa: BLE001
                stats["errors"] += 1
                continue
            if pm is None or it is None:
                continue
            stats["pm_lat"].append(l1)
            stats["intl_lat"].append(l2)
            pv = prev_intl.get(tok)
            if pv and pv["bid"] == it["bid"] and pv["ask"] == it["ask"]:
                age = 0.0              # re-confirmed current at observation
                stats["intl_unchanged_age"].append(it["observed"] - it["exchange_ts"])
            else:
                age = max(0.0, it["observed"] - it["exchange_ts"]) if it["exchange_ts"] else 0.0
                stats["intl_changed_exch_age"].append(age)
            prev_intl[tok] = it
            dec = decide(lg, pm, it, min(age, 30.0))
            stats["samples"] += 1
            bm = stats["by_market"].setdefault(s, {"samples": 0, "usable": 0,
                                                   "entries": 0, "max_edge": None})
            bm["samples"] += 1
            row = {"t": round(time.time(), 2), "lg": lg, "slug": s,
                   "pm": {k: str(v) for k, v in pm.items()},
                   "intl": {k: str(v) for k, v in it.items()},
                   "age_s": round(age, 2), "dec": dec}
            if dec.get("usable"):
                stats["usable"] += 1
                bm["usable"] += 1
                if "edge" in dec:
                    e = float(dec["edge"])
                    stats["edges"].append(e)
                    bm["max_edge"] = e if bm["max_edge"] is None else max(bm["max_edge"], e)
                if dec.get("ok") and time.time() - last_entry.get(s, 0) >= HOLD_S:
                    last_entry[s] = time.time()
                    stats["entries"] += 1
                    bm["entries"] += 1
                    row["entry"] = True
            fh.write(json.dumps(row) + "\n")
        fh.flush()
        time.sleep(max(0.0, CYCLE - (time.time() - t_cycle)))
    meta["ended"] = time.time()

    def pct(xs, q):
        xs = sorted(xs)
        return None if not xs else round(xs[min(len(xs) - 1, int(q * len(xs)))], 3)
    summ = {k: v for k, v in stats.items() if not isinstance(v, list)}
    for k in ("pm_lat", "intl_lat", "intl_unchanged_age", "intl_changed_exch_age", "edges"):
        summ[k] = {"n": len(stats[k]), "p50": pct(stats[k], .5),
                   "p90": pct(stats[k], .9), "max": pct(stats[k], 1.0)}
    hrs = (meta["ended"] - meta["started"]) / 3600 * max(1, len(mk))
    summ["market_hours"] = round(hrs, 3)
    summ["entries_per_market_hour"] = round(stats["entries"] / hrs, 3) if hrs else None
    json.dump({"meta": meta, "summary": summ}, open(os.path.join(out_dir, "summary.json"), "w"), indent=1, default=str)
    print(json.dumps(summ, default=str)[:3000])


if __name__ == "__main__":
    main()
