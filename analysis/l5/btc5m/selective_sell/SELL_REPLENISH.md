# BTC5m sell-then-replenish: offline counterfactual (MODELED, not realized)

**Every number below is MODELED.** None of it is realized P&L. Offline replay has not been shown to have
parity with live execution in this lane. Nothing here touches the live controller, and nothing here is
proposed for integration.

The question: we hold contracts of side S. S's executable bid rises above our cost. Do we gain by selling
them and buying S back cheaper later in the same window, compared with holding to settlement? There is
no short selling: we can sell only contracts filled at or before the decision time.

Prior result (`SELL_STUDY.md` / `SELL_TAPE_RESULT.txt`, unchanged): `SELL_UP_d` modeled +0.07 to +0.09
per contract on the November 2 s top-of-book tape. That tape had no depth, synthetic 1-contract
entries, a pre-patient regime and no maker sell. It was labeled a hypothesis.

## 1. Data used (the best in the repository)

| Tier | Source (branch @ path) | Windows | Settlement | Inventory | Book |
|---|---|---|---|---|---|
| A | `dev/l5-btc5m-friday-reference` @ `analysis/l5/btc5m/friday_reference/data/{steps,fills,settlement}.csv` | 24 (campaign `btc5m-campaign-20261204-1505z`) | **venue** (`VENUE_SETTLEMENT_PNL`) | 194 real venue fills | authenticated WS top of book with touch size, about 5 to 7 s steps |
| B | `dev/l5-btc5m-exec-attribution` @ `analysis/l5/calibration/data/btc5m_{book_series,orders}.jsonl.gz` | 36 with our fills (26 not in A); 22 "decisive" | **proxy**: last UP mid at t >= 250 s. It agrees with the venue in only 7 of 10 overlapping Friday windows | real venue maker fills (fill time = `lastTransactTime`) | the same kind of book, about 5 s steps |

Validation: Tier A HOLD reproduces the venue-settled campaign result exactly (**+$0.0312**).

Not available anywhere in the repository: BTC trade prints, depth beyond the touch, sub-second books,
books for the patient campaigns (`wwpatient-*`), or our own sell fills (there are none).

## 2. Model (`sell_replenish_study.py`, output `SELL_REPLENISH_RESULT.txt`)

- Inventory is the live fills exactly as they happened. Each lot counts from its venue fill time.
- **Trigger.** At the first step before `T_SELL` (240 s) where S's own **bid** >= average held cost of S + `d`.
- **Taker sell.** Executes `L` steps later (L = 1, about 5 s) at S's own bid *at that step*. Size is
  min(held, 0.5 x touch size). Fee is ceil-cent(coef x p x (1 - p)) per contract, with coef 0.11 as the
  conservative base.
- **Maker sell.** Posts at S's own ask `L` steps later. It fills only if a later step's own bid is >= post
  + 1 tick (trade-through, so queue position cannot fake a fill). Fee 0.
- **Replenish.** At the first later step with own **ask** <= net sell - `r`:
  - Taker: buys `L` steps later at the ask *then*, size min(sold, 0.5 x ask size), plus fee.
  - Maker: posts at own bid, filled only by a trade-through. Fee 0.
  Any quantity not replenished stays flat.
- One sell/replenish cycle per side per window. Compared with HOLD of the same inventory: the delta in
  the settled outcome, and the delta in the worst-case settlement floor (min over UP/DOWN).
- Grid: d in {.03, .05, .10, .20}, r in {0, .03, .05}, sell/replenish in {taker/taker, maker/maker,
  maker/taker}. Sensitivity runs vary L in {0, 1, 2, 3}, coef in {.07, .11, .15}, haircut in {.2, .5, 1},
  and T_SELL in {120, 180, 240}.

## 3. Results (MODELED). Delta = sell-replenish minus hold, in $ for the live position sizes (about 0.4 contracts per window)

**Tier A (venue settlement, n = 24 windows, 18 active):**

- **All 36 grid cells are negative.**
  - Taker/taker: per contract sold, from -0.022 (d .03, r .05) to -0.101 (d .20, r 0).
  - Maker/maker: from -0.020 to -0.138.
  - Maker/taker: from -0.054 to -0.175.
- Base cell (taker/taker, d .05, r .03): total -0.1325, -0.036 per contract sold. Windows positive/negative:
  6/12. Worst window -0.064, best +0.036. Bootstrap 95% CI of the total: [-0.37, +0.07].
- Worst window over all cells: -0.25 (d .10). The worst-case floor falls in every cell (down to -0.25).
- Sensitivity (base cell):
  - Latency: L = 0 gives -0.009 per contract, L = 2 gives -0.017, L = 3 gives -0.072.
  - Fee: coef .07 gives -0.031, coef .15 gives -0.045.
  - Haircut has almost no effect, so touch depth is not binding at these sizes.
  - T_SELL: 120 s gives -0.018, 240 s gives -0.036.
  - **No setting is positive.**

**Tier B, all 36 (proxy settlement):** mixed and centred on zero. Base cell -0.005 per contract. The best
cell (taker/taker, d .20, r .05) is +0.019 per contract, total +0.12, 16/16 positive/negative windows. All
maker-sell cells are negative. The base-cell CI is [-0.44, +0.40]. The sign flips with latency (L0 -0.048,
L2 +0.024) and with fee.

**Tier B, decisive only (n = 22):** 35 of 36 cells are negative. The single exception is +0.0003 per contract.

Across tiers, positive cells appear only under proxy settlement, only for taker/taker, and only at
isolated parameter points. That pattern is consistent with selecting from noise across a 36-cell grid.

## 4. Verdict

- **The earlier +0.07 to +0.09 per contract hypothesis is not supported, and on the best evidence it is
  refuted.** With real fills, executable bids and asks, the touch size, about 5 s latency and a
  conservative fee, selling appreciated inventory and replenishing gives a lower settled outcome on
  venue-settled data in every parameter cell. It also always lowers the worst-case floor. The mechanism is
  plain: the sell pays the spread (or, as maker, fills only on adverse trade-through), the fee is paid
  twice, and appreciation on these windows tends to persist. Replenishment happens mostly in windows
  that then reverse against us.
- **Evidence sufficiency: insufficient to *establish* any effect in either direction at conventional
  confidence.** Tier A has 24 windows and CIs span zero. Tier B settlement is a proxy, and that proxy is
  wrong in 3 of 10 checked windows. The evidence is sufficient to say there is **no support for
  integration** and no reason to pursue this before the data below exist. Keep it in the evidence index
  as "not distinguishable from noise / negative".

## 5. Recording needed for a decisive test (if the owner wants one)

1. **Books for real patient-campaign windows.** Authenticated WS books with at least 5 levels per side,
   recorded on every change (not 5 s steps), for every `wwpatient-*` live window. Store them with the
   window's own fills.
2. **The public trade print stream** (price, size, aggressor side, timestamp) for the same markets. Only
   this can model maker-sell queue fills honestly; the trade-through rule used here is a lower bound.
3. **Venue settlement for every recorded window.** The STEP log read lacked it for 96 of 112 windows.
4. **Measured sell-side latency and fee** from a small number of real sell orders. Sell has never been
   executed in this lane, so both are assumed. That needs owner approval and is **not** proposed here.
5. Sample size: at the observed per-window SD (about 0.03 to 0.05 $ at 0.4 contract), detecting a 0.02 per
   contract effect needs roughly **300+ venue-settled windows**.

Reproduce:
```
git show origin/dev/l5-btc5m-friday-reference:analysis/l5/btc5m/friday_reference/data/{settlement,steps,fills}.csv > fr_{..}.csv
git show origin/dev/l5-btc5m-exec-attribution:analysis/l5/calibration/data/btc5m_book_series.jsonl.gz > books.gz
git show origin/dev/l5-btc5m-exec-attribution:analysis/l5/calibration/data/btc5m_orders.jsonl.gz > orders.gz
python3 analysis/l5/btc5m/selective_sell/sell_replenish_study.py <dir with those files>
```
