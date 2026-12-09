#!/usr/bin/env python3
"""Opening-price bucket economics (OFFLINE research, aggregates only).

Unit of observation: one (trader, market) episode. The OPENING is the trader's first
BUY in the market (all BUY fills in that first second on the same outcome are merged).
Bucket = opening price in cents.

Per episode:
  paired     : trader later BUYs the opposite outcome in the same market
  t_complete : seconds from opening to first opposite BUY
  pair_cost  : VWAP(Up buys) + VWAP(Down buys)  (paired episodes only)
  matched    : M*(1 - pair_cost), M = min(qUp, qDown)            -> depends only on pair cost
  residual   : excess shares of heavy side * (win?1:0) - excess * VWAP(heavy)
  net        : settlement payout of final position + SELL proceeds - BUY cost
               (gross of fees; activity rows carry no fee field; MERGE treated as $1 per pair,
                which equals the settlement value of a matched pair)
  net/share  : net / shares bought ;  ROC : net / dollars bought
Calibration: unpaired episodes, opened-side win rate vs opening price.
Markouts (reference wallets): pooled public fills of all reference wallets act as a sparse
pseudo-tape (Up-equivalent price); markout at +5/15/60 s = next pooled print after t+h, from
the opened side. Coverage is reported. Ours: recorder tape markouts after fill.
Maker/taker (wallets): inference only. A wallet row sharing its transaction hash with >=2
other rows of the same wallet/outcome/second is labelled "likely taker" (one taker order
sweeping several makers settles as one tx with several fills); otherwise "single-fill/ambiguous".
This is a weak heuristic (makers also appear in multi-fill txs); treat as indicative only.
Holdout: chronological 70/30 split of episodes per trader. Bootstrap 2000 resamples of
episodes; Holm correction across the 9 bucket-vs-rest tests.

Usage: python3 price_buckets.py --wallets DIR --bonereaper ACT.jsonl --br-outcomes OUT.json \
         --ours ROWS.jsonl --sports FILLS.csv --out results.json
"""
import argparse, csv, json, math, random, statistics as st
from collections import defaultdict
from datetime import datetime

BUCKETS = [(1, 10), (11, 20), (21, 30), (31, 40), (41, 60), (61, 70), (71, 80), (81, 90), (91, 99)]
SPLIT = [(41, 50), (51, 60)]
TREM = [(240, 1e9, ">240"), (120, 240, "120-240"), (60, 120, "60-120"), (30, 60, "30-60"), (-1e9, 30, "<30")]
rng = random.Random(7)


def bkt(c, bl=BUCKETS):
    for lo, hi in bl:
        if lo <= c <= hi:
            return f"{lo}-{hi}"
    return None


def trem_lbl(s):
    for lo, hi, n in TREM:
        if lo <= s < hi:
            return n
    return None


def boot(xs, f=st.mean, n=2000):
    if len(xs) < 2:
        return None
    v = sorted(f([xs[rng.randrange(len(xs))] for _ in xs]) for _ in range(n))
    return [round(v[int(.025 * n)], 4), round(v[int(.975 * n)], 4)]


def perm_p(a, b, n=2000):
    """two-sided permutation p for mean(a)-mean(b)."""
    if len(a) < 3 or len(b) < 3:
        return None
    obs = abs(st.mean(a) - st.mean(b)); pool = a + b; k = 0
    for _ in range(n):
        rng.shuffle(pool)
        if abs(st.mean(pool[:len(a)]) - st.mean(pool[len(a):])) >= obs:
            k += 1
    return (k + 1) / (n + 1)


def holm(ps):
    idx = sorted((p, i) for i, p in enumerate(ps) if p is not None)
    m = len(idx); out = [None] * len(ps); run = 0
    for r, (p, i) in enumerate(idx):
        run = max(run, min(1, (m - r) * p)); out[i] = round(run, 4)
    return out


# ---------------------------------------------------------------- loaders
def load_wallet(path, outcomes, name):
    fills = defaultdict(list); merges = defaultdict(float)
    for l in open(path):
        d = json.loads(l); s = d.get("slug") or ""
        if not s.startswith("btc-updown-5m-") or s not in outcomes:
            continue
        if d["type"] == "MERGE":
            merges[s] += float(d.get("size") or 0)
        if d["type"] != "TRADE":
            continue
        fills[s].append(d)
    eps = []
    for s, fl in fills.items():
        o = outcomes[s]; win = o["oc"][[float(x) for x in o["op"]].index(1.0)] if 1.0 in [float(x) for x in o["op"]] else None
        if win is None:
            continue
        T0 = int(s.rsplit("-", 1)[1])
        fl.sort(key=lambda d: d["timestamp"])
        txc = defaultdict(int)
        for d in fl:
            txc[(d["transaction_hash"], d["outcome"])] += 1
        buys = [d for d in fl if d["side"] == "BUY"]
        if not buys:
            continue
        o0 = buys[0]; side = o0["outcome"]; t0 = o0["timestamp"]
        first = [d for d in buys if d["timestamp"] == t0 and d["outcome"] == side]
        oq = sum(float(d["size"]) for d in first); ousd = sum(float(d["usdc_size"]) for d in first)
        opx = ousd / oq if oq else float(o0["price"])
        q = defaultdict(float); c = defaultdict(float); sellp = 0.0
        for d in fl:
            if d["side"] == "BUY":
                q[d["outcome"]] += float(d["size"]); c[d["outcome"]] += float(d["usdc_size"])
            else:
                q[d["outcome"]] -= float(d["size"]); sellp += float(d["usdc_size"])
        opp = [d for d in buys if d["outcome"] != side]
        bq = {k: sum(float(d["size"]) for d in buys if d["outcome"] == k) for k in ("Up", "Down")}
        bc = {k: sum(float(d["usdc_size"]) for d in buys if d["outcome"] == k) for k in ("Up", "Down")}
        cost = bc["Up"] + bc["Down"]; shares = bq["Up"] + bq["Down"]
        net = max(q[win], 0) + sellp - cost  # merged pairs pay $1 = settlement value of a pair
        paired = bool(opp)
        pc = (bc["Up"] / bq["Up"] + bc["Down"] / bq["Down"]) if paired else None
        M = min(bq["Up"], bq["Down"]) if paired else 0.0
        heavy = "Up" if bq["Up"] >= bq["Down"] else "Down"; ex = abs(bq["Up"] - bq["Down"])
        vh = bc[heavy] / bq[heavy] if bq[heavy] else 0
        eps.append(dict(trader=name, m=s, t=t0, T0=T0, side=side, px=opx, c=round(opx * 100),
                        trem=300 - (t0 - T0), paired=paired,
                        tc=(opp[0]["timestamp"] - t0) if paired else None, pair_cost=pc,
                        matched=M * (1 - pc) if paired else 0.0,
                        resid=ex * ((1 if heavy == win else 0) - vh),
                        net=net, cost=cost, shares=shares, won=(side == win),
                        open_shares=oq,
                        taker=any(txc[(d["transaction_hash"], d["outcome"])] >= 3 for d in first)))
    return eps


def pseudo_tape(paths):
    """Up-equivalent price prints from all reference wallets' public fills."""
    tape = defaultdict(list)
    for p in paths:
        for l in open(p):
            d = json.loads(l)
            if d.get("type") != "TRADE" or not (d.get("slug") or "").startswith("btc-updown-5m-"):
                continue
            px = float(d["price"]); up = px if d["outcome"] == "Up" else 1 - px
            tape[d["slug"]].append((d["timestamp"], up))
    for k in tape:
        tape[k].sort()
    return tape


def add_markouts(eps, tape):
    import bisect
    for e in eps:
        tp = tape.get(e["m"], []); ts = [x[0] for x in tp]
        sgn = 1 if e["side"] == "Up" else -1
        p0 = e["px"] if e["side"] == "Up" else 1 - e["px"]
        for h in (5, 15, 60):
            i = bisect.bisect_left(ts, e["t"] + h)
            e[f"mo{h}"] = sgn * (tp[i][1] - p0) if i < len(tp) and tp[i][0] - (e["t"] + h) <= 10 else None
        # ex-ante drift of the opened side over the prior 60 s, and ex-ante volatility proxy
        pre = [u for t, u in tp if e["t"] - 60 <= t < e["t"]]
        e["drift60"] = sgn * (p0 - pre[0]) if pre else None
        e["vol60"] = (max(pre) - min(pre)) if len(pre) >= 3 else None


def load_ours(path):
    rows = [json.loads(l) for l in open(path)]
    by = defaultdict(list)
    for r in rows:
        if (r.get("filled_qty") or 0) > 0 and r["role"] in ("OPENING", "COMPLETION"):
            by[r["market"]].append(r)
    eps = []
    for m, rs in by.items():
        rs.sort(key=lambda r: r["fill"]["t_in_window_s"])
        op = rs[0]; side = op["side"]
        q = defaultdict(float); c = defaultdict(float); net = 0.0
        for r in rs:
            q[r["side"]] += r["filled_qty"]; c[r["side"]] += r["filled_qty"] * r["price"]
            net += r["filled_qty"] * r["value_at_settlement_per_share"] - (r.get("fee") or 0)
        opp = [r for r in rs if r["side"] != side]; paired = bool(opp)
        won = op["value_at_settlement_per_share"] > 0
        pc = (c["UP"] / q["UP"] + c["DOWN"] / q["DOWN"]) if paired else None
        M = min(q["UP"], q["DOWN"]) if paired else 0
        mo = op["fill"].get("markout") or {}
        eps.append(dict(trader="ours", m=m, t=op["campaign"] + m, side=side, px=op["price"], c=round(op["price"] * 100),
                        trem=300 - op["fill"]["t_in_window_s"], paired=paired,
                        tc=(opp[0]["fill"]["t_in_window_s"] - op["fill"]["t_in_window_s"]) if paired else None,
                        pair_cost=pc, matched=M * (1 - pc) if paired else 0.0, resid=net - (M * (1 - pc) if paired else 0),
                        net=net, cost=sum(c.values()), shares=sum(q.values()), won=won, open_shares=op["filled_qty"],
                        taker=False, mo5=mo.get("mo_5s"), mo15=mo.get("mo_15s"), mo60=mo.get("mo_60s"),
                        drift60=None, vol60=None))
    return eps


def load_sports(path):
    by = defaultdict(list)
    for r in csv.DictReader(open(path)):
        by[(r["camp"], r["slug"])].append(r)
    eps = []
    for (camp, slug), rs in by.items():
        rs.sort(key=lambda r: r["t"])
        ops = [r for r in rs if r["role"] == "opening"]
        if not ops:
            continue
        op = ops[0]; side = op["side"]; t0 = datetime.fromisoformat(op["t"]).timestamp()
        opp = [r for r in rs if r["side"] != side]; paired = bool(opp)
        q = defaultdict(float); c = defaultdict(float); net = 0.0
        for r in rs:
            q[r["side"]] += float(r["qty"]); c[r["side"]] += float(r["qty"]) * float(r["px"])
            net += float(r["settled_old"] or 0)
        pc = (c["YES"] / q["YES"] + c["NO"] / q["NO"]) if paired else None
        M = min(q["YES"], q["NO"]) if paired else 0
        px = float(op["px"])
        mo = lambda k: (float(op[k]) if op[k] not in ("", None) else None)
        eps.append(dict(trader="sports_ours", m=slug, t=t0, side=side, px=px, c=round(px * 100), trem=None,
                        paired=paired, tc=(datetime.fromisoformat(opp[0]["t"]).timestamp() - t0) if paired else None,
                        pair_cost=pc, matched=M * (1 - pc) if paired else 0, resid=net - (M * (1 - pc) if paired else 0),
                        net=net, cost=sum(c.values()), shares=sum(q.values()),
                        won=float(op["settled_old"] or 0) > 0, open_shares=float(op["qty"]), taker=False,
                        mo5=None, mo15=mo("mk30"), mo60=mo("mk300"), drift60=None, vol60=None))
    return eps


# ---------------------------------------------------------------- summarise
def summ(es):
    if not es:
        return {"n": 0}
    nps = [e["net"] / e["shares"] for e in es if e["shares"] > 0]
    roc = [e["net"] / e["cost"] for e in es if e["cost"] > 0]
    pr = [1.0 if e["paired"] else 0.0 for e in es]
    un = [e for e in es if not e["paired"]]
    pcs = [e["pair_cost"] for e in es if e["paired"]]
    tcs = sorted(e["tc"] for e in es if e["paired"])
    mo = {h: [e[f"mo{h}"] for e in es if e.get(f"mo{h}") is not None] for h in (5, 15, 60)}
    r = lambda x, k=4: None if x is None else round(x, k)
    return dict(
        n=len(es), pair_rate=r(st.mean(pr)), pair_rate_ci=boot(pr),
        t_complete_med_s=r(tcs[len(tcs) // 2], 1) if tcs else None,
        pair_cost_mean=r(st.mean(pcs)) if pcs else None, pair_cost_ci=boot(pcs),
        unpaired_n=len(un), unpaired_win=r(st.mean([1.0 if e["won"] else 0 for e in un])) if un else None,
        unpaired_implied=r(st.mean([e["px"] for e in un])) if un else None,
        unpaired_loss_usd=r(sum(e["net"] for e in un if e["net"] < 0), 2),
        matched_usd=r(sum(e["matched"] for e in es), 2), resid_usd=r(sum(e["resid"] for e in es), 2),
        net_usd=r(sum(e["net"] for e in es), 2), cost_usd=r(sum(e["cost"] for e in es), 2),
        net_per_share=r(st.mean(nps)) if nps else None, net_per_share_ci=boot(nps),
        roc_pooled=r(sum(e["net"] for e in es) / sum(e["cost"] for e in es)) if sum(e["cost"] for e in es) else None,
        roc_ci=boot(roc), shares=r(sum(e["shares"] for e in es), 1),
        open_shares_med=r(sorted(e["open_shares"] for e in es)[len(es) // 2], 2),
        mo5=r(st.mean(mo[5])) if mo[5] else None, mo15=r(st.mean(mo[15])) if mo[15] else None,
        mo60=r(st.mean(mo[60])) if mo[60] else None, mo_cov=r(len(mo[15]) / len(es), 3),
        taker_like=r(st.mean([1.0 if e["taker"] else 0 for e in es]), 3))


def table(es, bl=BUCKETS):
    return {f"{lo}-{hi}": summ([e for e in es if lo <= e["c"] <= hi]) for lo, hi in bl}


def bucket_tests(es):
    """Holm-corrected permutation test: bucket net/share vs all other buckets."""
    nps = lambda xs: [e["net"] / e["shares"] for e in xs if e["shares"] > 0]
    ps, keys = [], []
    for lo, hi in BUCKETS:
        a = nps([e for e in es if lo <= e["c"] <= hi]); b = nps([e for e in es if not lo <= e["c"] <= hi])
        ps.append(perm_p(a, b, 1000)); keys.append(f"{lo}-{hi}")
    return dict(zip(keys, zip(ps, holm(ps))))


def analyse(es, holdout=True):
    es = sorted(es, key=lambda e: str(e["t"]) if not isinstance(e["t"], (int, float)) else f"{e['t']:020.3f}")
    out = {"all": table(es), "split_41_60": table(es, SPLIT), "tests_all": bucket_tests(es)}
    tr = [e for e in es if e.get("trem") is not None]
    if tr:
        out["trem_x_bucket"] = {lbl: {k: (lambda s: {x: s.get(x) for x in ("n", "pair_rate", "net_per_share", "roc_pooled")})(summ([e for e in tr if trem_lbl(e["trem"]) == lbl and lo <= e["c"] <= hi]))
                                      for lo, hi in BUCKETS for k in [f"{lo}-{hi}"]} for _, _, lbl in TREM}
        out["trem"] = {lbl: summ([e for e in tr if trem_lbl(e["trem"]) == lbl]) for _, _, lbl in TREM}
    out["fav_vs_dog"] = {"favourite(>50c)": summ([e for e in es if e["c"] > 50]), "underdog(<50c)": summ([e for e in es if e["c"] < 50])}
    vs = [e for e in es if e.get("vol60") is not None]
    if len(vs) > 50:
        med = sorted(e["vol60"] for e in vs)[len(vs) // 2]
        out["vol"] = {"median_range60": med,
                      "low": table([e for e in vs if e["vol60"] <= med]), "high": table([e for e in vs if e["vol60"] > med])}
    out["taker_like"] = {"likely_taker": table([e for e in es if e["taker"]]), "other": table([e for e in es if not e["taker"]])}
    if holdout and len(es) >= 100:
        k = int(len(es) * .7); trn, tst = es[:k], es[k:]
        out["holdout"] = {"train_n": len(trn), "test_n": len(tst), "train": table(trn), "test": table(tst),
                          "tests_test": bucket_tests(tst)}
        # rank-stability: does training best/worst bucket keep its sign/rank in test?
        tn = {b: v.get("net_per_share") for b, v in out["holdout"]["train"].items() if v.get("n", 0) >= 30}
        te = {b: v.get("net_per_share") for b, v in out["holdout"]["test"].items() if v.get("n", 0) >= 30}
        common = [b for b in tn if b in te and tn[b] is not None and te[b] is not None]
        out["holdout"]["rank_corr_spearman"] = spearman([tn[b] for b in common], [te[b] for b in common]) if len(common) >= 4 else None
        out["holdout"]["underdog_hypothesis"] = underdog_test(trn, tst)
    return out


def spearman(a, b):
    ra = {v: i for i, v in enumerate(sorted(a))}; rb = {v: i for i, v in enumerate(sorted(b))}
    x = [ra[v] for v in a]; y = [rb[v] for v in b]; n = len(x)
    return round(1 - 6 * sum((i - j) ** 2 for i, j in zip(x, y)) / (n * (n * n - 1)), 3)


def underdog_test(trn, tst):
    """Coordinator hypothesis (post-hoc, n=5 ours): underdog openings at 21-40c, especially
    when the opened side's price fell over the prior 60 s, strand (unpaired + lose) more and
    earn less per share than 41-60c openings. Tested in train and in the chronological holdout."""
    res = {}
    for nm, es in (("train", trn), ("test", tst)):
        grp = {"dog21_40": [e for e in es if 21 <= e["c"] <= 40], "comp41_60": [e for e in es if 41 <= e["c"] <= 60],
               "dog21_40_falling60": [e for e in es if 21 <= e["c"] <= 40 and (e.get("drift60") or 0) < 0],
               "dog21_40_notfalling60": [e for e in es if 21 <= e["c"] <= 40 and e.get("drift60") is not None and e["drift60"] >= 0]}
        r = {}
        for g, xs in grp.items():
            strand = [1.0 if (not e["paired"] and not e["won"]) else 0.0 for e in xs]
            nps = [e["net"] / e["shares"] for e in xs if e["shares"] > 0]
            r[g] = dict(n=len(xs), strand_rate=round(st.mean(strand), 4) if xs else None, strand_ci=boot(strand),
                        net_per_share=round(st.mean(nps), 4) if nps else None, nps_ci=boot(nps))
        sa = lambda g: [1.0 if (not e["paired"] and not e["won"]) else 0.0 for e in grp[g]]
        r["p_strand_dog_vs_comp"] = perm_p(sa("dog21_40"), sa("comp41_60"), 1000)
        r["p_strand_falling_vs_not"] = perm_p(sa("dog21_40_falling60"), sa("dog21_40_notfalling60"), 1000)
        res[nm] = r
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--wallets"); ap.add_argument("--bonereaper"); ap.add_argument("--br-outcomes")
    ap.add_argument("--ours"); ap.add_argument("--sports"); ap.add_argument("--out", default="results.json")
    a = ap.parse_args()
    outc = json.load(open(f"{a.wallets}/outcomes.json")); outc.update(json.load(open(a.br_outcomes)))
    srcs = {"bosona": f"{a.wallets}/bosona.jsonl", "almach": f"{a.wallets}/almach.jsonl",
            "momoney": f"{a.wallets}/momoney.jsonl", "plypm0": f"{a.wallets}/plypm0.jsonl", "bonereaper": a.bonereaper}
    tape = pseudo_tape(srcs.values())
    res = {}
    for n, p in srcs.items():
        eps = load_wallet(p, outc, n); add_markouts(eps, tape); res[n] = analyse(eps)
        print(n, len(eps))
    res["ours_btc5m"] = analyse(load_ours(a.ours), holdout=False)
    res["sports_ours"] = analyse(load_sports(a.sports), holdout=False)
    json.dump(res, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
