"""Edge clip (PMUS_RN1_EDGE_CLIP_QTY=4, _MIN_USD=0.03) against the 2-contract
clip on both recorded slates, three fill models, gap guard on. OFFLINE /
THEORETICAL / PRE-REWARD; nothing here is realized.

    python3 analysis/l5/sports/throughput/edge_clip_eval.py

Writes edge_clip_result.json and EDGE_CLIP_20261129.txt beside this file.
Paired = sum over markets traded by either policy of (edge clip - clip 2)
settled P&L, +/- SE (n markets)."""
import json
import math
import multiprocessing as mp
import os
import sys
from collections import Counter
from decimal import Decimal as D
sys.path.insert(0, 'analysis/l5/sports/throughput')
import scale_common as SCM  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402

HERE = "analysis/l5/sports/throughput/"
L, U = SCM.LIVE_POL, SCM.UNL
EC = {"size_edge": [["0.03", "4"]], "size_edge_no_pause": True,
      "size_edge_complete": "4"}
PD = dict(L, pause_depth=True, pause_completions_normal=True)
D4 = dict(SCM.LIVE_SIM, max_markets=4, open_pace_per_min=3)
VAR = {
    "A every market quoting, live policy": ((L, U), (dict(L, **EC), U)),
    "B every market quoting, + pause-depth (deployed)": (
        (PD, U), (dict(PD, **EC), U)),
    "C 4 slots, pause-depth, pace 3/min (deployed)": (
        (PD, D4), (dict(PD, **EC), D4)),
    "D 2 slots, live policy": (
        (L, SCM.LIVE_SIM), (dict(L, **EC), SCM.LIVE_SIM)),
}
_DATA = {}
_BIG = Counter()
_ALL = Counter()


def _patch():
    """Tally, for every new opening/extension order, its size and how far
    behind its touch it was placed (script-side instrumentation only)."""
    dec, rep = B.Market.decide, B.Market._replace_inner

    def decide(self, f, flip):
        self._f = f
        return dec(self, f, flip)

    def replace(self, targets, t, *a):
        before = set(id(o) for o in self.orders.values())
        rep(self, targets, t, *a)
        f = getattr(self, "_f", None)
        for o in self.orders.values():
            if id(o) in before or o["role"] == "complete" or f is None:
                continue
            touch = f["yes_bid"] if o["side"] == "YES" \
                else 1 - f["yes_ask"]
            k = int(((touch - o["px"]) / D("0.01")).to_integral_value(
                rounding="ROUND_HALF_UP"))
            key = "at/inside" if k <= 0 else "%dc behind" % min(k, 4) \
                if k < 4 else ">=4c behind"
            _ALL[key] += 1
            if o["left"] > 2:
                _BIG[key] += 1
    B.Market.decide, B.Market._replace_inner = decide, replace


def job(arg):
    label, name, which, fill = arg
    if name not in _DATA:
        _DATA[name] = SCM.load(name)
    _BIG.clear()
    _ALL.clear()
    pol, sim = VAR[label][which]
    r = SCM.run(_DATA[name], pol, dict(sim, keep_fills=True), fill)
    s = SCM.summary(r)
    fl = [f for x in r["rows"] for f in x.get("fill_list") or []]
    s["contracts"] = sum(float(x["contracts"]) for x in r["rows"])
    s["big_fills"] = sum(1 for f in fl if f["qty"] > 2)
    s["open_fills"] = sum(1 for f in fl if f["role"] != "complete")
    s["big_orders"] = dict(_BIG)
    s["open_orders_by_depth"] = dict(_ALL)
    s["cancels"] = sum(int(x.get("cancels", 0)) for x in r["rows"])
    s["hours"] = SCM.hours(_DATA[name])
    per = {x["slug"]: (float(x["trading_pnl"] or 0), int(x["fills"]))
           for x in r["rows"]}
    return label, name, which, fill, s, per


def main():
    _patch()
    jobs = [(lab, n, w, f) for lab in VAR for n in SCM.SETS
            for w in (0, 1) for f in SCM.FILLS]
    res, per_all = {}, {}
    with mp.Pool(int(os.getenv("NPROC", "3")), initializer=_patch) as pool:
        for lab, n, w, f, s, per in pool.imap_unordered(job, jobs):
            res.setdefault(lab, {}).setdefault(n, {}).setdefault(
                f, {})["ec" if w else "base"] = s
            per_all[(lab, n, w, f)] = per
            print(lab[:1], n, f, w, s["pnl"], s["fills"], flush=True)
    out = []
    for lab in VAR:
        out.append("== %s" % lab)
        for n in SCM.SETS:
            for f in SCM.FILLS:
                b, v = per_all[(lab, n, 0, f)], per_all[(lab, n, 1, f)]
                d = [v[s][0] - b[s][0] for s in b if b[s][1] or v[s][1]]
                k = len(d)
                m = sum(d) / k if k else 0.0
                se = math.sqrt(sum((x - m) ** 2 for x in d) / (k - 1) / k
                               ) * k if k > 1 else 0.0
                c = res[lab][n][f]
                c["paired"] = [round(m * k, 3), round(se, 3), k]
                sb, sv = c["base"], c["ec"]
                big = sum(sv["big_orders"].values())
                tot = sum(sv["open_orders_by_depth"].values())
                out.append(
                    "%-9s %-7s clip2: %2d fills %5.1f ctr %+6.2f worst "
                    "%+5.2f unp$ %5.2f | edge-clip: %2d fills (%d above 2) "
                    "%5.1f ctr %+6.2f worst %+5.2f unp$ %5.2f | paired "
                    "%+5.2f +/- %4.2f (%d) | 4-lot orders %d of %d (%s)"
                    % (n, f, sb["fills"], sb["contracts"], sb["pnl"],
                       sb["worst"], sb["unp_peak"], sv["fills"],
                       sv["big_fills"], sv["contracts"], sv["pnl"],
                       sv["worst"], sv["unp_peak"], m * k, se, k, big, tot,
                       ", ".join("%s %d" % kv for kv in
                                 sorted(sv["big_orders"].items()))))
    json.dump(res, open(HERE + "edge_clip_result.json", "w"), indent=1,
              sort_keys=True)
    open(HERE + "EDGE_CLIP_20261129.txt", "w").write(
        "OFFLINE / THEORETICAL / PRE-REWARD. Edge clip 4 at edge >= 3c vs "
        "the conservative fair, against clip 2.\n" + "\n".join(out) + "\n")
    print("\n".join(out))


if __name__ == "__main__":
    main()
