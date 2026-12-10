# Larger BTC5m development campaign: executable approval package

Status: **for owner review. Nothing is deployed, armed or approved.** Generated offline by `scripts/l5_btc5m_arming_package.py` on branch `dev/l5-btc5m-deterioration-candidate`. The release SHA is the commit that adds this file (see `git log -1 -- analysis/l5/btc5m/econ2/larger_package`). Owner approval applies only to that exact SHA.

## PLACEHOLDER: reissue at arm time

`package_PLACEHOLDER_*.json` uses T0 = 2026-12-10T22:00Z, issued 21:40Z. That was the next full hour after generation. **The nonces, T0, issue time, window list and document digest are void.** The owner, or the operator under the owner's approval, regenerates the package at arm time with the same flags and a fresh `--t0`, `--issued` and `--day-realized-usd`. `args.txt` holds the exact flags. Use the validator's `ok: true` output as printed. The approval caps a campaign at 4 hours from issue (`l5_campaign_approval.MAX_CAMPAIGN_S`), and 24 windows take 2 hours, so issue the package less than 2 hours before T0.

```
python scripts/l5_btc5m_arming_package.py $(cat args.txt | sed 's/--t0 [^ ]*//; s/--issued [^ ]*//') \
  --t0 <NEXT_FULL_HOUR>Z --issued <NOW>Z --deployment <L5_DEPLOYMENT_ID> \
  --day-realized-usd <publisher day_realized.utc_day_realized_usd>
```

Validation on both files: `{"ok": true, "failures": []}`. The checks are: every window passes through the release's own parsers (envelope, approval gate, probe campaign document, loss halt including the stop fields), `enter_armed`, the preflight's self-closing rows, window counts (24 everywhere, including `--live-max-windows 24`), lane window-loss equals document window-loss, maker-only, and daily headroom.

## Package

| Limit | Value | Where it lives |
|---|---|---|
| Campaign loss | 2.00 | probe `max_campaign_loss_usd`, halt `max_loss_usd` |
| Exposure | 2.00 | envelope `max_aggregate_usd` / `max_per_market_usd`, approval `max_total_exposure_usd` |
| Daily ceiling | 5.00 | envelope + approval `max_daily_loss_usd`; account `L5_DAILY_REALIZED_LOSS_HALT_USD` |
| Window loss | 0.50 | probe `max_window_loss_usd` = `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD` |
| Unmatched | 0.40 | `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` |
| Consecutive-loss stop | 3 windows each <= -0.15 | halt `stop_consecutive_losses` / `stop_loss_per_window_usd` |
| Windows / orders per window | 24 / 40 | `L5_LIVE_AUTH_MAX_WINDOWS`, `L5_BTC5M_MAX_ORDERS_PER_WINDOW` |
| Submissions / replaces | 960 / 960 | `L5_LIVE_AUTH_MAX_SUBMISSIONS`, `L5_LIVE_AUTH_MAX_REPLACE` |
| Live orders | 2 | `live_order_bound()` for a 1-rung straddle (code, unchanged) |
| Taker | off | envelope `taker_allowed=false`, `L5_BTC5M_TAKER_COMPLETION=NO` |
| Portfolio equity-baseline drawdown | 10.00 | publisher dashboard (owner) |

### Why the stop is 3 windows each at or below -0.15

- 3 x 0.15 = 0.45. That is below one window cap (0.50) and about 22% of the campaign allowance. The stop fires long before the $2 halt does.
- The last live campaign averaged about -0.009 per window, so -0.15 is roughly 16 times typical. The worst offline replay window for the deterioration candidate was -0.16 (an estimate, not a live result). Three such windows in a row are a regime signal, not noise.
- 0.15 is 30% of the window cap. A single full-cap loss (-0.50) still counts toward the streak, and a smaller loss or any win breaks it.
- The stop is settled-ledger based. The worse of the lane ledger and the venue result is used per market. It survives a restart and never auto-resumes. Only a new owner halt document can lift it.

## Daily headroom (task 4)

The envelope's `WORST_CASE_DAILY_LOSS` check is `realized_today_loss + at_risk + order <= max_daily_loss_usd` (`src/l5_persistent_mode.py:596-603`). The campaign therefore needs `daily - lost_today >= campaign_loss + exposure`.

| Case | Computation | Result |
|---|---|---|
| Today (UTC day realized -0.2527) | 5.00 - 0.2527 = 4.7473 >= 2.00 + 2.00 = 4.00 | pass, 0.7473 spare |
| Fresh UTC day (realized 0) | 5.00 - 0 = 5.00 >= 4.00 | pass, 1.00 spare |
| Approval claim (`BTC5M_DAILY_LOSS_LIMIT`, settled only) | today 4.7473 >= 2.00; fresh 5.00 >= 2.00 | pass |
| Account publisher daily halt 5.00 | room = 5.00 + day = 4.7473 (today) or 5.00 (fresh) | campaign 2.00 binds |
| Cumulative ceiling | 85 + (-74.64) = 10.36 | campaign 2.00 fits; after a full $2 loss, 8.36 remains |
| Equity-baseline drawdown | 10.00 (owner-set) | not binding at $2 |

The package fails if more than 1.00 is already lost on the UTC day: 5.00 - 1.0001 < 4.00. Placeholder T0 22:00Z runs 22:00-24:00Z, which is entirely on 2026-12-10, so the "today" row applies to it.

## Railway variables to set

### Lane service `09271601` (BTC5m lane)

From the package output (`variables`), regenerated at arm time:

| Variable | Value |
|---|---|
| `L5_PERSISTENT_ENVELOPE` | from package (aggregate 2.00, per-market 2.00, daily 5.00, taker false) |
| `L5_CAMPAIGN_APPROVAL_BTC5M` | from package (24 window_starts, exposure 2.00, daily 5.00) |
| `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN` | from package (window 0.50, campaign 2.00, ALL_WINDOWS) |
| `L5_BTC5M_CAMPAIGN_LOSS_HALT` | from package (max_loss 2.00, stop 3 / 0.15) |
| `L5_BTC5M_ACCUMULATION_DOC_SHA256` | from package |
| `L5_BTC5M_NOT_AFTER`, `L5_LIVE_AUTH_NOT_AFTER` | last window end, from package |
| `L5_LIVE_AUTH_MAX_WINDOWS` | `24` |
| `L5_WINDOW_BUDGET_EXACT` | `ON` |
| `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD` | `0.50` |
| `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` | `0.40` |
| `L5_BTC5M_MAX_ORDERS_PER_WINDOW` | `40` |
| `L5_LIVE_AUTH_MAX_SUBMISSIONS` | `960` |
| `L5_LIVE_AUTH_MAX_REPLACE` | `960` |
| `L5_BTC5M_DYNAMIC_SIZING` | `OFF` (as printed for a dynamic-accum package) |
| `L5_BTC5M_DYNAMIC_ACCUM` | `ON` |
| `L5_BTC5M_TAKER_COMPLETION` | `NO` |
| `L5_BTC5M_CAMPAIGN` | `ON` |
| `L5_BTC5M_ACCUMULATION` | `ALL` |
| `PMUS_Q1_ARM` | equal to the existing `PMUS_Q1_SESSION_ID` (owner; never printed) |

These are not printed by the script, but the sizing check needs them:

| Variable | Value | Why |
|---|---|---|
| `L5_LIVE_AUTH_MAX_OPEN` | `960` (or unset) | an older small value (48/150) binds first; `budget_reach` needs OPEN / 40 >= 24 |
| `L5_LIVE_AUTH_MAX_COMPLETE` | `960` (or unset) | an older small value would strand unmatched inventory |
| `L5_BTC5M_STRADDLE_MAX_SIDE_USD` | `1.20` | per-side filled+resting cap (`DACC_SIDE_CAP`). (2.00 + 0.40) / 2 lets one side carry the matched half plus the whole unmatched allowance. Clamped in code at 4.50 |
| `L5_ACCOUNT_MAX_EXPOSURE_USD` / `L5_ACCOUNT_LANES` | cap / lanes >= `2.00` (e.g. 2.00 with 1 lane; the last recorded 3.00 works only with 1 lane) | `lane_cap()` divides the account cap by the lane count, and the result bounds `effective_params` and `_place` |
| `L5_BTC5M_CLIP_USD` | unchanged (e.g. 0.08) | per-order size. The plan grows frequency before size; fills of about $0.01-0.05 leave 25-50 adds of headroom inside $2 |
| `L5_BTC5M_DYNAMIC_ACCUM_GROSS_USD` | unset (default 10) or >= `2.00` | gross spend per window (`DACC_GROSS_CEILING`) |
| `L5_BTC5M_DYNAMIC_ACCUM_CLIP_USD` | unset, or >= the clip | it can only tighten the clip |
| Strategy-selection DACC flags (valuation, dominance, cycle) | **unchanged** | this package changes no strategy |
| Watchdog / `L5_HALT_URL` / `L5_ACCOUNT_RISK_URL` | **unchanged** | |

### Publisher `l5-pmus-live`

| Variable | Value |
|---|---|
| `L5_DAILY_REALIZED_LOSS_HALT_USD` | `5.00` (the code floor is 5; values outside [5, 50] fall back to 5) |
| `L5_MAX_CUMULATIVE_LOSS_USD` | `85` (unchanged; headroom 10.36) |
| Portfolio equity-baseline `max_drawdown_usd` | **`10` — set by the owner in the dashboard** |

## Code ceilings raised by this release (owner approval required for this SHA)

- `scripts/l5_btc5m_arming_package.py`: hard ceilings for campaign loss 0.60 -> 2.00, exposure 0.60 -> 2.00 and window loss 0.20 -> 0.50. New flags: `--exposure-usd`, `--daily-loss-usd` (>= loss + exposure, <= 5.00), `--unmatched-usd`, `--orders-per-window`, `--max-submissions`, `--max-replace` and `--stop-*`. Legacy defaults are unchanged.
- `src/l5_behaviour_probe.py`: campaign `MAX_CAMPAIGN_LOSS_USD` 1.50 -> 2.00, and a new campaign-only `CAMPAIGN_MAX_WINDOW_LOSS_USD` 0.50. The single-window document keeps 0.45. Without this change the probe refuses the package with `PROBE_*_ABOVE_CODE_MAXIMUM`.
- `src/l5_btc5m_execution.py`: consecutive-loss stop, configured through the halt document. Absent fields leave behaviour unchanged.
