"""MODELED counterfactual: sell appreciated held BTC5m inventory, then replenish the same side cheaper.

Nothing here is realized P&L. Offline replay has not been shown to have parity with live execution.
No short selling: only contracts actually held at decision time (fill time <= decision time) can be sold.

Inputs (extracted with `git show`, see SELL_REPLENISH.md):
  Tier A  Friday campaign btc5m-campaign-20261204-1505z, 24 windows, VENUE settlement, venue fills
          (dev/l5-btc5m-friday-reference: data/steps.csv, fills.csv, settlement.csv).
  Tier B  Dec 4-5 live STEP series, 112 windows, authenticated book with touch size, our venue fills
          (dev/l5-btc5m-exec-attribution: data/btc5m_book_series.jsonl.gz, btc5m_orders.jsonl.gz).
          Settlement is a PROXY (last recorded UP mid at t >= 250 s); 'decisive' = mid <= .10 or >= .90.

Books are top-of-book only (bid/ask with size at the touch), ~5 s cadence. No trade prints exist.

Model per window and side S (inventory = the live fills, unchanged):
  trigger  first step k (t < T_SELL) where S's own bid >= avg cost of S held + d and held qty > 0.
  sell     TAKER: executed at step k+L (latency L steps, ~5 s each) at S's own bid THERE, size
           min(held, HAIRCUT * touch size), fee ceil-cent(coef*p*(1-p)) per contract.
           MAKER: post at S's own ask at step k+L; filled only if a later step (t < 270) shows S's own
           bid >= post + 1 tick (trade-through, conservative queue rule); fee 0.
  replen   after the sell fills (step j), first step m > j (t < 270) with S's own ask <= net sell - r:
           TAKER buy at step m+L at own ask THERE (whatever it is), size min(sold, HAIRCUT*ask size),
           + fee. MAKER: post at own bid at m+L, filled if a later step (t < 270) shows own ask <= post
           - 1 tick, fee 0. Unreplenished quantity is simply flat (proceeds kept).
  one sell/replenish cycle per side per window. Live fills after the sell are kept as they happened.
Compare: settled payoff of (live inventory + modeled sell/replenish) minus HOLD (live inventory only),
and the worst-case settlement floor of each.
"""
import csv, gzip, json, sys, itertools
from collections import defaultdict
from decimal import Decimal as D, ROUND_CEILING
from datetime import datetime

TICK, ONE, Z = D("0.01"), D(1), D(0)

def fee(p, coef):
    return (coef * p * (ONE - p)).quantize(TICK, rounding=ROUND_CEILING) if Z < p < ONE else Z

def own(b, S):  # -> (bid, bid_sz, ask, ask_sz) in S's own terms; b = (t, ub, ua, ubs, uas)
    _, ub, ua, ubs, uas = b
    return (ub, ubs, ua, uas) if S == "UP" else (ONE - ua, uas, ONE - ub, ubs)

def load_A(d):
    books, fills, win = defaultdict(list), defaultdict(list), {}
    for r in csv.DictReader(open(d + "/fr_settlement.csv")):
        win[r["window"]] = r["winner"]
    for r in csv.DictReader(open(d + "/fr_steps.csv")):
        if r["yes_bid"] and r["yes_ask"]:
            books[r["window"]].append((float(r["t_s"]), D(r["yes_bid"]), D(r["yes_ask"]),
                                       D(r["yes_bid_shares"] or 0), D(r["yes_ask_shares"] or 0)))
    for r in csv.DictReader(open(d + "/fr_fills.csv")):
        fills[r["window"]].append((float(r["t_fill_s"]), r["side"], D(r["qty"]), D(r["own_price"]),
                                   D(r["venue_fee"] or 0)))
    return books, fills, {w: (v, True) for w, v in win.items()}

def ts(s):
    return datetime.fromisoformat(s[:26].rstrip("Z") + "+00:00")

def load_B(d):
    books, fills, win = defaultdict(list), defaultdict(list), {}
    for ln in gzip.open(d + "/books.gz", "rt"):
        r = json.loads(ln)
        if r["bid"] and r["ask"]:
            books[r["market"]].append((float(r["t"]), D(r["bid"]), D(r["ask"]),
                                       D(r["bid_shares"] or 0), D(r["ask_shares"] or 0)))
    for ln in gzip.open(d + "/orders.gz", "rt"):
        r = json.loads(ln)
        if r["market"] not in books or D(r["filled_qty"]) <= 0:
            continue
        hhmm = r["market"][-5:-1]
        day = r["market"][-16:-6]
        t0 = datetime.fromisoformat(day + "T" + hhmm[:2] + ":" + hhmm[2:] + ":00+00:00")
        fills[r["market"]].append(((ts(r["last"]) - t0).total_seconds(), r["side"], D(r["filled_qty"]),
                                   D(r["price"]), D(r["venue_fees"] or 0)))
    for m, bs in books.items():
        bs.sort()
        tail = [b for b in bs if b[0] >= 250]
        if not tail:
            continue
        mid = (tail[-1][1] + tail[-1][2]) / 2
        win[m] = ("UP" if mid > D("0.5") else "DOWN", mid <= D("0.10") or mid >= D("0.90"))
    return books, fills, win

def payoff(lots, sold, rebought, winner):
    """lots: live fills; sold/rebought: dict side -> list of (qty, px_net) cash flows. Return (pnl_up, pnl_dn)."""
    out = []
    for w in ("UP", "DOWN"):
        p = Z
        for (_, s, q, px, f) in lots:
            p += q * ((ONE if s == w else Z) - px) - f
        for s, xs in sold.items():
            for q, net in xs:
                p += q * (net - (ONE if s == w else Z))
        for s, xs in rebought.items():
            for q, cost in xs:
                p += q * ((ONE if s == w else Z) - cost)
        out.append(p)
    return out  # [if UP wins, if DOWN wins]

def run_window(bs, lots, winner, d, r, L, coef, hair, sell_mode, rep_mode, t_sell):
    bs = sorted(bs)
    sold, reb, stats = defaultdict(list), defaultdict(list), []
    for S in ("UP", "DOWN"):
        k = None
        for i, b in enumerate(bs):
            if b[0] >= t_sell:
                break
            held = [x for x in lots if x[1] == S and x[0] <= b[0]]
            q = sum(x[2] for x in held)
            if q <= 0:
                continue
            cost = sum(x[2] * x[3] + x[4] for x in held) / q
            if own(b, S)[0] >= cost + d:
                k = i; break
        if k is None or k + L >= len(bs):
            continue
        e = k + L
        # quantity still held at execution (exclude nothing: no later live sells exist)
        q = sum(x[2] for x in lots if x[1] == S and x[0] <= bs[e][0])
        if sell_mode == "taker":
            bid, bsz, _, _ = own(bs[e], S)
            qs = min(q, hair * bsz)
            if qs <= 0 or bid <= 0:
                continue
            net, j = bid - fee(bid, coef), e
        else:
            post = own(bs[e], S)[2]
            j = next((m for m in range(e + 1, len(bs)) if bs[m][0] < 270 and own(bs[m], S)[0] >= post + TICK), None)
            if j is None:
                continue
            qs, net = q, post
        sold[S].append((qs, net))
        m = next((m for m in range(j + 1, len(bs)) if bs[m][0] < 270 and own(bs[m], S)[2] <= net - r), None)
        qr = Z
        if m is not None and m + L < len(bs):
            x = m + L
            if rep_mode == "taker":
                a, asz = own(bs[x], S)[2], own(bs[x], S)[3]
                qr = min(qs, hair * asz)
                if qr > 0 and a < ONE:
                    reb[S].append((qr, a + fee(a, coef)))
                else:
                    qr = Z
            else:
                post = own(bs[x], S)[0]
                f = next((n for n in range(x + 1, len(bs)) if bs[n][0] < 270 and own(bs[n], S)[2] <= post - TICK), None)
                if f is not None and post > 0:
                    qr = qs; reb[S].append((qr, post))
        stats.append((S, qs, qr))
    hold = payoff(lots, {}, {}, winner)
    alt = payoff(lots, sold, reb, winner)
    wi = 0 if winner == "UP" else 1
    return hold[wi], alt[wi], min(hold), min(alt), stats

def summarize(name, rows):
    if not rows:
        print("  %-44s n=0" % name); return
    dl = sorted(a - h for (h, a, *_ ) in rows)
    sold_q = sum(sum(s[1] for s in st) for *_, st in rows)
    reb_q = sum(sum(s[2] for s in st) for *_, st in rows)
    act = sum(1 for *_, st in rows if st)
    fl = [fa - fh for (_, _, fh, fa, _) in rows]
    n = len(dl); tot = sum(dl)
    per = (tot / sold_q) if sold_q else Z
    print("  %-44s win=%3d active=%3d dTot=%+.4f dMean/win=%+.5f worst=%+.4f best=%+.4f med=%+.4f "
          "sold=%.2f reb=%.2f d/contract_sold=%+.4f pos/neg=%d/%d floorD_min=%+.4f" %
          (name, n, act, tot, tot / n, dl[0], dl[-1], dl[n // 2], sold_q, reb_q, per,
           sum(1 for x in dl if x > 0), sum(1 for x in dl if x < 0), min(fl)))

def boot_ci(vals, n=2000):
    import random
    random.seed(1)
    if not vals:
        return (0, 0)
    ms = sorted(sum(random.choice(vals) for _ in vals) for _ in range(n))
    return float(ms[int(.025 * n)]), float(ms[int(.975 * n)])

def main(d):
    for tier, (books, fills, win) in (("A Friday 24w VENUE settlement", load_A(d)),
                                      ("B Dec4-5 STEP series PROXY settlement", load_B(d))):
        ws = [w for w in books if w in win and fills.get(w)]
        print("== Tier %s: windows with fills+settlement=%d (decisive=%d)" %
              (tier, len(ws), sum(1 for w in ws if win[w][1])))
        hold_tot = sum(run_window(books[w], fills[w], win[w][0], D(1), Z, 1, D("0.11"), D("0.5"), "taker", "taker", 240)[0] for w in ws)
        print("  HOLD (live inventory, modeled settlement) total %+.4f" % hold_tot)
        for subset in ("all", "decisive") if tier.startswith("B") else ("all",):
            W = ws if subset == "all" else [w for w in ws if win[w][1]]
            print(" -- subset %s (n=%d)" % (subset, len(W)))
            for sm, rm in (("taker", "taker"), ("maker", "maker"), ("maker", "taker")):
                for dd, rr in itertools.product(("0.03", "0.05", "0.10", "0.20"), ("0.00", "0.03", "0.05")):
                    rows = [run_window(books[w], fills[w], win[w][0], D(dd), D(rr), 1, D("0.11"), D("0.5"), sm, rm, 240) for w in W]
                    summarize("sell=%s rep=%s d=%s r=%s L=1" % (sm, rm, dd, rr), rows)
            print(" -- sensitivity (taker/taker d=0.05 r=0.03): latency, fee, haircut, cutoff")
            for L, coef, hair, tc in ((0, "0.11", "0.5", 240), (2, "0.11", "0.5", 240), (3, "0.11", "0.5", 240),
                                      (1, "0.07", "0.5", 240), (1, "0.15", "0.5", 240), (1, "0.11", "0.2", 240),
                                      (1, "0.11", "1.0", 240), (1, "0.11", "0.5", 180), (1, "0.11", "0.5", 120)):
                rows = [run_window(books[w], fills[w], win[w][0], D("0.05"), D("0.03"), L, D(coef), D(hair), "taker", "taker", tc) for w in W]
                summarize("L=%d coef=%s hair=%s tsell<%d" % (L, coef, hair, tc), rows)
            rows = [run_window(books[w], fills[w], win[w][0], D("0.05"), D("0.03"), 1, D("0.11"), D("0.5"), "taker", "taker", 240) for w in W]
            print("  bootstrap 95%% CI of total delta (taker/taker d=.05 r=.03): [%+.4f, %+.4f]" %
                  boot_ci([a - h for (h, a, *_) in rows]))

if __name__ == "__main__":
    main(sys.argv[1])
