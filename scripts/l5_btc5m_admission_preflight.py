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

With L5_BTC5M_INVENTORY_FIRST exactly "ON" in the lane variables, the inventory-first set of
tests/l5_btc5m_inventory_first_admission is run IN ADDITION (the if_* lines and INVENTORY_FIRST_SCENARIOS).
The six scenarios still run and still gate on every run's preflight, reservation refusals, post-only orders,
the campaign cap and each run's worst case within the window-loss limit. Their six capability lines are
REPLACED for this selector: each is printed with the if_* scenarios that gate in its place and passes only
when every one of them passes (that module says why; the unchanged classifier's verdict stays in --json and
gates nothing). The set handed in must also be one the mode accepts for arming (LANE_REFUSED_BY_THE_MODE names
the first variable it refuses). INVENTORY_FIRST_LANE_SHA256 is the sha256 of the canonical JSON of the lane
variables simulated plus the judged limits, and INVENTORY_FIRST_LANE_ALL_SHA256 that of every variable handed
in: quote them beside the commit a PASS is claimed for. Every if_* figure is a SCRIPTED SIMULATION. Without
the selector this script behaves exactly as before.

LANE_VARS.json is a flat JSON object of variables. With the selector it may also be the package tool's own
output (its "arm_set" is taken), and --service-vars FILE adds the standing service variables underneath it
(the package's value wins), so the run is made on the exact set that would be staged.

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
#: the executor's selector name (X.INVENTORY_FIRST_ENV; pinned by test). Same rule: exactly "ON" or nothing.
INVENTORY_FIRST_SELECTOR = "L5_BTC5M_INVENTORY_FIRST"
POSITION_CYCLE_SELECTOR = "L5_BTC5M_POSITION_CYCLE"


def _load(path, service=None):
    """`A.load_lane`, except that the package tool's output is read through its "arm_set" and an optional
    flat file of standing service variables is laid underneath. Refused unless the merged set carries the
    inventory-first or position-cycle selector: every other lane is read exactly as before."""
    with open(path) as fh:
        doc = json.load(fh)
    packaged = isinstance(doc, dict) and isinstance(doc.get("arm_set"), dict)
    if not packaged and service is None:
        return A.load_lane(path)
    top = doc["arm_set"] if packaged else doc
    if not isinstance(top, dict):
        raise ValueError("lane vars must be a JSON object")
    merged = dict(A.load_lane(service)) if service is not None else {}
    merged.update({str(k): ("" if v is None else str(v)) for k, v in top.items()})
    if not merged.get(INVENTORY_FIRST_SELECTOR) and merged.get(POSITION_CYCLE_SELECTOR) != "ON":
        raise ValueError("a package document or --service-vars is read only for %s" % INVENTORY_FIRST_SELECTOR)
    return merged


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
    ap.add_argument("--service-vars", help="standing service variables (flat JSON), under the lane's own; "
                                           "only for inventory-first or position-cycle packages")
    a = ap.parse_args(argv)
    try:
        lane = _load(a.lane_vars, a.service_vars)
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
    ifa = None
    if env.get(INVENTORY_FIRST_SELECTOR) == "ON":
        from tests import l5_btc5m_inventory_first_admission as ifa
        env = ifa.lane_env(env)
    elif env.get(POSITION_CYCLE_SELECTOR) == "ON":
        # Exclude only fixture defaults, never an explicit service setting.
        # This two-sided package must still pass the original six checks.
        from tests.l5_btc5m_inventory_first_admission import lane_env
        env = lane_env(env)
    rep = A.simulate_admission(env, conservative_headroom=a.conservative_headroom,
                               venue_headroom=a.venue_headroom)
    if ifa is not None:
        #: STRATEGY-SPECIFIC SET, selected only by the package's own selector (exactly "ON").
        ifa.extend(rep, env, conservative_headroom=a.conservative_headroom, venue_headroom=a.venue_headroom)
        from tests import l5_btc5m_independent_admission as IA
        if IA.selected(env):
            #: INDEPENDENT ACCUMULATION V1 SET, selected only by the lane's own seed parameters. It ADDS its
            #: scenarios; the legacy lines above ran and keep their verdicts in the report. A legacy failure
            #: stops gating only where IA.LEGACY_43 names the scenarios of this set that replace or cover it,
            #: every one of them passed, AND every reason the legacy line reports is one IA.LEGACY_EXPECTED
            #: lists for it. A line that passes today has no allowance: if it fails, it gates.
            IA.extend(rep, env)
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
        _rp = rep.get("inventory_first", {}).get("replaces", {})
        for c, v in rep["capabilities"].items():
            if c in _rp:
                #: REPLACED for this selector: the line gates on the scenarios named, not on the classifier
                print("  %-34s %s  REPLACED by %s: %s" % (c, _rp[c]["verdict"], "+".join(_rp[c]["replaced_by"]),
                                                          _rp[c]["why"]))
            else:
                print("  %-34s %s" % (c, v))
        for c, v in rep.get("inventory_first", {}).get("capabilities", {}).items():
            ln = rep["inventory_first"]["lines"][c]
            print("  %-34s %s  sends=%s cancels=%s fills=%s payoff=UP:%s,DOWN:%s worst=%s%s [%s]" % (
                c, v, ln.get("sends"), ln.get("cancels"), ln.get("fills"),
                (ln.get("payoff") or {}).get("UP"), (ln.get("payoff") or {}).get("DOWN"), ln.get("worst_case"),
                "".join(" %s=%s" % (k, ln[k]) for k in (
                    "risk_adding_sends", "peak_exposure_usd", "min_worst_case_usd", "max_one_sided_shares",
                    "scripted_loss_usd", "peak_held_floor", "settled_per_window", "campaign_stop",
                    "sends_per_window") if k in ln),
                ln.get("label")))
        _ia = rep.get("independent_accumulation") or {}
        for c, v in _ia.get("capabilities", {}).items():
            ln = _ia["lines"][c]
            print("  %-34s %s  sends=%s fills=%s payoff=UP:%s,DOWN:%s worst=%s [%s]" % (
                c, v, len(ln.get("sends") or ln.get("orders") or []), len(ln.get("fills") or []),
                ln.get("payoff_if_up_wins_usd"), ln.get("payoff_if_down_wins_usd"),
                ln.get("worst_modeled_downside_usd"), ln.get("label")))
        for c, row in (_ia.get("legacy_43") or {}).get("table", {}).items():
            print("  legacy %-27s %s -> %s" % (c, row["legacy"], row["outcome"]))
        for c, v in rep.get("simple_rules", {}).get("capabilities", {}).items():
            print("  %-34s %s" % (c, v))
        for n, v in rep["reservation_refusals"].items():
            print("  reservation refusals in %-16s %s" % (n, v))
        if "inventory_first" in rep:
            _ln = rep["inventory_first"].get("lane") or {}
            print("INVENTORY_FIRST_LANE_SHA256=%s (%s variables simulated + judged limits %s)" % (
                _ln.get("sha256"), _ln.get("variables"),
                " ".join("%s=%s" % (k, v) for k, v in sorted((_ln.get("limits") or {}).items()))))
            print("INVENTORY_FIRST_LANE_ALL_SHA256=%s (%s variables handed in)" % (
                _ln.get("all_sha256"), _ln.get("all_variables")))
            #: the taker recovery fill cannot be shown for a mode with no taker; `--require-recovery-fill`
            #: still fails such a lane
            print("SIMULATED_STRANDED_RECOVERY_FILL=NOT_APPLICABLE (no taker in this mode; see the lines that "
                  "replace b_stranded_recovery)")
        else:
            print("SIMULATED_STRANDED_RECOVERY_FILL=%s" % (
                "VERIFIED" if recovery.get("ok") is True else "UNPROVEN"))
        if "simple_rules" in rep:
            sr = rep["simple_rules"]
            print("SIMPLE_RULES_SCENARIOS=%s%s" % ("PASS" if sr["ok"] else "FAIL",
                                                   "" if sr["ok"] else " " + ",".join(sr["failures"])))
        if _ia:
            print("INDEPENDENT_ACCUMULATION_SCENARIOS=%s%s (%s)" % (
                "PASS" if _ia["ok"] else "FAIL", "" if _ia["ok"] else " " + ",".join(_ia["failures"]),
                _ia.get("label")))
            print("LEGACY_LINES_STILL_GATING=%s" % (",".join(_ia["legacy_43"]["still_gating"]) or "none"))
        if "inventory_first" in rep:
            fi = rep["inventory_first"]
            print("INVENTORY_FIRST_SCENARIOS=%s%s" % ("PASS" if fi["ok"] else "FAIL",
                                                     "" if fi["ok"] else " " + ",".join(fi["failures"])))
        print("ADMISSION_PREFLIGHT=%s%s" % ("PASS" if rep["ok"] else "FAIL",
                                            "" if rep["ok"] else " " + ",".join(rep["failures"])))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
