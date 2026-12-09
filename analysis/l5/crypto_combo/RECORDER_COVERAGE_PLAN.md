# Recorder coverage change: PMUS hourly and daily strike/range books (approval-ready, NOT deployed)

Status: **PROPOSAL**. Nothing was deployed, no variable was read or changed, and no recorder code was edited. `src/pmus_ws_evidence_recorder.py` is modified by `dev/l5-recorder-freshness-endpoint`, which is out of scope here, so the code part below is a spec. It should land after that release, in a separate commit.

## 0. Existing data: none usable for hourly or daily books

- **Recorder (`pmus-ws-evidence-recorder`, 71b6ea99):** `PMUS_LADDER_ROWS` and `PMUS_TRADE_ROWS` today contain BTC 5m/15m only (verified 12:20Z to 16:30Z: 71 slugs, all `cpc-btc-updown-*`).
- **Repository:** no hourly/daily/range book dumps on any remote branch. A `git grep` for `above-hr|range-hr|above-day|range-day` on the recorder branches found only `analysis/pmus/P24_PMUS_BTC15M.md`, which is prose.
- **Public API:** no historical trades or price-history endpoint. `/v1/markets/{slug}/trades`, `/prices-history`, `/candles`, `/stats` and `/v1/trades` all return 404. Only the current book and the market object (with `settlementPrice` after resolution) are served.
- **Raw tape on the volume:** it holds whatever the recorder subscribed to. It does not currently subscribe to these markets.

## 1. Volume and budget, measured from the recorder's own `raw_retention` status lines

| time (Z) | volume total | used | free | raw kept | raw budget |
|---|---|---|---|---|---|
| 14:40 | 48.89 GB | 36.01 GB | 12.86 GB | 14.78 GB | 20 GiB (21,474,836,480 B) |
| 17:41 | 48.89 GB | 39.01 GB | 9.87 GB | 17.49 GB | 20 GiB |

- **Raw tape:** grows about 0.9 GB/h on disk. Compressed parts grow about 0.2 GB/h (gzip about 10.4:1).
- **Sweeping:** raw reaches its 20 GiB budget around 22:00Z today. From then on, the oldest hourly parts are deleted and raw stays flat at 20 GiB.
- **Non-raw usage:** about 21.5 GB, growing about 0.1 GB/h (39.01 − 17.49 = 21.52 GB; it grew 0.3 GB in 3 h).
- **Floor after raw plateaus:** about 48.9 − 21.5 − 21.5 ≈ **5.9 GB free**, shrinking about 0.1 GB/h, which is roughly **2.5 days** to zero.
- **Pre-existing risk:** this exists independently of this proposal; ENOSPC already happened on 2026-09-08. Flag it to the owner before any coverage is added.

**Implication:** added markets must fit inside the existing raw budget, not on top of it. The proposal therefore keeps `PMUS_WS_RAW_MAX_BYTES` unchanged. The cost of more coverage is shorter raw retention, not more disk.

## 2. Smallest change

**Step A, configuration only (BTC first):**
- Append `btc-strike-hourly,btc-range-hourly,btc-strike-daily,btc-range-daily` to the **existing** `PMUS_WS_SERIES` value. The operator reads the current value in the dashboard; I did not, by rule. `discover_universe()` already expands each series' live events through `/v1/events?series_id=..&closed=false`.
- Precondition to check first: when `PMUS_WS_SERIES` is non-empty, it **replaces** the sports league discovery unless `PMUS_WS_ADDON_LEAGUES` is set. If the deployment currently relies on league discovery, step A alone changes sports coverage and must not be applied as-is.

**Step B, code (spec; lands after the freshness-endpoint release):**
- A whole BTC hourly event is about 208 markets (103 strikes + 104 ranges + up/down), far above any sane `PMUS_WS_MAX_MARKETS`.
- Add `PMUS_WS_SERIES_NEAR_MONEY` = `series:n[,series:n]`. Inside `series_slugs()`, keep only the n markets per event whose displayed mid is closest to 0.5. Read the mid from the event payload's own `bestBidQuote`/`bestAskQuote`, so no extra GET is needed. The reference implementation and test are `near_money()` in `src/pmus_crypto_combo.py` and `test_maker_bid_cover_and_near_money`.
- Proposed value: `btc-strike-hourly:6,btc-range-hourly:6,btc-strike-daily:6,btc-range-daily:6`. That is 24 markets in total: 12 per expiry, 2 expiries live.
- For a nested-strike or range cover the replay needs the markets around the money plus the two tails. Tails trade rarely and price at about 0.01/0.99, so the near-money set carries almost all executable information.
- Ladder rows (`PMUS_LADDER_ROWS`) are exact-slug only (`PMUS_WS_LADDER_MARKETS`). Do **not** add these 24 to the ladder logs: at about 2.3 KB/s per market that would be about 4.8 GB/day of Railway logs. The raw tape on the volume is the record; read it offline through the existing volume-export path.

**Step C, later (ETH, then SOL, then XRP):** only after the 1-hour BTC trial gate below passes. Same pattern, n = 6 per family.

## 3. Budget and gates

| item | BTC step | all 4 assets |
|---|---|---|
| subscribed markets added | 24 | 96 |
| discovery GETs added | series-id lookup plus events page, ≤ 12 GET per 300 s cycle (≤ 0.04 GET/s) | ≤ 0.16 GET/s |
| raw disk | inside the existing 20 GiB budget (retention shortens) | same |
| Railway log volume | 0 (no ladder rows) | 0 |

**Gates:**
1. **Trial window:** 1 hour.
2. **Abort if:** compressed raw growth goes above +0.3 GB/h over the pre-trial rate, a `PMUS_WS_ALARM` fires, or free disk drops below 4 GB.
3. **Rollback:** remove the four series names (and `PMUS_WS_SERIES_NEAR_MONEY`) and redeploy.
4. **Sports protection:** the step-A precondition must be confirmed first.

## 4. Settlement and void verification

| field | source | verified |
|---|---|---|
| observation time T | `assetPriceTerms.windowEnd` | yes (API) |
| method | rules text: "in the last minute before T, 60 <INDEX> prices are collected ... simple average"; one-touch uses a trimmed mean | yes (rules text) |
| rounding | `assetPriceTerms.priceDecimals` (2 for BTC) and rules text "rounded to the nearest N decimal places" | yes. The `priceDecimals` API field exists and the scanner should prefer it |
| strike tie | "A settlement value exactly equal to $K settles to Yes" | yes |
| range bounds | "inclusive of both bounds"; adjacent ranges abut on the grid | yes |
| up/down tie | "greater than or equal to" means Up | yes |
| result | `status` MARKET_STATUS_RESOLVED, `outcomePrices` ["1","0"], `assetPriceTerms.settlementPrice` | yes (observed on resolved markets) |
| same X(T) across families | 8 of 8 15m/aligned-5m windows published identical `settlementPrice` | yes (BTC up/down only; strike/range at the same T still **UNVERIFIED** until resolved strikes are compared) |
| void / cancellation / disputed print / index outage | `contractTermsUrl` = polymarketexchange.com/files/product-terms/CPC.pdf | **UNVERIFIED**: the host is refused by this session's network policy (HTTP 403 at the egress proxy). Owner to read, or allow that host |
| outcome encoding of a void | presumably `outcomePrices` not in {0,1} | **UNVERIFIED** |

## 5. Exact proposed variables (supersedes step A; NOT applied, owner approval required)

Step B landed default-off on `dev/l5-recorder-retention-plan` as
`PMUS_WS_SERIES_NEAR_MONEY` plus `PMUS_WS_ADDON_SERIES`, which APPENDS to the
configured discovery instead of replacing league discovery, so step A's
`PMUS_WS_SERIES` edit (and its sports precondition) is no longer needed.

Add on the recorder service (`pmus-ws-evidence-recorder`) only:

```
PMUS_WS_ADDON_SERIES=btc-strike-hourly,btc-range-hourly,btc-strike-daily,btc-range-daily
PMUS_WS_SERIES_NEAR_MONEY=btc-strike-hourly:6,btc-range-hourly:6,btc-strike-daily:6,btc-range-daily:6
```

Unchanged: `PMUS_WS_SERIES`, `PMUS_WS_MAX_MARKETS` (160), `PMUS_WS_LADDER_MARKETS`,
`PMUS_WS_RAW_MAX_BYTES`. Adds 24 markets (48 in the 60 s before an hour/day
boundary, when the next event is admitted). Rollback: delete both variables.

Preservation precondition: with discovered markets <= cap, both planners
subscribe everything, so nothing existing is displaced (82 + 48 = 130 <= 160).
Above the cap the planner rotates and the add-on competes for seats; check the
live `discovered_total` in `PMUS_WS_STATUS` is <= 112 before applying.
Pinned by `tests/test_pmus_ws_crypto_coverage_config.py`.

Evaluation of the recorded books: `analysis/l5/crypto_combo/evaluate_recorded_books.py`
(raw tape export + saved market objects -> per-group taker cover on displayed
books and COUNTERFACTUAL maker-bid cover; nothing realized).
