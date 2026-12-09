"""EVIDENCE-BASED READINESS per family (sport x type) for a bounded live
probe of spread / total markets. THEORETICAL inputs; the verdict is about
what a probe RISKS, not about expected profit.

 (a) HARD GATE  every recorded, strictly resolved pair that has settled on
     both venues settled THE SAME WAY (>= A_MIN pairs, zero disagreements;
     settle_check.py). Removes mapping / orientation / settlement risk.
 (b) FAIR AVAILABLE  in play, the independent fair is usable (two-sided
     international book within the rule's width: 3c for `mid`, 8c for
     `book`) for >= B_MIN of the time. Below that the family mostly sits
     out and a probe learns nothing.
 (c) NOT WORSE THAN THE BOOK WE ALREADY TRADE  adverse selection of
     would-be fills, measured where it can be measured quickly: every time
     the US book reaches a maker bid at the conservative international
     price (rule edge-0c in rules.py: a bid at min(US touch, international
     best bid)), the markout against the US mid +30 s and +120 s later.
     Pass when the family's mean markout is not significantly below the
     CFB-moneyline benchmark on the same evaluator (difference + 2 SE >= 0)
     at both horizons, on >= C_MIN such fills. The probe itself bids 2c
     LOWER than these gauge fills, so its fills are a subset reached later.
 (d) BOUNDED  worst case under the probe's limits is a stated dollar figure
     (see the packet); not data-dependent.
READY-FOR-PROBE = a, b and c pass. usage (repo root):
  readiness.py <rec_dir> [--from <epoch>] [--until <epoch>] [--mode mid|book]"""
import glob, json, math, sys, time, urllib.request
from collections import defaultdict
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
sys.path.insert(0, 'analysis/l5/sports/market_types')
import common as C                                    # noqa: E402
import replay as R                                    # noqa: E402
import rules as RU                                    # noqa: E402
from src import pmus_directional_backtest as B        # noqa: E402

A_MIN, B_MIN, C_MIN = 6, 0.50, 15


def get(u):
    for _ in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(
                    u, headers={"User-Agent": "research-client"}),
                    timeout=20) as r:
                return json.load(r)
        except Exception:                                 # noqa: BLE001
            time.sleep(1.5)
    return None


def ms(xs):
    n = len(xs)
    if n < 2:
        return n, (xs[0] if xs else float("nan")), float("nan")
    m = sum(xs) / n
    return n, m, math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1) / n)


def main():
    rec = sys.argv[1]
    arg = lambda k, d=None: sys.argv[sys.argv.index(k) + 1] \
        if k in sys.argv else d                          # noqa: E731
    t0 = float(arg("--from", 0))
    t1 = float(arg("--until", 9e18))
    width = 0.08 if arg("--mode", "mid") == "book" else 0.03
    raw, kind = R.load(rec)
    raw = {s: [f for f in fs if t0 <= f["t"] <= t1] for s, fs in raw.items()}
    raw = {s: f for s, f in raw.items() if len(f) >= 30}
    meta = B.fetch_meta(sorted(raw), rec + "/market_meta.json")
    pairs = {}
    for p in sorted(glob.glob(rec + "/pairs_*.json")):
        for x in json.load(open(p)):
            pairs[x["us"]] = x
    fam = lambda s: "%s:%s:%s" % ((s.split("-")[1],) + tuple(
        (kind.get(s) or ("?", "?"))[:2]))                # noqa: E731
    out = defaultdict(lambda: defaultdict(float))
    gauge = defaultdict(lambda: {30.0: [], 120.0: []})
    probe = defaultdict(int)
    for s, fs in raw.items():
        g = fam(s)
        a = out[g]
        # (a) settlement agreement
        o = meta.get(s, {}).get("outcome_yes")
        x = pairs.get(s)
        if o is not None and x:
            m = get("https://gamma-api.polymarket.com/markets?closed=true"
                    "&slug=" + x["intl"])
            try:
                v = float(json.loads(m[0]["outcomePrices"])[x["idx"]])
                if v in (0.0, 1.0):
                    a["both"] += 1
                    a["same"] += int(v) == int(o)
            except Exception:                             # noqa: BLE001
                pass
        # (b) fair availability in play
        st = (kind.get(s) or (None, None, None))[2]
        for i in range(len(fs) - 1):
            f = fs[i]
            if st is not None and f["t"] < st:
                continue
            w = min(fs[i + 1]["t"] - f["t"], 5.0)
            a["t"] += w
            if f["ib"] is not None and f["ia"] is not None and \
                    0 < float(f["ia"] - f["ib"]) <= width + 1e-9:
                a["ok"] += w
    typed = R.one_per_event(raw, kind, by_type=True)
    for s, fs in typed.items():
        pf = RU.prep(fs)
        fills, _ = RU.simulate("edge-0c", pf, None)
        for f in fills:
            for h in (30.0, 120.0):
                if h in f[3]:
                    gauge[fam(s)][h].append(f[3][h])
        probe[fam(s)] += len(RU.simulate(
            "edge-2c-w8" if width > 0.05 else "touch", pf, None)[0])
    # benchmark: CFB moneylines, same evaluator
    bench = {30.0: [], 120.0: []}
    try:
        ml = C.load("OOS_28nov")
        for s, f in ml[0].items():
            m = ml[1].get(s, {})
            if C.sport(s) != "cfb" or m.get("flip") is None:
                continue
            if m["flip"]:
                f = [dict(x, ib=None if x["ia"] is None else 1 - x["ia"],
                          ia=None if x["ib"] is None else 1 - x["ib"])
                     for x in f]
            for fl in RU.simulate("edge-0c", RU.prep(f), None)[0]:
                for h in (30.0, 120.0):
                    if h in fl[3]:
                        bench[h].append(fl[3][h])
    except Exception as exc:                              # noqa: BLE001
        print("benchmark unavailable:", type(exc).__name__)
    bs = {h: ms(bench[h]) for h in bench}
    print("benchmark (CFB moneylines, gauge fills): +30s %+.2fc ± %.2f (n=%d), +120s %+.2fc ± %.2f" % (
        bs[30.0][1] * 100, bs[30.0][2] * 100, bs[30.0][0],
        bs[120.0][1] * 100, bs[120.0][2] * 100))
    print("| family | (a) settled same / both | (b) fair usable in play (rule %.0fc) | (c) gauge fills | markout +30s c | +120s c | vs benchmark +30s / +120s (diff + 2 SE) | probe-rule fills | verdict |" % (width * 100))
    print("|---|---|---|---|---|---|---|---|---|")
    res = {}
    for g in sorted(out):
        a = out[g]
        pa = a["both"] >= A_MIN and a["same"] == a["both"]
        fa = a["both"] > 0 and a["same"] != a["both"]
        sb = a["ok"] / a["t"] if a["t"] else 0.0
        pb = sb >= B_MIN
        cs, ok_c, n_c = [], True, len(gauge[g][30.0])
        for h in (30.0, 120.0):
            n, m, se = ms(gauge[g][h])
            bn, bm, bse = bs[h]
            if n < 2 or bn < 2:
                cs.append("-")
                ok_c = False
                continue
            up = (m - bm) + 2 * math.sqrt(se ** 2 + bse ** 2)
            cs.append("%+.2f" % (up * 100))
            ok_c = ok_c and up >= 0
        pc_ = ok_c and n_c >= C_MIN
        why = []
        if fa:
            why.append("SETTLEMENT DISAGREEMENT")
        elif not pa:
            why.append("a: %d/%d settled pairs" % (a["both"], A_MIN))
        if not pb:
            why.append("b: %.0f%% < %.0f%%" % (sb * 100, B_MIN * 100))
        if not pc_:
            why.append("c: %d/%d gauge fills" % (n_c, C_MIN)
                       if n_c < C_MIN else "c: worse than benchmark")
        v = "REJECT" if fa else "READY-FOR-PROBE" if not why else \
            "NOT YET (" + "; ".join(why) + ")"
        res[g] = v
        m30, m120 = ms(gauge[g][30.0]), ms(gauge[g][120.0])
        print("| %s | %d / %d | %.0f%% | %d | %s | %s | %s | %d | %s |" % (
            g, a["same"], a["both"], sb * 100, n_c,
            "%+.2f ± %.2f" % (m30[1] * 100, m30[2] * 100) if m30[0] > 1 else "-",
            "%+.2f ± %.2f" % (m120[1] * 100, m120[2] * 100) if m120[0] > 1 else "-",
            " / ".join(cs), probe[g], v))
    json.dump(res, open(rec + "/readiness.json", "w"), indent=1,
              sort_keys=True)


if __name__ == "__main__":
    main()
