# Larger BTC5m development campaign package: budget assessment

Status: **analysis only, for owner review**. Nothing here is deployed, armed or approved. All numbers labelled *estimate* are estimates; none is realized profit.
Branch `dev/l5-btc5m-deterioration-candidate`, base HEAD `6af51e8f`. Date 2026-12-10.

Proposed package: portfolio drawdown $10, campaign loss $2, window loss $0.50, exposure $3, unmatched $0.50, 24 consecutive windows, maker-only, existing watchdog and loss protections.

## 1. Gates the package maps to

| Gate (refusal) | Where | Reads | Current code bound | Binds after raise? |
|---|---|---|---|---|
| Envelope limits (`ENVELOPE_EXCEEDS_CODE_CEILING`) | `l5_persistent_mode.py` ~183 | envelope `max_aggregate_usd`, `max_per_market_usd`, `max_daily_loss_usd` | code ceilings 10 / 5 / **5** | daily loss capped at $5 |
| Envelope worst case (`WORST_CASE_DAILY_LOSS`) | `l5_persistent_mode.py` ~598 | worst = −day_loss + aggregate_exposure + notional vs `max_daily_loss_usd` | — | **yes**: needs daily ≥ campaign loss + exposure = $5.00 (exactly the code ceiling) |
| Per-market / aggregate (`PER_MARKET_EXPOSURE`, `AGGREGATE_EXPOSURE`) | same | envelope per-market / aggregate | — | set both to $3 |
| Exposure ceiling | runner `exposure_ceiling()` ~4623 | min(`params.max_exposure_usd`, approval `max_total_exposure_usd`) | arming package hardcodes `CAMPAIGN_EXPOSURE_USD = "0.60"` | **yes until script changed** |
| Room-follows-ceiling / `LOSS_ROOM_EXHAUSTED` / `OPEN_EXPOSURE_EXCEEDS_LOSS_ROOM` | runner ~4560-4590 | binding = min(ceiling, `loss_room_usd`); refuses window if committed (filled cost + resting) > binding | — | **yes**: effective exposure = min($3, remaining room) ≤ $2 at start, shrinking with every loss |
| Loss room | runner ~1553-1610 | min(daily halt + day realized, cumulative ceiling + lifetime, campaign halt, equity-block (drawdown) `room_usd`) | — | campaign $2 is the min; $10 drawdown not binding |
| Executor exposure (`BTC5M_EXPOSURE_CAP`) | execution ~3993 | `params.max_exposure_usd` | — | set = $3 |
| Pending reservation | execution `pending_worst_case_usd` ~4209/4609 | other markets' worst case | — | single market, ~0 |
| Unmatched cap | execution ~850 `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` | env, clamped to `STRADDLE_CLIP_MAX_USD` = 2.25 | ok | no |
| Max side | execution ~684 | clamped to 4.50 | ok | no |
| Window loss | execution ~1876 `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD`, probe doc `max_window_loss_usd` (must be equal) | code ceiling 2.25; **arming package `MAX_WINDOW_LOSS_CEILING_USD = "0.20"`** | **yes until script changed** |
| Campaign loss | arming package `CAMPAIGN_LOSS_CEILING_USD = "0.60"`; halt doc `max_loss_usd`; approval `max_daily_loss_usd` | **yes until script changed** |
| Clip size (`clip_usd_refusal`) | execution ~3977 | clip ≤ `STRADDLE_CLIP_MAX_USD` 2.25 | no (typical fills ~$0.01-0.05) |
| Live orders (`MAX_LIVE_ORDERS`) | execution ~3956 | `max_live_orders` default 2 | **yes**: caps concurrent resting at 2 |
| Per-window order cap (`WINDOW_ORDER_CAP`) | execution ~521/3990 `L5_BTC5M_MAX_ORDERS_PER_WINDOW` | openings only | **yes** if left small |
| Submission budget | live_authorization ~913 `L5_LIVE_AUTH_MAX_SUBMISSIONS` | campaign total | **yes** if left at small-campaign value |
| Replace budget | live_authorization ~1036 `L5_LIVE_AUTH_MAX_REPLACE` | campaign total | **yes** if left small |
| Windows | `L5_LIVE_AUTH_MAX_WINDOWS` | must equal 24 | set 24 |
| Taker cap | `TAKER_COMPLETION_MAX_USD_CEILING` 1.00 | n/a: maker-only, `L5_BTC5M_TAKER_COMPLETION=NO`, envelope `taker_allowed=false` |

## 2. Usage estimates (estimates, not results)

Inputs: tonight's live campaign, 9 windows, −$0.0825 settled (≈ −$0.009/window), maker-only; offline replays (simulated fills, no live parity) in `arms_out.txt`, `dom_replay_out.txt`, `fill_lifecycle_out.txt`.

- Fills per window: ~9-16 (replay 112-212 fills / 13 windows; dom v3 174/13 ≈ 13).
- Contracts per window: ~3-8; capital deployed per window ~$0.13-0.41 (replay `cost` column).
- Typical fill: ~$0.01-0.05 notional.
- Under $3 exposure: ~60-300 typical fills of headroom per window, i.e. ~7-20x the replay's peak use. Money is **not** the constraint on adds/completions/reversals; order-count caps are.
- Under $0.50 unmatched: ~10-50 one-sided fills before the cap; replay residual swings were well below that. Reversals (~2/window in dom v3) fit easily.
- Loss room vs exposure: binding = min($3, room). At start room = $2, so usable exposure is **$2**, not $3. After a loss L, usable exposure is $2 − L; a window whose committed exposure exceeds that is cancelled (`OPEN_EXPOSURE_EXCEEDS_LOSS_ROOM`). With ~$0.40/window actual use this bites only after ~$1.60 of losses.
- $2 allowance absorbs: ~8 windows at $0.25, **4 windows at the $0.50 cap**; at tonight's typical −$0.009/window, 24 windows ≈ −$0.22 (estimate). Worst replay window drawdown was −$0.16 (DET) to −$0.73 (DOG-only control, which exceeds $0.50).

## 3. Mismatches and fixes

1. **Exposure $3 > campaign loss $2.** Not an outright block (ceiling follows room) but the $3 is fictitious; the envelope worst case also needs daily ≥ $5. Either keep $3 and set envelope daily loss $5.00, or set exposure $2. Recommended: exposure **$2.00** (honest) unless the owner wants the $5 envelope.
2. **Window loss $0.50 = unmatched $0.50.** A window loss is unmatched cost plus any pair-cost deficit plus fees, so a full unmatched leg settling at 0 leaves no margin. Set unmatched **$0.40**, window loss **$0.50**.
3. **Arming script ceilings** (0.60 / 0.60 / 0.20) refuse this package. Raising them is a code change needing owner approval for an exact SHA.
4. **Order-count caps** (2 live orders, per-window cap, submissions, replace) will bind long before money does.
5. Daily halt must be ≥ campaign loss + exposure or room < campaign loss.

## 4. Recommended internally consistent values

| Variable | Value |
|---|---|
| Envelope `max_daily_loss_usd` | 5.00 (code ceiling) |
| Envelope `max_aggregate_usd` / `max_per_market_usd` | 2.00 / 2.00 |
| Approval `max_total_exposure_usd`, `params.max_exposure_usd` | 2.00 |
| Approval `max_daily_loss_usd`, probe `max_campaign_loss_usd`, halt `max_loss_usd` | 2.00 |
| Probe `max_window_loss_usd` = `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD` | 0.50 |
| `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` | 0.40 |
| Account daily halt | 5.00 |
| Equity drawdown block (publisher baseline) | 10.00 |
| `L5_LIVE_AUTH_MAX_WINDOWS` | 24 |
| `L5_BTC5M_MAX_ORDERS_PER_WINDOW` | 40 |
| `L5_LIVE_AUTH_MAX_SUBMISSIONS` | 960 (24 × 40) |
| `L5_LIVE_AUTH_MAX_REPLACE` | 960 |
| `max_live_orders` | 2 (unchanged) |
| Taker | NO; envelope `taker_allowed=false` |
| Arming script ceilings | campaign 2.00, exposure 2.00, window 0.50 (code change, owner approval) |

If the owner prefers $3 exposure: aggregate/per-market/approval/params 3.00 and envelope daily 5.00. Effective exposure is still min(3, room) ≤ 2.

## Verdict

At these limits money does not run out after a few fills. Estimated use is about $0.4 per window against $2 of usable exposure and ~$0.009 typical loss per window. The campaign can absorb about 4 worst-case ($0.50) windows. What binds is (a) the arming-script ceilings, which refuse the package outright today; (b) the order-count budgets; and (c) loss room, which shrinks exposure as losses accrue. Treat this as a measurement campaign. No replay arm shows a positive edge with a CI that excludes zero.
