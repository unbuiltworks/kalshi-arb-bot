"""Render tests/test_l5_btc5m_cycle_guard_replay.py output (SIMULATED / REPLAY; no fill-model parity with live).

Usage: python3 render_replay.py RESULTS.json [RESULTS.json ...]   (later files override earlier per window)"""
from __future__ import annotations

import json
import sys
from decimal import Decimal as D

ARMS = ("OFF", "LATE_60", "LATE_90", "LATE_120", "LATE_150", "ADAPTIVE")
MODELS = ("TOUCH", "THROUGH2", "NEAR1", "PARTIAL")


def main(paths):
    res, wins, skipped = {}, {}, {}
    for p in paths:
        with open(p) as fh:
            doc = json.load(fh)
        res.update(doc["results"])
        wins.update(doc.get("windows") or {})
        skipped.update(doc.get("skipped") or {})
    out = []
    out.append("### Aggregate over %d replayed windows (SIMULATED / REPLAY)\n" % len(res))
    out.append("| fill model | arm | completed cycles | sum final floor | sum payoff at last-book proxy | "
               "windows ending one-legged | windows where arm differs from OFF | guard-refused windows |")
    out.append("|---|---|---|---|---|---|---|---|")
    for m in MODELS:
        for a in ARMS:
            cyc = flo = prx = 0
            one = diff = refw = 0
            n = 0
            for mk, r in sorted(res.items()):
                x = (r.get(m) or {}).get(a)
                o = (r.get(m) or {}).get("OFF")
                if not x:
                    continue
                n += 1
                cyc += x["completed_cycles"]
                flo += D(x["final_floor"])
                prx += D(x["payoff_at_proxy"])
                one += bool(x["one_legged_final"])
                refw += bool(x["guard_refusals"])
                diff += bool(o and (x["payoff"] != o["payoff"]))
            out.append("| %s | %s | %d | %+.4f | %+.4f | %d/%d | %d | %d |" % (m, a, cyc, flo, prx, one, n, diff, refw))
    out.append("\n### Per window\n")
    out.append("| window | books (t first-last) | fill model | arm | cycles | payoff if UP / DOWN | final floor | "
               "floor high-water (t) | proxy outcome: payoff | filled / matched | first guard refusal |")
    out.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for mk, r in sorted(res.items()):
        w = wins.get(mk) or {}
        for m in MODELS:
            for a in ARMS:
                x = (r.get(m) or {}).get(a)
                if not x:
                    continue
                g = x["guard_refusals"]
                out.append("| %s | %s (%s-%s) | %s | %s | %d | %s / %s | %s | %s (%s) | %s: %s | %s / %s | %s |" % (
                    mk[-5:], w.get("books"), w.get("t_first"), w.get("t_last"), m, a, x["completed_cycles"],
                    x["payoff"]["UP"], x["payoff"]["DOWN"], x["final_floor"], x["floor_high_water"],
                    x["floor_high_water_t"], x["outcome_proxy"], x["payoff_at_proxy"], x["filled_qty"],
                    x["matched_qty"], ("t=%s %s" % (g[0]["t"], g[0]["why"].split(":")[-1])) if g else "-"))
    if skipped:
        out.append("\nSkipped (fewer than 10 two-sided books, or first book after t=30 s): " +
                   ", ".join("%s (%s)" % (k[-5:], v) for k, v in sorted(skipped.items())))
    print("\n".join(out))


if __name__ == "__main__":
    main(sys.argv[1:])
