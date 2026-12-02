"""Shared table builder for fit.py (FIT window) and evaluate.py (TEST window)."""
import collections
import json
import os

import numpy as np

import ee_lib as L

TAKER_TH = (0.00, 0.01, 0.02, 0.03, 0.04, 0.06)
TAKER_H = (30, 60, 300, "settle")
MAKER_TH = (0.00, 0.01, 0.02, 0.03, 0.04)
MAKER_H = (30, 60, 300, "settle")
LATS = (0, "next", 5)


def f(x, n=4):
    if x is None:
        return "–"
    if isinstance(x, (tuple, list)):
        return "[%s, %s]" % (f(x[0], n), f(x[1], n))
    return ("%+." + str(n) + "f") % x if isinstance(x, float) else str(x)


def load_settle(data):
    st = {}
    fn = os.path.join(L.S, "eecap", "out", "settle.jsonl")
    if os.path.exists(fn):
        for line in open(fn):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("settlementPx") is not None:
                st[r["slug"]] = float(r["settlementPx"])
    src = collections.Counter()
    out = {}
    for s, v in data.items():
        if s in st and st[s] in (0.0, 1.0):
            out[s] = st[s]
            src["venue"] += 1
        else:
            y = L.resolved_in_tape(v)
            if y is not None:
                out[s] = y
                src["in_tape"] += 1
            else:
                src["unknown"] += 1
    return out, dict(src)


def by_cat(data):
    out = {c: {s: v for s, v in data.items() if L.cat_of(s) == c} for c in L.CATS}
    out["pooled"] = data
    return out


def coverage(data, P):
    P("| Category | markets | events | PMUS samples | with external fair | intl | Kalshi | market-hours | median sample gap s |")
    P("|---|---|---|---|---|---|---|---|---|")
    for c, dd in by_cat(data).items():
        if not dd:
            P("| %s | 0 | | | | | | | |" % c)
            continue
        n = sum(len(v) for v in dd.values())
        nf = sum(1 for v in dd.values() for s in v if s.F is not None)
        ni = sum(1 for v in dd.values() for s in v if s.Fi is not None)
        nk = sum(1 for v in dd.values() for s in v if s.Fk is not None)
        gaps = sorted(b.t - a.t for v in dd.values() for a, b in zip(v, v[1:]) if b.t - a.t < 60)
        hrs = sum(L.market_hours(dd).values())
        P("| %s | %d | %d | %d | %d | %d | %d | %.1f | %.1f |" % (
            c, len(dd), len({L.event_of(s) for s in dd}), n, nf, ni, nk, hrs, gaps[len(gaps) // 2] if gaps else 0))


def panel_tables(data, settle, P, res):
    P("\n### Unconditional panel: Δmid(h) on E = F − mid (slope, 90% CI by event, corr, sign hit on |E| ≥ 1c)\n")
    P("| Category | h | n | events | slope | 90% CI | corr | hit | n(hit) |")
    P("|---|---|---|---|---|---|---|---|---|")
    for c, dd in by_cat(data).items():
        for h in L.HORIZONS + ("settle",):
            r = L.panel_summary(L.panel_points(dd, h, settle=settle))
            res.setdefault("panel", {}).setdefault(c, {})[str(h)] = r
            if r:
                P("| %s | %s | %d | %d | %s | %s | %s | %s | %d |" % (c, h, r["n"], r["events"], f(r["slope"], 3),
                                                                    f(r["ci"], 3), f(r["corr"], 3), f(r["hit"], 3), r["n_hit"]))
    P("\n### Per external source (pooled, h = 30 s)\n")
    P("| Source | n | events | slope | 90% CI | corr | hit |")
    P("|---|---|---|---|---|---|---|")
    for src in ("F", "Fi", "Fk"):
        r = L.panel_summary(L.panel_points(data, 30, src=src))
        res.setdefault("by_source", {})[src] = r
        if r:
            P("| %s | %d | %d | %s | %s | %s | %s |" % (src, r["n"], r["events"], f(r["slope"], 3), f(r["ci"], 3),
                                                     f(r["corr"], 3), f(r["hit"], 3)))
    P("\n### Decay curve (slope of Δmid(h) on E; pooled and per category)\n")
    cats = [c for c, dd in by_cat(data).items() if dd]
    P("| h (s) | " + " | ".join(cats) + " |")
    P("|---|" + "---|" * len(cats))
    for h in L.DECAY:
        cells = []
        for c in cats:
            r = L.panel_summary(L.panel_points(by_cat(data)[c], h))
            res.setdefault("decay", {}).setdefault(c, {})[h] = r and {"slope": r["slope"], "ci": r["ci"], "corr": r["corr"]}
            cells.append("%s %s" % (f(r["slope"], 2), f(r["ci"], 2)) if r else "–")
        P("| %d | %s |" % (h, " | ".join(cells)))
    P("\n### Mean move per unit edge, by |E| bin (pooled, h = 30 s and 300 s)\n")
    for h in (30, 300):
        P("\nh = %d s\n" % h)
        P("| E bin | n | mean E | mean Δmid | Δmid / E |")
        P("|---|---|---|---|---|")
        for lo, hi, n, mx, my in L.bins(L.panel_points(data, h)):
            P("| [%+.3f, %+.3f) | %d | %s | %s | %s |" % (lo, hi, n, f(mx), f(my),
                                                        f(my / mx, 2) if mx and abs(mx) > 1e-4 and my is not None else "–"))
    # exceedance of fee / AS thresholds
    P("\n### How often does the edge clear costs? (share of samples)\n")
    P("Taker edge = max(F − ask, bid − F) − fee/contract at clip min(2, $1/p); maker edge = max(F − bid, ask − F).\n")
    P("| Category | samples | taker edge ≥ 0 | ≥ 1c | ≥ 2c | ≥ 3c | maker edge ≥ 1c | ≥ 2c | ≥ 3c | taker ≥ 1c events per market-hour |")
    P("|---|---|---|---|---|---|---|---|---|---|")
    for c, dd in by_cat(data).items():
        if not dd:
            continue
        te, me = [], []
        for v in dd.values():
            for s in v:
                if s.F is None:
                    continue
                cy, cn = L.clip_for(s.a, "cap"), L.clip_for(1 - s.b, "cap")
                te.append(max(s.F - s.a - L.fee_charge(s.a, cy) / cy, s.b - s.F - L.fee_charge(1 - s.b, cn) / cn))
                me.append(max(s.F - s.b, s.a - s.F))
        if not te:
            continue
        # episodes: entries into taker>=1c per market-hour
        ep = 0
        for v in dd.values():
            prev = False
            for s in v:
                if s.F is None:
                    continue
                cy, cn = L.clip_for(s.a, "cap"), L.clip_for(1 - s.b, "cap")
                on = max(s.F - s.a - L.fee_charge(s.a, cy) / cy, s.b - s.F - L.fee_charge(1 - s.b, cn) / cn) >= 0.01
                ep += on and not prev
                prev = on
        hrs = sum(L.market_hours(dd).values())
        sh = lambda xs, t: sum(1 for x in xs if x >= t) / len(xs)
        res.setdefault("exceed", {})[c] = {"taker_ge_1c": sh(te, 0.01), "maker_ge_2c": sh(me, 0.02), "episodes_ph": ep / hrs}
        P("| %s | %d | %.3f | %.3f | %.3f | %.3f | %.3f | %.3f | %.3f | %.2f |" % (
            c, len(te), sh(te, 0), sh(te, 0.01), sh(te, 0.02), sh(te, 0.03), sh(me, 0.01), sh(me, 0.02), sh(me, 0.03),
            ep / hrs if hrs else 0))


def confound(data, P, res):
    """Is it the external information, or PMUS's own mean reversion?
    Joint OLS of Δmid(30) on E and on R = (PMUS mid 60 s ago) − mid."""
    P("\n### Control for PMUS's own reversal (h = 30 s): joint OLS Δmid = a + b·E + c·R, R = mid(t−60 s) − mid(t)\n")
    P("| Category | n | b (external) | 90% CI | c (own reversal) | 90% CI | b alone |")
    P("|---|---|---|---|---|---|---|")
    import bisect
    for c, dd in by_cat(data).items():
        rows = collections.defaultdict(list)
        for slug, v in dd.items():
            for seg in L.segments(v):
                ts = [s.t for s in seg]
                for i, s in enumerate(seg):
                    if s.F is None:
                        continue
                    j = L.at_or_after(seg, ts, s.t, 30)
                    k = bisect.bisect_left(ts, s.t - 60)
                    if j is None or k >= i or s.t - seg[k].t > 70:
                        continue
                    rows[L.event_of(slug)].append((s.F - s.m, seg[k].m - s.m, seg[j].m - s.m))
        if not rows:
            continue

        def suff(g):
            a = np.asarray(g)
            X = np.column_stack([np.ones(len(a)), a[:, 0], a[:, 1]])
            return np.concatenate([(X.T @ X).ravel(), X.T @ a[:, 2]])
        S = [suff(g) for g in rows.values()]

        def fit(T):
            out = []
            for t in T:
                A = t[:9].reshape(3, 3)
                bvec = t[9:]
                try:
                    out.append(np.linalg.solve(A, bvec))
                except np.linalg.LinAlgError:
                    out.append([np.nan] * 3)
            return np.asarray(out)
        tot = np.sum(S, axis=0)
        coef = fit([tot])[0]
        cib = L.boot_sums(S, lambda T: fit(T)[:, 1])
        cic = L.boot_sums(S, lambda T: fit(T)[:, 2])
        alone = L.ols([(x, y) for g in rows.values() for x, _, y in g])
        res.setdefault("confound", {})[c] = {"b": float(coef[1]), "b_ci": cib, "c": float(coef[2]), "c_ci": cic}
        P("| %s | %d | %s | %s | %s | %s | %s |" % (c, sum(len(g) for g in rows.values()), f(float(coef[1]), 3),
                                                   f(cib, 3), f(float(coef[2]), 3), f(cic, 3), f(alone, 3)))


def taker_tables(data, settle, P, res, params=None):
    hrs_all = {c: sum(L.market_hours(dd).values()) for c, dd in by_cat(data).items()}
    if params is None:
        P("\n### TAKER grid (FIT; latency = next sample; exit by crossing back at the touch with fee, or settlement)\n")
        P("| Category | θ_T | H | trades | events | net/ct | 90% CI | gross/ct | fee/ct | win | $/market-hour |")
        P("|---|---|---|---|---|---|---|---|---|---|---|")
        grid = {}
        for c, dd in by_cat(data).items():
            if not dd:
                continue
            for th in TAKER_TH:
                for H in TAKER_H:
                    tr = L.taker_sim(dd, th, H, lat="next", settle=settle, exit_mode="touch")
                    s = L.trade_summary(tr, hrs_all[c])
                    grid[(c, th, H)] = s
                    if s["n"]:
                        P("| %s | %.2f | %s | %d | %d | %s | %s | %s | %s | %.2f | %s |" % (
                            c, th, H, s["n"], s["events"], f(s["per_ct"]), f(s["ci_per_ct"]), f(s["gross_per_ct"]),
                            f(s["fees_per_ct"]), s["win"], f(s["per_hour"], 3)))
        return grid
    return None


def taker_eval(data, settle, P, res, chosen):
    """Frozen-parameter taker economics: latency, rebate, fee sensitivity, clip."""
    P("\n### TAKER economics at the frozen parameters (exit by crossing back at the touch; settlement where H = settle)\n")
    P("| Category | θ_T | H | latency | clip | fee θ | rebate | trades | events | net/ct | 90% CI | $/market-hour | 90% CI $/h |")
    P("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for c, dd in by_cat(data).items():
        if not dd:
            continue
        th, H = chosen.get(c, chosen["pooled"])
        hrs = sum(L.market_hours(dd).values())
        for lat in (0, "next", 5):
            for clip in ("cap", "small"):
                for fth, reb in ((L.THETA, 0.0), (L.THETA, 0.7), (L.D("0.095"), 0.0)):
                    if (clip == "small" or fth != L.THETA) and lat != "next":
                        continue
                    tr = L.taker_sim(dd, th, H, lat=lat, clipmode=clip, settle=settle, fee_theta=fth, rebate=reb,
                                     exit_mode="touch")
                    s = L.trade_summary(tr, hrs)
                    rows = [[sum(t["net"] for t in v)] for v in tr.values() if v]
                    ph = L.boot_sums(rows, lambda T: T[:, 0] / hrs) if rows else None
                    res.setdefault("taker_eval", {})["%s|%s|%s|%s|%s" % (c, lat, clip, fth, reb)] = dict(s, ci_ph=ph)
                    if s["n"]:
                        P("| %s | %.2f | %s | %s | %s | %s | %.0f%% | %d | %d | %s | %s | %s | %s |" % (
                            c, th, H, lat, clip, fth, reb * 100, s["n"], s["events"], f(s["per_ct"]), f(s["ci_per_ct"]),
                            f(s["per_hour"], 3), f(ph, 3)))
    P("\nMark-to-mid at H instead of crossing back (not realizable; shows how much the exit spread costs):\n")
    P("| Category | trades | net/ct (mid mark) | 90% CI |")
    P("|---|---|---|---|")
    for c, dd in by_cat(data).items():
        if not dd:
            continue
        th, H = chosen.get(c, chosen["pooled"])
        if H == "settle":
            continue
        tr = L.taker_sim(dd, th, H, lat="next", settle=settle, exit_mode="mid")
        s = L.trade_summary(tr, 1)
        if s["n"]:
            P("| %s | %d | %s | %s |" % (c, s["n"], f(s["per_ct"]), f(s["ci_per_ct"])))


def maker_grid(data, settle, P):
    P("\n### MAKER grid (FIT; pessimistic level-cleared fill model; exit by crossing back at H with fee, or settlement)\n")
    P("| Category | θ_M | behind | H | fills | events | net/ct | 90% CI | fills/h |")
    P("|---|---|---|---|---|---|---|---|---|")
    grid = {}
    for c, dd in by_cat(data).items():
        if not dd:
            continue
        hrs = sum(L.market_hours(dd).values())
        for th in MAKER_TH:
            for bh in (0, 1):
                for H in MAKER_H:
                    fl, _ = L.maker_sim(dd, th, H, behind=bh, model="P", settle=settle)
                    s = _fill_net(fl, hrs)
                    grid[(c, th, bh, H)] = s
                    if s["n"]:
                        P("| %s | %.2f | %d | %s | %d | %d | %s | %s | %.2f |" % (c, th, bh, H, s["n"], s["events"],
                                                                              f(s["per_ct"]), f(s["ci"]), s["fph"]))
    return grid


def _fill_net(fl, hrs):
    rows = []
    for v in fl.values():
        vv = [x for x in v if x["net_pc"] is not None]
        if vv:
            rows.append([sum(x["net_pc"] * x["c"] for x in vv), sum(x["c"] for x in vv), len(vv)])
    if not rows:
        return {"n": 0}
    T = np.asarray(rows)
    return {"n": int(T[:, 2].sum()), "events": len(rows), "per_ct": float(T[:, 0].sum() / T[:, 1].sum()),
            "ci": L.boot_sums(rows, lambda X: X[:, 0] / X[:, 1]), "fph": float(T[:, 2].sum() / hrs) if hrs else 0.0,
            "net_ph": float(T[:, 0].sum() / hrs) if hrs else 0.0,
            "ci_ph": L.boot_sums([[r[0]] for r in rows], lambda X: X[:, 0] / hrs) if hrs else None}


def maker_eval(data, settle, P, res, chosen):
    P("\n### MAKER with the external signal at frozen parameters: conditional-on-fill vs unconditional markout\n")
    P("Unconditional = the same price marked from the SIGNAL time as if filled then; conditional = marked from the actual fill. "
      "The gap is the adverse selection of being filled.\n")
    P("| Category | θ_M | behind | model | signals | fills | fill rate | uncond mk30 | cond mk30 | 90% CI | uncond mk300 | cond mk300 | 90% CI | net/ct at H | 90% CI | $/market-hour | 90% CI |")
    P("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for c, dd in by_cat(data).items():
        if not dd:
            continue
        th, bh0, H = chosen.get(c, chosen["pooled"])
        hrs = sum(L.market_hours(dd).values())
        for bh in (0, 1):
            for model in ("P", "O"):
                fl, sg = L.maker_sim(dd, th, H, behind=bh, model=model, settle=settle)
                ns = sum(len(v) for v in sg.values())
                nf = sum(len(v) for v in fl.values())

                def mk(g, key, field):
                    rows = []
                    for v in g.values():
                        vv = [x[field][key] for x in v if key in x[field]]
                        if vv:
                            rows.append([sum(vv), len(vv)])
                    if not rows:
                        return None, None
                    T = np.asarray(rows)
                    return float(T[:, 0].sum() / T[:, 1].sum()), L.boot_sums(rows, lambda X: X[:, 0] / X[:, 1])
                u30, _ = mk(sg, 30, "um")
                u300, _ = mk(sg, 300, "um")
                c30, c30ci = mk(fl, 30, "mk")
                c300, c300ci = mk(fl, 300, "mk")
                s = _fill_net(fl, hrs)
                res.setdefault("maker_eval", {})["%s|%d|%s" % (c, bh, model)] = {
                    "signals": ns, "fills": nf, "u30": u30, "c30": c30, "c30ci": c30ci, "u300": u300, "c300": c300,
                    "c300ci": c300ci, "net": s}
                P("| %s | %.2f | %d | %s | %d | %d | %.2f | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
                    c, th, bh, model, ns, nf, nf / ns if ns else 0, f(u30), f(c30), f(c30ci), f(u300), f(c300), f(c300ci),
                    f(s.get("per_ct")), f(s.get("ci")), f(s.get("net_ph"), 3), f(s.get("ci_ph"), 3)))


def reward_cost(data, settle, P, res):
    P("\n### Reward-led quoting cost: maker WITHOUT a signal (both sides, re-placed after fill/60 s timeout), markout per contract conditional on fill\n")
    P("| Category | behind | model | fills | events | fills/h | mk30 | 90% CI | mk300 | 90% CI | settlement | 90% CI |")
    P("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for c, dd in by_cat(data).items():
        if not dd:
            continue
        hrs = sum(L.market_hours(dd).values())
        for bh in (0, 1):
            for model in ("P", "O"):
                fl = L.maker_uncond(dd, behind=bh, model=model, settle=settle)
                a = L.fill_markout_summary(fl, 30, hrs)
                b = L.fill_markout_summary(fl, 300, hrs)
                st = L.fill_markout_summary(fl, "st", hrs)
                res.setdefault("reward_cost", {})["%s|%d|%s" % (c, bh, model)] = {"mk30": a, "mk300": b, "st": st}
                if a.get("n"):
                    P("| %s | %d | %s | %d | %d | %.2f | %s | %s | %s | %s | %s | %s |" % (
                        c, bh, model, a["n"], a["events"], a["fills_per_hour"], f(a["per_ct"]), f(a["ci"]),
                        f(b.get("per_ct")), f(b.get("ci")), f(st.get("per_ct")), f(st.get("ci"))))
                # by edge at post: does the external fair tell which fills are costly?
                if model == "P":
                    rows = collections.defaultdict(lambda: [0.0, 0.0, 0])
                    for v in fl.values():
                        for x in v:
                            e = x["edge_at_post"]
                            if e is None or 30 not in x["mk"]:
                                continue
                            k = "E<-1c" if e < -0.01 else "E>=+1c" if e >= 0.01 else "|E|<1c"
                            rows[k][0] += x["mk"][30] * x["c"]
                            rows[k][1] += x["c"]
                            rows[k][2] += 1
                    res.setdefault("reward_cost_by_edge", {})["%s|%d" % (c, bh)] = {
                        k: (v[0] / v[1] if v[1] else None, v[2]) for k, v in rows.items()}


def exit_tables(data, settle, P, res):
    P("\n### Edge disappeared: HOLD vs MAKER EXIT vs TAKER EXIT, per contract, relative to TAKER EXIT now\n")
    P("Long one side; r = external fair − mid of that side. maker = post at the touch ask for 60 s, then taker; "
      "hold_300 = taker exit 300 s later; hold_settle = settlement payout (no fee). Positive = better than crossing now.\n")
    for lat, reb in ((0, 0.0), (0, 0.7), (5, 0.0)):
        P("\nlatency %s s, rebate %d%%\n" % (lat, reb * 100))
        P("| Category | r bin | n | maker − taker | 90% CI | hold_300 − taker | 90% CI | hold_settle − taker | 90% CI |")
        P("|---|---|---|---|---|---|---|---|---|")
        for c, dd in by_cat(data).items():
            if not dd:
                continue
            g = L.exit_ev(dd, settle=settle, lat=lat, rebate=reb)
            tab = L.exit_table(g)
            res.setdefault("exit", {})["%s|%s|%s" % (c, lat, reb)] = tab
            for row in tab:
                m, h, s = row["maker"], row["hold_h"], row["hold_s"]
                if not m:
                    continue
                P("| %s | [%+.3f, %+.3f) | %d | %s | %s | %s | %s | %s | %s |" % (
                    c, row["lo"], row["hi"], m["n"], f(m["mean"]), f(m["ci"]), f(h and h["mean"]), f(h and h["ci"]),
                    f(s and s["mean"]), f(s and s["ci"])))


CUT = 1795910400.0      # 2026-11-29 00:00Z: fills before = FIT, at/after = TEST


def fills_table(which, P, res):
    U = json.load(open(os.path.join(L.S, "asel", "fills_unified.json")))
    sel = [r for r in U if r.get("fair_before") is not None and ((r["t"] < CUT) == (which == "fit"))]
    P("\n### Real maker fills with a logged external fair (%s: %s 2026-11-29 00:00Z)\n" % (
        which.upper(), "before" if which == "fit" else "at/after"))
    P("Edge = side external fair − fill px (`fair_before`). Outcome per contract. CI by market.\n")
    P("| Outcome | n | markets | slope | 90% CI | corr | mean outcome | mean outcome, edge ≥ 1c | n |")
    P("|---|---|---|---|---|---|---|---|---|")
    for oc in ("mk5", "mk30", "mk120", "mk300", "settled"):
        g = collections.defaultdict(list)
        for r in sel:
            y = r["settled_pnl"] / r["qty"] if oc == "settled" else r.get(oc)
            if y is None:
                continue
            g[r["slug"]].append((r["fair_before"], y))
        pts = L.flat(g.values())
        if len(pts) < 5:
            P("| %s | %d | %d | – | – | – | – | – | – |" % (oc, len(pts), len(g)))
            continue
        ci = L.boot_sums(L._ols_rows(g), L._slope_from)
        big = [y for x, y in pts if x >= 0.01]
        r0 = {"n": len(pts), "markets": len(g), "slope": L.ols(pts), "ci": ci, "corr": L.corr(pts)}
        res.setdefault("fills_" + which, {})[oc] = r0
        P("| %s | %d | %d | %s | %s | %s | %s | %s | %d |" % (oc, len(pts), len(g), f(r0["slope"], 3), f(ci, 3),
                                                             f(r0["corr"], 3), f(L.mean([y for _, y in pts])),
                                                             f(L.mean(big)), len(big)))
    cats = collections.Counter(r.get("sport") for r in sel)
    P("\nSports in this split: %s" % dict(cats))
