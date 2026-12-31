# mo-money (Polymarket `0x32ed…8ec3`) — full reconstruction and replication spec

Scope: every observable action of the Polymarket trader **mo-money** (proxy wallet
`0x32ed2e546b187ca15e2841edc82b22c713cf8ec3`, pseudonym Amazing-Mail) from first activity
(2026-06-11) through 2026-12-31 15:51 UTC, reconstructed window by window, plus order-book
microstructure on three full days (2026-07-15, 2026-12-04, 2026-12-30) from PMData.

Everything below is derived from public data. Nothing here is his code. Rules are stated as
measured regularities with the evidence next to them.

## 1. Data sources and what each one is good for

| Source | Used for | Caveats found |
|---|---|---|
| `data-api.polymarket.com/v2/activity?user=` | **Canonical cash record**: every TRADE (price, size, usdc), MERGE, REDEEM, MAKER/TAKER_REBATE, REWARD. 1,186,043 rows. | Complete (matches on-chain cost within 0.4%). |
| `data-api.polymarket.com/v2/trades?user=` | nothing | **Lossy**: returned 74k trades vs 974k TRADE rows in activity; whole windows missing. Do not use. |
| `data-api.polymarket.com/v2/positions?user=` | nothing | `realized_pnl` is not cash P&L (shows +$40k/day on days he lost). Do not use. |
| `v2/leaderboard?user=` | sanity | Default window is **day**, not all-time. |
| PMData `onchain_fills` (Polygon) | maker/taker role per fill, counterparties, all-participant prints | Mint-path matches add an extra aggregate row against the exchange operator `0xe3333700…00aa`; those rows double count and carry the wrong role. Drop any row whose counterparty is that address, then roles are correct. |
| PMData `l2` (yes book) | touch/mid at fill time, full depth, `market_resolved` winner | `market_resolved` agrees with his REDEEM outcome 255/255. Absent 2026-08-07..11-17 (use last mid before close: 288/288 correct on Dec 4). |
| PMData `trades` (WebSocket) | millisecond timestamps via `trade_id` = tx hash | `trade_id` is null on 2026-12-30 (0 of 900k). Fallback: block time − 1.2 s (block lag median 0.68 s, p95 1.65 s). |
| PMData `chainlink/streams/BTCUSD` | reference price | Is **not** the exact resolution source: price-at-boundary rule matches resolution only 254/288 (266 with −10 s offset). Use L2 resolution. |

Quota note: Day Bundles cost 72 units per series-day for 5m. Three days × 3 data types ≈ 650 units used.

## 2. Lifetime results (all series, settled windows, 2026-06-11 → 2026-12-31)

| Metric | Value |
|---|---|
| Windows traded / settled | 137,013 / 123,265 |
| Contracts bought (cost) | $21.61M (sells: 9 fills, $320 total — he never sells) |
| Merge proceeds | $8.76M |
| Redeem proceeds | $13.50M |
| **Trading P&L** | **$649,531** |
| Maker rebates / taker rebates / rewards | $67,785 / $10,826 / $4,746 |
| **Total** | **$732,887 over 204 days = $3,593/day** |
| Median day / worst day / best day | $3,597 / −$5,492 / +$13,086 |
| Negative days | 27 of 204 |
| Max drawdown (cumulative daily) | −$8,503 (2026-10-20) |
| Peak capital deployed (open cost), per-day median / p90 / max | $3.7k / $6.3k / $14.9k |

The trading P&L matches the independent BotRanked figure quoted in issue #260 (+$654k lifetime
excluding rebates), so the reconstruction is complete.

Capital efficiency is the point: ~$4k of inventory at risk at any moment, recycled every 5 minutes,
produces ~$3.6k/day.

### By series (cost-ranked)

| Series | Windows | Cost | P&L | Win rate | Both sides | Fills/window |
|---|---:|---:|---:|---:|---:|---:|
| btc-5m | 46,767 | $14.85M | $408,491 | 54% | 62% | 11.8 |
| btc-15m | 15,410 | $4.09M | $122,929 | 51% | 63% | 8.8 |
| eth-5m | 15,122 | $695k | $35,813 | 53% | 23% | 3.4 |
| btc-4h | 1,084 | $630k | $20,400 | 58% | 83% | 16.2 |
| btc-1h | 772 | $257k | $10,662 | 51% | 46% | 7.3 |
| sol-5m | 10,026 | $227k | $15,295 | 47% | 14% | 2.3 |
| everything else | ~34k | ~$870k | ~$35k | | | |

Full tables: `data/pnl_by_series.csv`, `data/pnl_by_series_month.csv`, per-window `data/ledger_all_windows.csv.gz`, per-day `data/daily_pnl.csv`.

### Where the money comes from

* Pair (merge) profit: **$120k (18%)**. Residual directional inventory at settlement: **$529k (82%)**.
* On both-sided windows the summed average price of Up+Down is median **0.989** (IQR 0.775–1.179). Merges are roughly break-even on average; they recycle capital, they are not the edge.
* His first side is the eventual winner only **47%** of the time (btc-5m); his final net direction is right **53%** (18% of windows end flat). The edge is in *how* he is positioned when right vs wrong, not in calling direction.
* By first-fill price (btc-5m): first fill at 0.70–0.90 → 74% window win rate, $111k; 0.55–0.70 → 61%, $95k; 0.45–0.55 → 53%, $43k; first fill ≤0.30 (cheap-side ladders) → 32% win but still +$61k.
* By cost per window (btc-5m): $100–1,000 windows earn +$614k at 3–8% ROI; windows where he spent **>$1,000 lose −$192k** (2,584 windows, 44% win). The losses are the runaway chases, as issue #260 also found.
* Hour of day: best 12–21 UTC ($14–$21 per window), slightly negative at 01 and 22 UTC.
* Monthly btc-5m P&L: Jun $20k, **Jul $109k**, Aug $83k, Sep $58k, Oct $26k, Nov $63k, Dec $50k.

## 3. Microstructure: what he actually does inside a window

Measured on 2026-12-04 btc-5m (288/288 windows traded, 7,038 clean fills, $205k) with exact
WebSocket timestamps; cross-checked on 2026-07-15 (268 windows, $120k) and 2026-12-30 (245 windows, $159k).

**Role.** Maker 88% of dollars (Dec 4), 94% (Jul 15), 97.5% (Dec 30). 93% of maker fills were
exactly at the best bid/ask at fill time; 3% inside, 3% behind. Taker fills: 90% within 2c of the far touch.

**He quotes the favorite, not both sides.** His share of all touch prints on the *favored* side
(price > 0.50 for the side he buys) was 3.3% of dollars; on the underdog side 0.3%. He had favorite-side
maker fills in 100% of windows, underdog-side in 65%. On Jul 15: 0.6% vs 0.2%. On Dec 30 he was more
symmetric (1.7% vs 0.9%) and lost money.

**Opening.** First fill median 24 s into the window (Dec 4), 45 s (Dec 30), 52 s (Jul 15); lifetime monthly medians 42–62 s. First fill is on the side the book already favors 84% of the time (Dec 4), 79% (Jul 15), 48% (Dec 30). Median first price 0.62 / 0.64 / 0.49. The first fill is a maker fill in 281/288 windows. It is a fill, not a placement: the resting bid was there earlier.

**Clip size.** Resting orders are 500 tokens: 6,370 lifetime fills of exactly 500, 1,501 of 750, 1,427 of 250, 71 of 1,000; max single fill 3,000 (Nov). Per window the 99th percentile of tokens accumulated at one price level is exactly 500.

**Inventory cap.** Max |Up − Down| per window: median ~500, p95 ~1,700, hard ceiling ≈2,000 (Dec 4). Lifetime p95 of tokens on one side per window rose from ~800 (Jun) to ~1,500 (Dec).

**Chasing / adds.** 68% of maker dollars add to the side already held (same-direction adds as price moves toward 1.00). Fill dollars by price bucket (Dec 4): 0.5–0.6 $18.6k, 0.6–0.7 $31k, 0.7–0.8 $49k, 0.8–0.9 $51k, **0.9–1.0 $47k**. He keeps buying the favorite at 0.90+.

**Reversal.** When the book flips, he buys the new favorite, often as taker: taker orders are 500-token clips at 0.50–0.90, 64% of taker dollars go against his inventory (cover + reverse).

**Cheap hedges.** All fills ≤0.12 are maker fills at the touch, priced 0.01–0.07, placed from ~60 s and filled mostly 120–280 s; 86% are against inventory (lottery insurance on the losing side).

**Timing envelope.** Fill dollars are flat from 0 to 240 s, taper 240–290 s, essentially zero after 290 s.

**Merge.** 88% of merges happen *inside* the window (median 232 s after open), 1.1 merges per merged window. Pairs are freed as soon as both sides exist.

**Redeem.** Median 65 s after close (automatic).

**Regime drift.** Dec 30 (first px 0.49, two-sided, −$7.1k on btc-5m, 89 W / 156 L) vs Dec 4 (favorite-first, +$1.6k, 195 W / 93 L) vs Jul 15 (favorite-first, +$3.5k on $112k, 162 W / 106 L, net direction right 71%, only 0.5% of market volume). On Jul 15 on-chain cost exceeds activity cost by 6.7% (vs 0.4% on Dec 4); a second operator-style address may exist in that period and is worth checking before trusting July role splits. Same machinery, different side-selection outcome; the favorite-first days are the profitable ones.

Day summaries: `data/summary_2026-12-04_btc-5m.json`, `data/summary_2026-12-30_btc-5m.json`, `data/summary_2026-07-15_btc-5m.json`.

## 4. Replication spec (rules, each with the evidence that supports it)

1. **Universe**: every BTC 5m window (229 of 288 per day on average, median 246), plus BTC 15m, ETH 5m, BTC 4h/1h as secondary. Rank by P&L: btc-5m 63% of profit.
2. **Side selection**: quote the side whose price is > 0.50 (the book favorite). Evidence: 84%/79% first-fill-is-favorite on profitable days; 3.3% vs 0.3% touch-print share.
3. **Placement**: post-only limit buy at the current best bid for that side (yes bid, or no bid = 1 − yes ask), 500 tokens. Re-quote when the touch moves. Evidence: 93% of maker fills exactly at touch; 500-token clips.
4. **Adds**: keep re-posting 500 at the new touch as the favorite rises, until |net inventory| ≈ 2,000 tokens. Evidence: inventory-add dollars dominate; p95 inventory ~1,700, max ~2,000; price-bucket dollars peak at 0.70–0.95.
5. **Reversal**: if the favorite flips (mid crosses 0.50 the other way), buy the new favorite, crossing the spread up to ~2c if needed, in 500 clips, until net inventory is flat or reversed. Evidence: taker clips at 0.5–0.9 against inventory; net direction correct 53% vs first side 47%.
6. **Cheap insurance**: from ~60 s, rest a bid on the underdog at 0.01–0.07 (sized up to the number of unpaired favorites). Evidence: 550 cheap maker fills/day at touch, 86% against inventory.
7. **Merge** as soon as both sides are held (inside the window). Evidence: 88% of merges inside window.
8. **Stop** posting new orders after ~270 s; nothing after 290 s.
9. **Hold** residual to settlement; never sell.
10. **Loss control that he does NOT have but should**: cap cost per window near $1,000. Windows above that lost $192k lifetime.

Unknowns the public tape cannot settle: when exactly orders are placed and cancelled (we only see fills), his queue position/latency (his touch share is only 0.5–3%, i.e. he is one of many at the touch), whether side selection uses anything beyond the book (the favorite rule explains 79–84% of openings on good days), and the size rule above one 500 clip.

## 5. Replay simulator and calibration (`scripts/sim2.py`)

Event-driven replay over PMData L2 + all on-chain prints for a window. The strategy posts resting
bids in yes-book terms; resting fills occur when taker prints hit that price, behind the visible
queue at join time, scaled by `fill_share` (stands in for queue priority / latency: he is one of
many at the touch and his measured share of favorite-side touch flow is 0.6–3.3%). Taker actions fill
at the far touch up to its visible size. Pairs → $1, residual → settlement from `market_resolved`.
Rebates are not modeled. Rules implemented: favorite-side 500 clip at the touch, re-post on touch
moves, inventory cap 2,000, cheap underdog bid sized to unpaired inventory after 60 s, stop at 270 s,
optional taker reversal on a favorite flip (`reversal`, `rev_max_px`).

**Calibration on 2026-12-04 (288 windows).** `fill_share` was swept over 0.05–0.20; 0.08 matches his
volume (sim 1,121 vs his 1,102 tokens per window, cost $216k vs $206k). Adding the taker reversal
rule as coded lowers P&L and the per-window correlation (0.59 vs 0.74), so his reversals are more
selective than "cross as soon as the favorite flips". Full grid: `data/sim_results.csv`.

**Out of sample (fill_share fixed at 0.08, no reversal), then volume-matched.**

| Day | Regime | mo-money P&L | Replay P&L (fs 0.08) | Replay tokens/window vs his | Replay P&L, volume-matched | Win/loss replay vs his | Corr. of per-window P&L |
|---|---|---:|---:|---:|---:|---|---:|
| 2026-12-04 (calibration) | favorite-first | +$1,552 | +$2,919 | 963 vs 1,102 | — | 205/83 vs 195/93 | 0.74 |
| 2026-12-30 | two-sided, losing | −$7,135 | −$4,053 | 1,322 vs 1,516 | −$4,754 (fs 0.09) | 184/104 vs 89/156 | 0.17 |
| 2026-07-15 | favorite-first, 0.5% share | +$3,499 | +$15,638 | 2,729 vs 722 | +$4,967 (fs 0.02) | 195/93 vs 162/106 | 0.34 |

Reading:

* The rule set reproduces the **sign and size of his day** on both out-of-sample days once volume
  is matched: +$4,967 vs +$3,499 on Jul 15, −$4,754 vs −$7,135 on Dec 30. Dec 30 losses come from
  the same place as his: a handful of large-move windows where the favorite chase runs to the cap
  and reverses (replay wins 184 windows but loses the day).
* `fill_share` is regime-dependent: 0.02 in July (he was 0.5% of flow), 0.08–0.09 in December
  (1.5–2.6%). It is the only knob that changed; strategy parameters were held fixed.
* Per-window correlation is high on the calibration day (0.74) and low on Dec 30 (0.17) because his
  Dec 30 openings were near 0.49 rather than favorite-first; the replay is favorite-first by
  construction. The replay still loses on that day, so the loss is the regime, not his deviation.
* With `fill_share` raised to 0.20 the same rules make +$7,950 on Dec 4; the strategy is capacity-limited
  by queue share, not by signal. That is the constraint a copy would face.

Per-window replay vs actual for the chosen configuration: `data/sim_windows_*.csv`.

Still open: a selective reversal rule that matches his taker prints (0.5–0.9, 500 clips, 64% against
inventory) without the P&L drag; cheap-bid sizing (replay gets both sides in ~100% of windows vs his
77%); and a per-window cost cap near $1,000, which his own ledger says would have added ~$190k.

## 6. Answers to the open asks in issue #260 (Dec 30 UTC, BTC 5m)

* **20:20Z**: first fill Up @0.62 at 4 s (maker, mid 0.64), first Down at 33 s; ended exactly paired 504.35/504.35 (Up cost $288, Down $278), merged $469, redeemed $35.5, cost $569, **P&L −$64.89**, winner Down.
* **20:40Z**: **no activity**.
* **Overnight 04:00–11:55Z (96 starts)**: 75 active, cost $35,267, **P&L −$1,571**, 27 wins / 48 losses.
* Dec 30 whole day btc-5m: 245 active, cost $159k, P&L −$7,135 (89 W / 156 L). All series that day: −$5,647 trading + $155 rebates.

Per-window detail: `data/dec30_btc5m_windows.csv` (no addresses or tx hashes).

## 7. How to reproduce

```
# 1. history (no key needed)
python scripts/pull_trades.py activity data/activity.jsonl
# 2. ledger
python scripts/lifetime_ledger.py            # expects data/activity_full.parquet (see script header for the jsonl->parquet step)
# 3. one day of microstructure (PMData key via api_key header; Day Bundles)
#    GET /v1/polymarket/{onchain_fills|l2|trades}/YYYY/MM/DD/btc-5m.zip -> pmd/YYYYMMDD/{fills,l2,trades}/
python scripts/day_pipeline.py pmd/20261204 btc-updown-5m 300
# 4. replay
python scripts/sim_test.py pmd/20261204 288 0.03
```
