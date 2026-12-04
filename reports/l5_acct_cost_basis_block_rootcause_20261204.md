# BTC5m `UNRESOLVED_COST_BASIS` blocks — root cause and correction (2026-12-04)

Scope: read-only production evidence (Railway logs of `l5-btc5m-live` and
`l5-pmus-live`, deployed account service `d696a02b6`). Production was not
changed. The correction is on a development branch and is not deployed.

## Incidents in campaign `btc5m-campaign-20261204-1800z`

| Blocked BTC5m window | Block (`ACCOUNT_RISK_SAYS_UNREADABLE`, `UNRESOLVED_COST_BASIS:1`) | Unresolved row | Booked at the bound | Cleared by |
|---|---|---|---|---|
| 1810z | 18:11:10 – 18:13:47 (162 s) | `cpc-btc-updown-5m-2026-12-04-1805z` | 18:11:08 | `VENUE_FILLS_EQUAL_SIBLING_LEDGER` 18:13:51, pnl 0 → −0.0137 |
| 1820z | 18:21:17 – window close (177 s) | `cpc-btc-updown-5m-2026-12-04-1815z` | 18:21:16 | `VENUE_FILLS_EQUAL_SIBLING_LEDGER` 18:24:14, pnl 0 → −0.0120 |

The unresolved records at settlement (`L5_OTHER_STRATEGY_COST`):

- **1805z.** Held UP 0.0200 (snapshot), UP fills 0.12. The checks gave:
  - `netted_refusal = NET_FILLS_NE_NET_POSITION`;
  - `fresh_position_refusal = FRESH_POSITION_ABSENT_BUT_GROSS_UNMATCHED`.

  The book was retired as UP 0.02 at a $1 cost, so `settlement_pnl = 0`, with provenance `UNKNOWN_COST_UPPER_BOUND`.
- **1815z.** Held 0 UP / DOWN 0.0100 (snapshot), UP fills 0.27. The refusals and the booking were the same.

## Root cause: settlement timing combined with a stale netted snapshot

1. **Adoption from a mid-window snapshot.**
   - The account ledger learns of a BTC5m market from a periodic venue position snapshot, about 5 minutes apart.
   - When a snapshot lands mid-window, the ledger adopts the market at the $1 bound. It records the venue's net of the fills so far (UP 0.02, DOWN 0.01).
2. **Later fills move the venue net, and expiry removes the row.**
   - BTC5m keeps trading until about 4:30 into the window.
   - The venue drops an expired 5-minute market's position row before settlement is posted. This is documented in `reconcile_from_venue` and `settle_from_sibling_feed`.
   - So the snapshot can never be refreshed.
3. **The settlement-time attestation compares the final gross fills against that stale net.**
   - `attest_other_strategy_cost` runs only once the settlement is terminal (`sweep_settlements`), which is after expiry.
   - The netted check `UP − DOWN == held net` fails.
4. **The fresh-position correction (deployed in `d696a02b6`) was invoked and refused.** It was not bypassed.
   - Its single position read happens after expiry, so it finds no row.
   - An absent row is accepted only when gross UP == gross DOWN. Here it was unmatched, so the result was `FRESH_POSITION_ABSENT_BUT_GROSS_UNMATCHED`.
   - The correction can only help when it reads before expiry. In its settlement-sweep position it is structurally unable to resolve an unmatched window.
5. **The market is booked at the bound and the gate holds the lane.**
   - `unresolved_bound().count = 1`, and every account-wide loss reader refuses, including the BTC5m lane.
   - This lasts until the post-settlement venue walk restates the row. That walk waits `SETTLE_AGE_S = 120 s` and then walks the activity feed, which accounts for the 160–180 s block.

**Why 1810z did not block.**
- No snapshot landed during 1810z, so the market was never adopted.
- `discover_btc5m_settlements` booked it straight from the BTC5m feed, with each order confirmed by our own `/v1/order` read, as `SIBLING_FEED_ATTESTED_AT_SETTLEMENT`.
- The venue walk later confirmed it trade by trade.

So whether a window blocks depends on whether a snapshot happened to land during it. That is a sampling accident, not evidence.

**Ruled out:**
- *Fill attribution.* The venue walk later matched every feed order exactly.
- *Netted inventory as such.* 1820z, which was netted with a fresh-enough snapshot, attested.
- *Data unavailability.* Every order row was terminal and readable at settlement.

## Comparison with the 15:05Z campaign

The same refusal (`NET_FILLS_NE_NET_POSITION` at settlement, then `VENUE_FILLS_EQUAL_SIBLING_LEDGER` about 2.5–3 minutes later) occurred in 8 of 24 windows:

| Window | Held (stale) | Fills, same side | Restated pnl |
|---|---|---|---|
| 1510z | UP 0.05 | 0.48 | +0.0247 |
| 1525z | UP 0 | 0.32 | −0.0089 |
| 1555z | UP 0.03 | 0.29 | +0.0010 |
| 1600z | UP 0.04 | 0.16 | +0.0012 |
| 1605z | UP 0.02 | 0.20 | +0.0278 |
| 1610z | DOWN 0 | 0.34 | +0.0270 |
| 1635z | UP 0 | 0.17 | +0.0063 |
| 1650z | UP 0.04 | 0.17 | +0.0149 |

- These produced the baseline's 627 s of `ACCOUNT_RISK_SAYS_UNREADABLE` blocking.
- No fresh read existed then. Today the fresh read ran and refused for the reason given above.
- Through 1850z today: 2 of 11 windows, 339 s.

## Correction (development branch only)

**Branch** `claude/l5-acct-held-feed-settle-1796410324`, based on the deployed account-service SHA `d696a02b6`.

**What changes.** A BTC5m market held here only at the $1 bound, whose settlement-time attestation refused, is booked from the same BTC5m-feed evidence that `discover_btc5m_settlements` already uses in production for markets no snapshot saw: `settle_from_sibling_feed(owner=BTC5M, held_at_bound=True)`. The bound is then never written for a market that the evidence fully explains.

**Fail-closed properties kept:**
- **Every discovery-form check applies.** These are:
  - the feed is readable, belongs to BTC5M, and is at most 60 s old;
  - every order is FILLED/CANCELLED;
  - our own `/v1/order` read of each filled order is terminal and in this market, with `cumQuantity` equal to the feed's and the average price equal to the feed's;
  - the commission is readable;
  - there is no own order or fill of ours in the market;
  - no side has a known basis (`KNOWN_SIDE_HELD`);
  - settlement and resolution pass the same checks as `retire_settled_market`;
  - the settlement floor and cash-anchor checks pass.
- **New, strictly additive check: the stale snapshot must be one the feed's fills could have produced.**
  - The snapshot must be netted, with at most one side nonzero. Otherwise it refuses with `HELD_SNAPSHOT_NOT_NETTED`.
  - Its quantity must be at most the feed's total gross on that side, because a venue net at any moment is UP(so far) − DOWN(so far). Otherwise it refuses with `HELD_SNAPSHOT_EXCEEDS_FEED_GROSS`, which catches a manual or foreign fill.
- **The venue activity walk still confirms the row trade by trade.** A contradiction (for example, a fill of an order the feed did not name) marks the row unresolved again, and the gate refuses.
- **Any refusal writes nothing**, and settlement books the bound exactly as today, so the account stays unresolved and the lane blocks.
- **The unresolved-cost-basis gate itself is unchanged.**

**No new venue traffic.** The method reuses the feed document and `/v1/order` rows that the attestation just read in the same sweep. It makes no position read and no extra order reads. If nothing was read in this sweep, it refuses (`NO_READS_THIS_SWEEP`) rather than reading.

**Switch.** It is gated by the existing `L5_BTC5M_SETTLE_FROM_FEED=1`, the same form and owner as discovery, which is on in production.

**Expected effect.** The settlement-time result equals the later venue restatement. For example, 1805z would book −0.0137 at 18:11:08 instead of 0-at-bound followed by a −0.0137 restatement at 18:13:51. The result is identical; only the time it is known moves earlier. The BTC5m block disappears for this cause. All 10 observed refusals were later attested by the venue walk from the same evidence.

**Tests.**
- `tests/test_l5_btc5m_held_feed_settlement.py` has 25 tests, including an end-to-end replay of the 1805z sequence. The replay checks that the attestation refuses exactly as in production, then that the feed booking succeeds with zero additional venue reads.
- The related suites pass (220 tests: discovery, sports feed, fresh position, sibling ledger, unresolved bound, venue attestation).
- One sports test shell was extended to carry the new runner method.

## Follow-up: coverage of every 2026-12-04 incident, and `OWN_LEDGER_MISSING_SETTLED_MARKETS`

Sources (read only): `l5-btc5m-live` `L5_BTC5M_BLOCKED` for the whole day
(Railway, complete: no query hit its row limit), `l5-pmus-live`
`L5_OTHER_STRATEGY_COST`, `L5_LIVE_SETTLED` and `L5_VENUE_COST_ATTESTATION`,
and the BTC5m lane's `L5_BTC5M_SESSION_REPORT` (its own filled orders, the
venue's `avgPx`, `lastTransactTime`). The full day has **20** BTC5m windows
blocked by `UNRESOLVED_COST_BASIS:1`, not the 14 first counted: 1410z/1415z,
1610z, 1615z, 1640z and 1655z were missing from the locally saved logs, and
1605z had 33 blocked steps, not 17.

### Coverage

The branch replays every record in
`tests/fixtures/l5_btc5m_held_bound_incidents_20261204.json` through the
settlement sweep's order (attestation, then the held-at-bound feed form, then
the bound), with the venue's position row gone and our activity readable or
failing (`test_production_incident_replay`, 42 cases). In every case that
books, the booked P&L equals the figure the venue walk later restated the
bound row to.

Shapes: **NETTED** = the snapshot equals the final net (UP − DOWN), so the
netted-form attestation books it when our activity proves ownership, and the
feed form books it otherwise. **FRESH** = a stale snapshot with gross UP ==
gross DOWN, so the fresh read finds no row (`ABSENT_ROW_MATCHED_GROSS`) and
the attestation books it when activity proves ownership, and the feed form
books it otherwise. **FEED** = a stale snapshot with unmatched gross. No form
of the attestation can book this; only the feed form does.

| Blocked window (steps) | Unresolved row | Held snapshot | Feed gross UP / DOWN (final net) | Production refusal | Shape | Branch outcome | Booked = restated |
|---|---|---|---|---|---|---|---|
| 0325z (26) | 0320z | DOWN 0.02 | 0.13 / 0.15 (DOWN 0.02) | per-side form only (netted form not yet deployed) | NETTED | booked | +0.0013 |
| 0400z (28) | 0355z | UP 0.02 | 0.42 / 0.43 (DOWN 0.01) | per-side form only | FEED | booked (feed form) | +0.0405 |
| 0415z (24) | 0410z | UP 0.02 | 0.25 / 0.23 (UP 0.02) | per-side form only | NETTED | booked | +0.0028 |
| 0420z (18) | 0415z | UP 0.03 | 0.18 / 0.15 (UP 0.03) | per-side form only | NETTED | booked | −0.0076 |
| 0430z (28) | 0420z | UP 0.02 | 0.13 / 0.13 (0) | per-side form only | FRESH | booked | +0.0080 |
| 0445z (20) | 0430z | UP 0.16 | 0.30 / 0.14 (UP 0.16) | per-side form only | NETTED | booked | −0.0070 |
| 0500z (19) | 0445z | DOWN 0.02 | 0.08 / 0.08 (0) | per-side form only | FRESH | booked | +0.0050 |
| 1410z (48), 1415z (15) | 1405z | UP 0.02 | 0.28 / 0.36 (DOWN 0.08) | `VENUE_PRICE_DISAGREES`: feed 0.05 vs venue 0.03 on E48W007G15P7 | — | **refused** (`VENUE_PRICE_NE_FEED_PRICE`); bound kept | — (walk refused twice, restated 14:33) |
| 1515z (29) | 1510z | UP 0.05 | 0.48 / 0.48 (0) | `NET_FILLS_NE_NET_POSITION` (no fresh read yet) | FRESH | booked | +0.0247 |
| 1530z (32) | 1525z | DOWN 0.03 | 0.32 / 0.23 (UP 0.09) | `NET_FILLS_NE_NET_POSITION` | FEED | booked (feed form) | −0.0089 |
| 1600z (33) | 1555z | UP 0.03 | 0.29 / 0.27 (UP 0.02) | `NET_FILLS_NE_NET_POSITION` | FEED | booked (feed form) | +0.0010 |
| 1605z (33) | 1600z | UP 0.04 | 0.16 / 0.18 (DOWN 0.02) | `NET_FILLS_NE_NET_POSITION` | FEED | booked (feed form) | +0.0012 |
| 1610z (31) | 1605z | UP 0.02 | 0.20 / 0.16 (UP 0.04) | `NET_FILLS_NE_NET_POSITION` | FEED | booked (feed form) | +0.0278 |
| 1615z (33) | 1610z | UP 0.08 | 0.08 / 0.34 (DOWN 0.26) | `NET_FILLS_NE_NET_POSITION` | FEED (snapshot == the side's whole gross) | booked (feed form) | +0.0270 |
| 1640z (33) | 1635z | DOWN 0.04 | 0.17 / 0.17 (0) | `NET_FILLS_NE_NET_POSITION` | FRESH | booked | +0.0063 |
| 1655z (33) | 1650z | UP 0.04 | 0.17 / 0.15 (UP 0.02) | `NET_FILLS_NE_NET_POSITION` | FEED | booked (feed form) | +0.0149 |
| 1810z (32) | 1805z | UP 0.02 | 0.12 / 0.23 (DOWN 0.11) | `NET_FILLS_NE…` + `FRESH_POSITION_ABSENT_BUT_GROSS_UNMATCHED` | FEED | booked (feed form) | −0.0137 |
| 1820z (35) | 1815z | DOWN 0.01 | 0.27 / 0.24 (UP 0.03) | same | FEED | booked (feed form) | −0.0120 |
| 1955z (36) | 1950z | UP 0.03 | 0.46 / 0.41 (UP 0.05) | same | FEED | booked (feed form) | +0.0368 |

**Refusals that blocked no trading step.** The next window was sat out by the
campaign, so no `ACCOUNT_RISK` step occurred. These are also replayed:
- 0435z: DOWN 0.05, 0.08 / 0.13, NETTED, books −0.0148.
- 0500z: UP 0.07, 0.20 / 0.20, FRESH, books +0.0134.

**Summary.**
- 18 of the 20 blocked windows (18 of the 19 unresolved rows) would not have blocked on this branch.
- Of those 18 rows, 10 are FEED-shape. The deployed `d696a02b6` can never book these; it was confirmed by running the same replay against `d696a02b6`, where every FEED case books the bound.
- The other 8 rows are NETTED/FRESH shapes. The deployed netted form and fresh read already book these when our activity read proves ownership, and the feed form books them when it does not.
- **1405z (1410z + 1415z, 63 steps) stays blocked, correctly.** The BTC5m feed published a different price for E48W007G15P7 than the venue (feed cost 0.0010, venue 0.0006). The feed form compares every order's cost and refuses. The venue walk refused it too until 14:33.
- In every production record the snapshot was netted and no larger than the feed's gross on its side. Neither new check would have refused a real case. 1610z sits exactly at the bound: snapshot UP 0.08 equals the whole UP gross of 0.08.

**Ownership standard, stated plainly.**
- The netted attestation additionally requires our account-scoped activity to show every feed order as our own execution.
- The feed form, like the deployed discovery path it reuses, does not. It relies on our own `/v1/order` reads at settlement plus the post-settlement venue walk, where a contradiction makes the row unresolved again.
- So a NETTED/FRESH-shape window whose activity read fails is booked from the feed instead of at the bound.
- This is the standard `discover_btc5m_settlements` already applies in production to every window no snapshot saw.

### `OWN_LEDGER_MISSING_SETTLED_MARKETS`

**Occurrences.** Five single-step blocks, at 03:20:39, 15:55:55, 16:20:41, 16:25:21 and 18:15:39.

**Where it is raised.** In the BTC5m lane, not in the account service:
- deployed lane `1f46df986` (`release/l5-btc5m-fee-lookup-rc3`);
- `src/l5_btc5m_runner.py`;
- `_own_not_in_lifetime` lists markets of the BTC5m series that the account service's reconciled `lifetime_basis.results_since_rebase` names but the lane's own `history` lacks;
- `account_risk` refuses on any such market.

The intent is to detect a lost or replaced lane ledger. The `l5_btc5m_runner.py` on this branch (account-service lineage `d696a02b6`) predates the check.

**The race.**

| Account service books market X | Lane step refuses (X missing) | Lane settles X itself | Next step |
|---|---|---|---|
| 0315z 03:20:34.4 (attested) | 03:20:39.1 | 03:20:44.4 | 03:20:44.9 clean |
| 1550z 15:55:51.5 (feed) | 15:55:55.9 | 15:56:00.3 | 15:56:01 clean |
| 1615z 16:20:40.4 (feed) | 16:20:41.3 | 16:20:46.5 | clean |
| 1620z 16:25:20.7 (attested) | 16:25:21.8 (cancelled resting order E4AV3JGG15P5) | 16:25:26.8 | clean |
| 1810z 18:15:38.7 (feed) | 18:15:39.9 | 18:15:44.6 | 18:15:45.3 clean |

- Both services poll the venue's settlement independently.
- The lane retries its earlier windows at most every `MIDWINDOW_SETTLE_S = 15 s`.
- When the account service books the previous window inside that gap and the lane takes a gate step before its next retry, X is in the account's basis but not yet in the lane's `history`.
- X is not a hole. It is in the lane's own durable ledger as pending: filled orders, absent from `settled` (`Btc5mExecutor.pending_settlement`).

**Verdict.** This is a false positive of a correct-intent check: fail-closed and transient, but not free.
- Each occurrence costs one step, about 5 s.
- Because a gate refusal runs `end_of_window`, it can cancel resting orders. 16:25:21 cancelled one.

**Decision: not changed on this branch.**
- The code belongs to the BTC5m lane's release line, not to this account-service branch. Changing it here would not reach the service that raises it.
- Neither the account service's booking time nor its basis is wrong.

**Recommended fix, for the BTC5m lane branch.** It needs no new venue reads: exclude from `own_series_markets_not_in_own_history` any market in `ex.pending_settlement()`.
- That set is derived from the same durable ledger. A lost or replaced ledger empties it too, so a real hole still refuses.
- The pending market's cost stays reserved until the lane settles it.
- Test cases:
  - the race, where the market is in the account basis and pending here: not refused;
  - a lost ledger, where the market is in the basis and neither in history nor pending: refused as before;
  - a pending market that never appears in the basis: unchanged.

**Interaction with this branch.** After this branch deploys, the rows that used to block for about 160 s are booked at the same sweep moment as discovered windows. They become exposed to this same race, which was previously masked by the longer block. The expected effect is an occasional one-step `OWN_LEDGER_MISSING_SETTLED_MARKETS` in place of a roughly 160 s `UNRESOLVED_COST_BASIS` block.

### Tests
- `tests/test_l5_btc5m_held_feed_settlement.py`: 69 pass. That is 26 existing tests, plus 1 classification test, plus 42 production replays.
- Related suites, branch: 455 pass. Base `d696a02b6`, without the new file: 386.
- `tests/test_l5_acct_fresh_position.py::test_fill_arrives_between_reads` is flaky on both trees. It is timing-dependent and pre-existing: it failed in 2 of 23 base runs and 0 of 21 branch runs, and the branch does not touch it.
- Full suite, run on `08cf9475c` (this branch with the replay tests):

  | Tree | Passed | Failed | Errors | Skipped |
  |---|---|---|---|---|
  | Branch | 22094 | 37 | 14 | 28 |
  | Base `d696a02b6` | 22025 | 37 | 14 | 28 |

  - The failure/error sets are identical: the same 51 node ids, all pre-existing, for example `tests/test_chain_ca_fallback.py` and `tests/test_pmus_status_live_handoff.py`.
  - The +69 passes are exactly `tests/test_l5_btc5m_held_feed_settlement.py`.
