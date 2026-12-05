#!/usr/bin/env python3
"""Sports reward refresh, Tests R and TT of
reports/pmus_sports_reward_refresh_preregistration_20261205.md. MODELLING ONLY.

Labels: modelled reward is NOT credited reward (kappa-adjusted, never paid); markouts are not
P&L; everything is HYPOTHETICAL (1-share orders simulated on public tape).

    python3 -I reward_refresh.py OUT_DIR TOUCH_JSONL_GZ BOOKS_CSV SETTLE_FINAL_JSON TRADE_DUMP...

Runs scripts/l5_sports_eval/reward_at_size.py and queue_position_tape.py UNCHANGED (runpy) on the
merged tape, then:
  Test R   per family: one side q=1 k=0 BACK net $/h (kappa x model reward - mo60 loss) for the
           full tape and each half (one global split = median t0 of the primary cell), 90% CI
           from the script's own boot_net; settled-value net alongside; best cell per family
           (post-hoc) and break-even kappa from the script's J.
  Test TT  TT moneyline ('table tennis') vs TT props, all prices and favourites 0.80-0.98:
           settled and mo60 per fill (c/share), BACK primary / FRONT bound, halves at the cell's
           median placement time, market-clustered 90% CI.
"""
import collections
import datetime as dt
import gzip
import json
import os
import random
import runpy
import sys

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
EV = os.path.join(REPO, "reports/evidence")
OUT, TOUCH, BOOKS, SETTLE = sys.argv[1:5]
TRADES = sys.argv[5:]
os.makedirs(OUT, exist_ok=True)
TOL = -0.10


def union_bbo(path):
    """old evidence settlements, overridden by the final keyless refresh where it is EXPIRED."""
    m = {}
    for fn in ("queue_position_20261205/tape_markets_public_bbo.json",
               "sports_reward_at_size_20261205/tape_markets_public_bbo_extra.json",
               "rn1_maker_followups_20261205/settlement_refresh_2120Z.json"):
        for k, v in json.load(open(os.path.join(EV, fn)))["markets"].items():
            px = v.get("settlementPx")
            px = px.get("value") if isinstance(px, dict) else px
            if v.get("state") == "MARKET_STATE_EXPIRED" and px is not None:
                m[k] = {"state": v["state"], "settlementPx": px}
            else:
                m.setdefault(k, {"state": v.get("state"), "settlementPx": None})
    for k, v in json.load(open(SETTLE))["markets"].items():
        px = v.get("settlementPx")
        px = px.get("value") if isinstance(px, dict) else px
        if v.get("state") == "MARKET_STATE_EXPIRED" and px is not None:
            m[k] = {"state": v["state"], "settlementPx": px}
        else:
            m.setdefault(k, {"state": v.get("state"), "settlementPx": None})
    json.dump({"markets": m}, open(path, "w"))
    return m


bbo_path = os.path.join(OUT, "settle_union.json")
UNION = union_bbo(bbo_path)

# ------------------------------------------------------------------ Test R (reward_at_size, unchanged)
sys.argv = ["reward_at_size.py", os.path.join(OUT, "ras"), TOUCH, BOOKS, bbo_path,
            os.path.join(REPO, "analysis/l5/sports/reward_grouping_20261202/rows_116.csv"),
            os.path.join(EV, "sports_winwin_20261205/phase3/market_join.csv"),
            os.path.join(EV, "sports_winwin_20261205/phase3/catalogue_index.json")] + TRADES
_stdout = sys.stdout
sys.stdout = open(os.devnull, "w")
G = runpy.run_path(os.path.join(REPO, "scripts/l5_sports_eval/reward_at_size.py"), run_name="__main__")
sys.stdout = _stdout
rows, agg, boot_net, fam_reward, kap_for, KAP, CAL_FAMS, J = (G[k] for k in (
    "rows", "agg", "boot_net", "fam_reward", "kap_for", "KAP", "CAL_FAMS", "J"))
ELIG = [f for f in G["FAMS"] if not f.startswith("BTC15m") and not f.startswith("other")]


def kb_of(fm):
    # the expression reward_at_size.py itself uses for the family table
    return kap_for(fm) if fm in CAL_FAMS else KAP.get(("B", "pooled"))


prim = [r for r in rows if r[4] == 0 and r[5] == "BACK" and r[6] == 1 and r[1] in ELIG]
T_SPLIT = sorted(r[2] for r in prim)[len(prim) // 2]
rng = random.Random(17)


def settled_net(R, rew, kb, nb=1000):
    """kappa x reward + settled value per settled resting hour; market (or 10-min block) clusters."""
    M = agg(R)
    ms = [m for m in M.values() if m[4] > 0]
    if not ms:
        return None
    r_ = (kb[0] * rew) if (rew is not None and kb) else 0.0
    est = r_ + sum(m[3] for m in ms) / sum(m[4] for m in ms)
    bs = []
    for i in range(nb):
        smp = [ms[rng.randrange(len(ms))] for _ in ms]
        kk = kb[3][i % len(kb[3])] if kb else 0.0
        bs.append((kk * rew if rew is not None else 0.0) + sum(m[3] for m in smp) / sum(m[4] for m in smp))
    bs.sort()
    return est, bs[int(0.05 * nb)], bs[int(0.95 * nb)], len(ms)


def cell(fm, sub, q=1, k=0, qc="BACK"):
    R = [r for r in sub if r[1] == fm and r[4] == k and r[5] == qc and r[6] == q]
    if not R:
        return None
    rew, _ = fam_reward(fm, q, k)
    kb = kb_of(fm)
    bn = boot_net(agg(R), rew, kb)
    sn = settled_net(R, rew, kb)
    est, lo, hi, loss, llo, lhi, H = bn
    return dict(net=est, ci=[lo, hi], loss=loss, loss_ci=[llo, lhi], rest_h=H,
                reward_cal=(kb[0] * rew) if (rew is not None and kb) else 0.0, model_rew=rew,
                kappa=kb[0] if kb else None, markets=len({r[0] for r in R}),
                fills_h=sum(r[8] for r in R) / H if H else 0.0,
                settled=None if sn is None else dict(net=sn[0], ci=[sn[1], sn[2]], clusters=sn[3]))


PARAMS = {"model_rew": {fm: {k: fam_reward(fm, 1, k)[0] for k in (0, 1, 2)} for fm in ELIG},
          "kappa": {fm: (kb_of(fm)[:3] if kb_of(fm) else None) for fm in ELIG},
          "kappa_bs": {fm: (kb_of(fm)[3] if kb_of(fm) else None) for fm in ELIG},
          "med_ahead": {f"{a}|{b}": v for (a, b), v in G["MED_AHEAD"].items()}}
json.dump(PARAMS, open(os.path.join(OUT, "reward_params.json"), "w"))
OUTJ = {"t_split": T_SPLIT, "tape_end": G["T_END"], "settled_markets": sum(
    1 for v in UNION.values() if v["settlementPx"] is not None), "R": {}, "TT": {}}
H1 = [r for r in rows if r[2] < T_SPLIT]
H2 = [r for r in rows if r[2] >= T_SPLIT]
L = ["# Test R: reward-adjusted net $/h per family, one side, q=1 k=0 BACK (MODELLED reward x kappa; mo60 loss; "
     "markouts are not P&L)", "",
     f"tape end {dt.datetime.fromtimestamp(G['T_END'], dt.timezone.utc):%H:%M:%S}Z; half split "
     f"{dt.datetime.fromtimestamp(T_SPLIT, dt.timezone.utc):%H:%M:%S}Z; placement rows {len(rows)}; "
     f"settled markets in union {OUTJ['settled_markets']}", "",
     "| family | kappa | reward $/h (cal.) | full: net $/h [90% CI] (mkts) | H1 net | H2 net | "
     "settled-value net $/h [90% CI] (settled clusters) | verdict |", "|---|---|---|---|---|---|---|---|"]
for fm in ELIG:
    c = {h: cell(fm, sub) for h, sub in (("full", rows), ("H1", H1), ("H2", H2))}
    if c["full"] is None:
        continue
    blocked = any(c[h] is None or c[h]["markets"] < 8 for h in ("H1", "H2"))
    ok = all(c[h] is not None and c[h]["net"] > 0 and c[h]["ci"][0] > TOL for h in ("full", "H1", "H2"))
    verdict = "PASS" if ok and not blocked else ("BLOCKED" if blocked and not any(
        c[h] is not None and c[h]["net"] <= 0 and c[h]["markets"] >= 8 for h in ("full", "H1", "H2")) else "FAIL")
    OUTJ["R"][fm] = dict(c, verdict=verdict)

    def f(x):
        return "n/a" if x is None else f"{x['net']:+.3f} [{x['ci'][0]:+.3f}, {x['ci'][1]:+.3f}] ({x['markets']})"

    s = c["full"]["settled"]
    L.append(f"| {fm} | {c['full']['kappa']:.3f} | {c['full']['reward_cal']:.4f} | {f(c['full'])} | {f(c['H1'])} | "
             f"{f(c['H2'])} | {'n/a' if s is None else f'{s['net']:+.3f} [{s['ci'][0]:+.3f}, {s['ci'][1]:+.3f}] ({s['clusters']})'} | {verdict} |")
L += ["", "## Best cell per family (POST-HOC selection) and break-even kappa (reward_at_size.py tables)", "",
      "| family | best q, k, queue | net $/h [90% CI] | optimistic net | break-even kappa | central kappa |",
      "|---|---|---|---|---|---|"]
for fm in ELIG:
    E_ = {kk: v for kk, v in J["family"].items() if kk.startswith(fm + "|")}
    if not E_:
        continue
    bk, bv = max(E_.items(), key=lambda x: x[1]["net"])
    be = (J.get("break_even_kappa") or {}).get(fm)
    _, k, qc, q = bk.split("|")
    L.append(f"| {fm} | {q}, {k}, {qc} | {bv['net']:+.3f} [{bv['net_ci'][0]:+.3f}, {bv['net_ci'][1]:+.3f}] | "
             f"{bv['opt_net']:+.3f} | {'n/a' if not be else f'{be['kappa']:.2f}'} | "
             f"{'n/a' if bv['kappa'] is None else f'{bv['kappa']:.3f}'} |")
    OUTJ["R"].setdefault(fm, {})["best"] = dict(cell=bk, **{k_: bv[k_] for k_ in ("net", "net_ci", "opt_net", "kappa")},
                                                 break_even_kappa=be)
L += ["", "## Two-sided q=1 (reward_at_size.py J['two_sided'])", "",
      "| family | matched share (market life) | pair value c/pair | residual sh/h | settle SD $/h one -> two | two-sided net $/h |",
      "|---|---|---|---|---|---|"]
for fm in ELIG:
    v = J["two_sided"].get(f"{fm}|BACK|1")
    w = J["family"].get(f"{fm}|0|BACK|1")
    if not v or not w:
        continue
    pv = "n/a" if v["pair_value"] is None else f"{100 * v['pair_value']:+.2f}"
    L.append(f"| {fm} | {v['matched_frac_life']:.2f} | {pv} | {v['resid_h']:.2f} | {v['sd_one']:.2f} -> {v['sd_two']:.2f} | "
             f"{2 * w['net']:+.3f} [{2 * w['net_ci'][0]:+.3f}, {2 * w['net_ci'][1]:+.3f}] |")
    OUTJ["R"].setdefault(fm, {})["two_sided"] = dict(v, net=2 * w["net"], net_ci=[2 * x for x in w["net_ci"]])

# adverse selection per filled share and per-fill settled loss (for the "what must change" section)
L += ["", "## Per filled share, q=1 k=0 BACK (c/share; markouts are not P&L)", "",
      "| family | fills | mo60 loss c/share | settled value c/share (settled fills) | reward per fill c (cal.) |",
      "|---|---|---|---|---|"]
for fm in ELIG:
    R = [r for r in rows if r[1] == fm and r[4] == 0 and r[5] == "BACK" and r[6] == 1]
    fl = sum(r[8] for r in R)
    if fl <= 0:
        continue
    los = 100 * sum(r[9] for r in R) / fl
    Rs = [r for r in R if r[10] is not None]
    fs = sum(r[8] for r in Rs)
    sv = (100 * sum(r[10] for r in Rs) / fs) if fs > 0 else None
    c = OUTJ["R"].get(fm, {}).get("full")
    rpf = (100 * c["reward_cal"] / c["fills_h"]) if c and c["fills_h"] > 0 else None
    OUTJ["R"].setdefault(fm, {})["per_share"] = dict(fills=fl, mo60_loss_c=los, settled_c=sv, settled_fills=fs,
                                                      reward_per_fill_c=rpf)
    L.append(f"| {fm} | {fl:.0f} | {los:+.2f} | {'n/a' if sv is None else f'{sv:+.2f} ({fs:.0f})'} | "
             f"{'n/a' if rpf is None else f'{rpf:.4f}'} |")

# ------------------------------------------------------------------ Test TT (queue_position_tape, unchanged)
sys.argv = ["queue_position_tape.py", TOUCH, bbo_path,
            os.path.join(EV, "sports_winwin_20261205/phase3/catalogue_index.json"),
            os.path.join(OUT, "qp.md"), os.path.join(OUT, "qp.json")] + TRADES
sys.stdout = open(os.devnull, "w")
Q = runpy.run_path(os.path.join(REPO, "scripts/l5_sports_eval/queue_position_tape.py"), run_name="__main__")
sys.stdout = _stdout
qrows, QST = Q["rows"], Q["ST"]
stx = {s: {x[0]: x for x in Lx} for s, Lx in QST.items()}
for r in qrows:
    x = stx[r["slug"]][r["t0"]]
    r["ppx"] = x[1] if r["side"] == "YES" else 1 - x[2]
rng2 = random.Random(3)


def bootc(R, key):
    R = [x for x in R if x.get(key) is not None]
    if len(R) < 2:
        return None
    by = collections.defaultdict(list)
    for x in R:
        by[x["slug"]].append(x[key])
    ks = list(by)
    est = 100 * sum(x[key] for x in R) / len(R)
    bs = []
    for _ in range(1000):
        s = [by[ks[rng2.randrange(len(ks))]] for _ in ks]
        bs.append(100 * sum(sum(v) for v in s) / sum(len(v) for v in s))
    bs.sort()
    return [est, bs[50], bs[949], len(R), len(ks)]


def fm_(b):
    return "n/a" if b is None else f"{b[0]:+.2f} [{b[1]:+.2f}, {b[2]:+.2f}] n={b[3]} mk={b[4]}"


L += ["", "# Test TT: does the table-tennis pocket survive? (1-share touch orders; settled = public settlementPx - price; "
      "HYPOTHETICAL)", "",
      "| sub-family | band | queue | placements | fills | settled c/fill full [90% CI] | H1 settled | H2 settled | "
      "mo60 c/fill full | verdict |", "|---|---|---|---|---|---|---|---|---|---|"]
for sf in ("table tennis", "TT props", "tennis"):
    for band, lo_, hi_ in (("all", 0.0, 1.0), ("fav 0.80-0.98", 0.80, 0.98)):
        for qc in ("BACK", "FRONT"):
            P = [r for r in qrows if r["fam"] == sf and r["qc"] == qc and lo_ <= r["ppx"] <= hi_]
            if not P:
                continue
            med = sorted(r["t0"] for r in P)[len(P) // 2]
            F = [r for r in P if r["filled"]]
            Fh = {h: [r for r in F if (r["t0"] < med) == (h == "H1")] for h in ("H1", "H2")}
            st = {h: bootc(v, "settled") for h, v in (("full", F), ("H1", Fh["H1"]), ("H2", Fh["H2"]))}
            mo = bootc(F, "edge")
            enough = all(st[h] is not None and st[h][3] >= 30 and st[h][4] >= 10 for h in ("H1", "H2"))
            surv = (st["full"] is not None and st["full"][0] > 0 and st["full"][1] > 0 and
                    all(st[h] is not None and st[h][0] > 0 for h in ("H1", "H2")) and mo is not None and mo[0] >= 0)
            verdict = ("SURVIVES" if surv and enough else "BLOCKED" if not enough else "FAILS") \
                if sf != "tennis" else "(reference)"
            OUTJ["TT"][f"{sf}|{band}|{qc}"] = dict(placements=len(P), fills=len(F), settled=st, mo60=mo,
                                                    half_cut=med, verdict=verdict)
            L.append(f"| {sf} | {band} | {qc} | {len(P)} | {len(F)} | {fm_(st['full'])} | {fm_(st['H1'])} | "
                     f"{fm_(st['H2'])} | {fm_(mo)} | {verdict} |")
open(os.path.join(OUT, "reward_refresh_tables.md"), "w").write("\n".join(L) + "\n")
json.dump(OUTJ, open(os.path.join(OUT, "reward_refresh.json"), "w"), indent=1, default=str)
print("\n".join(L))
