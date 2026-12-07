#!/usr/bin/env python3
"""OFFLINE rehearsal of venue-cash-measured-20261207 on a BYTE COPY of the
production $L5_LIVE_ROOT/inventory.json (durable root /data/l5-live-20261012z).

Never touches the given file: it is copied into a fresh temp directory and
only the copy is loaded. No transport, no network, no venue call: the cash
read is simulated at 293.4641 through the real Runner.refresh_available_cash,
and the attestation pass runs with transport=None (repair step only).

Usage:
    python scripts/l5_rehearse_venue_cash_rebase_v2.py /path/to/inventory.json \
        [--passes 5] [--boots 3]
Exit 0 only when every expectation holds.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import shutil
import sys
import tempfile
import types
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from src import l5_live_execution as LX            # noqa: E402
from src import l5_pmus_live_runner as R           # noqa: E402
from src import l5_venue_cost_attestation as VCA   # noqa: E402

CASH = D("293.4641")
EXPECT = D("-74.2515")
FIVE = ["aec-cbb-duke-uconn-2026-11-25", "aec-nhl-veg-edm-2026-11-24",
        "aec-atp-radtur-andche-2026-11-30", "aec-cs2-nti-dnt-2026-12-01",
        "aec-testcr-afg-zim-2026-11-13"]


class _T:
    def account(self):
        return {"balances": [{"currentBalance": float(CASH),
                              "buyingPower": float(CASH)}]}


def _runner(store):
    class Shell:
        available_cash_usd = None
        available_cash_t = None
        executor = None
    r = Shell()
    r.store = store
    for n in ("refresh_available_cash", "recycle_wants_fresh_cash",
              "confirm_recycled_cash"):
        setattr(r, n, types.MethodType(getattr(R.Runner, n), r))
    return r


def snapshot(s):
    recs = [r for r in (s.state.get("cost_basis_corrections") or [])
            if isinstance(r, dict)]
    book = (s.state.get(s.VENUE_ATTEST_STATE_KEY) or {}).get("markets") or {}
    lb = s.lifetime_basis() or {}
    ub = s.unresolved_bound() or {}
    rows = s.state.get("retired_markets") or {}
    return {
        "realized_total": str(s.realized_today()),
        "lines": {k: str(v) for k, v in s.realized_lines().items()
                  if k.startswith("realized_")},
        "rebase_ids": [r.get("id") for r in
                       s.state.get("accounting_rebase_log") or []],
        "lifetime_basis": {k: lb.get(k) for k in (
            "reconciled", "rows", "rebased_at_utc", "cash_read_utc",
            "lifetime_realized_usd")},
        "unresolved_bound_count": ub.get("count"),
        "corrections_by_kind": dict(collections.Counter(
            str(r.get("kind")) for r in recs)),
        "corrections_reversed": sum(
            1 for r in recs if r.get("reversed_inside_cash_anchor")),
        "attest_status": dict(collections.Counter(
            str((v or {}).get("status")) for v in book.values())),
        "attest_reasons_round_trip_before_rebase": sum(
            1 for v in book.values() if (v or {}).get("last_reason")
            == "ROUND_TRIP:SETTLED_BEFORE_THE_LAST_REBASE"),
        "five": {m: {"pnl": (rows.get(m) or {}).get("settlement_pnl"),
                     "prov": (rows.get(m) or {}).get("pnl_provenance")}
                 for m in FIVE},
        "day_realized": str(s.realized_current_utc_day()),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("inventory")
    ap.add_argument("--passes", type=int, default=5)
    ap.add_argument("--boots", type=int, default=3)
    a = ap.parse_args()
    src = os.path.abspath(a.inventory)
    raw = open(src, "rb").read()
    print("source sha256", hashlib.sha256(raw).hexdigest(), len(raw), "bytes")
    work = tempfile.mkdtemp(prefix="l5-rehearsal-")
    path = os.path.join(work, "inventory.json")
    shutil.copyfile(src, path)
    os.environ["L5_LIVE_ROOT"] = work
    s = LX.InventoryStore(path)
    before = snapshot(s)
    print("BEFORE", json.dumps(before, indent=1, default=str))
    for b in range(a.boots):
        s = LX.InventoryStore(path)
        R.rebase_contaminated_accounting(s)                  # boot path
        _runner(s).refresh_available_cash(_T(), 1000.0 + b)  # cash read
        att = VCA.Attestor()
        for i in range(a.passes):
            att.step(s, None, float(i))                      # repair step
        print("boot", b, "realized", s.realized_today(),
              "reconciled", (s.lifetime_basis() or {}).get("reconciled"))
    s = LX.InventoryStore(path)                              # reload
    after = snapshot(s)
    print("AFTER", json.dumps(after, indent=1, default=str))
    checks = {
        "realized_is_-74.2515": D(after["realized_total"]) == EXPECT,
        "applied_once": after["rebase_ids"].count(
            "venue-cash-measured-20261207") == 1,
        "reconciled": after["lifetime_basis"]["reconciled"] is True,
        "no_new_reversals": after["corrections_reversed"]
        == before["corrections_reversed"],
        "corrections_unchanged": after["corrections_by_kind"]
        == before["corrections_by_kind"],
        "five_unchanged": after["five"] == before["five"],
        "attest_status_unchanged": after["attest_status"]
        == before["attest_status"],
        "unresolved_zero": after["unresolved_bound_count"] == 0,
    }
    print("CHECKS", json.dumps(checks, indent=1))
    print("work copy left at", work, "(source untouched:",
          hashlib.sha256(open(src, "rb").read()).digest()
          == hashlib.sha256(raw).digest(), ")")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
