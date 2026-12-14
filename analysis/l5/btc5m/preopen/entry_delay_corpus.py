"""Entry-delay economics of the arm D seed on the recorder corpus (MODELED; 2 s public quotes Nov 17-20).
Seed 0.5/side `ticks` below each touch at the first row with t >= s; maker fill by trade-through (CENTRAL at
the price, PESSIMISTIC one tick through); the complement rests at its seed price (D proxy); settled net.
Rows start ~2-4 s into the window (2 s cadence), so s in {0,1,2} all mean "first recorded row".

  python analysis/l5/btc5m/preopen/entry_delay_corpus.py ROWS.json
"""
import collections
import json
import sys


def run(qs, s, ticks, th):
    qs = [q for q in qs if q["t"] >= s]
    if len(qs) < 10:
        return None
    y, q0 = qs[0]["y"], qs[0]
    pu, pd = round(q0["bid"] - ticks * 0.01, 2), round(1 - q0["ask"] - ticks * 0.01, 2)
    fu = fd = None
    for q in qs[1:]:
        if q["t"] > 270:
            break
        if fu is None and q["ask"] <= pu - th:
            fu = q["t"]
        if fd is None and q["bid"] >= 1 - pd + th:
            fd = q["t"]
    qu, qd = (0.5 if fu else 0), (0.5 if fd else 0)
    net = (qu if y == 1 else qd) - qu * pu - qd * pd
    return ("pair" if fu and fd else "one" if fu or fd else "none"), net, q0["t"]


def main(p):
    W = collections.defaultdict(list)
    for r in json.load(open(p)):
        if 0 < r["bid"] < r["ask"] < 1:
            W[r["slug"]].append(r)
    for w in W:
        W[w].sort(key=lambda x: x["t"])
    print("MODELED. %d windows. $ totals at 0.5/side." % len(W))
    for ticks in (5, 0):
        for fm, th in (("CENTRAL", 0.0), ("PESSIMISTIC", 0.01)):
            print("\n### seed %d ticks below touch / %s" % (ticks, fm))
            print("| entry s | n | mean first row t | net $ | pairs | one-sided | none | one-sided net $ | pair net $ |")
            print("|---|---|---|---|---|---|---|---|---|")
            for s in (0, 5, 10, 15, 30):
                rr = [x for x in (run(W[w], s, ticks, th) for w in W) if x]
                c = collections.Counter(x[0] for x in rr)
                print("| %d | %d | %.1f | %+.3f | %d | %d | %d | %+.3f | %+.3f |" % (
                    s, len(rr), sum(x[2] for x in rr) / len(rr), sum(x[1] for x in rr), c["pair"], c["one"],
                    c["none"], sum(x[1] for x in rr if x[0] == "one"), sum(x[1] for x in rr if x[0] == "pair")))


if __name__ == "__main__":
    main(sys.argv[1])
