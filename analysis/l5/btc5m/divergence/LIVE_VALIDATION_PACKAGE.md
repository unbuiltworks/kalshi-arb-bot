# BTC5m pair-economics Win-Win (PAIR, `phased=2`) live validation: authorisation package (NOT APPROVED, NOT APPLIED)

**This campaign measures execution and settlement economics. It is not proof of profitability.**
- Offline replay has no parity with live execution, and the simulator is pessimistically biased. The simulated PAIR result on held-out windows was −0.112 $/w at 2 s (`PAIR.md` on `dev/l5-btc5m-winwin-phased`). That figure is not a forecast.
- A positive or negative result over 24 windows is a measurement on our own account. Nothing more is claimed.

**Status.**
- Prepared offline on 2026-12-12. Nothing was set, deployed or armed, and no variable was changed.
- Only the owner's own words, naming the release SHA, T0, the hard expiry, the limits and the reserve pin below, authorise anything.
- The strategy is frozen at `93d00078`: no strategy change and no further replay or sim experiment for this campaign.

## 0. Release SHA

| item | value |
|---|---|
| **release** | `558a52004d9d9d5573f548937fc7fd88de68f7d0` (branch `dev/l5-btc5m-winwin-live`) |
| parents | `93d000786e3e82633f0e88f6631f1b43123c55bd` (PAIR mode, `dev/l5-btc5m-winwin-phased`) and `82a8b193fbf007e9ea61a7bdbe9a8548d15d4899` (owner-pinned reserve allowlist, default OFF, `dev/l5-btc5m-abc-reserve-policy`) |
| merge | `--no-ff` merge commit with no conflicts. No behavioural change to either side. The reserve allowlist stays inert unless `L5_ARM_RESERVE_ALLOWLIST` is set. |
| contains | `531a4aad` (ceiling 100), `fcd52313` (pre-arm watchdog/headroom gates), `ed2dac9c` (A/B/C STEP logging) |
| image | `deploy/l5_btc5m_live/Dockerfile` copies `src/l5_btc5m_winwin_seed.py` and `src/l5_arm_reserve_allowlist.py` |
| later commits | this package only (`analysis/`). Deploy exactly the release SHA. |

A/B/C is not a prerequisite for this campaign.

## 1. Parameters fixed at approval time

| parameter | value |
|---|---|
| `T0` | first 5-minute slot ≥ approval time + 30 min (UTC; `MM` divisible by 5) |
| windows | 24 consecutive 5-minute windows, T0 … T0 + 115 min, one market at a time (`cpc-btc-updown-5m-`) |
| hard expiry | `T0 + 120 min`, carried by the lane (`L5_BTC5M_HARD_EXPIRY_UTC`, `NOT_AFTER`, `LIVE_AUTH_NOT_AFTER`, envelope) and the watchdog (`L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC`) |
| campaign id | `btc5m-pair24-<YYYYMMDD>-<HHMM>z`. It must equal the lane's `L5_EXPERIMENT_ID`, because the reserve allowlist binds to it. |
| deployment | the lane's `L5_DEPLOYMENT_ID` |
| day realized | publisher `day_realized.utc_day_realized_usd` at generation time |

## 2. Generator command (run at the release SHA, at approval time)

This is the CAMPAIGN_531a4aad flag set with `--winwin-phased 2`. `--profit-abc` and `--hybrid C` are dropped because the generator refuses them with `--winwin-phased` (exclusive; checked in the dry run). Every limit is unchanged.

```
python3 scripts/l5_btc5m_arming_package.py \
  --t0 <T0> --hard-expiry <T0 + 120 min> \
  --campaign-id btc5m-pair24-<YYYYMMDD>-<HHMM>z \
  --deployment <L5_DEPLOYMENT_ID> \
  --windows 24 --live-max-windows 24 \
  --maker-only --accumulation-all --dynamic-accum \
  --adaptive-completion ON --ac-budget-usd 0.05 \
  --exposure-usd 2.00 --unmatched-usd 0.40 \
  --window-loss-usd 0.50 --daily-loss-usd 5.00 --campaign-loss-usd 2.00 \
  --stop-consecutive-losses 3 --stop-loss-per-window-usd 0.15 \
  --day-realized-usd <publisher day_realized now> \
  --winwin-phased 2
```

**Dry run** at the release tree, 2026-12-12 16:56Z:
- Inputs: T0 `2026-12-12T18:00:00Z` (placeholder, ≥ now + 30 min), hard expiry `2026-12-12T20:00:00Z` (source `OWNER (--hard-expiry)`), deployment `DRYRUN`, day realized 0.
- Result: `"validation": {"ok": true, "failures": []}`.
- With `--profit-abc` or `--hybrid C` added, the generator exits: "--winwin-phased is maker-only and exclusive with --profit-abc / --profit-accum / --selective-taker / --hybrid".
- Nonces and document hashes are fresh on each run. Never reuse the dry run's documents.
- A T0 far in the future is refused as `approval_stale`.

**Adaptive completion is inert here.** With `L5_BTC5M_WINWIN_SEED=ON`, every controller PLACE, including adaptive-completion ops, is refused with `WINWIN_MODE_OWNS_PLACEMENT`. The flags are kept for parity with 531a4aad; only cancels from the core still run.

## 3. Exact variable list (lane `l5-btc5m-live`; names and values, no secrets)

**A. Generator `variables` (copy verbatim from the approval-time run).**

| variable | value |
|---|---|
| `L5_PERSISTENT_ENVELOPE` | JSON: approved, PERSISTENT, deployment, strategies STRADDLE+ACCUMULATE, series `cpc-btc-updown-5m-`, `taker_allowed` false, `max_aggregate_usd` 2.00, `max_per_market_usd` 2.00, `max_daily_loss_usd` 5.00, `expires_utc` = hard expiry, fresh nonce |
| `L5_CAMPAIGN_APPROVAL_BTC5M` | JSON: 24 `window_starts` T0 … T0+115, `max_windows` 24, total exposure 2.00, daily loss 5.00, hard expiry, fresh nonce |
| `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN` | JSON: class `BEHAVIOUR_PROBE_CAMPAIGN_EV_UNPROVEN`, the 24 slugs, window loss 0.50, campaign loss 2.00, fresh nonce |
| `L5_BTC5M_ACCUMULATION_DOC_SHA256` | sha256 of that probe document (generated) |
| `L5_BTC5M_CAMPAIGN_LOSS_HALT` | JSON: campaign id, `max_loss_usd` 2.00, `stop_consecutive_losses` 3, `stop_loss_per_window_usd` 0.15, expires = hard expiry |
| `L5_BTC5M_NOT_AFTER` | hard expiry |
| `L5_LIVE_AUTH_NOT_AFTER` | hard expiry |
| `L5_BTC5M_HARD_EXPIRY_UTC` | hard expiry |
| `L5_LIVE_AUTH_MAX_WINDOWS` | `24` |
| `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD` | `0.50` |
| `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` | `0.40` |
| `L5_WINDOW_BUDGET_EXACT` | `ON` |
| `L5_BTC5M_DYNAMIC_SIZING` | `OFF` |
| `L5_BTC5M_DYNAMIC_ACCUM` | `ON` |
| `L5_BTC5M_TAKER_COMPLETION` | `NO` |
| `L5_BTC5M_ADAPTIVE_COMPLETION` | `ON` |
| `L5_BTC5M_AC_LOSS_BUDGET_USD` | `0.05` |

**B. Generator `also`.**

| variable | value |
|---|---|
| `L5_BTC5M_CAMPAIGN` | `ON` |
| `L5_BTC5M_ACCUMULATION` | `ALL` |
| `L5_BTC5M_WINWIN_SEED` | `ON` |
| `L5_BTC5M_WINWIN_SEED_PARAMS` | `{"phased": 2}` |
| `PMUS_Q1_ARM` | the owner sets it equal to `PMUS_Q1_SESSION_ID` (never printed) |

PAIR parameters are at their module defaults, frozen at 93d00078: `pair_q` 0.75, `pair_margin_early` 0.10, `pair_margin_late` 0.02, `max_imbalance_shares` 2, `add_qty` 0.5, `seed_downside_usd` 0.60, `mode` PCT (`retain_frac` 0.5), phases 120/210/295 s, `maker_fee_per_share` 0.

**C. Reserve allowlist. Set only on owner approval** (`src/l5_arm_reserve_allowlist.py`). Generate it at authorisation:

```
python3 analysis/l5/btc5m/profit_lock/reserve_allowlist/pin.py \
  --campaign-id <L5_EXPERIMENT_ID = campaign id> --issued <approval UTC> --expires <≤ issued + 7 days>
```

| variable | value |
|---|---|
| `L5_ARM_RESERVE_ALLOWLIST` | canonical JSON printed by `pin.py`: schema `l5-arm-reserve-allowlist/1`, `cap_usd` "0.25", `total_usd` "-0.16", single item `{"market":"cpc-btc-updown-5m-2026-11-16-0150z","usd":"-0.16","reason":"SETTLEMENT_UNKNOWN_WORST_CASE","evidence_sha256":"5274b79845dcb8084fa7a50670a35e3b96639bc8fd69ad742948cad86065cfe7"}`, `campaign_id`, `issued_utc`, `expires_utc` |
| `L5_ARM_RESERVE_ALLOWLIST_SHA256` | sha256 of that canonical JSON, printed by `pin.py` |
| `L5_EXPERIMENT_ID` | must equal the allowlist `campaign_id` (the campaign id) |

**The sha256 is canonical per run.** It depends on `campaign_id`, `issued_utc` and `expires_utc`.
- Example (dry run only, do not use): campaign `btc5m-pair24-20261212-1800z`, issued `2026-12-12T17:20:00Z`, expires `2026-12-12T20:00:00Z` → `9d0598ec317ef7342b3a26f7575b723dfb40b1e3a1a9f1c032080b22e7bbc4ab`.
- Recompute at approval and quote the printed value in the approval sentence.
- The allowlist does not change headroom: the −0.16 stays deducted. It only lets arming accept that single named reserve item.
- Leave both variables unset when the publisher is RECONCILED with no unknown reserve.

**D. Set explicitly, as CAMPAIGN_531a4aad §3C** (fcvab24 values): `L5_BTC5M_WINWIN_FCV`=`ALTERNATE`, `L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS`=`1`, `L5_BTC5M_STRADDLE_OPEN_OFFSET_ARM`=`ALTERNATE`, `L5_BTC5M_DACC_MARKET_DOMINANCE`=`ON`. They affect only controller openings, which the PAIR mode refuses, but they are kept so the effective config equals 531a4aad.

**E. Must be UNSET on the lane.** The PAIR mode is exclusive, so remove any of these left from earlier campaigns:
- `L5_BTC5M_PROFIT_ABC`;
- `L5_BTC5M_PROFIT_LOCK`, `L5_BTC5M_PROFIT_LOCK_PARAMS`;
- `L5_BTC5M_PROFIT_ACCUM`, `L5_BTC5M_PROFIT_ACCUM_PARAMS`;
- `L5_BTC5M_HYBRID_EXEC`, `L5_BTC5M_HYBRID_TAKER_POLICY`;
- `L5_BTC5M_SELECTIVE_TAKER*`.

Also leave unset `L5_BTC5M_PREARM_HEADROOM_GATE` (unset = ON) and `L5_BTC5M_PREARM_WATCHDOG_WAIT_S` (unset = 120 s), plus every name added after 2026-12-11 05:27Z (CAMPAIGN_531a4aad §3E).

**F. Ceiling.** `L5_MAX_CUMULATIVE_LOSS_USD` = `100` on the lane and on the publisher.

**G. Everything else** equals the fcvab24 deployment `e98e399a` variable set: clip 0.05, max side 1.20, max resting 4, live order bound 2. The owner compares this in the dashboard; Claude never reads values.

**Watchdog service:** `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC` = hard expiry.

## 4. Limits (none raised; identical to CAMPAIGN_531a4aad §5)

| limit | value |
|---|---|
| exposure (market and aggregate) | 2.00 |
| unmatched | 0.40 |
| window loss | 0.50 |
| campaign loss | 2.00 |
| daily loss | 5.00 |
| consecutive-loss stop | 3 windows each ≤ −0.15 |
| clip | 0.05 |
| max side | 1.20 |
| windows | 24 |
| lifetime ceiling | 100 |

**Orders:** maker-only post-only BUY through `_place`, one market, one resting PAIR order, no taker path. The envelope sets `taker_allowed` false and `TAKER_COMPLETION=NO`, and `_order_fault` refuses any non-post-only order with `TAKER_NEVER_SENT`.

**Within those caps, the module adds its own bounds:**
- any-subset reserved floor ≥ −0.60 (or the PCT threshold once established);
- imbalance ≤ 2 shares;
- no new exposure from 210 s;
- no orders from 295 s;
- the executor `cap_usd`.

## 5. Pre-deploy checks (all must hold; recorded in the arming request)

1. **Publisher.** The account snapshot is fresh and hash-valid, and its status is RECONCILED. Otherwise the owner-approved reserve allowlist (§3C) covers exactly the single item cpc-btc-updown-5m-2026-11-16-0150z at −0.16, and no other unexplained reserve exists.
2. **Headroom.** `headroom.new_exposure_usd ≥ 2.50 + E + R` with E = R = 0.00, with the −0.16 still deducted. If it is short, use CAMPAIGN_531a4aad §11 (reduced variant) with the same formulas, and name L, w and unmatched in the approval.
3. **Durable reconciliation.** No UNCERTAIN order, no foreign or unreconciled exposure, and **0 open orders**.
4. **Watchdog sweep.** After the watchdog redeploy: `halt` null, `open_orders` 0, all registries OK, and `btc5m_hard_expiry.expiry_utc` = this hard expiry.
5. **No concurrent deploys.** Nothing is in progress or queued on the lane, publisher or watchdog. Check immediately before §6 step 3.
6. **Lane alone.** No other money-capable lane or campaign is armed. Sports stays locked and disarmed.
7. **Fresh preflight** at the release SHA within 30 min of T0: the generator run is `ok`, and `pin.py` sha256 equals the staged `L5_ARM_RESERVE_ALLOWLIST_SHA256`.
8. **Ceiling.** 100 on the publisher and on the lane.
9. **Previous settlement audit** complete.
10. **Suite** at the release SHA: no new failures against the 43-id baseline (§10).

## 6. Deploy sequence (only after owner approval of the exact SHA)

1. Stage the §3 variables with skipDeploys and remove the §3E names. Stage §3C only if approved.
2. **Watchdog first.** Set `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC`, redeploy the watchdog alone, and wait for a sweep that meets check 4.
3. **Lane alone.** `commitSha = <release SHA>`, at least 5 min before T0.
4. **Boot check before T0** (halt on any mismatch):
   - `L5_BTC5M_STORED_STATE` is not latched.
   - `PREARM_WATCHDOG` and `PREARM_HEADROOM` are ARM_OK. If the allowlist is used, the headroom line shows the allowlisted item accepted.
   - `L5_BTC5M_ARM` is ok with the new nonce.
   - `L5_BTC5M_PLAN` lists the 24 approved slugs.
   - `EFFECTIVE_CONFIG`: max_exposure 2.00, clip 0.05, max_side 1.20, max_unmatched 0.40, max_window_loss 0.50, taker_completion false.
5. **First STEP of window 1:**
   - `report["winwin"]` is present with `phase` EARLY, `margin` and `c_target`.
   - Controller PLACEs are refused with `WINWIN_MODE_OWNS_PLACEMENT`.
   - No taker grant.
   - If `why` is `ERROR:*` or `PARAMS_INVALID`, halt.

## 7. Per-window measurements (venue-confirmed only; simulated figures labelled separately)

**P&L:**
- matched profit = matched shares × (1 − avg UP all-in cost − avg DOWN all-in cost);
- unmatched settlement P&L;
- net settled P&L;
- fees.

**Inventory:**
- capital deployed;
- net $ per $ of capital;
- shares acquired UP/DOWN;
- matched shares;
- completion (2·matched/acquired);
- all-in pair cost per window and as a campaign p25/p50/p75;
- max unmatched shares and max unmatched $.

**Activity by phase** (early <120 s, middle 120–210 s, late ≥210 s):
- orders placed, filled and cancelled;
- refusals by reason (`NO_PROFITABLE_COMPLETION_PATH`, `IMBALANCE_CAP`, `INVARIANT_REFUSED`, `BUDGET`, `WINWIN_MODE_OWNS_PLACEMENT`).

**Execution:**
- decision-to-ack, decision-to-first-fill and cancel latency;
- maker share, which must be 100%.

**Reference:** the simulated PAIR figures (`ECON_UNPHASED_vs_PAIR.md` on `dev/l5-btc5m-winwin-phased`) side by side, labelled SIMULATED.

**Incentives:** rewards and rebates only once credited, on a separate line.

## 8. Stop conditions (terminal; no automatic relaunch or rearm)

- **Window and campaign limits:**
  - hard expiry, after which the lane cancels by exact id and latches, and the watchdog cancels anything later;
  - 24 windows completed;
  - `CAMPAIGN_LOSS_EXHAUSTED` (2.00);
  - 3 consecutive windows each ≤ −0.15;
  - daily loss 5.00;
  - window loss 0.50;
  - unmatched cap 0.40.
- **Fail-closed events:**
  - any UNCERTAIN order or reconciliation mismatch, which is fail-closed (own cancels still run);
  - a watchdog halt;
  - `report["winwin"]["why"]` = `ERROR:*`;
  - any non-post-only order observed;
  - the allowlist rejected or expired at a pre-trade re-check, which fails closed.
- **Manual abort:** set `L5_LIVE_HALT` or the watchdog halt, then confirm `open_orders` 0 in the next sweep.
- **Rollback:** after 0 open orders, remove §3A/B/C and redeploy the previous lane image if wanted.
- **Next campaign:** a new package and fresh approval.

## 9. Settlement audit plan

1. **Wait for resolution** of all 24 markets, then for the publisher to show them settled and redeemed.
2. **Per window, reconcile ledger fills** (order id, side, qty, price, fee) **against venue fills** with an exact-id match. Record any missing or extra fill.
3. **Compute the payout** from the venue resolution: `qty[winner]` × $1. Net = payout − all-in cost. Split it into matched profit and unmatched settlement P&L, and count each cost once.
4. **Cross-check** that the sum of window nets equals the publisher's realized-P&L change over the campaign, after excluding unrelated activity and the allowlisted −0.16 item. Any difference is reported, not absorbed.
5. **Rewards and rebates**, once credited, are reported as a separate line.
6. **Output.** Write `analysis/l5/btc5m/divergence/CAMPAIGN_PAIR_<id>_SETTLEMENT.md` with:
   - the per-window table;
   - every losing window and the worst window;
   - pair-cost distribution;
   - completion;
   - activity by phase;
   - latency;
   - the comparison with simulation.

   Label each figure venue-confirmed or simulated.
7. **Account data stays local:** no account data or ids on GitHub.
8. **Decision.** Any successor is a new owner decision based on this audit. This campaign does not establish profitability either way.

## 10. Release validation (offline, 2026-12-12)

- Merge `558a52004d9d9d5573f548937fc7fd88de68f7d0` = `93d00078` + `82a8b193f`, `--no-ff`, no conflicts.
- Targeted tests at the merge: 1199 passed, 0 failed. They cover:
  - Win-Win pair, phased and seed;
  - the profit_lock package and generator;
  - the reserve allowlist;
  - the runner and runner scenarios;
  - pre-arm headroom and watchdog;
  - authorization (btc5m, preflight, independence, campaign-is-authorization, window-bound);
  - venue-authoritative lane;
  - equity and matched-flat reconciliation, and reconciliation scope;
  - all `test_l5_watchdog*`, mandate-watchdog publish and rearm boot assertions;
  - execution, Dockerfile import closure and image deps.
- Full suite at the merge: 29 failed + 14 errors = 43 ids, identical by id to abc_baseline43 (no new, none missing); 26672 passed, 34 skipped, 1 xfailed.

## 11. Approval sentence (owner's own words; fill the brackets)

> I approve the BTC5m pair-economics Win-Win (phased=2) validation campaign on commit [558a52004d9d9d5573f548937fc7fd88de68f7d0], campaign id btc5m-pair24-[YYYYMMDD]-[HHMM]z (= L5_EXPERIMENT_ID), T0 [YYYY-MM-DDTHH:MMZ], hard expiry [T0 + 120 min], 24 consecutive windows, one BTC5m market, maker-only, with the variable set in LIVE_VALIDATION_PACKAGE.md §3 and these limits unchanged: exposure 2.00, unmatched 0.40, window loss 0.50, campaign loss 2.00, daily loss 5.00, stop after 3 consecutive losses of 0.15, clip 0.05, side 1.20, lifetime ceiling 100. [I approve the reserve allowlist for the single item cpc-btc-updown-5m-2026-11-16-0150z at −0.16, L5_ARM_RESERVE_ALLOWLIST_SHA256 = <sha printed by pin.py>, expiring <UTC>.] No taker, no automatic relaunch. Deploy the watchdog first, then the lane alone at this SHA. This campaign measures execution and economics; it is not proof of profitability.
