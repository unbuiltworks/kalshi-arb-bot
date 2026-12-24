#!/usr/bin/env python3
"""BTC5m ADMISSION PREFLIGHT (offline; reads nothing live, arms nothing, changes nothing).

Drives the production runner / executor / Win-Win seed with a lane variable set against a simulated venue and
a fake account record (tests/l5_btc5m_admission_check) and exits NONZERO unless the strategy can, through every
admission gate up to the venue POST: (a) place both opening orders, (b) recover a stranded opening (taker
recovery within the allowance), (c) accumulate the falling side, (d) buy the complement, (e) pivot/rebalance
on a reversal, (f) keep accumulating after rebalancing -- with no shared-reservation refusal of its own
orders -- and the campaign loss cap is <= the conservative lifetime headroom given.

  python scripts/l5_btc5m_admission_preflight.py LANE_VARS.json --conservative-headroom 0.7604 \\
      [--venue-headroom 20.7] [--propose-open-qty 0.5 [--scaled] [--write-proposed OUT.json]] [--json]

With L5_BTC5M_SIMPLE_RULES exactly "ON" in the lane variables, the strategy-specific scenarios of
tests/l5_btc5m_simple_rules_admission are run IN ADDITION (the sr_* lines and SIMPLE_RULES_SCENARIOS); the
package is admitted only if both sets pass. Without it this script behaves exactly as before.

Exit codes: 0 admitted, 1 not admitted, 2 usage / unreadable input / a limit would be raised.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from tests import l5_btc5m_admission_check as A  # noqa: E402

#: the executor's selector name (X.SIMPLE_RULES_ENV; pinned by test). Absent or anything but exactly "ON":
#: nothing below this name is imported or run and the output is what it was before the set existed.
SIMPLE_RULES_SELECTOR = "L5_BTC5M_SIMPLE_RULES"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="BTC5m admission preflight (offline)")
    ap.add_argument("--require-recovery-fill", action="store_true",
                    help="additionally require reconciled simulated stranded recovery")
    ap.add_argument("lane_vars")
    ap.add_argument("--conservative-headroom", required=True)
    ap.add_argument("--venue-headroom", default="20.7")
    ap.add_argument("--propose-open-qty")
    ap.add_argument("--scaled", action="store_true")
    ap.add_argument("--write-proposed")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        lane = A.load_lane(a.lane_vars)
        A.D(str(a.conservative_headroom))
    except Exception as exc:                                   # noqa: BLE001
        print("UNREADABLE: %s" % exc, file=sys.stderr)
        return 2
    env = lane
    if a.propose_open_qty:
        env = A.proposed(lane, a.propose_open_qty, scaled=a.scaled)
        raised = A.limits_not_raised(lane, env)
        if raised:
            print("REFUSED: the proposal would raise %s" % raised, file=sys.stderr)
            return 2
        if a.write_proposed:
            with open(a.write_proposed, "w") as fh:
                json.dump(env, fh, indent=1, sort_keys=True)
    rep = A.simulate_admission(env, conservative_headroom=a.conservative_headroom,
                               venue_headroom=a.venue_headroom)
    if env.get(SIMPLE_RULES_SELECTOR) == "ON":
        #: STRATEGY-SPECIFIC SET, selected only by the package's own selector (exactly "ON"). It ADDS scenarios
        #: and failures to the report; the six scenarios above ran and are judged exactly as without it.
        from tests import l5_btc5m_simple_rules_admission as SRA
        SRA.extend(rep, env, conservative_headroom=a.conservative_headroom, venue_headroom=a.venue_headroom)
    recovery = rep["runs"].get("stranded_mild", {}).get("recovery_check", {})
    if a.require_recovery_fill and recovery.get("ok") is not True:
        rep["failures"].append("STRANDED_RECOVERY_FILL_UNPROVEN")
        rep["ok"] = False
    if a.json:
        print(json.dumps(rep, default=str, indent=1))
    else:
        print("open_qty=%s campaign_cap=%s conservative_headroom=%s" % (
            rep["open_qty"], rep["campaign_cap_usd"], rep["conservative_headroom_usd"]))
        for c, v in rep["capabilities"].items():
            print("  %-34s %s" % (c, v))
        for c, v in rep.get("simple_rules", {}).get("capabilities", {}).items():
            print("  %-34s %s" % (c, v))
        for n, v in rep["reservation_refusals"].items():
            print("  reservation refusals in %-16s %s" % (n, v))
        print("SIMULATED_STRANDED_RECOVERY_FILL=%s" % (
            "VERIFIED" if recovery.get("ok") is True else "UNPROVEN"))
        if "simple_rules" in rep:
            sr = rep["simple_rules"]
            print("SIMPLE_RULES_SCENARIOS=%s%s" % ("PASS" if sr["ok"] else "FAIL",
                                                   "" if sr["ok"] else " " + ",".join(sr["failures"])))
        print("ADMISSION_PREFLIGHT=%s%s" % ("PASS" if rep["ok"] else "FAIL",
                                            "" if rep["ok"] else " " + ",".join(rep["failures"])))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
