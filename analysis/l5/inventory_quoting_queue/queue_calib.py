"""B: calibrate hftbacktest-style queue models against CONFIRMED BTC5m fills.

OFFLINE. Inputs (scratch only, account data, never committed):
  --analyzer  analyze.py from dev/l5-btc5m-exp40 e0f8d6b1 (Tape loader)
  --rows      its per-order rows.jsonl
  --recorder  recorder log dumps (PMUS_LADDER_ROWS / PMUS_TRADE_ROWS)
  --out       aggregate JSON (safe to commit)
Models re-implement hftbacktest/src/backtest/models/queue.rs (commit
5f3ec40b): RiskAdverseQueueModel, ProbQueueModel with PowerProbQueueFunc(n),
LogProbQueueFunc, PowerProbQueueFunc3(n); plus strict and touch bounds.
Queue values are ESTIMATES; the venue publishes no queue position.
"""
import argparse
import importlib.util
import json
import math
import random
import statistics as st

EPS = 1e-9
PROB = {
    "prob_pow2": lambda f, b: b ** 2 / (b ** 2 + f ** 2),
    "prob_pow3": lambda f, b: b ** 3 / (b ** 3 + f ** 3),
    "prob_log": lambda f, b: math.log1p(b) / (math.log1p(b) + math.log1p(f)),
    "prob_pow3_3": lambda f, b: 1 - (f / (f + b)) ** 3,
}
MODELS = ["strict", "touch", "riskadverse"] + list(PROB)


def level(v, px):
    for p, q in v["bids"] or []:
        if p is not None and abs(p - px) < EPS:
            return q or 0.0
    return None


def simulate(tape, slug, side, px, t0, t1, model):
    v0 = tape.asof(slug, t0, side)
    if not v0:
        return None, None
    front = level(v0, px)
    if front is None:
        front = 0.0 if v0["bid"] is None or px > v0["bid"] + EPS else 0.0
    q0 = front
    prev, cum = front, 0.0
    ts_ = tape._bt.get(slug) or []
    import bisect
    i0, i1 = bisect.bisect_right(ts_, t0), bisect.bisect_right(ts_, t1)
    ev = [(r[0], "B", r) for r in tape.book[slug][i0:i1]]
    ev += [(tr[0], "T", tr) for tr in tape.trades_between(slug, t0 + EPS, t1)]
    ev.sort(key=lambda e: (e[0], e[1] == "B"))
    for t, k, r in ev:
        if k == "T":
            _, p, q, d = r
            if p is None or q is None:
                continue
            ps = p if side == "UP" else round(1 - p, 4)
            seller = (d == "sell") if side == "UP" else (d == "buy")
            if ps < px - EPS:
                return True, q0
            if abs(ps - px) < EPS and seller:
                if model == "touch":
                    return True, q0
                if model == "strict":
                    continue
                front -= q; cum += q
                if front < -EPS:
                    return True, q0
        else:
            v = tape.side_view(r, side)
            if v["ask"] is not None and v["ask"] <= px + EPS:
                return True, q0
            new = level(v, px)
            if new is None:
                if v["bid"] is not None and v["bid"] < px - EPS:
                    new = 0.0     # level emptied below us
                else:
                    continue      # outside the 4 visible rungs
            if model in ("strict", "touch"):
                prev = new; continue
            if model == "riskadverse":
                front = min(front, new)
            else:
                chg = prev - new - cum
                cum = 0.0
                if chg < 0:
                    front = min(front, new)
                else:
                    fr = max(front, 0.0); bk = max(prev - fr, 0.0)
                    pr = 1.0 if fr + bk <= 0 else PROB[model](fr, bk) if (fr > 0 or bk > 0) else 1.0
                    est = front - (1 - pr) * chg + min(bk - pr * chg, 0.0)
                    front = min(est, new)
            prev = new
    return False, q0


def boot_diff(pairs, B=5000, seed=7):
    by = {}
    for c, g, x in pairs:
        by.setdefault(c, []).append((g, x))
    keys = list(by); rnd = random.Random(seed); out = []
    for _ in range(B):
        hi, lo = [], []
        for c in (rnd.choice(keys) for _ in keys):
            for g, x in by[c]:
                (hi if g else lo).append(x)
        if hi and lo:
            out.append(st.mean(hi) - st.mean(lo))
    out.sort()
    return [round(out[int(0.025 * len(out))], 4), round(out[int(0.975 * len(out))], 4)]


def spearman(xs, ys):
    def rk(v):
        o = sorted(range(len(v)), key=lambda i: v[i]); r = [0] * len(v)
        for k, i in enumerate(o):
            r[i] = k
        return r
    a, b = rk(xs), rk(ys)
    ma, mb = st.mean(a), st.mean(b)
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    den = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return round(num / den, 3) if den else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--analyzer"); ap.add_argument("--rows")
    ap.add_argument("--recorder", nargs="+"); ap.add_argument("--out")
    a = ap.parse_args()
    spec = importlib.util.spec_from_file_location("an40", a.analyzer)
    an = importlib.util.module_from_spec(spec); spec.loader.exec_module(an)
    tape = an.Tape(); tape.load(a.recorder)
    rows = [json.loads(l) for l in open(a.rows)]
    q = [r for r in rows if "state" in r and not r["rejected"] and r["at_or_below_bid"]
         and r["tape_covered"] and r.get("t_in_window_at_create_s") is not None]
    res = {"n_qualifying": len(q), "by_model": {}, "by_role": {}}
    preds = {}
    for m in MODELS:
        tp = fp = tn = fn = 0; miss = 0
        for r in q:
            t0 = an.window_start(r["market"]) + r["t_in_window_at_create_s"]
            t1 = t0 + (r["lifetime_s"] or 0) + 1.0
            p, q0 = simulate(tape, r["market"], r["side"], r["price"], t0, t1, m)
            if p is None:
                miss += 1; continue
            preds.setdefault(m, {})[r["order_ref"]] = p
            y = (r["filled_qty"] or 0) > 0
            tp += p and y; fp += p and not y; tn += (not p) and not y; fn += (not p) and y
        n = tp + fp + tn + fn
        sens = tp / (tp + fn) if tp + fn else None
        spec_ = tn / (tn + fp) if tn + fp else None
        res["by_model"][m] = dict(n=n, no_book=miss, tp=tp, fp=fp, tn=tn, fn=fn,
                                  accuracy=round((tp + tn) / n, 3) if n else None,
                                  sensitivity=None if sens is None else round(sens, 3),
                                  specificity=None if spec_ is None else round(spec_, 3),
                                  balanced_accuracy=None if sens is None or spec_ is None else round((sens + spec_) / 2, 3),
                                  predicted_fill_rate=round((tp + fp) / n, 3) if n else None,
                                  actual_fill_rate=round((tp + fn) / n, 3) if n else None)
    # toxicity vs queue-ahead at placement (filled orders)
    fl = [r for r in q if (r["filled_qty"] or 0) > 0 and r.get("fill")
          and (r["fill"].get("markout") or {}).get("mo_60s") is not None
          and (r["fill"].get("markout") or {}).get("mo_5s") is not None
          and r.get("queue_ahead_at_place_ESTIMATE") is not None]
    tox = {}
    for hz, role in [(h, r) for h in ("mo_5s", "mo_60s") for r in ("OPENING", "COMPLETION", "ALL")]:
        s = [r for r in fl if role == "ALL" or r["role"] == role]
        if len(s) < 6:
            continue
        qa = [r["queue_ahead_at_place_ESTIMATE"] for r in s]
        mo = [r["fill"]["markout"][hz] for r in s]
        med = st.median(qa)
        hi = [m for x, m in zip(qa, mo) if x > med]; lo = [m for x, m in zip(qa, mo) if x <= med]
        tox[hz + "_" + role] = dict(horizon=hz, n=len(s), spearman_queue_vs_markout=spearman(qa, mo),
                         median_queue_ahead=round(med, 2),
                         markout_above_median_queue=round(st.mean(hi), 4) if hi else None,
                         markout_at_or_below_median_queue=round(st.mean(lo), 4) if lo else None,
                         diff_ci95_window_clustered=boot_diff(
                             [(r["market"], x > med, m) for r, x, m in zip(s, qa, mo)]),
                         settle_value_above=round(st.mean([r["value_at_settlement_per_share"] for r, x in zip(s, qa) if x > med]), 4) if hi else None,
                         settle_value_below=round(st.mean([r["value_at_settlement_per_share"] for r, x in zip(s, qa) if x <= med]), 4) if lo else None)
    res["toxicity_vs_queue_ESTIMATE"] = tox
    res["label"] = "OFFLINE CALIBRATION; queue positions are ESTIMATES"
    json.dump(res, open(a.out, "w"), indent=1, sort_keys=True)
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
