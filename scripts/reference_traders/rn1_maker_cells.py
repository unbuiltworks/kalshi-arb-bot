#!/usr/bin/env python3
"""Where RN1's maker edge sits: settled value per share by observable cell (OBSERVED, not P&L of ours).

Input: the per-part table from rn1_maker_build.py. Population: RN1 MAKER fill parts; the headline
group is imbalance-increasing (IMB_UP = OPEN + REOPEN + EXTEND + SWITCH_X), the analogue of our
OPEN/EXTEND. COMPLETE is shown alongside.

Statistics: c/share = sum(value) / sum(shares) (share-weighted, as in the reference report).
90% CI = bootstrap over EVENTS (one game = one cluster, so a game's moneyline, spread and totals
move together; stricter than the market clusters of the earlier report). H1/H2 = the earlier
report's split by the market's first-fill time (2026-11-07T14:56Z). A cell "carries edge" only if
its CI excludes zero AND both halves are positive.

usage: rn1_maker_cells.py <parts.pkl.gz> <out.txt> [out.json]
"""
import gzip
import json
import pickle
import sys

import numpy as np

B = 1000


def load(p):
    with gzip.open(p, "rb") as fh:
        return pickle.load(fh)


def boot(v, sh, cl, seed=7):
    """share-weighted c/share and 90% CI, bootstrap over clusters."""
    if len(v) == 0 or sh.sum() <= 0:
        return None, None, None, 0
    u, inv = np.unique(cl, return_inverse=True)
    sv = np.bincount(inv, weights=v)
    ss = np.bincount(inv, weights=sh)
    est = sv.sum() / ss.sum()
    rng = np.random.default_rng(seed)
    n = len(u)
    reps = np.empty(B)
    for b in range(0, B, 100):
        idx = rng.integers(0, n, size=(min(100, B - b), n))
        reps[b:b + idx.shape[0]] = sv[idx].sum(1) / np.maximum(1e-12, ss[idx].sum(1))
    return 100 * est, 100 * np.percentile(reps, 5), 100 * np.percentile(reps, 95), n


def mtype_group(s):
    if s in ("moneyline", "child_moneyline"):
        return "moneyline"
    if s in ("spreads", "first_half_spreads", "map_handicap"):
        return "spreads"
    if s in ("totals", "first_half_totals", "team_totals", "soccer_team_totals"):
        return "totals"
    if s.startswith("soccer") or s == "both_teams_to_score":
        return "soccer_props"
    return "other"


def phase(x):
    if np.isnan(x):
        return "unknown"
    return ("a_pre>1h" if x < -3600 else "b_pre<1h" if x < 0 else "c_in0-30m" if x < 1800
            else "d_in30-90m" if x < 5400 else "e_in>90m")


def band(p):
    return ("a<0.20" if p < 0.20 else "b0.20-0.40" if p < 0.40 else "c0.40-0.60" if p < 0.60
            else "d0.60-0.80" if p < 0.80 else "e0.80-0.92" if p < 0.92 else "f>=0.92")


def size_b(u):
    return "a<$5" if u < 5 else "b$5-50" if u < 50 else "c$50-500" if u < 500 else "d>=$500"


def gap_b(g):
    if np.isnan(g):
        return "a_first"
    return "b<10s" if g < 10 else "c10-60s" if g < 60 else "d1-10m" if g < 600 else "e>10m"


def unpaired_b(own, oth):
    d = own - oth
    if own + oth < 1e-9:
        return "a_flat"
    if d <= 0:
        return "b_lighter/bal"
    return "c<$100" if d < 100 else "d$100-1k" if d < 1000 else "e>=$1k"


def opp_b(s):
    if np.isnan(s):
        return "d_never"
    return "a<10m" if s < 600 else "b10-60m" if s < 3600 else "c>1h"


def close_b(x):
    if np.isnan(x):
        return "unknown"
    return "a<30m" if x < 1800 else "b30m-2h" if x < 7200 else "c2-4h" if x < 14400 else "d>4h"


def mcost_b(c):
    return "a<$1.2k" if c < 1170 else "b$1.2k-12k" if c < 12000 else "c>=$12k"


def derive(c):
    n = len(c["cid"])
    d = {}
    d["fam"] = c["fam"]
    d["mtype"] = np.array([mtype_group(s) for s in c["mtype"]], dtype=object)
    d["phase"] = np.array([phase(x) for x in c["rel_start_s"]], dtype=object)
    d["ingame"] = np.array(["ingame" if (not np.isnan(x) and x >= 0) else "pregame/unk"
                            for x in c["rel_start_s"]], dtype=object)
    d["to_close"] = np.array([close_b(x) for x in c["to_close_s"]], dtype=object)
    d["band"] = np.array([band(p) for p in c["px"]], dtype=object)
    d["label"] = c["label"]
    d["unpaired_usd"] = np.array([unpaired_b(a, b) for a, b in zip(c["usd_own"], c["usd_oth"])], dtype=object)
    d["fill_size"] = np.array([size_b(u) for u in c["fill_usd"]], dtype=object)
    d["prev_role"] = c["prev_role"]
    d["any_taker_before"] = np.where(c["n_prior_taker"] > 0, "yes", "no").astype(object)
    d["gap_any"] = np.array([gap_b(g) for g in c["gap_any_s"]], dtype=object)
    d["gap_same"] = np.array([gap_b(g) for g in c["gap_same_s"]], dtype=object)
    d["sweep_tx_n_rn1>1"] = np.where(c["tx_n_rn1"] > 1, "yes", "no").astype(object)
    d["refill60_after(EXPOST)"] = np.where(c["refill60_after"], "yes", "no").astype(object)
    d["opp_later(EXPOST)"] = np.array([opp_b(s) for s in c["opp_later_s"]], dtype=object)
    d["mkt_cost(EXPOST)"] = np.array([mcost_b(x) for x in c["mkt_cost"]], dtype=object)
    assert all(len(v) == n for v in d.values())
    return d


DIMS = ["fam", "mtype", "phase", "to_close", "band", "label", "unpaired_usd", "fill_size", "prev_role",
        "any_taker_before", "gap_any", "gap_same", "sweep_tx_n_rn1>1", "refill60_after(EXPOST)",
        "opp_later(EXPOST)", "mkt_cost(EXPOST)"]
TWO = [("fam", "phase"), ("fam", "band"), ("fam", "mtype"), ("fam", "fill_size"), ("band", "phase"),
       ("label", "fill_size"), ("fam", "label")]


def cell_rows(sel, keys, c, d, h1):
    out = []
    v, sh, ev = c["v"], c["sh"], c["event"]
    combos = {}
    for i in np.where(sel)[0]:
        combos.setdefault(tuple(d[k][i] for k in keys), []).append(i)
    for k in sorted(combos):
        ii = np.array(combos[k])
        est, lo, hi, n = boot(v[ii], sh[ii], ev[ii])
        a = ii[h1[ii]]
        b = ii[~h1[ii]]
        e1 = 100 * v[a].sum() / sh[a].sum() if sh[a].sum() > 0 else np.nan
        e2 = 100 * v[b].sum() / sh[b].sum() if sh[b].sum() > 0 else np.nan
        carries = bool(lo is not None and lo > 0 and e1 > 0 and e2 > 0)
        drags = bool(hi is not None and hi < 0 and e1 < 0 and e2 < 0)
        out.append({"cell": "|".join(map(str, k)), "events": n, "markets": int(len(np.unique(c["cid"][ii]))),
                    "shares": float(sh[ii].sum()), "usd": float((sh[ii] * c["px"][ii]).sum()),
                    "value": float(v[ii].sum()), "c": est, "lo": lo, "hi": hi, "H1": e1, "H2": e2,
                    "carries": carries, "drags": drags})
    return out


def fmt_rows(title, rows, lines):
    lines.append(title)
    lines.append(f"  {'cell':40s} {'events':>6s} {'mkts':>6s} {'usd':>12s} {'value$':>10s} {'c/sh':>7s} "
                 f"{'90% CI':>17s} {'H1':>7s} {'H2':>7s}  flag")
    tot = sum(r["value"] for r in rows)
    for r in rows:
        if r["c"] is None:
            continue
        flag = "CARRIES" if r["carries"] else ("DRAGS" if r["drags"] else "")
        lines.append(f"  {r['cell'][:40]:40s} {r['events']:6d} {r['markets']:6d} {r['usd']:12,.0f} {r['value']:10,.0f} "
                     f"{r['c']:+7.2f} [{r['lo']:+6.2f},{r['hi']:+6.2f}] {r['H1']:+7.2f} {r['H2']:+7.2f}  {flag}")
    lines.append(f"  (cells sum to ${tot:,.0f})")
    lines.append("")


def main():
    pk, out = sys.argv[1], sys.argv[2]
    R = load(pk)
    c = R["cols"]
    d = derive(c)
    h1 = c["half"] == "H1"
    maker = ~c["taker"]
    up = np.isin(c["label"], ["OPEN", "REOPEN", "EXTEND", "SWITCH_X"])
    pops = {"MAKER_IMB_UP": maker & up, "MAKER_COMPLETE": maker & (c["label"] == "COMPLETE"),
            "MAKER_ALL": maker, "TAKER_ALL": ~maker}
    lines = ["RN1 settled value per share by cell (cents/share, after fees, before rebates/rewards). OBSERVED,",
             "historical public fills of another trader; NOT our P&L. 90% CI: bootstrap over events (games).",
             "CARRIES = CI > 0 and both halves > 0; DRAGS = CI < 0 and both halves < 0.",
             "EXPOST dimensions use information after the fill (descriptive only, never an action input).", ""]
    J = {"populations": {}, "dims": {}, "two_way": {}, "leave_out": {}}
    for name, sel in pops.items():
        r = cell_rows(sel, [], c, {"_": np.array(["all"] * len(sel), dtype=object)}, h1) if False else None
        est, lo, hi, n = boot(c["v"][sel], c["sh"][sel], c["event"][sel])
        a, b = sel & h1, sel & ~h1
        J["populations"][name] = {"c": est, "lo": lo, "hi": hi, "events": n, "value": float(c["v"][sel].sum()),
                                  "usd": float((c["sh"][sel] * c["px"][sel]).sum()),
                                  "H1": 100 * c["v"][a].sum() / c["sh"][a].sum(),
                                  "H2": 100 * c["v"][b].sum() / c["sh"][b].sum()}
        lines.append(f"{name:16s} c/sh {est:+.2f} [{lo:+.2f},{hi:+.2f}] events {n} value ${c['v'][sel].sum():,.0f} "
                     f"H1 {J['populations'][name]['H1']:+.2f} H2 {J['populations'][name]['H2']:+.2f}")
    lines.append("")
    sel = pops["MAKER_IMB_UP"]
    for k in DIMS:
        rows = cell_rows(sel, [k], c, d, h1)
        J["dims"][k] = rows
        fmt_rows(f"== MAKER IMB_UP by {k}", rows, lines)
    for k in ("fam", "phase", "band", "fill_size", "mtype"):
        rows = cell_rows(pops["MAKER_COMPLETE"], [k], c, d, h1)
        J["dims"]["COMPLETE:" + k] = rows
        fmt_rows(f"== MAKER COMPLETE by {k}", rows, lines)
    for ks in TWO:
        rows = cell_rows(sel, list(ks), c, d, h1)
        J["two_way"]["x".join(ks)] = rows
        fmt_rows(f"== MAKER IMB_UP by {' x '.join(ks)}", rows, lines)
    # leave-out and our-accessible subsets
    lines.append("== MAKER IMB_UP: leave segments out / keep only what our lane can reach")
    ours = (np.isin(d["fam"], ["tennis", "esports", "football"]) & (d["ingame"] == "ingame")
            & (c["px"] >= 0.20) & (c["px"] < 0.92))
    subsets = {
        "all": sel,
        "without soccer/other": sel & (d["fam"] != "soccer/other"),
        "without pregame": sel & (d["ingame"] == "ingame"),
        "without px>=0.80": sel & (c["px"] < 0.80),
        "without px<0.20": sel & (c["px"] >= 0.20),
        "without fills >=$500": sel & (c["fill_usd"] < 500),
        "without markets RN1 cost>=$12k (EXPOST)": sel & (c["mkt_cost"] < 12000),
        "tennis only": sel & (d["fam"] == "tennis"),
        "tennis, in-game, 0.20-0.92": sel & (d["fam"] == "tennis") & (d["ingame"] == "ingame")
        & (c["px"] >= 0.20) & (c["px"] < 0.92),
        "OUR REACH: tennis/esports/football, in-game, 0.20-0.92": sel & ours,
        "OUR REACH and fill < $50": sel & ours & (c["fill_usd"] < 50),
        "OUR REACH and fill < $5": sel & ours & (c["fill_usd"] < 5),
        "OUR REACH, OPEN only": sel & ours & (c["label"] == "OPEN"),
        "OUR REACH, EXTEND only": sel & ours & (c["label"] == "EXTEND"),
        "NOT our reach": sel & ~ours,
    }
    for nm, ss in subsets.items():
        est, lo, hi, n = boot(c["v"][ss], c["sh"][ss], c["event"][ss])
        a, b = ss & h1, ss & ~h1
        e1 = 100 * c["v"][a].sum() / max(1e-9, c["sh"][a].sum())
        e2 = 100 * c["v"][b].sum() / max(1e-9, c["sh"][b].sum())
        J["leave_out"][nm] = {"c": est, "lo": lo, "hi": hi, "events": n, "value": float(c["v"][ss].sum()),
                              "usd": float((c["sh"][ss] * c["px"][ss]).sum()), "H1": e1, "H2": e2}
        lines.append(f"  {nm:58s} ev {n:6d} usd {J['leave_out'][nm]['usd']:12,.0f} value {c['v'][ss].sum():10,.0f} "
                     f"c {est:+6.2f} [{lo:+6.2f},{hi:+6.2f}] H1 {e1:+6.2f} H2 {e2:+6.2f}")
    lines.append("")
    open(out, "w").write("\n".join(lines) + "\n")
    if len(sys.argv) > 3:
        json.dump(J, open(sys.argv[3], "w"), indent=1, default=float)
    print("\n".join(lines[:12]))


if __name__ == "__main__":
    main()
