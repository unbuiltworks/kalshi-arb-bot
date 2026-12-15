"""Render the late-cycle guard comparison table from the $L5_CPG_OUT JSON of
tests/test_l5_btc5m_cycle_profit_guard_e2e.py. SIMULATED; mechanism only.

usage: python3 analysis/l5/btc5m/late_cycle_guard/render.py results.json > table.md"""
import json
import sys
from decimal import Decimal as D

ARMS = ["ON", "ON+G_SINGLE_LEG", "ON+G_LATE", "ON+G_BOTH", "ON+G_LATE_120", "ON+G_LATE_150"]
LABEL = {"a_quiet_balanced": "(a) quiet balanced open", "b_one_sided_open": "(b) one-sided open fill",
         "c_partial_open": "(c) partial fill on one leg", "d_one_way": "(d) one-way against unfilled leg",
         "e_reversal": "(e) reversal mid-window", "f_falling_complement": "(f) falling complementary prices",
         "g_late_completion": "(g) late-window completion", "h_1425z_cap": "(h) 1425z cap reproduction",
         "i_presend_pda_off_gap": "(i) touch moves in gap, PDA off",
         "i_presend_pda_on_gap": "(i) touch moves in gap, PDA on",
         "i_presend_pda_off_before": "(i) moved before pre-send read, PDA off",
         "i_presend_pda_on_before": "(i) moved before pre-send read, PDA on"}


def main(path):
    r = json.load(open(path))
    print("| scenario | arm | completed cycles | payoff if UP / if DOWN | floor high-water (t s) | final floor "
          "| filled UP+DOWN (lost vs ON) | matched (lost vs ON) | guard refusals (first t, reason) |")
    print("|---|---|---|---|---|---|---|---|---|")
    for name in LABEL:
        if name not in r:
            continue
        base = r[name]["ON"]
        for arm in ARMS:
            m = r[name].get(arm)
            if m is None:
                continue
            lost_f = D(base["filled_qty"]) - D(m["filled_qty"])
            lost_m = D(base["matched_qty"]) - D(m["matched_qty"])
            ref = m["guard_refusals"]
            rs = "%d (t=%s, %s)" % (len(ref), ref[0]["t"], ref[0]["why"].split(":", 1)[1]) if ref else "0"
            hw = "%s (%s)" % (m["floor_high_water"], m["floor_high_water_t"]) if m["floor_high_water_t"] \
                is not None else m["floor_high_water"]
            print("| %s | %s | %d | %s / %s | %s | %s | %s (%s) | %s (%s) | %s |" % (
                LABEL[name], arm, m["completed_cycles"], m["payoff"]["UP"], m["payoff"]["DOWN"], hw,
                m["final_floor"], m["filled_qty"], lost_f, m["matched_qty"], lost_m, rs))


if __name__ == "__main__":
    main(sys.argv[1])
