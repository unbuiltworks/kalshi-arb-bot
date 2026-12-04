# Reconciliation release package (2026-12-04): independent of recovery

**Status: prepared, NOT deployed.** Deploying needs separate authorization. Nothing in this package touches the controller, sizing, the 0.96 pair rule, or the opt-in recovery capability (`claude/l5-btc5m-recovery-optin-1796419471`). Either can ship without the other.

## Components

| # | Service (deployed SHA) | Branch / head | Change |
|---|---|---|---|
| A | account service, `l5-pmus-live` (`d696a02b6`) | `claude/l5-acct-held-feed-settle-1796410324` @ `a9bd0f14c` (code at `08cf9475c`) | A BTC5m window held only at the $1 cost bound is booked from the lane's own settled fill feed at settlement, instead of staying `UNRESOLVED_COST_BASIS`. |
| B | BTC5m lane, `l5-btc5m-live` (`1f46df986`) | `claude/l5-btc5m-own-ledger-pending-1796420260` @ `ae03e3c5c` | A market the account service booked but this lane's durable ledger still holds as pending settlement is reported, not refused, by `OWN_LEDGER_MISSING_SETTLED_MARKETS`. |

**Why ship B with A.** Once A books the formerly blocked rows at the sweep moment, they meet the lane's 1–10 s settlement race that the old ~160 s block used to hide. A without B trades a ~160 s block for an occasional one-step block. B removes that race without weakening the hole check. B is also safe alone.

## A — coverage of every unresolved-basis block on 2026-12-04

Every `L5_BTC5M_BLOCKED` row of the day was re-pulled from Railway (no query hit its row limit). The day had **20** blocked windows from **19** unresolved rows, more than the 10 first listed.

| Blocked window (steps) | Unresolved row | Shape | Outcome on A (booked = later venue restatement) |
|---|---|---|---|
| 0325z (26) | 0320z | NETTED | booked +0.0013 |
| 0400z (28) | 0355z | FEED | booked +0.0405 |
| 0415z (24) | 0410z | NETTED | booked +0.0028 |
| 0420z (18) | 0415z | NETTED | booked −0.0076 |
| 0430z (28) | 0420z | FRESH | booked +0.0080 |
| 0445z (20) | 0430z | NETTED | booked −0.0070 |
| 0500z (19) | 0445z | FRESH | booked +0.0050 |
| 1410z (48) + 1415z (15) | 1405z | feed price ≠ venue price | **refused; the bound is kept (correct fail-closed result)** |
| 1515z (29) | 1510z | FRESH | booked +0.0247 |
| 1530z (32) | 1525z | FEED | booked −0.0089 |
| 1600z (33) | 1555z | FEED | booked +0.0010 |
| 1605z (33) | 1600z | FEED | booked +0.0012 |
| 1610z (31) | 1605z | FEED | booked +0.0278 |
| 1615z (33) | 1610z | FEED | booked +0.0270 |
| 1640z (33) | 1635z | FRESH | booked +0.0063 |
| 1655z (33) | 1650z | FEED | booked +0.0149 |
| 1810z (32) | 1805z | FEED | booked −0.0137 |
| 1820z (35) | 1815z | FEED | booked −0.0120 |
| 1955z (36) | 1950z | FEED | booked +0.0368 |

- **Covered: 18 of 19 rows**, including the 10 named cost-basis blocks: 1515z, 1530z, 1600z, 1605z, 1810z, 1820z, 1955z and the 03:25–05:00z cases.
- Two more refusals blocked no step and are replayed too: 0435z and 0500z.
- **FEED-shape rows** (10) cannot be booked by the deployed `d696a02b6`; the negative control on `d696a02b6` books the bound for every one.
- **1405z is not covered by design:** the feed published 0.05 for an order the venue filled at 0.03, so both the attestation and the feed form refuse `VENUE_PRICE_NE_FEED_PRICE`.
- **Every booked figure equals the venue walk's later restatement exactly.**

**Known limitation (reported, not changed).** For a NETTED/FRESH window whose activity read fails, the feed form books from our `/v1/order` reads plus the later venue walk, without the activity-ownership proof the netted attestation needs. That is the same standard the deployed discovery path already applies to windows no snapshot saw.

**Tests (A).**
- `tests/test_l5_btc5m_held_feed_settlement.py`: 69 passing. That is 42 production-replay cases (21 records, each with the activity read succeeding and failing), plus shape classification.
- Fixture: `tests/fixtures/l5_btc5m_held_bound_incidents_20261204.json`.
- Verified independently in this session: 69 passed.
- Full suite at `08cf9475c`: 22094 passed, 37 failed, 14 errors. Base `d696a02b6`: 22025 passed, 37 failed, 14 errors.
- **The same 51 pre-existing failure IDs** on both; the extra 69 passes are exactly the new file.

## B — OWN_LEDGER_MISSING_SETTLED_MARKETS

**Cause.** Five one-step refusals: 03:15, 15:50, 16:15, 16:20 and 18:10Z.
- In each, the account service booked the previous window about 1–5 s before a lane step, and the lane's own settlement pass (at most every 15 s) settled it 5–10 s later.
- The market was in the lane's durable ledger the whole time, pending settlement.
- The 16:25:21 refusal cancelled a resting order.

**Change.**
- `OwnSettled` carries the executor's `pending_settlement()` set.
- `_own_not_in_lifetime` reports such markets as `awaiting_own_settlement` instead of refusing.

**What still refuses.**
- A lost or replaced ledger: no pending entry.
- Any market neither settled nor pending.
- An unreadable pending set: it is None and excuses nothing.

**No loss figure changes**, and there are no new venue reads.

**Tests (B).**
- 7 new tests in `tests/test_l5_btc5m_own_ledger_completeness.py`, including behavioural tests of the session's own-settled builder.
- 125 pass across the own-ledger, lifetime-loss and runner suites.
- Full suite: 24386 passed against 24379 on base `1f46df986`. The +7 is exactly the new tests, and both trees fail the same 41 pre-existing test IDs.

## Deployment (when authorized; not done)

1. Deploy B to `l5-btc5m-live` and A to `l5-pmus-live`. B first, or both together.
2. Keep the lane disarmed (`L5_SUBMIT_PAUSE=1`). No variable changes are needed for either component.
3. Verify:
   - the deployed SHAs;
   - the account service's `/v1/risk` `lifetime_basis` stays `reconciled`;
   - the next settled windows are booked without `UNRESOLVED_COST_BASIS`;
   - the lane's gate logs show `awaiting_own_settlement` where it previously refused.
4. **Rollback:** redeploy `d696a02b6` / `1f46df986`. Both changes are read-path only, with no schema or ledger migration.

Arming remains a separate decision.
