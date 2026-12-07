"""The HISTORICAL loss figures the forward budget preserves and reports.

Report-only: nothing here gates an order. `check()` recomputes every
derived figure from its components and returns the mismatches; the script
`scripts/l5_risk_budget_reconcile.py` exits non-zero on any. These are
NOT final: `NEEDS_VENUE_VERIFICATION` lists what is still to be checked
against venue data. Source: docs/L5_UNIFIED_RISK_BUDGET.md §2.
"""
from __future__ import annotations

from decimal import Decimal as D
from typing import Any, Dict, List, Mapping

HISTORICAL: Dict[str, Any] = {
    "ledger_all_time_realized_usd": "-79.4351",
    "btc5m_added_usd": "-3.04",
    "venue_basis_added_usd": "-8.0656",
    "venue_basis_lifetime_usd": "-90.5407",
    "portfolio_anchor_usd": "312.4102",
    "equity_now_usd": "293.4641",
    "portfolio_drawdown_usd": "18.9461",
    "equity_baseline_usd": "293.675",
    "equity_baseline_drawdown_usd": "0.2109",
    "rewards_paid_usd": "25.10",
    #: owner-accepted, excluded from both lifetime figures; reserved at
    #: $1/share inside the budget. Only one is identified by name here.
    "unresolved_rows": [
        {"key": "cpausp-gold-updown-15m-2026-12-03-0145z", "qty": None},
        {"key": "UNIDENTIFIED-2", "qty": None},
        {"key": "UNIDENTIFIED-3", "qty": None},
    ],
    "status": "UNVERIFIED_AGAINST_VENUE",
}

NEEDS_VENUE_VERIFICATION = (
    "ledger_all_time_realized_usd: recompute from the B15 store, not the "
    "published heartbeat",
    "btc5m_added_usd: list of BTC5m settled markets missing from the account "
    "ledger, each checked against venue settlement",
    "venue_basis_added_usd: venue fill history vs booked results (2026-11-16 "
    "snapshot-ledger gap)",
    "equity_now_usd / anchors: venue balance + positions at a stated time",
    "unresolved_rows: identities of rows 2 and 3, and the quantity of all "
    "three (the record refuses to arm until each qty is known)",
)


def check(h: Mapping[str, Any] = HISTORICAL) -> List[str]:
    """Every mismatch between a derived figure and its components."""
    bad: List[str] = []

    def eq(name: str, got: D) -> None:
        want = D(str(h[name]))
        if got != want:
            bad.append("%s: stated %s, recomputed %s" % (name, want, got))

    eq("venue_basis_lifetime_usd",
       D(h["ledger_all_time_realized_usd"]) + D(h["btc5m_added_usd"])
       + D(h["venue_basis_added_usd"]))
    eq("portfolio_drawdown_usd",
       D(h["portfolio_anchor_usd"]) - D(h["equity_now_usd"]))
    eq("equity_baseline_drawdown_usd",
       D(h["equity_baseline_usd"]) - D(h["equity_now_usd"]))
    if len(h.get("unresolved_rows") or ()) != 3:
        bad.append("unresolved_rows: expected the 3 owner-accepted rows")
    return bad


def report(h: Mapping[str, Any] = HISTORICAL) -> Dict[str, Any]:
    mism = check(h)
    return {"historical": dict(h), "mismatches": mism, "ok": not mism,
            "final": False,
            "needs_venue_verification": list(NEEDS_VENUE_VERIFICATION),
            "unresolved_qty_known": all(
                r.get("qty") is not None for r in h["unresolved_rows"])}
