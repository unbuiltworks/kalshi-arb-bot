"""Aggregate scan.py output into public, account-free statistics.

    python3 analyze.py SCAN_DIR OUT_JSON
"""
import collections
import json
import statistics as st
import sys
from pathlib import Path


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None


def _load(path):
    out = []
    for x in open(path):
        try:
            out.append(json.loads(x))
        except ValueError:
            pass  # a line torn by a full disk is dropped, not guessed
    return out


def main(d, out):
    d = Path(d)
    rows = _load(d / "sweeps.jsonl")
    opps = _load(d / "opps.jsonl") \
        if (d / "opps.jsonl").exists() else []
    ok = [r for r in rows if "touch" in r]
    t0, t1 = min(r["t"] for r in rows), max(r["t"] for r in rows)
    hours = (t1 - t0) / 3600
    events = {r["event"] for r in ok}
    legs = [r["n_quoted"] for r in ok]
    kinds = collections.Counter()
    for r in ok:
        kinds.update(r["kinds"])
    refused = collections.Counter()
    for r in ok:
        refused.update(r["refused"])
    pos = [r for r in ok if r["touch"] > 1e-6]
    dpos = [r for r in ok if (r.get("depth_profit") or 0) > 1e-4]
    # episodes: consecutive sweeps where one event stays depth-positive
    by_ev = collections.defaultdict(list)
    for r in ok:
        by_ev[r["event"]].append(r)
    episodes = []
    for ev, rs in by_ev.items():
        rs.sort(key=lambda r: r["t"])
        cur = None
        for r in rs:
            p = r.get("depth_profit") or 0
            if p > 1e-4:
                if cur is None:
                    cur = {"event": ev, "start": r["t"], "end": r["t"],
                           "n": 0, "max_profit": 0.0, "sum_profit": 0.0,
                           "live": bool(r.get("live"))}
                cur["end"] = r["t"]
                cur["n"] += 1
                cur["max_profit"] = max(cur["max_profit"], p)
                cur["sum_profit"] += p
            elif cur is not None:
                episodes.append(cur)
                cur = None
        if cur is not None:
            episodes.append(cur)
    lives = []
    for o in opps:
        lf = o.get("life")
        if lf is not None and (o.get("depth_profit") or 0) > 1e-4:
            alive = [x[0] for x in lf if x[1] > 1e-4]
            lives.append(max(alive) if alive else 0.0)
    prof = [o["depth_profit"] for o in opps
            if (o.get("depth_profit") or 0) > 1e-4]
    cost = [o["depth_cost"] for o in opps
            if (o.get("depth_profit") or 0) > 1e-4]
    nlegs = [len({p[0] for p in o["depth_positions"]}) for o in opps
             if (o.get("depth_profit") or 0) > 1e-4]
    skews = [o["skew_s"] for o in opps if o.get("skew_s") is not None]
    worst_leg = [min(o["leg_risk"].values()) for o in opps
                 if o.get("leg_risk")]
    ep_sum = sum(e["max_profit"] for e in episodes)
    rep = {
        "labels": "public displayed books, modelled taker execution at "
                  "theta 0.0695, rebates excluded; nothing submitted",
        "window_utc": [t0, t1], "hours": round(hours, 2),
        "sweeps": max(r["sweep"] for r in rows),
        "event_snapshots": len(ok), "events": len(events),
        "errors": sum(1 for r in rows if "err" in r),
        "legs_per_event": {"median": st.median(legs) if legs else None,
                           "p90": q(legs, .9), "max": max(legs or [0])},
        "admitted_legs_by_kind_snapshots": dict(kinds),
        "refused_by_reason_snapshots": dict(refused.most_common(15)),
        "touch_value_quantiles": {str(p): q([r["touch"] for r in ok], p)
                                  for p in (.5, .9, .99, 1.0)},
        "touch_positive_snapshots": len(pos),
        "touch_positive_share": len(pos) / len(ok) if ok else None,
        "touch_positive_events": len({r["event"] for r in pos}),
        "depth_positive_snapshots": len(dpos),
        "depth_positive_events": len({r["event"] for r in dpos}),
        "depth_profit_usd": {"n": len(prof), "sum": sum(prof),
                             "median": st.median(prof) if prof else None,
                             "max": max(prof or [0])},
        "depth_cost_usd": {"median": st.median(cost) if cost else None,
                           "max": max(cost or [0])},
        "book_skew_s": {"median": st.median(skews) if skews else None,
                        "max": max(skews or [0])},
        "theoretical_touch_only": len(pos) - len(dpos),
        "legs_per_opportunity": dict(collections.Counter(nlegs)),
        "worst_single_leg_outcome_usd_median":
            st.median(worst_leg) if worst_leg else None,
        "recheck_life_s": {"n": len(lives),
                           "median": st.median(lives) if lives else None,
                           "max": max(lives or [0]),
                           "gone_by_first_recheck":
                               sum(1 for x in lives if x == 0)},
        "episodes": {"n": len(episodes),
                     "live_share": (sum(e["live"] for e in episodes) /
                                    len(episodes)) if episodes else None,
                     "sum_max_profit_usd": ep_sum,
                     "multi_sweep": sum(1 for e in episodes if e["n"] > 1)},
        "usd_per_day_estimate": ep_sum / hours * 24 if hours else None,
        "crossed_book_snapshots": sum(1 for r in ok if r["crossed"]),
        "top_opportunities": sorted(
            [{"event": o["event"], "live": o.get("live"),
              "touch": round(o["touch"], 5),
              "depth_profit": round(o.get("depth_profit") or 0, 4),
              "depth_cost": round(o.get("depth_cost") or 0, 2),
              "legs": sorted({(p[0].split("-")[-2] + "-" + p[0].split(
                  "-")[-1] if p[0].count("-") > 5 else p[0], p[1])
                  for p in o.get("depth_positions") or []}),
              "life": o.get("life")}
             for o in opps], key=lambda x: -x["depth_profit"])[:15],
    }
    json.dump(rep, open(out, "w"), indent=1, default=str)
    print(json.dumps({k: v for k, v in rep.items()
                      if k != "top_opportunities"}, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
