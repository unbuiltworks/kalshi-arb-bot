#!/usr/bin/env python3
"""Offline read of tri_venue_sampler frames: per family and per fair venue
(Polymarket international, Kalshi) -- how often the fair is usable in play,
how far the venues sit apart, WHICH VENUE MOVES FIRST (measured, not
assumed), and where a bid at floor(fair bid - 2c) would sit against the PMUS
touch and how often the PMUS ask later trades down to it.
THEORETICAL / diagnostic: recorded public books, nothing placed or filled.
usage: tri_analyze.py <frames_dir> [<out.json>]"""
import glob, json, math, statistics, sys
from collections import defaultdict


def load(d):
    fam, rows = {}, defaultdict(list)
    for p in sorted(glob.glob(d + "/tri_*.jsonl")):
        for ln in open(p):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            if "games" in r:
                for g in r["games"]:
                    fam[g["slug"]] = (g["family"], g["sub"])
            elif r.get("tu"):
                rows[r["slug"]].append(r)
    return fam, rows


def late(fam, per):
    per = str(per or "").upper()
    if fam == "tennis":
        return per[-1:].isdigit() and int(per[-1]) >= 3
    if fam == "soccer":
        return per not in ("1H", "HT", "2H") or per == "2H"   # 2H: minute unknown here -> excluded
    return False


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))] if xs else None


def analyse(fam, rows):
    out = {}
    for src, (b, a, t) in (("intl", ("ib", "ia", "ti")), ("kalshi", ("kb", "ka", "tk"))):
        A = defaultdict(lambda: defaultdict(float))
        gaps = defaultdict(list); sprs = defaultdict(list); ages = defaultdict(list)
        for slug, rs in rows.items():
            f = fam.get(slug, ("?", "?"))[0]
            rs = [r for r in rs if r.get("lv") and not r.get("en")]
            mapped = any(t in r for r in rs)
            if not mapped:
                continue
            prev = None
            for i, r in enumerate(rs):
                dt = min(5.0, rs[i + 1]["tu"] - r["tu"]) if i + 1 < len(rs) else 3.0
                if dt <= 0:
                    continue
                k = A[f]
                k["inplay_s"] += dt
                ub, ua, fb, fa = r.get("ub"), r.get("ua"), r.get(b), r.get(a)
                us2 = ub is not None and ua is not None
                f2 = fb is not None and fa is not None and fa > fb
                if us2:
                    k["us_two_sided_s"] += dt
                if f2:
                    k["fair_two_sided_s"] += dt
                    sprs[f].append(fa - fb)
                tight = f2 and fa - fb <= 0.03 + 1e-9 and 0.03 < (fa + fb) / 2 < 0.97
                fresh = tight and abs(r.get(t, 0) - r["tu"]) <= 5.0
                if fresh:
                    k["fair_usable_s"] += dt
                    ages[f].append(abs(r[t] - r["tu"]))
                if late(f, r.get("per")):
                    k["late_s"] += dt
                if fresh and us2 and not late(f, r.get("per")):
                    k["valid_s"] += dt
                    um, fm = (ub + ua) / 2, (fb + fa) / 2
                    gaps[f].append(abs(um - fm))
                    for side, lim, touch, far in (
                            ("yes", math.floor((fb - 0.02) * 100 + 1e-6) / 100, ub, ua),
                            ("no", math.floor((1 - fa - 0.02) * 100 + 1e-6) / 100, 1 - ua, 1 - ub)):
                        tk_ = round((lim - touch) * 100)
                        loc = "cross" if lim >= far - 1e-9 else "inside" if tk_ > 0 else "at" if tk_ == 0 else \
                            "behind_1c" if tk_ == -1 else "behind_2c" if tk_ == -2 else "behind_3c" if tk_ == -3 else "behind_gt3c"
                        k["loc_" + loc] += dt
                        k["side_s"] += dt
                        # does the PMUS far side later come down to that limit (a resting bid there would be reached)?
                        for hz in (60, 300):
                            hit = False
                            for r2 in rs[i + 1:]:
                                if r2["tu"] - r["tu"] > hz:
                                    break
                                far2 = r2.get("ua") if side == "yes" else (None if r2.get("ub") is None else 1 - r2["ub"])
                                if far2 is not None and far2 <= lim + 1e-9:
                                    hit = True
                                    break
                            k["reach_%d" % hz] += dt * hit
                # who moves first: a PMUS mid change that the fair venue had ALREADY shown, and the reverse
                if prev is not None and us2 and f2 and prev["us"] is not None and prev["f"] is not None:
                    um, fm = (ub + ua) / 2, (fb + fa) / 2
                    du, df = um - prev["us"], fm - prev["f"]
                    g0 = prev["f"] - prev["us"]          # fair above PMUS before the move
                    if abs(du) >= 0.01 - 1e-9:
                        k["us_moves"] += 1
                        if abs(g0) >= 0.01 - 1e-9 and g0 * du > 0:
                            k["us_move_fair_already_there"] += 1
                    if abs(df) >= 0.01 - 1e-9:
                        k["fair_moves"] += 1
                        if abs(g0) >= 0.01 - 1e-9 and (-g0) * df > 0:
                            k["fair_move_us_already_there"] += 1
                prev = {"us": (ub + ua) / 2 if us2 else None, "f": (fb + fa) / 2 if f2 else None}
        res = {}
        for f, k in A.items():
            ip = k["inplay_s"] or 1
            ss = k["side_s"] or 1
            res[f] = {
                "inplay_h": round(k["inplay_s"] / 3600, 2),
                "fair_two_sided_pct": round(100 * k["fair_two_sided_s"] / ip, 1),
                "fair_usable_pct_of_inplay": round(100 * k["fair_usable_s"] / ip, 1),
                "late_pct": round(100 * k["late_s"] / ip, 1),
                "valid_h": round(k["valid_s"] / 3600, 2),
                "fair_spread_median_c": None if not sprs[f] else round(100 * statistics.median(sprs[f]), 1),
                "fair_spread_p90_c": None if not sprs[f] else round(100 * q(sprs[f], .9), 1),
                "read_skew_median_s": None if not ages[f] else round(statistics.median(ages[f]), 2),
                "mid_gap_median_c": None if not gaps[f] else round(100 * statistics.median(gaps[f]), 2),
                "mid_gap_p90_c": None if not gaps[f] else round(100 * q(gaps[f], .9), 2),
                "loc_pct": {x[4:]: round(100 * v / ss, 1) for x, v in sorted(k.items()) if x.startswith("loc_")},
                "reach_60s_pct_of_side_s": round(100 * k["reach_60"] / ss, 2),
                "reach_300s_pct_of_side_s": round(100 * k["reach_300"] / ss, 2),
                "pmus_mid_moves": int(k["us_moves"]),
                "pmus_move_fair_already_there_pct": round(100 * k["us_move_fair_already_there"] / (k["us_moves"] or 1), 1),
                "fair_mid_moves": int(k["fair_moves"]),
                "fair_move_pmus_already_there_pct": round(100 * k["fair_move_us_already_there"] / (k["fair_moves"] or 1), 1)}
        out[src] = res
    return out


if __name__ == "__main__":
    fam, rows = load(sys.argv[1])
    res = analyse(fam, rows)
    res["_markets"] = {f: sum(1 for s in rows if fam.get(s, ("?",))[0] == f) for f in {v[0] for v in fam.values()}}
    res["_frames"] = sum(len(v) for v in rows.values())
    print(json.dumps(res, indent=1))
    if len(sys.argv) > 2:
        json.dump(res, open(sys.argv[2], "w"), indent=1)
