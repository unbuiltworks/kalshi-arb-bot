# Dec 31 2026 vs Dec 30 2026, BTC 5m, matched 00:00–14:45 UTC cohort (178 starts each)

Answer to the #260 handoff of 2027-01-01 04:31Z. PMData access from the research environment is
usable (per-slug L2, on-chain fills and trades for all 178 Dec 31 starts downloaded, 534 files, zero
missing; Dec 31 day bundles were not yet built, Chainlink BTCUSD streams available). The fixed 18:40Z
packet was not downloaded or read: the cohort pull stops at the 14:45Z start. Aggregates only; no
wallet rows, addresses or transaction ids in this file.

Correction 2027-01-01 15:40Z: the first version of this table compared the residual sign against a
'yes'/'no' label while the window file carries 'Up'/'Down'; the direction rows were wrong and are
replaced by the two rows below, computed with the explicit map (verified against L2
`market_resolved` on a 60-window sample, 60/60).

Pipeline: `scripts/fetch_cohort.sh` → `scripts/day_pipeline.py` → `scripts/cohort_compare.py`.
Fills are the exchange's on-chain fill events with operator aggregate rows removed (dedup check:
on-chain cost / activity cost = 1.000 Dec 30, 0.999 Dec 31), timestamped from block time −1.2 s and
joined to the L2 touch at that instant. Pair cost is incremental FIFO matching at fill time, not a
retrospective side average.

| | Dec 30 | Dec 31 |
|---|---:|---:|
| Active starts (of 178) | 140 | 168 |
| Trading P&L (merge + redeem − cost) | −$1,368 | +$10,370 |
| Gross cost | $73,168 | $112,610 |
| Win / loss windows | 52 / 88 | 74 / 94 |
| Two-sided windows (≥50 tokens each side) | 63% | 71% |
| Tokens per window, median | 1,109 | 1,500 |
| Fills per window, median | 15 | 24 |
| Maker share of $ | 98.2% | 96.4% |
| Fills at the touch | 60% | 61% |
| His share of favorite-side touch $ | 1.6% | 1.8% |
| His share of all printed $ | 1.4% | 1.9% |
| First fill, median seconds | 64 | 35.5 |
| First fill on the favorite | 36% | 38% |
| First fill price, median | 0.41 | 0.40 |
| Windows with an opposing-side fill | 98 | 127 |
| Opposing side first fill, median seconds | 175 | 141 |
| First-leg VWAP, median (two-sided windows) | 0.464 | 0.477 |
| Second-leg VWAP, median | 0.608 | 0.248 |
| First + second leg VWAP, median | 1.007 | 0.888 |
| Windows whose pair cost < $1 | 49% | 61% |
| FIFO matched quantity | 58,979 | 102,735 |
| FIFO pair cost, quantity-weighted | 0.989 | 0.873 |
| Residual exposure, median tokens | 401 | 480 |
| Net residual on the winning side (active windows) | 21% | 30% |
| First leg on the winning side | 39% | 46% |
| Merges (count, median seconds, inside window) | 69, 240 s, 94% | 113, 205 s, 98% |
| Maker / taker rebates credited in the period (all series) | $143 / $12 | $192 / $7 |

## Reading

* **Same behaviour, different tape.** Entry price (0.40–0.41 first fill), favorite-first rate
  (36–38%), maker share (96–98%), touch share (1.6–1.8%) and cheap-hedge share (39–40% of tokens at
  ≤ 0.10) are the same on both days. The first leg was bought at 0.46–0.48 both days.
* **The whole difference is the second leg.** On Dec 30 the opposing side was bought at a median 0.61:
  the market had moved against the first leg and he covered expensively (pair cost 1.007, a locked
  loss plus a residual). On Dec 31 the opposing side was bought at 0.25: the first leg was right more
  often (first leg on the winner 46% vs 39%) and the hedge was a cheap underdog bid (pair cost 0.888, a
  locked gain). His net residual ended on the losing side in 75% (Dec 30) and 70% (Dec 31) of active
  windows; the strategy's profit is in the pairs, and residual exposure is a cost he pays for being
  two-sided late. Windows where the residual was right won 84–87% of the time, wrong ones 24–27%. Pair allocation explains the improvement, as the recovered ledger suggested, but the
  chronology shows it is a consequence of which way BTC moved after the first leg, not of a pairing
  signal. Fill-time pair cost therefore is not usable as an entry signal.
* **Fees.** Rebates are 1.8% (Dec 30) and 1.9% (Dec 31) of trading P&L magnitude; the economics are
  not rebate-driven on either day.
* **Coverage.** 140 and 168 active of 178 starts; an absent window in the activity feed is matched by
  an absent wallet fill in the on-chain record, so inactivity is real, not a missing row.

## Not done

* Chainlink BTCUSD streams were downloaded but not joined here; a move-after-first-leg decomposition
  against the reference price is the natural next step if the owner wants it.
* The 18:40Z packet remains unread.
