"""Markdown tables for CORE_ACQUISITION.md (OFFLINE; SIMULATED). python core_tables.py <core.json> <controller dir>"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aggregate as AG  # noqa: E402
from core_acquisition import boot  # noqa: E402


def f(x, n=2):
    return "-" if x is None else ("%%.%df" % n) % x


def core_table(d, q, model, tag):
    out = ["| method | two-sided / one-leg (of 71) | pair cost c: mean / median / p90 / max | taker orders / fees | "
           "pairs over 0.98 with a taker leg | max loss of one core | max one-leg $ | net per 91 (se) | "
           "diff vs A (se) | H1 / H2 diff | worst window | net, fees rounded up |", "|" + "---|" * 12]
    for k, v in d["core"].items():
        qq, m, t, name = k.split("|")
        if qq != "q%s" % q or m != model or t != tag:
            continue
        out.append("| %s | %d / %d | %s / %s / %s / %s | %d / %s | %d | %s | %s | %s (%s) | %s (%s) | %s / %s | %s | %s |" % (
            name, v["two_sided"], v["one_leg"], f(v["pair_mean_c"], 1), f(v["pair_med_c"], 0), f(v["pair_p90_c"], 0),
            f(v["pair_max_c"], 0), v["taker_orders"], f(v["taker_fees"]), v["pair_over_098"],
            f(v["max_core_loss_usd"], 3), f(v["max_one_leg_usd"], 3), f(v["net"], 3), f(v["se"]), f(v["diff"], 3),
            f(v["diff_se"]), f(v["h1_diff"]), f(v["h2_diff"]), f(v["worst"], 3), f(v["net_feeup"], 3)))
    return "\n".join(out)


def quote_table(d, scope, model, pick=None):
    out = ["| k | clip | rule | arm | net per 91 (se) | core net | accumulation (se) | H1 / H2 accum | worst window | "
           "maker fills / qty | taker qty / fees | mean matched pairs | avg matched pair cost c | "
           "unmatched qty / its result | max cost held |", "|" + "---|" * 15]
    for k, v in d["quote"].items():
        sc, m, kk, qc, rule, arm = k.split("|")
        if sc != scope or m != model or (pick and not pick(kk, qc, rule, arm)):
            continue
        out.append("| %s | %s | %s | %s | %s (%s) | %s | %s (%s) | %s / %s | %s | %d / %s | %s / %s | %s | %s | %s / %s | %s |" % (
            kk[1:], qc[1:], rule, arm, f(v["net"], 3), f(v["se"]), f(v["core_net"], 3), f(v["accum"], 3),
            f(v["accum_se"]), f(v["accum_h1"]), f(v["accum_h2"]), f(v["worst"], 3), v["maker_fills"],
            f(v["maker_qty"], 1), f(v["taker_qty"], 1), f(v["taker_fees"]), f(v["matched_mean"]),
            f(v["pair_cost_mean_c"], 1), f(v["unmatched_qty"], 1), f(v["unmatched_result"]), f(v["max_cost"])))
    return "\n".join(out)


def adverse_table(d, key):
    out = ["| fills | n | mean price c | win rate | settlement - price, c per share (se) |", "|---|---|---|---|---|"]
    for k, v in d["adverse"][key].items():
        out.append("| %s | %d | %s | %s | %s (%s) |" % (k, v["n"], f(v["mean_px_c"], 1), f(v["win_rate"], 3),
                                                      f(v["edge_c"], 1), f(v["se_c"], 1)))
    return "\n".join(out)


def controller_tables(rdir):
    rows = AG.load(rdir)
    slugs = sorted({k[2] for k in rows})
    h = 45
    out = ["| arm | recovery cap | fill | opened | two-sided | one-leg | taker windows / fees | net per 91 (se) | "
           "vs same arm at 0.98 (se) | H1 / H2 | planner - opening-only at this cap (se) | H1 / H2 | worst |",
           "|" + "---|" * 13]

    def net(c, m, s):
        r = rows.get((c, m, s))
        return None if r is None or r.get("error") else float(r["net"] or 0)

    def diff(c1, c2, m):
        v = [(net(c1, m, s), net(c2, m, s)) for s in slugs]
        if any(a is None or b is None for a, b in v):
            return None
        dd = [a - b for a, b in v]
        return sum(dd), boot(dd), sum(dd[:h]), sum(dd[h:])
    cfgs = sorted({k[0] for k in rows})
    for arm in ("O", "WD", "W05", "WMAX"):
        for c in [x for x in cfgs if x.split("|")[0] == arm]:
            cap = c.split("|")[1]
            for m in ("THROUGH_L1", "QUEUE_L1", "THROUGH", "QUEUE"):
                if (c, m, slugs[0]) not in rows:
                    continue
                sm = AG.summary(rows, c, m, slugs, c)
                d1 = diff(c, "%s|0.98" % arm, m)
                d2 = diff(c, "O|%s" % cap, m) if arm != "O" else None
                out.append("| %s | %s | %s | %d | %d | %d | %d / %s | %s (%s) | %s | %s | %s | %s | %s |" % (
                    arm, cap, m, sm["opened"], sm["two_sided"], sm["one_leg"], sm["taker_windows"],
                    f(sm["taker_fees"]), f(sm["net"], 3), f(sm["se"]),
                    "-" if d1 is None else "%s (%s)" % (f(d1[0], 3), f(d1[1])),
                    "-" if d1 is None else "%s / %s" % (f(d1[2]), f(d1[3])),
                    "-" if d2 is None else "%s (%s)" % (f(d2[0], 3), f(d2[1])),
                    "-" if d2 is None else "%s / %s" % (f(d2[2]), f(d2[3])), f(sm["worst"], 3)))
    return "\n".join(out)


def main():
    d = json.load(open(sys.argv[1]))
    P = print
    P("### T1. Core methods, 0.50 shares a side, REAL execution, 5 s decision step, maker fills THROUGH\n")
    P(core_table(d, 0.5, "THROUGH", "REAL"))
    P("\n### T2. Same, maker fills QUEUE\n")
    P(core_table(d, 0.5, "QUEUE", "REAL"))
    P("\n### T3. Sensitivity: IDEAL execution (no latency, no slippage), THROUGH\n")
    P(core_table(d, 0.5, "THROUGH", "IDEAL"))
    P("\n### T4. Sensitivity: taker decisions every second (REAL_1s), THROUGH\n")
    P(core_table(d, 0.5, "THROUGH", "REAL_1s"))
    P("\n### T5. Depth realism only: 5 shares a side, REAL, THROUGH (dollar columns are for 5 shares; no limit admits this size)\n")
    P(core_table(d, 5.0, "THROUGH", "REAL"))
    P("\n### T6. Break-even inputs from method A (0.50 core)\n")
    P("| fill / execution | A net per 91 | A one-legged | one-leg loss per share | completing beats staying one-legged up to (observed) | always-two-sided core matches A at |")
    P("|---|---|---|---|---|---|")
    for k, v in d["breakeven"].items():
        P("| %s | %s | %d | %s | %s | %s |" % (k, f(v["A_net"], 3), v["A_one_leg"], f(v["one_leg_loss_per_share"], 3),
                                             f(v["complete_beats_one_leg_up_to"], 3),
                                             f(v["two_sided_always_matches_A_at"], 4)))
    if len(sys.argv) > 2:
        P("\n### T7. Production controller replay: recovery cap x accumulation setting\n")
        P(controller_tables(sys.argv[2]))
    for model in ("THROUGH", "QUEUE"):
        P("\n### T8-%s. C4 / C5 census model, core in the 71 opened windows, k = 2, maker fills %s\n" % (model, model))
        P(quote_table(d, "OPENED71", model, lambda kk, qc, rule, arm: kk == "k2"))
    P("\n### T9. C4 only (no taker), every k and clip, THROUGH, 71 opened windows\n")
    P(quote_table(d, "OPENED71", "THROUGH", lambda kk, qc, rule, arm: arm == "C4"))
    P("\n### T10. C4 only, core in every window (ALL91), THROUGH\n")
    P(quote_table(d, "ALL91", "THROUGH", lambda kk, qc, rule, arm: arm == "C4"))
    q = d["quote"]
    for scope in ("OPENED71", "ALL91"):
        for model in ("THROUGH", "QUEUE"):
            xs = [(v["accum"], v["accum_se"], k) for k, v in q.items() if k.startswith("%s|%s|" % (scope, model))]
            pos = [x for x in xs if x[0] > x[1]]
            P("\n%s %s: %d arms; accumulation min %s (%s), max %s (%s); arms positive by more than 1 se: %d; "
              "arms with whole-window net > 0: %d" % (
                  scope, model, len(xs), f(min(xs)[0], 3), min(xs)[2], f(max(xs)[0], 3), max(xs)[2], len(pos),
                  sum(1 for k, v in q.items() if k.startswith("%s|%s|" % (scope, model)) and v["net"] > 0)))
    for key in ("OPENED71|THROUGH|k1", "OPENED71|THROUGH|k2", "OPENED71|THROUGH|k3", "OPENED71|QUEUE|k2"):
        P("\n### T11. Adverse selection of C4 maker fills (R0, clip 0.50), %s\n" % key)
        P(adverse_table(d, key))
    b = {}
    for k, v in q.items():
        for kk, n in v["blocked"].items():
            b[kk] = b.get(kk, 0) + n
    P("\nQuote refusals summed over every C4/C5 arm (steps x sides): %s" % json.dumps(b, sort_keys=True))


if __name__ == "__main__":
    main()
