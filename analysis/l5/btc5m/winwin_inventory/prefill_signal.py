"""DOES THE MARKET JUST BEFORE A FALLING-SIDE FILL TELL A FLUCTUATION FROM A SUSTAINED MOVE?
(DESCRIPTIVE / SIMULATED; one night of 91 recorded windows; no live parity; analysis only.)

Recorded UP book (per second, 5 levels) and public UP trade tape only; DOWN is the mirror. BTC spot is NOT in the
recording, so no spot feature exists here. The tape carries price and size, not the aggressor: a print is classed
SELL (hits the bid) when its price <= the prevailing best bid of the second before it, BUY when >= that ask, else
unclassed.

PRE-REGISTERED before any result was looked at (2026-12-15):
  events     FALLS: a maker bid on a side at P = (its opening bid at 20..40 s) - D, D in 5, 10, 15, 20, 30, resting
             from that second, filled when the tape trades strictly through P or the side's ask <= P; tf = fill
             time. OPEN: the same with D = 0 (a census proxy for an opening first-leg fill). Events of one window
             are nested (a deeper fill follows the shallower ones) and not independent.
  features   all in the filled side's own terms, from data at or before the fill second:
             for h in 1, 3, 5, 10, 30 s:  dmid_h  mid change over the prior h s (cents; negative = falling; the
                                                  speed is dmid_h / h, the same ordering)
                                          vol_h   traded volume in the prior h s
                                          imb_h   (SELL volume - BUY volume) / classed volume in the prior h s
             downticks   consecutive one-second mid declines immediately before the fill (0..30)
             bid_size    displayed size at the side's best bid one second before the fill
             bid_depl_5  that size / the size at its best bid six seconds before the fill
             spread      ask - bid at the fill second
             dist50      |mid - 50| at the fill second
             t_rem       seconds left at the fill
             big_print   largest print / all volume in the last second before the fill (1 = a single print)
             depth_d     the fall depth D (FALLS only)
             "The other side's ask lifting" is the mirror of this side's bid falling (ask_other = 100 - bid) and is
             therefore not a separate feature in this recording.
  outcomes   comp10 / comp30 / comp: the other side maker-reachable at pair <= 0.96 (a bid at 96 - P traded strictly
             through, or its ask <= 96 - P) within 10 s / 30 s / ever. win: the filled side wins. lost: no
             completion at <= 1.00 and the side loses. PRIMARY outcome: comp.
  univariate terciles of each feature over all events; rate of each outcome by tercile; z for top minus bottom
             tercile (two-proportion); the same z in H1 (first 45 windows) and H2 (last 46). "Survives" = |z| >= 2
             with the same sign in both halves, for the primary outcome.
  model      logistic regression for comp on dmid_5, dmid_30, log1p(vol_10), imb_10, log1p(bid_size), spread,
             dist50, t_rem (and depth_d for FALLS); features standardised on H1; L2 penalty 1.0; fitted on H1 only,
             scored on H2: AUC, calibration by tercile of the prediction, and EV per share (4 if comp else the
             settlement value - P) for the top and bottom predicted tercile against all H2 events. One model per
             event set; no feature or hyper-parameter search.
"""
from __future__ import annotations

import json
import math
import os
import random
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "open_admission_v2"))
sys.path.insert(0, HERE)
import reversals as V  # noqa: E402

RESULTS = os.path.join(HERE, "prefill_signal_results.json")
CONCLUSION = os.path.join(HERE, "prefill_signal_conclusion.md")
HS = (1, 3, 5, 10, 30)
OUTCOMES = ("comp10", "comp30", "comp", "win", "lost")
SINGLE = ("downticks", "bid_size", "bid_depl_5", "spread", "dist50", "t_rem", "big_print")
FEATURES = tuple("%s_%d" % (k, h) for k in ("dmid", "vol", "imb") for h in HS) + SINGLE
MODEL = ("dmid_5", "dmid_30", "vol_10", "imb_10", "bid_size", "spread", "dist50", "t_rem")
LOGS = ("vol_10", "bid_size")
UP, DN = "UP", "DOWN"


def book(w):
    """Per second: {side: (bid, ask, bid size)} cents or None."""
    out = []
    for bk in w["book"]:
        if bk is None or not 0 < bk[0] < bk[1] < 1:
            out.append(None)
        else:
            b, a = V.c(bk[0]), V.c(bk[1])
            out.append({UP: (b, a, float(bk[2])), DN: (100 - a, 100 - b, float(bk[3]))})
    return out


def at(bk, s, side):
    """The latest two-sided book at or before second s."""
    for i in range(min(int(s), len(bk) - 1), -1, -1):
        if bk[i] is not None:
            return bk[i][side]
    return None


def features(w, bk, side, tf):
    s = int(math.floor(tf))
    now = at(bk, s, side)
    if now is None:
        return None
    mid = (now[0] + now[1]) / 2.0
    f = {"spread": float(now[1] - now[0]), "dist50": abs(mid - 50.0), "t_rem": 300.0 - tf}
    tr = [(t, V.sp(side, V.c(p)), float(q)) for t, p, q in w["trades"] if tf - 30 <= t <= tf]
    for h in HS:
        past = at(bk, max(0, s - h), side)
        f["dmid_%d" % h] = None if past is None else mid - (past[0] + past[1]) / 2.0
        sell = buy = vol = 0.0
        for t, p, q in tr:
            if t < tf - h:
                continue
            vol += q
            ref = at(bk, max(0, int(math.ceil(t)) - 1), side)
            if ref is not None:
                if p <= ref[0]:
                    sell += q
                elif p >= ref[1]:
                    buy += q
        f["vol_%d" % h] = vol
        f["imb_%d" % h] = None if sell + buy <= 0 else (sell - buy) / (sell + buy)
    n, prev = 0, mid
    for k in range(1, 31):
        b = at(bk, s - k, side) if s - k >= 0 else None
        if b is None:
            break
        m = (b[0] + b[1]) / 2.0
        if m > prev:
            n += 1
            prev = m
        else:
            break
    f["downticks"] = float(n)
    b1, b6 = at(bk, max(0, s - 1), side), at(bk, max(0, s - 6), side)
    f["bid_size"] = None if b1 is None else b1[2]
    f["bid_depl_5"] = None if b1 is None or b6 is None or b6[2] <= 0 else b1[2] / b6[2]
    last = [q for t, _p, q in tr if t >= tf - 1]
    f["big_print"] = None if not last else max(last) / sum(last)
    return f


def events(ws):
    out = []
    slugs = sorted(w["slug"] for w in ws)
    half = set(slugs[len(slugs) // 2:])
    for w in ws:
        q, tr = V.series(w)
        bk = book(w)
        ref = V.refs(q).get("OPEN")
        if ref is None:
            continue
        t0, px = ref
        for side in (UP, DN):
            o = DN if side == UP else UP
            for d in (0, 5, 10, 15, 20, 30):
                P = px[side] - d
                if P < 1:
                    continue
                tf = V.first_fill(q, tr, side, P, t0)
                if tf is None or tf >= 300:
                    continue
                f = features(w, bk, side, tf)
                if f is None:
                    continue
                c96 = V.first_fill(q, tr, o, 96 - P, tf) if 96 - P >= 1 else None
                c100 = V.first_fill(q, tr, o, 100 - P, tf) if 100 - P >= 1 else None
                win = w["outcome"] == side
                f["depth_d"] = float(d)
                out.append({"slug": w["slug"], "h2": w["slug"] in half, "set": "OPEN" if d == 0 else "FALLS",
                            "d": d, "P": P, "f": f,
                            "y": {"comp10": c96 is not None and c96 - tf <= 10,
                                  "comp30": c96 is not None and c96 - tf <= 30, "comp": c96 is not None,
                                  "win": win, "lost": c100 is None and not win},
                            "ev": 4.0 if c96 is not None else (100.0 if win else 0.0) - P})
    return out


def z2(k1, n1, k2, n2):
    if not n1 or not n2:
        return 0.0
    p = (k1 + k2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1.0 / n1 + 1.0 / n2))
    return 0.0 if se == 0 else (k2 / n2 - k1 / n1) / se


def terciles(ev, feat):
    xs = sorted(e["f"][feat] for e in ev if e["f"].get(feat) is not None)
    if len(xs) < 9:
        return None
    return xs[len(xs) // 3], xs[2 * len(xs) // 3]


def univariate(ev, feat, cuts):
    lo, hi = cuts
    g = [[], [], []]
    for e in ev:
        x = e["f"].get(feat)
        if x is None:
            continue
        g[0 if x <= lo else (1 if x <= hi else 2)].append(e)
    out = {"cuts": [lo, hi], "n": [len(x) for x in g]}
    for y in OUTCOMES:
        k = [sum(1 for e in x if e["y"][y]) for x in g]
        out[y] = {"k": k, "z": z2(k[0], len(g[0]), k[2], len(g[2]))}
    out["ev"] = [sum(e["ev"] for e in x) / len(x) if x else None for x in g]
    return out


def auc(p, y):
    pos = [a for a, b in zip(p, y) if b]
    neg = [a for a, b in zip(p, y) if not b]
    if not pos or not neg:
        return None
    r = sorted(range(len(p)), key=lambda i: p[i])
    rank = [0.0] * len(p)
    i = 0
    while i < len(r):
        j = i
        while j + 1 < len(r) and p[r[j + 1]] == p[r[i]]:
            j += 1
        for k in range(i, j + 1):
            rank[r[k]] = (i + j) / 2.0 + 1
        i = j + 1
    s = sum(rank[i] for i in range(len(p)) if y[i])
    return (s - len(pos) * (len(pos) + 1) / 2.0) / (len(pos) * len(neg))


def boot(by_window, draws=2000):
    rng = random.Random(20261215)
    ws = list(by_window.values())
    if len(ws) < 2:
        return 0.0
    ms = []
    for _ in range(draws):
        s = c = 0.0
        for _i in range(len(ws)):
            a, b = ws[rng.randrange(len(ws))]
            s += a
            c += b
        ms.append(s / c if c else 0.0)
    mu = sum(ms) / draws
    return math.sqrt(sum((m - mu) ** 2 for m in ms) / (draws - 1))


def ev_cell(ev):
    by = {}
    for e in ev:
        a = by.setdefault(e["slug"], [0.0, 0])
        a[0] += e["ev"]
        a[1] += 1
    n = len(ev)
    return {"n": n, "ev": sum(e["ev"] for e in ev) / n if n else None, "se": boot(by),
            "comp": sum(1 for e in ev if e["y"]["comp"]), "lost": sum(1 for e in ev if e["y"]["lost"])}


def model(ev, names):
    tr, te = [e for e in ev if not e["h2"]], [e for e in ev if e["h2"]]

    def raw(e, k):
        x = e["f"].get(k)
        return None if x is None else (math.log1p(x) if k in LOGS else x)
    med = {k: float(np.median([raw(e, k) for e in tr if raw(e, k) is not None])) for k in names}

    def mat(es):
        return np.array([[raw(e, k) if raw(e, k) is not None else med[k] for k in names] for e in es], dtype=float)
    Xtr, Xte = mat(tr), mat(te)
    mu, sd = Xtr.mean(axis=0), Xtr.std(axis=0)
    sd[sd == 0] = 1.0
    Xtr, Xte = (Xtr - mu) / sd, (Xte - mu) / sd
    A = np.hstack([np.ones((len(tr), 1)), Xtr])
    y = np.array([1.0 if e["y"]["comp"] else 0.0 for e in tr])
    w = np.zeros(A.shape[1])
    pen = np.eye(A.shape[1])
    pen[0, 0] = 0.0
    for _ in range(50):
        p = 1.0 / (1.0 + np.exp(-A @ w))
        H = A.T @ (A * (p * (1 - p))[:, None]) + pen
        w = w - np.linalg.solve(H, A.T @ (p - y) + pen @ w)
    pte = 1.0 / (1.0 + np.exp(-(np.hstack([np.ones((len(te), 1)), Xte]) @ w)))
    ptr = 1.0 / (1.0 + np.exp(-A @ w))
    yte = [e["y"]["comp"] for e in te]
    order = sorted(range(len(te)), key=lambda i: pte[i])
    third = len(te) // 3
    groups = {"bottom": [te[i] for i in order[:third]], "middle": [te[i] for i in order[third:2 * third]],
              "top": [te[i] for i in order[2 * third:]]}
    calib = {g: {"mean_pred": float(np.mean([pte[i] for i in idx])) if idx else None}
             for g, idx in (("bottom", order[:third]), ("middle", order[third:2 * third]), ("top", order[2 * third:]))}
    return {"n_train": len(tr), "n_test": len(te), "coef": {k: float(v) for k, v in zip(("intercept",) + names, w)},
            "auc_train": auc(list(ptr), [bool(v) for v in y]), "auc_test": auc(list(pte), yte),
            "base_rate_test": sum(yte) / len(te) if te else None,
            "groups": {g: dict(ev_cell(es), mean_pred=calib[g]["mean_pred"]) for g, es in groups.items()},
            "all_test": ev_cell(te)}


def summarise(ws):
    ev = events(ws)
    out = {"windows": len(ws), "sets": {}}
    for name in ("FALLS", "OPEN"):
        es = [e for e in ev if e["set"] == name]
        feats = FEATURES + (("depth_d",) if name == "FALLS" else ())
        uni = {}
        for k in feats:
            cuts = terciles(es, k)
            if cuts is None:
                continue
            u = univariate(es, k, cuts)
            for tag, sub in (("h1", [e for e in es if not e["h2"]]), ("h2", [e for e in es if e["h2"]])):
                u["z_comp_" + tag] = univariate(sub, k, cuts)["comp"]["z"]
            uni[k] = u
        out["sets"][name] = {
            "n": len(es), "n_h1": sum(1 for e in es if not e["h2"]), "n_h2": sum(1 for e in es if e["h2"]),
            "rates": {y: sum(1 for e in es if e["y"][y]) for y in OUTCOMES}, "ev": ev_cell(es),
            "univariate": uni,
            "model": model(es, MODEL + (("depth_d",) if name == "FALLS" else ()))}
    return out


FTXT = {"downticks": "consecutive 1 s mid declines before the fill", "bid_size": "bid size 1 s before the fill",
        "bid_depl_5": "bid size now / 5 s earlier", "spread": "spread at the fill (c)",
        "dist50": "|mid - 50| at the fill (c)", "t_rem": "seconds left at the fill",
        "big_print": "largest print / volume, last second", "depth_d": "fall depth D (c)"}
for _h in HS:
    FTXT["dmid_%d" % _h] = "mid change, prior %d s (c)" % _h
    FTXT["vol_%d" % _h] = "traded volume, prior %d s" % _h
    FTXT["imb_%d" % _h] = "sell minus buy share of volume, prior %d s" % _h


def pct(k, n):
    return "n/a" if not n else "%.0f%%" % (100.0 * k / n)


def ci(k, n):
    if not n:
        return "n/a"
    lo, hi = V.wilson(k, n)
    return "%.0f%% [%.0f-%.0f]" % (100.0 * k / n, 100 * lo, 100 * hi)


def render():
    with open(RESULTS) as fh:
        R = json.load(fh)
    L = ["# Does the market just before a fill tell a fluctuation from a sustained move? (DESCRIPTIVE / SIMULATED; "
         "one night; no live parity; analysis only)", "",
         "Recorded book and public tape of %d windows; no controller. Events, features, outcomes, the survival "
         "criterion and the model were fixed in the docstring of `prefill_signal.py` before any result was produced; "
         "nothing was added or dropped afterwards. **BTC spot is not in the recording**, so no spot feature could be "
         "tested. The tape has no aggressor flag; it is inferred from the prevailing quote. Pinned by "
         "`tests/test_l5_btc5m_ww_inventory_prefill.py`. **Nothing here is a fill or realized P&L.**" % R["windows"],
         ""]
    for name, title in (("FALLS", "Falling-side fills (D = 5-30c under the opening bid)"),
                        ("OPEN", "Opening-price fills (D = 0; census proxy for an opening first leg)")):
        S = R["sets"][name]
        n = S["n"]
        L += ["## %s" % title, "",
              "%d events (H1 %d, H2 %d). Completed at <= 0.96 within 10 s %s, within 30 s %s, ever %s; side wins "
              "%s; lost in full %s. EV per share under the 0.96 completion rule: %+.2f (%.2f) cents." % (
                  n, S["n_h1"], S["n_h2"], pct(S["rates"]["comp10"], n), pct(S["rates"]["comp30"], n),
                  pct(S["rates"]["comp"], n), pct(S["rates"]["win"], n), pct(S["rates"]["lost"], n),
                  S["ev"]["ev"], S["ev"]["se"]), "",
              "#### Univariate separation: outcome rates by tercile of each feature (low / middle / high)", "",
              "| feature | tercile cuts | completed ever [95%]: low / middle / high | z high-low, all | z in H1 | z "
              "in H2 | survives (|z| >= 2, same sign, both halves) | completed within 30 s: low / mid / high (z) | "
              "lost in full: low / mid / high (z) | side wins: low / mid / high (z) | EV per share: low / mid / "
              "high |", "|" + "---|" * 11]
        tests = surv = big = 0
        for k, u in S["univariate"].items():
            nn = u["n"]
            ok = abs(u["z_comp_h1"]) >= 2 and abs(u["z_comp_h2"]) >= 2 and u["z_comp_h1"] * u["z_comp_h2"] > 0
            tests += 1
            surv += ok
            big += abs(u["comp"]["z"]) >= 2
            L.append("| %s | %.2f / %.2f | %s | %+.1f | %+.1f | %+.1f | %s | %s (%+.1f) | %s (%+.1f) | %s (%+.1f) | "
                     "%s |" % (
                         FTXT[k], u["cuts"][0], u["cuts"][1],
                         " / ".join(ci(u["comp"]["k"][i], nn[i]) for i in range(3)), u["comp"]["z"],
                         u["z_comp_h1"], u["z_comp_h2"], "YES" if ok else "no",
                         " / ".join(pct(u["comp30"]["k"][i], nn[i]) for i in range(3)), u["comp30"]["z"],
                         " / ".join(pct(u["lost"]["k"][i], nn[i]) for i in range(3)), u["lost"]["z"],
                         " / ".join(pct(u["win"]["k"][i], nn[i]) for i in range(3)), u["win"]["z"],
                         " / ".join("n/a" if x is None else "%+.1f" % x for x in u["ev"])))
        L += ["", "Multiple comparisons: %d features tested on the primary outcome. %d have |z| >= 2 on all events "
              "(about %.1f expected by chance alone if the features were independent; they are not, the horizons "
              "overlap). %d survive in both halves. A Bonferroni threshold for %d tests is |z| >= %.1f." % (
                  tests, big, 0.0455 * tests, surv, tests, 3.0 if tests <= 20 else 3.1), ""]
        M = S["model"]
        L += ["#### Pre-registered logistic model for completion at <= 0.96, fitted on H1 (%d events), scored on H2 "
              "(%d events)" % (M["n_train"], M["n_test"]), "",
              "AUC in sample (H1) %.3f; **AUC out of sample (H2) %.3f** (0.5 = no information). H2 base rate %s." % (
                  M["auc_train"], M["auc_test"], pct(round(M["base_rate_test"] * M["n_test"]), M["n_test"])), "",
              "Standardised coefficients (H1): " + ", ".join(
                  "%s %+.2f" % (k, v) for k, v in M["coef"].items() if k != "intercept") + ".", "",
              "| H2 group by predicted completion | events (participation) | mean predicted | completed (observed) | "
              "lost in full | **EV per share (se)** |", "|---|---|---|---|---|---|"]
        for g, txt in (("top", "top tercile (take only these)"), ("middle", "middle tercile"),
                       ("bottom", "bottom tercile (skip these)")):
            v = M["groups"][g]
            L.append("| %s | %d (%s) | %.0f%% | %s | %s | **%+.2f (%.2f)** |" % (
                txt, v["n"], pct(v["n"], M["n_test"]), 100 * v["mean_pred"], ci(v["comp"], v["n"]),
                pct(v["lost"], v["n"]), v["ev"], v["se"]))
        v = M["all_test"]
        L.append("| all H2 events | %d (100%%) | - | %s | %s | **%+.2f (%.2f)** |" % (
            v["n"], ci(v["comp"], v["n"]), pct(v["lost"], v["n"]), v["ev"], v["se"]))
        L.append("")
    with open(CONCLUSION) as fh:
        L += [fh.read().rstrip()]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    import recorded as REC
    root = os.environ.get("L5_OA2_DATA", "/tmp/claude-0/s/528723647497/scratchpad/calib_dl")
    cache = os.environ.get("L5_OA2_CACHE", "/tmp/claude-0/s/528723647497/scratchpad/oa2/rec.pkl")
    o = summarise(REC.complete(REC.load(root, cache)))
    with open(RESULTS, "w") as fh:
        json.dump(o, fh, indent=1, sort_keys=True)
    print("windows", o["windows"], {k: v["n"] for k, v in o["sets"].items()})
