"""Profit-lock arms on the calibrated replay (OFFLINE, MODELLED; nothing here is settled or realized).

Inputs: sanitized STEP files (replay_baseline format, scratchpad only) and the venue settlement table
venue_settled_61.tsv (fcvab24 windows; publisher L5_LIVE_SETTLED, VENUE_SETTLEMENT_PX). Windows without a venue
row use the lane's own-oracle outcome (SETTLE_RECON.outcome_own).

Replay (same rules as fcv_safety/tools/bias_decomp.py with the cef0ab41 logged-cancel fix):
  * orders = the LOGGED placements of each window (placed = [side, px, qty, token]);
  * logged cancels applied EXACTLY: STEP.cancelled holds venue ids, placed[3] holds order_token(venue id), so both
    are keyed through order_token (src/l5_btc5m_capacity_report.order_token at cef0ab41, copied below);
  * fills: conservative whole-order (own ask <= px - 0.01 on a later STEP book); per step: fills, cancels, places.
Arms:
  * base      every logged placement (the exact deployed decision tape);
  * lock_r    the same tape with each placement passed through src/l5_btc5m_profit_lock.gate() at the moment it
              was placed (replay inventory, every replay-resting order reserved, maker fee 0, step book); a refused
              placement never exists. Filter-only: the logged controller's later decisions are kept as logged.
Live tape (logged fills) is reported beside them for the replay-vs-live gap; no correction is applied.
"""
import hashlib
import json
import os
import statistics as st
import sys
from collections import defaultdict
from decimal import Decimal as D

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../../.."))
sys.path.insert(0, ROOT)
from src import l5_btc5m_profit_lock as PL  # noqa: E402

Z = D(0); T = D("0.01")
RETAINS = ("0.5", "0.75", "0.9", "1.0")


def order_token(s):
    s = str(s)
    return s if s.startswith("oid-") else "oid-" + hashlib.sha256(s.encode()).hexdigest()[:8]


def book(s):
    d = s.get("depth_at_decision") or {}
    try:
        b, a = D(str(d["bid"])), D(str(d["ask"]))
    except Exception:
        return None
    return (b, a) if Z < b < a < 1 else None


def sim(ss, retain=None):
    cfg = None if retain is None else dict(PL.DEFAULTS, retain_frac=D(retain), maker_fee_per_share=Z)
    rest = {}; fills = []; refused = 0; placed = 0
    for i, s in enumerate(ss):
        bk = book(s)
        if bk:
            b, a = bk
            for t, (sd, px, q) in list(rest.items()):
                own = a if sd == "UP" else 1 - b
                if own <= px - T:
                    fills.append((sd, q, px)); del rest[t]
        for c in s.get("cancelled") or []:
            rest.pop(order_token(c), None)
        for p in s.get("placed") or []:
            sd, px, q, tok = p[0], D(str(p[1])), D(str(p[2])), order_token(p[3])
            if cfg is not None:
                qty = {"UP": Z, "DOWN": Z}; cost = {"UP": Z, "DOWN": Z}
                for fs, fq, fp in fills:
                    qty[fs] += fq; cost[fs] += fq * fp
                ok, _, _ = PL.gate(qty=qty, cost=cost, fills=[(fs, fq, fq * fp) for fs, fq, fp in fills],
                                   pending=[(rs, rq, rp, Z) for rs, rp, rq in rest.values()],
                                   candidate=(sd, q, px, Z),
                                   book=None if bk is None else {"bid": bk[0], "ask": bk[1]}, cfg=cfg)
                if not ok:
                    refused += 1; continue
            placed += 1
            rest[tok] = (sd, px, q)
    return fills, placed, refused


def econ(fills, win):
    q = {"UP": Z, "DOWN": Z}; c = {"UP": Z, "DOWN": Z}
    for sd, qq, p in fills:
        q[sd] += qq; c[sd] += qq * p
    net = sum(((q[x] if x == win else Z) - c[x] for x in q), Z)
    mt = min(q.values()); hv = "UP" if q["UP"] >= q["DOWN"] else "DOWN"
    mcost = sum(((c[x] / q[x]) * mt for x in q if q[x]), Z)
    rq = q[hv] - mt; rcost = (c[hv] / q[hv]) * rq if q[hv] else Z
    resid = (rq if hv == win else Z) - rcost
    return dict(net=net, matched=mt - mcost, resid=resid)


def live_fills(ss):
    out = []
    for s in ss:
        for f in s.get("fills") or []:
            out.append((f[0], D(str(f[1])), D(str(f[2]))))
    return out


def load(path, venue):
    steps = defaultdict(list); own = {}
    for l in open(path):
        lab, _, j = l.partition(" ")
        if lab == "L5_BTC5M_STEP":
            d = json.loads(j); steps[d["market"]].append(d)
        elif lab == "L5_BTC5M_SETTLE_RECON":
            own[json.loads(j)["market"]] = json.loads(j).get("outcome_own")
    out = []
    for m, ss in sorted(steps.items()):
        if m in venue:
            win, src = venue[m], "venue"
        else:
            win, src = own.get(m), "own"
        if win in ("UP", "DOWN"):
            out.append((m, ss, win, src))
    return out


def main(venue_tsv, sdir):
    venue = {}
    for l in open(venue_tsv):
        x = l.rstrip("\n").split("\t")
        venue[x[0]] = "UP" if x[1].startswith("1") else "DOWN"
    sets = [("fcvab24 (exact bd3bfbe9 tape)", ["btc5m-fcvab24-20261211-0550z.txt"]),
            ("dsab24 (DYN_SIZE ALTERNATE)", ["btc5m-dsab24-20261211-1400z.txt"]),
            ("dsob24 x2 (DYN_SIZE ALTERNATE)", ["btc5m-dsob24-20261211-1605z.txt", "btc5m-dsob24-20261211-1830z.txt"])]
    arms = ["base"] + ["lock_%s" % r for r in RETAINS]
    per_window = []
    for name, files in sets:
        W = []
        for f in files:
            W += load(os.path.join(sdir, f), venue)
        rows = []
        for m, ss, win, src in W:
            r = {"market": m[-16:], "src": src, "live": econ(live_fills(ss), win)}
            for a in arms:
                fl, pl, rf = sim(ss, None if a == "base" else a.split("_")[1])
                r[a] = dict(econ(fl, win), refused=rf, placed=pl)
            rows.append(r)
        per_window.append((name, rows))
        n = len(rows)
        print(f"\n### {name}: {n} windows (outcome source: "
              f"{sum(r['src'] == 'venue' for r in rows)} venue / {sum(r['src'] == 'own' for r in rows)} own-oracle)\n")
        print("| arm | settled net $ (MODELLED) | $/window | matched $ | residual $ | placements refused | "
              "paired diff vs base $/window [95% CI] |")
        print("|---|---|---|---|---|---|---|")
        lv = sum((r["live"]["net"] for r in rows), Z)
        print(f"| live tape (logged fills) | {lv:+.4f} | {lv/n:+.4f} | "
              f"{sum((r['live']['matched'] for r in rows), Z):+.4f} | {sum((r['live']['resid'] for r in rows), Z):+.4f} | - | - |")
        for a in arms:
            tot = sum((r[a]["net"] for r in rows), Z)
            line = (f"| {a} | {tot:+.4f} | {tot/n:+.4f} | {sum((r[a]['matched'] for r in rows), Z):+.4f} | "
                    f"{sum((r[a]['resid'] for r in rows), Z):+.4f} | {sum(r[a]['refused'] for r in rows)} |")
            if a == "base":
                line += " - |"
            else:
                d = [float(r[a]["net"] - r["base"]["net"]) for r in rows]
                mu = st.mean(d); se = st.pstdev(d) / len(d) ** .5
                line += f" {mu:+.5f} [{mu - 2 * se:+.5f}, {mu + 2 * se:+.5f}] |"
            print(line)
        gap = [float(r["live"]["net"] - r["base"]["net"]) for r in rows]
        print(f"\nreplay-vs-live gap (live tape - replay base): {sum(gap):+.4f} total, {st.mean(gap):+.4f}/window, "
              f"mean |gap| {st.mean(abs(g) for g in gap):.4f}/window")
    print("\n### Per window (settled net $, MODELLED except live)\n")
    print("| set | window | outcome src | live tape | base | " + " | ".join(arms[1:]) + " | refused (0.5/0.75/0.9/1.0) |")
    print("|---|---|---|---|---|" + "---|" * (len(arms) - 1) + "---|")
    for name, rows in per_window:
        for r in rows:
            print(f"| {name.split()[0]} | {r['market']} | {r['src']} | {r['live']['net']:+.4f} | {r['base']['net']:+.4f} | "
                  + " | ".join(f"{r[a]['net']:+.4f}" for a in arms[1:]) + " | "
                  + "/".join(str(r[a]["refused"]) for a in arms[1:]) + " |")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
