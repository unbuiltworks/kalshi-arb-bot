# BTC5m PAIR mode (`phased=2`) live validation: authorisation package (NOT APPROVED, NOT APPLIED)

**Purpose.** Measure actual execution and settlement economics of pair-economics Win-Win (PAIR mode) on our own account. Offline replay has no parity with live execution, and the simulator is pessimistically biased. The offline results are not evidence of profit:
- `PAIR.md`: held-out -0.112 $/w at 2 s.
- `ECON_UNPHASED_vs_PAIR.md`: matched pair cost about 1.00.

This campaign tests execution, pair cost, completion and settlement under live fills. It does not test a profit claim.

**Status.** Prepared offline on 2026-12-12. Nothing was set, deployed or armed. Only the owner's own words, naming the release SHA, T0, the hard expiry and the limits below, authorise anything.

## 0. Release SHA

| item | value |
|---|---|
| **release (lane code)** | `93d000786e3e82633f0e88f6631f1b43123c55bd` (branch `dev/l5-btc5m-winwin-phased`) |
| lineage | `ed2dac9cb` (A/B/C logging) → winwin seed/phased commits → `000f5cca0` → `93d00078` (PAIR mode). Contains `531a4aad` (ceiling 100) and `fcd52313` (pre-arm watchdog/headroom gates). |
| later commits on the branch | `analysis/` only (this package, ECON doc, `tools/econ_ww.py`); `src/`, `deploy/`, `scripts/` identical to 93d00078. Deploy exactly the release SHA. |
| image | `deploy/l5_btc5m_live/Dockerfile` copies `src/l5_btc5m_winwin_seed.py` |

**Reserve-policy dependency.**
- **If the publisher is RECONCILED at approval time (precondition 1),** the release is `93d00078` as above.
- **If it is not RECONCILED,** arming needs the owner-pinned reserve allowlist on `dev/l5-btc5m-abc-reserve-policy`, head `82a8b193f` at the time of writing. Another agent is finishing that branch; it adds `src/l5_arm_reserve_allowlist.py`, a runner hook and a Dockerfile copy.
  - In that case the release is a merge of that branch into this one, which another agent performs and validates.
  - **Release SHA: `<RESERVE_MERGE_SHA — placeholder, not yet produced>`.**
  - Do **not** deploy 93d00078 against an UNRECONCILED publisher.

## 1. Parameters fixed at approval time

| parameter | value |
|---|---|
| `T0` | first 5-minute slot ≥ approval time + 30 min (UTC; `MM` divisible by 5) |
| hard expiry | `T0 + 120 min` (24 windows; last window opens `T0 + 115 min`) |
| campaign id | `btc5m-pair24-<YYYYMMDD>-<HHMM>z` |
| deployment | the lane's `L5_DEPLOYMENT_ID` |
| day realized | publisher `day_realized.utc_day_realized_usd` at generation time |

## 2. Generator command (run at the release SHA, at approval time)

```
python3 scripts/l5_btc5m_arming_package.py \
  --t0 <T0> --hard-expiry <T0 + 120 min> \
  --campaign-id btc5m-pair24-<YYYYMMDD>-<HHMM>z \
  --deployment <L5_DEPLOYMENT_ID> \
  --windows 24 --live-max-windows 24 \
  --maker-only --accumulation-all --dynamic-accum \
  --exposure-usd 2.00 --unmatched-usd 0.40 \
  --window-loss-usd 0.50 --daily-loss-usd 5.00 --campaign-loss-usd 2.00 \
  --stop-consecutive-losses 3 --stop-loss-per-window-usd 0.15 \
  --day-realized-usd <publisher day_realized now> \
  --winwin-phased 2
```

**Exclusivity.** `--winwin-phased` refuses `--profit-abc`, `--profit-accum`, `--selective-taker` and `--hybrid`. The PAIR mode owns every new PLACE. Controller placements are refused with `WINWIN_MODE_OWNS_PLACEMENT`.

**Dry run** at 93d00078, 2026-12-12 16:54Z:
- Inputs: T0 `2026-12-12T17:30:00Z` (placeholder; ≥ now + 30 min), hard expiry `2026-12-12T19:30:00Z`, deployment `DRYRUN`, day realized 0.
- Result: `"validation": {"ok": true, "failures": []}`.
- A T0 a day ahead is refused as `approval_stale` / `PROBE_DOCUMENT_STALE`. Generate at approval time.
- Nonces are fresh on each run. Never reuse this dry run's documents.

## 3. Full variable set (lane `l5-btc5m-live`; names and values, no secrets)

**A. Generator `variables` (copy verbatim from the approval-time run).**

| variable | value (dry run; T0 placeholders) |
|---|---|
| `L5_PERSISTENT_ENVELOPE` | JSON: approved, PERSISTENT, strategies STRADDLE+ACCUMULATE, series `cpc-btc-updown-5m-`, `taker_allowed` false, `max_aggregate_usd` 2.00, `max_per_market_usd` 2.00, `max_daily_loss_usd` 5.00, `expires_utc` = hard expiry, fresh nonce |
| `L5_CAMPAIGN_APPROVAL_BTC5M` | JSON: 24 `window_starts` T0 … T0+115, `max_windows` 24, total exposure 2.00, daily loss 5.00, hard expiry, fresh nonce |
| `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN` | JSON: class `BEHAVIOUR_PROBE_CAMPAIGN_EV_UNPROVEN`, the 24 slugs, window loss 0.50, campaign loss 2.00, fresh nonce |
| `L5_BTC5M_ACCUMULATION_DOC_SHA256` | sha256 of the probe document (generated) |
| `L5_BTC5M_CAMPAIGN_LOSS_HALT` | JSON: campaign id, `max_loss_usd` 2.00, `stop_consecutive_losses` 3, `stop_loss_per_window_usd` 0.15, expires = hard expiry |
| `L5_BTC5M_NOT_AFTER`, `L5_LIVE_AUTH_NOT_AFTER`, `L5_BTC5M_HARD_EXPIRY_UTC` | hard expiry |
| `L5_LIVE_AUTH_MAX_WINDOWS` | `24` |
| `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD` | `0.50` |
| `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` | `0.40` |
| `L5_WINDOW_BUDGET_EXACT` | `ON` |
| `L5_BTC5M_DYNAMIC_SIZING` | `OFF` |
| `L5_BTC5M_DYNAMIC_ACCUM` | `ON` |
| `L5_BTC5M_TAKER_COMPLETION` | `NO` |

**B. Generator `also`.**

| variable | value |
|---|---|
| `L5_BTC5M_CAMPAIGN` | `ON` |
| `L5_BTC5M_ACCUMULATION` | `ALL` |
| `L5_BTC5M_WINWIN_SEED` | `ON` |
| `L5_BTC5M_WINWIN_SEED_PARAMS` | `{"phased": 2}` |
| `PMUS_Q1_ARM` | the owner sets it equal to `PMUS_Q1_SESSION_ID` (never printed) |

PAIR parameters are at their module defaults. Nothing else goes in `_PARAMS`:

| parameter | default |
|---|---|
| `pair_q` | 0.75 |
| `pair_margin_early` | 0.10 |
| `pair_margin_late` | 0.02 |
| `max_imbalance_shares` | 2 |
| `add_qty` | 0.5 |
| `seed_downside_usd` | 0.60 |
| `mode` | PCT (`retain_frac` 0.5) |
| phases | 120 / 210 / 295 s |
| `maker_fee_per_share` | 0 |

**C. Must be UNSET or OFF on the lane.** The PAIR mode is exclusive, so the following must not be set:
- `L5_BTC5M_PROFIT_ABC`, `L5_BTC5M_PROFIT_LOCK*`, `L5_BTC5M_PROFIT_ACCUM*`;
- `L5_BTC5M_HYBRID_EXEC`, `L5_BTC5M_HYBRID_TAKER_POLICY`;
- `L5_BTC5M_ADAPTIVE_COMPLETION`, `L5_BTC5M_AC_LOSS_BUDGET_USD`;
- `L5_BTC5M_SELECTIVE_TAKER*`.

If a previous campaign left any of them set, remove it.

**D. Ceiling.** `L5_MAX_CUMULATIVE_LOSS_USD` = `100` on the lane and on the publisher, as in `CAMPAIGN_531a4aad.md` §3D.

**E. Everything else.** Every other cap is as in `CAMPAIGN_531a4aad.md` §3C/§3E: the fcvab24 deployment `e98e399a` variable set, compared by the owner in the dashboard (Claude never reads values). In particular:

| cap | value |
|---|---|
| clip | 0.05 |
| max side | 1.20 |
| max resting | 4 |
| live order bound | 2 |
| `L5_BTC5M_STRADDLE_OPEN_OFFSET_TICKS` | 1 |

The FCV and open-offset arms are irrelevant while the PAIR mode owns placement; leave them as in §3C there.

Names added after 2026-12-11 05:27Z stay unset. `L5_BTC5M_PREARM_HEADROOM_GATE` and `L5_BTC5M_PREARM_WATCHDOG_WAIT_S` stay unset.

**Watchdog service:** `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC` = hard expiry.

## 4. Limits (none raised; identical to CAMPAIGN_531a4aad.md §5)

| limit | value |
|---|---|
| exposure (market and aggregate) | 2.00 |
| unmatched | 0.40 |
| window loss | 0.50 |
| campaign loss | 2.00 |
| daily loss | 5.00 |
| consecutive-loss stop | 3 windows, each ≤ −0.15 |
| clip | 0.05 |
| max side | 1.20 |
| windows | 24 |
| lifetime ceiling | 100 |
| market | one at a time (BTC5m `cpc-btc-updown-5m-`) |
| orders | maker-only, post-only BUY via `_place`; no taker path; one resting PAIR order |

**Within those caps, the module adds its own bounds:**
- any-subset reserved floor ≥ −0.60 (or the PCT threshold once a floor is established);
- imbalance ≤ 2 shares;
- `cap_usd` from the executor;
- no new exposure from 210 s;
- nothing from 295 s.

**Maker-only.** Every proposal returns `post_only: True`. `_order_fault` refuses non-post-only orders (`TAKER_NEVER_SENT`). The envelope sets `taker_allowed` false and `TAKER_COMPLETION=NO`. Tests:
- `tests/test_l5_btc5m_winwin_phased.py::test_executor_flag_off_and_phased_place_is_post_only`;
- `::test_executor_caps_unchanged_with_phased`;
- `tests/test_l5_btc5m_winwin_pair.py`.

## 5. Pre-deploy checks (all must hold; recorded in the arming request)

1. **Publisher reconciled.** The account snapshot is fresh and hash-valid, with status **RECONCILED** (quote `sequence` and `content_sha256`). Otherwise an owner-approved reserve policy applies (§0, release = `<RESERVE_MERGE_SHA>`).
2. **Headroom.** `headroom.new_exposure_usd ≥ 2.50 + E + R`, with E = R = 0.00. If it falls short, use the reduced variant in `CAMPAIGN_531a4aad.md` §11 with the same formulas.
3. **Durable reconciliation.** No UNCERTAIN order, no foreign or unreconciled exposure, and **0 open orders**.
4. **Watchdog sweep.** After its redeploy, a sweep shows `halt` null, `open_orders` 0, all registries OK, and `btc5m_hard_expiry.expiry_utc` = this hard expiry.
5. **No concurrent deploys.** No other deployment is in progress or queued on the lane, publisher or watchdog. Check the deploy list immediately before step 3 of §6.
6. **Lane alone.** No other money-capable lane or campaign is armed. Sports stays locked and disarmed.
7. **Fresh preflight** at the release SHA, within 30 min of T0: the generator dry run is `ok`, and the boot checks of §6.4 pass.
8. **Ceiling.** 100 on the publisher and on the lane.
9. **Previous settlement audit.** The previous campaign's settlement audit is complete.
10. **Suite.** No new failures against the 43-id baseline.
    - Measured at 93d00078: 29 failed + 14 errors, all within the baseline, matched by id for the failures and by count for the errors.
    - After this commit (`analysis/` only): 29 failures, all in the baseline; 41 errors, of which 14 are baseline `test_pmus_status_live_handoff.py` and 27 are new pytest teardown errors on the shared `--basetemp` (`OSError: [Errno 39] Directory not empty`; tests from the `test_l5_publisher_*`, `test_l5_btc5m_*`, `test_gemini_*`, `test_pmus_*` and `test_*_venue_*` families).
    - **This item does not yet hold.** Rerun the suite on a fresh `--basetemp` and require no new failure or error before arming.

## 6. Deploy sequence (only after owner approval of the exact SHA)

1. Stage all §3 variables with skipDeploys. Remove the §3C names.
2. **Watchdog first.** Set `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC`, redeploy the watchdog alone, and wait for a sweep that meets check 4.
3. **Lane alone.** Deploy with `commitSha = <release SHA>`, at least 5 min before T0.
4. **Boot check before T0** (halt on any mismatch):
   - `L5_BTC5M_STORED_STATE` is not latched.
   - `PREARM_WATCHDOG` and `PREARM_HEADROOM` are ARM_OK.
   - `L5_BTC5M_ARM` is ok with the new nonce.
   - `L5_BTC5M_PLAN` lists the 24 approved slugs.
   - `EFFECTIVE_CONFIG` caps equal §4: max_exposure 2.00, clip 0.05, max_side 1.20, max_unmatched 0.40, max_window_loss 0.50, taker_completion false.
5. **First STEP of window 1:**
   - `report["winwin"]` is present.
   - `snapshot.state` is SEEDING or SEED_PARTIAL; `phase` is EARLY; `margin` and `c_target` are present.
   - Every controller PLACE is refused with `WINWIN_MODE_OWNS_PLACEMENT`.
   - No `hybrid_exec` grant.
   - If `report["winwin"]["why"]` starts with `ERROR:` or `PARAMS_INVALID`, halt.

## 7. Per-window measurements

Every figure comes from venue-confirmed fills and settlement, through the durable ledger and the publisher. Report simulated and confirmed figures separately and never mix them.

**P&L:**
- matched profit = matched shares × (1 − avg UP cost − avg DOWN cost);
- unmatched settlement P&L;
- net settled P&L;
- fees.

**Inventory:**
- capital deployed;
- net $ per $ of capital;
- shares acquired UP/DOWN;
- matched shares;
- completion rate (2·matched/acquired);
- all-in pair cost, per window and as a campaign p25/p50/p75;
- max unmatched shares and max unmatched $.

**Order activity by phase** (early <120 s, middle 120–210 s, late ≥210 s):
- orders placed, filled (≥1 fill), cancelled and refused, with refusal reasons;
- PAIR `why` and `refused` counts (`NO_PROFITABLE_COMPLETION_PATH`, `IMBALANCE_CAP`, `INVARIANT_REFUSED`, `BUDGET`).

**Execution quality:**
- decision-to-ack and decision-to-first-fill latency;
- maker share, which must be 100%;
- cancel latency.

**Comparison:** the same metrics from `ECON_UNPHASED_vs_PAIR.md` (simulated, PAIR 2 s), shown side by side and labelled SIMULATED.

**Incentives:** rewards and rebates only once credited, kept separate from P&L.

## 8. Stop conditions (terminal; no automatic relaunch)

- **Window and campaign limits:**
  - hard expiry, after which the lane cancels by exact id and latches;
  - 24 windows completed;
  - `CAMPAIGN_LOSS_EXHAUSTED` (campaign loss 2.00);
  - 3 consecutive windows each ≤ −0.15;
  - daily loss 5.00;
  - window loss 0.50 (per-window halt);
  - unmatched 0.40 (per-window cap).
- **Fail-closed events:**
  - any UNCERTAIN order, or any reconciliation mismatch, which is fail-closed (cancels still run);
  - the watchdog halt;
  - `report["winwin"]["why"]` = `ERROR:*`;
  - any non-post-only order observed (must be impossible; halt and investigate).
- **Manual abort:** set `L5_LIVE_HALT` or the watchdog halt, then confirm `open_orders` 0 in the next sweep.
- **Rollback:** after open orders are 0, remove the §3A/B documents and redeploy the previous lane image if wanted.
- **No repeat or rearm.** The next campaign needs a new package and fresh approval.

## 9. Settlement audit plan

1. **Wait for resolution** of all 24 markets, then for the publisher to show them settled and redeemed.
2. **Per window, reconcile ledger fills** (order id, side, qty, price, fee) **against venue fills**, with an exact-id match; record any missing or extra fill as a finding.
3. **Compute the settlement payout** from the venue resolution: `qty[winner]` × $1. Net = payout − all-in cost. Split it into matched profit and unmatched settlement P&L using the §7 definitions, and count each cost once.
4. **Cross-check** that the sum of window nets equals the publisher's realized-P&L change over the campaign, after excluding unrelated activity. Any difference is reported, not absorbed.
5. **Rewards and rebates**, once credited, are reported as a separate line.
6. **Output.** Write `analysis/l5/btc5m/divergence/CAMPAIGN_PAIR_<id>_SETTLEMENT.md` with:
   - the per-window table;
   - every losing window;
   - the worst window;
   - pair-cost distribution;
   - completion;
   - activity by phase;
   - latency;
   - the comparison with simulation.

   Label each figure venue-confirmed or simulated.
7. **Account data stays local:** no account data or ids on GitHub.
8. **Decision.** Any successor (continue, change parameters, or stop PAIR) is a new owner decision based on this audit.

## 10. Approval sentence (owner's own words; fill the brackets)

> I approve the BTC5m PAIR (phased=2) validation campaign on commit [93d000786e3e82633f0e88f6631f1b43123c55bd | RESERVE_MERGE_SHA], campaign id btc5m-pair24-[YYYYMMDD]-[HHMM]z, T0 [YYYY-MM-DDTHH:MMZ], hard expiry [T0 + 120 min], 24 windows, one market, maker-only, with the variable set in LIVE_VALIDATION_PACKAGE.md §3 and these limits unchanged: exposure 2.00, unmatched 0.40, window loss 0.50, campaign loss 2.00, daily loss 5.00, stop after 3 consecutive losses of 0.15, clip 0.05, side 1.20, lifetime ceiling 100. No taker, no automatic relaunch. Deploy the watchdog first, then the lane alone at this SHA.
