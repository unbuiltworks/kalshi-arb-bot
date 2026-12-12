"""Economics breakdown, unphased vs PAIR (phased=2), on the SAME held-out windows and fill model as sim_ww.py
(the run loop below is sim_ww.run with per-phase counters; results are identical). OFFLINE, SIMULATED.
Usage: python econ_ww.py cache.pkl lat [qshare=0.5]"""
import os, pickle, sys
from collections import defaultdict
from decimal import Decimal as D
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sim_ww
from sim_ww import WW, U, DN, TOK


def ph(t):
    return 0 if t < 120 else (1 if t < 210 else 2)


def run(win, cfg, lat, qs):
    sec = defaultdict(list)
    for t, tok, px, sz, _ in win["trades"]:
        sec[t].append((TOK[tok], D(str(round(px, 2))), D(str(sz))))
    last = {U: None, DN: None}
    qty = {U: D(0), DN: D(0)}; cost = {U: D(0), DN: D(0)}; fills = []
    od = None
    placed = [0, 0, 0]; filled = [0, 0, 0]; shares = [D(0)] * 3
    for t in range(300):
        for tok, px, sz in sec.get(t, ()):
            if od and tok == od["side"] and t >= od["act"] and px <= od["px"] - WW.TICK and od["rem"] > 0:
                f = min(od["rem"], D(str(qs)) * sz).quantize(D("0.0001"))
                od["rem"] -= f; qty[tok] += f; cost[tok] += f * od["px"]; fills.append((tok, f, f * od["px"]))
                filled[ph(t)] += 1; shares[ph(t)] += f
            last[tok] = px
        if od and (od["rem"] <= 0 or (od["cx"] is not None and t >= od["cx"])):
            od = None
        if last[U] is None or last[DN] is None:
            continue
        b = last[U]; a = max(b + WW.TICK, 1 - last[DN])
        if not (0 < b < a < 1):
            continue
        o, _ = WW.propose(qty=qty, cost=cost, pending=[], fills=fills,
                          book={"bid": str(b), "ask": str(a)}, t_in_window_s=t, cfg=cfg)
        if od:
            if od["cx"] is None and (o is None or o["side"] != od["side"] or o["price"] != od["px"]):
                od["cx"] = t + lat
            continue
        if o is not None:
            od = dict(side=o["side"], px=o["price"], rem=o["qty"], act=t + lat, cx=None); placed[ph(t)] += 1
    w = TOK[win["win"]]
    net = qty[w] - cost[U] - cost[DN]
    m = min(qty[U], qty[DN])
    pair = sum(cost[x] / qty[x] for x in (U, DN)) if m > 0 else None
    matched = m * (1 - pair) if m > 0 else D(0)
    return dict(net=float(net), matched=float(matched), unm=float(net - matched), m=float(m),
                acq=float(qty[U] + qty[DN]), cap=float(cost[U] + cost[DN]), pair=None if pair is None else float(pair),
                placed=placed, filled=filled, shares=[float(x) for x in shares])


def pct(v, p):
    v = sorted(v); return v[min(len(v) - 1, int(p * len(v)))]


if __name__ == "__main__":
    W = pickle.load(open(sys.argv[1], "rb")); lat = int(sys.argv[2]); qs = float(sys.argv[3]) if len(sys.argv) > 3 else 0.5
    keys = sorted(W); cut = int(len(keys) * 0.6); idx = range(cut, len(keys))
    arms = (("unphased", dict(WW.DEFAULTS)), ("phased=2", dict(WW.DEFAULTS, phased=D(2))))
    print("lat %ds qshare %.2f held-out n=%d (SIMULATED)" % (lat, qs, len(idx)))
    for name, cfg in arms:
        r = [run(W[keys[i]], cfg, lat, qs) for i in idx]; n = len(r)
        S = lambda k: sum(x[k] for x in r)
        pairs = [x["pair"] for x in r if x["pair"] is not None]
        wpair = sum(x["pair"] * x["m"] for x in r if x["pair"] is not None) / max(1e-9, S("m"))
        print("== %s" % name)
        print("  net %+.4f  matched %+.4f  unmatched %+.4f $/w | matched shares %.3f/w  acquired %.3f/w  "
              "completion %.3f | capital %.3f $/w  $/$ %+.4f"
              % (S("net") / n, S("matched") / n, S("unm") / n, S("m") / n, S("acq") / n, 2 * S("m") / S("acq"),
                 S("cap") / n, S("net") / S("cap")))
        print("  matched margin per pair %+.4f $/share  unmatched shares %.3f/w  loss per unmatched share %+.4f"
              % (S("matched") / S("m"), (S("acq") - 2 * S("m")) / n, S("unm") / max(1e-9, S("acq") - 2 * S("m"))))
        print("  windows with a pair %d  pair cost (share-weighted) %.4f  per-window p25/p50/p75 %.3f/%.3f/%.3f"
              % (len(pairs), wpair, pct(pairs, .25), pct(pairs, .5), pct(pairs, .75)))
        for i, p in enumerate(("early<120", "middle120-210", "late>=210")):
            print("  %-14s placed %.2f  fills %.2f  shares %.3f per window"
                  % (p, sum(x["placed"][i] for x in r) / n, sum(x["filled"][i] for x in r) / n,
                     sum(x["shares"][i] for x in r) / n))
