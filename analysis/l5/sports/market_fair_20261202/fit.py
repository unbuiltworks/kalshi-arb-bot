"""Fit the market-fair coefficients on the TRAIN split only (28 Nov tapes).
Usage: MF_S=<scratch> python3 fit.py  -> prints coefficients + band z.
Read-only; no network."""
import bisect
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(HERE)))))
import mf_data  # noqa: E402
from src import pmus_market_fair as MF  # noqa: E402

STEP = 30.0


def samples(obs_by_slug, step=STEP):
    """Yield (slug, t, feat dict, mid(t+30), mid(t+300)) without look-ahead
    in the features (only observations <= t)."""
    for slug, obs in obs_by_slug.items():
        reg = MF.MarketFair()
        ts = [o["t"] for o in obs]
        mids = [mf_data._mid(o) for o in obs]
        nxt = obs[0]["t"] if obs else 0
        for i, o in enumerate(obs):
            reg.observe(slug, o["t"], o["bids"], o["asks"], o["vol"],
                        o["last"])
            if o["t"] < nxt:
                continue
            nxt = o["t"] + step
            h = reg.history(slug)
            if not h:
                continue
            cur = h[-1]
            if cur["crossed"] or not cur["sized"]:
                continue
            win = [x for x in h if x["t"] >= o["t"] - 120]
            flow = MF._flow(win, o["t"])
            ref = MF._at_or_before(win, o["t"] - MF.MOM_S)
            mom = cur["mid"] - ref["mid"] if ref else 0.0
            fut = {}
            for hz in (30, 300):
                j = bisect.bisect_left(ts, o["t"] + hz)
                if j < len(ts) and ts[j] - (o["t"] + hz) <= max(10, hz / 10):
                    fut[hz] = mids[j]
            yield slug, o, cur, flow, mom, fut


def ols(X, y):
    k = len(X[0])
    A = [[sum(r[i] * r[j] for r in X) for j in range(k)] for i in range(k)]
    b = [sum(r[i] * yy for r, yy in zip(X, y)) for i in range(k)]
    # gaussian elimination
    for i in range(k):
        p = max(range(i, k), key=lambda r: abs(A[r][i]))
        A[i], A[p], b[i], b[p] = A[p], A[i], b[p], b[i]
        for r in range(k):
            if r != i and A[i][i]:
                f = A[r][i] / A[i][i]
                A[r] = [a - f * c for a, c in zip(A[r], A[i])]
                b[r] -= f * b[i]
    return [b[i] / A[i][i] if A[i][i] else 0.0 for i in range(k)]


def main():
    obs, _ = mf_data.train()
    rows = []
    for slug, o, cur, flow, mom, fut in samples(obs):
        if not (0.05 <= cur["mid"] <= 0.95) or cur["ask"] - cur["bid"] > 0.04:
            continue
        rows.append((slug, cur, flow, mom, fut))
    print("train samples", len(rows), "markets", len({r[0] for r in rows}))
    for hz in (30, 300):
        X, y = [], []
        for slug, cur, flow, mom, fut in rows:
            if hz not in fut or fut[hz] is None:
                continue
            hs = cur["hs"]
            X.append([hs * cur["i1"], hs * cur["id"], hs * flow, mom])
            y.append(fut[hz] - cur["mid"])
        beta = ols(X, y)
        print("h=%d n=%d beta(hs*i1, hs*id, hs*flow, mom)=%s" % (
            hz, len(y), [round(b, 4) for b in beta]))
        # single-feature slopes for reference
        for j, nm in enumerate(("hs*i1", "hs*id", "hs*flow", "mom")):
            xs = [r[j] for r in X]
            sxx = sum(x * x for x in xs)
            print("   %-8s slope %.4f" % (nm, sum(
                x * yy for x, yy in zip(xs, y)) / sxx if sxx else 0))
    # band coverage of mid(+300) for z grid, using the module's sigma
    c = MF.cfg()
    c.update(valid=True, max_band=1.0, min_conf=0.0, max_age_s=1e9,
             min_depth=0.0, max_spread=0.04)
    cov = {}
    for slug, obs_ in obs.items():
        reg = MF.MarketFair()
        ts = [o["t"] for o in obs_]
        mids = [mf_data._mid(o) for o in obs_]
        nxt = 0
        for o in obs_:
            reg.observe(slug, o["t"], o["bids"], o["asks"], o["vol"])
            if o["t"] < nxt:
                continue
            nxt = o["t"] + STEP
            ex = reg.explain(slug, o["t"], c)
            if not ex["ok"]:
                continue
            f = ex["feat"]
            p = float(ex["band"]["p"])
            j = bisect.bisect_left(ts, o["t"] + 300)
            if j >= len(ts) or mids[j] is None:
                continue
            half = (float(ex["band"]["hi"]) - float(ex["band"]["lo"])) / 2
            cov.setdefault("n", 0)
            cov["n"] += 1
            for z in (0.5, 1.0, 1.5, 2.0):
                cov.setdefault(z, 0)
                cov[z] += abs(mids[j] - p) <= half * z
    print("coverage of mid(+300s) by band x z:",
          {z: round(cov[z] / cov["n"], 3) for z in (0.5, 1.0, 1.5, 2.0)},
          "n", cov.get("n"))


if __name__ == "__main__":
    main()
