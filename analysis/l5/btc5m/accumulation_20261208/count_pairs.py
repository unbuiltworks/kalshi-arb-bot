"""Offline count of maker-pair sequences after the first lock in ONE live
window (cpc-btc-updown-5m-2026-12-08-1410z). Analysis only: it reads two
quote series next to this file, submits nothing, and proves nothing about
fills -- there are no trade prints in either series.

Inputs (best UP bid / ask only; DOWN bid = 1 - UP ask, DOWN ask = 1 - UP
bid, as `l5_btc5m_controller._book_rung` derives them):
  lane_steps_1410z.csv            the lane's own L5_BTC5M_STEP lines (~5 s)
  public_recorder_quotes_1410z.csv  l5-btc5m-public-recorder BTC5M_QUOTE (~2 s)

FILL ASSUMPTION. A resting maker bid at price p counts as filled only if a
LATER snapshot shows that side's best ask at or below p ("at or through";
for UP: UP ask <= p; for DOWN: UP bid >= 1 - p). The strict variant needs
the ask one tick THROUGH (<= p - 0.01). Queue position, size and whether
anything traded are unknown; between snapshots the book is unobserved.

Run:  python3 analysis/l5/btc5m/accumulation_20261208/count_pairs.py
"""
import csv
import os
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
TICK = D("0.01")
QTY = D("0.09")            # the opening clip, in contracts (not increased)
LOCK0 = D("0.0045")        # worst outcome of the first pair
FEE = D("0.095")           # Params.taker_fee_coef: fee = coef * p * (1 - p)
BAND = D("0.02")           # L5_BTC5M_WINWIN_FAIR_BAND default


def load(name):
    out = []
    with open(os.path.join(HERE, name)) as f:
        for r in csv.DictReader(f):
            out.append((D(r["t_in_window_s"]), D(r["up_bid"]), D(r["up_ask"]),
                        D(r["p_up"]) if r.get("p_up") else None))
    return sorted(out)


def side_book(side, b, a):
    return (b, a) if side == "UP" else (1 - a, 1 - b)


def analyse(name, S, t_lo, t_hi, t_end=None):
    S = [r for r in S if t_end is None or r[0] <= t_end]
    idx = [i for i, r in enumerate(S) if t_lo <= r[0] <= t_hi]
    print("== %s: %d snapshots, %d start instants (t %s..%s)"
          % (name, len(S), len(idx), S[idx[0]][0], S[idx[-1]][0]))
    sp = [(r[2] - r[1]) / TICK for r in S]
    print("  spread (ticks):", {int(k): sp.count(k) for k in sorted(set(sp))})
    costs = []
    for _, b, a, _p in S:
        ua, da = a, 1 - b
        costs.append(ua + da + FEE * ua * (1 - ua) + FEE * da * (1 - da))
    print("  (a) taker pair < 1: %d instants; min UP ask + DOWN ask %s, "
          "min with taker fee %s" % (sum(c < 1 for c in costs),
                                     min(r[2] + 1 - r[1] for r in S),
                                     min(costs).quantize(D("0.0001"))))
    for through in (0, 1):
        thr = TICK * through
        for cap in (D("0.96"), D("0.99")):
            n0 = nfill = ncomp = 0
            ivs, worst = [], D(0)
            for i in idx:
                for side in ("UP", "DOWN"):
                    p1 = side_book(side, S[i][1], S[i][2])[0]
                    oth = "DOWN" if side == "UP" else "UP"
                    n0 += 1
                    j = next((j for j in range(i + 1, len(S)) if side_book(
                        side, S[j][1], S[j][2])[1] <= p1 - thr), None)
                    if j is None:
                        continue
                    nfill += 1
                    worst = min(worst, LOCK0 - QTY * p1)
                    for m in range(j + 1, len(S)):
                        # the completing bid rests at the lower of the cap
                        # price and the partner's own bid one snapshot ago
                        r = min(cap - p1, side_book(
                            oth, S[m - 1][1], S[m - 1][2])[0])
                        if r < TICK:
                            break
                        if side_book(oth, S[m][1], S[m][2])[1] <= r - thr:
                            ncomp += 1
                            ivs.append((S[m][0], S[i][0], p1, r))
                            break
            ivs.sort()
            cur, seq = D(-1), []
            for end, start, p1, p2 in ivs:
                if start >= cur:
                    seq.append((p1, p2))
                    cur = end
            gain = sum(QTY * (1 - (p1 + p2)) for p1, p2 in seq)
            print("  (b) %s cap %s: first legs %d, filled %d, completed %d, "
                  "stranded %d | non-overlapping pairs WITH HINDSIGHT %d "
                  "(lock +$%s) | worst interim floor $%s"
                  % ("through-1-tick" if through else "at-or-through", cap,
                     n0, nfill, ncomp, nfill - ncomp, len(seq), gain, worst))
            # causal: one prospective pair at a time, both sides re-quoted at
            # their own best bid every snapshot, the first to fill is leg 1,
            # a stranded leg is never abandoned
            k, pairs, stranded = idx[0], [], None
            while k <= idx[-1] and k + 1 < len(S):
                pu, pd_ = S[k][1], 1 - S[k][2]
                m = k + 1
                fu = side_book("UP", S[m][1], S[m][2])[1] <= pu - thr
                fd = side_book("DOWN", S[m][1], S[m][2])[1] <= pd_ - thr
                if fu and fd:
                    if pu + pd_ <= cap:
                        pairs.append((pu, pd_))
                elif fu or fd:
                    p1, oth = (pu, "DOWN") if fu else (pd_, "UP")
                    done = None
                    for n in range(m + 1, len(S)):
                        r = min(cap - p1, side_book(
                            oth, S[n - 1][1], S[n - 1][2])[0])
                        if side_book(oth, S[n][1], S[n][2])[1] <= r - thr:
                            done = (n, r)
                            break
                    if done is None:
                        stranded = (str(S[k][0]), "UP" if fu else "DOWN",
                                    str(p1), str(LOCK0 + sum(
                                        QTY * (1 - a - b) for a, b in pairs)
                                        - QTY * p1))
                        break
                    pairs.append((p1, done[1]))
                    k = done[0]
                    continue
                k += 1
            print("      causal one-at-a-time: %d pairs (lock +$%s), "
                  "stranded leg (t, side, px, floor after) %s"
                  % (len(pairs), sum(QTY * (1 - a - b) for a, b in pairs),
                     stranded))


def main():
    steps = load("lane_steps_1410z.csv")
    quotes = load("public_recorder_quotes_1410z.csv")
    post = [r for r in steps if r[0] > D("20.5")]
    print("lane steps %d (post-lock %d, t %s..%s); recorder quotes %d "
          "(t %s..%s)" % (len(steps), len(post), post[0][0], post[-1][0],
                          len(quotes), quotes[0][0], quotes[-1][0]))
    print("UP bid range after the lock: lane %s..%s; recorder to t=207 "
          "%s..%s; recorder whole window %s..%s"
          % (min(r[1] for r in post), max(r[1] for r in post),
             min(r[1] for r in quotes if D("20.5") < r[0] <= 207),
             max(r[1] for r in quotes if D("20.5") < r[0] <= 207),
             min(r[1] for r in quotes if r[0] > D("20.5")),
             max(r[1] for r in quotes if r[0] > D("20.5"))))
    nu = sum(1 for _, b, a, p in post if p - BAND - b > 0)
    nd = sum(1 for _, b, a, p in post if (1 - p - BAND) - (1 - a) > 0)
    print("Win-Win step (fair = p_up +/- %s): first leg AT ITS BID has "
          "positive conservative EV on UP in %d and on DOWN in %d of %d "
          "post-lock steps" % (BAND, nu, nd, len(post)))
    analyse("LANE STEPS (~5 s), lock -> lane blocked", steps,
            D("20.5"), D("203"))
    analyse("PUBLIC RECORDER (~2 s), same span", quotes,
            D("20.5"), D("203"), t_end=D("207"))
    analyse("PUBLIC RECORDER (~2 s), whole window (lane was BLOCKED "
            "after t=207)", quotes, D("20.5"), D("300"))


if __name__ == "__main__":
    main()
