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
    for t in range(300):
        for tok, px, sz in sec.get(t, ()):
            if od and tok == od["side"] and t >= od["act"] and px <= od["px"] - WW.TICK and od["rem"] > 0:
                f = min(od["rem"], D(str(qs)) * sz).quantize(D("0.0001"))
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
                od["cx"] = t + lat
            continue
        if o is not None:
            od = dict(side=o["side"], px=o["price"], rem=o["qty"], act=t + lat, cx=None)
    w = TOK[win["win"]]
    net = qty[w] - cost[U] - cost[DN]
    return float(net), float(min(qty[U], qty[DN])), float(abs(qty[U] - qty[DN]))


def boot(v, B=1000, blk=12, seed=7):
    bl = [v[i:i + blk] for i in range(0, len(v), blk)]; rnd = random.Random(seed); m = []
    for _ in range(B):
        s = [x for _ in bl for x in rnd.choice(bl)]; m.append(sum(s) / len(s))
    m.sort(); return m[25], m[975]


if __name__ == "__main__":
    W = pickle.load(open(sys.argv[1], "rb")); phase = sys.argv[2]; lat = int(sys.argv[3]); qs = float(sys.argv[4])
    keys = sorted(W); cut = int(len(keys) * 0.6)
    idx = range(cut) if phase == "train" else range(cut, len(keys))
    base = dict(WW.DEFAULTS); ph = dict(WW.DEFAULTS, phased=D(1))
    rb = [run(W[keys[i]], base, lat, qs) for i in idx]
    rp = [run(W[keys[i]], ph, lat, qs) for i in idx]
    for n, r in (("PCT default (unphased)", rb), ("PCT default + phased=1", rp)):
        net = [x[0] for x in r]; lo, hi = boot(net)
        print("%s: n=%d mean %+.4f $/w [%+.4f, %+.4f] total %+.2f losing %d matched med %.2f unmatched>0 %d"
              % (n, len(net), sum(net) / len(net), lo, hi, sum(net), sum(x < -1e-9 for x in net),
                 sorted(x[1] for x in r)[len(r) // 2], sum(x[2] > 0 for x in r)))
    d = [a[0] - b[0] for a, b in zip(rp, rb)]; lo, hi = boot(d)
    print("phased minus unphased: %+.4f $/w [%+.4f, %+.4f]" % (sum(d) / len(d), lo, hi))
