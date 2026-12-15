# Account publisher: a sibling lane's commission, counted exactly once

Branch `dev/l5-publisher-commission-accounting`, from `95ef05e4f` (the
release on the account publisher service `l5-pmus-live`, image
`deploy/l5_pmus_live/Dockerfile`). Offline code change and tests only: no
venue, account or deployment read was made. No order ids, balances or
account data are recorded here. Line numbers below are at `95ef05e4f`.

## 1. What happened

BTC5m window 19:10Z, 2026-12-15. One crossing (non-post-only) DOWN order
filled 0.5 at 0.39; the venue's terminal order row stated a commission of
0.0100 (formula 0.11 x 0.5 x 0.39 x 0.61 = 0.0131; the venue charges whole
cents). Fills 1.205, payout 1.00.

| Figure | Value |
|---|---|
| Lane settlement ledger | -0.21500 (fee inside) |
| Publisher booking (`L5_LIVE_SETTLED`) | -0.20500 (fee nowhere) |
| Publisher venue-basis result | -0.21500 (payout - cost - per-fill fees) |
| Reserve row | `BOOKED_TOO_OPTIMISTIC` -0.01 |

The lane's reserve allowlist refused the unexpected row
(`ITEM_COUNT_MISMATCH`). That refusal was correct and is not touched.

## 2. Trace: how a BTC5m market is booked by the publisher

1. **Cost attestation.** `Runner.attest_other_strategy_cost`
   (`src/l5_pmus_live_runner.py:7193`) reads the lane's fills feed and OUR
   `/v1/order/{id}` row for each filled order, and calls
   `InventoryStore.attest_other_strategy_cost` with source
   `BTC5M_LEDGER_FILLS_CONFIRMED_BY_VENUE_ORDER_READS`
   (`l5_pmus_live_runner.py:7306-7309`), emitting `L5_OTHER_STRATEGY_COST`
   (`:7319`).
2. **The cost written** (`src/l5_live_execution.py:6124`). Per order the
   store checks market, cumulative quantity and average price, then
   accumulates `qty * px` and nothing else (`:6255-6256`). That sum is
   written as the leg cost (`:6290`, `:6297`). The docstring states the
   assumption: "a post-only maker buy fills at its limit" (`:6145`). The
   order row's `commissionNotionalTotalCollected` was never read on this
   path.
3. **Settlement.** `retire_settled_market` (`:7200`) computes
   `pnl = redeem - cost` from that leg cost (`:7309`), adds it to
   `realized_attributed` / `realized_today` (`:7358-7366`) and stores
   `settlement_pnl` on the retired row (`:7397`). Its log label said
   "Commissions and maker rebates are their own lines elsewhere and are not
   in settlement_pnl" (`:7431-7434`). The runner emits `L5_LIVE_SETTLED`
   (`l5_pmus_live_runner.py:3209`).
4. **Journal booked figure.** `l5_account_journal._booked` returns the
   retired row's `settlement_pnl` (`src/l5_account_journal.py:918-922`);
   the lifetime figure is the store's `lifetime_realized_usd`
   (`:3143`), the sum of those bookings.
5. **Venue basis.** `l5_venue_basis_report.build` compares the row's
   `settlement_pnl` (`src/l5_venue_basis_report.py:653-654`) with
   `l5_venue_basis.market_result`, whose result is
   `payout - cost - fees` from the activity feed's per-fill commission
   (`src/l5_venue_basis.py:237`). `compare` computes
   `difference = venue - booked` (`:312`) and classes `booked > venue` as
   `BOOKED_TOO_OPTIMISTIC` (`:323`).
6. **Reserve row.** `market_ledger` turns a negative difference into a
   reserve item `{market, usd, reason: class}`
   (`l5_account_journal.py:983-988`).
7. **Snapshot.** `build_snapshot`: `reserve = sum(items)` (`:1891`),
   `realized = lifetime + corrections` (`:1932`),
   `conservative lifetime = realized + reserve` and
   `conservative day = day + corrections today + reserve today`
   (`:2024-2025`), headroom = limit + conservative (`:2026-2030`).

### Where is the commission a "separate line"?

Only in two places, neither of which enters a total:

* the retire label (`l5_live_execution.py:7431-7434`), which is text;
* the snapshot's `trading.fees_usd` (`l5_account_journal.py:1936-1945`,
  `:2102`), a sum of per-fill fees from the activity journal. Its own label
  says it is "INSIDE a market's result (payout - cost - fees) ... shown
  here, never added again" (`:2104-2107`). It is not subtracted from
  `realized`, `conservative` or any headroom.

So on this path the taker commission was **in no booked figure at all**. It
was not double counted inside the publisher: the reserve row was the only
place the cent appeared, and the conservative totals were correct in amount
(-0.215) but carried it as an unexplained reserve item instead of as part
of the booking. (The lane then adds `min(0, own - booked)` to its own day
figure, so the lane judged the day one cent pessimistic; that is lane code,
not on this branch.)

### The unlike comparison

`l5_venue_basis_report.py:653-654`: a booking that is
`payout - qty x price` (fee-exclusive, from step 2) against a venue result
that is `payout - cost - fees` (fee-inclusive, `l5_venue_basis.py:237`).

The sibling feed-settlement form (`settle_from_sibling_feed`,
`l5_live_execution.py:6411`) was already like-for-like: it reads the order
row's commission (`:6696-6704`) and writes `cost + fees` (`:6759`). Only
the at-the-bound attestation (step 2) omitted it.

## 3. The fix

All in `src/l5_live_execution.py`. No change to `l5_venue_basis`,
`l5_account_journal`, the snapshot, any tolerance, limit or the reserve
allowlist.

* `sibling_order_commission(row, qty, price)`: one rule for the commission
  on another strategy's filled order, the rule the feed-settlement form
  already applies.
  * stated and >= 0: inside the cost (a stated zero is a fact);
  * stated and < 0: a venue credit, recorded beside the row, never inside
    (a rebate is not a cheaper fill; the venue being better is reported as
    pending by the existing journal logic and credited by no one);
  * absent or unreadable: `unstated_commission_bound` =
    max(published taker theta, 0.11) x qty x p x (1 - p), rounded UP to
    the cent. Never more optimistic than a whole-cent charge can be.
* `attest_other_strategy_cost` writes leg cost = fills + that commission.
  A zero commission, however written ("0", "0.0000"), leaves the figure and
  its text exactly as before. The attestation record gains a `commission`
  block only when there is a fee, a credit or an unstated order.
* `retire_settled_market` is arithmetically unchanged. When the attested
  cost carried a fee it stamps `fees_usd` and `fees_in_settlement_pnl` on
  the retired row, returns `fees_usd_in_settlement_pnl`, and the label says
  the commission is inside. Fee-free rows and their label are unchanged.
* `settle_from_sibling_feed`: arithmetic unchanged; the same label and
  marker when its (already included) fee is non-zero.

## 4. Why the fee is counted exactly once

1. Booking: `settlement_pnl = payout - fills - order-row commission`. The
   commission enters through the leg cost, the only input to `pnl`, once.
2. Venue basis: `venue = payout - fills - per-fill fees`. With the venue's
   two statements equal, `difference = 0`, class `AGREES`, no reserve row.
   The comparison code and its tolerance are untouched, so any real
   difference (order row vs fills) is still a reserve row.
3. Snapshot: `conservative = lifetime booked + corrections + reserve`. The
   fee is inside `lifetime booked` and nowhere else; `trading.fees_usd`
   stays display only.
4. Corrections: a RESULT correction contributes `result - booked NOW`
   (`l5_account_journal.py:1074-1087`). Legacy row -0.205 with RESULT
   -0.215 gives -0.01; a fee-inclusive row -0.215 with RESULT -0.215 gives
   0. Either way the total is -0.215.
5. History: retired rows are never recomputed (`ALREADY_RETIRED`); only
   markets attested after deploy use the new cost. No retroactive change.

## 5. Tests

New: `tests/test_l5_publisher_commission_accounting.py` (40 cases), real
store, real attestation and settlement writers, real journal and snapshot.

* 19:10Z actual numbers, per-side and netted forms: booked -0.21500,
  venue-basis difference 0, class AGREES, no reserve item
  (`reserve.items == 0`, the count the lane allowlist compares),
  conservative lifetime/day -0.215, cash identity closes, `fees_usd` 0.01
  shown and not subtracted again.
* A fee-exclusive legacy row is still reserved (-0.01,
  `BOOKED_TOO_OPTIMISTIC`): the protection is intact.
* Legacy row + RESULT correction to -0.21500: no reserve row, correction
  -0.01, total -0.215 (not lowered twice).
* Fee-inclusive row + the same RESULT correction: correction 0, total
  -0.215.
* Maker-only 18:40Z (1.5/1.5, cost 1.455): +0.045, strings unchanged,
  commission stated "0" and "0.0000".
* Maker rebate: not inside; venue better by a cent is pending, no reserve.
* Fractional taker 0.06 @ 0.27 (0.0013, zero cents): unchanged, no row.
* Rounding at formula 0.0049, 0.0050 (charged 0.00 and 0.01), 0.0131,
  0.0251: stated commission booked as stated and agrees; unstated booked
  at the rounded-up bound (0.01, 0.01, 0.02, 0.03), never a reserve row,
  excess reported as pending.
* Order row vs activity fills disagree (0 vs 0.01; 0.01 vs 0.02; 0.01 vs
  the unrounded 0.0131): a reserve row for the exact difference. Order row
  overstating: pending, not credited.
* The rule itself: stated, zero, bare string, negative, absent, empty,
  unparseable, NaN, Infinity.
* A refused attestation writes nothing.
* Historical replay: the 21 production windows of
  `tests/fixtures/l5_btc5m_held_bound_incidents_20261204.json` (all maker)
  through attestation and settlement in one ledger. Every booked string
  (leg costs, retired rows, attestation records, running lifetime totals)
  equals `tests/fixtures/l5_publisher_commission_fee_free_golden_95ef05e4f.json`,
  which was produced by the same replay on `95ef05e4f`.

Existing fixtures changed: four venue order-row builders in
`tests/test_l5_btc5m_runner.py`, `tests/test_l5_fills_url_interaction.py`
and `tests/test_l5_sports_ownership_attestation.py` omitted the commission
field; they now state a zero, as the venue's terminal rows do. Six existing
tests depended on that. No assertion was changed.

Runs (offline, serial):

* the new file: 40 passed;
* every test file that imports `l5_live_execution`, `l5_pmus_live_runner`,
  `l5_account_journal`, `l5_venue_basis` or `l5_venue_cost_attestation`
  (304 files) plus `tests/test_l5_pmus_live_image_closure.py`:
  9766 passed, 1 skipped, 18 failed. The same 18 fail on `95ef05e4f`
  unchanged (adopted-order tests in `test_l5_book_coherence`,
  `test_l5_multi_market_cycles`, `test_l5_own_terms_accounting`,
  `test_l5_ported_safety_fixes`, `test_l5_potential_exposure`,
  `test_l5_uncertainty_recovery`, `test_l5_shadow_controller_wiring`, and
  `test_removing_any_closure_module_fails_the_check`, which trips on a
  system `dist-packages` path in this sandbox). The image import-closure
  check itself passes.
* The full repository suite was NOT run.

## 6. Deployment notes

* **Service:** the account publisher, `l5-pmus-live`
  (`deploy/l5_pmus_live/Dockerfile`). No new module: the image file list is
  unchanged. The lane services need no change for this fix.
* **Environment:** none added, none changed. No limit, ceiling, tolerance
  or allowlist is touched.
* **Deploy requires the owner's approval for the exact commit SHA.** This
  branch was not deployed.
* **19:10Z at first boot.** The retired row stays -0.20500; this release
  never rewrites a retired row. If the hash-pinned RESULT correction is
  already in the corrections chain, it is skipped by id and keeps
  contributing `-0.215 - (-0.205) = -0.01`: no reserve row, total -0.215,
  nothing lowered twice. If the correction has not been applied yet, the
  reserve row remains until it is, and the lowering-only check still
  passes (result at or below booked and at or below venue).
* **Markets settled after deploy** with a venue-stated commission are
  booked fee-inclusive, agree with the venue basis and create no reserve
  row. No correction is needed for them.
* **Behaviour change to be aware of.** An order row that does not state a
  readable commission is now booked at the rounded-up bound (at least one
  cent per such order, since any positive amount rounds up). The repository's
  evidence is that terminal order rows state `0.0000` for maker fills
  (`analysis/l5/btc5m_accumulation/ECONOMICS.md`), in which case nothing
  changes. If the venue omits the field on maker rows, bookings become
  more pessimistic than the venue (reported as pending, never a reserve
  row, but the day figure is lower). Watch `L5_OTHER_STRATEGY_COST` for
  `commission.orders_by_basis.UNSTATED_FORMULA_BOUND_ROUNDED_UP`.
* **Rollback:** redeploy `95ef05e4f`. Rows booked fee-inclusive by this
  release stay as booked (they equal the venue result, so they produce no
  reserve row under the old code either). The extra row keys
  (`fees_usd`, `fees_in_settlement_pnl`, `commission`) are ignored by the
  old code.

## 7. Not verified

* Nothing here was run against the venue or the deployed service. That the
  19:10Z booking went through the at-the-bound attestation (and not the
  feed-settlement form with a commission read as zero) is inferred from the
  incident's log source name and the booked costs (0.780 / 0.425, fills
  only).
* Whether the venue always states the commission on a terminal order row
  by the time the publisher reads it at settlement. If a row states 0 and
  the fills later show a fee, the booking is optimistic by that fee and
  the existing reserve row appears, as designed.
* The 0.11 coefficient is the one the lane uses for 5-minute markets; it
  is applied here only as the floor of the unstated bound.
