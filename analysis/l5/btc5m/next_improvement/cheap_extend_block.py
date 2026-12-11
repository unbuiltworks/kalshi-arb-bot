"""Held-out bound for candidate rule CX: "no maker add that extends imbalance at own price <= 0.12".

Rule fixed in advance by the prior study (analysis/l5/btc5m/opportunity_sizing, 803e5650);
nothing is tuned here. Each corpus (Friday 12-04, live 12-10/11) is evaluated on its own.

Settlement is linear in fills, so removing one fill changes settled P&L by exactly minus its
own term q*(1{side won} - px) - fee, IF every other fill is unchanged (OPTIMISTIC bound).
But the controller sizes later completions off inventory: without the cheap add, later
opposite (completion) fills could be smaller by up to q. PESSIMISTIC bound also removes q of
later opposite-side fill quantity (earliest first) and its settled term. Neither is realized.
Usage: python3 cheap_extend_block.py INPUT_DIR
"""
import csv
import sys
from collections import defaultdict
from decimal import Decimal as D

THR = D("0.12")


def load(d, tag):
    win = {r["window"]: r for r in csv.DictReader(open(f"{d}/{tag}_settlement.csv"))}
    ff = defaultdict(list)
    for r in csv.DictReader(open(f"{d}/{tag}_fills.csv")):
        ff[r["window"]].append((float(r["t_fill_s"]), r["side"], D(r["qty"]),
                                D(r["own_price"]), D(r["venue_fee"] or "0")))
    return win, ff


def evaluate(fills, winner, thr=THR):
    """Return (n_blocked, optimistic_delta, pessimistic_delta) for one window."""
    fills = sorted(fills)
    held = {"UP": D(0), "DOWN": D(0)}
    term = lambda s, q, px, fee: q * ((1 if s == winner else 0) - px) - fee
    n, opt, pes = 0, D(0), D(0)
    used = [D(0)] * len(fills)      # opposite qty already attributed
    for i, (t, s, q, px, fee) in enumerate(fills):
        o = "DOWN" if s == "UP" else "UP"
        if px <= thr and held[s] >= held[o]:
            n += 1
            opt -= term(s, q, px, fee)
            pes -= term(s, q, px, fee)
            need = q
            for j in range(i + 1, len(fills)):
                tj, sj, qj, pj, fj = fills[j]
                if sj != o or need <= 0:
                    continue
                take = min(need, qj - used[j])
                if take > 0:
                    used[j] += take
                    need -= take
                    pes -= term(sj, take, pj, fj * take / qj)
        held[s] += q
    return n, opt, pes


def main(d):
    for tag in ("fri", "live"):
        win, ff = load(d, tag)
        tot_o = tot_p = D(0); nwin = nb = 0; worse = []
        for w, r in sorted(win.items()):
            if not ff.get(w) or not r["winner"]:
                continue
            n, o, p = evaluate(ff[w], r["winner"])
            if n:
                nwin += 1; nb += n; tot_o += o; tot_p += p
                print(f"{tag} {w}: blocked={n} optimistic {o:+.4f} pessimistic {p:+.4f} "
                      f"(settled {D(r['settled_net_usd']):+.4f})")
                if p < 0:
                    worse.append(w)
        print(f"== {tag}: windows affected={nwin} fills blocked={nb} "
              f"optimistic {tot_o:+.4f}  pessimistic {tot_p:+.4f}  pessimistic<0 in {worse}\n")


if __name__ == "__main__":
    main(sys.argv[1])
