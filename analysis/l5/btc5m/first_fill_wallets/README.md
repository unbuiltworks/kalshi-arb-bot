# BTC5m first-fill wallet evidence inventory (phase 1)

Owner requests on issue #251, 2026-12-09 20:52Z, 20:58Z and 21:09Z. Offline research only. Nothing live was touched: no Railway access, no deploy, no arming, and no change to the running A/B/C blocks. Only public data was used. Grok's figures for these wallets (for example SLIP-ME "+$112k", "188,932 buys / 4,723 windows Apr 5–27") are **claims**. They were not used as inputs and are not verified here.

## Pipeline reuse

- `collect.py` reuses `analysis/l5/bonereaper_recent/fetch_activity.py`: same `data-api.polymarket.com/v2/activity` endpoint, kept fields and pacing. It only adds a wallet argument and a page cap. Data API v1 is retired, so `/activity` without `/v2` returns an error.
- `reconstruct.py` resolves winners with the same `clob.polymarket.com/markets/<condition_id>` method as `analysis/l5/competitor_0x8dxd_resolution.py`.
- No controller code was added.
- Raw pulls stay in a scratch directory and are not committed. Only aggregates and per-window rows for public wallets are committed.

## Data availability (capped pull: newest 15 pages × 1000 TRADE+REDEEM rows per wallet, taken 2026-12-09 ~21:10Z)

| wallet | address | exists | BTC5m trader? | pulled range (UTC) | BTC5m trades in pull | complete BTC5m windows in pull | BTC5m share of trades |
|---|---|---|---|---|---|---|---|
| SLIP-ME | 0x4766…5a03 | yes | yes, pure BTC5m | 2026-07-06 → 07-08 (**last activity July**; only rebate rows after that) | 14,145 | 432 | 1.00 |
| k9Q2 | 0xd0d6…93aa | yes | partly | 2026-03-24 → 04-06 (inactive since April) | 4,928 | 38 | 0.34 |
| Bonereaper | 0xeebd…ba30 | yes | yes | 2026-12-09 02:25 → 21:11 (active now) | 14,763 | 210 | 1.00 |
| 0x8dxd | 0x63ce…ba9a | yes | yes | 2026-03-24 → 08-24 (sparse) | 8,926 | 897 | 0.64 |
| 0x1f0e | 0x1f0e…cf86 | yes | minor | 2026-03-24 (one day) | 1,054 | 29 | 0.07 |
| BTC5MScour | 0x68f6…9533 | yes | yes, pure BTC5m, low frequency | 2026-08-21 → 12-09 | 11,842 | 3,150 | 1.00 |
| FlippingSharks | 0xc387…e4f4 | yes | partly (BTC/ETH 5m/15m) | 2026-11-22 → 11-30 | 6,507 | 1,394 | 0.54 |
| Doggystyie | 0x0484…1b1a | yes | yes | 2026-09-11 → 10-21 | 12,715 | 1,144 | 1.00 |
| Tokor | 0xa19c…de6b | yes | **no** (IPO/WTI/long-dated BTC) | 2026-10-19 → 12-09 | 0 | 0 | 0.00 |
| justdance | 0xcc50…4c82 | yes | **no** (4h up/down, long-dated BTC) | 2026-10-02 → 12-09 | 0 | 0 | 0.00 |
| goodfallen | 0x0ca4…77a6 | yes | yes, pure BTC5m | 2026-12-08 18:13 → 12-09 21:11 (active now) | 14,680 | 319 | 1.00 |

Full numbers are in `availability.json`.

- The pull is capped and the newest rows come first, so the BTC5m window counts are **lower bounds**. Deeper history is available through the cursor at about 1 page per second. A heavy wallet averages about 50 rows per window, so 500 windows ≈ 25 pages.
- A window counts as "complete" only when its start lies inside the pulled range with 600 s to spare.
- All of these markets are on **international Polymarket**, settled on Chainlink's 60-second TWAP. They are not PMUS: the settlement reference, fee schedule and incentives differ. The fee on these rows is embedded in `usdc_size`, so `usdc_size > size × price`.

## First-acquisition reconstruction (`first_fill_windows.csv`, `first_fill_summary.json`)

- **Sample:** the 60 most recent complete windows per wallet, in chronological order, with no outcome filter. Losing windows are kept.
- **Wallets:** SLIP-ME (owner priority), Bonereaper and goodfallen (both active today), plus BTC5MScour as a contrasting style.
- **Fields per window:** first BUY time into the window, side, price and size; fee per share; whether the first side won; first-share settlement value (1{won} − all-in price); count and mean price of later same-side adds; opposite-side buys and when the first one came; sells; final shares on each side; hold-to-settlement net, computed as winning shares + sell cash − buy cash.

| wallet (60 windows) | first fill timing | first-side win rate | mean first price | first-share settle value | same-side adds/window | windows with opposite buys | Σ window net (prints) | losing windows |
|---|---|---|---|---|---|---|---|---|
| SLIP-ME (Jul 7–8) | 56/60 in first 30 s | 0.517 | 0.555 | −0.055 | 19.3 | 98% | −$414 | 29 |
| Bonereaper (Dec 9) | 60/60 in first 30 s | 0.433 | 0.459 | −0.038 | 30.5 | 98% | −$4,621 | 38 |
| goodfallen (Dec 8–9) | 56/60 in first 30 s | 0.383 | 0.496 | −0.117 | 23.0 | 100% | −$659 | 35 |
| BTC5MScour (Dec) | mostly 120–240 s | 0.933 | 0.983 | −0.049 | 1.3 | 0% | −$58 | 4 |

## Findings (phase 1, descriptive only)

1. **No sign of first-fill skill.** In all four samples, the first acquisition has negative mean settle value per share after the embedded fee. The first side wins at about the rate its price implies, or less. This fits the owner's 21:09Z shift toward subsequent accumulation rather than a profitable first fill. With n=60 the confidence intervals are wide (±~0.13 on win rate), so this does not rule out a small edge.
2. **The three high-frequency accumulators share one pattern.** SLIP-ME, Bonereaper and goodfallen open within seconds of the window start at prices near 0.5. They add 19–31 times on the same side and buy the opposite side in about every window. This is the OPEN → EXTEND → COMPLETE/SWITCH shape. Asymmetric inventory is normal for them.
3. **On these samples, the prints show net losses at hold to settlement.** Examples: Bonereaper −$4.6k over 60 windows on 2026-12-09, and goodfallen −$659. This is before rewards and rebates, which these rows do not include; SLIP-ME's feed shows frequent TAKER/MAKER_REBATE rows. A 60-window slice does not show whether any of them is profitable over time. The claimed SLIP-ME profit is **not reconciled**.
4. **BTC5MScour is a different strategy:** late favourite at about 0.98. It wins 93% of windows and still has negative mean value per share. This matches the earlier repo finding on late-favourite tail risk (`LATE_FAVOURITE_TAIL_CHECK_RESULT.txt`).
5. **Tokor and justdance are not BTC5m traders** in the recent pull and are out of scope. SLIP-ME and k9Q2 have stopped trading BTC5m.

## External repositories (shallow-cloned into a scratch directory as untrusted data, **no code run**)

| repo | HEAD (commit date) | license | content | relevance |
|---|---|---|---|---|
| youssefguezguez/polymarket-btc-5min-market-making | ccbbe4b (2026-08-02) | MIT | Python research, `data/windows.parquet` (~345 KB, a summary, not the 11,125-window depth data), logs, docs | International. Self-reported **negative** result: the maker edge depends on queue position (front of ~94% of resting size needed), 195 ms latency, live shadow −0.014/share. It mentions "three profitable live bots", but the repo names **no wallet addresses**. |
| houssem98/polymarket-btc-5m-research | 6185751 (2026-08-01) | **none** (all rights reserved; read only) | Measurement scripts plus small jsonl (700 hist windows, 196 maker probes, 213 paper trades) | International. Two-sided maker quoting loses to adverse selection: "65/65 one-sided fills were the losing side", one-sided rate 47–62%. The book vacates in the last ~20 s. Highly relevant as a hypothesis on mechanism; small n. |
| abh-win/optimal-market-making | 08e6d31 (2026-10-27) | none in repo | HMM micro-price / OFI, C++ queue backtester, Binance perpetuals data (13.85 h) | **Not Polymarket.** Method reference only (queue/latency/markout modelling). |
| ethanwei6/Bitcoin5Min | 620453f (2026-06-23) | MIT | Paper-trading harness: multi-feed spot, model ensemble, FOK/FAK paper fills, settlement reconciliation | International. Paper only, no reproducible results data. A calibration and plumbing reference. |
| outcometick/polymarket-backtest | e8e29c8 (2026-12-02) | MIT | Tick-level backtester with a queue model and Chainlink settlement; sample day from a vendor archive | International. A possible replay engine, but it would need a parity check against our live fills before any use (see CLAUDE.md: replay counts only with parity). |

## Caveats (binding)

- **Prints show only fills.** They cannot show unfilled orders, cancels, queue position or quoted size. A first *fill* is not the first *order*, and fill-conditional statistics carry the adverse selection of the trader's own resting orders.
- **Hindsight is not prediction.** First-side win rate and settle value are computed against the known outcome. None of this is a signal tested on contemporaneous inputs (BTC distance to strike, preceding flow, OFI). No such inputs were joined in phase 1.
- "Window net" is hold-to-settlement from public prints. It excludes rewards and rebates, and it assumes every fill in the window was pulled. It is not a reconciled P&L and must not be labelled realized profit for these traders.
- The venue is international, not PMUS: different fees, settlement reference and incentives. Nothing here transfers to our PMUS economics without PMUS evidence.
- The samples are small (60 windows), are recent-only, and may be regime-specific.

## Reproduce

```
python3 -I collect.py <wallet> <scratch>/<name>.jsonl 15
python3 -I summarize.py <scratch> availability.json
python3 -I reconstruct.py <scratch> 60 first_fill SLIP-ME Bonereaper goodfallen BTC5MScour
```

## Phase 2 needs (conditional-on-fill model test)

- Deeper pulls covering 500+ windows per wallet, together with the matching BTC spot/Chainlink path and the CLOB book/tape for the same windows. Existing tools: `analysis/l5/btc5m/harvest_spot_and_tape.py` and the recorder.
- Features using only information available at the time of each first fill: distance to strike, time left, preceding flow/OFI, and midpoint/FV.
- Our own PMUS live first fills with queue and latency calibration from the A/B/C campaigns.
- A chronological train/held-out split. Compare a minimal conditional-on-fill settlement-value model against current FV, midpoint, favourite-only and momentum-only, reporting incremental net and opportunity cost, with PMUS fees and settlement.
