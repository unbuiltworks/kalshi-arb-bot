#!/usr/bin/env python3
"""Held-out economic comparison of accumulation selection rules.

OFFLINE, aggregates only. Data: the BRTI 1 s series and recorder 2 s quotes
2026-11-17..20 (analysis/l5/btc5m/evidence). p_up is recomputed with the
lane's model (src/l5_btc_reference.probability_up) at t = 30, 60, .. 240 s.
Outcome = BRTI 60 s index at window end >= at window start (settlement
PROXY, 76/76 agreement in BRTI_MODEL_VS_MARKET_RESULT.txt).

Chronological split: earliest TRAIN_FRAC of windows fit the calibration;
the later part is the only part scored.

Fills are COUNTERFACTUAL: every admitted maker add is assumed to fill at
the side's bid (optimistic; real maker fills are adversely selected).
Maker fee $0 (AccumConfig.maker_fee_per_ct). No rewards counted.

Rules, per window, sequentially over the evaluation times, starting from an
assumed balanced core pair of 1 unit per side (a clip-unit stylisation of
an opened + completed window), side cap MAXU units per side:
  a OLD     lane rule: haircut q, edge >= 0.01, size = min(1, edge/0.05)
  b GUARD   a + no add at own mid < 0.35 + underdog (<0.50) never heavier
            than the other side (size capped to bring it level)
  c CAL_EV  a's admission AND q_cal - bid - fee - MARGIN > 0, flat size
            min(1, a's size) -> only removes/shrinks relative to a
  d CAL_EV_FLOOR  c + no add at own mid < 0.35
Usage: calibrated_ev.py --brti <gz> --quotes <gz>
"""
import argparse, gzip, json, math, os, random, sys
from datetime import datetime, timezone
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
from src import l5_btc_reference as R   # noqa: E402

TRAIN_FRAC, MARGIN, FEE, MAXU = 0.6, 0.02, 0.0, 3.0
OFFS = (30, 60, 90, 120, 150, 180, 210, 240)
EPS = 1e-4


def _iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%dT%H:%MZ')


def lg(p):
    p = min(1 - EPS, max(EPS, p))
    return math.log(p / (1 - p))


def sg(x):
    return 1 / (1 + math.exp(-x))


def fit_logit(X, y, iters=50, l2=1e-3):
    """Newton logistic regression with intercept; X rows are feature lists."""
    k = len(X[0]) + 1
    w = [0.0] * k
    for _ in range(iters):
        g = [0.0] * k
        H = [[0.0] * k for _ in range(k)]
        for xi, yi in zip(X, y):
            z = [1.0] + xi
            p = sg(sum(a * b for a, b in zip(w, z)))
            for i in range(k):
                g[i] += (p - yi) * z[i]
                for j in range(k):
                    H[i][j] += p * (1 - p) * z[i] * z[j]
        for i in range(k):
            g[i] += l2 * w[i]
            H[i][i] += l2
        # solve H d = g (Gauss)
        A = [H[i][:] + [g[i]] for i in range(k)]
        for c in range(k):
            piv = max(range(c, k), key=lambda r: abs(A[r][c]))
            A[c], A[piv] = A[piv], A[c]
            for r in range(k):
                if r != c:
                    f = A[r][c] / A[c][c]
                    A[r] = [a - f * b for a, b in zip(A[r], A[c])]
        d = [A[i][k] / A[i][i] for i in range(k)]
        w = [a - b for a, b in zip(w, d)]
    return w


def pred(w, x):
    return sg(sum(a * b for a, b in zip(w, [1.0] + x)))


def metrics(ps, ys):
    n = len(ys)
    br = sum((p - y) ** 2 for p, y in zip(ps, ys)) / n
    ll = -sum(y * math.log(min(1 - EPS, max(EPS, p))) + (1 - y) * math.log(min(1 - EPS, max(EPS, 1 - p)))
              for p, y in zip(ps, ys)) / n
    return round(br, 4), round(ll, 4)


def old_ratio(q, px, hair=0.04, min_edge=0.01, full=0.05):
    qf = q - hair * (1 + 4 * q * (1 - q)) / 2
    ev = qf - px - FEE
    return 0.0 if ev < min_edge else min(1.0, ev / full)


def load(a):
    ser = {}
    for l in gzip.open(a.brti, "rt"):
        e, v, _ = json.loads(l)
        ser[int(e)] = float(v)
    quotes = {}
    for l in gzip.open(a.quotes, "rt"):
        r = json.loads(l)
        if r.get("bid") is None or r.get("ask") is None:
            continue
        quotes.setdefault(r["slug"], []).append((float(r["t"]), float(r["bid"]), float(r["ask"])))
    wins = []
    for slug, qs in quotes.items():
        qs.sort()
        hh = slug.split("-")[-1].rstrip("z")
        day = "-".join(slug.split("-")[-4:-1])
        ws = int(datetime.fromisoformat(f"{day}T{hh[:2]}:{hh[2:]}:00+00:00").timestamp())
        we = ws + 300
        if ws not in ser or (we - 1) not in ser:
            continue
        y = 1.0 if ser[we - 1] >= ser[ws] else 0.0
        evs = []
        for off in OFFS:
            hist = [(b, ser[b]) for b in range(ws + off - 400, ws + off) if b in ser]
            if len(hist) < 350:
                continue
            est = R.probability_up(series=hist, strike=ser[ws], window_end=we, now=ws + off + 0.5)
            if not est.get("ok"):
                continue
            cur = [x for x in qs if x[0] <= off]
            if not cur or off - cur[-1][0] > 10:
                continue
            _, bid, ask = cur[-1]
            if not (0 < bid < ask < 1):
                continue
            evs.append((off, float(est["p_up"]), bid, ask))
        if evs:
            wins.append((ws, y, evs))
    wins.sort()
    return wins


def feats(kind, q, mid, off):
    if kind == "platt":
        return [lg(q)]
    if kind == "platt_t":
        return [lg(q), lg(q) * off / 300.0]
    return [lg(q), lg(mid)]          # blend


def simulate(wins, cal):
    """Return per-rule list of add rows (ws, side_role, qty, value_per_ct)."""
    out = {k: [] for k in ("a_OLD", "b_GUARD", "c_CAL_EV", "d_CAL_EV_FLOOR")}
    for ws, y, evs in wins:
        for rule in out:
            held = {"UP": 1.0, "DOWN": 1.0}
            for off, p, bid, ask in evs:
                mid_up = (bid + ask) / 2
                best = None
                for side, q, px, pask, win in (("UP", p, bid, ask, y), ("DOWN", 1 - p, 1 - ask, 1 - bid, 1 - y)):
                    if not 0.05 <= px <= 0.95:
                        continue
                    r = old_ratio(q, px)
                    if r <= 0:
                        continue
                    mid = (px + pask) / 2
                    other = "DOWN" if side == "UP" else "UP"
                    if rule == "b_GUARD":
                        if mid < 0.35:
                            continue
                        if mid < 0.5:
                            r = min(r, max(0.0, held[other] - held[side]))
                    elif rule in ("c_CAL_EV", "d_CAL_EV_FLOOR"):
                        qc = cal(q, mid, off)
                        if qc - px - FEE - MARGIN <= 0:
                            continue
                        if rule == "d_CAL_EV_FLOOR" and mid < 0.35:
                            continue
                        r = 1.0                    # flat clip; admitted only where a admits
                    r = min(r, MAXU - held[side])
                    if r <= 1e-9:
                        continue
                    ev_key = old_ratio(q, px)
                    if best is None or ev_key > best[0]:
                        best = (ev_key, side, r, px, win, mid)
                if best:
                    _, side, r, px, win, mid = best
                    held[side] += r
                    out[rule].append((ws, "FAV" if mid >= 0.5 else "DOG", r, win - px - FEE, px))
    return out


def summarise(rows, W):
    by = {}
    for r in rows:
        by.setdefault(r[0], []).append(r)

    def tot(rs):
        return sum(r[2] * r[3] for r in rs)
    q = sum(r[2] for r in rows)
    rng = random.Random(11)
    bs = []
    for _ in range(2000):
        s = [r for w in (rng.choice(W) for _ in W) for r in by.get(w, [])]
        qq = sum(r[2] for r in s)
        bs.append(tot(s) / qq if qq else 0.0)
    bs.sort()
    d = {"adds": len(rows), "qty_units": round(q, 1), "total": round(tot(rows), 2),
         "val_per_ct": round(tot(rows) / q, 4) if q else None,
         "CI95_val_per_ct": [round(bs[50], 4), round(bs[1949], 4)]}
    for role in ("FAV", "DOG"):
        rs = [r for r in rows if r[1] == role]
        qq = sum(r[2] for r in rs)
        d[role] = {"adds": len(rs), "qty": round(qq, 1), "total": round(tot(rs), 2),
                   "val_per_ct": round(tot(rs) / qq, 4) if qq else None,
                   "deep_lt035_adds": sum(1 for r in rs if r[4] < 0.35)}
    return d


def paired_ci(a, b, W):
    ba, bb = {}, {}
    for r in a:
        ba[r[0]] = ba.get(r[0], 0) + r[2] * r[3]
    for r in b:
        bb[r[0]] = bb.get(r[0], 0) + r[2] * r[3]
    rng = random.Random(13)
    ds = []
    for _ in range(2000):
        s = [rng.choice(W) for _ in W]
        ds.append(sum(ba.get(w, 0) - bb.get(w, 0) for w in s))
    ds.sort()
    return [round(ds[50], 2), round(ds[1949], 2)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--brti", required=True)
    ap.add_argument("--quotes", required=True)
    a = ap.parse_args()
    wins = load(a)
    ntr = int(len(wins) * TRAIN_FRAC)
    tr, te = wins[:ntr], wins[ntr:]

    def rows(ws_):
        X = []
        for ws, y, evs in ws_:
            for off, p, bid, ask in evs:
                X.append((p, (bid + ask) / 2, off, y))
        return X
    R_tr, R_te = rows(tr), rows(te)
    res = {"label": "HELD-OUT COUNTERFACTUAL (fills assumed at bid; BRTI-proxy outcome; no rewards)",
           "windows_total": len(wins), "train_windows": len(tr), "test_windows": len(te),
           "train_evals": len(R_tr), "test_evals": len(R_te),
           "train_span": [_iso(tr[0][0]), _iso(tr[-1][0])],
           "test_span": [_iso(te[0][0]), _iso(te[-1][0])]}
    ys_te = [r[3] for r in R_te]
    cal_metrics = {"raw_q": metrics([r[0] for r in R_te], ys_te),
                   "market_mid": metrics([r[1] for r in R_te], ys_te)}
    ws_ = {}
    for kind in ("platt", "platt_t", "blend"):
        w = fit_logit([feats(kind, r[0], r[1], r[2]) for r in R_tr], [r[3] for r in R_tr])
        ws_[kind] = w
        cal_metrics[kind] = metrics([pred(w, feats(kind, r[0], r[1], r[2])) for r in R_te], ys_te)
    res["params"] = {k: [round(x, 4) for x in v] for k, v in ws_.items()}
    res["test_brier_logloss"] = cal_metrics
    # calibration table on test
    tab = []
    for lo in (0, .2, .4, .6, .8):
        s = [r for r in R_te if lo <= r[0] < lo + .2 + (1e-9 if lo == .8 else 0)]
        if s:
            tab.append([lo, len(s), round(sum(r[0] for r in s) / len(s), 3), round(sum(r[3] for r in s) / len(s), 3)])
    res["test_raw_q_bins[lo,n,mean_q,hit]"] = tab
    best = min(("platt", "platt_t", "blend"), key=lambda k: cal_metrics[k][1])
    res["calibrator_used"] = best
    w = ws_[best]
    out = simulate(te, lambda q, mid, off: pred(w, feats(best, q, mid, off)))
    W = [x[0] for x in te]
    res["rules"] = {k: summarise(v, W) for k, v in out.items()}
    res["paired_total_diff_CI95"] = {
        "c_minus_b": paired_ci(out["c_CAL_EV"], out["b_GUARD"], W),
        "d_minus_b": paired_ci(out["d_CAL_EV_FLOOR"], out["b_GUARD"], W),
        "b_minus_a": paired_ci(out["b_GUARD"], out["a_OLD"], W),
        "c_minus_a": paired_ci(out["c_CAL_EV"], out["a_OLD"], W)}
    print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
