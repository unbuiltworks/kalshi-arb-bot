# Reconciliation release package (2026-12-04): independent of recovery

**Status: prepared, NOT deployed.** Deploying needs separate authorization. Nothing in this package touches the controller, sizing, the 0.96 pair rule, or the opt-in recovery capability (`claude/l5-btc5m-recovery-optin-1796419471`). Either can ship without the other.

**Release identity (full SHAs, verified 2026-12-05 against Railway and git).**

| | Release SHA | Built on (= current deployment = rollback) |
|---|---|---|
| A, `l5-pmus-live` | `a9bd0f14ca285ba92ac04ff321bef875558c3d76` | `d696a02b6569634d0b609d4f76f052c5397547d3` (ancestor; 4 commits; `a9bd0f14c` itself only adds a report) |
| B, `l5-btc5m-live` | `ae03e3c5c99ebce16afe13f9e60c7a987ed07a40` | `1f46df986213fb56996db7ead9939dc3168d0320` (ancestor; 1 commit) |

Neither diff introduces an environment variable (checked: no new `L5_*` key is read in either `src/` diff).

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
- **1405z is not covered by design:** the feed published 0.05 for an order the venue filled at 0.03, so both the attestation and the feed form refuse `VENUE_PRICE_NE_FEED_PRICE`. It is resolved at the source by the lane's already deployed fill-price correction (next section).
- **Every booked figure equals the venue walk's later restatement exactly.**

**Known limitation (reported, not changed).** For a NETTED/FRESH window whose activity read fails, the feed form books from our `/v1/order` reads plus the later venue walk, without the activity-ownership proof the netted attestation needs. That is the same standard the deployed discovery path already applies to windows no snapshot saw.

**Tests (A).**
- `tests/test_l5_btc5m_held_feed_settlement.py`: 69 passing. That is 42 production-replay cases (21 records, each with the activity read succeeding and failing), plus shape classification.
- Fixture: `tests/fixtures/l5_btc5m_held_bound_incidents_20261204.json`.
- Verified independently in this session: 69 passed.
- Full suite at `08cf9475c`: 22094 passed, 37 failed, 14 errors. Base `d696a02b6`: 22025 passed, 37 failed, 14 errors.
- **The same 51 pre-existing failure IDs** on both; the extra 69 passes are exactly the new file.

### 1405z: handled by the deployed actual-fill-price correction

**Cause was a lane feed defect, now deployed fixed.** At 14:05–14:10Z the lane's feed published the limit price 0.05 for `E48W007G15P7`; the venue executed at 0.03. The correction is in the deployed lane `1f46df986` (all three are ancestors):
- `612f3cfdc` "book fills at the venue's executed price, not the limit" (14:21Z);
- `6cc5b60b4` "feed: never publish a limit-priced fill as a confirmed price; log restatements" (14:24Z);
- shipped by `99e4a7bc3` "Deploy trigger: BTC5m fill-price rc2" (14:39Z).

`_executed_price` now returns the venue's cost/quantity only when `fill_price_source == FILL_PX_VENUE`, else None. So the feed can no longer publish a limit price as a confirmed fill price.

**Release A on both feed forms** (`reports/evidence/test_zz_1405z_corrected_feed.py`, run inside an `a9bd0f14c` checkout's `tests/`; 4/4 pass):

| Feed as published | Activity read | Result on A |
|---|---|---|
| corrected (venue prices, as the deployed lane now publishes) | ok / failed | **booked at settlement, settlement_pnl +0.0128, exactly the 14:33Z venue restatement; unresolved count 0** |
| original (limit 0.05) | ok / failed | refused `VENUE_PRICE_NE_FEED_PRICE`; the $1 bound is kept |

- If the feed ever publishes a limit-priced fill again, A refuses (`VENUE_PRICE_NE_FEED_PRICE`, or `VENUE_PRICE_UNSTATED` when the venue avgPx is missing) and keeps the bound, so it fails closed.
- **The day's blocked-row pull shows no feed-vs-venue price disagreement after 14:05z.**
- **No regression on the historical 1405z row.** Wherever the feed still carries the limit-priced record, A refuses it and keeps the bound, the same outcome as the deployed `d696a02b6`. The row is a closed past window and needs no action.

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

### Services (project `arb-ev-wallet-shadow` 50fb7357-e2bc-4d04-a49e-71eb5d73b0d1, env `production` f3642d27-26dc-4e21-9170-bc76290c076f)

| | B: `l5-btc5m-live` | A: `l5-pmus-live` |
|---|---|---|
| Service ID | 09271601-9e58-4add-8343-fdabede5679d | 87f1834e-530e-4fc4-a310-91c8d3add196 |
| Current deployment | 81b61bd7-f76b-4dce-9a35-c25ef037700d (SUCCESS, 2026-12-04 20:02Z, canRollback) | b69d17b1-dd00-4767-858a-23e4e9588a5b (2026-12-04 17:23Z) |
| Current source | `release/l5-btc5m-fee-lookup-rc3` @ `1f46df986…` | `release/l5-pmus-live-acct-fresh-rc2` @ `d696a02b6…` |
| Proposed source | `release/l5-btc5m-own-ledger-rc4` @ `ae03e3c5c99ebce16afe13f9e60c7a987ed07a40` | `release/l5-pmus-live-acct-held-feed-rc3` @ `a9bd0f14ca285ba92ac04ff321bef875558c3d76` |
| Build | DOCKERFILE `deploy/l5_btc5m_live/Dockerfile` (present at release SHA) | DOCKERFILE `deploy/l5_pmus_live/Dockerfile` (present at release SHA) |
| Start / restart | `python3 -u -m src.l5_5m_fleet` / NEVER | `python3 -m src.l5_pmus_live_runner` / ALWAYS |
| Volume | `/state` (kept) | `/data` (kept) |
| Variables | **unchanged** | **unchanged** |
| Rollback | repoint to `release/l5-btc5m-fee-lookup-rc3` (`1f46df986…`) or redeploy 81b61bd7 | repoint to `release/l5-pmus-live-acct-fresh-rc2` (`d696a02b6…`) or redeploy b69d17b1 |

**Branches.** The `release/…` names follow the existing pattern. Creating them is part of the deploy authorization, because this session pushes only `claude/` branches. Each is a plain pointer at the release SHA, with no new commit.

### Preflight (all must hold; any failure means no deploy)

1. **Lane disarmed.** Last read 2026-12-05 ~00:07Z: `L5_BTC5M_RESIDENT_DISARMED can_submit=false`, `ENVELOPE_EXPIRED`, `stored_state=MONITOR`, `latched=false`. Re-check immediately before the deploy, and keep `L5_SUBMIT_PAUSE=1`.
2. No open orders and no open BTC5m positions on the account. Every prior window is settled in the lane ledger, so `pending_settlement()` is empty or contains only settled-on-venue markets.
3. Account `/v1/risk` reachable; `lifetime_basis` reconciled except the known bound rows; daily and cumulative loss halts not tripped.
4. `l5-halt-watchdog` healthy and reading the lane registry.
5. The git SHAs above resolve on origin, and the Railway build log shows the full release SHA.

### Order and verification

1. **Deploy B first.**
   - The lane restarts (restart NEVER: one fresh container) and comes up resident-disarmed.
   - Verify: deployment `commitSha` equals `ae03e3c5c…`; boot logs show `RESIDENT_DISARMED can_submit=false`; the registry is served to the watchdog.
2. **Deploy A.**
   - Verify: `commitSha` equals `a9bd0f14c…`; the sweep runs; `/v1/risk` remains reconciled; the unresolved-basis count is not higher than before the deploy.
3. **Observe one hour disarmed** (logs only, no extra polling). The lane only reads; it does not trade.
   - Expected: no `UNRESOLVED_COST_BASIS` for windows the lane feed covers;
   - `awaiting_own_settlement` where `OWN_LEDGER_MISSING_SETTLED_MARKETS` previously refused;
   - no new refusal class.
4. **Rollback triggers:**
   - either service crashes or fails to boot;
   - `lifetime_basis` stops being reconciled;
   - a booked row disagrees with the venue walk's restatement;
   - any refusal class not seen before.

   Rollback is a source repoint or redeploy of the IDs above. Both changes are read-path only, with no schema or ledger migration. After a rollback of A, FEED-shape rows return to the $1 bound, which fails closed and blocks again as it did on 2026-12-04.

**Arming remains a separate decision.** The release does not arm, renew the envelope or change any limit.
