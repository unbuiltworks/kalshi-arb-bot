#!/usr/bin/env python3
"""CLI: offline capacity / per-arm report from L5_BTC5M_* log lines.

  python scripts/l5_btc5m_capacity_report.py LOG [LOG...] \
      [--outcomes outcomes.json] [--campaign ID] [--group-by ARM ...] \
      [--json out.json] [--sanitize-to fixture.log]

outcomes.json: {"<market>": "UP"|"DOWN"|"unknown"}.  NO ORDERS, NO NETWORK.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import l5_btc5m_capacity_report as cr  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", nargs="+")
    ap.add_argument("--outcomes")
    ap.add_argument("--campaign")
    ap.add_argument("--group-by", nargs="*", default=[
        "ALL", "open_offset_arm", "cell:OPEN.A", "cell:OPEN.B", "cell:EXTEND.A",
        "cell:EXTEND.B", "cell:COMPLETE.A", "cell:COMPLETE.B"])
    ap.add_argument("--json")
    ap.add_argument("--sanitize-to")
    a = ap.parse_args(argv)
    lines = []
    for p in a.logs:
        with open(p) as fh:
            lines += cr.load_lines(fh.read())
    recs = list(cr.iter_records(lines))
    if a.sanitize_to:
        with open(a.sanitize_to, "w") as fh:
            for lab, r in recs:
                fh.write(f"{lab} {json.dumps(cr.sanitize(lab, r), sort_keys=True)}\n")
    outcomes = {}
    if a.outcomes:
        with open(a.outcomes) as fh:
            outcomes = {k: v for k, v in json.load(fh).items() if str(v).upper() in cr.SIDES}
    wins = cr.build_windows(recs, campaign=a.campaign)
    rep = cr.report(wins, outcomes)
    sys.stdout.write(cr.render_markdown(rep, a.group_by))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(rep, fh, default=str, indent=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
