"""BTC5m replay/live parity (OFFLINE). See PREREGISTRATION.md.

usage (repo root): python3 analysis/l5/btc5m_replay_parity/parity.py ROWS.jsonl REC_DIR REPULL.jsonl
ROWS = exp40 analyzer rows (e0f8d6b1); REC_DIR = original recorder dumps rec_*.json (tape A);
REPULL = fresh read-only recorder re-pull, btc-updown-5m subset, one {"tag","ts","p"} per line (tape B = A+B).
Writes aggregates only to result.json. Replays are REPLAY; settlement arithmetic on venue fills is the outcome.
"""
from __future__ import annotations
import bisect, calendar, glob, json, random, statistics as st, sys, time
from collections import defaultdict

sys.path[:0] = ["analysis/l5/btc5m_exec_attribution"]
import types  # noqa: E402
sys.modules.setdefault("repro", types.ModuleType("repro"))  # attrib only needs repro for its own sim
import attrib as A  # noqa: E402  (Tape, fill_bounds, ws_of, cboot)

OUT = "analysis/l5/btc5m_replay_parity/result.json"
W, EPS, ACK, CXL = 300.0, 1e-9, 0.45, 0.13
RULES = ("STRICT_PRINT", "TOUCH_PRINT", "OPT_PRINT", "PRINT_ONLY_TOUCH")
_fb = A.fill_bounds


def fill_bounds(tape, m, t0, t1, side, c):
    """attrib rules + PRINT_ONLY_TOUCH (POST-HOC, disclosed): any print (direction ignored; it is inferred)
    at side-equivalent price <= c in [t0, t1]; the receipt-time, 40-capped ladder is not used."""
    d = _fb(tape, m, t0, t1, side, c)
    d["PRINT_ONLY_TOUCH"] = any((p if side == "UP" else round(1 - p, 4)) <= c + EPS for _, p, _, _ in tape.prints_between(m, t0, t1))
    return d


A.fill_bounds = fill_bounds


def ep(s):
    return calendar.timegm(time.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")) + (float("0" + s[19:26]) if s[19] == "." else 0)


def load_emissions(rec_d, repull=None):
    em = {"L": {}, "T": {}}
    for f in sorted(glob.glob(rec_d + "/rec_*.json")):
        for e in json.load(open(f))["deploy"]:
            m = e["message"]
            for tag, k in (("PMUS_LADDER_ROWS ", "L"), ("PMUS_TRADE_ROWS ", "T")):
                if m.startswith(tag):
                    try:
                        p = json.loads(m[len(tag):])
                    except ValueError:
                        continue
                    em[k][p["t"]] = {kk: v for kk, v in p["markets"].items() if "btc-updown-5m" in kk}
    if repull:
        for l in open(repull):
            x = json.loads(l)
            k = "L" if x["tag"] == "PMUS_LADDER_ROWS" else "T"
            em[k][x["p"]["t"]] = x["p"]["markets"]
    return em


class Tape(A.Tape):
    def __init__(self, em, venue_time=False):  # same normalisation as attrib.Tape, fed from emissions
        lad, tr = defaultdict(list), defaultdict(list)
        for k, store in (("L", lad), ("T", tr)):
            for p in em[k].values():
                for mk, v in p.items():
                    store[mk] += v
        self.L, self.T = {}, {}
        for k, v in lad.items():
            rows = {}
            for x in v:
                if x.get("bid") is None or x.get("ask") is None:
                    continue
                rows[x["t"]] = (x["t"], float(x["bid"]), float(x["ask"]),
                                sum(float(q) for _, q in (x.get("bids") or [])[:4]),
                                sum(float(q) for _, q in (x.get("asks") or [])[:4]))
            s = sorted(rows.values())
            self.L[k] = (s, [r[0] for r in s])
        for k, v in tr.items():
            seen = {}
            for x in v:
                if venue_time and not x.get("trade_time"):
                    continue
                t_ = ep(x["trade_time"][:26] + "Z") if venue_time else x["t"]   # venue time vs OUR receipt time
                seen[(x.get("trade_time"), x["px"], x["qty"], x.get("dir"))] = (t_, float(x["px"]), float(x["qty"]), x.get("dir"))
            s = sorted(seen.values())
            self.T[k] = (s, [r[0] for r in s])


def missingness(em, wins):
    res = {}
    for k, cap in (("L", 40), ("T", 200)):
        ts = sorted(ep(t) for t in em[k])
        g = [b - a for a, b in zip(ts, ts[1:])]
        med = sorted(g)[len(g) // 2]
        res[k] = {"emissions": len(ts), "median_interval_s": round(med, 2),
                  "missing_emissions_in_campaigns": sum(max(0, round(x / med) - 1) for x in g if 1.5 * med < x < 600)}
    per = []
    for m in wins:
        w0 = A.ws_of(m); w1 = w0 + W
        row = {"window": m[-6:-1]}
        for k, cap in (("L", 40), ("T", 200)):
            E_ = sorted((ep(t), p.get(m, [])) for t, p in em[k].items() if w0 - 6 <= ep(t) <= w1 + 6)
            covered, prev, capped, rows_ = 0.0, w0 - 6, 0, set()
            gaps_missing = 0
            for te, v in E_:
                if te - prev > 7.5:
                    gaps_missing += round((te - prev) / 5.13) - 1
                if len(v) >= cap:
                    capped += 1
                    start = max(prev, min(x["t"] for x in v))
                else:
                    start = prev if te - prev <= 7.5 else te - 5.13   # a missing emission loses its whole interval
                lo, hi = max(start, w0), min(te, w1)
                covered += max(0.0, hi - lo)
                prev = te
                rows_ |= {x["t"] if k == "L" else (x.get("trade_time"), x["px"], x["qty"], x.get("dir")) for x in v
                          if w0 <= x["t"] < w1}
            covered += max(0.0, w1 - max(prev, w0)) if prev < w1 else 0
            nm = "ladder" if k == "L" else "trades"
            row.update({f"{nm}_emissions": len(E_), f"{nm}_missing_emissions": gaps_missing,
                        f"{nm}_capped_emissions": capped, f"{nm}_rows": len(rows_),
                        f"{nm}_uncovered_s": round(max(0.0, W - covered), 1),
                        f"{nm}_max_rows_one_emission": max((len(v) for _, v in E_), default=0)})
        per.append(row)
    res["per_window"] = per
    return res


def burst_hist(em):
    """Rows per market per emission (all btc5m markets), to size a cap."""
    xs = sorted(len(v) for p in em["T"].values() for v in p.values())
    q = lambda f: xs[min(len(xs) - 1, int(f * len(xs)))]
    lx = sorted(len(v) for p in em["L"].values() for v in p.values())
    ql = lambda f: lx[min(len(lx) - 1, int(f * len(lx)))]
    return {"trade_rows_per_market_emission": {"n": len(xs), "p50": q(.5), "p90": q(.9), "p99": q(.99), "max": xs[-1],
                                               "at_cap_200": sum(1 for x in xs if x >= 200)},
            "ladder_rows_per_market_emission": {"n": len(lx), "p50": ql(.5), "p90": ql(.9), "max": lx[-1],
                                                "at_cap_40": sum(1 for x in lx if x >= 40)}}


def outcomes(rows):
    o = {}
    for r in rows:
        v = r.get("value_at_settlement_per_share")
        if v is not None:
            won = round(v + r["price"])
            o.setdefault(r["market"], won if r["side"] == "UP" else 1 - won)
    return o


def wpnl(fills, oup_m):
    return sum(q * ((oup_m if s == "UP" else 1 - oup_m) - px) - fee for s, px, q, fee in fills)


# ------------------------------------------------------------- L1/L2: live orders through the fill rule
def l1_l2(tape, rows, oup, wins, lat=0.0):
    live = [r for r in rows if r["role"] in ("OPENING", "COMPLETION") and not r.get("rejected") and r.get("lifetime_s") is not None]
    conf = {k: [0, 0, 0, 0] for k in RULES}
    tdiff = {k: [] for k in RULES}
    per_rule_fills = {k: defaultdict(list) for k in RULES}
    for r in live:
        ws = A.ws_of(r["market"]); t0 = ws + r["t_in_window_at_create_s"] + lat
        y = (r.get("filled_qty") or 0) > 0
        t1 = ws + r["t_in_window_at_create_s"] + (r["fill"]["time_to_fill_s"] + 0.5 if y else r["lifetime_s"])
        for k in RULES:
            b = A.fill_bounds(tape, r["market"], t0, max(t0, t1), r["side"], r["price"])[k]
            conf[k][(0 if y else 1) if b else (2 if y else 3)] += 1
            if b:
                per_rule_fills[k][r["market"]].append((r["side"], r["price"], r["qty"], 0.0))
                if y:  # first predicted time
                    lo, hi = t0, t1
                    for _ in range(12):
                        mid = (lo + hi) / 2
                        if A.fill_bounds(tape, r["market"], t0, mid, r["side"], r["price"])[k]:
                            hi = mid
                        else:
                            lo = mid
                    tdiff[k].append(hi - (ws + r["fill"]["t_in_window_s"]))
    l1 = {}
    for k, (tp, fp, fn, tn) in conf.items():
        l1[k] = {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "recall": round(tp / (tp + fn), 3),
                 "false_fill_rate": round(fp / (fp + tn), 3) if fp + tn else None,
                 "fill_time_minus_live_s_median": round(st.median(tdiff[k]), 2) if tdiff[k] else None,
                 "PASS": tp / (tp + fn) >= 0.90 and (fp / (fp + tn) if fp + tn else 0) <= 0.10}
    live_f = defaultdict(list)
    for r in rows:
        if (r.get("filled_qty") or 0) > 0:
            live_f[r["market"]].append((r["side"], r["price"], r["filled_qty"], r.get("fee") or 0.0))
    l2 = {}
    for k in RULES:
        d = [(m, wpnl(per_rule_fills[k][m], oup[m]) - wpnl(live_f[m], oup[m])) for m in wins]
        tot = sum(x for _, x in d)
        within = sum(1 for _, x in d if abs(x) <= 0.002 + 1e-12)
        l2[k] = {"replay_sum": round(sum(wpnl(per_rule_fills[k][m], oup[m]) for m in wins), 4),
                 "live_sum": round(sum(wpnl(live_f[m], oup[m]) for m in wins), 4),
                 "diff_sum": round(tot, 4), "windows_within_0.002": within,
                 "PASS": abs(tot) <= 0.010 and within >= 32}
    return l1, l2, live_f


# ------------------------------------------------------------- L3: LIVE_SIM_APPROX re-implementation with switches
def grid_of(tape, m, step=2.0, times=None):
    ws = A.ws_of(m); g = []
    ts = times if times is not None else [i * step for i in range(int(W / step))]
    for t in ts:
        v = tape.asof(m, ws + t, "UP")
        if v is not None and v[3] < 5:
            g.append({"t": t, "bid": v[0], "ask": v[1]})
    return g


def side_q(r, x):
    return (r["bid"], r["ask"]) if x == "UP" else (round(1 - r["ask"], 4), round(1 - r["bid"], 4))


def live_sim(tape, m, out_up, rule, ack, cxl, g, two_sided=True, open_override=None):
    """repro LIVE_SIM_APPROX: post at bid (both sides if two_sided) while t<=270 until an opening fills,
    then complete at min(0.96-avg, ask-0.01). Fills by print rule on [dec+ack, next+cxl].
    open_override=(side, px, t_fill) anchors the opening on the live fill (completion-opt style)."""
    ws = A.ws_of(m); inv = []; opened = None; done = False; first = None
    if open_override:
        s0, p0, tf = open_override
        inv.append((s0, p0)); opened = s0; first = (s0, p0, tf, 1)
        g = [r for r in g if r["t"] >= tf]
    for i in range(len(g) - 1):
        r, r2 = g[i], g[i + 1]
        if done or r["t"] > 295:
            break
        posts = []
        if opened is None and r["t"] <= 270:
            sides = ("UP", "DOWN") if two_sided else ((("UP" if (r["bid"] + r["ask"]) / 2 <= 0.5 else "DOWN"),))
            posts = [(x, side_q(r, x)[0]) for x in sides]
        elif opened is not None:
            y = "DOWN" if opened == "UP" else "UP"
            avg = st.mean(p for s, p in inv if s == opened)
            c = round(min(0.96 - avg, side_q(r, y)[1] - 0.01), 2)
            if c > 0:
                posts = [(y, c)]
        got = []
        for x, c in posts:
            arr = ws + r["t"] + ack
            v = tape.asof(m, arr, x)
            if v is not None and v[1] <= c + EPS:
                continue
            if A.fill_bounds(tape, m, arr, ws + r2["t"] + cxl, x, c)[rule]:
                got.append((x, c))
        for x, c in got:
            inv.append((x, c))
        if opened is None and got:
            first = (got[0][0], got[0][1], r["t"], len(got))
            if len(got) == 2:
                done = True
            else:
                opened = got[0][0]
        elif opened is not None and got:
            done = True
    pnl = sum(((out_up if s == "UP" else 1 - out_up) - p) for s, p in inv)
    return pnl, first, len(inv)


def l3(tape, rows, oup, wins, live_f):
    live_open = {}
    for m in wins:
        f = sorted([r for r in rows if r["market"] == m and (r.get("filled_qty") or 0) > 0], key=lambda r: r["fill"]["t_in_window_s"])
        live_open[m] = (f[0]["side"], f[0]["price"], f[0]["fill"]["t_in_window_s"], f[0]["filled_qty"])
    live_ps = {m: wpnl(live_f[m], oup[m]) / live_open[m][3] for m in wins}
    live_mean = st.mean(live_ps.values())
    out = {"live_per_share_mean": round(live_mean, 4)}
    # live step times per window (decision cadence actually used): order create times
    steps = defaultdict(list)
    for r in rows:
        if r["role"] in ("OPENING", "COMPLETION"):
            steps[r["market"]].append(r["t_in_window_at_create_s"])
    cfgs = {
        "attrib_repro_zero_latency": dict(ack=0, cxl=0, two=True),
        "measured_latency": dict(ack=ACK, cxl=CXL, two=True),
        "measured_latency_one_sided": dict(ack=ACK, cxl=CXL, two=False),
        "anchored_on_live_opening_measured_latency": dict(ack=ACK, cxl=CXL, two=True, anchor=True),
        "anchored_on_live_opening_zero_latency": dict(ack=0, cxl=0, two=True, anchor=True),
    }
    for rule in ("STRICT_PRINT", "TOUCH_PRINT", "PRINT_ONLY_TOUCH"):
        R_ = {}
        for nm, c in cfgs.items():
            per, match, dbl, nfills = [], 0, 0, 0
            for m in wins:
                g = grid_of(tape, m)
                ov = (live_open[m][0], live_open[m][1], live_open[m][2]) if c.get("anchor") else None
                pnl, first, n = live_sim(tape, m, oup[m], rule, c["ack"], c["cxl"], g, c["two"], ov)
                per.append((m, pnl - live_ps[m]))
                nfills += n
                if first:
                    dbl += first[3] == 2
                    s, p, t, _ = first
                    lo = live_open[m]
                    match += s == lo[0] and abs(p - lo[1]) <= 0.0101 and abs(t - lo[2]) <= 5
                per[-1] = (m, pnl, pnl - live_ps[m])
            mean = st.mean(x for _, x, _ in per)
            R_[nm] = {"per_share_mean": round(mean, 4), "ci95": A.cboot([(m, x) for m, x, _ in per])["ci95"],
                      "minus_live": round(mean - live_mean, 4),
                      "paired_diff_ci95": A.cboot([(m, d) for m, _, d in per])["ci95"],
                      "opening_matches_live": match, "double_sided_openings": dbl, "fills_per_window": round(nfills / len(wins), 2),
                      "PASS": abs(mean - live_mean) <= 0.010 and match >= 30}
        out[rule] = R_
    return out


def audit(rows, oup, wins):
    F = [r for r in rows if (r.get("filled_qty") or 0) > 0]
    v = lambda r: (oup[r["market"]] if r["side"] == "UP" else 1 - oup[r["market"]]) - r["price"] - (r.get("fee") or 0) / r["filled_qty"]
    per_fill = st.mean(v(r) for r in F)
    tot_usd = sum(v(r) * r["filled_qty"] for r in F)
    shares = sum(r["filled_qty"] for r in F)
    byw = defaultdict(list)
    for r in F:
        byw[r["market"]].append(r)
    q0 = {m: sorted(x, key=lambda r: r["fill"]["t_in_window_s"])[0]["filled_qty"] for m, x in byw.items()}
    wps = {m: sum(v(r) * r["filled_qty"] for r in x) / q0[m] for m, x in byw.items()}
    nf = {m: len(x) for m, x in byw.items()}
    # identity: window per-share-equiv = sum over the window's fills of value-px (x qty/q0); per-fill mean divides by 67, window mean by 36
    sum_fill_vals = sum(v(r) for r in F)
    return {
        "n_fills": len(F), "n_windows": len(byw), "shares": round(shares, 4), "total_usd": round(tot_usd, 4),
        "A_per_fill_mean_value_minus_px": round(per_fill, 4),
        "B_share_weighted_value_minus_px": round(tot_usd / shares, 4),
        "C_window_mean_of_pnl_over_first_qty": round(st.mean(wps.values()), 4),
        "C_unit_qty_version_sum_fill_values_over_36": round(sum_fill_vals / len(byw), 4),
        "identity": "C ~= A * (67/36) when qty is constant within a window: the per-share-equivalent is a per-WINDOW sum of "
                    "1.86 fills' value-px, not a per-fill mean",
        "A_times_fills_per_window": round(per_fill * len(F) / len(byw), 4),
        "qty_within_window_constant": sum(1 for x in byw.values() if len({r['filled_qty'] for r in x}) == 1),
        "fees_total": round(sum(r.get("fee") or 0 for r in F), 6),
        "rounding_px_grid_offgrid": sum(1 for r in F if abs(r["price"] * 100 - round(r["price"] * 100)) > 1e-6),
        "fills_per_window_hist": {k: sum(1 for x in nf.values() if x == k) for k in sorted(set(nf.values()))},
    }


def lifecycle(rows, lane_glob=None):
    live = [r for r in rows if r["role"] in ("OPENING", "COMPLETION")]
    c = defaultdict(int)
    neg = []
    for r in live:
        st_ = r.get("state")
        partial = 0 < (r.get("filled_qty") or 0) < r["qty"] - 1e-9
        c[f"{r['role']}|{st_}|{'partial' if partial else ('full' if (r.get('filled_qty') or 0) > 0 else 'none')}"] += 1
        if (r.get("filled_qty") or 0) > 0:
            if r.get("fill") is None:
                neg.append(("fill_without_fill_record", r["order_ref"]))
            elif r["fill"]["time_to_fill_s"] < 0:
                neg.append(("negative_ttf", r["order_ref"]))
            if r["state"] != "ORDER_STATE_FILLED":
                neg.append(("filled_qty_but_state", r["order_ref"]))
        if r.get("rejected") and (r.get("filled_qty") or 0) > 0:
            neg.append(("rejected_with_fill", r["order_ref"]))
        if not r.get("venue_order_id"):
            neg.append(("no_venue_id", r["order_ref"]))
    lat = [r["step_log_minus_create_s"] for r in live if r.get("step_log_minus_create_s") is not None]
    ttf = [r["fill"]["time_to_fill_s"] for r in live if r.get("fill")]
    life = [r["lifetime_s"] for r in live if r.get("state") == "ORDER_STATE_CANCELED" and r.get("lifetime_s") is not None]
    rej_life = [r["lifetime_s"] for r in live if r.get("rejected") and r.get("lifetime_s") is not None]
    return {"orders": len(live), "by_role_state_fill": dict(c), "anomalies": neg,
            "decision_to_venue_create_s": {"median": round(st.median(lat), 3), "max": round(max(lat), 3)},
            "time_to_fill_s": {"median": round(st.median(ttf), 2), "p90": round(sorted(ttf)[int(.9 * len(ttf))], 2), "max": round(max(ttf), 2)},
            "cancel_lifetime_s": {"median": round(st.median(life), 2), "max": round(max(life), 2)} if life else None,
            "reject_lifetime_s_median": round(st.median(rej_life), 3) if rej_life else None,
}


def own_print_check(tape, rows):
    """Is each venue fill visible as a print (side-equivalent px == our px, qty == our qty) within +-5 s?"""
    d = []
    for r in rows:
        if not r.get("fill"):
            continue
        ws = A.ws_of(r["market"]); tf = ws + r["fill"]["t_in_window_s"]
        o = [t for t, p, q, _ in tape.prints_between(r["market"], tf - 5, tf + 5)
             if abs((p if r["side"] == "UP" else 1 - p) - r["price"]) < 1e-6 and abs(q - r["filled_qty"]) < 1e-6]
        if o:
            d.append(min(o, key=lambda t: abs(t - tf)) - tf)
    d.sort()
    return {"own_fill_print_found": len(d), "of": sum(1 for r in rows if r.get("fill")),
            "print_time_minus_venue_fill_s_p10_p50_p90": [round(d[int(f * len(d))], 3) for f in (.1, .5, .9)] if d else None}


def main(rows_p, rec_d, repull):
    rows = [json.loads(l) for l in open(rows_p)]
    oup = outcomes(rows)
    wins = sorted({r["market"] for r in rows if (r.get("filled_qty") or 0) > 0})
    emA = load_emissions(rec_d)
    emB = load_emissions(rec_d, repull)
    out = {"labels": "OFFLINE aggregates. Replays are REPLAY. Settlement arithmetic on venue-confirmed fills. Rewards $0. "
                     "Queue results are evidence of adverse fills, not proof that queue position is causal.",
           "windows": len(wins)}
    out["missingness"] = {"A_original": missingness(emA, wins), "B_repaired": missingness(emB, wins),
                          "burst_sizes_B": burst_hist(emB)}
    out["lifecycle"] = lifecycle(rows)
    out["audit_minus0p006_vs_minus0p011"] = audit(rows, oup, wins)
    for nm, em, vt in (("A_original", emA, False), ("B_repaired", emB, False), ("B_repaired_VENUE_TIME", emB, True)):
        tape = Tape(em, vt)
        l1, l2, live_f = l1_l2(tape, rows, oup, wins)
        out[f"L1_order_fill_rule_{nm}"] = l1
        out[f"own_fill_prints_{nm}"] = own_print_check(tape, rows)
        out[f"L1_order_fill_rule_{nm}_plus_ack_{ACK}s"] = l1_l2(tape, rows, oup, wins, lat=ACK)[0]
        out[f"L2_live_orders_replay_{nm}"] = l2
        out[f"L3_controller_{nm}"] = l3(tape, rows, oup, wins, live_f)
        print(nm, "done", flush=True)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1, default=str)
    print("ok")


if __name__ == "__main__":
    main(*sys.argv[1:4])
