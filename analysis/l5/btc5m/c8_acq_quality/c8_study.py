"""C8 acquisition-quality study (MODELED; offline, public 2 s recorder quotes; never a live path).

Base: prepair_tape_study.py (D_proxy seed + complement; C7 pre-pair heavy-side adds from the REAL scorer).
The add generator is the C7 UNCONDITIONAL model (pre_pcomp 1, pre_resid 0); the calibrated C7 never adds.
C8 rules act ONLY on discretionary accumulation adds, never on arm D's seed or complement (see README):
  (a) CANCEL_ADVERSE  cancel/skip the resting add while the add side's mid fell > va over the last 5 rows (10 s)
  (b) STABLE          place an add only when the add side's 10 s velocity >= -vb (stabilised or recovering)
  (c) TAPER           add clip x 1/(1 + k * same-side excess shares / 0.5)
Diagnosis: per filled add, features observable at the row before the fill and the add's settled P&L
(paired window: 1 - px - complement px; one-sided: payoff - px). Top-of-book only: no depth/imbalance in rows.
Split: DIAG/TUNE = Nov 17-18 (rules frozen there), HOLDOUT = Nov 19-20 (Nov 20 alone also reported).

  python analysis/l5/btc5m/c8_acq_quality/c8_study.py ROWS.json [diag|eval]
"""
import collections
import json
import os
import sys
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "../../../..")))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "../c7_acquisition")))
from src import l5_btc5m_c7 as C7  # noqa: E402
from prepair_tape_study import caps_ok, SEED_TICKS, QTY, T_SEED, T_END  # noqa: E402

Z = D("0")
UNC = {"prepair": "EV", "pre_adverse": "0.035", "rep_qty": "0.15", "rep_margin": "0.04", "rep_adverse": "0.02",
       "pre_pcomp": "1", "pre_resid": "0"}


def side_q(side, bid, ask):
    return (bid, ask) if side == "UP" else (1 - ask, 1 - bid)


def run(qs, arm, fm, rule=None, log=None):
    """arm: D | C7U | C8; rule = {"va": , "vb": , "k": } (None entries off)."""
    th = D("0") if fm == "CENTRAL" else D("0.01")
    qs = [q for q in qs if q["t"] >= T_SEED]
    if len(qs) < 20:
        return None
    y = qs[0]["y"]
    b0, a0 = D(str(qs[0]["bid"])), D(str(qs[0]["ask"]))
    pu, pd = b0 - SEED_TICKS * C7.TICK, (1 - a0) - SEED_TICKS * C7.TICK
    first = None
    for i, q in enumerate(qs[1:], 1):
        if q["t"] > T_END:
            break
        bid, ask = D(str(q["bid"])), D(str(q["ask"]))
        if ask <= pu - th:
            first = ("UP", pu, i)
            break
        if bid >= 1 - pd + th:
            first = ("DOWN", pd, i)
            break
    if first is None:
        return {"kind": "none", "net": Z, "adds": []}
    h, pa, i0 = first
    lt = "DOWN" if h == "UP" else "UP"
    seed_c = pd if h == "UP" else pu
    qty, cost = {"UP": Z, "DOWN": Z}, {"UP": Z, "DOWN": Z}
    qty[h], cost[h] = QTY, QTY * pa
    p7 = C7.config({C7.ENV: json.dumps(UNC)})
    pre, adds, mids, paired = None, [], [], False
    for j, q in enumerate(qs[i0 + 1:]):
        if q["t"] > T_END:
            break
        bid, ask = D(str(q["bid"])), D(str(q["ask"]))
        hb, ha = side_q(h, bid, ask)
        mids.append((hb + ha) / 2)
        vel = mids[-1] - mids[-6] if len(mids) >= 6 else Z
        gap = qty[h] - qty[lt]
        _, cask = side_q(lt, bid, ask)
        if gap > 0 and cask <= seed_c - th:
            qty[lt] += gap
            cost[lt] += gap * seed_c
            paired = True
        if pre is not None:
            s, x, p, feat = pre
            if ha <= p - th:
                qty[s] += x
                cost[s] += x * p
                adds.append(dict(feat, qty=x, px=p))
                pre = None
        if paired:
            if qty[h] - qty[lt] > 0:
                paired = False
            else:
                break
        if arm == "D":
            continue
        t = D(str(q["t"]))
        if arm == "C8" and rule.get("va") is not None and vel < -rule["va"]:
            pre = None                      # (a) cancel the resting add during an adverse move
            continue
        if arm == "C8" and rule.get("vb") is not None and vel < -rule["vb"]:
            pre = None                      # (b) wait for stabilisation / recovery
            continue
        gap = qty[h] - qty[lt]
        pend = [(lt, gap, seed_c)] if gap > 0 else []
        own = [pre[:3]] if pre else []

        def fits(orders, _p=pend, _own=own):
            unc = [o for o in _own if o[0] in {x["side"] for x in orders}]
            ok = caps_ok(qty, cost, _p + unc + [(o["side"], o["qty"], o["price"]) for o in orders])
            return ok, ([] if ok else ["CAPS"]), ok
        cands, _ = C7.candidates(qty=qty, cost=cost, pending=pend, fills=[(h,)], book={"bid": bid, "ask": ask},
                                 t_in_window_s=t, fee=Z, c7=p7, own=own, fits=fits, pre_exclude={lt})
        if not cands:
            pre = None
            continue
        o = cands[0]
        x = o["qty"]
        if arm == "C8" and rule.get("k") is not None:     # (c) taper with same-side excess
            ex = (qty[h] - QTY) / QTY
            x = max(D("0.01"), (x / (1 + rule["k"] * ex)).quantize(D("0.01"), rounding="ROUND_FLOOR"))
        feat = {"t": float(t), "vel10": float(vel), "drift": float(mids[-1] - pa),
                "dist_mid": float(mids[-1] - o["price"]), "excess": float(qty[h] - QTY),
                "comp_gap": float(cask - seed_c), "spread": float(ha - hb)}
        pre = (o["side"], x, o["price"], feat)
    complete = qty[lt] >= qty[h]
    win_h = (h == "UP") == (y == 1)
    tc = cost["UP"] + cost["DOWN"]
    net = (qty["UP"] if y == 1 else qty["DOWN"]) - tc
    for a in adds:
        a["pnl"] = float(a["qty"] * ((1 - a["px"] - seed_c) if complete else ((1 if win_h else 0) - a["px"])))
        a["paired"] = complete
    return {"kind": "pair" if complete else "one", "net": net, "adds": adds}


def windows(path):
    rows = json.load(open(path))
    W = collections.defaultdict(list)
    for r in rows:
        if 0 < r["bid"] < r["ask"] < 1:
            W[r["slug"]].append(r)
    for w in W:
        W[w].sort(key=lambda x: x["t"])
    return W


def split(W):
    n = sorted(W)
    return {"TUNE_nov17_18": [w for w in n if "-11-17-" in w or "-11-18-" in w],
            "HOLDOUT_nov19_20": [w for w in n if "-11-19-" in w or "-11-20-" in w],
            "HOLDOUT_nov20_only": [w for w in n if "-11-20-" in w]}


def diag(W, ws):
    adds = []
    for w in ws:
        r = run(W[w], "C7U", "CENTRAL")
        if r:
            adds += r["adds"]
    print("DIAGNOSIS (TUNE only, CENTRAL): %d filled adds, total add P&L %+.3f, profitable %d" % (
        len(adds), sum(a["pnl"] for a in adds), sum(a["pnl"] > 0 for a in adds)))
    for f in ("vel10", "drift", "dist_mid", "t", "excess", "comp_gap", "spread"):
        xs = sorted(a[f] for a in adds)
        qs = [xs[int(len(xs) * k / 4)] for k in (1, 2, 3)]
        print("\n%s quartile cuts %s" % (f, ["%.3f" % v for v in qs]))
        print("| bucket | n | add P&L $ | mean/add | win rate |")
        print("|---|---|---|---|---|")
        for b in range(4):
            lo = -9e9 if b == 0 else qs[b - 1]
            hi = 9e9 if b == 3 else qs[b]
            sel = [a for a in adds if lo <= a[f] < hi]
            if sel:
                print("| Q%d | %d | %+.3f | %+.4f | %.2f |" % (b + 1, len(sel), sum(a["pnl"] for a in sel),
                                                         sum(a["pnl"] for a in sel) / len(sel),
                                                         sum(a["pnl"] > 0 for a in sel) / len(sel)))


GRID = ([{"va": D(v)} for v in ("0.00", "0.02", "0.04", "0.06")] +
        [{"vb": D(v)} for v in ("0.00", "0.01", "0.02")] +
        [{"k": D(v)} for v in ("1", "3")] +
        [{"va": D("0.02"), "k": D("3")}, {"vb": D("0.00"), "k": D("3")}])


def summarize(W, ws, arm, fm, rule=None):
    res = [r for r in (run(W[w], arm, fm, rule) for w in ws) if r]
    return res


def line(name, res, dres):
    net = sum(r["net"] for r in res)
    dn = sum(r["net"] for r in dres)
    adds = [a for r in res for a in r["adds"]]
    kept = sum(a["pnl"] for a in adds if a["paired"])
    resid = sum(a["pnl"] for a in adds if not a["paired"])
    one = sum(1 for r in res if r["kind"] == "one")
    return "| %s | %+.3f | %+.3f | %d | %+.3f | %+.3f | %+.3f | %d |" % (
        name, net, net - dn, len(adds), sum(a["pnl"] for a in adds), kept, resid, one)


HDR = ("| arm | net $ | vs D $ | adds filled | add net $ | add P&L in paired windows $ | add P&L in one-sided "
       "windows $ | one-sided windows |\n|---|---|---|---|---|---|---|---|")


def tune(W, ws):
    print("TUNE (Nov 17-18), both fill models")
    best = {}
    for fm in ("CENTRAL", "PESSIMISTIC"):
        d = summarize(W, ws, "D", fm)
        print("\n### TUNE / %s\n%s" % (fm, HDR))
        print(line("D", d, d))
        print(line("C7_uncond", summarize(W, ws, "C7U", fm), d))
        for g in GRID:
            r = summarize(W, ws, "C8", fm, g)
            nm = "C8 " + ",".join("%s=%s" % kv for kv in g.items())
            print(line(nm, r, d))
            best.setdefault(nm, []).append(sum(x["net"] for x in r) - sum(x["net"] for x in d))
    pick = max(best, key=lambda k: min(best[k]))
    print("\nFROZEN (max of min vs-D over both fill models on TUNE): %s %s" % (pick, best[pick]))


def evaluate(W, sp, rule):
    for name, ws in sp.items():
        for fm in ("CENTRAL", "PESSIMISTIC"):
            d = summarize(W, ws, "D", fm)
            print("\n### %s / %s (%d windows)\n%s" % (name, fm, len(ws), HDR))
            print(line("D", d, d))
            print(line("C7_uncond", summarize(W, ws, "C7U", fm), d))
            print(line("C8_frozen", summarize(W, ws, "C8", fm, rule), d))


if __name__ == "__main__":
    W = windows(sys.argv[1])
    sp = split(W)
    mode = sys.argv[2]
    print("MODELED (offline replay; not realized). $ totals.")
    if mode == "diag":
        diag(W, sp["TUNE_nov17_18"])
        tune(W, sp["TUNE_nov17_18"])
    else:
        rule = {k: D(v) for k, v in json.loads(sys.argv[3]).items()}
        print("FROZEN RULE", sys.argv[3])
        evaluate(W, sp, rule)
