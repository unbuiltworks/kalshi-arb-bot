"""A / B / C on the calibrated replay (OFFLINE, MODELLED; nothing here is settled or realized).

Arms B/C use retain 1.0 (the default); B0.5/C0.5 repeat them at retain 0.5 (with retain 1.0 the secured budget
floor - hw is never positive, so UPSIDE_SPEND cannot occur; 0.5 is the only way to exercise it).
A  the exact logged decision tape (every logged placement; fcvab24 = bd3bfbe9 config at 05:50Z)
B  A + profit-lock veto (retain 1.0): each logged placement passes PL.gate() at its own step or never exists
C  B + profit-funded accumulation (PA.propose, upside_spend on): after the logged placements of a step, at most
   ONE extra maker order (replaced when the proposal changes), vetoed, inside the replay caps below.

Replay rules (cef0ab41): logged cancels applied exactly via order_token; per step: fills, cancels, places.
FILL MODEL (applies identically to logged and NEW orders): whole-order fill when a LATER STEP book has the own
side's ask <= px - 0.01 (one tick through; conservative). No queue model, no partial fills, no intra-step fills
(5 s STEP samples), no market impact, maker fee 0. New C orders are priced at or below the side's bid at the
step they are placed, so they can only fill on a later adverse-to-them move: this is the fill-conditioned
(adverse-selection) part the model DOES capture; the queue/intra-step parts it does not (fcv_safety RESULT §4).
Replay caps for C (the live caps; `_place` enforces them live): filled+resting cost <= 2.00, at most 2 resting
orders (live_order_bound), max_downside 0.20/order, unmatched cap 0.40, no add after 270 s.
Outcomes: venue (venue_settled_61.tsv) where present, else the lane's own-oracle SETTLE_RECON.
"""
import os
import statistics as st
import sys
from collections import defaultdict
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(__file__))
from replay_profit_lock import (Z, T, PL, book, order_token, load, open_bucket, tbucket)  # noqa: E402
from src import l5_btc5m_profit_accum as PA  # noqa: E402

LOCKS = {r: dict(PL.DEFAULTS, retain_frac=D(r), maker_fee_per_share=Z) for r in ("1.0", "0.5")}
ARMS = ("A", "B", "C", "B0.5", "C0.5")
ACC = dict(PA.DEFAULTS)
MAXEXP = D("2.00"); BOUND = 2; UNM = D("0.40")


def sim(ss, arm):
    LOCK = LOCKS[arm[1:] or "1.0"]
    arm = arm[0]
    rest = {}; fills = []; capt = Z; last_t = 0.0; acc = None; aseq = 0
    meta = {}
    for i, s in enumerate(ss):
        t = float(s.get("t_in_window_s") or 0)
        capt += sum((q * p for _, q, p, *_ in fills), Z) * D(str(max(0.0, t - last_t))); last_t = t
        bk = book(s)
        bkd = None if bk is None else {"bid": bk[0], "ask": bk[1]}
        if bk:
            b, a = bk
            for tok, (sd, px, q) in list(rest.items()):
                own = a if sd == "UP" else 1 - b
                if own <= px - T:
                    fills.append((sd, q, px, meta[tok][0], meta[tok][1])); del rest[tok]
                    if tok == acc:
                        acc = None
        for c in s.get("cancelled") or []:
            rest.pop(order_token(c), None)

        def state(excl=None):
            qty = {"UP": Z, "DOWN": Z}; cost = {"UP": Z, "DOWN": Z}
            for fs, fq, fp, *_ in fills:
                qty[fs] += fq; cost[fs] += fq * fp
            fl = [(fs, fq, fq * fp) for fs, fq, fp, *_ in fills]
            pend = [(rs, rq, rp, Z) for k, (rs, rp, rq) in rest.items() if k != excl]
            return qty, cost, fl, pend

        for p in s.get("placed") or []:
            sd, px, q, tok = p[0], D(str(p[1])), D(str(p[2])), order_token(p[3])
            if arm in ("B", "C"):
                qty, cost, fl, pend = state()
                ok, _, _ = PL.gate(qty=qty, cost=cost, fills=fl, pending=pend, candidate=(sd, q, px, Z),
                                   book=bkd, cfg=LOCK)
                if not ok:
                    continue
            rest[tok] = (sd, px, q); meta[tok] = ("LOGGED", t)
        if arm == "C" and bkd is not None:
            qty, cost, fl, pend = state(excl=acc)
            o, tr = PA.propose(qty=qty, cost=cost, fills=fl, pending=pend, book=bkd, t_in_window_s=t,
                               lock_cfg=LOCK, cfg=ACC, cap_usd=UNM)
            if acc is not None:
                sd0, px0, _q0 = rest[acc]
                if o is not None and o["side"] == sd0 and o["price"] == px0:
                    continue
                del rest[acc]; acc = None          # replaced: re-proposed next step on the new reservation
                continue
            if o is None:
                continue
            exp = sum((q * p for _, q, p, *_ in fills), Z) + sum((q * p for _, p, q in rest.values()), Z)
            if len(rest) >= BOUND or exp + o["qty"] * o["price"] > MAXEXP:
                continue
            aseq += 1; tok = "acc-%d-%d" % (i, aseq)
            rest[tok] = (o["side"], o["price"], o["qty"]); meta[tok] = (o["class"], t); acc = tok
            meta.setdefault("_placed", []).append(o["class"])
    return fills, capt, meta.get("_placed", [])


def econ(fills, win):
    q = {"UP": Z, "DOWN": Z}; c = {"UP": Z, "DOWN": Z}
    for sd, qq, p, *_ in fills:
        q[sd] += qq; c[sd] += qq * p
    net = sum(((q[x] if x == win else Z) - c[x] for x in q), Z)
    mt = min(q.values()); hv = "UP" if q["UP"] >= q["DOWN"] else "DOWN"
    mcost = sum(((c[x] / q[x]) * mt for x in q if q[x]), Z)
    rq = q[hv] - mt; rcost = (c[hv] / q[hv]) * rq if q[hv] else Z
    return dict(net=net, matched=mt - mcost, resid=(rq if hv == win else Z) - rcost)


def live(ss):
    return [(f[0], D(str(f[1])), D(str(f[2])), "LIVE", float(s.get("t_in_window_s") or 0))
            for s in ss for f in (s.get("fills") or [])]


def fv(f, win):
    return f[1] * ((1 if f[0] == win else 0) - f[2])


def main(venue_tsv, sdir):
    venue = {}
    for l in open(venue_tsv):
        x = l.rstrip("\n").split("\t")
        venue[x[0]] = "UP" if x[1].startswith("1") else "DOWN"
    sets = [("PRIMARY fcvab24 (exact bd3bfbe9 tape, venue)", ["btc5m-fcvab24-20261211-0550z.txt"]),
            ("HOLDOUT larger24+acab24 (earlier configs, venue)",
             ["btc5m-larger24-20261210-2325z.txt", "btc5m-acab24-20261211-0315z.txt"]),
            ("HOLDOUT dsab24/dsob24x2/integ24 (DYN_SIZE configs, own-oracle)",
             ["btc5m-dsab24-20261211-1400z.txt", "btc5m-dsob24-20261211-1605z.txt",
              "btc5m-dsob24-20261211-1830z.txt", "btc5m-integ24-20261211-2110z.txt"])]
    allr = {}
    for name, files in sets:
        W = []
        for f in files:
            W += load(os.path.join(sdir, f), venue)
        rows = []
        for m, ss, win, src in W:
            r = {"m": m[-16:], "win": win, "bucket": open_bucket(ss), "live_f": live(ss)}
            r["live"] = econ(r["live_f"], win)
            for arm in ARMS:
                fl, capt, placed = sim(ss, arm)
                r[arm] = dict(econ(fl, win), capt=capt, fills=fl, placed=placed)
            rows.append(r)
        allr[name] = rows
        n = len(rows)
        print(f"\n#### {name}: {n} windows (all windows, incl. never-locked)\n")
        print("| config | settled net $ | $/window | matched $ | residual $ | capital-time $·s/window | "
              "paired diff vs A $/window [95% CI] |\n|---|---|---|---|---|---|---|")
        print(f"| live tape | {sum((r['live']['net'] for r in rows), Z):+.4f} | "
              f"{sum((r['live']['net'] for r in rows), Z)/n:+.4f} | {sum((r['live']['matched'] for r in rows), Z):+.4f} | "
              f"{sum((r['live']['resid'] for r in rows), Z):+.4f} | - | - |")
        for arm in ARMS:
            tot = sum((r[arm]["net"] for r in rows), Z)
            line = (f"| {arm} | {tot:+.4f} | {tot/n:+.4f} | {sum((r[arm]['matched'] for r in rows), Z):+.4f} | "
                    f"{sum((r[arm]['resid'] for r in rows), Z):+.4f} | {sum((r[arm]['capt'] for r in rows), Z)/n:.1f} |")
            if arm == "A":
                line += " - |"
            else:
                d = [float(r[arm]["net"] - r["A"]["net"]) for r in rows]
                mu = st.mean(d); se = st.pstdev(d) / len(d) ** .5
                line += f" {mu:+.5f} [{mu-2*se:+.5f}, {mu+2*se:+.5f}] |"
            print(line)
        g = [float(r["live"]["net"] - r["A"]["net"]) for r in rows]
        print(f"\nreplay gap (live tape - A): {sum(g):+.4f} total, {st.mean(g):+.4f}/window (not corrected)")
        # C classes
        cnt = defaultdict(int); dep = defaultdict(lambda: Z); con = defaultdict(lambda: Z)
        print("\n| config | C class | orders placed | filled $ deployed | settled contribution $ |\n|---|---|---|---|---|")
        for arm in ("C", "C0.5"):
            cnt = defaultdict(int); dep = defaultdict(lambda: Z); con = defaultdict(lambda: Z)
            for r in rows:
                for k in r[arm]["placed"]:
                    cnt[k] += 1
                for f in r[arm]["fills"]:
                    if f[3] in (PA.FLOOR_RAISING, PA.UPSIDE_SPEND):
                        dep[f[3]] += f[1] * f[2]; con[f[3]] += fv(f, r["win"])
            for k in (PA.FLOOR_RAISING, PA.UPSIDE_SPEND):
                print(f"| {arm} | {k} | {cnt[k]} | {dep[k]:.4f} | {con[k]:+.4f} |")
    rows = allr[sets[0][0]]
    print("\n#### PRIMARY by opening price bucket\n\n| bucket | windows | live | A | B | C |\n|---|---|---|---|---|---|")
    gb = defaultdict(list)
    for r in rows:
        gb[r["bucket"]].append(r)
    for k in sorted(gb):
        rs = gb[k]
        print(f"| {k} | {len(rs)} | {sum((r['live']['net'] for r in rs), Z):+.4f} | " +
              " | ".join(f"{sum((r[a]['net'] for r in rs), Z):+.4f}" for a in "ABC") + " |")
    print("\n#### PRIMARY by time remaining at placement (settled value of fills placed then)\n\n"
          "| time remaining | live | A | B | C |\n|---|---|---|---|---|")
    for tb in ("rem>200s", "rem 100-200s", "rem<=100s"):
        print(f"| {tb} | {sum((fv(f, r['win']) for r in rows for f in r['live_f'] if tbucket(f[4]) == tb), Z):+.4f} | " +
              " | ".join(f"{sum((fv(f, r['win']) for r in rows for f in r[a]['fills'] if tbucket(f[4]) == tb), Z):+.4f}"
                         for a in "ABC") + " |")
    print("\n#### PRIMARY per window\n\n| window | bucket | live | A | B | C | C orders (class) |\n|---|---|---|---|---|---|---|")
    for r in rows:
        print(f"| {r['m']} | {r['bucket']} | {r['live']['net']:+.4f} | {r['A']['net']:+.4f} | {r['B']['net']:+.4f} | "
              f"{r['C']['net']:+.4f} | {', '.join(r['C']['placed']) or '-'} |")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
