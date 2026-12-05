# BTC5m lock-and-grow: disarmed deployment record and 24-window A/B authorization request (2026-12-05)

**State:** `3e261e46e` is DEPLOYED and DISARMED on `l5-btc5m-live`. Nothing is armed and no variable was changed. The A/B campaign below waits for explicit owner approval.

## 1. Before the push (13:51–13:54Z)

| Check | Evidence | Result |
|---|---|---|
| Submission pause | The R1 close set applied `L5_SUBMIT_PAUSE=1` and `L5_SHADOW_ONLY=1`, confirmed by `reports/l5_btc5m_r1_recovery_campaign_close_20261205.md` and deployment `a74d9a66`, 12:35Z. This session only sees redacted variable values. | set |
| Expired envelope | `L5_BTC5M_PERSISTENT_GATE {ok:false, reason:ENVELOPE_EXPIRED}` every 15 s | yes |
| Disarmed | `L5_BTC5M_RESIDENT_DISARMED {can_submit:false, stored_state:MONITOR, latched:false}` | yes |
| Outstanding orders | Watchdog `open_orders: 0`, `still_open: []`, `overdue: []` | 0 |
| Watchdog health | `l5-halt-watchdog` (deployment `c3720459`) sweeps every 20 s with `cancel_enabled:true` and `halt:false`. All 3 registries are OK, including `l5-btc5m-live:8090`. | healthy |

## 2. Push and deployment

- **Push.** At 13:54:29Z I pushed `3e261e46e2806c2b688f108a8feff71d7b2f524e` to `release/l5-btc5m-recovery-rc5`, a fast-forward from `7468d1866`: 3 commits, 6 files, +657 lines, no force.
- **The push did not trigger a deploy.** Nothing had started after about 6 minutes.
  - On this lane, every earlier deploy came from connecting the branch (01:48Z, which was also when the branch was created) or from variable changes. None came from a push.
  - The previous package claimed the lane auto-deploys on push. That was wrong.
- **What I did instead.** To carry out the authorized disarmed deployment, I re-attached the same repo and branch (`connect-service-source`, no commit pin, no other setting changed). That builds the branch head.
- **Deployment `9e5fce69-5038-4d28-896b-ea0841ab152a`:**
  - created 13:56:22Z; SUCCESS at 13:57:22Z;
  - commit `3e261e46e2806c2b688f108a8feff71d7b2f524e`;
  - replaces `a74d9a66`, which is now REMOVED and is the rollback target.

## 3. After deployment (13:57–13:58Z)

| Check | Evidence | Result |
|---|---|---|
| Exact running SHA | Railway deployment `9e5fce69` commitHash `3e261e46e2806c2b688f108a8feff71d7b2f524e`, status SUCCESS | verified |
| Order submission disabled | `L5_BTC5M_ARM {armed:false, reason:ENVELOPE:ENVELOPE_EXPIRED}`, `L5_BTC5M_NOT_ARMED`, then `RESIDENT_DISARMED {can_submit:false}` every 15 s. The executor has no transport. | disabled |
| Lock-and-grow inactive | No `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE` / `_LOCK_MIN_USD` variable on the service, so `lock_grow_arm()` returns OFF and the trajectory floor is the R1 live rule. No STEP runs while disarmed. | inactive |
| Outstanding orders | Watchdog `open_orders: 0` at 13:57:38Z, 13:57:58Z and 13:58:19Z; account service `order_progress.live_orders: 0` | 0 |
| Unresolved settlements | `L5_BTC5M_SETTLEMENT_RECOVERY {considered:[], left:[], exposure_after_usd:"0"}`; account `unresolved_accounting.count 0`; `unresolved_cost_basis.count 0` | none |
| Account reconciliation | `account_risk_publication.lifetime_basis {reconciled:true, complete:true}`; `account_exposure.account_total_worst_case_usd 0` | reconciled |
| Watchdog health | Sweeping, with registry `l5-btc5m-live:8090:OK` against the new deployment | healthy |
| No unrelated redeploys | Project-wide deployment list: the only deployment since 12:35Z is `9e5fce69` (this lane). The last other service deploy was `l5-pmus-live` `7026794a` at 01:37Z, unchanged. The watchdog is unchanged (`c3720459`). | none |
| Effective config at boot | Identical to `a74d9a66`'s boot line: clip 0.05, side 0.30, unmatched 0.10, window loss 0.20, completed pair cost 0.96, live_order_bound 2, max_resting 4, no new entry after 270 s, taker_completion false (disarmed set) | unchanged |

## 4. Frozen artifacts

All are at commit `fbb83e477` (pushed); the 15:00Z set is at `e50fb2c03`.

| Artifact | sha256 |
|---|---|
| `scripts/l5_btc5m_eval/o6_check.py` (acceptance: `--floor lockgrow`, 14 tests pass) | `46edd294cbfe31b3b3c39ea4d520d9ea150e5d8a8f834b5b20ed21c107d3da57` |
| `scripts/l5_btc5m_eval/ab_campaign_set.py` | `5526e616c4b6b8ba891979286ecb15771aff0f25baf119108ebe770af9e21a13` |
| `scripts/l5_btc5m_eval/ab_lockgrow_eval.py` (per-window table; violation column superseded by O6) | `102c5c9cdbeccc546fcee71c587db58402ca55db71505ead284a370b031bfb3e` |
| `reports/evidence/lockgrow_20261205/ab_set_20261205-1500z.json` | `a6a9a5545c7efc0c71bb00327893cd871f2269e61bbfeae648d9579df7324f38` |
| `reports/evidence/lockgrow_20261205/ab_close_set.json` | `625c42b2de19b942eab324c59c89e81e2cda3eb3d678e14c8763c04278f50890` |

## 5. Proposed campaign: earliest feasible today

| | |
|---|---|
| **First window** | **2026-12-05T15:00:00Z** (`cpc-btc-updown-5m-2026-12-05-1500z`) |
| **Last window** | 16:55:00Z, ending 17:00:00Z |
| **Campaign end (NOT_AFTER)** | **2026-12-05T17:00:00Z** |
| Windows | 24 consecutive. Arm by slug parity: 15:00 is index 180 (even), so A; 15:05 is B; and so on. 12 A / 12 B. |
| Arm by | about 14:40Z (apply the set, then a one-minute redeploy, then about 15 minutes of pre-window checks). **This needs owner approval by about 14:35Z.** If approval comes later, the start moves to the first 5-minute boundary at least 25 minutes after approval. The set is rebuilt with the same command and must again print SELF_CLOSING at grace 0. |
| Built with | `python3 scripts/l5_btc5m_eval/ab_campaign_set.py 2026-12-05T15:00:00Z`: SELF_CLOSING at the standard grace and at **grace 0** |

### Effective settings

These are R1's limits, unchanged. Only three variables are added.

| Setting | Value |
|---|---|
| Clip / side cap / aggregate | $0.05 / $0.30 / $0.55 (envelope max_aggregate and max_per_market $0.55) |
| Unmatched / window loss / campaign loss halt | $0.10 / $0.20 / $0.60 |
| Completion and completed-pair cost | 0.96 / 0.96 |
| Trajectory dip | $0.02 |
| Taker completion | YES, ≤ $0.10, margin 0.01, 1 tick slippage, fee coefficient floor 0.11 |
| Recovery | MAKER, pair-cap exemption for recovery only (trigger fixed at mark ≤ −0.01) |
| **Lock-and-grow (added)** | `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=ALTERNATE`, `L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_MIN_USD=0.01` (frozen) |
| **Late favourite (added)** | `L5_LATE_FAVORITE=OFF`. Its execution is explicitly disabled. It is the one order path not floor-checked. |
| Owner approval | 24 `window_starts` 15:00–16:55Z, max_windows 24, max exposure $0.55, max daily loss $0.60 |
| Ceiling allowance | $0.60 above the account lifetime at arm (`anchor_lifetime_usd` = lifetime realized at arm; now −79.2565) |
| Unchanged lane limits | account cap $10.00, max exposure $5.00, live order bound 2, max resting 4, no new entry after 270 s |

### Money-capable permissions all expire at exactly 17:00:00Z

| Document | expires_utc |
|---|---|
| `L5_PERSISTENT_ENVELOPE` | 2026-12-05T17:00:00Z |
| `L5_CAMPAIGN_APPROVAL_BTC5M` | 2026-12-05T17:00:00Z |
| `L5_BTC5M_CEILING_ALLOWANCE` | 2026-12-05T17:00:00Z |
| `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN` | 2026-12-05T17:00:00Z |
| `L5_BTC5M_NOT_AFTER` | 2026-12-05T17:00:00Z (the lane returns to MONITOR) |
| `L5_BTC5M_CAMPAIGN_LOSS_HALT` | 17:30Z. It can only stop trading, so it is not money-capable. |

- Every validator refuses at `now >= expires_utc`.
- Settlement after 17:00 is GET-only bookkeeping.
- Administrative cleanup (pause, shadow, clearing the documents per `ab_close_set.json`) has no safety role and may happen later.

### Current account risk room (account service heartbeat, 13:58:11Z)

| Limit | Used | Room |
|---|---|---|
| **Equity-baseline drawdown** (owner baseline 2026-12-03, max $0.60) | $0.0324 | **$0.5676. This is the binding loss bound for the campaign** (below the $0.60 campaign halt and allowance). |
| Portfolio drawdown (max $25) | $18.7676 | $6.2324 |
| Daily realized loss halt ($50) | −$0.0536 today | $49.9464 |
| Account worst-case exposure (max $3.00) | $0 | $3.00 |
| Defensive taker budget (lifetime $2.00, PMUS lane) | $0.4992 | $1.5008 (not used by BTC5m) |
| Unresolved accounting / cost basis | 0 / 0 | — |
| Available cash | $293.6426 | — |

### Acceptance and stop conditions

- **Pre-registered acceptance: 0 arm-B O6 violations**, from `o6_check.py --floor lockgrow` on the campaign's STEP logs.
- Cancel-race, pending-cancel, pre-lock and unmanaged fills are reported as leakage and do not fail the check.
- Stop conditions O1–O5 are R1's, unchanged. An O6 violation in arm B means disarm.
- P&L, losing windows, give-back, capital and recovery are exploratory at n = 12 + 12.
- Settled P&L is labelled settled, not realized, until cash-confirmed.

## 6. Authorization request (not yet given)

Approve **arming** `l5-btc5m-live` for the 24-window lock-and-grow A/B from **15:00:00Z to 17:00:00Z on 2026-12-05**:
- with exactly the settings above;
- with `L5_LATE_FAVORITE=OFF`;
- with every money-capable document expiring at 17:00:00Z;
- with R1's limits, and the account's own $0.5676 equity-baseline room binding.

No capital or limit change.

If approval arrives after about 14:35Z, the first window moves to the next feasible 5-minute boundary, still 24 windows, and the times above shift with it.

## 7. Arming record (owner authorization received 14:02Z)

The owner authorized arming for 15:00:00Z–17:00:00Z on 2026-12-05, with the settings in §5 and late favourite OFF.

### Pre-arm verification (14:03–14:06Z)

| Gate | Evidence | Result |
|---|---|---|
| Fresh account reconciliation | `L5_LIVE_HB` 14:03:16Z: `lifetime_basis reconciled/complete`, lifetime −79.2565, unresolved accounting 0, unresolved cost basis 0, venue basis REPORT (9 passes) | pass |
| Effective risk room | equity baseline refusal null, room **$0.5676**; portfolio drawdown room $6.2324; daily halt room $49.9464; exposure 0 / $3.00 | pass |
| Exact deployment SHA | `9e5fce69` SUCCESS, commit `3e261e46e2806c2b688f108a8feff71d7b2f524e` | pass |
| Zero outstanding orders | watchdog 14:04:46–14:06:07Z `open_orders 0`, 3/3 registries OK; account `live_orders 0` | pass |
| Frozen O6 checker | `o6_check.py` sha256 `46edd294…3da57` unchanged | pass |
| Effective campaign settings | `ab_arm_fill.py` fills only the arm-time fields of the frozen set (sha256-checked, values otherwise identical) | pass |
| Local validators | envelope ok and `ENVELOPE_EXPIRED` at 17:00:00Z; approval ok; probe ok for all 24 windows and refused after the last; loss halt ok first/last; allowance room 0.6000 first/last and `EXPIRED` at 17:00:00Z; recovery MAKER, exemption YES, recovery taker false; late favourite disabled; arms ABAB…AB (12/12) | pass |
| Self-closing | `self_closing` SELF_CLOSING at the standard grace and at grace 0 | pass |

### Allowance anchor

- **The anchor is the lane's own combined lifetime figure, not the account service's lifetime alone.** `account_risk()` adds this lane's unbooked lifetime losses (−3.04) and venue-basis losses (−8.0656) to the account's −79.2565. That gives **−90.3621**.
- I armed with that figure at 14:07Z (deployment `ed42c7f5`).
- A pass does not log the reading, so at 14:11Z I briefly set the anchor to −79.2565 (deployment `646fb121`). That anchor can only fail closed, and no authorized window was open.
  - The lane logged `ALLOWANCE_SPENT` with `lifetime_realized_usd −90.36210000`.
  - `btc5m_shortfall_added_by_market` was 0 for all 24 R1 markets.
- At 14:13Z I restored −90.3621 (deployment **`ba200a31`**). Allowance room is exactly **0.6000**, and no `BLOCKED` line has appeared since.
- R1 needed the same two-step correction. Its first anchor, −79.2029, was refused the same way.

### Applied set

`reports/evidence/lockgrow_20261205/ab_arm_applied_stage1.json`:
- campaign id `btc5m-lockgrow-ab-20261205-1500z`;
- issued 14:06:43Z;
- approval nonce `b5m-0505c40fb2cc43a02b06cd65`;
- all four money-capable documents expire at 2026-12-05T17:00:00Z;
- `L5_BTC5M_NOT_AFTER` 17:00:00Z; loss halt 17:30Z (stop-only).

The final allowance anchor is −90.3621, as in that file.

**Deployments.** Every variable change redeploys the same SHA, so the armed lane runs on `ba200a31`, not `9e5fce69`. All are commit `3e261e46e`. Nothing else changed.

### Boot (`ba200a31`, 14:14:37Z)

- `L5_BTC5M_ARM {armed:true, already:true, campaign_nonce b5m-0505c40f…}`.
- `EFFECTIVE_CONFIG`: clip 0.05, side 0.30, unmatched 0.10, window loss 0.20, completed pair 0.96, `campaign_loss_halt SET`, `taker_completion true`. These are identical to R1's boot.
- Windows before 15:00 report `TRANSPORT_NOT_ARMED`, `PROBE_OTHER_MARKET` and `binding_exposure_usd 0.5676`, so the equity-baseline room binds.
