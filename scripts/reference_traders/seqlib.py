"""Shared sequence reconstruction, money decomposition and test helpers.

Everything here works on OBSERVED public fills of other traders on Polymarket
international. Nothing is our P&L. Labels used throughout:

  OBSERVED      computed directly from fills / redemptions / platform series
  RECONCILED    a component that ties to an independent source (redemption
                cash, or the platform's own P&L series) within tolerance
  UNRECONCILED  everything else (reported, never relied on)

Fill record (dict):
  ts, cid, tok, px, sh, fee, taker (True/False/None), cat, sub, slug,
  mstart (market life start: window start / game start, or None),
  mend (window end / close time, or None)
Market record (dict): cid, payout {tok: price}, cat, sub, mstart, mend
"""
import math
import random
from collections import defaultdict

import numpy as np

TOL = 1.0  # shares: |qa - qb| below this counts as balanced

IMB_UP = ("OPEN", "REOPEN", "EXTEND", "SWITCH_X")
IMB_DOWN = ("COMPLETE",)


# ----------------------------------------------------------------------------
# sequence reconstruction
# ----------------------------------------------------------------------------
def label_fills(fills):
    """Label each BUY fill of one market by the inventory before it.

    Returns a list of parts: (fill, label, shares_in_part). A SWITCH fill
    (lighter side bought past balance) is split into a COMPLETE part (the
    deficit) and a SWITCH_X part (the excess that flips the imbalance), so
    every share is attributed exactly once.
    """
    q = defaultdict(float)
    toks = []
    parts = []
    last_same_px = {}
    for f in fills:
        x = f["tok"]
        if x not in toks:
            toks.append(x)
        others = [t for t in toks if t != x]
        qx = q[x]
        qo = max((q[t] for t in others), default=0.0)
        sh = f["sh"]
        if qx + qo < TOL:
            parts.append((f, "OPEN", sh))
        elif abs(qx - qo) < TOL:
            parts.append((f, "REOPEN", sh))
        elif qx > qo:
            parts.append((f, "EXTEND", sh))
        else:
            deficit = qo - qx
            if sh <= deficit + TOL:
                parts.append((f, "COMPLETE", sh))
            else:
                parts.append((f, "COMPLETE", deficit))
                parts.append((f, "SWITCH_X", sh - deficit))
        # last-fill anchor: was this a same-side add below the previous same-side fill?
        f["_below_last_same"] = (x in last_same_px and f["px"] < last_same_px[x] - 1e-9
                                 and qx >= qo and qx > 0)
        last_same_px[x] = f["px"]
        q[x] += sh
    return parts


def decompose(fills, payout):
    """Money decomposition of one market (buy-only fills).

    net = matched_pnl + residual_pnl - fees  (exact, average-cost basis)
    """
    q = defaultdict(float)
    notional = defaultdict(float)
    fees = 0.0
    for f in fills:
        q[f["tok"]] += f["sh"]
        notional[f["tok"]] += f["sh"] * f["px"]
        fees += f["fee"]
    toks = sorted(q, key=lambda t: -q[t])
    cost = sum(notional.values()) + fees
    pay = sum(q[t] * payout.get(t, 0.0) for t in q)
    out = {"cost": cost, "fees": fees, "payout": pay, "net": pay - cost,
           "shares": sum(q.values()), "n_tok": len(q)}
    if len(toks) >= 2:
        a, b = toks[0], toks[1]
        pa, pb = notional[a] / q[a], notional[b] / q[b]
        m = q[b]
        out["matched"] = m
        out["pair_cost"] = pa + pb
        out["matched_pnl"] = m * (payout.get(a, 0) + payout.get(b, 0) - pa - pb)
        r = q[a] - q[b]
        out["residual"] = r
        out["residual_pnl"] = r * (payout.get(a, 0) - pa)
        extra = 0.0
        for t in toks[2:]:  # >2 tokens: treat extra tokens as residual
            extra += q[t] * (payout.get(t, 0) - notional[t] / q[t])
        out["residual_pnl"] += extra
        out["residual_won"] = payout.get(a, 0) > 0.5
        out["residual_side_px"] = pa
    else:
        a = toks[0]
        pa = notional[a] / q[a]
        out["matched"] = 0.0
        out["pair_cost"] = None
        out["matched_pnl"] = 0.0
        out["residual"] = q[a]
        out["residual_pnl"] = q[a] * (payout.get(a, 0) - pa)
        out["residual_won"] = payout.get(a, 0) > 0.5
        out["residual_side_px"] = pa
    chk = out["matched_pnl"] + out["residual_pnl"] - fees - out["net"]
    assert abs(chk) < 1e-6 * max(1.0, cost), chk
    return out


def seq_features(fills, parts, mk):
    """Behavioural features of one market's sequence (OBSERVED)."""
    f0 = fills[0]
    toks = []
    for f in fills:
        if f["tok"] not in toks:
            toks.append(f["tok"])
    feat = {}
    feat["n_fills"] = len(fills)
    dollars = sum(f["sh"] * f["px"] + f["fee"] for f in fills)
    feat["dollars"] = dollars
    tk = [f for f in fills if f["taker"] is not None]
    feat["maker_share_usd"] = (sum(f["sh"] * f["px"] for f in tk if not f["taker"]) /
                               max(1e-9, sum(f["sh"] * f["px"] for f in tk))) if tk else None
    feat["open_taker"] = f0["taker"]
    feat["open_px"] = f0["px"]
    feat["open_usd"] = f0["sh"] * f0["px"]
    feat["duration_s"] = fills[-1]["ts"] - f0["ts"]
    feat["entry_rel_s"] = (f0["ts"] - mk["mstart"]) if mk.get("mstart") else None
    feat["exit_rel_end_s"] = (mk["mend"] - fills[-1]["ts"]) if mk.get("mend") else None
    feat["two_sided"] = len(toks) >= 2
    if feat["two_sided"]:
        second = next(f for f in fills if f["tok"] != f0["tok"])
        feat["t_second_s"] = second["ts"] - f0["ts"]
        feat["second_taker"] = second["taker"]
        n_before = 0
        for f in fills:
            if f is second:
                break
            n_before += 1
        feat["extends_before_second"] = n_before - 1
        # pair cost at the first opposite fill: avg price of first side so far + that price
        sh0 = sum(f["sh"] for f in fills[:n_before])
        px0 = sum(f["sh"] * f["px"] for f in fills[:n_before]) / sh0
        feat["first_pair_cost"] = px0 + second["px"]
    else:
        feat["t_second_s"] = None
        feat["second_taker"] = None
        feat["extends_before_second"] = len(fills) - 1
        feat["first_pair_cost"] = None
    lab = defaultdict(float)
    for f, l, s in parts:
        lab[l] += s * f["px"]
    tot = sum(lab.values()) or 1e-9
    for l in ("OPEN", "REOPEN", "EXTEND", "COMPLETE", "SWITCH_X"):
        feat["usd_" + l] = lab.get(l, 0.0) / tot
    feat["n_switch"] = sum(1 for _, l, _ in parts if l == "SWITCH_X")
    same = [f for f in fills[1:]]
    feat["avgdown_share"] = (sum(1 for f in same if f.get("_below_last_same")) / len(same)) if same else 0.0
    gaps = [b["ts"] - a["ts"] for a, b in zip(fills, fills[1:])]
    feat["median_gap_s"] = float(np.median(gaps)) if gaps else None
    # replenish proxy: same side, same price, maker, within 60 s of the previous maker fill there
    rep = 0
    last = {}
    for f in fills:
        k = (f["tok"], round(f["px"], 4))
        if f["taker"] is False and k in last and f["ts"] - last[k] <= 60:
            rep += 1
        if f["taker"] is False:
            last[k] = f["ts"]
    feat["replenish_share"] = rep / len(fills)
    later = sum(f["sh"] * f["px"] for f in fills[1:])
    feat["size_growth"] = later / max(1e-9, feat["open_usd"])
    return feat


# ----------------------------------------------------------------------------
# statistics
# ----------------------------------------------------------------------------
def boot_ratio(num, den, n=2000, seed=7):
    """Cluster bootstrap of sum(num)/sum(den) over markets. Returns (est, lo, hi)."""
    num = np.asarray(num, float)
    den = np.asarray(den, float)
    if len(num) == 0 or den.sum() == 0:
        return (None, None, None)
    est = num.sum() / den.sum()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(num), size=(n, len(num)))
    s = num[idx].sum(1) / np.maximum(1e-12, den[idx].sum(1))
    return (float(est), float(np.percentile(s, 2.5)), float(np.percentile(s, 97.5)))


def boot_sum(x, n=2000, seed=7):
    x = np.asarray(x, float)
    if len(x) == 0:
        return (0.0, 0.0, 0.0)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(x), size=(n, len(x)))
    s = x[idx].sum(1)
    return (float(x.sum()), float(np.percentile(s, 2.5)), float(np.percentile(s, 97.5)))


def perm_diff(net, cost, flag, strata, n=1000, seed=11):
    """D = return(flag) - return(not flag), $-weighted; null by shuffling flag within strata.

    Shuffling inside a stratum keeps the market mix (the random control asked for:
    random sequences with the same market mix carrying the label)."""
    net = np.asarray(net, float)
    cost = np.asarray(cost, float)
    flag = np.asarray(flag, bool)
    strata = np.asarray(strata)

    def stat(fl):
        a, b = cost[fl].sum(), cost[~fl].sum()
        if a <= 0 or b <= 0:
            return float("nan")
        return net[fl].sum() / a - net[~fl].sum() / b

    d = stat(flag)
    rng = np.random.default_rng(seed)
    groups = [np.where(strata == s)[0] for s in np.unique(strata)]
    cnt = 0
    vals = []
    for _ in range(n):
        fl = flag.copy()
        for g in groups:
            fl[g] = flag[g][rng.permutation(len(g))]
        v = stat(fl)
        vals.append(v)
        if abs(v) >= abs(d):
            cnt += 1
    vals = np.array(vals)
    return {"diff": d, "p_perm": (cnt + 1) / (n + 1),
            "null_lo": float(np.nanpercentile(vals, 2.5)), "null_hi": float(np.nanpercentile(vals, 97.5)),
            "n_flag": int(flag.sum()), "n": int(len(flag)),
            "usd_flag_share": float(cost[flag].sum() / max(1e-9, cost.sum()))}


def fmt(x, nd=4):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "n/a"
    return f"{x:+.{nd}f}"


def action_table(markets_parts, payouts, split_ts=None, first_ts=None):
    """Per action x maker/taker settled value. markets_parts: {cid: parts}.

    value of a part = shares * (payout - px) - fee * (shares / fill shares)
    Returns rows with c/share, cluster-bootstrap CI over markets, and halves.
    """
    keys = {}
    for cid, parts in markets_parts.items():
        pay = payouts[cid]
        h = None
        if split_ts is not None:
            h = "H1" if first_ts[cid] < split_ts else "H2"
        for f, l, s in parts:
            mt = "taker" if f["taker"] else ("maker" if f["taker"] is False else "unk")
            v = s * (pay.get(f["tok"], 0.0) - f["px"]) - f["fee"] * (s / f["sh"] if f["sh"] else 0)
            won = pay.get(f["tok"], 0.0) > 0.5
            for k in ((l, mt), (l, "all"), ("ALL", mt), ("ALL", "all"),
                      ("IMB_UP" if l in IMB_UP else "IMB_DOWN", mt),
                      ("IMB_UP" if l in IMB_UP else "IMB_DOWN", "all")):
                d = keys.setdefault(k, defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]))
                r = d[cid]
                r[0] += v
                r[1] += s
                r[2] += s * f["px"]
                r[3] += s * (1.0 if won else 0.0)
                r[4] += 1
                r[5] += v if h == "H1" else 0.0
                r[6] += s if h == "H1" else 0.0
    out = []
    for (l, mt), d in sorted(keys.items()):
        arr = np.array(list(d.values()))
        v, sh, usd, w = arr[:, 0], arr[:, 1], arr[:, 2], arr[:, 3]
        est, lo, hi = boot_ratio(v, sh)
        row = {"action": l, "role": mt, "markets": int(len(arr)), "fills": int(arr[:, 4].sum()),
               "shares": float(sh.sum()), "usd": float(usd.sum()), "value_usd": float(v.sum()),
               "c_per_share": est * 100 if est is not None else None,
               "ci_lo": lo * 100 if lo is not None else None, "ci_hi": hi * 100 if hi is not None else None,
               "won_share": float(w.sum() / max(1e-9, sh.sum())), "implied": float(usd.sum() / max(1e-9, sh.sum()))}
        if split_ts is not None:
            v1, s1 = arr[:, 5].sum(), arr[:, 6].sum()
            v2, s2 = v.sum() - v1, sh.sum() - s1
            row["H1_c"] = 100 * v1 / s1 if s1 else None
            row["H2_c"] = 100 * v2 / s2 if s2 else None
        out.append(row)
    return out


def table_md(rows, cols, hdr=None):
    hdr = hdr or cols
    s = "| " + " | ".join(hdr) + " |\n|" + "---|" * len(cols) + "\n"
    for r in rows:
        cells = []
        for c in cols:
            v = r.get(c)
            if isinstance(v, float):
                cells.append(f"{v:,.2f}" if abs(v) >= 100 else f"{v:.3f}")
            else:
                cells.append(str(v))
        s += "| " + " | ".join(cells) + " |\n"
    return s


def set_seed(s=20261205):
    random.seed(s)
    np.random.seed(s % (2 ** 32))
