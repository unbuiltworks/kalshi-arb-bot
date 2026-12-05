"""Shared helpers for the BTC5m calibration study (read-only, offline)."""
from __future__ import annotations

import os

import numpy as np

SCR = ("/tmp/claude-0/-home-user-kalshi-arb-bot/"
       "28b833c0-379f-504e-93f3-11b00c905c6f/scratchpad")
HIST = os.path.join(SCR, "btc5m_hist")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
EVID = os.path.join(REPO, "reports", "evidence", "btc5m_calibration_20261205")

FEE_COEF = 0.095        # controller Params.taker_fee_coef
FEE_COEF_HI = 0.11      # venue feeCoefficient quoted on market objects / recovery floor


def taker_fee(p, coef=FEE_COEF):
    p = np.asarray(p, dtype=float)
    return coef * p * (1.0 - p)


def cluster_boot(values, clusters, stat=np.mean, reps=2000, seed=7, weights=None):
    """Percentile CI resampling whole clusters (windows) with replacement.

    Returns (point, lo95, hi95). `stat` is applied to the concatenated values
    (weighted mean if weights given)."""
    v = np.asarray(values, dtype=float)
    c = np.asarray(clusters)
    w = None if weights is None else np.asarray(weights, dtype=float)
    if len(v) == 0:
        return (np.nan, np.nan, np.nan)
    uniq, inv = np.unique(c, return_inverse=True)
    k = len(uniq)
    # per-cluster sums make the bootstrap O(k) per rep
    if w is None:
        s = np.bincount(inv, weights=v, minlength=k)
        n = np.bincount(inv, minlength=k).astype(float)
    else:
        s = np.bincount(inv, weights=v * w, minlength=k)
        n = np.bincount(inv, weights=w, minlength=k)
    point = s.sum() / n.sum()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, k, size=(reps, k))
    cnt = np.apply_along_axis(lambda r: np.bincount(r, minlength=k), 1, idx)
    bs = (cnt @ s) / np.maximum(cnt @ n, 1e-12)
    lo, hi = np.percentile(bs, [2.5, 97.5])
    return (point, lo, hi)


def fmt_ci(t, scale=1.0, nd=3):
    p, lo, hi = t
    f = "%%+.%df [%%+.%df, %%+.%df]" % (nd, nd, nd)
    return f % (p * scale, lo * scale, hi * scale)


def md_table(df) -> str:
    cols = [str(c) for c in df.columns]
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        lines.append("| " + " | ".join(str(v) for v in r.values) + " |")
    return "\n".join(lines)
