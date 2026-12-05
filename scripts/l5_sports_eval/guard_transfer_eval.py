#!/usr/bin/env python3
"""Tables for the sports last-fill-guard transfer (5 Dec 2026). Research only, offline.

Inputs: sim_runs.pkl from guard_transfer.py (sequential controller replay + placebos) and the live bot
fills of 14-30 Nov (analysis/sports/one_sided_20261201: fills.json, settlements.json, markets.json).

Sections
  A  sequential controller replay (guard inside the R1 / RC / R1+KP controller), vs parent and vs the
     parent with random fill drops matched on contracts per half (placebo seeds from guard_transfer.py)
  B  BTC5m SUBSET replay (scripts/l5_btc5m_eval/residual_paths/replay.py) on the parents' fill streams
     and on the live fills: equal-volume and 10c price-bucket-matched random controls, SEEDS seeds
  C  marginal value per contract of extending fills: no prior same-side fill / at-or-above our last
     same-side fill / below it (FIFO pair matching, as residual_paths/marginal.py)
  D  event-driven whole floor (R1+KP+EV vs R1+KP)
"""
import collections
import json
import os
import pickle
import random
import statistics as stt
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "l5_btc5m_eval", "residual_paths"))
import replay as R  # noqa: E402

SEEDS = int(os.environ.get("SEEDS", "200"))
EPS = 1e-6
TOL = {"G0": 0.0, "G2": 0.02}
TENNIS = ("atp", "itfwo", "itfme", "daviscup", "wta", "utr", "atpdb", "wtadb", "ch")
ESPORTS = ("cs2", "dota2", "valorant", "lol")


def rule_for(tol):
    return lambda st, x: st["last"][st["side"]] is None or st["p"] >= st["last"][st["side"]] - tol - EPS


def settle_s(inv, s):
    c = inv["UP"][1] + inv["DOWN"][1]
    return inv["UP"][0] * s + inv["DOWN"][0] * (1 - s) - c


def split_ms(kept, s):
    """FIFO matched pair P&L and residual P&L (residual valued at the settlement price s)."""
    Q = {"UP": [], "DOWN": []}
    m = 0.0
    for side, q, p in kept:
        o = "DOWN" if side == "UP" else "UP"
        while q > 1e-9 and Q[o]:
            take = min(q, Q[o][0][0])
            m += take * (1 - p - Q[o][0][1])
            Q[o][0][0] -= take
            q -= take
            if Q[o][0][0] <= 1e-9:
                Q[o].pop(0)
        if q > 1e-9:
            Q[side].append([q, p])
    r = sum(q * ((s if sd == "UP" else 1 - s) - p) for sd in Q for q, p in Q[sd])
    return m, r


def to_replay(fills):
    """[(t, side YES/NO, px, q, anchor_place, anchor_fill)] -> replay.py fill dicts."""
    out = []
    up = dn = 0.0
    for f in fills:
        s = "UP" if f["side"] == "YES" else "DOWN"
        b = up - dn
        if s == "UP":
            up += f["q"]
        else:
            dn += f["q"]
        a = up - dn
        out.append(dict(t=f["t"], side=s, q=f["q"], p=f["px"], cmp=abs(a) < abs(b) - 1e-9,
                        ext=abs(a) > abs(b) + 1e-9, imb_before=b,
                        a_place=f.get("last_place"), a_fill=f.get("last_fill")))
    return out


def bucket(p):
    return min(int(p * 10), 9)


def subset_eval(W, S, G, tol, groups):
    """W: key -> replay fills; S: key -> settlement price; G: key -> group label list.
    Returns {group: dict(...)}; controls per window: equal-volume and price-matched."""
    rule = rule_for(tol)
    res = collections.defaultdict(lambda: dict(n=0, base=0.0, v=0.0, bm=0.0, br=0.0, vm=0.0, vr=0.0,
                                               bq=0.0, vq=0.0, drop=0.0, ev=[0.0] * SEEDS,
                                               pm=[0.0] * SEEDS, neg_b=0, neg_v=0))
    for key in sorted(W):
        fl = W[key]
        s = S[key]
        b_inv, b_k, _, cand = R.run(fl)
        R.DROPS.clear()
        inv, k, drop, _ = R.run(fl, rule=rule)
        need = collections.Counter()
        for x, q, kind in R.DROPS:
            if kind == "EXT":
                need[bucket(x["p"])] += q
        base, v = settle_s(b_inv, s), settle_s(inv, s)
        bm, br = split_ms(b_k, s)
        vm, vr = split_ms(k, s)
        rng = random.Random(hash(key) & 0xffff)
        ev, pm = [], []
        for _ in range(SEEDS):
            if drop > 1e-9:
                i2, _, _, _ = R.run(fl, forced_drop=R.random_drop(cand, drop, rng))
                ev.append(settle_s(i2, s) - base)
                fd = collections.Counter()
                for bk, q in need.items():
                    cb = [(i, qq) for i, qq in cand if bucket(fl[i]["p"]) == bk]
                    for i, qq in R.random_drop(cb, q, rng).items():
                        fd[i] += qq
                i3, _, _, _ = R.run(fl, forced_drop=dict(fd))
                pm.append(settle_s(i3, s) - base)
            else:
                ev.append(0.0)
                pm.append(0.0)
        for g in G[key]:
            o = res[g]
            o["n"] += 1
            o["base"] += base
            o["v"] += v
            o["bm"] += bm
            o["br"] += br
            o["vm"] += vm
            o["vr"] += vr
            o["bq"] += sum(q for _, q, _ in b_k)
            o["vq"] += sum(q for _, q, _ in k)
            o["drop"] += drop
            o["neg_b"] += base < -1e-9
            o["neg_v"] += v < -1e-9
            for j in range(SEEDS):
                o["ev"][j] += ev[j]
                o["pm"][j] += pm[j]
    out = {}
    for g, o in res.items():
        d = o["v"] - o["base"]
        out[g] = dict(n=o["n"], base=o["base"], guard=o["v"], delta=d,
                      matched=(o["bm"], o["vm"]), resid=(o["br"], o["vr"]),
                      contracts=(o["bq"], o["vq"]), ext_dropped=o["drop"],
                      neg_windows=(o["neg_b"], o["neg_v"]),
                      ev_mean=stt.mean(o["ev"]), ev_beats=sum(1 for z in o["ev"] if z < d - 1e-12) / SEEDS,
                      pm_mean=stt.mean(o["pm"]), pm_beats=sum(1 for z in o["pm"] if z < d - 1e-12) / SEEDS)
    return out


def fifo_values(fl, s):
    """marginal value of each fill (index -> $): matched part earns 1 - p - p_completer to the EARLIER
    (queued) fill; unmatched remainder earns settle - p (residual_paths/marginal.py convention)."""
    V = collections.defaultdict(float)
    Q = {"UP": [], "DOWN": []}
    for k, x in enumerate(fl):
        o = "DOWN" if x["side"] == "UP" else "UP"
        q = x["q"]
        while q > 1e-9 and Q[o]:
            j, rem = Q[o][0]
            take = min(q, rem)
            V[j] += take * (1 - fl[j]["p"] - x["p"])
            Q[o][0][1] -= take
            q -= take
            if Q[o][0][1] <= 1e-9:
                Q[o].pop(0)
        if q > 1e-9:
            Q[x["side"]].append([k, q])
    for sd in Q:
        for j, rem in Q[sd]:
            V[j] += rem * ((s if sd == "UP" else 1 - s) - fl[j]["p"])
    return V


def marginal(W, S, G, anchor):
    """per group: category -> [fills, contracts, $]; extending fills only (value sits on them)."""
    out = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0.0, 0.0]))
    for key, fl in W.items():
        V = fifo_values(fl, S[key])
        for k, x in enumerate(fl):
            a = x["a_place"] if anchor == "place" else x["a_fill"]
            if a is None:
                cat = "no prior same-side fill"
            elif x["p"] >= a - EPS:
                cat = "at or above last fill"
            else:
                cat = "below last fill"
            role = "EXT" if not x["cmp"] else "CMP"
            for g in G[key]:
                for c in ((role, cat), ("ALL", cat)):
                    r = out[g][c]
                    r[0] += 1
                    r[1] += x["q"]
                    r[2] += V.get(k, 0.0)
    return out


def fmt_subset(name, tab, order):
    L = ["| %s | n | parent $ | guard $ | delta $ | matched $ parent→guard | residual $ parent→guard | "
         "contracts parent→guard | equal-vol ctrl mean $ (rule beats) | price-matched ctrl mean $ (rule beats) |" % name,
         "|---|---|---|---|---|---|---|---|---|---|"]
    for g in order:
        if g not in tab:
            continue
        x = tab[g]
        L.append("| %s | %d | %+.2f | %+.2f | **%+.2f** | %+.2f → %+.2f | %+.2f → %+.2f | %.1f → %.1f | %+.2f (%.0f%%) | %+.2f (%.0f%%) |" % (
            g, x["n"], x["base"], x["guard"], x["delta"], x["matched"][0], x["matched"][1], x["resid"][0], x["resid"][1],
            x["contracts"][0], x["contracts"][1], x["ev_mean"], 100 * x["ev_beats"], x["pm_mean"], 100 * x["pm_beats"]))
    return "\n".join(L)


def fmt_marg(tab, groups, title):
    L = ["**%s**" % title, "",
         "| group | role | category | fills | contracts | value $ | c/contract |", "|---|---|---|---|---|---|---|"]
    for g in groups:
        if g not in tab:
            continue
        for role in ("EXT", "ALL"):
            for cat in ("no prior same-side fill", "at or above last fill", "below last fill"):
                r = tab[g].get((role, cat))
                if not r or r[0] == 0:
                    continue
                L.append("| %s | %s | %s | %d | %.1f | %+.2f | %+.2f |" % (g, role, cat, r[0], r[1], r[2],
                                                                          100 * r[2] / r[1] if r[1] else 0))
    return "\n".join(L)


def sport_group(league):
    if league in TENNIS:
        return "tennis"
    if league in ESPORTS:
        return "esports"
    if league.startswith("setka") or league in ("wtt", "tt"):
        return "table tennis"
    return league


def main():
    sim_pkl, osdir, settle_json, out = sys.argv[1:5]
    D = pickle.load(open(sim_pkl, "rb"))
    by, pby, plan, meta = D["by"], D["pby"], D["plan"], D["meta"]
    lines = []
    # ---------------------------------------------------------- A: sequential controller replay
    groups = collections.OrderedDict()
    slugs = sorted(meta)
    groups["ALL"] = slugs
    for h in ("H1", "H2"):
        groups[h] = [s for s in slugs if meta[s]["half"] == h]
    for s in slugs:
        groups.setdefault(sport_group(meta[s]["league"]), []).append(s)
    POL = ["R1", "R1+G0", "R1+G2", "RC", "RC+G0", "RC+G2", "R1+KP", "R1+KP+G0", "R1+KP+G2",
           "R1+KP+EV", "RC+KP", "RC+KP+EV"]
    PAR = {"R1+G0": "R1", "R1+G2": "R1", "RC+G0": "RC", "RC+G2": "RC", "R1+KP+G0": "R1+KP",
           "R1+KP+G2": "R1+KP", "R1+KP+EV": "R1+KP", "RC+KP+EV": "RC+KP"}
    elig = ("OBSERVED", "FAMILY_INFERRED", "PRIOR_INFERRED")
    seeds = D["seeds"]
    A = {}
    for g, ss in groups.items():
        A[g] = {}
        for p in POL:
            o = collections.Counter()
            for s in ss:
                r = by[p][s]
                a = r["acc"]
                o["contracts"] += r["contracts"]
                o["settled"] += r["pnl"]
                o["pair"] += r["pair"]
                o["resid"] += r["resid"]
                o["locks"] += r["survived"]
                o["guar"] += r["final_w"] if r["survived"] else 0
                o["far"] += a.get("floor_at_risk_steps", 0)
                o["gw"] += a.get("guard_withheld", 0) + a.get("guard_trimmed", 0)
                o["evc"] += a.get("ev_cancels", 0)
                if meta[s]["basis"] in elig:
                    o["ch"] += a.get("ch_live", 0.0)
                    o["touch_ch"] += a.get("touch_ch_live", 0.0)
                    o["Ecal"] += a.get("E_usd", 0.0) * meta[s]["cal"]
            row = dict(o)
            if p in PAR and any(plan.get((p, meta[s]["half"]), 0) > 0.005 for s in ss):
                vals = []
                for sd in range(seeds):
                    tot = 0.0
                    for s in ss:
                        pr = round(plan.get((p, meta[s]["half"]), 0.0), 3)
                        tot += by[PAR[p]][s]["pnl"] if pr <= 0.005 else pby[(PAR[p], pr, sd)][s]["pnl"]
                    vals.append(tot)
                row["pl_mean"] = stt.mean(vals)
                row["pl_beats"] = sum(1 for v in vals if v < o["settled"] - 1e-12) / seeds
            A[g][p] = row
    lines.append("## A. Sequential controller replay (REPLAY settled $; E_cal MODELED, calibrated)\n")
    lines.append("| group | policy | contracts | settled $ | pair / resid $ | delta vs parent $ | random-drop placebo mean $ (policy beats) | eligible live c-h | at-touch live c-h | E_cal $ | locks / guarantee $ | floor-at-risk steps | guard acts | EV cancels |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for g in groups:
        for p in POL:
            x = A[g][p]
            d = "" if p not in PAR else "%+.2f" % (x["settled"] - A[g][PAR[p]]["settled"])
            pl = "" if "pl_mean" not in x else "%+.2f (%.0f%%)" % (x["pl_mean"], 100 * x["pl_beats"])
            lines.append("| %s | %s | %.1f | %+.2f | %+.2f / %+.2f | %s | %s | %.1f | %.1f | %.3f | %d / %.2f | %d | %d | %d |" % (
                g, p, x.get("contracts", 0), x.get("settled", 0), x.get("pair", 0), x.get("resid", 0), d, pl,
                x.get("ch", 0), x.get("touch_ch", 0), x.get("Ecal", 0), x.get("locks", 0), x.get("guar", 0),
                x.get("far", 0), x.get("gw", 0), x.get("evc", 0)))
    # ---------------------------------------------------------- B/C on replay parents
    for par in ("R1", "RC", "R1+KP"):
        Wf, S, G = {}, {}, {}
        for s in slugs:
            fl = by[par][s].get("gfills") or []
            if not fl:
                continue
            Wf[s] = to_replay(fl)
            S[s] = meta[s]["settle"]
            G[s] = ["ALL", meta[s]["half"], sport_group(meta[s]["league"])]
            inv, _, _, _ = R.run(Wf[s])
            assert abs(settle_s(inv, S[s]) - by[par][s]["pnl"]) < 1e-6, (par, s)
        order = ["ALL", "H1", "H2"] + sorted({g[2] for g in G.values()})
        for gk in ("G0", "G2"):
            tab = subset_eval(Wf, S, G, TOL[gk], order)
            lines.append("\n## B. Subset replay on %s fills, guard %s (tol %.2f), %d seeds\n" % (par, gk, TOL[gk], SEEDS))
            lines.append(fmt_subset(par + "+" + gk, tab, order))
        for anc in ("place", "fill"):
            lines.append("\n## C. Marginal value on %s fills (anchor at %s time)\n" % (par, anc))
            lines.append(fmt_marg(marginal(Wf, S, G, anc), order, "%s, anchor at %s" % (par, anc)))
    # ---------------------------------------------------------- live fills
    fl = json.load(open(os.path.join(osdir, "fills.json")))
    mk = {m["slug"]: m for m in json.load(open(os.path.join(osdir, "markets.json")))}
    st = json.load(open(settle_json))
    by_slug = collections.defaultdict(list)
    for f in sorted(fl, key=lambda j: j["t"]):
        if f.get("action") == "SELL":
            continue
        by_slug[f["slug"]].append(f)
    Wl, Sl, Gl, unknown = {}, {}, {}, []
    inferred = 0
    for slug, L in by_slug.items():
        s = st.get(slug)
        m = mk.get(slug)
        if s is None and m and m["src"] == "venue" and m["heavy"]:
            r, rc, res = float(m["r"]), float(m["rc"]), float(m["res"])
            won = abs(res - (r - rc)) < 0.02
            lost = abs(res + rc) < 0.02
            if won != lost:
                s = 1.0 if (won == (m["heavy"] == "YES")) else 0.0
                inferred += 1
        rows, last = [], {"YES": None, "NO": None}
        from datetime import datetime
        for f in L:
            q, px = float(f["qty"]), float(f["px"])
            rows.append(dict(t=datetime.fromisoformat(f["t"]).timestamp(), side=f["side"], q=q, px=px,
                             last_fill=last[f["side"]], last_place=None))
            last[f["side"]] = px
        if s is None:
            unknown.append((slug, to_replay(rows)))
            continue
        Wl[slug] = to_replay(rows)
        Sl[slug] = s
        era = "A 14-17 Nov" if L[0]["t"] < "2026-11-17T23:30" else ("B 17-21 Nov" if L[0]["t"] < "2026-11-22T01:00" else "C 22-30 Nov")
        Gl[slug] = ["ALL", era, sport_group(slug.split("-")[1])]
    order = ["ALL", "A 14-17 Nov", "B 17-21 Nov", "C 22-30 Nov"] + sorted({g[2] for g in Gl.values()})
    lines.append("\n## E. Live bot fills 14-30 Nov (settled outcome known: %d markets, %d of them inferred from "
                 "venue realized; %d markets without a known outcome excluded)\n" % (len(Wl), inferred, len(unknown)))
    for gk in ("G0", "G2"):
        tab = subset_eval(Wl, Sl, Gl, TOL[gk], order)
        lines.append("\n### live, guard %s\n" % gk)
        lines.append(fmt_subset("live+" + gk, tab, order))
    lines.append("")
    lines.append(fmt_marg(marginal(Wl, Sl, Gl, "fill"), order, "live fills, anchor = our last fill on that side before this fill"))
    # unknown-outcome markets: bounds
    lo = hi = 0.0
    nchg = 0
    ctr = 0.0
    for slug, flu in unknown:
        b_inv, _, _, _ = R.run(flu)
        inv, _, drop, _ = R.run(flu, rule=rule_for(0.0))
        d1 = settle_s(inv, 1.0) - settle_s(b_inv, 1.0)
        d0 = settle_s(inv, 0.0) - settle_s(b_inv, 0.0)
        if drop > 1e-9 or abs(d1) > 1e-9 or abs(d0) > 1e-9:
            nchg += 1
            ctr += sum(x["q"] for x in flu) - (inv["UP"][0] + inv["DOWN"][0])
        lo += min(d0, d1)
        hi += max(d0, d1)
    lines.append("\nUnknown-outcome live markets: %d; the G0 guard changes %d of them (%.1f contracts removed); "
                 "its delta there is bounded in [%+.2f, %+.2f] $ over the two outcomes per market.\n" % (
                     len(unknown), nchg, ctr, lo, hi))
    open(out, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
