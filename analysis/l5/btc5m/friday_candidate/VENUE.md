# Venue fees and order types used by the BTC5m lane

Read-only sources: code constants and their recorded provenance, the Friday
reference ledger (`../friday_reference/data/orders.csv`). The public venue
documentation was not fetched in this work; where the code records a reading of
it, that is cited as the code's record, not re-verified.

| Fact | Value | Source | Status |
|---|---|---|---|
| Taker fee formula | `theta * contracts * p * (1 - p)`, banker's rounding to the cent per fill | `src/pmus_fees.py:221-233` (`_fee`) | verified in code; the rounding rule is the code's record of the venue's rule, reproduced there against the venue's 99-row table |
| Taker coefficient, schedule | 0.095 (Taker Tier 1, this account) | `src/pmus_fees.py:53-57, 121` | code record |
| Taker coefficient, live market object | 0.095 seen 2026-11-19; 0.11 seen 2026-12-03 | `src/l5_venue_constraints.py:10-13`; `src/l5_btc5m_execution.py` `taker_fee_coef_floor` docstring | code record of two live reads that disagree; **current value not re-read** |
| Coefficient the gates use | max(market `feeCoefficient`, `L5_BTC5M_TAKER_FEE_COEF_FLOOR`); Friday floor 0.11 | `taker_fee_coef_floor`, accepted range [0.095, 0.25] | verified in code; Friday value from the Friday configuration |
| Maker fee | 0 charged; maker rebate tier 1 is zero for this account | `src/pmus_fees.py:122, 139-141` | code record |
| Fees actually recorded on Friday | `venue_fee` = 0.0000 on all 379 orders, including the 19 taker fills | `orders.csv` | verified from the ledger. Consistent with cent rounding at these sizes (largest taker quantity 0.08 contracts); whether the venue charged sub-cent amounts elsewhere is **not shown by this column** |
| Tick | 0.01 | `src/l5_venue_constraints.py:10-13` (live read 2026-11-19) | code record of a live read |
| Minimum quantity / increment | 0.01 contracts (`minimumTradeQty`) | same | code record of a live read; that the increment equals the minimum is **assumed** by the lane |
| `L5_BTC5M_VENUE_CONSTRAINTS=REQUIRE` | makes every decision hold unless the market object's tick and minimum quantity are present and plausible, and hold on disagreement with the lane's parameters | `src/l5_venue_constraints.py:49`, controller `VENUE_CONSTRAINTS_DISAGREE` | verified in code |
| Order type sent | `ORDER_TYPE_LIMIT` always | `src/l5_order_body.py` `build` | verified in code (same at Friday's commit 99e4a7bc) |
| Time in force sent | `TIME_IN_FORCE_GOOD_TILL_CANCEL` unless a caller passes another; no BTC5m caller passes one | `src/l5_order_body.py`; no `tif=` in `src/l5_btc5m_*.py` | verified in code. **`orders.csv` has no time-in-force column**, so this is not confirmed from the Friday ledger |
| Maker orders | post-only via `participateDontInitiate: true` | `src/l5_order_body.py` | verified in code |
| Taker orders | the same limit order with `participateDontInitiate: false` (a marketable limit that would rest if unfilled) | same | verified in code |
| Friday order mix | 359 post-only (175 filled, 64 cancelled, 120 rejected), 20 not post-only (19 filled, 1 cancelled) | `orders.csv` | verified from the ledger |
| Other documented types (IOC, FOK, market, batch) | documented by the venue per the code's note of 2026-11-17; never sent, acceptance for this account unverified | `src/l5_order_body.py:111-129` | code record; unverified |

Consequences for the candidate:

- The candidate's `taker_fee_usd` takes the larger of the unrounded and the
  cent-rounded fee, so rounding can never make a completion look cheaper than
  either reading.
- A taker is a good-till-cancel limit, not immediate-or-cancel: an unfilled
  remainder rests at the limit. One of Friday's 20 was cancelled unfilled. The
  floor guard counts such a remainder as an outstanding order like any other.
- The 120 post-only rejects are the venue refusing a maker that would have
  crossed; they cost nothing but consume order budget.
