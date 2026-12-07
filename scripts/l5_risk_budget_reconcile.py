"""Recompute the historical loss figures from their components.

Exit 1 (loudly) on any mismatch. Exit 0 still means NOT FINAL: the
report lists what must be verified against venue data. Offline only.
"""
from __future__ import annotations

import json
import sys

from src import l5_risk_budget_history as H


def main() -> int:
    rep = H.report()
    print(json.dumps(rep, indent=2, sort_keys=True, default=str))
    if rep["mismatches"]:
        print("HISTORICAL_RECONCILIATION_MISMATCH: %d" % len(rep["mismatches"]),
              file=sys.stderr)
        return 1
    print("components consistent; NOT FINAL -- see needs_venue_verification",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
