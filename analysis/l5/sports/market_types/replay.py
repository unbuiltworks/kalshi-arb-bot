"""THEORETICAL validation replay for matched spread / total (and team-total
/ prop) markets on two-venue frames from the read-only market sampler
(mkt_sampler.py: one US market and its STRICTLY resolved international
token, which already is the US long side -- no alignment is inferred).

Correctness rules of this replay (29 Nov, after review):
  * RECORDING GAPS NEVER FILL. Every run uses the harness gap guard
    (max_gap_s = GAP_S): a market's resting bids are cancelled at any hole
    longer than GAP_S and its fair / pause histories restart.
  * PER-EVENT CAP MODELLED as production runs it (PMUS_RN1_EVENT_MULTI=0):
    at any time at most ONE market of a game is in the replay, so the
    harness's per-market spend / unpaired caps ARE the per-event caps. Per
    30-minute recorder slice the market kept for a game is the one already
    held from the previous slice if still recorded, else the one nearest
    50/50 at the slice's first frame (the controller's selection order).
    "by type" runs keep one market per game AND type (spread run, total
    run); the "combined" run keeps one market per game across types.
  * 3c INTERNATIONAL WIDTH RULE applied (a wider book gives no fair).
  * Same production policy / pauses / latency as the 29 Nov throughput
    study; fill models touch, through and queue (queue needs the recorded
    levels and traded volume, which this sampler keeps). Maker fee 0,
    rewards NOT modelled.
  * P&L is reported only for markets the venue has SETTLED. Unsettled
    markets are run with a placeholder outcome and reported separately as
    MARKED at the last international mid (not a settlement).
Nothing here is realized.

usage (repo root):
  python3 analysis/l5/sports/market_types/replay.py <rec_dir> [meta.json] [--json out.json]
"""
import glob, json, math, sys
from collections import defaultdict
from decimal import Decimal as D
sys.path.insert(0, '.')
sys.path.insert(0, 'analysis/l5/sports/throughput')
import common as C                                    # noqa: E402
from src import pmus_directional_backtest as B        # noqa: E402

MAX_INTL = 0.03          # PMUS_RN1_MKT_MAX_INTL_SPREAD default
GAP_S = 30.0             # sampler cadence is 4 s; > 30 s unobserved = a hole
FILLS = ("touch", "through", "queue")
N_MIN = 30               # settled markets WITH fills needed for a verdict
SLATES_MIN = 2           # ... from at least this many slates (UTC dates)
LOC = ["loc_cross", "loc_inside", "loc_at", "loc_behind_le1c",
       "loc_behind_le2c", "loc_behind_le3c", "loc_behind_gt3c"]


def ev_of(slug):
    p = slug.split("-")
    for i in range(1, len(p) - 2):
        if len(p[i]) == 4 and p[i].isdigit() and p[i + 1].isdigit():
            return "-".join(p[1:i + 3])
    return slug


def load(rec_dir):
    """frames[slug] = [frame...] (each tagged with its slice index),
    kind[slug] = (kind, period, start)."""
    fr, kind = defaultdict(list), {}
    for si, p in enumerate(sorted(glob.glob(rec_dir + "/mkts_*.jsonl"))):
        for line in open(p):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if "games" in r:
                for g in r["games"]:
                    kind[g["us"]] = (g["kind"], g["period"], g.get("start"))
                continue
            if r.get("ub") is None or r.get("ua") is None or "slug" not in r:
                continue
            f = {"t": float(r.get("tu") or r.get("ti")),
                 "yes_bid": D(str(r["ub"])), "yes_ask": D(str(r["ua"])),
                 "bid_q": r.get("ubq"), "ask_q": r.get("uaq"),
                 "state": r.get("us"),
                 "ib": None if r.get("ib") is None else D(str(r["ib"])),
                 "ia": None if r.get("ia") is None else D(str(r["ia"])),
                 "ibq": r.get("ibq"), "iaq": r.get("iaq"),
                 "ti": r.get("ti"), "slice": si}
            if r.get("ub3") is not None:
                f["bl"] = r["ub3"]
            if r.get("ua3") is not None:
                f["al"] = r["ua3"]
            if r.get("ush") is not None:
                f["vol"] = float(r["ush"])
            fr[r["slug"]].append(f)
    for s in fr:
        fr[s].sort(key=lambda f: f["t"])
    return dict(fr), kind


def fam(slug, kind):
    k = kind.get(slug) or ("moneyline", "fg", None)
    return (slug.split("-")[1], k[0] if k[1] == "fg" else k[0] + " " + k[1])


def one_per_event(fr, kind, by_type):
    """The per-event rule: frames of at most one market per game (and
    type, when by_type) per recorder slice."""
    groups = defaultdict(lambda: defaultdict(list))   # key -> slice -> slugs
    for slug, fs in fr.items():
        key = (ev_of(slug),) + ((fam(slug, kind)[1],) if by_type else ())
        for si in sorted({f["slice"] for f in fs}):
            groups[key][si].append(slug)
    keep = defaultdict(set)                           # slug -> slices kept
    for key, per in groups.items():
        held = None
        for si in sorted(per):
            cands = per[si]
            if held not in cands:
                def first_mid(s):
                    f0 = next(f for f in fr[s] if f["slice"] == si)
                    return (float(f0["yes_ask"] - f0["yes_bid"]),
                            abs(float(f0["yes_bid"] + f0["yes_ask"]) / 2
                                - 0.5), s)
                held = min(cands, key=first_mid)
            keep[held].add(si)
    return {s: [f for f in fs if f["slice"] in keep[s]]
            for s, fs in fr.items() if keep.get(s)}


def width_rule(fr, width=None):
    w = MAX_INTL if width is None else width
    return {s: [dict(f, ib=None, ia=None) if f["ib"] is not None and
                f["ia"] is not None and float(f["ia"] - f["ib"]) > w
                + 1e-9 else f for f in fs] for s, fs in fr.items()}


def se_total(xs):
    n = len(xs)
    if n < 2:
        return float("nan")
    m = sum(xs) / n
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1) * n)


def markouts(fills, frames, hs=(30.0, 120.0, 300.0)):
    """Per fill: (US side mid at fill+h) - px, for each horizon with a
    frame within GAP_S of the target time (else skipped)."""
    out = {h: [] for h in hs}
    ts = [f["t"] for f in frames]
    import bisect
    for fl in fills:
        for h in hs:
            i = bisect.bisect_left(ts, fl["t"] + h)
            if i >= len(ts) or ts[i] - (fl["t"] + h) > GAP_S:
                continue
            f = frames[i]
            mid = float(f["yes_bid"] + f["yes_ask"]) / 2
            side_mid = mid if fl["side"] == "YES" else 1 - mid
            out[h].append((side_mid - float(fl["px"])) * float(fl["qty"]))
    return out


def run(fr, meta, fill, slots=None, decompose=False):
    return C.run((fr, meta), C.LIVE_POL,
                 dict(C.LIVE_SIM, max_markets=slots, max_gap_s=GAP_S,
                      keep_fills=True, decompose=decompose), fill)


def by_family(r, fr, kind, marks):
    agg = defaultdict(lambda: {
        "markets": 0, "traded": 0, "fills": 0, "gap_cancel": 0,
        "settled_pnl": [], "matched": 0.0, "residual": 0.0,
        "marked_pnl": 0.0, "marked_n": 0, "mo": defaultdict(list),
        "contracts": 0.0, "slates": set()})
    for x in r["rows"]:
        a = agg[fam(x["slug"], kind)]
        a["markets"] += 1
        a["gap_cancel"] += int(x["decisions"].get("gap_cancel", 0))
        nf = int(x["fills"])
        if not nf:
            continue
        a["traded"] += 1
        a["fills"] += nf
        a["contracts"] += float(x["contracts"])
        for h, v in markouts(x.get("fill_list") or [], fr[x["slug"]]).items():
            a["mo"][h] += v
        if x["slug"] in marks:
            v = float(x["matched_pnl"])
            if x["residual_side"]:
                mk_ = marks[x["slug"]]
                px = mk_ if x["residual_side"] == "YES" else 1 - mk_
                v += float(x["residual_qty"]) * px - float(x["residual_cost"])
            a["marked_pnl"] += v
            a["marked_n"] += 1
        elif x["trading_pnl"] is not None:
            a["settled_pnl"].append(float(x["trading_pnl"]))
            a["matched"] += float(x["matched_pnl"])
            a["residual"] += float(x["residual_pnl"] or 0)
            a["slates"].add(ev_of(x["slug"])[-10:])
    return agg


def verdict(per_fill):
    """per_fill = {fill: family aggregate}. ENABLE-CANDIDATE: settled P&L
    positive at EVERY fill model, each on >= N_MIN settled markets with
    fills from >= SLATES_MIN slates, and positive by more than one SE at
    the strictest model. REJECT: >= N_MIN such markets and negative by more
    than one SE at every model. Else NEEDS-DATA."""
    ns = [len(a["settled_pnl"]) for a in per_fill.values()]
    tot = [sum(a["settled_pnl"]) for a in per_fill.values()]
    ses = [se_total(a["settled_pnl"]) for a in per_fill.values()]
    sl = min(len(a["slates"]) for a in per_fill.values())
    if min(ns) >= N_MIN and sl >= SLATES_MIN:
        if all(t > 0 for t in tot) and all(
                not math.isnan(s) and t - s > 0 for t, s in zip(tot, ses)):
            return "ENABLE-CANDIDATE"
    if min(ns) >= N_MIN and all(
            not math.isnan(s) and t + s < 0 for t, s in zip(tot, ses)):
        return "REJECT"
    return "NEEDS-DATA (%d/%d settled traded markets, %d/%d slates)" % (
        min(ns), N_MIN, sl, SLATES_MIN)


def book_table(fr, kind):
    agg = defaultdict(lambda: defaultdict(float))
    for slug, frames in fr.items():
        g = fam(slug, kind)
        a = agg[g]
        a["mkts"] += 1
        fs = [f for f in frames if f["ib"] is not None and f["ia"] is not None]
        um = [float(f["yes_bid"] + f["yes_ask"]) / 2 for f in fs]
        im = [float(f["ib"] + f["ia"]) / 2 for f in fs]
        for f in frames:
            a["n"] += 1
            a["us_sp"] += float(f["yes_ask"] - f["yes_bid"])
        for f in fs:
            a["ni"] += 1
            w = float(f["ia"] - f["ib"])
            a["i_sp"] += w
            a["tight"] += w <= MAX_INTL + 1e-9
        for i in range(1, len(fs)):
            if fs[i]["t"] - fs[i - 1]["t"] > GAP_S:
                continue
            d = um[i] - um[i - 1]
            if abs(d) < 0.01:
                continue
            a["moves"] += 1
            j = i - 1
            while j > 0 and fs[i]["t"] - fs[j]["t"] < 30:
                j -= 1
            if (im[i - 1] - im[j]) * d > 0 and abs(im[i - 1] - im[j]) >= 0.005:
                a["lead"] += 1
        a["hours"] += sum(min(frames[i]["t"] - frames[i - 1]["t"], 5.0)
                          for i in range(1, len(frames))) / 3600
    return agg


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    rec = args[0]
    cache = args[1] if len(args) > 1 else rec + "/market_meta.json"
    jout = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv \
        else None
    raw, kind = load(rec)
    raw = {s: f for s, f in raw.items() if len(f) >= 30}
    meta = B.fetch_meta(sorted(raw), cache)
    marks = {}
    for s in raw:
        meta.setdefault(s, {})["flip"] = False
        if meta[s].get("outcome_yes") is None:
            last = [f for f in raw[s] if f["ib"] is not None
                    and f["ia"] is not None]
            marks[s] = float(last[-1]["ib"] + last[-1]["ia"]) / 2 if last \
                else float(raw[s][-1]["yes_bid"] + raw[s][-1]["yes_ask"]) / 2
            meta[s] = dict(meta[s], outcome_yes=0)    # placeholder
    t0 = min(f[0]["t"] for f in raw.values())
    t1 = max(f[-1]["t"] for f in raw.values())
    import time
    print("recorded %s .. %s UTC: %d markets, %d frames, %d settled by the venue, gap guard %ds, width rule %.0fc" % (
        time.strftime("%d %b %H:%M", time.gmtime(t0)),
        time.strftime("%d %b %H:%M", time.gmtime(t1)), len(raw),
        sum(len(f) for f in raw.values()), len(raw) - len(marks), GAP_S,
        MAX_INTL * 100))
    bt = book_table(raw, kind)
    print("\n### Recorded books per family (RECORDED; all recorded markets)")
    print("| sport | type | markets | market-h | US spread c | intl spread c | intl book <= 3c (share of time) | US mid moves >= 1c | intl moved first |")
    print("|---|---|---|---|---|---|---|---|---|")
    for g in sorted(bt):
        a = bt[g]
        print("| %s | %s | %d | %.1f | %.1f | %.1f | %.0f%% | %d | %s |" % (
            g + (a["mkts"], a["hours"], a["us_sp"] / max(a["n"], 1) * 100,
                 a["i_sp"] / max(a["ni"], 1) * 100,
                 a["tight"] / max(a["n"], 1) * 100, a["moves"],
                 "%.0f%%" % (a["lead"] / a["moves"] * 100) if a["moves"]
                 else "-")))
    typed = width_rule(one_per_event(raw, kind, by_type=True))
    comb = width_rule(one_per_event(raw, kind, by_type=False))
    # ---- decomposition (touch, one market per game and type)
    r = run(typed, meta, "touch", decompose=True)
    dec = defaultdict(lambda: defaultdict(float))
    for slug, m in r["markets_obj"].items():
        for k, v in m.dec_t.items():
            dec[fam(slug, kind)][k] += v
    print("\n### Where conservative fair - 2c sits vs the US touch (share of side-seconds with a settled fair)")
    print("| sport | type | fair settled (share of open time) | crosses ask | inside | at touch | <=1c behind | 1-2c | 2-3c | >3c |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for g in sorted(dec):
        a = dec[g]
        tot = sum(a.get(k, 0) for k in LOC) or 1
        print("| %s | %s | %.0f%% | %s |" % (g + (
            a.get("fair_settled", 0) / max(a.get("open", 0), 1e-9) * 100,
            " | ".join("%.1f%%" % (a.get(k, 0) / tot * 100) for k in LOC))))
    # ---- per type, three fill models
    res = {}
    for fill in FILLS:
        res[fill] = by_family(run(typed, meta, fill), typed, kind, marks)
    fams = sorted({g for f in res.values() for g in f})
    print("\n### Replay by sport x type: one market per game and type, every game may quote (THEORETICAL)")
    print("| sport | type | fill model | markets | traded | fills | contracts | settled P&L $ | SE | matched $ | residual $ | settled traded n | MARKED $ (n, unsettled) | markout +30s / +120s / +300s per contract c | gap cancels |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    out = {}
    for g in fams:
        for fill in FILLS:
            a = res[fill][g]
            mo = []
            for h in (30.0, 120.0, 300.0):
                v = a["mo"].get(h) or []
                mo.append("%+.2f" % (sum(v) / max(a["contracts"], 1e-9) * 100)
                          if v else "-")
            sp = a["settled_pnl"]
            print("| %s | %s | %s | %d | %d | %d | %.0f | %+.2f | %s | %+.2f | %+.2f | %d | %+.2f (%d) | %s | %d |" % (
                g + (fill, a["markets"], a["traded"], a["fills"],
                     a["contracts"], sum(sp),
                     "%.2f" % se_total(sp) if len(sp) > 1 else "-",
                     a["matched"], a["residual"], len(sp), a["marked_pnl"],
                     a["marked_n"], " / ".join(mo), a["gap_cancel"])))
            out.setdefault("|".join(g), {})[fill] = {
                "markets": a["markets"], "traded": a["traded"],
                "fills": a["fills"], "settled_pnl": sum(sp),
                "settled_n": len(sp), "se": se_total(sp),
                "matched": a["matched"], "residual": a["residual"],
                "marked_pnl": a["marked_pnl"], "marked_n": a["marked_n"]}
    print("\n### Interim verdict per sport x type (N = %d settled traded markets, >= %d slates, all of %s)" % (
        N_MIN, SLATES_MIN, "/".join(FILLS)))
    for g in fams:
        v = verdict({f: res[f][g] for f in FILLS})
        out["|".join(g)]["verdict"] = v
        print("  %-4s %-12s %s" % (g + (v,)))
    # pooled across sports per type (reaches N sooner; a pooled pass does
    # NOT enable a sport whose own figures are negative)
    for typ in sorted({g[1] for g in fams}):
        pooled = {}
        for f in FILLS:
            sp, sl = [], set()
            for g in fams:
                if g[1] == typ:
                    sp += res[f][g]["settled_pnl"]
                    sl |= res[f][g]["slates"]
            pooled[f] = {"settled_pnl": sp, "slates": sl}
        v = verdict(pooled)
        out["ALL|" + typ] = {"verdict": v, **{
            f: {"settled_pnl": sum(pooled[f]["settled_pnl"]),
                "settled_n": len(pooled[f]["settled_pnl"])} for f in FILLS}}
        print("  %-4s %-12s %s" % ("ALL", typ, v))
    # ---- combined: one market per game across types, production slots
    print("\n### Combined book: one market per game across types (per-event cap as deployed)")
    print("| fill model | slots | markets | traded | orders | fills | settled P&L $ (n) | MARKED $ (n) | peak unpaired $ | gap cancels |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for fill in FILLS:
        for slots in (2, 4, None):
            r = run(comb, meta, fill, slots)
            ps = [float(x["trading_pnl"]) for x in r["rows"]
                  if int(x["fills"]) and x["slug"] not in marks
                  and x["trading_pnl"] is not None]
            ag = by_family(r, comb, kind, marks)
            print("| %s | %s | %d | %d | %d | %s | %+.2f (%d) | %+.2f (%d) | %.2f | %d |" % (
                fill, slots or "all", len(r["rows"]), r["markets_traded"],
                sum(int(x["decisions"].get("placed", 0)) for x in r["rows"]),
                r["fills"], sum(ps), len(ps),
                sum(a["marked_pnl"] for a in ag.values()),
                sum(a["marked_n"] for a in ag.values()),
                float(r["capital"]["peak_unpaired_usd"]),
                sum(a["gap_cancel"] for a in ag.values())))
    # ---- sensitivity: how the width rule decides the result
    print("\n### Sensitivity to the international width rule (one market per game and type, all sports; diagnostic)")
    print("| max intl width | fill model | orders | fills | traded | settled P&L $ (n) | SE | MARKED $ (n) |")
    print("|---|---|---|---|---|---|---|---|")
    one = one_per_event(raw, kind, by_type=True)
    for w in (0.03, 0.05, 0.08, 9.0):
        frw = width_rule(one, w)
        for fill in ("touch", "queue"):
            r = run(frw, meta, fill)
            ag = by_family(r, frw, kind, marks)
            sp = [v for a in ag.values() for v in a["settled_pnl"]]
            print("| %s | %s | %d | %s | %d | %+.2f (%d) | %s | %+.2f (%d) |" % (
                "none" if w > 1 else "%.0fc" % (w * 100), fill,
                sum(int(x["decisions"].get("placed", 0)) for x in r["rows"]),
                r["fills"], r["markets_traded"], sum(sp), len(sp),
                "%.2f" % se_total(sp) if len(sp) > 1 else "-",
                sum(a["marked_pnl"] for a in ag.values()),
                sum(a["marked_n"] for a in ag.values())))
    if jout:
        json.dump(out, open(jout, "w"), indent=1, sort_keys=True)


if __name__ == "__main__":
    main()
