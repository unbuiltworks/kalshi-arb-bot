# BTC5m taker recovery fill: fee booking and the 1910z reserve block

Window 19:10Z, 2026-12-15, maker-hybrid lane, release c2c8bb95. Offline code
investigation only: no venue, account or deployment read was made. No order
ids, balances or account data are recorded here.

## 1. What happened, in numbers

The opening's DOWN post-only leg was rejected. The opening-recovery path
(`_mh_fallback_step`) crossed DOWN 0.5 at limit 0.41; the venue executed it at
wire 0.61, own price 0.39. Window inventory: UP 1.5 for 0.780, DOWN 1.0.

| Figure | Value | Built from |
|---|---|---|
| Fills at executed price | 0.780 + 0.195 + 0.230 = 1.205 | `filled_cost` per order row |
| Session report `by_strategy` payoff if DOWN | -0.205 | fills only (fee lookup read 0, see 2.3) |
| Session report `reconcile.ours` DOWN cost | 0.435 | `inventory()` = 0.425 fills + 0.010 fee |
| Plan trace `payoff_if` DOWN | -0.215 | `_profit_lock_state`: fills + fee |
| Lane settlement ledger `settlement_pnl` | -0.215 | `inventory()`: fills + fee |
| Account ledger booking of the market | -0.205 | inferred: lane -0.215 less the -0.01 gap the lane added |
| Venue activity-feed result | -0.215 | inferred: booking -0.205 plus the publisher's -0.01 row |

**The two quantities that differ by 0.01 are the account ledger's booked
result (-0.205) and the venue activity feed's result for the same fills
(-0.215). The cent is a taker fee, not a price difference.**

## 2. Code trace

### 2.1 The fill is booked at the venue's executed price, not the limit

`Btc5mExecutor._read` (`src/l5_btc5m_execution.py`, "THE VENUE'S EXECUTION
PRICE, NOT OUR LIMIT") books `cum * own(avgPx)` and marks the row
`VENUE_AVG_PX`; the limit is used only when the venue states no average.
`_mh_fallback_step` sends the leg `post_only: False` and reads it through
`_taker_open_settle` -> `_read`. With avgPx 0.61 the row costs 0.195, not
0.205. The limit premium (0.41 - 0.39) x 0.5 is also exactly 0.01, which is
why "limit versus fill price" looked plausible; it is ruled out because the
published fills feed carries the executed price (`_executed_price`,
`src/l5_btc5m_runner.py`) and the account ledger refuses a feed price that
differs from its own order read.

### 2.2 Where the lane charges the fee

One rule, in three places, now one function (`booked_order_fee`): the
venue's stated commission on the order row when readable and not negative;
otherwise, for a crossing order, `coef x qty x p x (1-p)` at the limit,
rounded UP to the cent; zero for a post-only order.

* `fees_paid` -> `inventory()` (when dynamic payoff sizing is on) ->
  `settlement_arithmetic` / `settle` (`settlement_pnl`, `fees_in_cost`).
* `_profit_lock_state` -> the plan's `cost_all_in` and `payoff_if`.
* `_mh_lots` -> the FIFO pair ledger.

Reproduced offline (tests): a stated commission of 0.01 gives DOWN cost
0.435 and settlement -0.215, the live figures. A stated 0.0000 gives -0.205.
No stated commission gives the formula fee 0.02 (0.0133 rounded up) and
-0.225. So the lane's -0.215 means **its order row carried a venue-stated
commission of 0.01**. The formula cannot produce a single cent here.

### 2.3 Why the session report said -0.205 (defect, fixed)

`Session.fees` keys `per_order` by VENUE order id. `_attribution_block` and
`_recovery_block` looked each fee up by CLIENT order id, found nothing, and
reported `venue_fees_usd` 0 for every strategy in every live report. The
`by_strategy` payoffs were therefore gross of fees: -0.205 beside a settled
-0.215. The same report's top-level `settled_net_usd` subtracted the fee
total from a settlement figure that already held it (`fees_in_cost`), which
would read -0.225.

This is the likely origin of "the venue showed a fee of 0 on that order":
the report's per-strategy fee was zero by construction. It is not evidence
of what the venue charged.

### 2.4 What the account publisher compares

(Publisher code read on `dev/l5-publisher-fill-normaliser` @ 6adac4bde; the
deployed publisher commit was not established.)

* `l5_venue_basis.compare`: `difference = venue - booked`. `venue` is
  `payout - cost - fees` from the activity feed's fills, each fill's
  `qty x price + fee` checked against the venue's own per-fill cost
  (`l5_venue_basis_report.normalise`). `booked` is the ledger row's
  `settlement_pnl`. `booked > venue` is `BOOKED_TOO_OPTIMISTIC`.
* `l5_account_journal.market_ledger` turns a negative difference into a
  reserve row `{market, usd: difference, reason: class}`.
* The lane's `l5_arm_reserve_allowlist._own_pending_rows` leaves a row out
  of the allowlist count only when its reason is one of three pending-
  settlement reasons. `BOOKED_TOO_OPTIMISTIC` is not one, so the row is
  `UNEXPLAINED / REASON_NOT_PENDING_SETTLEMENT`, the snapshot has one item
  more than the allowlist, and `check` returns `ITEM_COUNT_MISMATCH`.
* Separately `_own_not_in_account_ledger` adds `min(0, own - booked)` =
  -0.01 to the lane's day figure
  (`btc5m_losses_not_yet_in_account_ledger_usd`).

The block is the allowlist doing what it is written to do. It is not
weakened by this change.

## 3. Which number is right

The venue's cash is the activity feed: fills at 0.39 plus a 0.01 fee,
window result **-0.215** if the inference in section 1 holds. The lane's
settlement ledger and plan already say -0.215. The account ledger's -0.205
is one cent optimistic, and the publisher's own reserve row covers that
cent. The lane then adds the same cent again, so the account figure the
lane judges is one cent pessimistic. Nothing is understated.

The formula fee is 0.11 x 0.5 x 0.39 x 0.61 = 0.0131. A charge of 0.01 is
that amount in whole cents.

### Not determined offline

1. **Why the account ledger booked -0.205.** Its settlement-from-feed path
   (`settle_from_sibling_feed`) adds the commission from its own order read.
   Either that read stated 0 where the lane's read stated 0.01, or the
   market was booked through another path that carries no fee. Evidence
   that settles it: the publisher's retired row for the market
   (`pnl_provenance`, `fees_usd`, `sibling_feed_settlement.venue_order_reads
   [..].commission`).
2. **What the venue's order row states.** Evidence: the lane ledger row's
   `venue_fees`, `venue_fees_terminal`, `venue_fee_fields` and
   `venue_fees_corrections` for the crossing order, and the activity feed's
   per-fill fee for the same order. If the order row truly states 0.0000
   while the feed states 0.01, the lane's -0.215 is unexplained by this
   trace and section 2.2 must be revisited.
3. **The 0.230 leg.** 0.5 x 0.46 is assumed from the totals.

## 4. Does the block clear by itself

No. The reserve row exists while the account ledger's booking is better
than the venue's fills. The activity-walk confirmation of a feed-settled
row (`confirm_sibling_feed_settlement`) compares quantities and trade ids
and moves no money, so the booking is never lowered automatically. A lane
redeploy or disarmed restart re-reads the same snapshot each step and
refuses again. The UTC day rolling over clears only the lane's -0.01 day
addition, not the publisher's row.

It clears when one of these happens:

* the publisher's booking is lowered to -0.215 through its existing
  hash-pinned, lowering-only RESULT correction (publisher restart with the
  correction; then the row disappears and the lane's addition becomes 0);
* the owner adds the row to the lane's reserve allowlist (market, reason
  `BOOKED_TOO_OPTIMISTIC`, usd -0.01), which needs a new pin and applies to
  the campaign the allowlist names.

## 5. C102, 16:40Z, DOWN 0.27 x 0.06

Same code path. The formula fee is 0.11 x 0.06 x 0.27 x 0.73 = 0.0013,
under half a cent. A whole-cent charge is zero, so the order row, the
activity feed and both ledgers agree and no row appears. The first crossing
fill large enough to owe a whole cent was 19:10Z. Any crossing fill of
about 0.2 shares or more near mid will owe a cent.

## 6. What this branch changes

Lane only (`src/l5_btc5m_runner.py`, `src/l5_btc5m_execution.py`):

1. **Session report fee keying** (always on, report only):
   `_order_fee` looks a fee up by client id, then by the row's venue id.
   `by_strategy` payoffs and recovery kinds now carry their venue fees.
2. **`settled_net_usd`** (report only): a fee already in the settlement
   figure (`fees_in_cost`) is not subtracted a second time.
3. **`booked_order_fee`**: the three copies of the fee rule are one
   function, behaviour identical.
4. **`L5_BTC5M_TAKER_FEE_BOOKING_FLOOR`** (default OFF, exact `ON`): a
   crossing fill is never booked with a fee below the formula fee rounded
   up. It only raises a booked cost and changes no limit. At 19:10Z it
   would book 0.02 and -0.225. It is offered for the case in "not
   determined" item 2; it is not needed if the order row states the fee.

Not changed: the reserve allowlist, any risk, loss or capital limit, any
order-sending path, the publisher.

### Recommended publisher change (not implemented)

When the activity walk confirms a feed-settled row trade by trade and the
feed's fills cost more than the booking, lower the booking to the feed's
figure (lowering only). That removes this class of permanent row. It was
not written here because it changes a money ledger, the deployed publisher
commit and the booking path taken at 19:10Z are not established, and the
evidence in section 3 item 1 should come first.

## 7. Tests

`tests/test_l5_btc5m_taker_fee_booking.py`: 18 tests on the 19:10Z numbers
(venue-price booking, -0.215 with a stated cent, -0.205 parity with a
stated zero, the floor ON/OFF and exact-ON parsing, C102's fill, the report
keying and net figure, the lane's -0.01 addition, the allowlist still
refusing).

Run with it and passing: open admission v2, fill price accounting, recovery
activation checks, start latency, attribution, effective config, Dockerfile
import closure, payoff gate, dynamic sizing, maker hybrid, cycle taker,
runner, profit lock, both reserve allowlist files, winwin seed, execution,
end to end, e2e acceptance, F1234 all-off parity, cycle leg risk: 898 tests
in three runs, the 18 new ones included. The full suite was not run.
