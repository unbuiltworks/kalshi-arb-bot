# BTC5m Friday reference controller (frozen)

Offline, read-only reconstruction made on 2026-12-07. No deploy, no Railway write, no order, no arming.
This directory freezes the successful Friday live campaign as the behavioural reference for BTC5m work.

Labels used throughout:

- **settled** = venue settlement P&L for the window (and, for the campaign, the confirmed cash delta).
- **reconstructed** = arithmetic on our own venue-confirmed orders and fills.
- Nothing here is a forecast, and the campaign is 24 windows at $0.0x size. It is a behavioural
  reference, not evidence of positive expectancy (the 48-window pooled mean is about zero; see
  `reports/l5_btc5m_campaign_close_20261204_1800z.md` on `origin/release/pmdata-analysis-oneshot`).

## 1. Identity

| Item | Value |
|---|---|
| Campaign | `btc5m-campaign-20261204-1505z` |
| Windows | 24 five-minute windows, `cpc-btc-updown-5m-2026-12-04-1505z` to `-1700z` (15:05Z to 17:05Z, Fri 2026-12-04) |
| Commit | `99e4a7bc3ebc908bb97abd38ea2e4deb55981909` ("Deploy trigger: BTC5m fill-price rc2 (disarmed)", 2026-12-04 14:39Z) |
| Branch | `release/l5-btc5m-fill-price-rc2` |
| Railway service | `l5-btc5m-live` (`09271601-9e58-4add-8343-fdabede5679d`), project `50fb7357-…`, environment production |
| Deployment | `e38cf464-bbd4-4e5d-97ee-cee8b772302a`, created 2026-12-04T15:03:35Z, container start 15:04:38Z |
| Other deployments of the same commit | `90b97b24-…` (14:53Z, before the campaign) and `685bae88-…` (17:06Z, after it). Neither traded these windows. |
| Start command | `python3 -u -m src.l5_5m_fleet`, Dockerfile `deploy/l5_btc5m_live/Dockerfile`, restart policy NEVER |
| Decision code | `src/l5_btc5m_controller.py` (`decide`, STRADDLE branch) and `src/l5_btc5m_execution.py` (`Btc5mExecutor`) |

Result, all 24 windows:

| Metric | Value | Label |
|---|---|---|
| Net P&L | **+$0.0312** | settled; cash delta 293.7025 → 293.7337 with $0 unexplained (baseline metrics report) |
| Orders submitted | 379 (194 filled, 120 post-only rejects, 65 cancelled unfilled) | venue order records |
| Fills | **175 maker, 19 taker** | venue order records |
| Capital deployed | $3.9788 total, largest window $0.4553 | reconstructed |
| Matched-pair profit / residual P&L | +$0.2735 / −$0.2423 (matched 3.84 shares at average pair cost 0.9288) | reconstructed |
| Venue fees | $0.0000 on every order | venue order records |
| Rebates / rewards | none evidenced, none assumed | |

## 2. Strategy configuration (non-secret)

### 2a. Logged at boot: `L5_BTC5M_EFFECTIVE_CONFIG`, deployment e38cf464, 15:04:38Z

```json
{
  "account_cap_usd": "10.00",
  "account_lanes": 1,
  "behaviour_probe_campaign_document_set": true,
  "behaviour_probe_document_set": false,
  "campaign_loss_halt": "SET",
  "clip_usd": "0.05",
  "entry_mode": "STRADDLE",
  "inventory_ranking": false,
  "live_order_bound": 2,
  "max_exposure_usd": "5.00",
  "max_resting_entries": 4,
  "min_complement_shares": "0",
  "no_new_entry_after_s": 270.0,
  "p_complete_set": false,
  "p_lone_win_set": false,
  "p_pair_natural_set": false,
  "straddle_book_relative": true,
  "straddle_completion_pair_cost": "0.90",
  "straddle_entry_bid_band": "0:0",
  "straddle_ev_basis": "",
  "straddle_fill_edge_per_share": null,
  "straddle_fill_model_measured": true,
  "straddle_heavy_underdog_margin": "0",
  "straddle_join_ticks": 0,
  "straddle_leg_max_age_s": 240.0,
  "straddle_max_completed_pair_cost": "0.96",
  "straddle_max_side_usd": "0.30",
  "straddle_max_unmatched_usd": "0.10",
  "straddle_max_window_loss_usd": "0.20",
  "straddle_one_sided_control": false,
  "straddle_pace_side_cap": false,
  "straddle_pair_ceiling": "0.99",
  "straddle_repeat_enabled": true,
  "straddle_reprice_ticks_per_clip": 0,
  "straddle_requote_ticks": 2,
  "straddle_stop_adding_heavy_underdog": false,
  "taker_completion": true
}
```

Other boot lines of the same deployment:

- `L5_5M_FLEET_START`: strategies `["BTC5M"]`, `account_lanes` 1, `account_cap_usd` 10.00, restart policy NONE.
- `L5_BTC5M_REFERENCE`: asset btc, index symbol BRTI, `window_s` 300.
- `L5_BTC5M_ARM`: armed, state ARMED. The campaign nonce and digest are redacted here.
- Submission budget (every `L5_BTC5M_START`): OPEN 150, REPLACE 900, COMPLETE 450. Spent when the
  last window (1700z) started: OPEN 73, REPLACE 199, COMPLETE 97.

### 2b. Evidenced by every STEP record (866 of 866)

- Behaviour-probe document: class `BEHAVIOUR_PROBE_CAMPAIGN_EV_UNPROVEN`, completion
  `PAYOFF_AWARE_BOUNDED`, `max_window_loss_usd` 0.20, `taker_completion_only` true.
- Binding exposure: $0.55 per market (799 steps; 0.5431 and 0.5346 on 67 steps where the shared
  reservation was lower).
- **Trajectory dip $0.02.** In all 181 `TRAJECTORY_ADD` sizing records taken from a locked position,
  `floor` equals the current lock minus exactly 0.020000.
- Stop-adding-below-cost is ON: 417 steps held with `HEAVY_SIDE_BELOW_COST`.
- Payoff / unified sizing is ON: sizing reasons are `WIN_WIN` (201), `TRAJECTORY_ADD` (181),
  `HOLD:negative_edge_not_a_hedge` (90), `HOLD:nothing_to_size` (12), `HOLD:hedge_too_expensive` (2).

### 2c. Not in the boot log (taken from prior reports; not re-read from Railway variables)

The variable values were deliberately not read (they sit beside credentials). These limits are quoted
from `analysis/l5/sports/winwin/WINWIN_SHARED_CONTROLLER_20261207.md` on `origin/dev/pmus-sports-rc52`,
which cites `reports/l5_release_package_20261204.md`:

- taker completion: **$0.10 maximum notional per order**, minimum margin 0.01, 1 tick slippage,
  fee-coefficient floor 0.11;
- daily / campaign / allowance loss limit $0.60.

What the ledger shows for the taker cap: the largest taker order was **$0.0210** notional and the
median $0.0044, so the $0.10 cap never bound. The ledger is consistent with the cap but cannot prove
its configured value.

## 3. Behaviour of the reference, measured from the ledger

These are the invariants a replay or a candidate controller must reproduce before it is called
"the Friday controller". All are reconstructed from the 194 fills.

| # | Behaviour | Measured on Friday |
|---|---|---|
| R1 | Maker-first, touch quoting, small clips | 175 of 194 fills maker; median fill 0.035 shares / $0.017; median time resting before a maker fill 0.95 s |
| R2 | Floor guard after the opening fill | 77 later fills lowered the worst-case P&L; **every one by at most $0.02** (the dip). 0 violations. |
| R3 | Opening fill is not floor-guarded | 24 opening fills lowered the floor by $0.039 on average, up to $0.0495 (one clip) |
| R4 | Heavy side held | only 5 of 194 fills added to the already-larger side (all ≤ 0.03 shares, within the dip); 417 steps held `HEAVY_SIDE_BELOW_COST` |
| R5 | Completion is the main activity | 93 fills bought the lighter side and raised the floor by $2.0025 in total |
| R6 | Taker is completion-only, pair ≤ 0.90 | 19 taker fills, all on the lighter side; pair cost against the held average basis 0.63 to 0.8561; 21 further cross attempts refused `TAKER_PAIR_NOT_PROFITABLE` |
| R7 | Taker size cap | largest taker order $0.0210 |
| R8 | No forced pairing | 13 windows ended not Win-Win and rode to settlement; every order is a buy of UP or DOWN; no late forced taker exists in the ledger |
| R9 | Matched pairs are cheap | average matched pair cost 0.9288; per-window 0.61 to 0.99 |

## 4. Data provenance

| Data | Source | Recovered |
|---|---|---|
| Orders and fills | Railway deploy logs of deployment e38cf464, `L5_BTC5M_SESSION_REPORT`, one per window, fetched 2026-12-07 | **24 of 24 reports; 379 orders; 194 fills** |
| Decision steps and book top | same logs, `L5_BTC5M_STEP`, 15:05Z–17:05Z | 866 steps |
| Boot configuration | same logs, 15:04:38Z | complete |
| Venue settlement P&L | `L5_BTC5M_MIDWINDOW_SETTLEMENT` in the same logs (22 windows read this session, all equal to the baseline) and `reports/l5_btc5m_campaign_1505z_baseline_metrics.json` on `origin/release/pmdata-analysis-oneshot` (winner, settled P&L and source for all 24) | 24 of 24 |
| Cash confirmation | baseline metrics report (account-service `L5_LIVE_CASH`) | quoted, not re-fetched |

Checks made by the scripts:

- Each window's fill cost recomputed from venue prices equals the lane's own `fills_cost_usd` exactly (24 of 24).
- 186 of the 194 fills also appear in a STEP `fills` list with the same quantity and price; the other 8
  filled after the last STEP of their window (during the close).
- Reconstructed P&L under the settled winner equals the settled P&L exactly in 24 of 24 windows.
- Counts match the known campaign facts: 379 submitted, 175 maker, 19 taker, +0.0312.

Raw Railway exports are not committed. `extract_ledger.py` documents the inputs; the derived CSVs in
`data/` contain only our own orders, fills, decision steps (top of book as our lane logged it) and settlement.

## 5. Limits of the recovery

- **Granularity is one row per order.** The venue record gives one terminal state per order. Every
  filled order filled completely, so no partial fill is hidden, but if an order filled in two
  executions they are one row. Fill time is the venue `lastTransactTime` of the filled order.
- **Settlement source differs by window.** 20 windows carry `VENUE_SETTLEMENT_PNL` and 4 carry
  `VENUE_RESOLUTION_ARITHMETIC` (1520z, 1550z, 1605z, 1700z) in the baseline. This session's log read
  did show venue settlement P&L lines for 1550z and 1605z, equal to the baseline figures.
- **Book path is sampled, not continuous.** Mid-price features use the book top logged at each STEP
  (about every 5 s). Eight windows have a decision gap of 160–200 s or a late start (1515z, 1530z,
  1600z, 1605z, 1610z, 1615z, 1640z, 1655z) where the lane logged `L5_BTC5M_BLOCKED`
  (`UNRESOLVED_COST_BASIS`) and no book. The baseline report counts 5 blocked windows; the STEP
  gaps show 8. No book was interpolated across the gaps.
- **The $0.10 taker cap value and the loss limits** are quoted from prior reports, not from the boot log.
- The account-service cash lines were not re-fetched.

## 6. Files

| File | Content |
|---|---|
| `extract_ledger.py` | Railway log exports → `data/orders.csv`, `data/fills.csv`, `data/steps.csv`, `data/settlement.csv` |
| `rebuild_windows.py` | fills → `data/window_states.csv` (state after every fill), `data/windows.{csv,json}`, `data/win_vs_loss.json`, `WINDOWS.md` |
| `WINDOWS.md` | 24-row summary |
| `WIN_VS_LOSS.md` | what separated winning and losing windows |
| `CONTROLLER_DIFF.md` | Friday commit vs current production and vs the maker-hybrid release |
| `SPORTS_NOTE.md` | how the same inventory economics would carry to sports (design note) |

Rebuild: `python3 analysis/l5/btc5m/friday_reference/rebuild_windows.py` (reads only `data/`).
