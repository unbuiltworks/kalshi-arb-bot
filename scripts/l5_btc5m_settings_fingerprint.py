#!/usr/bin/env python3
"""BTC5m settings fingerprint, OFFLINE: what the lane's boot line will carry for a package.

    python3 scripts/l5_btc5m_settings_fingerprint.py PACKAGE [--service-vars FILE] [--deployed FILE]

REPORTING ONLY. No network, no venue, nothing armed, nothing written. HASHES, COUNTS AND NAMES ONLY: no
variable value is ever printed.

PACKAGE and --service-vars are read exactly as scripts/l5_btc5m_admission_preflight.py reads them (the same
loader), and every digest is computed by the one shared function the preflight and the lane both call
(the SETTINGS FINGERPRINT section of src/l5_btc5m_stage_limits.py). Printed (JSON):

  preflight        INVENTORY_FIRST_LANE_SHA256 / INVENTORY_FIRST_LANE_ALL_SHA256 for that file, with the
                   variable counts the preflight prints next to them
  lane_will_log    the payload of the lane's L5_BTC5M_SETTINGS_FINGERPRINT boot line WHEN THE LANE'S
                   IN-SCOPE VARIABLES ARE EXACTLY THIS FILE (sha256, all_sha256, counts, names_sha256,
                   and the `empty_absent` block for a platform that does not pass empty variables on)
  equal_to_preflight   whether the two agree (they do unless the file carries a variable outside the lane's
                   scope: `package_names_out_of_scope`, names only)
  deployed         only with --deployed FILE (a flat JSON object: the service's RESOLVED variables as the
                   platform exports them): the line the lane logs for that set, and -- names only -- how it
                   relates to the package (absent, another value, in scope but not in the package)

Exit status 0 when the file was read; 2 when it could not be.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from src import l5_btc5m_stage_limits as FP  # noqa: E402


def _flat(path):
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if isinstance(doc, dict) and isinstance(doc.get("arm_set"), dict):
        doc = doc["arm_set"]
    if not isinstance(doc, dict):
        raise ValueError("variables must be a JSON object")
    return {str(k): ("" if v is None else str(v)) for k, v in doc.items()}


def report(package, service=None, deployed=None):
    """The document this tool prints. `package` / `service`: paths, read by the preflight's own loader."""
    from scripts import l5_btc5m_admission_preflight as PF
    env = PF._load(package, service)                                                     # noqa: SLF001
    dg = FP.lane_digest(env)
    line = FP.boot_line(env)
    out = {"event": FP.FINGERPRINT_EVENT,
           "preflight": {"INVENTORY_FIRST_LANE_SHA256": dg["sha256"], "variables": dg["variables"],
                         "INVENTORY_FIRST_LANE_ALL_SHA256": dg["all_sha256"],
                         "all_variables": dg["all_variables"]},
           "lane_will_log": line,
           "equal_to_preflight": (line.get("sha256") == dg["sha256"]
                                  and line.get("all_sha256") == dg["all_sha256"]),
           "package_names_out_of_scope": sorted(k for k in env if not FP.in_scope(k)),
           "values_printed": False}
    if deployed is not None:
        dep = _flat(deployed)
        out["deployed"] = dict(FP.fingerprint_compare(env, dep), lane_will_log=FP.boot_line(dep))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="BTC5m settings fingerprint for a package (offline; no values)")
    ap.add_argument("package")
    ap.add_argument("--service-vars", default=None)
    ap.add_argument("--deployed", default=None)
    a = ap.parse_args(argv)
    try:
        doc = report(a.package, a.service_vars, a.deployed)
    except (OSError, ValueError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": type(exc).__name__}))
        return 2
    print(json.dumps(doc, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
