"""Per-second post-fill facts for every one-legged opening of the baseline (OFFLINE; SIMULATED).
python postfill.py <replay dir>  ->  JSON. Reads the recorded windows through open_admission_v2/recorded.py."""
from __future__ import annotations

import glob
import json
import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "open_admission_v2"))
import recorded as R  # noqa: E402

CACHE = os.environ.get("L5_OA2_CACHE", "/tmp/claude-0/s/528723647497/scratchpad/oa2/rec.pkl")
FEE = 0.11


def allin(a, la, q=0.5):
    fee = math.ceil(FEE * q * la * (1 - la) * 100 - 1e-9) / 100.0      # rounded up to the cent per order
    return a + la + fee / q


def main():
    ws = R.load(os.environ.get("L5_OA2_DATA", ""), CACHE)
    rows = []
    for fn in glob.glob(os.path.join(sys.argv[1], "replay_*.jsonl")):
        for line in open(fn):
            r = json.loads(line)
            if r["cfg"] == "P0_BASE" and not r.get("error"):
                rows.append(r)
    out = {"one_leg": [], "by_open_t": {}}
    for r in sorted(rows, key=lambda x: (x["model"], x["slug"])):
        if r["opened"]:
            k = "%s|open_t<=10" % r["model"] if float(r["open_t"]) <= 10 else "%s|open_t>10" % r["model"]
            d = out["by_open_t"].setdefault(k, {"opened": 0, "two_sided": 0, "one_leg": 0, "unfilled": 0, "net": 0.0})
            d["opened"] += 1
            d["two_sided"] += bool(r["init_complete"])
            d["one_leg"] += bool(r["init_one_leg"])
            d["unfilled"] += (not r["init_complete"] and not r["init_one_leg"])
            d["net"] = round(d["net"] + float(r["net"] or 0), 4)
        if not r["init_one_leg"]:
            continue
        w = ws[r["slug"]]
        hv = [o for o in r["orders"] if float(o["filled"] or 0) > 0][0]
        heavy, a = hv["side"], float(hv["price"])
        light = "DOWN" if heavy == "UP" else "UP"
        lp = next(float(o["price"]) for o in r["orders"] if o["side"] == light and o["kind"] == "MH_OPEN")
        t_step = float(hv["first_fill_t"])
        t_open = float(r["open_t"])
        cap = math.floor((0.98 - a) * 100 + 1e-9) / 100.0
        # exact second the heavy leg was first traded through (after placement + 1 s)
        t_thr = None
        for x in w["trades"]:
            if x[0] <= t_open + 1:
                continue
            up_px = x[1]
            if (heavy == "UP" and up_px < a - 1e-9) or (heavy == "DOWN" and up_px > 1 - a + 1e-9):
                t_thr = round(x[0], 1)
                break

        def la_at(s):
            bk = w["book"][s]
            if not R.two_sided(bk):
                return None
            return round(1 - bk[0], 2) if light == "DOWN" else bk[1]
        la_open = la_at(int(t_open))
        la_step = la_at(int(t_step))
        best = None
        t_taker_ok = None
        for s in range(int(t_step), 286):
            la = la_at(s)
            if la is None:
                continue
            ai = allin(a, la)
            if best is None or ai < best[0]:
                best = (round(ai, 4), s, la)
            if t_taker_ok is None and ai <= 0.98 + 1e-9 and 0.5 * (ai - 1) <= 0.10:
                t_taker_ok = s
        # a resting maker light bid at the cap price (all-in pair 0.98, no fee): first trade strictly through it
        t_maker_cap = None
        t_maker_orig = None
        for x in w["trades"]:
            if x[0] <= t_step:
                continue
            lpx = x[1] if light == "UP" else round(1 - x[1], 2)
            if t_maker_cap is None and lpx < cap - 1e-9:
                t_maker_cap = round(x[0], 1)
            if t_maker_orig is None and lpx < lp - 1e-9:
                t_maker_orig = round(x[0], 1)
        out["one_leg"].append({
            "slug": r["slug"][-17:], "model": r["model"], "open_t": t_open, "heavy": heavy, "heavy_px": a,
            "light_px": lp, "pair_px": round(a + lp, 2), "t_heavy_through": t_thr, "t_fill_seen": t_step,
            "light_ask_at_open": la_open, "light_ask_at_fill": la_step,
            "light_move_ticks": None if la_open is None or la_step is None else int(round((la_step - la_open) * 100)),
            "cap_px": cap, "all_in_at_fill": None if la_step is None else round(allin(a, la_step), 4),
            "best_all_in": best, "t_taker_within_0.98": t_taker_ok, "t_maker_at_cap_px": t_maker_cap,
            "t_maker_at_open_px": t_maker_orig, "outcome": r["outcome"], "net": float(r["net"]),
            "net_if_completed_at_fill": None if la_step is None else round(-0.5 * (allin(a, la_step) - 1), 4)})
    json.dump(out, sys.stdout, indent=1)


if __name__ == "__main__":
    main()
