"""Why soccer validation fails, per league, and what would have to change.

1. CAUSES. Every frame-side (one side, YES or NO, of one outcome market in
   one 3 s sample; equal cadence, so shares are shares of market-time) of
   the settled, replayed markets is put in exactly ONE bucket, in this
   order:
     us_closed_or_one_sided  market not OPEN, or the US book one-sided
     out_of_band             production bid outside the 0.20-0.92 band
     guard:<reason>          (vi) the three-way guard / settling window
                             grants no fair (leg_missing, leg_wide,
                             sum_inconsistent, break_hold, unsettled, ...)
     paused                  (vi) production volatility / jump pause
     no_edge                 (iii) fair - production bid < 2c
     never_reached           (iv) edge passes, the ask does not come down
                             to the bid within 300 s
     reached_adverse         (v) it does, but 3 s earlier the fair no
                             longer gave 2c: the bid was already pulled
     reached_resting         the bid would still have been resting (a
                             modelled fill candidate)
2. WIDE-SPREAD time: where the US spread is 3c or more, so fair - 2c can
   sit at or inside the touch.
3. TAKER-ONLY windows (information only; the lane is maker-only): the US
   ask stale-low against the international fair.
4. REMEDIES, each replayed at touch and through (and "sweep" for bids that
   improve the touch), on all matches and on two out-of-sample halves.

THEORETICAL and PRE-REWARD: recorded books, modelled fills. Nothing is
submitted, filled, settled or realized.

usage: python3 scripts/pmus_soccer_causes.py TAPE.jsonl [...]
       [--meta META.json] [--out PREFIX] [--offline] [--oos-from EPOCH]
"""
import json
import sys
from collections import defaultdict, deque
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pmus_soccer_replay as RP  # noqa: E402
import pmus_soccer_validate as V  # noqa: E402
from src import pmus_directional_backtest as B  # noqa: E402
from src import pmus_soccer_integration as SI  # noqa: E402
from src import pmus_sports_soccer_fair as SF  # noqa: E402
from src import pmus_sports_xv as XV  # noqa: E402

LABEL = V.LABEL
TICK, EDGE, ONE = D("0.01"), D("0.02"), D(1)
SIM = B.SIM_DEFAULTS
WIDE = D("0.03")


def _pause_flags(fr):
    """Production volatility / jump pause per frame (same rule as the
    backtest's `pauses`)."""
    out, mh = [], deque()
    vol_until = jump_until = 0.0
    for f in fr:
        t = f["t"]
        m = (f["yes_bid"] + f["yes_ask"]) / 2
        if mh:
            j = abs(m - mh[-1][1])
            if j >= TICK * int(SIM["jump_ticks"]) and \
                    j >= D(str(SIM["jump_min_px"])):
                jump_until = t + float(SIM["jump_pause_s"])
        mh.append((t, m))
        while mh and t - mh[0][0] > float(SIM["vol_window_s"]):
            mh.popleft()
        rng = max(x for _t, x in mh) - min(x for _t, x in mh)
        if rng >= D(str(SIM["vol_pause_usd"])):
            vol_until = t + float(SIM["vol_calm_s"])
        out.append(t < vol_until or t < jump_until)
    return out


def causes(frames, gated, ko, closed):
    acc = defaultdict(lambda: defaultdict(int))
    wide = defaultdict(lambda: defaultdict(int))
    taker = defaultdict(lambda: {"frame_sides": 0, "windows": 0,
                                 "edge_sum": 0.0})
    mark = defaultdict(list)
    iser = V.intl_series(frames)
    for s, fr in frames.items():
        if s not in closed:
            continue
        lg = V.league(s)
        g = gated[s]
        ser = iser.get(s) or []
        pz = _pause_flags(fr)
        n = len(fr)
        k0 = ko.get(s)
        in_tk = {"YES": False, "NO": False}
        for i, f in enumerate(fr):
            two = f.get("state") in (None, "MARKET_STATE_OPEN") and \
                f["yes_ask"] > f["yes_bid"]
            spread = f["yes_ask"] - f["yes_bid"]
            gi = g[i]
            fair_ok = gi.get("gate") is None and gi["ib"] is not None
            fair = (gi["ib"] + gi["ia"]) / 2 if fair_ok else None
            if two:
                w = wide[lg]
                w["two_sided_frames"] += 1
                ph = "pregame" if k0 is not None and f["t"] < k0 \
                    else "inplay"
                if spread >= WIDE:
                    w["spread_ge_3c"] += 1
                    w["spread_ge_3c_" + ph] += 1
                    w["spread_ge_3c_" + V.leg_kind(s)] += 1
                    if fair_ok:
                        w["spread_ge_3c_guard_clean"] += 1
            for side in ("YES", "NO"):
                a = acc[lg]
                a["frame_sides"] += 1
                if not two:
                    a["us_closed_or_one_sided"] += 1
                    in_tk[side] = False
                    continue
                bid = f["yes_bid"] if side == "YES" else ONE - f["yes_ask"]
                ask = f["yes_ask"] if side == "YES" else ONE - f["yes_bid"]
                px = bid - TICK
                if not V.PX_MIN <= px <= V.PX_MAX:
                    a["out_of_band"] += 1
                    in_tk[side] = False
                    continue
                if not fair_ok:
                    a["guard:%s" % (gi.get("gate") or "no_intl_book")] += 1
                    in_tk[side] = False
                    continue
                fs = fair if side == "YES" else ONE - fair
                # taker-only window: US ask stale-low against the fair
                te = fs - ask - D(str(XV.taker_fee(float(ask))))
                if te >= EDGE:
                    tk = taker[lg]
                    tk["frame_sides"] += 1
                    tk["edge_sum"] += float(te)
                    if not in_tk[side]:
                        tk["windows"] += 1
                    in_tk[side] = True
                else:
                    in_tk[side] = False
                # maker bid with the edge at or inside the touch
                ps = ((fs - EDGE) / TICK).to_integral_value(
                    rounding="ROUND_FLOOR") * TICK
                if ps >= bid:
                    wide[lg]["pstar_at_or_inside_touch_sides"] += 1
                    if spread >= WIDE:
                        wide[lg]["pstar_inside_and_spread_ge_3c_sides"] += 1
                if pz[i]:
                    a["paused"] += 1
                    continue
                if fs - px < EDGE:
                    a["no_edge"] += 1
                    continue
                hit_t = None
                j = i + 1
                while j < n and fr[j]["t"] - f["t"] <= 300:
                    h = fr[j]
                    if h["yes_ask"] > h["yes_bid"]:
                        ak = h["yes_ask"] if side == "YES" \
                            else ONE - h["yes_bid"]
                        if ak <= px:
                            hit_t = h["t"]
                            break
                    j += 1
                if hit_t is None:
                    a["never_reached"] += 1
                    continue
                m3 = V._at(ser, hit_t - 3)
                if m3 is not None and \
                        (m3 if side == "YES" else ONE - m3) - px >= EDGE:
                    a["reached_resting"] += 1
                    m60 = V._at(ser, hit_t + 60)
                    if m60 is not None:
                        mark[lg].append(float(
                            (m60 if side == "YES" else ONE - m60) - px))
                else:
                    a["reached_adverse"] += 1
    out = {}
    for lg, a in sorted(acc.items()):
        n = a["frame_sides"] or 1
        gsum = sum(v for k, v in a.items() if k.startswith("guard:"))
        mk = mark[lg]
        out[lg] = {
            "frame_sides": a["frame_sides"],
            "share": {k: round(v / n, 4) for k, v in sorted(a.items())
                      if k != "frame_sides"},
            "share_guard_total": round((gsum + a["paused"]) / n, 4),
            "reached_resting_markout_60s_mean": round(
                sum(mk) / len(mk), 4) if mk else None,
            "wide": dict(wide[lg]),
            "wide_share_of_two_sided": round(
                wide[lg]["spread_ge_3c"] /
                (wide[lg]["two_sided_frames"] or 1), 4),
            "taker_only": dict(taker[lg], label="information only: the "
                               "lane is maker-only; edge after the taker "
                               "fee, against the international mid"),
            "label": LABEL}
    return out


def window(frames, ko, lo_s, hi_s):
    """Frames with kick-off + lo_s <= t < kick-off + hi_s."""
    out = {}
    for s, fr in frames.items():
        k = ko.get(s)
        if k is None:
            continue
        sel = [f for f in fr if k + lo_s <= f["t"] < k + hi_s]
        if sel:
            out[s] = sel
    return out


def main(argv):
    paths = [a for a in argv if a.endswith((".jsonl", ".gz"))]
    opt = {argv[i]: argv[i + 1] for i in range(len(argv) - 1)
           if argv[i] in ("--meta", "--out", "--oos-from")}
    meta_p = opt.get("--meta", "analysis/l5/sports/soccer/"
                     "soccer_market_meta_20261129.json")
    out_p = opt.get("--out", "analysis/l5/sports/soccer/"
                    "SOCCER_CAUSES_20261129")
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
    iser = V.intl_series(frames)
    closed = {s for s in frames if meta[s].get("outcome_yes") is not None
              and meta[s].get("flip") is not None}
    cap, hold = str(SI.MAX_LEG_SPREAD), SI.BREAK_HOLD_S
    g_tf, _st = RP.three_way_gate(frames, max_spread=cap, hold_s=hold)
    lines = [LABEL + ". Tapes: " + ", ".join(Path(p).name for p in paths)]
    cz = causes(frames, g_tf, ko, closed)
    for lg, v in cz.items():
        lines.append("cause %-5s %s" % (lg, json.dumps(v, sort_keys=True)))
    TF, REQ = V.TF, {"guard_require": True}
    PEG_IN = dict(TF, fair_peg="inside")
    runs = [
        ("R0 trading-first as shipped", g_tf, TF, {}),
        ("R1 only while US spread >= 3c (1 tick behind)", g_tf,
         dict(TF, us_spread_min="0.03"), {}),
        ("R2 fair-2c at or inside the touch, US spread >= 3c", g_tf,
         dict(PEG_IN, us_spread_min="0.03"), {}),
        ("R3 fair-2c at or inside the touch, any spread", g_tf, PEG_IN, {}),
        ("R4 R3 only while the fair rose >= 1c in 30 s (US lagging)", g_tf,
         dict(PEG_IN, strengthen="0.01", weaken_s=30), {}),
        ("R5 R3 half-time window (kick-off +47..+62 min)",
         window(g_tf, ko, 47 * 60, 62 * 60), PEG_IN, {}),
        ("R6 R3 last 30 min before kick-off",
         window(g_tf, ko, -30 * 60, 0), PEG_IN, {}),
        ("R7 R0 cancel latency 1 s", g_tf, TF, {"latency_s": 1.0}),
        ("R8 R3 cancel latency 1 s", g_tf, PEG_IN, {"latency_s": 1.0}),
        ("R9 R3 cancel latency 0.25 s", g_tf, PEG_IN, {"latency_s": 0.25}),
        ("R10 baseline, cancel latency 0.25 s", RP.three_way_gate(
            frames, max_spread=cap, hold_s=hold, stable_s=0.0,
            max_range="1")[0], {}, {"latency_s": 0.25}),
    ]
    ms = sorted({SF.match_of(s)["match"] for s in frames
                 if SF.match_of(s)})
    oos_from = float(opt["--oos-from"]) if "--oos-from" in opt else None
    if oos_from is not None:
        late = {m for m in ms if any(
            SF.match_of(s)["match"] == m and (ko.get(s) or 0) >= oos_from
            for s in frames)}
        halves = (("in-sample", lambda s: SF.match_of(s)["match"]
                   not in late),
                  ("out-of-sample", lambda s: SF.match_of(s)["match"]
                   in late))
    else:
        ha = set(ms[0::2])
        halves = (("half A", lambda s: SF.match_of(s)["match"] in ha),
                  ("half B", lambda s: SF.match_of(s)["match"] not in ha))
    res = {}
    for name, src, pol, sim in runs:
        fills = ("touch", "through", "queue") + (
            ("sweep",) if pol.get("fair_peg") == "inside" else ())
        for fill in fills:
            parts = [("all", src)] + [(hn, V.subset(src, pr))
                                      for hn, pr in halves]
            for pn, fr in parts:
                r = V.one_run(fr, meta, pol, dict(REQ, fill=fill, **sim),
                              ko, iser)
                res["%s | %s | %s" % (fill, name, pn)] = r
                lines.append(
                    "%-7s %-56s %-13s mkts %2d fills %3d spend %7s pnl "
                    "%8s (matched %6s) markout60 %s" % (
                        fill, name, pn, r["markets"], r["fills"],
                        r["spend"][:7], r["pnl"][:8], r["matched"][:6],
                        r["markout_60s_mean"]))
    Path(out_p).parent.mkdir(parents=True, exist_ok=True)
    Path(out_p + ".txt").write_text("\n".join(lines) + "\n")
    json.dump({"label": LABEL, "causes": cz, "remedies": res,
               "tapes": [Path(p).name for p in paths]},
              open(out_p + ".json", "w"), indent=1, default=str)
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1:])
