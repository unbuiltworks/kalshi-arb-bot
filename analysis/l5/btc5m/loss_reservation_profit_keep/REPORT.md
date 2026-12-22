# Loss reservation and accumulation: 11 traded windows, 2026-12-22

Release traded: `631b6c9a6`. Campaign 1 = 02:30-02:55Z (4 traded windows). Campaign 2 = 04:15-05:10Z (7).
Prices and fills are the venue's. Settled results are ledger-settled and match the account snapshot (section 3).
Anything called modeled is not a fill.

## 1. Loss reservation

**Defect.** A closed window's fills stay in the shared reservation at gross cost until the venue settles it, about
100-190 s into the next window. The campaign loss check added that gross cost to the next opening's worst case. A
finished pair that could not lose anything used $0.47-0.94 of the $0.70 room. When the finished market has a
residual loss, that loss was also already taken off the room by `pending_worst_case_usd`.

**Effect.** 221 decision steps in 8 of 12 windows had a complete opening set refused with
`WORST_CASE_EXCEEDS_ROOM`. In all 8 the earlier window's proven worst case was a gain, so its charge would have been 0.

| window | refused steps | first / last (s) | outcome |
|---|---|---|---|
| 0420z | 21 | 4 / 121 | opened after settlement |
| 0425z | 14 | 7 / 90 | opened after settlement |
| 0430z | 33 | 4 / 188 | no trade |
| 0440z | 29 | 5 / 195 | no trade |
| 0450z | 32 | 14 / 203 | no trade |
| 0500z | 36 | 4 / 209 | no trade |
| 0505z | 27 | 4 / 153 | opened after settlement |
| 0510z | 29 | 6 / 190 | no trade (book already 0.79+ at the first step) |

This shows the loss check would have passed. It does not show that those openings would have filled or paid.

**Switch** `L5_BTC5M_FINISHED_WINDOW_WORST_CASE=ON` (default off; `src/l5_btc5m_finished_loss.py`). A closed window is
charged at its fee-inclusive worst case, never below 0, only while a full venue proof stands: every order read by id
and terminal, filled quantity, price and commission readable and equal to the ledger, holdings equal to the venue
position (or its close-time reading, or no row for equal legs), no open order in the market, reading under 300 s old,
ledger unchanged since. Otherwise the charge is gross, as today. Unchanged: the $0.70 halt, the $2.00 gross cap (it
still counts the finished window in full), side, account and daily limits, and what the reservation holds. A residual
loss is still charged twice, which is conservative.

## 2. Accumulation

`+` = the purchase was paired; gain = quantity x (1 - purchase - completion).

| window | purchase | completion | result |
|---|---|---|---|
| 0230z | DOWN .07@.21, .07@.16 | UP .14@.81 | +.0007 |
| 0230z | DOWN .12@.13, .12@.08 | none | -.0252 |
| 0240z | DOWN .06@.35; UP .08@.26 | .65; .74 | .0000 |
| 0255z | UP .11@.13; .08@.13 | .61-.86 | +.0197 |
| 0415z | UP .07@.19 | .81 | .0000 |
| 0415z | UP .07@.14 | none | -.0098 |
| 0420z | UP .12@.09 | .91 | .0000 |
| 0425z | DOWN .07@.24; .05@.22 | .68; .73 | +.0081 |
| 0425z | UP .09@.14, .09@.09 | none | -.0207 |
| 0435z | UP .06@.20 | .78 | +.0012 |
| 0435z | UP .05@.22 | none | -.0110 |
| 0445z | seven DOWN purchases, five round trips | .71-.90 | +.0011 |
| 0455z | UP .08@.25 | none | -.0200 |

0235z and 0505z made no accumulation purchase. Paired +.0308, unpaired -.0867, net **-.0559**. Openings locked
+.5162; the windows settled +.4603.

**Why the completions failed.** The completion price is capped where it restores the locked profit, about a $1.00
pair. In every failure the market had passed that cap before or just as the completion went out:

| window | cap | other side's bid when placed | then |
|---|---|---|---|
| 0230z | .89 | .92 | unusable book by 244 s |
| 0415z | .85 | .87-.91 | .98 |
| 0425z | .88 | .90, first send refused as stale | .98 |
| 0435z | .77 | .82 | .97 |
| 0455z | .75 | .74 on the refused stale send, .77 when placed | .98 |

So a purchase could earn roughly nothing when it worked and lost its whole cost when it did not. The ranking also
prices a failed completion as a one-tick loss instead of the full cost.

**Switch** `L5_BTC5M_WW_PROFIT_KEEP=ON` (default off; `src/l5_btc5m_profit_keep.py`).
1. Keep: after a profitable opening, no purchase may take the worst case, all outstanding orders counted, below 75% of
   the best floor reached. Oversized purchases are cut, or dropped under 0.05. Completed round trips raise the budget.
2. Recover: when an uneven position has stood 20 s and the bid is above the cap, the maker completion may follow the
   bid, provided the position still ends at or above 75% and better than it is now. The added pair may cost over
   $1.00; the whole position still settles positive on both outcomes. `{"recover": false}` keeps rule 1 only.

**Modeled** on the actual fills, rule 1 only, assuming the same completions fill:

| retained share | final floor, 11 windows |
|---|---|
| actual | +.4603 |
| 60% | +.4845 |
| 75% | +.5051 |
| 90% | +.5114 |
| 100% (no purchase that spends profit) | +.5162 |

Read this carefully: on these windows less accumulation was always better. The switch bounds what accumulation can
give back. It does not show that accumulation adds profit. The 75% value was chosen as a bound, not fitted.

## 3. Venue reconciliation

The account service builds its figures from the venue's trade journal, separately from the lane ledger.

| | lane ledger | account snapshot change | equity-headroom change | fees |
|---|---|---|---|---|
| campaign 1 | +.2464 | +.2464 | +.2464 | .00 |
| campaign 2 | +.2139 | +.2139 | +.2139 | .02 |
| total | **+.4603** | **+.4603** | **+.4603** | .02 |

No booking lacks a venue result, no unresolved item was added, and the .02 is the two opening takers. Rewards and
rebates: none credited, none counted.

## 4. Correction after the admission check

The code default keeps 75%. From a $0.05 opening that leaves $0.0125, less than one minimum-size (0.05) purchase at
mid prices, and the offline admission check fails its accumulation scenarios at 0.75, 0.70 and 0.65. At 0.60 it passes:
$0.02 buys 0.05 at up to 0.40. The next package therefore sets `L5_BTC5M_WW_PROFIT_KEEP={"retain": 0.60}`
explicitly. That gives back more: the modeled 11-window floor is +.4845 at 60% against +.5051 at 75%.

## 5. Owner review of `d29090405`: one fill could count twice (fixed)

**Confirmed.** Two opposite ledger rows naming one venue order (0.50 at 0.50, equal legs, no position row) were
accepted as a matched pair and charged zero loss. The switch was never on in a deployed release.

**The proof now also requires**, for every order: a venue order id used by only one of our rows; a record that states
that id and this market; for every fill, `outcomeSide`, `side` and `intent` all present and together meaning a buy of our
side (a DOWN buy is stated as `ORDER_SIDE_SELL` / `OUTCOME_SIDE_NO` / `ORDER_INTENT_BUY_SHORT`), and our quantity and
limit price. The position list must carry the venue's end-of-list flag and no further page, and both list responses must
have a recognised shape: the previous readers turned an unrecognised reply into an empty list. Otherwise: gross.

**Withdrawn claim.** An earlier version of this report said the proof passed on the real records of all 11 windows.
That check filled in quantities from our own rows. Section 7 states what venue data alone shows.

## 6. Previous-window check: the same gap (fixed, always on)

`matched_no_row_evidence` lets the next window trade after a matched pair that has no position row. It accepted 21 of 23
bad cases, including one fill named by two rows. Both checks now use one parser (`l5_matched_verification`):
`checked_orders` for orders, `complete_rows` for lists. The previous-window check also requires a complete position list
without a row for that market. An incomplete list ends the check: a close-time record or a settlement reading no longer
stands in for it. It applies at close, in the next window, after a restart and in the durable-stop reconciliation, with
the read retry on or off. It has no switch and does not depend on the loss discount.

Several executions of one order count once, at the venue's cumulative quantity.

**Cost.** If the venue omits any required field, the next window sits out until the earlier one settles.

## 7. What venue data alone shows for the 11 windows

No venue reading was made for this section: this session has no venue access, and running the read-only recovery service
would be a deployment. Sources: the session reports, and order lookups recorded in September.

| evidence from the venue | windows |
|---|---|
| position row at close states both quantities, equal to the ledger | 5 (0230z, 0415z, 0425z, 0435z, 0455z) |
| no row, and the venue's filled quantity for every order equals the ledger (56 orders) | 6 (0235z, 0240z, 0255z, 0420z, 0445z, 0505z) |
| order id, market and side stated by each order record | unknown for all 11: not logged |
| the full new proof | **0 verified, 11 unknown** |

Fields in recorded single-order lookups:

| field | filled UP | filled DOWN | cancelled |
|---|---|---|---|
| id, outcome, side, quantity, filled, remaining, price | seen | seen | unknown |
| intent | seen | seen | unknown |
| market | seen (2) | unknown | unknown |
| state, average price, commission | seen | seen | seen |

"Unknown" means the saved copy left the field out, not that the venue does. The live order stream carries all of these
fields today, but it is a different feed. The five position rows parse under the strict reader; the position list's
end-of-list flag was seen on 2026-09-25 and 2026-12-07, both times on an empty list.

## 8. Venue verification, 2026-12-22 06:33-06:36Z (supersedes the unknowns in section 7)

One owner-approved run of the read-only recovery service at `67f19705f`, 1.2 s between requests. All 100 orders with a
venue id in the 11 windows were read, none unreadable. Evaluated with the code at `cccd66662`.

| order group | orders | id, market, outcome, side, intent, state, price, quantity, filled, remaining, average price, commission |
|---|---|---|
| filled UP / DOWN | 31 / 35 | all stated |
| cancelled UP / DOWN, nothing filled | 11 / 19 | all stated |
| rejected UP / DOWN, nothing filled | 1 / 3 | all stated |

- Order proof (identity, side, terms, fill per order, totals): **11 of 11 windows**.
- Previous-window check: passes for the 6 matched windows; refuses the 5 unmatched ones, as designed.
- Finished-window loss proof: **11 of 11** (6 matched with no position row, 5 by the position row recorded at close).
- Venue cost equals our recorded cost in all 11 windows.
- 55 spoiled copies of these real records (id, market, intent, price or fill altered): all refused.
- Position list: complete, end flag true, empty. Open-order list: complete, empty.

Limits: the lists are today's, after settlement, not those at each close. Per-order ledger cost is not in the session
reports, so cost was compared per window. A position page with rows in it has not been seen with its end flag. A further
66 ledger rows have no venue id: the session reports do not count them as submitted and list no uncertain submission.
