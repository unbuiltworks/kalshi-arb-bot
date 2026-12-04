# L5 account service: fresh venue position before BTC5m refusal (2026-12-04)

Status: dev prototype only. Not deployed, nothing restarted, no variables changed, nothing armed.

- Worktree: /home/user/wt-acct-fresh (local branch dev/l5-acct-fresh-position, base f33c18287825)
- Pushed: origin/claude/l5-acct-fresh-position-1796400636
- Commits: cd2e86522 (fix + tests), 0549f3e24 (check filled orders before extra reads; rename a local that the graft test flagged)

## Change
- `src/l5_pmus_live_runner.py`: new `fresh_orders_refusal`, `fresh_btc5m_position`, `_fresh_ts`, `_fresh_fp` and `FRESH_POSITION_TIMEOUT_S=5`. In `Runner.attest_other_strategy_cost`, only for BTC5m (`cpc-btc-updown-5m-`) and only when the held snapshot's net differs from the feed's gross net:
  1. Filled feed orders (already read) must all name the market and be terminal with leaves 0. If they don't, the attempt stops and no further reads are made.
  2. The unfilled feed orders are read.
  3. One `t.positions()` read runs through the transport's shared limiter, on a worker thread with a 5 s join timeout.
  4. Every feed order is re-read. Any change in state, cumQuantity, leavesQuantity, lastTransactTime or updateTime refuses (`FRESH_ORDERS_CHANGED_ACROSS_READ`).
  5. The attempt refuses when:
     - the read is unreadable or times out;
     - there is more than one row for the market;
     - the row has no bought/sold halves, or its net disagrees with them;
     - the row carries an account identity that isn't ours;
     - the row has no updateTime;
     - the row's updateTime is earlier than the last fill's lastTransactTime (stale).
  6. A missing row counts as net 0 only when gross UP == gross DOWN.
- `src/l5_live_execution.py` `InventoryStore.attest_other_strategy_cost(..., fresh_position=None)`: honoured only for the BTC5m prefix. It replaces `held` for the per-side and netted checks. All existing checks still run (venue qty and price, terminal orders, own orders and fills, and activity ownership). On acceptance it books gross positions and costs and records `venue_position_fresh` (with the stale snapshot and evidence).
- When the fresh read refuses, the result carries `fresh_position_refusal` and the old refusal stands. The next sweep retries.
- The post-settlement attestor (`l5_venue_cost_attestation.py`, SETTLE_AGE_S=120) is unchanged.
- Sports and other markets: no extra reads, and the store ignores `fresh_position`.

## Tests (tests/test_l5_acct_fresh_position.py, 21 tests)
Accepting cases:
- 1510z replay: stale UP 0.05, fills 0.48/0.48, late DOWN E49TRJHG15P1, no venue row. Attests on the first attempt with one position read.
- The same with a present zero row.
- 1525z shape: stale DOWN 0.03, fills 0.32/0.32.
- Fresh row with a residual of DOWN 0.02.
- No fresh read when the snapshot already agrees.

Refusing cases:
- Fresh read still mismatched.
- Read unreadable (exception).
- Row without halves.
- Read timeout.
- Fill arrives between reads.
- Stale row (updateTime earlier than the last fill).
- Row without updateTime.
- Row absent but gross unmatched.
- Foreign accountId.
- Two rows for the market.
- Non-terminal order (no position read made).
- Order in the wrong market.
- Activity ownership still required.

Other:
- A row for another market only: treated as absent, accepted because gross is matched.
- Store ignores `fresh_position` on a sports market (identical result and state).
- Sports parity through the runner, for the BOL and GEN fixtures: zero position reads, and the result is identical to the unchanged store path.

## Regression (full tests/, base f33c18287 vs branch)
Totals:
- Base: 37 failed, 14 errors, 21978 passed.
- Branch (first commit): 39 failed, 14 errors, 22020 passed. 2 new failures, both fixed in 0549f3e24:
  - `test_l5_fills_url_interaction::test_it_only_reads_the_venue_and_only_filled_orders`: there were extra reads of unfilled orders.
  - `test_l5_live_runner_graft::test_every_method...`: a local named `t` produced `t.tzinfo`.
- Targeted run after the fix: 172/172 pass across the attestation suites.
- Final full rerun at 0549f3e24: 37 failed, 14 errors, 22022 passed. The failed and errored set is identical to base: 0 new, 0 gone.

The pre-existing count here (37F/14E) differs from the brief's 73F/26E, probably because of environment or test selection. The comparison is like-for-like on the same machine.

## 1530z diagnosis
- 15:29:17Z: `L5_LIVE_RECONCILE` already showed drift for `cpc-btc-updown-5m-2026-12-04-1525z|DOWN` of ours 0.0300 vs venue 0. The venue net was already 0 and the ledger held a stale mid-window snapshot.
- 15:30:47.97Z: refusal `FILLS_DO_NOT_ACCOUNT_FOR_THE_POSITION` / `NET_FILLS_NE_NET_POSITION` (held UP 0, UP fills 0.32 against a held DOWN 0.03 snapshot). This gave UNRESOLVED_COST_BASIS:1.
- BTC5m was blocked on window 1530z from 15:30:51.9 to 15:33:29.1 (2 min 37 s, 32 blocked steps). It cleared when the post-settlement attestor handled 1525z.
- Cause: the same class as 1510z (stale snapshot, later fills).
- Would the fix have prevented it? Yes, provided the DOWN gross equals 0.32: the venue had net 0 at 15:29:17, and every order was terminal by the time of the refusal. The fresh read would then have attested at 15:30:48, with no block.

## Account-service blocks today (BTC5m deployment e38cf464; its logs begin ~15:12Z)
| BTC5m window blocked | Account-service cause | Blocked (actual) | Expected with fix |
|---|---|---|---|
| 1515z | 1510z refused 15:16:03 NET_FILLS_NE_NET_POSITION (stale UP 0.05; fills 0.48/0.48; late DOWN fill) | 15:16:12–15:18:32, ~2m20s (29 steps) | ~0 s (replayed in test) |
| 1530z | 1525z refused 15:30:48 NET_FILLS_NE_NET_POSITION (stale DOWN 0.03; UP fills 0.32) | 15:30:52–15:33:29, ~2m37s (32) | ~0 s (venue already 0 at 15:29:17) |
| 1555z | OWN_LEDGER_MISSING_SETTLED_MARKETS (different cause) | 15:55:56, one step (<5 s) | unchanged |
| 1600z | 1555z refused 16:00:50 NET_FILLS_NE_NET_POSITION (stale UP 0.03; UP fills 0.29) | 16:00:53–16:03:35, ~2m42s (33) | ~0 s if fresh net matches gross net (same pattern) |
| 1605z | 1600z refused 16:05:49 NET_FILLS_NE_NET_POSITION (stale UP 0.04; UP fills 0.16) | 16:05:52–16:07:43, ~1m51s | ~0 s if fresh net matches |

Earlier refusal: 1405z at 14:10:28, `VENUE_PRICE_DISAGREES` (E48W007G15P7, venue 0.03 vs ledger 0.05). That is a price mismatch, which the fix does not address. No BTC5m BLOCKED lines for it exist in this deployment's logs.

Totals:
- Actual: about 9m30s blocked, from the 4 snapshot-class blocks.
- Expected with the fix: about 0 s. A refusal can only recur if the evidence moves across the reads; then the next sweep retries, and the attestor backstop is unchanged.

## Risks
- The `/v1/portfolio/positions` read is per-account rather than per-market. It costs one limiter token per mismatched window.
- The 5 s worker thread is abandoned on timeout. It is a daemon thread and holds no lock.
- Ownership of the position rests on our signed, account-scoped endpoint. The row identity check only fires if the venue ever adds an account field (production rows have only `positionId`). Fill ownership still requires our activity feed.
- The staleness test relies on the venue's `updateTime` and `lastTransactTime` sharing a clock. A missing updateTime refuses.
- An absent row is treated as net 0 only for matched gross. A matched window whose row disappeared for some other reason would still need activity ownership and terminal orders.
- 1555z/1600z: we inferred that the fix would have helped from the refusal pattern. The fresh venue net was not directly observed.
