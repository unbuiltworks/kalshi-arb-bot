"""Markdown tables from winwin_opportunity.json (REPLAY labels kept).

    python3 -I scripts/l5_sports_eval/winwin_tables.py \
        reports/evidence/sports_winwin_20261205/winwin_opportunity.json
"""
import json
import sys

ORDER = ["NBA", "NFL", "NHL", "CFB", "CBB", "tennis", "table-tennis", "props",
         "esports", "soccer"]


def fmt(v, p=3, sign=False):
    if v is None:
        return "–"
    if isinstance(v, float):
        return ("%+." if sign else "%.") .__add__("%df" % p) % v
    return str(v)


def main(fn):
    r = json.load(open(fn))
    cov = r["coverage"]
    print("### Coverage\n")
    print("| source | sport | markets | market-hours | samples | settled |")
    print("|---|---|---|---|---|---|")
    for k, v in cov.items():
        kind, sp = k.split("|")
        print("| %s | %s | %d | %.1f | %d | %d |" % (kind, sp, v["markets"],
                                                   v["hours"], v["samples"],
                                                   v["settled"]))
    for mode in ("taker", "maker"):
        print("\n### Entry = %s\n" % mode)
        print("| src | sport | H | entries / mkts | P(exec. taker WW) | mkts with any WW "
              "| P(maker <=0.99) | P(maker <=0.96) | med t to WW s | med / p90 open s "
              "| med lock c/ct | med best pair | hold c/ct | take-first-WW c/ct (t) "
              "| never-locked resid c/ct (n) |")
        print("|" + "---|" * 15)
        rows = []
        for g, row in r["by_source_sport_mode"].items():
            src, sp, m = g.split("|")
            if m != mode or sp not in ORDER:
                continue
            rows.append((src != "tape", ORDER.index(sp), src, sp, row))
        rows.append((False, -1, "tape", "ALL", r["tape_all_mode"]["tape|ALL|" + mode]))
        for _, _, src, sp, row in sorted(rows, key=lambda x: x[:2]):
            for H in ("300", "1800", "full"):
                x = row.get("h" + H)
                if not x:
                    continue
                print("| %s | %s | %s | %d / %d | %.2f | %d | %.2f | %.2f | %s | %s / %s "
                      "| %s | %s | %s | %s (%s) | %s (%d) |" % (
                          src, sp, H, x["n"], x["markets"], x["p_taker_ww"],
                          x["markets_with_any_taker_ww"], x["p_maker99"],
                          x["p_maker96"],
                          fmt(x["med_t_taker_s"], 0), fmt(x["med_open_s"], 0),
                          fmt(x["p90_open_s"], 0),
                          fmt(None if x["med_lock_ct"] is None
                              else 100 * x["med_lock_ct"], 1),
                          fmt(x["med_best_pair"], 3),
                          fmt(100 * x["replay_hold_ct"], 1, True),
                          fmt(100 * x["replay_take_first_ww_ct"], 1, True),
                          fmt(x["replay_take_first_ww_t"], 1),
                          fmt(None if x["never_locked_resid_ct"] is None
                              else 100 * x["never_locked_resid_ct"], 1, True),
                          x["never_locked_n"]))
    print("\n### Bot FILLs 14-30 Nov (production-log event series)\n")
    print("| sport | fills | with later quotes | markets | P(exec. taker WW ever) "
          "| P(maker <=0.96 ever) | med best pair | med t to WW s "
          "| never-WW settled n | median settle-px |")
    print("|" + "---|" * 10)
    for sp, v in r["bot_fills_14_30nov_evlog"].items():
        print("| %s | %d | %d | %d | %s | %s | %s | %s | %d | %s |" % (
            sp, v["fills"], v["fills_with_later_quotes"], v["markets"],
            fmt(v["p_taker_ww_ever"], 2), fmt(v["p_maker96_ever"], 2),
            fmt(v["med_best_pair"], 3), fmt(v["med_t_taker_ww_s"], 0),
            v["never_ww_settled_n"], fmt(v["never_ww_settle_minus_px"], 2, True)))


if __name__ == "__main__":
    main(sys.argv[1])
