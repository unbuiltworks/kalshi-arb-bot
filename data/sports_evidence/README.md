# PMUS sports evidence dataset (L5 lane, 22-30 Nov 2026)

Offline, sanitized evidence for estimating **market-specific fill probability and adverse selection** of the
PMUS sports bot (Railway service `pmus-spring-l5-probe`). Built 1 Dec 2026 from read-only Railway
`get-logs` pages plus local and committed public tapes. Nothing here was produced by a simulator except
where a row is explicitly labelled SIMULATED (none are).

## Label rules (read first)

| Label | Meaning | Where |
|---|---|---|
| ORDER / submitted | the bot sent an order (venue id hashed) | `orders.csv`, `ORDER` events |
| filled | venue-reported fill; **not realized** | `fills.csv`, `FILL` events |
| pair cash | completed-pair edge the bot books as realized at pairing (venue nets the pair) | `markets.csv: pilot_realized_net` (bot PILOT_PNL) |
| settled / realized | venue resolution or venue activity rows | `settle_px_yes`, `venue_realized_usd_acct_audit_1dec`, `SETTLEMENT_RECORDED` |
| PAID | venue reward row with status PAID (the only reward money) | `account/reward_rows.csv`, `rewards.csv` |
| PENDING / SKIPPED | reward rows that are **not** money | same |
| markout | where the book was 5/30/120/300 s after a fill; **not** realized, not EV | `fills.csv: markout_*` |
| SIMULATED | replay / counterfactual output | not present in this dataset |

Rebates/rewards are never netted into trading P&L here.

## Layout

```
campaigns/<id>_<window>/
  events.jsonl.gz   sanitized log events, one JSON object per line (original kind, t and fields)
  orders.csv        one row per ORDER (placement) with fill outcome and first cancel/close reference
  fills.csv         one row per FILL, joined to its ORDER and FILL_MARKOUT
  markets.csv       one row per market seen in ORDER/FILL/PILOT_PNL, with bot P&L, settlement price, venue realized
  rewards.csv       reward rows (PAID/PENDING/SKIPPED) for this campaign's markets
  books.jsonl.gz    public order-book samples for this campaign's markets (c04, c09, c10 only)
account/
  reward_rows.csv                 union of every REWARD_CHECK row seen (85 rows; see gaps)
  reward_check_summaries.jsonl.gz REWARD_CHECK headline totals over time (credited vs accrued)
  reward_ledger_1dec.jsonl.gz     REWARD_LEDGER / REWARD_LEDGER_RANK lines, 1 Dec
  account_audit_latest.jsonl.gz   latest ACCOUNT_AUDIT (venue realized_by_market since 14 Nov)
recordings/
  tonight_quotes_20261122.jsonl.gz       22 Nov 19:23-23:15Z NFL/NBA quotes, US + international book (uncommitted elsewhere)
  cross_venue_20261129_1305-1605.jsonl.gz 29 Nov 13:05-15:46Z cross-venue sampler (no campaign overlap; uncommitted elsewhere)
markets_all_campaigns.csv, coverage_summary.json, books_cadence.json, MANIFEST.json
scripts/  sanitize.py, build_evidence.py, scan_output.py, fetch/ (Railway paging helpers)
```

## Campaign coverage

Windows are UTC. Event fetch windows add about 30 min before and after the campaign; settlement-relevant
lines (PILOT_PNL, CAMPAIGN_ECONOMICS, SETTLEMENT_RECORDED) were fetched separately up to the next deploy.

| id | dir | source | events | kinds | orders | fills | markets | markets with settle px | reward rows | max gap in window (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| c02 | `c02_20261122T0125-0132` | railway | 789 | 34 | 35 | 4 (4 in window) | 4 | 2 | 0 | 71 |
| c04 | `c04_20261122T2135-2241` | railway | 768 | 35 | 45 | 8 (8 in window) | 2 | 1 | 0 | 144 |
| c05 | `c05_20261123T1715-1907` | railway | 4588 | 44 | 261 | 9 (9 in window) | 11 | 3 | 0 | 58 |
| c06 | `c06_20261124T0120-0220` | railway | 1616 | 40 | 29 | 2 (2 in window) | 4 | 1 | 0 | 445 |
| c07 | `c07_20261124T1700-20261127T2353` | of_json | 1345 | 2 | 1242 | 103 (103 in window) | 59 | 32 | 20 | 67488 |
| c08 | `c08_20261128T0025-0515` | raw3+extract | 1002 | 17 | 138 | 29 (29 in window) | 14 | 7 | 7 | 3799 |
| c09 | `c09_20261128T1615-1915` | railway | 7627 | 55 | 217 | 8 (8 in window) | 15 | 2 | 0 | 101 |
| c10 | `c10_20261128T2215-20261129T0315` | railway | 11522 | 57 | 192 | 10 (10 in window) | 14 | 4 | 0 | 42 |
| c11 | `c11_20261129T0528-0730` | railway | 2002 | 53 | 46 | 5 (5 in window) | 16 | 5 | 0 | 247 |
| c12 | `c12_20261129T1745-20261130T0055` | railway | 14561 | 65 | 605 | 6 (6 in window) | 12 | 4 | 1 | 142 |
| c13 | `c13_20261130T0055-1550` | acq_export | 3453 | 38 | 664 | 6 (5 in window) | 33 | 4 | 2 | 4750 |
| c14 | `c14_20261130T1630-2023` | railway | 16492 | 84 | 684 | 21 (21 in window) | 64 | 13 | 3 | 42 |

Campaign meaning (from PROFITABLE_CAMPAIGN_RECONSTRUCTION_20261201, section 1): c02 RN1 replica +$0.35; c04 RN1 NFL+NBA +$0.54;
c05 3 ATP in-play +$0.33; c06 1 ATP +$0.03; c07 reward-net ladders -$12.42; c08 "85" reward economics v2 -$1.52;
c09 "87" trading-first CFB +$0.235; c10 "89" +$0.25; c11 Window A +$0.12; c12 S1-S3 NFL/NHL about +$0.095;
c13 24h window -$0.15; c14 Configuration D best-bid ladder -$7.15. Those figures are the reconstruction's
settled numbers; this dataset carries the underlying rows, not the conclusions.

Per-campaign kind counts are in `coverage_summary.json`. Kinds requested but **not found** in any fetched window:
`EXTEND` (same-side adds appear as ORDER stage `rn1_extend`, not as a separate kind; observed stages are rn1_open, rn1_extend, two_sided_complete), `RECOVERY_*`,
`order acks/readbacks` as a separate kind (acks are implicit: ORDER is logged after the venue accepted the order;
rejections are `PMUS_ORDER_REJECTED`), `intl_guard_*` other than `intl_guard_pull`/`intl_guard_enabled`,
`REWARD_LED_*` trades (only `REWARD_LED_DISCOVERY`/`REWARD_LED_RANK`), `BEST_BID_QUOTE` before c13/c14.

### Sources per campaign

- **railway** (c02, c04, c05, c06, c09, c10, c11, c12, c14): complete paging of the deploy stream with the
  exclusion filter below; pages were contiguous (each page ended where the next began).
- **c07** (24 Nov 17:00 - 27 Nov 23:53Z): ORDER and FILL rows only, from the committed
  `analysis/l5/sports/reward_economics_20261127/orders_fills_22_27nov.json` (same bytes as the profcamp copy).
  Railway was not re-paged for 3.3 days of logs; no quote/fair/markout/PILOT_PNL lines.
- **c08** (28 Nov 00:25-05:15Z): local production export `raw3/events.jsonl` (00:16-03:15Z only, includes the
  kinds that export kept) plus FILL rows from committed `railway_extract_20261201.json` (`taker_completion`).
  03:15-05:15Z has fills only.
- **c13** (30 Nov 00:55-15:50Z): local partial production export `acq/ev.jsonl.gz` (sampled; 13,840 lines for the
  whole of 30 Nov, max in-window gap about 80 min) plus FILL rows from `railway_extract_20261201.json`.
  Not a complete log.

### Kinds excluded at fetch or build time

heartbeat (about 9 KB each; no thin projection kept), `COMBO_*`, `CRYPTO_*`/`crypto_*` and crypto slugs
(`cpcsol`, `updown`), `MANUAL_ORDER_IDS`, `MANUAL_FILL_STUDY` (manual account trades, not the bot),
`XV_PAPER_*` (paper), `registry_read`, `reward_discovery`, `place_refused_submission_lock` (hundreds per minute
while locked), `ws_error_frame`, container volume-mount lines, and any line containing `L5_LIVE_HB`.
For the later pages of c10 and c11 and for most of c12 (from about 17:36Z) and most of c14, `LIVE_FAIR` lines with
`why=live_fair_no_fresh_source` (no value) were also excluded at fetch time.

**c12 partial kind:** `RN1_JOIN_TOUCH` (the bot's touch view every ~5 s) was excluded for most of c12 to keep paging
tractable. It is present only for 17:36-17:50, 18:11-18:26, 18:45-19:02, 19:20-19:38, 20:01-20:14, 20:43-20:50,
21:19-21:26, 21:55-22:02, 22:32-22:38 and 01:09-01:24Z. It is complete in c09, c10, c11.

## Schemas

### events.jsonl.gz
`{"ts_log": Railway ingest time (ns precision), "src": log prefix (PMUS_TWO_SIDED, PMUS_MICRO_PREVIEW, PMUS_ORDER_REJECTED, ...),
"kind": original kind, "t": bot event time, ...original fields..., "_source": provenance}`.
`PMUS_MICRO_PREVIEW` lines are stored as kind `MICRO_PREVIEW` (order pre-flight preview: stage, side, price, qty, post_only).
Non-JSON lines are kind `_text`. Important kinds for fill/adverse-selection work:

| kind | content |
|---|---|
| boot | full effective config (controller, rn1, recovery, safeguards) at each restart |
| SUBMISSION_LOCK_STATE | whether new exposure / completions were allowed |
| ORDER | placement: slug, side (YES/NO, buy-only), px, qty, stage (rn1_open, two_sided_complete, rn1_extend, best_bid_*, ...), phase (pregame/live), lane, ticks_behind_best_bid (later releases), order_id (hashed) |
| FILL | venue fill: slug, side, px, qty, order_id (hashed), pos after fill, phase, seen_late_s |
| FILL_MARKOUT | role (open/complete/extend), unpaired_before, book_before {bid, ask, age_s, entry_vs_mid}, fair_before, h.{5,30,120,300}.{markout, bid, ask, late_s} |
| RN1_CANCEL / BEST_BID_CANCEL / cancelled_all_own / order_closed_by_venue | order removal and its reason |
| RN1_QUOTE / RN1_JOIN_TOUCH / RN1_TOUCH_EV / BEST_BID_QUOTE | per-pass quote decision with the bot's bid/ask view, wants, blocks, fair coverage |
| LIVE_FAIR / SHARP_SHADOW / INTL_SNAPSHOT_REJECT / intl_guard_pull | independent fair observations (international book, Kalshi, sportsbook) and rejections |
| jump_pause / VOL_PAUSE / reactive_pull | jump and volatility pauses with prev/new bid/ask |
| SELECTED / RESELECTED / released_* / RN1_TF_SELECT / RN1_*_RANK | market selection |
| PAIR_LOCKED | pair count and average pair cost |
| PILOT_PNL | per-market inventory, pair cost, residual, bot realized_net; campaign totals |
| CAMPAIGN_ECONOMICS | campaign settled_trading / rewards split by market and sport |
| SETTLEMENT_RECORDED | venue public final price per market |
| INVENTORY_RECONCILE / ACCOUNT_RISK / ACCOUNT_AUDIT | venue position reconciliation and account limits |
| REWARD_CHECK / REWARD_LEDGER | reward rows and ledger periods |
| L5_BRAIN_DECISION / _OUTCOME / _ALLOCATION | brain observations (c14) |

### orders.csv
t, slug, sport, side, px, qty, stage, phase, lane, ticks_behind_best_bid, post_only (from the matching MICRO_PREVIEW),
maker_taker (`maker_post_only` when the preview had post_only=true; `maker_assumed` when no preview matched;
`taker` when the stage name says so), order_hash, filled_qty, n_fills, first_fill_t, time_to_first_fill_s,
close_kind/close_t (first later event of a cancel/close/pull-like kind that references the same order hash),
first_other_ref_kind/_t (first later non-fill event referencing the order), in_campaign_window, source.
An order with n_fills=0 and no close reference may still have been cancelled by a bulk action
(`cancelled_all_own`, restart) that does not list ids.

### fills.csv
t, slug, sport, side, px, qty, stage, role, maker_taker, order_hash, order_px/qty/t, ticks_behind_best_bid, phase,
pos_yes_after, pos_no_after, side_inv_before/after (same-side inventory derived from pos), unpaired_before,
seen_late_s, book_bid_before/ask_before/book_age_s/entry_vs_mid/fair_before and markout_5s/30s/120s/300s
(from FILL_MARKOUT; blank where the release did not log markouts), in_campaign_window, label, source.
Prices are YES-or-NO side prices as logged (a NO fill at 0.42 is a NO contract bought at 0.42).

### markets.csv / markets_all_campaigns.csv
campaign, slug, sport, game_start (when logged), order and fill counts, the last PILOT_PNL by_market state
(yes/no qty, avg prices, completed_pairs, pair_cost, residual, pilot_realized_net, worst_case_net, fees),
CAMPAIGN_ECONOMICS per-market fields where present, settle_px_yes + settle_source, and
venue_realized_usd_acct_audit_1dec (venue activity rows; settled/realized).

### books.jsonl.gz (c04, c09, c10)
c04 (from `tonight/quotes_[ab].jsonl`): t, slug, us_state, us_bid, us_bid_qty, us_ask, us_ask_qty,
us_bid3_qty/us_ask3_qty (sum of 3 displayed levels), us_shares_cum (cumulative traded shares), intl_bid/_qty,
intl_ask/_qty. c09/c10 (from the 28 Nov cross-venue sampler): t (US sample time), slug (tape slug prefixed with
`aec-`), us_bid/ask/qty, us_bid3/us_ask3 (3 levels [px, qty]), us_shares_cum, t_intl, intl_bid/ask/qty.

**Refresh cadence.** Rows are sampled every 3 s, but the US book in these tapes only changes state about every
30 s (median interval between distinct (bid, ask, bid_qty, ask_qty) states: 30.0 s in c04, c09 and c10; see
`books_cadence.json`). Treat sub-30 s US book dynamics as unobserved. The international book in the same rows
is in the same rows (its cadence was not measured here). The bot's own book view (RN1_JOIN_TOUCH every ~5 s on the active market, RN1_QUOTE,
BEST_BID_QUOTE, FILL_MARKOUT.book_before with age_s) is in events.jsonl.gz.

Book coverage: c04 21:05-23:10Z, 1 of 2 markets (nba det-atl); c09 17:58-19:45Z only (the sampler had a gap
14:28-17:58Z), 14 markets; c10 21:45-22:55Z only (sampler ended 22:55Z), 5 markets. No public book tape exists in
this dataset for c02, c05, c06, c07, c08, c11, c12, c13, c14.

### rewards (account/reward_rows.csv, campaigns/*/rewards.csv)
marketSlug, sport, date, reward_usd, status (PAID/PENDING/SKIPPED), programType, seen (latest time the row was seen),
source. REWARD_CHECK logs only the first 50 rows (`rows_brief`) plus samples, so this is a union of what was
logged (85 rows), not the venue's full 214-row history. Only PAID is money.

## Sanitization

- Venue order ids, client order ids and boot ids are replaced by `h_` + 16 hex of sha256(salt + id), applied to
  id fields, id-shaped dict keys, and ids embedded in text (order preview strings). The salt was generated
  randomly for this export and is **not** committed, so hashes join placements, fills, markouts and cancels inside
  this dataset only.
- URL fields are replaced by `[redacted-url]`; internal hostnames by `[redacted-host]`; container volume paths dropped.
- The public international CLOB asset id field `token` is renamed `intl_asset_id` (public market identifier, not a
  credential). The boolean `intl_token` in RN1_QUOTE.fair_coverage is a flag, not a credential.
- No credentials, API keys, signatures, wallet addresses, emails or account/user ids were present in the kept lines;
  `scripts/scan_output.py` reports the final scan; the result for this commit is in `scan_result.txt`.
- Account-level cash balances and lifetime account P&L (PILOT_PNL.cash, ACCOUNT_RISK, ACCOUNT_AUDIT) are kept as
  evidence; they identify no account.

## Known gaps

- c07: ORDER/FILL only (no quotes, fair, markouts, PILOT_PNL, rewards per campaign beyond REWARD_CHECK rows).
- c08: events only 00:16-03:15Z; fills to 05:15Z. c13: sampled export (not complete).
- c12: RN1_JOIN_TOUCH partial (windows listed above). FILL_MARKOUT is sparse before 29 Nov (c09 has 1).
- Post-window PILOT_PNL/CAMPAIGN_ECONOMICS for c02, c05, c06, c09, c10, c11 were read but returned inline and were
  not stored verbatim. They showed bot realized_net (pair cash) of c02 +0.35, c05 +0.33, c06 +0.03, c09 +0.235,
  c10 +0.25, c11 +0.12 with no residuals, matching the reconstruction. The three SETTLEMENT_RECORDED lines seen there
  are stored (`_source` = transcribed). c04 and c14 post-window lines are stored verbatim.
- Settlement prices come from the bot's SETTLEMENT_RECORDED lines and public caches; markets without fills often have
  no price. `settle_c.json` prices use outcomePrices[0] and their YES orientation is unverified.
- Rewards: 85 of 214 venue reward rows (see above). No profitable campaign market has a PAID row.
- Railway retention reached the oldest window (22 Nov), so no campaign was lost to retention; c07/c08/c13 were
  not re-paged by choice (volume), not because logs were missing.
- Heartbeats were not kept (no websocket-status projection).

## What only the production tape volume could provide

The bot writes its own tape to `/state/pmus-spring/two_sided/tape` on the Railway volume. This export could
not read it (read-only log access only). That tape would add: (1) every book frame the bot acted on for every
selected market and campaign (not only the 3 public-tape windows here), at the bot's websocket cadence rather
than the ~30 s US-book change cadence of the public sampler; (2) full depth and queue position around each resting
order, needed to estimate queue-ahead and true fill probability per price level; (3) the trade prints that hit
the bot's orders versus prints at other levels (adverse-selection attribution); (4) complete coverage for c07,
c08, c13 and the excluded/partial kinds (RN1_JOIN_TOUCH in c12, heartbeats); (5) exact book state at order
placement and cancel times for orders that never filled.

## Reproduce

`scripts/fetch/`: Railway `get-logs` paging (limit 500, contiguous backward cursors, exclusion filter above;
outputs saved to files then ingested). `scripts/build_evidence.py` with env RAW, SCR, REPO, OUT, SALT builds every
file; `scripts/scan_output.py <dir>` runs the sanitization scan. A new salt yields different hashes.
