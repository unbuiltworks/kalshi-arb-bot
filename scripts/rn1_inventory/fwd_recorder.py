#!/usr/bin/env python3
"""Keyless, read-only forward recorder for the RN1 inventory / intl-fair maker study.

HELD-OUT DATA SOURCE. Records, for currently LIVE PMUS sports moneylines that map to an
international Polymarket market (same mapping rule as scripts/intl_lead/et_prospective_sampler.py:
refuse reversed/ambiguous outcome order):

  PMUS   GET gateway.polymarket.us/v1/markets/{slug}/book  -> top 5 levels per side + stats
         (cumulative sharesTraded, lastTradePx/Qty/SetTime, state, transactTime)
  intl   GET clob.polymarket.com/book?token_id=...         -> top 5 levels per side + timestamp

A single global limiter keeps the request rate <= RATE (default 1.8 req/s). Markets are
re-discovered every REDISCOVER_S; at most MAX_N are recorded at once (oldest-live kept).
NOTHING here places, previews or cancels an order; no credential is read; generic user agent.

Usage: fwd_recorder.py OUT_DIR HOURS [MAX_N]
Output: OUT_DIR/tape.jsonl (one row per market sample), OUT_DIR/markets.jsonl (discovery log).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "intl_lead"))
import et_prospective_sampler as S  # noqa: E402  (reuse live_markets / intl_token mapping)

GW, CLOB = S.GW, S.CLOB
RATE = float(os.getenv("RN1INV_RATE", "1.8"))
REDISCOVER_S = 900.0
S.LEAGUES = ("cbb", "cfb", "nba", "nhl", "nfl", "atp", "wta")
_last = [0.0]


def gj(url, timeout=10.0):
    gap = 1.0 / RATE
    w = _last[0] + gap - time.time()
    if w > 0:
        time.sleep(w)
    _last[0] = time.time()
    req = urllib.request.Request(url, headers=S.UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


S.gj = lambda url, timeout=8.0: (gj(url, timeout), 0.0)  # discovery/mapping share the limiter


def lv(rows, k_px, k_q, rev):
    out = []
    for x in rows or []:
        px = x[k_px]["value"] if isinstance(x[k_px], dict) else x[k_px]
        q = x[k_q]
        if float(q) > 0:
            out.append([float(px), float(q)])
    out.sort(key=lambda r: -r[0] if rev else r[0])
    return out[:5]


def pm_book(slug):
    d = gj(f"{GW}/v1/markets/{slug}/book")
    md = d.get("marketData") or {}
    st = md.get("stats") or {}

    def v(x):
        return x.get("value") if isinstance(x, dict) else x
    return {"b": lv(md.get("bids"), "px", "qty", True), "a": lv(md.get("offers"), "px", "qty", False),
            "state": md.get("state"), "vol": st.get("sharesTraded"), "ltp": v(st.get("lastTradePx")),
            "ltq": st.get("lastTradeQty"), "ltt": st.get("lastTradeSetTime"), "tt": md.get("transactTime")}


def intl_book(tok):
    d = gj(f"{CLOB}/book?token_id={tok}")
    obs = time.time()
    ts = float(d.get("timestamp") or 0)
    ts = ts / 1000.0 if ts > 1e11 else ts
    return {"b": lv(d.get("bids"), "price", "size", True), "a": lv(d.get("asks"), "price", "size", False),
            "ts": ts, "obs": round(obs, 3)}


def main():
    out_dir, hours = sys.argv[1], float(sys.argv[2])
    max_n = int(sys.argv[3]) if len(sys.argv) > 3 else 6
    os.makedirs(out_dir, exist_ok=True)
    tape = open(os.path.join(out_dir, "tape.jsonl"), "a")
    mlog = open(os.path.join(out_dir, "markets.jsonl"), "a")
    mapped = {}            # slug -> (lg, tok) ; mapping cache (None = refused)
    active = []            # [(lg, slug, tok)]
    end = time.time() + hours * 3600
    next_disc = 0.0
    while time.time() < end:
        if time.time() >= next_disc:
            try:
                cands = S.live_markets(50)
            except Exception as e:                       # noqa: BLE001
                cands = []
                mlog.write(json.dumps({"t": time.time(), "err": str(e)[:120]}) + "\n")
            live = {s for _, s, _ in cands}
            active = [a for a in active if a[1] in live]
            for lg, s, m in cands:
                if len(active) >= max_n:
                    break
                if any(a[1] == s for a in active):
                    continue
                if s not in mapped:
                    try:
                        tok = S.intl_token(s, m)
                    except Exception:                     # noqa: BLE001
                        tok = None
                    mapped[s] = tok
                    mlog.write(json.dumps({"t": time.time(), "lg": lg, "slug": s, "tok": tok,
                                           "start": m.get("gameStartTime") or m.get("startTime")}) + "\n")
                if mapped[s]:
                    active.append((lg, s, mapped[s]))
            mlog.write(json.dumps({"t": time.time(), "active": [a[1] for a in active],
                                   "live_cands": len(cands)}) + "\n")
            mlog.flush()
            next_disc = time.time() + REDISCOVER_S
            if not active:
                time.sleep(60)
                next_disc = time.time()
                continue
        for lg, s, tok in list(active):
            try:
                pm = pm_book(s)
                t_pm = time.time()
                it = intl_book(tok)
            except Exception as e:                        # noqa: BLE001
                tape.write(json.dumps({"t": round(time.time(), 2), "slug": s, "err": str(e)[:80]}) + "\n")
                continue
            tape.write(json.dumps({"t": round(t_pm, 2), "lg": lg, "slug": s, "pm": pm, "intl": it}) + "\n")
            bb = pm["b"][0][0] if pm["b"] else 0.0
            aa = pm["a"][0][0] if pm["a"] else 1.0
            if pm.get("state") not in (None, "MARKET_STATE_OPEN") or bb >= 0.97 or aa <= 0.03:
                active = [a for a in active if a[1] != s]       # closed or decided: free the slot
                mapped[s] = None
                next_disc = min(next_disc, time.time() + 30)
        tape.flush()


if __name__ == "__main__":
    main()
