"""Drive src/l5_btc5m_winwin_seed.propose() (the executor's own module) through sim.py's fill model:
touch-through by one tick, qshare partial fills, latency on place and cancel, maker fee 0, one resting order,
book = (last UP print, 1 - last DOWN print). OFFLINE, SIMULATED; not venue-confirmed; replay parity with live
is NOT established. Usage: python sim_ww.py cache.pkl heldout|train lat qshare"""
import os, pickle, random, sys
from collections import defaultdict
from decimal import Decimal as D
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), *[".."] * 5)))
from src import l5_btc5m_winwin_seed as WW
U, DN = WW.UP, WW.DOWN
TOK = {"U": U, "D": DN}


def run(win, cfg, lat=2, qs=0.5):
    sec = defaultdict(list)
    for t, tok, px, sz, _ in win["trades"]:
        sec[t].append((TOK[tok], D(str(round(px, 2))), D(str(sz))))
    last = {U: None, DN: None}
    qty = {U: D(0), DN: D(0)}; cost = {U: D(0), DN: D(0)}; fills = []
    od = None
    act = [0, 0, 0]                      # orders placed, orders with >= 1 fill, orders cancelled
    for t in range(300):
        for tok, px, sz in sec.get(t, ()):
            if od and tok == od["side"] and t >= od["act"] and px <= od["px"] - WW.TICK and od["rem"] > 0:
                f = min(od["rem"], D(str(qs)) * sz).quantize(D("0.0001"))
                if not od.get("hit"):
                    od["hit"] = 1; act[1] += 1
                od["rem"] -= f; qty[tok] += f; cost[tok] += f * od["px"]; fills.append((tok, f, f * od["px"]))
            last[tok] = px
        if od and (od["rem"] <= 0 or (od["cx"] is not None and t >= od["cx"])):
            od = None
        if last[U] is None or last[DN] is None:
            continue
        b = last[U]; a = max(b + WW.TICK, 1 - last[DN])
        if not (0 < b < a < 1):
            continue
        # as the executor: this mode's own resting order is excluded from `pending`; one order at a time
        o, _ = WW.propose(qty=qty, cost=cost, pending=[], fills=fills,
                          book={"bid": str(b), "ask": str(a)}, t_in_window_s=t, cfg=cfg)
        if od:
            if od["cx"] is None and (o is None or o["side"] != od["side"] or o["price"] != od["px"]):
                od["cx"] = t + lat; act[2] += 1
            continue
        if o is not None:
            od = dict(side=o["side"], px=o["price"], rem=o["qty"], act=t + lat, cx=None); act[0] += 1
    w = TOK[win["win"]]
    net = qty[w] - cost[U] - cost[DN]
    m = min(qty[U], qty[DN])
    mc = sum(m * cost[x] / qty[x] for x in (U, DN) if qty[x] > 0)       # matched shares at each side's avg cost
    matched = m - mc                                                     # matched profit (counted once)
    acq = qty[U] + qty[DN]
    return (float(net), float(m), float(abs(qty[U] - qty[DN])), float(matched), float(net - matched),
            float(cost[U] + cost[DN]), float(2 * m / acq) if acq > 0 else 0.0, act)


def boot(v, B=1000, blk=12, seed=7):
    bl = [v[i:i + blk] for i in range(0, len(v), blk)]; rnd = random.Random(seed); m = []
    for _ in range(B):
        s = [x for _ in bl for x in rnd.choice(bl)]; m.append(sum(s) / len(s))
    m.sort(); return m[25], m[975]


def summary(n, r):
    net = [x[0] for x in r]; lo, hi = boot(net)
    return ("%s: n=%d mean %+.4f $/w [%+.4f, %+.4f] total %+.2f losing %d worst %+.3f matched tot %.1f med %.2f "
            "unmatched>0 %d max_unmatched %.2f"
            % (n, len(net), sum(net) / len(net), lo, hi, sum(net), sum(x < -1e-9 for x in net), min(net),
               sum(x[1] for x in r), sorted(x[1] for x in r)[len(r) // 2], sum(x[2] > 0 for x in r),
               max(x[2] for x in r))
            + "\n    matched_profit %+.4f $/w  unmatched_settlement %+.4f $/w  capital %.3f $/w  completion %.3f "
              "(2*matched/acquired, pooled)  orders/w placed %.2f filled %.2f cancelled %.2f"
            % (sum(x[3] for x in r) / len(r), sum(x[4] for x in r) / len(r), sum(x[5] for x in r) / len(r),
               2 * sum(x[1] for x in r) / max(1e-9, sum(2 * x[1] + x[2] for x in r)),
               *(sum(x[7][i] for x in r) / len(r) for i in range(3))))


def paired(a, b, la, lb):
    d = [x[0] - y[0] for x, y in zip(a, b)]; lo, hi = boot(d)
    return "%s minus %s: %+.4f $/w [%+.4f, %+.4f]" % (la, lb, sum(d) / len(d), lo, hi)


if __name__ == "__main__":
    # extra args: key=value overrides for the phased=2 arm (e.g. pair_q=0.25 pair_margin_early=0.1)
    W = pickle.load(open(sys.argv[1], "rb")); phase = sys.argv[2]; lat = int(sys.argv[3]); qs = float(sys.argv[4])
    over = dict(a.split("=", 1) for a in sys.argv[5:] if a != "--pair-only")
    keys = sorted(W); cut = int(len(keys) * 0.6)
    idx = range(cut) if phase == "train" else range(cut, len(keys))
    base = dict(WW.DEFAULTS); ph = dict(WW.DEFAULTS, phased=D(1))
    p2 = dict(WW.DEFAULTS, phased=D(2), **{k: D(v) for k, v in over.items()})
    r2 = [run(W[keys[i]], p2, lat, qs) for i in idx]
    print("phased=2 params:", {k: str(p2[k]) for k in ("pair_q", "pair_margin_early", "pair_margin_late",
                                                        "max_imbalance_shares")})
    if "--pair-only" in sys.argv:
        print(summary("PAIR phased=2", r2)); sys.exit(0)
    rb = [run(W[keys[i]], base, lat, qs) for i in idx]
    rp = [run(W[keys[i]], ph, lat, qs) for i in idx]
    for n, r in (("PCT default (unphased)", rb), ("PCT default + phased=1", rp), ("PAIR phased=2", r2)):
        print(summary(n, r))
    print(paired(rp, rb, "phased=1", "unphased"))
    print(paired(r2, rp, "phased=2", "phased=1"))
    print(paired(r2, rb, "phased=2", "unphased"))
