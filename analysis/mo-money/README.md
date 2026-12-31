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
Rebates are not modeled.

### Rules as implemented (v3)

1. **Favorite-side 500 clip at the touch**, re-posted on every touch move, from t=0 to 270 s.
2. **Inventory cap** 2,000 unpaired tokens.
3. **Cheap underdog bid**: after 100 s, when the underdog touch is ≤ 0.02, post at the touch, sized
   one-for-one to unpaired inventory. Measured from his Dec 4 fills: 77% of cheap tokens at 0.01–0.02,
   first cheap fill median 205 s (10th pct 104 s), cheap tokens / unpaired inventory median 1.00,
   90% of cheap fills at the touch.
4. **Selective taker reversal**: when the mid crosses to the side opposite his inventory, cross only
   once the new side's mid is ≥ 0.60 **and** has moved ≥ 0.10 in the last 15 s; buy the full unpaired
   inventory (cover 1.0), once per flip. Measured from his 105 Dec 4 taker hedges: median 9.7 s after
   the 0.50 cross, new-side mid 0.55–0.90 at the cross (median ~0.67), 15 s move median +0.195,
   cover fraction median 1.00 (54% full cover, 10% past flat), order median 142 tokens vs 251 inventory.

### Calibration on 2026-12-04 (288 windows)

`fill_share` was swept over 0.05–0.20 with the v2 rules; 0.08 matches his volume (sim 1,121 vs his
1,102 tokens per window). v2 had two defects the measurements above fixed: it was two-sided in ~100%
of windows (his: 69% with ≥50 tokens each side) because the cheap bid fired at ≤0.05 from 60 s, and an
"eager" reversal (cross as soon as the favorite flips) cut P&L by more than half.

### All three days, v3 rules, volume-matched `fill_share`

| Day | fs | Variant | Replay P&L | His P&L | Tokens/window replay vs his | Two-sided replay vs his | Taker orders replay vs his | Cheap-bid windows replay vs his | W/L replay vs his | Corr. |
|---|---|---|---:|---:|---|---|---|---|---|---:|
| Dec 4 | 0.08 | reversal off | +$3,378 | +$1,552 | 902 vs 1,102 | 0.76 vs 0.69 | 0 vs 144 | 123 vs 110 | 208/80 vs 195/93 | 0.73 |
| Dec 4 | 0.08 | **selective** | +$3,351 | +$1,552 | 947 vs 1,102 | 0.77 vs 0.69 | 181 vs 144 | 126 vs 110 | 201/87 vs 195/93 | 0.73 |
| Dec 4 | 0.08 | eager | +$630 | +$1,552 | 1,057 vs 1,102 | 0.80 vs 0.69 | 738 vs 144 | 132 vs 110 | 183/105 vs 195/93 | 0.58 |
| Dec 30 | 0.09 | reversal off | −$4,428 | −$7,135 | 1,389 vs 1,516 | 0.88 vs 0.71 | 0 vs 33 | 193 vs 159 | 185/103 vs 89/156 | 0.16 |
| Dec 30 | 0.09 | **selective** | −$3,924 | −$7,135 | 1,475 vs 1,516 | 0.88 vs 0.71 | 235 vs 33 | 197 vs 159 | 186/102 vs 89/156 | 0.15 |
| Dec 30 | 0.09 | eager | −$4,459 | −$7,135 | 1,695 vs 1,516 | 0.90 vs 0.71 | 946 vs 33 | 211 vs 159 | 175/113 vs 89/156 | 0.11 |
| Jul 15 | 0.02 | reversal off | +$4,922 | +$3,499 | 733 vs 722 | 0.82 vs 0.46 | 0 vs 94 | 104 vs 30 | 197/91 vs 162/106 | 0.34 |
| Jul 15 | 0.02 | **selective** | +$5,308 | +$3,499 | 770 vs 722 | 0.82 vs 0.46 | 124 vs 94 | 106 vs 30 | 194/94 vs 162/106 | 0.33 |
| Jul 15 | 0.02 | eager | +$4,527 | +$3,499 | 831 vs 722 | 0.86 vs 0.46 | 383 vs 94 | 106 vs 30 | 187/101 vs 162/106 | 0.27 |

His taker share of dollars: 11.8% Dec 4, 2.5% Dec 30, 6.4% Jul 15. Replay selective: 4.1%, 4.6%, 4.3%.

Reading:

* **Selective reversal is now neutral-to-positive on every day** (−$27 on Dec 4, +$504 on Dec 30,
  +$386 on Jul 15 vs reversal off) where the eager version cost $2,700 on Dec 4. The trigger
  (new side ≥ 0.60 after a ≥ 0.10 move in 15 s) is what separates his taker hedges from noise flips.
* **Sign and size of every day reproduce**: +$3.4k vs his +$1.6k, −$3.9k vs −$7.1k, +$5.3k vs +$3.5k.
  The replay is better than him on all three days at the same volume. The most likely reasons are
  that fills in the replay are at the touch with no adverse selection beyond what the prints show,
  and that his Dec 30 openings (near 0.49, 48% favorite) were worse than the favorite-first rule.
* **Two-sided fraction** now tracks on the December days (0.77 vs 0.69, 0.88 vs 0.71) but is still too
  high in July (0.82 vs 0.46), and the replay gets cheap fills in 3× as many July windows as he did
  (104 vs 30). In July his cheap fills were at 0.05–0.08 and came after 270 s, so his July cheap bid
  was a different, later rule; the December 0.01–0.02 rule is the one this replay encodes.
* Taker order count still exceeds his on Dec 30 (235 vs 33): he hardly reversed that day, which is
  part of why he lost more than the replay.

### Cost cap and the late cheap tier (v4)

Two more rules were measured and tested on all three days at the same matched `fill_share`.

**Late cheap tier.** In every day there is a second cheap-bid regime that starts at 240–270 s and runs
to the close: Jul 15 at 0.05–0.09 (median first fill 289 s, 70% at the touch), Dec 4 and Dec 30 at
0.01–0.04 (median 255–261 s). Sized ~1.0× unpaired inventory. Implemented as `cheap2_px`/`t_cheap2`
(default off).

**Per-window cost cap.** His own ledger on these days: windows costing > $1,000 made −$6.9k (Dec 4,
61 windows), −$9.6k (Dec 30, 49) and +$0.9k (Jul 15, 37). Implemented as `cost_cap`: favorite
adds stop once window cost reaches the cap; reversals and cheap hedges still run.

| Day | fs | Variant | Replay P&L | His P&L | Replay cost | Two-sided replay vs his | Cheap-bid windows replay vs his |
|---|---|---|---:|---:|---:|---|---|
| Dec 4 | 0.08 | v3 selective (baseline) | +$3,351 | +$1,552 | $200k | 0.77 vs 0.69 | 126 vs 110 |
| Dec 4 | 0.08 | + late tier, no cap | +$3,297 | | $200k | 0.76 | 148 |
| Dec 4 | 0.08 | + late tier, cap $1,000 | +$2,773 | | $185k | 0.76 | 146 |
| Dec 4 | 0.08 | cap $1,000, no late tier | +$2,862 | | $185k | 0.73 | 108 |
| Dec 30 | 0.09 | v3 selective (baseline) | −$3,924 | −$7,135 | $314k | 0.88 vs 0.71 | 197 vs 159 |
| Dec 30 | 0.09 | + late tier, no cap | −$4,092 | | $315k | 0.89 | 232 |
| Dec 30 | 0.09 | + late tier, cap $1,000 | −$2,746 | | $241k | 0.89 | 225 |
| Dec 30 | 0.09 | cap $1,000, no late tier | −$2,662 | | $240k | 0.87 | 199 |
| Jul 15 | 0.02 | v3 selective (baseline) | +$5,308 | +$3,499 | $151k | 0.82 vs 0.46 | 106 vs 30 |
| Jul 15 | 0.02 | + late tier, no cap | +$5,242 | | $151k | 0.91 | 210 |
| Jul 15 | 0.02 | + late tier, cap $1,000 | +$5,154 | | $151k | 0.91 | 210 |
| Jul 15 | 0.02 | cap $1,000, no late tier | +$5,138 | | $150k | 0.88 | 172 |

Reading:

* **The late cheap tier does not add P&L** (−$54 to +$16 per day versus the same run without it) and
  it overshoots his participation badly: 210 July windows with cheap fills versus his 30. His low
  July two-sided rate (0.46) is a product of being 0.5% of flow, not of a rule the replay is missing.
  Default left off.
* **The $1,000 cap is a risk control, not an edge.** It adds $1.3k on the losing day, costs $0.5k on
  Dec 4 and $0.1k on Jul 15, and cuts Dec 30 capital at risk from $315k to $241k. The ~$190k his own
  ledger attributes to >$1,000 windows is not available to the replay: the replay's large windows are
  mostly correct-direction (direction accuracy 0.85–0.92 vs his lower Dec 30 record), so capping them
  removes winners as well as losers. In the capped runs the windows that reached $1,000 still net
  −$1.2k on Dec 4 (49 windows), −$5.3k on Dec 30 (141) and −$0.5k on Jul 15 (12): the cap trims
  them but the chase into a large move is where both he and the replay lose.

Recommended configuration from these three days: v3 rules (favorite 500 clip, cap 2,000, cheap bid
≤ 0.02 after 100 s sized to inventory, selective reversal) plus `cost_cap=1000` as a drawdown limiter,
late tier off.

Full grid including v2–v4 rows: `data/sim_results.csv`. Per-window replay vs actual: `data/sim_windows_*`.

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
