"""OPENING ADMISSION EVALUATION (OFFLINE; SIMULATED; analysis only -- no admission code, band or default is changed).

Question (owner, 2026-12-15): should opening admission depend on combined acquisition cost, book liquidity/depth,
execution risk (one-leg risk, time remaining) and whole-portfolio payoff economics rather than a per-side price band?

Method: the opening-only model of analysis/l5/btc5m/open_admission_v2/study.py, unchanged (each side at best bid - 2
ticks shaded to the 0.96 pair ceiling, 0.50 shares a side, maker fee 0, recorded public tape, THROUGH / QUEUE fill
models, the APPROVED opening taker fallback = study arm "MT": all-in <= 0.98, loss <= 0.10, <= 120 s, 1 retry),
settled on the recorded outcome. 91 recorded windows, one night.

Part 1 (features): an opening is simulated from every 5th second of the live opening period (t = 1..60) of every
window, each independently, and tabulated by the features observable at placement. Observations within a window
overlap, so standard errors are a WINDOW bootstrap (cluster = window).
Part 2 (rules): one opening per window at the first second in 1..60 a rule admits; rules fixed in RULES below before
the results were seen, EV table fitted on H1 (first 45 windows) and scored on H2 (last 46).

  python analysis/l5/btc5m/winwin_inventory/opening_admission_eval.py <data root> <cache.pkl> <out.json>
"""
from __future__ import annotations

import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "open_admission_v2"))
import recorded as R  # noqa: E402
import study as S  # noqa: E402

DRAWS = 2000
OPEN_BY = 60


def feats(w, t):
    """Features observable at second t (None when no opening can be priced)."""
    bk = w["book"][t]
    if not R.two_sided(bk):
        return None
    px = S.open_px(bk)
    if px is None:
        return None
    mid = S.mid_up(bk)
    prev = w["book"][max(0, t - 10)]
    move = abs(mid - S.mid_up(prev)) if R.two_sided(prev) else None
    d5 = min(sum(bk[4].values()), sum(bk[5].values()))
    vol = sum(q for tt, _p, q in w["trades"] if t - 10 < tt <= t)
    return {"t": t, "skew": abs(mid - 0.5), "pair": px["UP"] + px["DOWN"], "spread": S.cents(bk[1]) - S.cents(bk[0]),
            "touch": min(bk[2], bk[3]), "depth5": d5, "move10": move, "vol10": vol, "rem": 300 - t,
            "dear_leg": max(px.values()), "cheap_leg": min(px.values()),
            #: whole-portfolio payoff of the two one-leg states (per 0.5 share): the leg that fills alone and loses
            "one_leg_worst": S.Q * max(px.values()) / 100.0, "lock": S.Q * (1 - (px["UP"] + px["DOWN"]) / 100.0)}


BUCKETS = {
    "skew": ("abs(UP mid - 0.5)", [(0, 0.10, "0.00-0.10 (inside 0.40-0.60)"), (0.10, 0.20, "0.10-0.20"),
                                   (0.20, 0.30, "0.20-0.30"), (0.30, 0.51, "0.30-0.50")]),
    "pair": ("fitted maker pair cost (cents)", [(0, 93.5, "<= 93"), (93.5, 94.5, "94"), (94.5, 95.5, "95"),
                                                (95.5, 101, "96")]),
    "spread": ("UP book spread (ticks)", [(0, 1.5, "1"), (1.5, 2.5, "2"), (2.5, 100, ">= 3")]),
    "touch": ("smaller top-of-book size (shares)", [(0, 5, "< 5"), (5, 20, "5-20"), (20, 100, "20-100"),
                                                    (100, 1e12, ">= 100")]),
    "depth5": ("smaller 5-level depth (shares)", [(0, 50, "< 50"), (50, 200, "50-200"), (200, 1000, "200-1000"),
                                                  (1000, 1e12, ">= 1000")]),
    "move10": ("abs mid move over the prior 10 s", [(-1, 0.0101, "<= 1 tick"), (0.0101, 0.0301, "2-3 ticks"),
                                                    (0.0301, 0.0601, "4-6 ticks"), (0.0601, 2, "> 6 ticks")]),
    "vol10": ("public volume traded in the prior 10 s (shares)", [(-1, 1e-9, "0"), (1e-9, 20, "< 20"),
                                                                  (20, 200, "20-200"), (200, 1e12, ">= 200")]),
    "t": ("placement second", [(0, 20.5, "1-20"), (20.5, 40.5, "21-40"), (40.5, 61, "41-60")]),
}


def bucket(name, x):
    if x is None:
        return None
    for lo, hi, lab in BUCKETS[name][1]:
        if lo <= x < hi:
            return lab
    return None


def boot(per_window, fn):
    """Window-bootstrap SE of fn(list of per-window observation lists)."""
    keys = sorted(per_window)
    rng = random.Random(20261215)
    vals = []
    for _ in range(DRAWS):
        obs = []
        for _i in keys:
            obs += per_window[keys[rng.randrange(len(keys))]]
        v = fn(obs)
        if v is not None:
            vals.append(v)
    if len(vals) < 2:
        return None
    mu = sum(vals) / len(vals)
    return (sum((v - mu) ** 2 for v in vals) / (len(vals) - 1)) ** 0.5


def mean_pnl(obs):
    return sum(o["pnl"] for o in obs) / len(obs) if obs else None


def simulate(ws, model):
    """Every 5th second of 1..OPEN_BY of every window: features + the simulated opening's outcome."""
    out = []
    for wi, w in enumerate(ws):
        tbs = S.trades_by_sec(w)
        for t in range(1, OPEN_BY + 1, 5):
            f = feats(w, t)
            if f is None:
                continue
            r = S.run_opening(w, tbs, t, model, "MT")
            out.append(dict(f, w=wi, state=r["state"], pnl=r["pnl"]))
    return out


def feature_tables(obs):
    res = {}
    for name in BUCKETS:
        rows = []
        for _lo, _hi, lab in BUCKETS[name][1]:
            sel = [o for o in obs if bucket(name, o[name]) == lab]
            fl = [o for o in sel if o["state"] != "NO_FILL"]
            one = [o for o in fl if o["state"] == "ONE_LEG"]
            pw = {}
            for o in sel:
                pw.setdefault(o["w"], []).append(o)
            rows.append({"bucket": lab, "placed": len(sel), "windows": len(pw), "filled": len(fl),
                         "p_complete": None if not fl else (len(fl) - len(one)) / len(fl),
                         "p_taker": None if not fl else len([o for o in fl if o["state"] == "COMPLETE_TAKER"]) / len(fl),
                         "one_leg_mean_pnl": mean_pnl(one), "mean_pnl_per_placed": mean_pnl(sel),
                         "se": boot(pw, mean_pnl) if len(pw) > 1 else None})
        res[name] = rows
    return res


# ---- rules (fixed before results) ----------------------------------------------------------------------------

def ev_table(obs):
    """P(complete | fill), mean one-leg P&L and P(fill) by (skew bucket, move10 bucket); Beta(1,1) prior on P and
    one prior one-leg observation of -0.125 so thin cells stay conservative."""
    tab = {}
    for o in obs:
        k = (bucket("skew", o["skew"]), bucket("move10", o["move10"]))
        c = tab.setdefault(k, {"n": 0, "comp": 0, "one": []})
        if o["state"] == "NO_FILL":
            continue
        c["n"] += 1
        if o["state"] == "ONE_LEG":
            c["one"].append(o["pnl"])
        else:
            c["comp"] += 1
    return tab


def ev(tab, f):
    c = tab.get((bucket("skew", f["skew"]), bucket("move10", f["move10"])))
    if not c or not c["n"]:
        return None
    p = (c["comp"] + 1) / (c["n"] + 2)
    one = (sum(c["one"]) - 0.125) / (len(c["one"]) + 1)
    return p * f["lock"] + (1 - p) * one


RULES = {
    "R0 band 0.40-0.60 (live)": lambda f, tab: f["skew"] <= 0.10,
    "R1 pair cost only (fitted pair <= 0.96; any price)": lambda f, tab: True,
    "R2 band 0.30-0.70": lambda f, tab: f["skew"] <= 0.20,
    "R3 calm book: any price, spread <= 2 ticks, mid moved <= 1 tick in 10 s": lambda f, tab: (
        f["spread"] <= 2 and f["move10"] is not None and f["move10"] <= 0.0101),
    "R4 one-leg payoff cap: dear leg <= 0.60 (worst one-leg loss <= 0.30) and calm book": lambda f, tab: (
        f["dear_leg"] <= 60 and f["spread"] <= 2 and f["move10"] is not None and f["move10"] <= 0.0101),
    "R5 band 0.40-0.60 and calm book": lambda f, tab: (
        f["skew"] <= 0.10 and f["spread"] <= 2 and f["move10"] is not None and f["move10"] <= 0.0101),
    "R6 payoff EV > 0 (table by skew x recent move, fitted on H1)": lambda f, tab: (ev(tab, f) or -1) > 0,
    #: POST-HOC (added AFTER the feature tables were seen; exploratory, not a pre-registered rule)
    "R7 POST-HOC lock size: fitted pair <= 0.93, any price": lambda f, tab: f["pair"] <= 93,
    "R8 POST-HOC lock size: fitted pair <= 0.93 inside band 0.40-0.60": lambda f, tab: (
        f["pair"] <= 93 and f["skew"] <= 0.10),
}


def run_rules(ws, model, tab):
    half = len(ws) // 2
    res = {}
    for name, rule in RULES.items():
        pn, st = [], []
        for w in ws:
            tbs = S.trades_by_sec(w)
            t_open = None
            for t in range(1, OPEN_BY + 1):
                f = feats(w, t)
                if f is not None and rule(f, tab):
                    t_open = t
                    break
            if t_open is None:
                pn.append(0.0)
                st.append("NOT_OPENED")
                continue
            r = S.run_opening(w, tbs, t_open, model, "MT")
            pn.append(r["pnl"])
            st.append(r["state"])

        def se(xs):
            pw = {i: [{"pnl": x}] for i, x in enumerate(xs)}
            return boot(pw, lambda o: sum(x["pnl"] for x in o))
        res[name] = {"opened": len([s for s in st if s != "NOT_OPENED"]),
                     "complete": len([s for s in st if s.startswith("COMPLETE")]),
                     "one_leg": st.count("ONE_LEG"), "no_fill": st.count("NO_FILL"),
                     "net": sum(pn), "se": se(pn), "net_h1": sum(pn[:half]), "net_h2": sum(pn[half:]),
                     "se_h2": se(pn[half:]), "worst": min(pn),
                     "one_leg_h2": st[half:].count("ONE_LEG"),
                     "opened_h2": len([s for s in st[half:] if s != "NOT_OPENED"])}
    return res


def main(root, cache, out_path):
    ws = R.complete(R.load(root, cache))
    half = len(ws) // 2
    out = {"label": "SIMULATED; opening-only model on recorded public book + tape; no live parity", "windows": len(ws)}
    md = []
    for model in ("THROUGH", "QUEUE"):
        obs = simulate(ws, model)
        ft = feature_tables(obs)
        tab = ev_table([o for o in obs if o["w"] < half])
        rules = run_rules(ws, model, tab)
        out[model] = {"features": ft, "rules": rules,
                      "ev_table_h1": {"%s | %s" % k: {"n": c["n"], "complete": c["comp"], "one_leg": len(c["one"])}
                                      for k, c in sorted(tab.items(), key=str)}}
        md += ["", "#### Opening outcome by feature at placement, %s fill model (SIMULATED; %d openings placed at "
               "every 5th second of 1-60 s in %d windows; se = window bootstrap)" % (model, len(obs), len(ws)), "",
               "| feature | bucket | placed (windows) | any fill | P(complete given a fill) | of which by the "
               "approved taker | mean one-leg P&L | **mean P&L per placed opening (se)** |", "|" + "---|" * 8]

        def n(x, fmt="%+.4f"):
            return "-" if x is None else fmt % x
        for name in BUCKETS:
            for r in ft[name]:
                md.append("| %s | %s | %d (%d) | %d | %s | %s | %s | **%s (%s)** |" % (
                    BUCKETS[name][0], r["bucket"], r["placed"], r["windows"], r["filled"],
                    n(r["p_complete"], "%.3f"), n(r["p_taker"], "%.3f"), n(r["one_leg_mean_pnl"]),
                    n(r["mean_pnl_per_placed"]), n(r["se"], "%.4f")))
        md += ["", "#### Admission rules, one opening per window at the first admitted second in 1-60 s, %s fill "
               "model (SIMULATED; opening only, no later accumulation)" % model, "",
               "| rule | opened /91 | complete | one-leg | no fill | **net /91 (se)** | net H1 (45) | "
               "**net H2 (46, held out) (se)** | H2 opened / one-leg | worst window |", "|" + "---|" * 10]
        for name, r in rules.items():
            md.append("| %s | %d | %d | %d | %d | **%+.3f (%.3f)** | %+.3f | **%+.3f (%.3f)** | %d / %d | %+.3f |" % (
                name, r["opened"], r["complete"], r["one_leg"], r["no_fill"], r["net"], r["se"], r["net_h1"],
                r["net_h2"], r["se_h2"], r["opened_h2"], r["one_leg_h2"], r["worst"]))
    with open(out_path, "w") as fh:
        json.dump(out, fh, indent=1, sort_keys=True, default=str)
    print("\n".join(md))


if __name__ == "__main__":
    main(*sys.argv[1:4])
