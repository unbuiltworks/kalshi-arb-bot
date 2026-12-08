# BTC5m public-wallet reconstruction (2026-12-08)

OFFLINE research on **public** Polymarket (international, Polygon) wallet activity. Nothing here comes from our own account. These are **historical observations of other traders**: none of it is shadow, live or realized P&L for L5, and it is not a promotion gate (root `CLAUDE.md`). Direction: issue #251 comments 7533324756, 7533344132 and 7533374973. The Grok/POLBOTS figures in those comments are treated as unverified leads.

## Sources and provenance

| Item | Source | Status |
|---|---|---|
| Wallet activity (TRADE, MERGE, REDEEM, MAKER_REBATE, TAKER_REBATE, REWARD) | `data-api.polymarket.com/v2/activity?user=&start=&end=` with cursor paging, fetched 2026-12-08 | OK. **v1 is retired (HTTP 410)**, so the older collectors that use v1 need `/v2/` |
| Window outcome | `gamma-api.polymarket.com/markets?slug=…&closed=true` (`outcomePrices`) | OK, 4,006 BTC5m windows resolved |
| POLBOTS study (polbots.com) | blocked by the session's egress proxy (HTTP 403) | **not verifiable here** |
| Almach address | gamma `public-search` profile name `almach` → `0x3725d52f3c252e8374999cc8617292ea2608ad88`. The other match, `Almach-Bot` (0xdc1a…7235), has no activity in the period | resolved **by profile-name match only**. The owner's source did not give an address |
| Maker/taker flag, per-fill fee | not present in activity rows | **missing**. The claimed 97–98% maker share is unverifiable here |

Period: windows starting 2026-10-29 00:00Z to 2026-11-11 21:55Z, 4,008 consecutive BTC5m windows. Activity was fetched until 2026-11-12 00:00Z, so every window had at least 2h to redeem. Raw data stays in the scratchpad and is not committed. `tools/` holds the scripts, which can be re-run (fetch → outcomes → recon → summ/attr/claims).

**Reconciliation check (observed).** The model "shares bought on the winning side minus total buy cost" matches the observed cashflows (merge proceeds + redemptions − buy cost) to within $5 in total per wallet, and no window is off by more than $1. Merge proceeds are therefore counted once, as cashflow against cost, and are never counted as profit. There are no SELL rows for any of the four wallets.

## 1. Per-wallet whole-window economics (BTC5m only)

| Wallet | Windows traded / available | Buy cost | Net (merge + redeem − cost) | ROI on cost | Net per traded window | Net per available window | Matched P&L* | Residual P&L* |
|---|---|---|---|---|---|---|---|---|
| Bosona 0xc2ad…40ed | 3,529 / 4,008 | $1,054,390 | **+$22,153** | 2.10% | $6.28 (SE $3.10) | $5.53 | +$21,586 | +$568 |
| mo-money 0x32ed…8ec3 | 3,396 / 4,008 | $994,826 | +$23,882 | 2.40% | $7.03 | $5.96 | +$18,230 | +$5,651 |
| Almach 0x3725…ad88 | 3,362 / 4,008 | $992,848 | +$17,121 | 1.72% | $5.09 | $4.27 | +$17,812 | −$691 |
| ply-pm0 0x764f…c347 | 3,767 / 4,008 | $1,632,782 | +$13,302 | 0.81% | $3.53 | $3.32 | +$109,254 | −$95,952 |

\*Inference. Within each window, matched quantity M = min(Up, Down) is costed at each side's average fill price, and the excess on the heavy side is the residual. Matched P&L = M − M·(avgUp + avgDown). Residual P&L = payout − cost of the excess shares.

Rebates and rewards are **wallet-wide (all markets), are not attributable to BTC5m, and are kept separate** (14 days):

| Wallet | MAKER_REBATE | TAKER_REBATE | REWARD |
|---|---|---|---|
| Bosona | $5,630 | $515 | $0.30 |
| mo-money | $5,237 | $464 | $0.20 |
| Almach | $5,146 | $508 | $0.31 |
| ply-pm0 | $7,060 | $3,869 | – |

A TAKER_REBATE line shows that these wallets also take liquidity sometimes. The share is unknown. Taker fees are not visible in activity, so net figures may be overstated by any taker fees.

## 2. Window distribution and tails

| Wallet | Winning windows (avg) | Losing windows (avg) | Median | p1 | p5 | p95 | p99 | Worst | Best | Negative days / 14 |
|---|---|---|---|---|---|---|---|---|---|---|
| Bosona | 1,680 (+$112.39) | 1,849 (−$90.14) | −$1.80 | −$463 | −$243 | +$263 | +$540 | −$2,138 | +$1,860 | 4 |
| mo-money | 1,612 (+$108.67) | 1,784 (−$84.80) | −$1.25 | −$450 | −$226 | +$253 | +$555 | −$1,800 | +$2,040 | 2 |
| Almach | 1,578 (+$109.04) | 1,784 (−$86.85) | −$1.73 | −$470 | −$230 | +$257 | +$539 | −$2,114 | +$1,714 | 3 |
| ply-pm0 | 1,874 (+$59.55) | 1,893 (−$51.92) | −$0.18 | −$304 | −$90 | +$132 | +$421 | −$2,155 | +$2,260 | 4 |

More windows lose than win, and the edge comes from winners being larger than losers. Day-level net is volatile: Bosona's days range from −$705 to +$3,779, and ply-pm0 lost $9,450 on 11-07.

## 3. Claims check (Bosona)

| Claim (unverified lead) | Reconstruction | Verdict |
|---|---|---|
| Oct 30–Nov 10, 2,813 markets, $801,254 cost, +$18,625 | The first **2,813 traded windows from Oct 30 00:00 ET** give cost **$801,254** and net **+$18,629**. That set ends at the window starting Nov 10 08:50Z, not at the end of Nov 10. The full Oct 30–Nov 10 ET range is 3,032 windows, $901k cost, +$21,215 | **Verified** (to $4), with the date range clarified |
| Oct 30–Nov 3: 1,215 markets, ~$345k cost, ~$9.3k net, 573 winners ~$111, 642 losers ~$85 | 1,215 windows, $344,636 cost, **+$10,122**, 576 winners at +$111.21, 639 losers at −$84.40 | Count and cost verified. Net is $10.1k, not ~$9.3k (the lead's own rounding was inconsistent) |
| Nov 9 11:35–11:40 example | Down 398.42 shares for $199.21 (avg $0.50); Up 1,077.57 for $33.95 (avg 3.2c) over 18 fills; MERGE 398.42 at +249s; 679.15 Up redeemed for $0 (Down won); **net +$165.26** | **Verified exactly**. Allocated split: matched +$186.66, residual −$21.39 |
| ~67% both-sided | 65.4% of traded windows hold both sides | Verified (approximately) |
| No sells | No SELL rows in 59,638 trades | Verified |
| 614 merges / 19,225 fills (Oct 30–Nov 3) | Not recounted for that sub-range. Full period: 901 merge rows, 44,629 BTC5m fills | Not checked exactly |
| 97–98% maker | No maker/taker field | **Unverifiable** with free data |
| Late 1–10c buys +17% above cost | See section 5. Under the stated definition (opposite/lighter side, late) the result is **−24%**. The sign depends on the definition, and every subset is within noise | **Not reproduced**. Neither confirmed nor robustly refuted |
| POLBOTS Nov 1–7 per-wallet figures (mo-money +$27.7k, Almach +$21.4k, Bosona +$20.7k, ply-pm0 +$7.9k) | Source blocked. Mixed 5m/15m durations, not comparable with this BTC5m-only table. For BTC5m only, Nov 1–7 ET, Bosona is +$15,648 over 1,780 windows | Unverifiable |

## 4. Behaviour attribution (Bosona, with mo-money for comparison)

**Fill-level outcome P&L.** Each fill is credited with (side won ? shares : 0) − cost, with no allocation. These are observations, but each bucket is noisy.

| Bucket | Bosona fills | Cost | P&L | ROI | mo-money P&L (ROI) |
|---|---|---|---|---|---|
| OPEN (first fill of the window) | 3,529 | $187k | **+$17,084** | 9.1% | +$2,848 (1.5%) |
| EXTEND (heavier or equal side) | 25,363 | $481k | +$7,772 | 1.6% | +$19,687 (4.5%) |
| COMPLETE (lighter side) | 15,737 | $387k | −$2,702 | −0.7% | +$1,347 (0.4%) |
| minute 0 of the window | 9,809 | $276k | +$12,969 | 4.7% | +$6,031 (2.3%) |
| minutes 1–4 | 34,750 | $767k | +$8,556 | 1.1% | +$17,235 (2.3%) |
| price < 10c | 11,943 | $21k | +$2,185 | 10.3% | +$2,763 (14.0%) |
| price 0.9–1.0 | 2,290 | $258k | +$2,428 | 0.9% | +$3,522 (1.4%) |

**Window-level decomposition (inference via average-cost allocation):**

| Behaviour | Bosona | Note |
|---|---|---|
| Matched-set margin | +$21,586 | Nearly all of the net. Matched sets average below $1 overall but **above $1 in adverse windows** (−$27.8k there) |
| Residual held to settlement | +$568 | About zero. The heavy side won only **44.1%** of windows with a residual. No evidence that residual direction has skill |
| Late cheap opposite-side buys | −$1,341 (SE about $1.1k) | Not a demonstrated profit source |
| Side selection on adds | EXTEND +1.6% vs COMPLETE −0.7% ROI | Weak, and the two wallets disagree on sign and size |
| Replenishment after fills | – | **Not identifiable from fills.** It needs order and quote data, which these rows do not contain |

**Adverse versus favourable opening (observed outcome of the first-filled side):**

| Wallet | Opening side won: n / net / mean / both-sided | Opening side lost: n / net / mean / both-sided |
|---|---|---|
| Bosona | 1,696 / +$126,379 / +$74.52 / 73% | 1,833 / −$104,226 / −$56.86 / 59% |
| mo-money | 1,637 / +$119,133 / +$72.78 / 71% | 1,759 / −$95,252 / −$54.15 / 56% |
| Almach | 1,600 / +$112,671 / +$70.42 / 72% | 1,762 / −$95,550 / −$54.23 / 55% |
| ply-pm0 | 1,753 / +$22,359 / +$12.75 / 99% | 2,014 / −$9,057 / −$4.50 / 99% |

Adverse openings complete less often. Their losses are about 80% of the gains on favourable openings, and that asymmetry is where the net edge sits. Favourable windows also carry more cost (Bosona median $232 against $134), which means the size continues to grow when the opening side is going the right way. Observed frequency only; the causal rule is not inferred.

## 5. Late cheap buys (1–10c, ≥180s into the window)

| Wallet | Definition: lighter side at fill time | Fills / windows | Cost | Payout | Incremental net | ROI |
|---|---|---|---|---|---|---|
| Bosona | lighter (opposite) side | 3,898 / 783 | $5,571 | $4,230 | −$1,341 | −24.1% (hits in 34 windows) |
| mo-money | lighter side | 3,505 / 735 | $5,559 | $4,795 | −$763 | −13.7% |
| Almach | lighter side | 3,591 / 733 | $5,452 | $4,067 | −$1,385 | −25.4% |
| ply-pm0 | lighter side | 3,970 / 930 | $5,305 | $6,784 | +$1,479 | +27.9% |
| Bosona | heavier side, late, ≤10c | 3,534 | $6,121 | – | +$1,918 | +31.3% |

Late cheap buys are small: about $5.5k over 14 days against about $1M of cost. They hit 3–7% of the time, so 1–3 hits swing the sign. Cheapness alone carries no demonstrated EV, and this matches the owner's note.

## 6. Observed behavioural parameters (frequencies, not inferred private logic)

| Parameter | Bosona | mo-money | Almach | ply-pm0 |
|---|---|---|---|---|
| Fills per window, median / p90 | 9 / 28 | 9 / 26 | 8 / 25 | 40 / 111 |
| Fill size, shares p10 / p50 / p90 | 1.2 / 11.1 / 125 | 1.1 / 10.8 / 138 | 1.2 / 11.1 / 148 | 1.5 / 10.5 / 50 |
| Fill notional p50 / p90 | $3.33 / $56.86 | $3.16 / $61.09 | $3.29 / $63.93 | $3.79 / $22.92 |
| First fill, s after window open (median) | 54 | 61 | 63 | 9 |
| Fill time p5 / p25 / p50 / p75 / p95 (s) | 13 / 67 / 142 / 207 / 264 | 15 / 72 / 145 / 205 / 261 | 15 / 73 / 145 / 207 / 262 | 13 / 73 / 150 / 220 / 270 |
| Share of fills in the last 60s | 12.7% | 11.8% | 12.3% | 17.5% |
| Both sides held (share of windows) | 65.4% | 63.2% | 62.9% | 98.8% |
| Time from first fill to both sides (median) | 77s | 79s | 81s | 27s |
| Heavy-side max shares p50 / p90 / p99 | 379 / 954 / 1,986 | 360 / 947 / 2,084 | 361 / 963 / 2,089 | 361 / 1,181 / 3,089 |
| Max share imbalance p50 / p90 / p99 | 328 / 751 / 1,500 | 309 / 732 / 1,593 | 309 / 744 / 1,507 | 168 / 449 / 1,653 |
| Window cost p50 / p90 / max | $180 / $733 / $3,227 | $166 / $721 / $2,827 | $170 / $723 / $3,677 | $290 / $933 / $5,307 |
| Fills priced < 10c | 26.8% | 28.8% | 28.6% | 6.1% |
| Matched share of quantity | 42.2% | 41.8% | 41.7% | 76.7% |

Bosona, mo-money and Almach have near-identical timing, size and price profiles. That is consistent with a common operator or common software, but it is **not established**.

## 7. Capital recycling (merges)

| Wallet | Merge rows / windows | Merge time vs window end p10 / p50 / p90 | Merged before end | Merged / matched qty |
|---|---|---|---|---|
| Bosona | 901 / 821 | −200s / −96s / −17s | 96.6% | 62.4% |
| mo-money | 862 / 763 | −198s / −90s / −14s | 95.1% | 64.5% |
| Almach | 826 / 761 | −201s / −95s / −17s | 96.0% | 63.9% |
| ply-pm0 | 2,519 / 2,286 | −191s / +6s / +9s | 43.4% | 51.9% |

Bosona-type wallets merge **inside** the window, a median of about 1.5 minutes before close. About 38% of the matched quantity is not merged and is instead redeemed at settlement. Merge proceeds are a return of capital, not profit.

## 8. Does PMUS (our venue) release matched capital early?

Source: docs.polymarket.us, fetched 2026-12-08: `learn/trading/basics/opposing-sides`, `market-structure/collateral-and-margin`.

- PMUS has **one instrument per market**, and "you can hold only one side at a time. If you buy the other side, that buy cashes out your current position right away." Example: you hold 10 YES and buy 4 NO at $0.25. That cashes out 4 × ($1 − $0.25) = $3.00 immediately, and 6 YES remain.
- There is **no merge or set-redemption endpoint, because none is needed**: a completion fill nets against the open position as it fills, so the matched notional comes back to cash at fill time. That is faster than a Polygon CTF merge. A Polygon merge does not transfer to PMUS, and none is required.
- Consequence: a "both sides held" state like 65% of Bosona's windows **cannot exist** on PMUS. The account always carries only the net residual. Capacity is bound by the net residual plus open-order margin. Resting bids are margined at the worst case of the two sides, not their sum.
- A short has $1.00 margin and "no collateral release from offsets or favorable price moves" until it is bought back. This document does not cover whether opposite-side BUY intents become venue shorts or position reductions in the API and ledger. **Unverified for our account:** the controller and ledger must model a completion as a reduction of the existing position.

## 9. What this does and does not support

- **Observed:** about 2% ROI on cost, carried by matched-set margin and by an adverse/favourable asymmetry. Residual direction contributes about zero. Late cheap buys are not a demonstrated edge. Bosona's headline claims are reproduced from public data.
- **Not shown:** maker share, fees, quote logic, replenishment rules, or whether any of this transfers to PMUS depth and fees. The earlier negative own-account accumulation evidence still stands. Nothing here authorizes live trading or any capital change.
