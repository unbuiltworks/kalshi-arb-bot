"""Soccer integration validation (29 Nov): every recorded two-venue soccer
tape through the production quoting core, baseline vs trading-first, both
fill models, settled outcomes, per league; the depth decomposition that
says where a bid with the required 2c edge would rest and how often the
market reaches it; and policy variants that stay inside the existing limits
(2c edge, sizes, caps, price band, 1 tick minimum depth).

Every figure is THEORETICAL and PRE-REWARD: recorded books, modelled fills,
public settlement prices. Nothing is submitted, filled, settled or realized.

usage: python3 scripts/pmus_soccer_validate.py TAPE.jsonl [...]
       [--meta META.json] [--out PREFIX] [--offline]
"""
import json
import sys
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pmus_soccer_replay as RP  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402
from src import pmus_soccer_integration as SI  # noqa: E402
from src import pmus_sports_soccer_fair as SF  # noqa: E402

LABEL = "THEORETICAL, PRE-REWARD: recorded books, modelled fills"
TICK = D("0.01")
EDGE = D("0.02")
PX_MIN = D(str(B.PRODUCTION_CFG["px_min"]))
PX_MAX = D(str(B.PRODUCTION_CFG["px_max"]))
TF = {"require_fair": True, "edge_min": "0", "ev_fill_loss": "0.02",
      "hedge_give": "0.01"}
FILLS = ("touch", "through", "queue")


def league(slug):
    return slug.split("-")[1]


def leg_kind(slug):
    mo = SF.match_of(slug)
    return "draw" if mo and mo["outcome"] == "draw" else "team"


def subset(frames, pred):
    return {s: fr for s, fr in frames.items() if pred(s)}


def phase(frames, ko, which):
    out = {}
    for s, fr in frames.items():
        k = ko.get(s)
        if k is None:
            continue
        sel = [f for f in fr if (f["t"] >= k) == (which == "inplay")]
        if sel:
            out[s] = sel
    return out


def intl_series(frames):
    """{slug: [(t, intl YES mid)]} from the UNGATED frames."""
    out = {}
    for s, fr in frames.items():
        out[s] = [(f["t"], (f["ib"] + f["ia"]) / 2) for f in fr
                  if f["ib"] is not None and f["ia"] is not None
                  and f["ia"] > f["ib"]]
    return out


def _at(series, t):
    """Last value at or before t (None if none within 20 s)."""
    lo, hi = 0, len(series)
    while lo < hi:
        m = (lo + hi) // 2
        if series[m][0] <= t:
            lo = m + 1
        else:
            hi = m
    if lo == 0 or t - series[lo - 1][0] > 20:
        return None
    return series[lo - 1][1]


def _frame_at(fr, t):
    lo, hi = 0, len(fr)
    while lo < hi:
        m = (lo + hi) // 2
        if fr[m]["t"] <= t:
            lo = m + 1
        else:
            hi = m
    return fr[lo - 1] if lo else None


def annotate(rows, ko, iser, frames=None):
    """One record per modelled fill: league, leg, phase, whether the
    international mid moved 5c or more within +-60 s (a goal / red-card
    moment), and the 60 s markout of the fill against the international
    mid for its side."""
    out = []
    for r in rows:
        s = r["slug"]
        ser = iser.get(s) or []
        for f in r.get("fill_list") or []:
            t = f["t"]
            win = [m for tt, m in ser if t - 60 <= tt <= t + 60]
            m60 = _at(ser, t + 60)
            if m60 is not None and f["side"] == "NO":
                m60 = 1 - m60
            mk = {}
            for h in (30, 120):
                mh = _at(ser, t + h)
                if mh is not None and f["side"] == "NO":
                    mh = 1 - mh
                mk["markout_%ds" % h] = None if mh is None else \
                    str(mh - f["px"])
            fa = _frame_at((frames or {}).get(s) or [], t)
            usp = None if fa is None else fa["yes_ask"] - fa["yes_bid"]
            tch = None if fa is None else (
                fa["yes_bid"] if f["side"] == "YES" else 1 - fa["yes_ask"])
            out.append({
                "slug": s, "league": league(s), "leg": leg_kind(s),
                "t": t, "side": f["side"], "px": str(f["px"]),
                "qty": str(f["qty"]), "role": f["role"],
                "phase": None if ko.get(s) is None else
                ("inplay" if t >= ko[s] else "pregame"),
                "near_jump": bool(win) and max(win) - min(win) >= D("0.05"),
                "markout_60s": None if m60 is None else
                str(m60 - f["px"]),
                "us_spread": None if usp is None else str(usp),
                "vs_touch": None if tch is None else
                ("at_or_inside" if f["px"] >= tch else "behind"),
                "match": SF.match_of(s)["match"], **mk})
    return out


def by_league(rows):
    agg = defaultdict(lambda: {"markets": 0, "traded": 0, "fills": 0,
                               "contracts": D(0), "spend": D(0),
                               "pnl": D(0), "matched": D(0),
                               "residual": D(0)})
    for r in rows:
        a = agg[league(r["slug"])]
        a["markets"] += 1
        a["fills"] += int(r["fills"])
        a["traded"] += 1 if int(r["fills"]) else 0
        a["contracts"] += D(r["contracts"])
        a["spend"] += D(r["spend"])
        if r["trading_pnl"] is not None:
            a["pnl"] += D(r["trading_pnl"])
            a["matched"] += D(r["matched_pnl"])
            a["residual"] += D(r["residual_pnl"] or 0)
    return {k: {kk: (str(vv) if isinstance(vv, D) else vv)
                for kk, vv in v.items()} for k, v in sorted(agg.items())}


def one_run(frames, meta, policy, sim, ko, iser):
    r = B.run(frames, meta, dict(policy, directional=False),
              dict({"pauses": True, "keep_fills": True}, **sim))
    dec = defaultdict(int)
    for row in r["rows"]:
        for k, v in row["decisions"].items():
            dec[k] += v
    fl = annotate(r["rows"], ko, iser, frames)
    mk = [float(D(x["markout_60s"])) for x in fl
          if x["markout_60s"] is not None]
    return {
        "label": LABEL, "markets": r["markets"],
        "markets_traded": r["markets_traded"], "fills": r["fills"],
        "contracts": r["contracts"], "spend": r["spend_usd"],
        "pnl": r["1_settled_trading_pnl_after_fees_usd"],
        "matched": r["6_matched_pnl_usd"],
        "residual": r["6_residual_pnl_usd"],
        "peak_capital": r["7_peak_capital_usd"],
        "resting_usd": r["capital"]["time_weighted_resting_usd"],
        "markout_60s_mean": round(sum(mk) / len(mk), 4) if mk else None,
        "decisions": dict(dec), "by_league": by_league(r["rows"]),
        "fill_list": fl,
        "match_portfolio": RP.match_portfolio(r["rows"], meta)}


# ------------------------------------------------- depth decomposition
def depth_decomposition(gated, ungated, ko):
    """Per league, over every frame-side with a granted three-way fair, an
    open two-sided US book and a production quote price inside the band:
    where the HIGHEST bid that still has the 2c edge (p* = floor(fair_side
    - 0.02)) sits relative to the US best bid for that side.
      k <= 0   p* is at or above the best bid (it could join / improve)
      k = 1    production's slot (one tick behind): the only case in which
               trading-first quotes today
      k >= 2   p* is deeper than production quotes: no order today
    and, for a bid resting at p* (wherever it is), how often the side's
    ask comes down to it within 60 s / 300 s (touch = reaches, through =
    trades through), with the 60 s markout of those reaches against the
    international mid (negative = the reach was adverse), and how many of
    the reaches would still have found the bid resting (the international
    fair 3 s before the reach still 2c above it; otherwise the edge rule
    had already withdrawn the bid)."""
    acc = defaultdict(lambda: {
        "frame_sides": 0, "k": defaultdict(int), "queue_touch": [],
        "still_resting": 0,
        "reach60_touch": 0, "reach60_through": 0, "reach300_touch": 0,
        "reach300_through": 0, "markout": [], "by_phase": defaultdict(
            lambda: {"n": 0, "tf_slot": 0, "reach300_touch": 0}),
        "by_leg": defaultdict(lambda: {"n": 0, "tf_slot": 0,
                                       "reach300_touch": 0})})
    iser = intl_series(ungated)
    for s, fr in gated.items():
        a = acc[league(s)]
        ser = iser.get(s) or []
        k0 = ko.get(s)
        lk = leg_kind(s)
        n = len(fr)
        ts = [f["t"] for f in fr]
        for i, f in enumerate(fr):
            if f["ib"] is None or f["ia"] is None or f["ia"] <= f["ib"]:
                continue
            if f.get("state") not in (None, "MARKET_STATE_OPEN") or \
                    f["yes_ask"] <= f["yes_bid"]:
                continue
            fair = (f["ib"] + f["ia"]) / 2
            for side in ("YES", "NO"):
                if side == "YES":
                    fs, bid, q = fair, f["yes_bid"], f.get("bid_q")
                else:
                    fs, bid, q = 1 - fair, 1 - f["yes_ask"], f.get("ask_q")
                prod = bid - TICK
                if not PX_MIN <= prod <= PX_MAX:
                    continue
                ps = ((fs - EDGE) / TICK).to_integral_value(
                    rounding="ROUND_FLOOR") * TICK
                k = int(((bid - ps) / TICK).to_integral_value())
                a["frame_sides"] += 1
                key = "<=0" if k <= 0 else str(k) if k <= 3 else \
                    "4-5" if k <= 5 else "6+"
                a["k"][key] += 1
                if q is not None:
                    a["queue_touch"].append(float(q))
                ph = "pregame" if k0 is not None and f["t"] < k0 \
                    else "inplay"
                a["by_phase"][ph]["n"] += 1
                a["by_leg"][lk]["n"] += 1
                if k <= 1:
                    a["by_phase"][ph]["tf_slot"] += 1
                    a["by_leg"][lk]["tf_slot"] += 1
                r60t = r60x = r300t = r300x = False
                hit_t = None
                j = i + 1
                while j < n and ts[j] - f["t"] <= 300:
                    g = fr[j]
                    ask = g["yes_ask"] if side == "YES" \
                        else 1 - g["yes_bid"]
                    if g["yes_ask"] > g["yes_bid"]:
                        if ask <= ps:
                            if not r300t:
                                hit_t = ts[j]
                            r300t = True
                            r60t = r60t or ts[j] - f["t"] <= 60
                        if ask < ps:
                            r300x = True
                            r60x = r60x or ts[j] - f["t"] <= 60
                            break
                    j += 1
                a["reach60_touch"] += r60t
                a["reach60_through"] += r60x
                a["reach300_touch"] += r300t
                a["reach300_through"] += r300x
                if r300t:
                    a["by_phase"][ph]["reach300_touch"] += 1
                    a["by_leg"][lk]["reach300_touch"] += 1
                    # would the bid still be resting? the fair one
                    # latency (3 s) before the reach must still give 2c
                    m3 = _at(ser, hit_t - 3)
                    if m3 is not None and \
                            (m3 if side == "YES" else 1 - m3) - ps >= EDGE:
                        a["still_resting"] += 1
                    m = _at(ser, hit_t + 60)
                    if m is not None:
                        a["markout"].append(float(
                            (m if side == "YES" else 1 - m) - ps))
    out = {}
    for lg, a in sorted(acc.items()):
        n = a["frame_sides"] or 1
        mk = a["markout"]
        out[lg] = {
            "frame_sides": a["frame_sides"],
            "k_share": {k: round(v / n, 4) for k, v in sorted(
                a["k"].items())},
            "tf_slot_share": round((a["k"].get("<=0", 0) +
                                    a["k"].get("1", 0)) / n, 4),
            "queue_at_touch_median": round(median(a["queue_touch"]), 1)
            if a["queue_touch"] else None,
            "reach60_touch": round(a["reach60_touch"] / n, 5),
            "reach60_through": round(a["reach60_through"] / n, 5),
            "reach300_touch": round(a["reach300_touch"] / n, 5),
            "reach300_through": round(a["reach300_through"] / n, 5),
            "reach300_touch_n": a["reach300_touch"],
            "reach300_still_resting_n": a["still_resting"],
            "reach300_still_resting_share_of_reaches": round(
                a["still_resting"] / a["reach300_touch"], 4)
            if a["reach300_touch"] else None,
            "reach_markout_60s_mean": round(sum(mk) / len(mk), 4)
            if mk else None,
            "reach_markout_60s_share_negative": round(
                sum(1 for x in mk if x < 0) / len(mk), 3) if mk else None,
            "by_phase": {k: dict(v) for k, v in a["by_phase"].items()},
            "by_leg": {k: dict(v) for k, v in a["by_leg"].items()},
            "label": LABEL}
    return out


def split_matches(frames):
    ms = sorted({SF.match_of(s)["match"] for s in frames
                 if SF.match_of(s)})
    a = set(ms[0::2])
    return (subset(frames, lambda s: SF.match_of(s)["match"] in a),
            subset(frames, lambda s: SF.match_of(s)["match"] not in a))


def main(argv):
    paths = [a for a in argv if a.endswith((".jsonl", ".gz"))]
    opt = {argv[i]: argv[i + 1] for i in range(len(argv) - 1)
           if argv[i] in ("--meta", "--out")}
    meta_p = opt.get("--meta", "analysis/l5/sports/soccer/"
                     "soccer_market_meta_20261129.json")
    out_p = opt.get("--out", "analysis/l5/sports/soccer/"
                    "SOCCER_VALIDATE_20261129")
    frames = RP.load(paths)
    if "--offline" in argv and Path(meta_p).exists():
        meta = json.load(open(meta_p))
    else:
        meta = B.fetch_meta(frames.keys(), meta_p)
    al = RP._alignment(frames)
    for s in frames:
        meta.setdefault(s, {})
        meta[s]["flip"] = al[s]["flip"]
        if not meta[s].get("closed"):
            meta[s]["outcome_yes"] = None
    ko = RP.starts(paths)
    iser = intl_series(frames)
    cap, hold = str(SI.MAX_LEG_SPREAD), SI.BREAK_HOLD_S
    g_old, st_old = RP.three_way_gate(frames)
    g_tf, st_tf = RP.three_way_gate(frames, max_spread=cap, hold_s=hold)
    g_base, st_base = RP.three_way_gate(frames, max_spread=cap,
                                        hold_s=hold, stable_s=0.0,
                                        max_range="1")
    REQ = {"guard_require": True}
    runs = [
        # name, frames, policy, sim
        ("A0 baseline, per-market guard only (28 Nov rules)", frames, {},
         {}),
        ("A1 baseline + integration guard (three-way, require)", g_base,
         {}, REQ),
        ("B0 trading-first 2c, 28 Nov gate", g_old, TF, {}),
        ("B1 trading-first 2c, integration gate", g_tf, TF, REQ),
        ("C1 B1 + fair-peg (rest at fair-2c, any depth)", g_tf,
         dict(TF, fair_peg=True), REQ),
        ("C2 B1 + deeper-in-pause (no pull)", g_tf,
         dict(TF, pause_depth=True), REQ),
        ("C3 B1 + fair-peg + deeper-in-pause", g_tf,
         dict(TF, fair_peg=True, pause_depth=True), REQ),
        ("C4 C1 no pauses at all", g_tf, dict(TF, fair_peg=True),
         dict(REQ, pauses=False)),
        ("D1 C1 draw legs only", subset(g_tf, lambda s: leg_kind(s) ==
                                        "draw"),
         dict(TF, fair_peg=True), REQ),
        ("D2 C1 team legs only", subset(g_tf, lambda s: leg_kind(s) ==
                                        "team"),
         dict(TF, fair_peg=True), REQ),
        ("E1 C1 pre-game frames only", phase(g_tf, ko, "pregame"),
         dict(TF, fair_peg=True), REQ),
        ("E2 C1 in-play frames only", phase(g_tf, ko, "inplay"),
         dict(TF, fair_peg=True), REQ),
        ("F1 C1 favourite side only", g_tf,
         dict(TF, fair_peg=True, fav_side="favorite"), REQ),
        ("F2 C1 no bid into a falling side (60 s, 2 ticks)", g_tf,
         dict(TF, fair_peg=True, falling_s=60, falling_ticks=2), REQ),
        ("G1 B1 at the touch, depth 0 (EXPLORATORY, not production)",
         g_tf, dict(TF, depth_ticks=0), REQ),
        ("X1 edge 1c (EXPLORATORY, not a recommendation)", g_tf,
         dict(TF, ev_fill_loss="0.01"), REQ),
        ("X0 edge 0c (EXPLORATORY, not a recommendation)", g_tf,
         dict(TF, ev_fill_loss="0"), REQ),
    ]
    res = {}
    lines = [LABEL + ". Tapes: " + ", ".join(Path(p).name for p in paths)]
    closed = sorted(s for s in frames
                    if meta[s].get("outcome_yes") is not None)
    lines.append("outcome markets recorded %d, matches %d, closed with "
                 "settlement %d" % (len(frames), len(
                     {SF.match_of(s)["match"] for s in frames
                      if SF.match_of(s)}), len(closed)))
    for fill in FILLS:
        for name, src, pol, sim in runs:
            r = one_run(src, meta, pol, dict(sim, fill=fill), ko, iser)
            res["%s | %s" % (fill, name)] = r
            lines.append("%-8s %-52s mkts %2d fills %3d ctr %5s spend %7s "
                         "pnl %8s (matched %6s residual %8s) markout60 %s"
                         % (fill, name, r["markets"], r["fills"],
                            r["contracts"], r["spend"][:7], r["pnl"][:8],
                            r["matched"][:6], r["residual"][:8],
                            r["markout_60s_mean"]))
    # out-of-sample: matches split alternately (sorted by name) into A / B
    oos = {}
    fa, fb = split_matches(g_tf)
    for nm, pol in (("edge2c", TF), ("edge1c", dict(TF, ev_fill_loss="0.01")),
                    ("edge0c", dict(TF, ev_fill_loss="0")),
                    ("edge2c_fair_peg", dict(TF, fair_peg=True))):
        for fill in FILLS:
            for half, src in (("A", fa), ("B", fb)):
                r = one_run(src, meta, pol, dict(REQ, fill=fill), ko, iser)
                oos["%s | %s | half %s" % (fill, nm, half)] = {
                    k: r[k] for k in ("markets", "fills", "contracts",
                                      "spend", "pnl", "markout_60s_mean")}
                lines.append("OOS %-8s %-16s half %s mkts %2d fills %3d "
                             "spend %7s pnl %8s markout60 %s" % (
                                 fill, nm, half, r["markets"], r["fills"],
                                 r["spend"][:7], r["pnl"][:8],
                                 r["markout_60s_mean"]))
    depth = depth_decomposition(g_tf, frames, ko)
    for lg, v in depth.items():
        lines.append("depth %-5s %s" % (lg, json.dumps(v, sort_keys=True)))
    gate = {"legacy_28nov": st_old, "integration_tf": st_tf,
            "integration_baseline": st_base}
    tot = defaultdict(lambda: defaultdict(int))
    for nm, st in gate.items():
        for _m, v in st.items():
            for k, n in v.items():
                if isinstance(n, int):
                    tot[nm][k] += n
    for nm, v in tot.items():
        lines.append("gate %-22s %s" % (nm, json.dumps(v, sort_keys=True)))
    cons = RP.sum_consistency(frames)
    audit = {"legacy_28nov": RP.gate_audit(frames, g_old),
             "integration_tf": RP.gate_audit(frames, g_tf)}
    for nm, au in audit.items():
        t_ = defaultdict(int)
        for v in au.values():
            for k, n in v.items():
                t_[k] += n
        lines.append("audit %-22s %s" % (nm, json.dumps(t_, sort_keys=True)))
    worst = {}
    for nm, gg in (("legacy_28nov", g_old), ("integration_tf", g_tf)):
        w = D(0)
        for s_, fr in frames.items():
            for f, g in zip(fr, gg[s_]):
                if g.get("gate") is None and g["ib"] is not None and \
                        f["yes_ask"] > f["yes_bid"]:
                    w = max(w, abs((g["ib"] + g["ia"]) / 2 -
                                   (f["yes_bid"] + f["yes_ask"]) / 2))
        worst[nm] = str(w)
    lines.append("largest |intl mid - US mid| on a frame granted a fair: "
                 "%s" % json.dumps(worst))
    hours = defaultdict(lambda: [0.0, 0.0, set()])
    for s, fr in frames.items():
        if s not in closed or len(fr) < 2:
            continue
        h = hours[league(s)]
        span = fr[-1]["t"] - fr[0]["t"]
        k = ko.get(s)
        h[0] += span / 3600
        if k is not None:
            h[1] += max(0.0, fr[-1]["t"] - max(k, fr[0]["t"])) / 3600
        h[2].add(SF.match_of(s)["match"])
    cov = {lg: {"market_hours": round(v[0], 1),
                "inplay_market_hours": round(v[1], 1),
                "matches": len(v[2])} for lg, v in sorted(hours.items())}
    lines.append("coverage %s" % json.dumps(cov, sort_keys=True))
    Path(out_p).parent.mkdir(parents=True, exist_ok=True)
    Path(out_p + ".txt").write_text("\n".join(lines) + "\n")
    json.dump({"label": LABEL, "runs": res, "oos": oos, "depth": depth,
               "gate": gate, "gate_totals": tot, "sum_consistency": cons,
               "gate_audit": audit, "largest_gap_with_fair": worst,
               "coverage": cov, "closed": closed,
               "tapes": [Path(p).name for p in paths]},
              open(out_p + ".json", "w"), indent=1, default=str)
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1:])
