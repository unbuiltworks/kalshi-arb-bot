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
