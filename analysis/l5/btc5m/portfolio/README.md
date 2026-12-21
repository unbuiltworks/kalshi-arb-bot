# Portfolio add selector: three arms, historical attribution (2026-12-21)

OFFLINE. Controller sources unchanged from 757ab0d33. Selector and its tests are the owner's, from #251
7922142366, unchanged, in `research/` (not imported by any `src/` module). Nothing here is realized profit:
replay figures are MODELED (through-only fills on top-of-book); historical figures are settlement arithmetic
on recorded own fills.

## Arms (replay: `tests/research_portfolio_replay.py`)

- **stop**: no proposal admitted once both sides are held.
- **unchanged**: the controller as it is (combined accumulation and recovery ON).
- **selector**: `select()` filters the controller's own post-pair proposals. Value conditional on a fill is the
  controller's own estimate (book mid of the side less its 0.02 adverse haircut); fill probability is its fill
  table. Peak = running maximum of the locked floor. `risk_left` = 0 (no budget created).

Not available, stated rather than filled in: a fill-conditioned value estimate validated against outcomes; a
fill estimate validated against our own fills; any book data for Campaign 8. The pre-registered index model
inputs are recorded but the probability is not computed here.

## 239 recorded windows (12 Dec 19:00Z to 13 Dec 15:00Z), no book before first receipt

| opening | arm | settled sum | per window | + / - / 0 | two-sided | one-sided | worst window |
|---|---|---|---|---|---|---|---|
| default | stop | -9.62 | -0.0402 | 81 / 156 / 2 | 197: -0.56 | 42: -9.06 | -0.3236 |
| default | unchanged | -12.16 | -0.0509 | 82 / 157 / 0 | 197: -3.10 | 42: -9.06 | -0.3236 |
| default | selector | -10.01 | -0.0419 | 83 / 154 / 2 | 197: -0.95 | 42: -9.06 | -0.3236 |
| at bid | stop | -7.10 | -0.0297 | 93 / 145 / 1 | 206: +0.91 | 33: -8.01 | -0.3950 |
| at bid | unchanged | -9.78 | -0.0409 | 94 / 145 / 0 | 206: -1.78 | 33: -8.01 | -0.3950 |
| at bid | selector | -7.36 | -0.0308 | 95 / 143 / 1 | 206: +0.65 | 33: -8.01 | -0.3950 |

| difference | default | at bid |
|---|---|---|
| unchanged - stop | 37 better +0.60, 110 worse -3.15, net **-2.55** | 45 better +0.66, 126 worse -3.35, net **-2.69** |
| selector - stop | 20 better +0.35, 29 worse -0.75, net **-0.39** | 32 better +0.54, 25 worse -0.80, net **-0.26** |
| selector - unchanged | 100 better +2.58, 29 worse -0.43, net **+2.15** | 123 better +2.72, 28 worse -0.29, net **+2.43** |

Selector activity: default 159 clips admitted in 61 windows out of 7,977 two-sided decisions; at bid 211 in 72
out of 8,675. Refusals: no edge at the controller's value 1,562 / 1,689; retention or risk 1,024 / 1,149;
not ready 247 / 379; re-price of a resting order 171 / 155.

Worst-case floor against stop, windows two-sided at stop: unchanged lowers it in 102 / 112 windows
(sum -1.63 / -1.31); selector lowers it in 24 / 16 and raises it in 25 / 41 (sum +0.08 / +0.60).

One-sided windows are identical in all three arms: the selector does not act before both sides are held.
They carry -9.06 (default) and -8.01 (at bid), more than the whole post-pair effect.

Per window: `portfolio_239_all_windows.csv` (opening cost, later buys and cost, both payoffs before and after,
residual, fees, differences). Full records: `portfolio_239_all.json`.

## Campaign F, six recorded windows (lane rows about 5 s apart; winner inferred from the last bid)

Modeled arms (`portfolio_F.json`, `portfolio_F_windows.csv`): default stop -0.2391, unchanged -0.2444,
selector -0.2391; at bid stop -0.3900, unchanged -0.3805, selector -0.3648. 15:15 and 15:20 are one-sided
and identical in every arm (-0.12 / -0.21 default; -0.13 / -0.23 at bid).

Historical fills (`hist_f.json`): 16 fills after both sides were held, settled contribution +0.0064.
The selector would have taken 5 (+0.0058) and refused 11 (+0.0006): 9 for no edge at the mid-based value,
and all 5 in 15:10 on retention (peak 0.005). Book at submit is up to 3.7 s old.

## Campaign 8, authenticated fills (`hist_c8.json`)

37 fills after both sides were first held, in 12 windows, settled contribution +0.1284 (the earlier +0.1262
counted from the first balanced pair; this counts from both sides held). 36 of 37 pass the selector's risk and
50% peak-retention test. The one refused is 05:35 UP 0.12 @ .77 (floor already negative). **Valuation
unavailable for all 37**: no book for 14 Dec is in the research environment, so whether the selector would
have taken them is not known. 05:50: all 9 later fills pass retention. 06:00: both pass.

## Reading

In this model, buying after both sides are held loses money on net under either rule. The selector removes
most of the unchanged controller's post-pair loss but does not beat stopping. Campaign 8's actual later fills
were positive; the model does not reproduce that, and it has not been shown to match live fills.
