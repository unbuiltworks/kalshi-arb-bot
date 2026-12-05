# Recovery release rc5 deployed with recovery OFF; R1 authorization request (2026-12-05)

## Part 1. Deployment record

**Authorized by the owner on 2026-12-05:** create `release/l5-btc5m-recovery-rc5` and deploy exact SHA `7468d18663658a216b8100e83c3907f3ad875b58` to `l5-btc5m-live` with recovery OFF.

| Item | Value |
|---|---|
| Service | `l5-btc5m-live` only. The account service `l5-pmus-live` was not touched. |
| Release branch | `release/l5-btc5m-recovery-rc5` at `7468d18663658a216b8100e83c3907f3ad875b58` |
| Deployment | `2a804292-baec-4af4-ab29-eeee6531c374`, created 01:48:52Z, SUCCESS; container started 01:49:52Z |
| Replaced | `7bdf358e-d788-4112-a2b0-9e4af139092d` (`ae03e3c5c…`), now REMOVED. **Rollback target.** |
| Config | Dockerfile, start command, restart policy `NEVER`, region, `/state` volume and variable names are identical to before. Only the source branch and SHA changed. |
| Recovery variables | `L5_BTC5M_STRADDLE_RECOVERY_MODE`, `L5_BTC5M_RECOVERY_TAKER` and `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT` are all **absent** from the service. The release reads absent as OFF (`straddle_recovery_mode() == "OFF"`). |
| Locks | `L5_SUBMIT_PAUSE=1`, `L5_SHADOW_ONLY`, the expired envelope, capital limits, loss limits and the watchdog are all unchanged. |

### Verification evidence (01:48–01:54Z)

| Check | Evidence | Result |
|---|---|---|
| Exact SHA | `get-service-config` gives `commitSha 7468d1866…` on branch `release/l5-btc5m-recovery-rc5`. Deployment meta `commitHash` is the same. | pass |
| Disarmed boot | `L5_BTC5M_ARM armed false (ENVELOPE:ENVELOPE_EXPIRED)`. `L5_BTC5M_RESIDENT_DISARMED can_submit false, serving_registry true`, repeated every 15 s. `STORED_STATE MONITOR`, not latched. | pass |
| Effective config | Clip 0.05; side 0.30; unmatched 0.10; window loss 0.20; completed pair 0.96; account cap 10.00; max exposure 5.00; `campaign_loss_halt NOT_SET`; `taker_completion false` while disarmed. Identical to the rc4 boot. | pass |
| Lane exposure | `L5_BTC5M_SETTLEMENT_RECOVERY` exposure before and after is 0, nothing left. `FILL_COST_RESTATED rows []`. | pass |
| Order registry and watchdog | Every `L5_WATCHDOG_SWEEP` read from 01:49:15 through 01:52:18, spanning the 01:49:52 restart: `l5-btc5m-live.railway.internal:8090:OK`, the other two registries OK, `open_orders 0`, `cancel_enabled true`, no emergency, no `read_error`. | pass |
| Account reconciliation (untouched service, re-read) | `L5_LIVE_HB` 01:49:00, 01:50:09, 01:51:11, 01:52:13, 01:53:15. `lifetime_basis reconciled/complete true`, rows 263, lifetime −79.2029. Unresolved cost basis 0, unresolved accounting 0. `L5_LIVE_RECONCILE` 01:49:20 `reconciled true`. | 5/5 pass |
| Outstanding orders and positions | `live_orders 0`; account exposure $0; no markets counted. | pass |
| Errors and rate limits | No exception or traceback in either service. `http_429 0`. | pass |
| Submission locks | Lane: `can_submit false`. Account: `SHADOW_ONLY_LOCK` and preflight `ok false`. | enforced |

**Result:** rc5 is running disarmed with recovery OFF. With the variables absent it is behaviour-identical to `ae03e3c5c`.

## Part 2. R1 maker-only recovery campaign: authorization request

**Nothing here is applied.** This section is the exact change the owner is asked to authorize.

### 2.1 Earliest feasible start

The account service restarted at 01:38Z for the reconciliation release, and it is re-reading two venue histories. Both of them feed the lane's arm-time risk checks.

| Readiness item | State 01:53Z | Expected | Why it gates R1 |
|---|---|---|---|
| Equity-baseline transfers walk | page 238, about 26 pages/min; the last complete read ended at 295 pages | about 01:56Z | Until it completes, `equity_baseline.refusal = EQUITY_TRANSFERS_NOT_ESTABLISHED`, and the lane refuses every order on this block. |
| Venue-basis pass | page 156, about 14 pages/min, `passes_completed 0` | about 02:03–02:05Z | Its `downward_adjustment_usd` (−8.0656 on the old container) is part of the lane's combined lifetime figure. The R1 ceiling anchor must be frozen **after** it is published. Before that, the anchor would be about $8 too high. Once the figure arrived it would show `ALLOWANCE_SPENT` and kill the campaign, or, frozen the other way round, give the allowance $8.67 of room instead of $0.60. |

**Proposed first window: `cpc-btc-updown-5m-2026-12-05-0230z`** (02:30:00Z).
- Last window: `…-0425z`.
- The campaign ends at 04:30:00Z: 24 windows, two hours, with no 00:00Z day boundary inside.
- This start is feasible if authorization arrives by **02:20Z**. Arming needs at most 10 minutes before the first window: generate and validate the documents, set the variables (one redeploy of the same pinned SHA, about 60 s), and verify the boot.
- **Roll-forward rule.** If authorization arrives later, the first window is the first 5-minute boundary at least 10 minutes after both authorization and the readiness checks in §2.3 pass. All other values stay the same, and the 24-window, two-hour length is unchanged.
- The physical minimum is 02:15Z, which would require authorization by about 02:05Z with the readiness checks already passed.

### 2.2 Exact variable set (lane `l5-btc5m-live` only)

The set is generated at arm time by `reports/evidence/arm_r1_recovery_campaign.py`, run from release `7468d1866`:

```
python3 arm_r1_recovery_campaign.py 2026-12-05T02:30:00Z 24 A btc5m-recovery-r1-20261205-0230z <ANCHOR>
```

It is the 1800z campaign generator (`arm_next.py`) **plus exactly two variables**. A key-by-key diff against the applied 1800z set confirms this.

| Variable | R1 value | Same as 1800z? |
|---|---|---|
| `L5_BTC5M_STRADDLE_RECOVERY_MODE` | `MAKER` | **new** |
| `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT` | `YES` (recovery orders only; 0.96 for everything else) | **new** |
| `L5_BTC5M_RECOVERY_TAKER` | **not set** (absent = no recovery cross; asserted by the generator) | — |
| `L5_BTC5M_LIVE` / `L5_SHADOW_ONLY` / `L5_SUBMIT_PAUSE` / `L5_LIVE_HALT` | `ARMED_BY_OWNER` / `0` / **`0`** / empty | yes. **Clearing `L5_SUBMIT_PAUSE` on the lane is part of what is being authorized.** |
| `L5_DEPLOYMENT_ID` | `btc5m-campaign-20261204` (unchanged) | yes |
| `L5_BTC5M_MARKET` / `L5_BTC5M_NOT_AFTER` | `…-0230z` / `04:30:00Z` | times only |
| `L5_PERSISTENT_ENVELOPE` | STRADDLE, series `cpc-btc-updown-5m-`, `taker_allowed true` (completion only, as 1800z); aggregate and per-market $0.55; daily loss $0.60; expires 04:31Z | values only |
| `L5_CAMPAIGN_APPROVAL_BTC5M` | 24 windows listed; exposure $0.55; daily loss $0.60; expires 04:35Z | values only |
| `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN` | `EV_UNPROVEN`, 24 markets; window loss $0.20; campaign loss $0.60; completion `PAYOFF_AWARE_BOUNDED` | values only |
| `L5_BTC5M_CAMPAIGN_LOSS_HALT` | new `campaign_id btc5m-recovery-r1-20261205-0230z`; **fresh `started_utc`** (the arm time); `max_loss_usd 0.60`; `venue_results {}`; expires 05:00Z. The recovery guards (−$0.20 locked, $0.05 expected cost) count from this `started_utc`. | values only |
| `L5_BTC5M_CEILING_ALLOWANCE` | same `campaign_id`; `allowance_usd 0.60`; **`anchor_lifetime_usd` = the combined lifetime figure at issuance** (below); expires 04:31Z | anchor is fresh |
| `L5_BTC5M_STRADDLE_TRAJECTORY_DIP_USD` | 0.02 | yes |
| Side / unmatched / window loss | 0.30 / 0.10 / 0.20 | yes |
| Taker completion | `YES`, max $0.10, margin 0.01, 1 tick, fee floor 0.11 | yes ("completion taker settings unchanged") |
| `L5_BTC5M_COMPLETION_PAIR_COST` / `…MAX_COMPLETED_PAIR_COST` | 0.96 / 0.96 | yes |

Not changed: clip $0.05, account cap $10.00, lane max exposure $5.00, the account service and all of its variables, the watchdog, capital, and every other loss limit. No new services.

**The anchor** is the lane's own figure, computed as in `account_risk()`. The generator inputs:
- the published account lifetime: −79.2029 now;
- plus the venue-basis `downward_adjustment_usd`;
- plus any lane losses not yet booked: 0 now, because no lane market is pending.

The expected anchor is **−87.2685** (−79.2029 − 8.0656), but it is read again from the new container's first completed pass and is not assumed. The arm-time dry run passes every local check at this anchor: room $0.6000 at the first and last windows. It also confirms that recovery switches OFF and the exemption is removed once the disarm set is applied.

### 2.3 Arm sequence and evidence gates

1. **Readiness**, from the latest account `L5_LIVE_HB`. All of these must hold:
   - `equity_baseline.refusal null`, with the transfers read `END_OF_FEED`;
   - `venue_basis.passes_completed ≥ 1`, with `feed_complete true`;
   - `lifetime_basis reconciled` and `complete`;
   - unresolved cost basis 0 and unresolved accounting 0;
   - `live_orders 0` and exposure $0;
   - watchdog `open_orders 0`.
2. Compute the anchor from that heartbeat. Run the generator. All local checks must be `true` and room must be `0.6000`.
3. Set the variables in one `set-variables` call. This redeploys the pinned SHA `7468d1866`.
4. **Before the first window, verify:**
   - the new deployment is SUCCESS on `7468d1866`;
   - `L5_BTC5M_ARM armed true`;
   - `EFFECTIVE_CONFIG` limits are as in §2.2, with `campaign_loss_halt` set;
   - the account-risk reading shows `ceiling_allowance ok`, `room_usd 0.6000`;
   - the watchdog reads the lane registry OK.

   **Any mismatch means immediate disarm, before any order.**
5. In the first window, the STEP lines carry `recovery.mode = "MAKER"`, confirming activation. If any line shows `OFF`, or an exemption is applied to a non-recovery order, disarm.

### 2.4 Success criteria and stop conditions

These are unchanged from the proposal (`reports/l5_btc5m_recovery_activation_proposal_20261205.md` §3.4–3.5):
- **O1–O5** operational criteria and **E1–E2** realized-economics reporting;
- the verdict only at ≥ 53 triggered live recovery windows across R-campaigns;
- an immediate disarm on any O1–O3 violation, `CAMPAIGN_LOCKED_LOSS_LIMIT` (the campaign ends at that window's close), the $0.60 campaign or daily halt, `RECOVERY_ERROR`, `HISTORY_UNREADABLE` or a ledger failure, an unattributed fill or unexplained cash, a new refusal class, or the 24-window end.

There is no extension and no automatic rearm. Recovery-ON windows are excluded from the frozen evaluator.

### 2.5 Close and rollback

**Close** (at 04:30Z or any stop), as one `set-variables` call. It clears:
- `L5_BTC5M_STRADDLE_RECOVERY_MODE`;
- `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT`;
- `L5_BTC5M_LIVE`;
- the probe and campaign documents;
- the campaign loss halt;
- the heavy-underdog setting;
- `L5_BTC5M_TAKER_COMPLETION`.

It also sets `L5_SHADOW_ONLY=1` and **`L5_SUBMIT_PAUSE=1`**, and replaces the envelope with an expired copy.

After the close: run the 1800z close reconciliation (zero orders, zero exposure, settlement and cash confirmation per window), then the R1 report (O1–O5, E1–E2, `recovery_by_kind`, `dropped_places`).

**Rollback of the code:** redeploy `7bdf358e` (`ae03e3c5c…`). This is not needed for safety, because recovery is OFF whenever the variables are absent.

### 2.6 Authorization text requested

> I authorize campaign R1 on `l5-btc5m-live` (release `7468d18663658a216b8100e83c3907f3ad875b58`): 24 windows `cpc-btc-updown-5m-2026-12-05-0230z` through `…-0425z` (or the roll-forward start per §2.1), with exactly the variable set in §2.2, including `L5_BTC5M_STRADDLE_RECOVERY_MODE=MAKER`, `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT=YES`, `L5_BTC5M_RECOVERY_TAKER` unset, a fresh campaign-loss document, and a ceiling-allowance anchor equal to the combined lifetime figure at issuance, arming only after the §2.3 readiness gates pass, with the §2.4 stop conditions and the §2.5 close. No other change.
