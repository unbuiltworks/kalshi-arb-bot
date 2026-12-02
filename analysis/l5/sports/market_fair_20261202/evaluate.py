"""Evaluate the market-derived fair (src/pmus_market_fair.py) against later
markouts and settlement. TEST data only (coefficients were fitted on the
28 Nov train tapes by fit.py). Read-only, no network.

Usage: MF_S=<scratch root> python3 evaluate.py > output.md
       (also writes result.json next to this file)

Labels: SETTLED = venue/meta outcome or RESOLVED-IN-TAPE (last mid >= 0.97
/ <= 0.03); MARKOUT = side mid h seconds later minus price, not realized;
MODELED = a touch bid assumed filled when the opposite touch later reaches
its price (queue ignored) -- an upper bound on fills, not evidence of fills.
"""
import bisect
import collections
import json
import math
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(HERE)))))
import mf_data  # noqa: E402
from src import pmus_market_fair as MF  # noqa: E402

STEP = 60.0
EXT_RANGE_S = 30.0
B = 2000
RNG = random.Random(20261202)
OUT = {}


def P(*a):
    print(*a)


def boot(groups, stat, n=B):
    """90% CI of stat(list of groups) resampling groups (markets)."""
    keys = list(groups)
    if len(keys) < 2:
        return (None, None)
    vals = []
    for _ in range(n):
        smp = [groups[RNG.choice(keys)] for _ in keys]
        v = stat(smp)
        if v is not None:
            vals.append(v)
    if len(vals) < n * 0.5:
        return (None, None)
    vals.sort()
    return (vals[int(0.05 * len(vals))], vals[int(0.95 * len(vals)) - 1])


def fmt(x, nd=4):
    return "n/a" if x is None else ("%+.*f" % (nd, x))


def ci(c, nd=4):
    return "[%s, %s]" % (fmt(c[0], nd), fmt(c[1], nd))


def ext_band(hist, t):
    """intl_fair_band-like: mid now (age <= 30 s) and its range over the
    last 30 s; needs >= 2 readings spanning >= 20 s."""
    pts = [(tt, e) for tt, e in hist if t - EXT_RANGE_S <= tt <= t]
    if len(pts) < 2 or pts[-1][1]["age"] > 30 or \
            pts[-1][0] - pts[0][0] < 20:
        return None
    ms = [e["p"] for _tt, e in pts]
    p = pts[-1][1]["p"]
    lo, hi = min(ms), max(ms)
    if not (0 < lo <= p <= hi < 1):
        return None
    return {"p": p, "lo": lo, "hi": hi, "age_s": pts[-1][1]["age"],
            "source": "intl"}


def side_vals(prob, side):
    p, lo, hi = float(prob["p"]), float(prob["lo"]), float(prob["hi"])
    if side == "YES":
        return p, lo
    return 1 - p, 1 - hi


# ------------------------------------------------------------ tape walk
def walk(obs_by_slug, outcomes, cfgc, ext_key="intl"):
    """Per market, every STEP s: market band, external band, hybrid; plus
    the touch bids (YES at bid, NO at 1-ask) with modeled fill and
    markouts. No look-ahead in any estimate."""
    rows = []
    for slug, obs in obs_by_slug.items():
        reg = MF.MarketFair()
        ts = [o["t"] for o in obs]
        tops = []
        for o in obs:
            f = MF.features(o["bids"], o["asks"])
            tops.append(None if f is None or f["crossed"] else
                        (f["bid"], f["ask"]))
        ehist = []
        nxt = 0.0
        for i, o in enumerate(obs):
            reg.observe(slug, o["t"], o["bids"], o["asks"], o["vol"],
                        o["last"])
            if o.get(ext_key):
                ehist.append((o["t"], o[ext_key]))
                if len(ehist) > 50:
                    ehist.pop(0)
            if o["t"] < nxt or o.get("ended"):
                continue
            nxt = o["t"] + STEP
            if tops[i] is None:
                continue
            bid, ask = tops[i]
            ex = reg.explain(slug, o["t"], cfgc)
            mkt = ex["band"]
            ext = ext_band(ehist, o["t"])
            hyb = MF.combine(ext, mkt, cfgc) if ext is not None else None
            fut = {}
            for hz in (30, 300):
                j = bisect.bisect_left(ts, o["t"] + hz)
                if j < len(ts) and tops[j] is not None and \
                        ts[j] - (o["t"] + hz) <= max(10, hz / 10):
                    fut[hz] = (tops[j][0] + tops[j][1]) / 2
            # modeled fills for the two touch bids within 60 s
            j1 = bisect.bisect_right(ts, o["t"] + 60)
            fy = fn = None
            for k in range(i + 1, j1):
                if tops[k] is None:
                    continue
                if fy is None and tops[k][1] <= bid + 1e-9:
                    fy = ts[k]
                if fn is None and tops[k][0] >= ask - 1e-9:
                    fn = ts[k]
            rows.append({"slug": slug, "t": o["t"], "bid": bid, "ask": ask,
                         "mid": (bid + ask) / 2, "mkt": mkt,
                         "why": ex["why"], "ext": ext, "hyb": hyb,
                         "fut": fut, "fill": {"YES": fy, "NO": fn},
                         "y": outcomes.get(slug)})
    return rows


_TS = {}


def fut_at(obs_by_slug, slug, t, hz):
    obs = obs_by_slug[slug]
    key = (id(obs_by_slug), slug)
    if key not in _TS:
        _TS[key] = [o["t"] for o in obs]
    ts = _TS[key]
    j = bisect.bisect_left(ts, t + hz)
    if j < len(ts) and ts[j] - (t + hz) <= max(10, hz / 10):
        return mf_data._mid(obs[j])
    return None


# ----------------------------------------------------------- calibration
def calibration(name, rows):
    P("\n### Calibration vs settlement: %s\n" % name)
    srcs = {"mid": lambda r: r["mid"],
            "market": lambda r: float(r["mkt"]["p"]) if r["mkt"] else None,
            "intl": lambda r: r["ext"]["p"] if r["ext"] else None,
            "hybrid": lambda r: float(r["hyb"]["p"]) if r["hyb"] else None}
    lab = [r for r in rows if r["y"] is not None]
    P("Samples with an outcome: %d in %d markets (one per %d s while the "
      "book is two-sided)." % (len(lab), len({r['slug'] for r in lab}),
                               STEP))
    P("\n| Source | Coverage (samples with a fair) | Brier (own coverage) "
      "| Log loss | Brier on the common subset (n) | Δ Brier vs mid, "
      "common subset [90% CI by market] |")
    P("|---|---|---|---|---|---|")
    common = [r for r in lab if all(f(r) is not None for f in srcs.values())]
    res = {}
    for k, f in srcs.items():
        own = [(f(r), r["y"], r["slug"]) for r in lab if f(r) is not None]
        if not own:
            P("| %s | 0 | | | | |" % k)
            continue
        br = sum((p - y) ** 2 for p, y, _ in own) / len(own)
        ll = -sum(math.log(min(max(p if y else 1 - p, 1e-4), 1))
                  for p, y, _ in own) / len(own)
        g = collections.defaultdict(list)
        for r in common:
            g[r["slug"]].append(((f(r) - r["y"]) ** 2) -
                                ((r["mid"] - r["y"]) ** 2))
        cb = (sum((f(r) - r["y"]) ** 2 for r in common) / len(common)
              if common else None)
        d = (sum(sum(v) for v in g.values()) /
             max(1, sum(len(v) for v in g.values()))) if common else None
        c = boot(g, lambda s: sum(sum(v) for v in s) /
                 max(1, sum(len(v) for v in s))) if common else (None, None)
        P("| %s | %d / %d | %.4f | %.4f | %s (%d) | %s %s |" % (
            k, len(own), len(lab), br, ll,
            "n/a" if cb is None else "%.4f" % cb, len(common),
            fmt(d, 5), ci(c, 5)))
        res[k] = {"cov": len(own), "brier": br, "logloss": ll,
                  "brier_common": cb, "d_vs_mid": d, "ci": c}
    return res


# ------------------------------------------------------ markout prediction
def markout_pred(name, rows):
    P("\n### Does the market fair's edge over the mid predict the next "
      "mid move? %s\n" % name)
    P("Regression of mid(t+h) − mid(t) on (market p − mid), samples where "
      "the estimator answered. Slope 1 = the shift is fully realized; 0 = "
      "no information. 90% CI by market.\n")
    P("| h | n | markets | slope | 90% CI | hit rate (sign) |")
    P("|---|---|---|---|---|---|")
    res = {}
    for hz in (30, 300):
        g = collections.defaultdict(list)
        for r in rows:
            if r["mkt"] and hz in r["fut"]:
                e = float(r["mkt"]["p"]) - r["mid"]
                g[r["slug"]].append((e, r["fut"][hz] - r["mid"]))

        def slope(s):
            sx = sum(x * x for v in s for x, _ in v)
            return sum(x * y for v in s for x, y in v) / sx if sx else None
        pts = [x for v in g.values() for x in v]
        sl = slope(list(g.values()))
        nz = [(x, y) for x, y in pts if abs(x) > 1e-9 and abs(y) > 1e-9]
        hit = (sum((x > 0) == (y > 0) for x, y in nz) / len(nz)) if nz \
            else None
        c = boot(g, slope)
        P("| %ds | %d | %d | %s | %s | %s |" % (
            hz, len(pts), len(g), fmt(sl, 3), ci(c, 3),
            "n/a" if hit is None else "%.3f (n=%d)" % (hit, len(nz))))
        res[hz] = {"n": len(pts), "slope": sl, "ci": c, "hit": hit}
    return res


# ----------------------------------------------------- tape selection sim
RULES = {"production (cons. band − px ≥ 0.02)": ("cons", 0.02),
         "point (p − px ≥ 0.01)": ("p", 0.01)}


def admit(prob, side, px, rule):
    if prob is None:
        return False
    p, cons = side_vals(prob, side)
    kind, m = RULES[rule]
    return ((cons if kind == "cons" else p) - px) >= m - 1e-9


def tape_selection(name, rows, obs_by_slug, hours):
    P("\n### Inventory selection on the tape (MODELED touch fills): %s\n"
      % name)
    P("Universe: at every sample, a maker bid at the touch on EACH side "
      "(YES at the bid, NO at 1 − ask) that the tape shows reached within "
      "60 s (MODELED fill). Each fair source admits or rejects it. "
      "Per-contract outcomes: markout = side mid at fill + h − px; settled "
      "= payout − px. Δ = kept − rejected, 90%% CI by market. %.1f "
      "market-hours observed.\n" % hours)
    cands = []
    for r in rows:
        for side in ("YES", "NO"):
            tf = r["fill"][side]
            if tf is None:
                continue
            px = r["bid"] if side == "YES" else 1 - r["ask"]
            if not (0.05 <= px <= 0.95):
                continue
            mk = {}
            for hz in (30, 300):
                m = fut_at(obs_by_slug, r["slug"], tf, hz)
                if m is not None:
                    mk[hz] = (m if side == "YES" else 1 - m) - px
            st = None if r["y"] is None else \
                ((r["y"] if side == "YES" else 1 - r["y"]) - px)
            cands.append(dict(slug=r["slug"], side=side, px=px, mk=mk,
                              st=st, r=r))
    P("| Rule | Source | Admitted (of %d) [markets] | per hour | kept mk30 | "
      "rejected mk30 | Δ mk30 [90%%] | kept mk300 | Δ mk300 [90%%] | kept "
      "settled (n) | Δ settled [90%%] |" % len(cands))
    P("|---|---|---|---|---|---|---|---|---|---|---|")
    res = {}
    for rule in RULES:
        for src, get in (("external (intl)", lambda r: r["ext"]),
                         ("market", lambda r: r["mkt"]),
                         ("hybrid", lambda r: r["hyb"]),
                         ("market fallback if no external",
                          lambda r: r["ext"] if r["ext"] else r["mkt"])):
            kept = [c for c in cands if admit(get(c["r"]), c["side"],
                                              c["px"], rule)]
            ks = {id(c) for c in kept}
            out = {"n": len(kept), "per_h": len(kept) / hours if hours
                   else None}
            cells = []
            for key in ("mk30", "mk300", "st"):
                def val(c):
                    return c["st"] if key == "st" else \
                        c["mk"].get(int(key[2:]))
                g = collections.defaultdict(lambda: [[], []])
                for c in cands:
                    v = val(c)
                    if v is None:
                        continue
                    g[c["slug"]][0 if id(c) in ks else 1].append(v)

                def diff(s):
                    a = [x for v in s for x in v[0]]
                    b = [x for v in s for x in v[1]]
                    if not a or not b:
                        return None
                    return sum(a) / len(a) - sum(b) / len(b)
                a = [x for v in g.values() for x in v[0]]
                b = [x for v in g.values() for x in v[1]]
                ka = sum(a) / len(a) if a else None
                kb = sum(b) / len(b) if b else None
                d = diff(list(g.values()))
                c90 = boot(g, diff) if a and b else (None, None)
                out[key] = {"kept": ka, "rej": kb, "n_kept": len(a),
                            "d": d, "ci": c90}
                cells.append((ka, kb, d, c90, len(a)))
            P("| %s | %s | %d [%d] | %s | %s | %s | %s %s | %s | %s %s | %s (%d) |"
              " %s %s |" % (
                  rule, src, len(kept), len({c["slug"] for c in kept}),
                  "n/a" if out["per_h"] is None else "%.2f" % out["per_h"],
                  fmt(cells[0][0]), fmt(cells[0][1]), fmt(cells[0][2]),
                  ci(cells[0][3]), fmt(cells[1][0]), fmt(cells[1][2]),
                  ci(cells[1][3]), fmt(cells[2][0], 3), cells[2][4],
                  fmt(cells[2][2], 3), ci(cells[2][3], 3)))
            res["%s|%s" % (rule, src)] = out
    return res


def refusals(name, rows):
    c = collections.Counter(r["why"] or "ok" for r in rows)
    P("\nMarket-fair answers on %s: %s" % (name, ", ".join(
        "%s %d" % kv for kv in c.most_common())))
    return dict(c)


# ------------------------------------------------------------ fills (real)
def fills_eval(cfgc):
    U = mf_data.fills()
    P("\n## Real fills (233 maker fills, 71 markets, all settled)\n")
    P("Inputs at the fill: `book_before` (US YES best bid/ask within 5 s "
      "of the fill; **no sizes, no history**) and `fair_before` (the "
      "external fair the bot held, side fair − px). The market fair runs "
      "in its degraded top-of-book mode (REQUIRE_DEPTH=0, MIN_OBS=1; "
      "unknown depth carries the maximum depth penalty), so its p is the "
      "mid. External band: the logged point fair ± 0.005 (the band is not "
      "logged; ±0 and ±0.01 move nothing material). Hybrid = "
      "`combine(external, market)`.\n")
    c = dict(cfgc)
    c.update(require_depth=False, min_obs=1, max_age_s=10)
    for r in U:
        r["mkt"] = None
        r["ext"] = None
        if r["bbid"] is not None and r["bask"] is not None:
            reg = MF.MarketFair()
            reg.observe(r["slug"], r["t"] - (r["bage"] or 0),
                        [[r["bbid"], None]], [[r["bask"], None]])
            ex = reg.explain(r["slug"], r["t"], c)
            r["mkt"] = ex["band"]
            r["mwhy"] = ex["why"]
        if r["fair_before"] is not None:
            sf = r["px"] + r["fair_before"]
            py = sf if r["side"] == "YES" else 1 - sf
            if 0.0051 < py < 0.9949:
                r["ext"] = {"p": py, "lo": py - 0.005, "hi": py + 0.005,
                            "age_s": None, "source": "intl"}
        r["hyb"] = MF.combine(r["ext"], r["mkt"], c) if r["ext"] else None
        r["spc"] = r["settled_pnl"] / r["qty"]
    have = collections.Counter(
        ("ext" if r["ext"] else "-") + "/" + ("mkt" if r["mkt"] else "-")
        for r in U)
    P("Coverage (external/market): %s; market refusals: %s" % (
        dict(have), dict(collections.Counter(
            r.get("mwhy") for r in U if r["bbid"] is not None and
            not r["mkt"]))))
    # markout / settlement prediction by each source's edge at the fill
    P("\n### Does the edge at the fill predict outcomes? (per contract)\n")
    P("Slope of outcome on the source's side edge (side fair p − px), "
      "fills where the source and the outcome exist; 90% CI by market.\n")
    P("| Source | Outcome | n | markets | slope | 90% CI | corr |")
    P("|---|---|---|---|---|---|---|")
    pred = {}
    for src in ("ext", "mkt", "hyb"):
        for oc in ("mk30", "mk300", "spc"):
            g = collections.defaultdict(list)
            for r in U:
                if r[src] is None or r[oc] is None:
                    continue
                p, _ = side_vals(r[src], r["side"])
                g[r["slug"]].append((p - r["px"], r[oc]))

            def slope(s):
                pts = [x for v in s for x in v]
                if len(pts) < 3:
                    return None
                mx = sum(x for x, _ in pts) / len(pts)
                my = sum(y for _, y in pts) / len(pts)
                sx = sum((x - mx) ** 2 for x, _ in pts)
                return (sum((x - mx) * (y - my) for x, y in pts) / sx) \
                    if sx > 1e-12 else None
            pts = [x for v in g.values() for x in v]
            if len(pts) < 3:
                continue
            mx = sum(x for x, _ in pts) / len(pts)
            my = sum(y for _, y in pts) / len(pts)
            sx = math.sqrt(sum((x - mx) ** 2 for x, _ in pts))
            sy = math.sqrt(sum((y - my) ** 2 for _, y in pts))
            cor = (sum((x - mx) * (y - my) for x, y in pts) / (sx * sy)) \
                if sx > 0 and sy > 0 else None
            sl = slope(list(g.values()))
            c90 = boot(g, slope)
            P("| %s | %s | %d | %d | %s | %s | %s |" % (
                src, oc, len(pts), len(g), fmt(sl, 3), ci(c90, 3),
                fmt(cor, 3)))
            pred["%s|%s" % (src, oc)] = {"n": len(pts), "slope": sl,
                                         "ci": c90, "corr": cor}
    # selection
    hours = {"c02": 0.12, "c04": 1.1, "c05": 1.87, "c06": 1.0, "c07": 79.0,
             "c08": 4.83, "c09": 3.0, "c10": 5.0, "c11": 2.03, "c12": 7.17,
             "c13": 14.9, "c14": 3.88, "d01": 1.0, "d02": 2.5}
    tot_h = sum(hours.values())
    srcs = {"external": lambda r: r["ext"], "market": lambda r: r["mkt"],
            "hybrid": lambda r: r["hyb"],
            "fallback": lambda r: r["ext"] if r["ext"] else r["mkt"],
            "hybrid+fallback": lambda r: r["hyb"] if r["ext"] else r["mkt"]}
    P("\n### Inventory selection on the real fills (SIMULATED, no "
      "invention: a kept fill fills as observed, a rejected fill never "
      "fills; nothing is added)\n")
    P("Active hours = campaign windows (%.0f h in all; c07 is 79 h). "
      "Δ = kept − rejected per contract; 90%% CI by market. A source "
      "with no fair at a fill REJECTS it (fail closed), exactly as "
      "the engine does. 'Added' = fills the source keeps that external-"
      "only rejects; 'good' = settled > 0.\n" % tot_h)
    sel = {}
    for uname, UU in (("all 233 fills", U),
                      ("common subset: fills with BOTH an external fair "
                       "and a book", [r for r in U if r["ext"] and r["mkt"]])):
        P("\n**Universe: %s (%d fills, %d markets, settled %.2f)**\n" % (
            uname, len(UU), len({r["slug"] for r in UU}),
            sum(r["settled_pnl"] for r in UU)))
        sel[uname] = _sel_table(UU, srcs, tot_h)
    return {"pred": pred, "sel": sel}


def _sel_table(U, srcs, tot_h):
    P("| Rule | Source | Kept fills (contracts) | per active h | kept "
      "settled/ct | rejected settled/ct | Δ settled [90%] | kept mk30 | "
      "Δ mk30 [90%] | kept mk300 | Δ mk300 [90%] | added (good) | added "
      "settled |")
    P("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    sel = {}
    for rule in RULES:
        base = {id(r) for r in U if admit(r["ext"], r["side"], r["px"], rule)}
        for src, get in srcs.items():
            ks = {id(r) for r in U if admit(get(r), r["side"], r["px"],
                                            rule)}
            cells = []
            for oc in ("spc", "mk30", "mk300"):
                g = collections.defaultdict(lambda: [[], []])
                for r in U:
                    if r[oc] is None:
                        continue
                    g[r["slug"]][0 if id(r) in ks else 1].append(
                        (r[oc], r["qty"]))

                def wavg(xs):
                    q = sum(w for _, w in xs)
                    return sum(v * w for v, w in xs) / q if q else None

                def diff(s):
                    a = [x for v in s for x in v[0]]
                    b = [x for v in s for x in v[1]]
                    if not a or not b:
                        return None
                    return wavg(a) - wavg(b)
                a = [x for v in g.values() for x in v[0]]
                b = [x for v in g.values() for x in v[1]]
                cells.append((wavg(a) if a else None,
                              wavg(b) if b else None,
                              diff(list(g.values())),
                              boot(g, diff) if a and b else (None, None)))
            kept = [r for r in U if id(r) in ks]
            added = [r for r in kept if id(r) not in base]
            P("| %s | %s | %d (%.1f) | %.3f | %s | %s | %s %s | %s | %s %s |"
              " %s | %s %s | %d (%d) | %s |" % (
                  rule, src, len(kept), sum(r["qty"] for r in kept),
                  len(kept) / tot_h, fmt(cells[0][0], 3),
                  fmt(cells[0][1], 3), fmt(cells[0][2], 3),
                  ci(cells[0][3], 3), fmt(cells[1][0]), fmt(cells[1][2]),
                  ci(cells[1][3]), fmt(cells[2][0]), fmt(cells[2][2]),
                  ci(cells[2][3]), len(added),
                  sum(r["settled_pnl"] > 0 for r in added),
                  fmt(sum(r["settled_pnl"] for r in added), 2)))
            sel["%s|%s" % (rule, src)] = {
                "kept": len(kept), "per_h": len(kept) / tot_h,
                "settled_kept": sum(r["settled_pnl"] for r in kept),
                "spc": cells[0], "mk30": cells[1], "mk300": cells[2],
                "added": len(added),
                "added_good": sum(r["settled_pnl"] > 0 for r in added)}
    return sel


def main():
    cfgc = MF.cfg()
    cfgc.update(valid=True)
    P("# Market-derived fair: evaluation output (generated by evaluate.py)")
    P("\nConfig: %s; coefficients B_ID=%s B_I1=%s B_F=%s B_MOM=%s Z=%s" % (
        {k: cfgc[k] for k in ("max_age_s", "max_band", "min_conf",
                              "max_spread", "min_depth", "min_obs",
                              "max_disagree", "hybrid_k")},
        MF.B_ID, MF.B_I1, MF.B_F, MF.B_MOM, MF.Z))
    sets = [("29 Nov spreads/totals/props (rec_mkts, meta outcomes)",
             mf_data.test_mkts(), "intl"),
            ("29 Nov tennis (tri frames, outcome resolved-in-tape)",
             mf_data.test_tennis(), "intl"),
            ("29 Nov tennis, Kalshi as the external",
             mf_data.test_tennis(), "kalshi"),
            ("2 Dec table tennis / ITF (book_samples, no outcomes)",
             mf_data.test_tt(), "intl")]
    for name, (obs, oc), ek in sets:
        P("\n## %s\n" % name)
        rows = walk(obs, oc, cfgc, ek)
        hours = sum((v[-1]["t"] - v[0]["t"]) for v in obs.values()
                    if v) / 3600.0
        res = {"refusals": refusals(name, rows)}
        if any(r["y"] is not None for r in rows):
            res["calib"] = calibration(name, rows)
        res["markout"] = markout_pred(name, rows)
        res["select"] = tape_selection(name, rows, obs, hours)
        OUT[name] = res
    OUT["fills"] = fills_eval(cfgc)
    json.dump(OUT, open(os.path.join(HERE, "result.json"), "w"), indent=1,
              default=str)


if __name__ == "__main__":
    main()
