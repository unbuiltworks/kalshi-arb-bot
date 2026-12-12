# DRAFT policy for review: arming with fully quantified historical reserves (NOT IMPLEMENTED, NOT ACTIVE)

Status: proposal only. Nothing in code reads it. Implementation and activation each need the owner's explicit words.

## Problem
The strict arming gate requires status RECONCILED, which requires reserve exactly 0. A historical reserve can be
fully quantified (its worst case is known exactly and already deducted from headroom) yet remain unresolvable
because the venue never published a settlement or cash row (e.g. 2026-11-16 0150z, -0.16).

## Proposed rule (narrow)
Arming may proceed with status RESERVED only if ALL of the following hold at the arming check and at every
re-check during the campaign; any failure blocks arming / halts new submissions (cancels still run):
1. `reasons` is empty (no UNRECONCILED reason of any kind).
2. `alerts` is empty (reward/transfer attribution cleared within the 0.01 tolerance).
3. Every reserve item is on an owner-pinned allowlist (`L5_ARM_RESERVE_ALLOWLIST` + `_SHA256`), each entry naming
   market, reason SETTLEMENT_UNKNOWN_WORST_CASE, exact usd, and holdings evidence_sha256 — and the live row matches
   exactly. Any new, changed or unlisted reserve item blocks.
4. Each listed item is historical: market resolved/expired at the venue, settled before the allowlist date, no open
   position, no open order.
5. Sum of listed reserves ≤ $0.25 (cap stated in the allowlist; owner-set).
6. The reserve stays booked at its worst case: conservative = realized + reserve unchanged; lifetime, drawdown and
   new-exposure headroom keep deducting it. No upside of any listed item is recognized anywhere.
7. Cash identity, equity baseline, account ownership/key binding, ceiling agreement (100 lane = 100 publisher),
   watchdog health and hard expiry, campaign/daily/window loss limits: all unchanged and all still enforced.
8. The allowlist expires (owner-set timestamp, max 7 days) and applies to one named campaign id at a time.

## What it does NOT do
- Does not book the 0150z +1.84 or any upward figure.
- Does not relax any limit, alert, reason or ownership check.
- Does not cover unquantified or recent reserves, or anything with open exposure.

## Initial allowlist (if approved)
| market | reason | usd | evidence_sha256 |
|---|---|---|---|
| cpc-btc-updown-5m-2026-11-16-0150z | SETTLEMENT_UNKNOWN_WORST_CASE | -0.16 | 5274b79845dcb8084fa7a50670a35e3b96639bc8fd69ad742948cad86065cfe7 |

## Implementation size (if approved)
One check in the arming-gate function on the lane plus tests; the publisher is unchanged. Estimated 1–2 h with full
regression; then a new lane release SHA needing owner approval.
