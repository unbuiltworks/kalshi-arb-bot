#!/usr/bin/env python3
"""Per-second UP-price proxy path for each international BTC5m window.

Input : scratchpad/btc5m_hist/intl/<ws>.json.gz (fetch_history.py intl)
Output: scratchpad/btc5m_hist/paths.npz with
   ws[N], up_won[N] (intl settlement), n_trades[N],
   mid[N, T]  UP mid proxy for seconds s = -60 .. 300 (T = 361), NaN if stale
   ask[N, T], bid[N, T]  last UP-ask / UP-bid print (<= 15 s old) or NaN
   amax[N, T] highest UP price printed on the ask side in that second (NaN none)
   bmin[N, T] lowest UP price printed on the bid side in that second (NaN none)

Mid proxy (PRE-SPECIFIED before any outcome was read):
  every taker print is mapped to the UP book: Up BUY or Down SELL is a print
  at the UP ask (price = px for Up, 1 - px for Down); Up SELL or Down BUY is a
  print at the UP bid. Per second the best (lowest) ask print and best
  (highest) bid print are kept; each is carried forward at most 15 s.
  mid = (ask + bid) / 2 when both are live and ask >= bid; otherwise the
  fresher side +/- half a cent; NaN when neither is live.
LABEL: a PROXY built from another venue's prints (Chainlink-settled
Polymarket international), not our PMUS book.
"""
from __future__ import annotations

import glob
import gzip
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import HIST  # noqa: E402

S0, S1, STALE, H = -60, 300, 15, 0.005
T = S1 - S0 + 1


def path_of(trades):
    ask_s = np.full(T, np.nan)
    bid_s = np.full(T, np.nan)
    amax = np.full(T, np.nan)  # highest UP price printed on the ask side this second
    bmin = np.full(T, np.nan)  # lowest UP price printed on the bid side this second
    for ts, oi, s, px, sz in trades:
        k = ts - S0
        if k < 0 or k >= T or sz <= 0:
            continue
        up = px if oi == 0 else 1.0 - px
        at_ask = (s > 0) == (oi == 0)
        if at_ask:
            ask_s[k] = up if np.isnan(ask_s[k]) else min(ask_s[k], up)
            amax[k] = up if np.isnan(amax[k]) else max(amax[k], up)
        else:
            bid_s[k] = up if np.isnan(bid_s[k]) else max(bid_s[k], up)
            bmin[k] = up if np.isnan(bmin[k]) else min(bmin[k], up)
    ask = np.full(T, np.nan); bid = np.full(T, np.nan); mid = np.full(T, np.nan)
    la = lb = None  # (k, value)
    for k in range(T):
        if not np.isnan(ask_s[k]):
            la = (k, ask_s[k])
        if not np.isnan(bid_s[k]):
            lb = (k, bid_s[k])
        a = la[1] if la and k - la[0] <= STALE else np.nan
        b = lb[1] if lb and k - lb[0] <= STALE else np.nan
        ask[k], bid[k] = a, b
        if not np.isnan(a) and not np.isnan(b) and a >= b:
            mid[k] = (a + b) / 2
        elif not np.isnan(a) and (np.isnan(b) or la[0] >= lb[0]):
            mid[k] = max(a - H, 0.0005)
        elif not np.isnan(b):
            mid[k] = min(b + H, 0.9995)
    return mid, ask, bid, amax, bmin


def main():
    files = sorted(glob.glob(os.path.join(HIST, "intl", "1*.json.gz")))
    W, Y, N, M, A, B, AX, BN = [], [], [], [], [], [], [], []
    skipped = 0
    for f in files:
        d = json.load(gzip.open(f, "rt"))
        op = d.get("outcomePrices")
        if d.get("missing") or not op:
            skipped += 1
            continue
        op = json.loads(op) if isinstance(op, str) else op
        if sorted(op) != ["0", "1"]:
            skipped += 1
            continue
        tr = [t for t in d["trades"] if S0 <= t[0] - d["ws"] <= S1]
        tr = [[t[0] - d["ws"]] + t[1:] for t in tr]
        mid, ask, bid, amax, bmin = path_of(tr)
        W.append(d["ws"]); Y.append(1 if op[0] == "1" else 0); N.append(len(tr))
        M.append(mid); A.append(ask); B.append(bid); AX.append(amax); BN.append(bmin)
    out = os.path.join(HIST, "paths.npz")
    np.savez_compressed(out, ws=np.array(W), up_won=np.array(Y), n_trades=np.array(N),
                        mid=np.array(M, dtype=np.float32), ask=np.array(A, dtype=np.float32),
                        bid=np.array(B, dtype=np.float32),
                        amax=np.array(AX, dtype=np.float32),
                        bmin=np.array(BN, dtype=np.float32), s0=S0)
    print("windows", len(W), "skipped", skipped, "->", out)
    m = np.array(M)
    print("coverage (share of windows with a live mid) at s=0,30,60,150,240,290:",
          [round(float(np.mean(~np.isnan(m[:, s - S0]))), 3) for s in (0, 30, 60, 150, 240, 290)])
    print("median trades/window", int(np.median(N)))


if __name__ == "__main__":
    main()
