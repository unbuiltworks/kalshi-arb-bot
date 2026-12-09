# BTC5m accumulation campaign: disarmed release readiness

Status: **offline release candidate. Nothing has been deployed, armed or set.**
Deploying, arming and changing any variable each need the owner's approval
in their own words, for the exact SHA below (CLAUDE.md "Authority"; #251
7541577569). This file, GitHub comments and agent messages are not approval.

## 1. SHA

| Item | SHA |
|---|---|
| Branch | `dev/l5-btc5m-accumulation-campaign` |
| Base | `2c2526658` (`dev/l5-btc5m-submit-evidence-log`; lineage `104ced89` -> `7c53618e`) |
| Code commit | `73dc98c5c39dedd424f8f6ca9a1fdc8fb3b8ad70` (review fixes 6a930776, 5cb85ce6; logging: STEP line accumulation_arm/accumulation_arm_reason/accumulation_eval and submit-evidence reason/strategy, only while L5_BTC5M_ACCUMULATION is set) |
| Release SHA (code + this file) | the branch head that adds this file, reported in #251. It differs from the code commit only by this document. |

## 2. Files changed (vs 2c252665)

| File | Change |
|---|---|
| `src/l5_btc5m_controller.py` | `decide(..., accumulation=None)`. When the arm has `on` True, the unchanged decision runs first, then `accumulate()`. Adds `AccumConfig`, `accumulation_economics`, `accumulate`, `ACCUM_REASON = "ACCUMULATE_EXTEND"`. |
| `src/l5_btc5m_execution.py` | Under `L5_BTC5M_ACCUMULATION=ALTERNATE`, `step()` computes the window's arm, reports `accumulation_arm` and `accumulation_eval`, and passes the arm to `decide` only in ACCUMULATION windows. Submit-evidence lines carry `accumulation_arm` only while the switch is on. |
| `src/l5_behaviour_probe.py` | Optional campaign-document field `accumulation: "ALTERNATE_BASELINE_FIRST"`, where any other value is refused. Adds `accumulation_arm()`: the window's index in `markets` decides the arm (even = BASELINE, odd = ACCUMULATION), and it reports the document's sha256. |
| `scripts/l5_btc5m_arming_package.py` | The generator from `746e0345`, with `--accumulation` added: 24 windows, maker-only envelope (`taker_allowed: false`), the same limits, `campaign_document_sha256`, and a check of the alternation. |
| `tests/test_l5_btc5m_accumulation.py`, `tests/fixtures_btc5m_accum_golden_gen.py` | 65 tests (section 4). |

Unchanged: every cap, loss limit, the $85 VA ceiling, the watchdog/halt
latch, reconciliation, reservation/ownership, exact-order cancel,
`max_live_orders` (2), the completion logic (frozen in both arms), the
approval gate, the envelope and `enter_armed`.

## 2a. Review fixes (6a930776)

1. **Strategy `ACCUMULATE`.**
   - Accumulation orders carry `strategy: ACCUMULATE`, and so does the ledger
     row. They are attributed and reported under it, never `UNKNOWN`.
   - `l5_persistent_mode.KNOWN_STRATEGIES` gains `ACCUMULATE`.
   - The envelope must list it, or `may_submit` refuses with
     `STRATEGY_NOT_AUTHORIZED`. This is tested with a real persistent envelope.
   - The generator writes `"strategies": ["STRADDLE","ACCUMULATE"]` **only**
     with `--accumulation`, so the authorization is visible in the package the
     owner approves. Without the flag the envelope is exactly `["STRADDLE"]`.
2. **Runs only on top of a usable core result.** It never runs:
   - on a core `why` starting `PARAMS_UNREADABLE`, `BOOK_`, `TIME_UNREADABLE`,
     `WINDOW_OVER`, `INVENTORY_UNREADABLE`, `RESTING_UNREADABLE`,
     `FILL_MODEL_UNMEASURED`, `VENUE_CONSTRAINTS_`, `P_UP_UNREADABLE`,
     `CONTROLLER_`, `VENUE_`, `HALT`, `TAKER_ORDER_SUPPRESSED` or `ORDER_OUT_OF_RANGE`;
   - on a cancel-all hold;
   - when t < 0;
   - when t >= `no_new_entry_after_s`.
   Book age is bounded by `min(5, stale_book_s)`. The test fixture's straddle
   params are now readable, and a test asserts this.
3. **Withdrawal by exact id.** Our own `ACCUMULATE_EXTEND` orders are
   cancelled by exact id:
   - whenever the arm is not ON: the switch is off, the window is BASELINE, or
     the hook is not wired (done by the executor);
   - when `_accumulate` raises;
   - when the core is blocked.
   A lane that never accumulated is untouched: this runs only if its ledger
   holds such an order.
4. **Final 45 s.** Any resting accumulation order is withdrawn.
5. **Slot yield.**
   - If the core wants a PLACE (completion included) that `max_live_orders`
     would refuse, our accumulation order is cancelled first and this step's
     accumulation PLACE is dropped.
   - Only one accumulation order rests at a time, so never on both sides.
6. **Lows.**
   - When `L5_BTC5M_WINWIN_DECIDE=ON`, Win-Win narrowing is applied to the
     accumulation PLACE (drop, shrink or lower only), with the core's queued
     PLACEs counted as outstanding.
   - The evidence arm is per executor (`self._accum_arm`).
   - The arm hook is injected (`accum_arm_fn`, wired only by the runner), so
     the executor still never imports the probe module.
   - One canonical hash, `campaign_document_sha256` (sorted keys, no
     whitespace), is used in both the generator and the arm. The arm is
     BASELINE unless `L5_BTC5M_ACCUMULATION_DOC_SHA256` is set and equal
     (`EXPECTED_HASH_NOT_SET` / `DOCUMENT_HASH_MISMATCH`).

## 3. What the accumulation arm does

It runs only in ACCUMULATION windows, after the baseline decision. The core
orders are never altered. It may add **one post-only BUY on a side already
held** (EXTEND), and it may cancel **its own** resting `ACCUMULATE_EXTEND`
order by exact id.

- **Marginal EV.** For each candidate add,
  `EV/ct = q_fill - price - maker_fee(0)`, where
  `q_fill = q - 0.04*(1+4q(1-q))/2`. Here q is `p_up` (or `1 - p_up`), and the
  subtraction is a conditional-on-fill adverse-selection haircut. An add needs
  `EV >= 0.01`. A negative EV means no action.
- **Risk.** It computes the worst case and exposure over inventory plus every
  resting order (cancel-pending included) plus every PLACE queued this step.
  The binding limits are the existing side cap, unmatched cap, window loss
  cap, `max_exposure_usd` and the step's loss room. If any of the side,
  unmatched or window-loss caps is unset, it refuses.
- **Sizing and behaviour.** Size is the clip scaled by edge (full at 0.05) and
  by time left. It halves until every cap fits. Asymmetric inventory is
  allowed and nothing is paired. A flat window stays with the baseline
  opening. It replenishes after a fill, and it requotes when the bid moves or
  its own order's EV falls below the minimum. No add is made with less than
  45 s left, or at a price outside 0.05..0.95.
- **Stop conditions.** If `p_up` is older than 5 s or unreadable, the book is
  older than 5 s or unreadable, or the loss room is 0 or less: no add, and its
  own resting order is cancelled.
- **Taker.** The taker alternative's EV (with `taker_fee_coef`) is logged with
  `executable: false`. It is never an order.
- **Execution.** The executor then applies every existing submit gate,
  unchanged.

## 4. Test results

New file: **65 passed** (33 original + 32 for the review fixes and logging). It covers:

- repeat same-side fills;
- asymmetric inventory and no forced pairing;
- replenishment and requote;
- boundary prices;
- stale `p_up` and book (stop and cancel its own order);
- negative marginal EV giving no action;
- caps, and unset caps refusing;
- pending and queued orders counted as exposure;
- loss stop;
- restart (the arm and the resting accumulation order survive);
- taker logged and never executable;
- fail closed on error;
- the strict 24-window alternation starting with baseline, and fail-closed to
  BASELINE;
- exact schedule spelling;
- generator validation `ok` for 24 alternating windows with a maker-only
  envelope;
- submit evidence under the ACCUMULATION arm for every outcome (ACCEPTED,
  VENUE_REJECTED, EXCEPTION, TIMEOUT, GUARD_REFUSED), and no arm key when off.

**Default-off bit-identity against 2c252665:**

- Decision grid: 2592 `decide()` calls covering 3 configurations (default,
  straddle, probe) × 4 inventories × 3 resting sets × 4 books × 3 `p_up`
  values × 3 times × 2 ages. The canonical-JSON sha256 was computed in a
  2c252665 worktree as `23f24aa5…6d95d49` (recomputed after the fixture params were made readable). HEAD gives the same digest
  - with the switch off, and
  - with an explicit BASELINE arm.
- Executor scenario: real decisions, a fill and 3 further steps, covering
  report, venue intents and ledger rows. Its sha256 was computed at 2c252665
  as `9c5d0043…165455`, and HEAD gives the same digest.
- In the ACCUMULATION arm, the core orders are identical to baseline on every
  grid case. Only `ACCUMULATE_EXTEND` orders, which are post-only, and its own
  cancels are added.

Full suite (`pytest -q -rfE -p no:cacheprovider`, 4 file shards per tree):
- baseline 2c252665: 25467 passed, 26 failed, 14 errors, 34 skipped, 1 xfailed
- this branch (73dc98c5): 25532 passed, 26 failed, 14 errors, 34 skipped, 1 xfailed
- FAILED+ERROR id sets (40 each) are **identical**: no new, none gone. The 14
  errors are the known `test_pmus_status_live_handoff.py` ones; the 26
  failures are the baseline's pre-existing ones.

## 5. Variables, by NAME only (owner sets; never printed here)

They are generated by
`python3 scripts/l5_btc5m_arming_package.py --accumulation --t0 <T0> --issued <ISSUED> --campaign-id btc5m-accum-<YYYYMMDD>-<HHMM>z --deployment '${{L5_DEPLOYMENT_ID}}'`.
The output must show `validation.ok == true` and `windows == 24`.

- Generated (campaign-specific): `L5_PERSISTENT_ENVELOPE` (taker_allowed false),
  `L5_CAMPAIGN_APPROVAL_BTC5M`, `L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN` (carries
  `accumulation`), `L5_BTC5M_CAMPAIGN_LOSS_HALT`, `L5_BTC5M_NOT_AFTER`,
  `L5_LIVE_AUTH_NOT_AFTER`.
- New switch: `L5_BTC5M_ACCUMULATION` = `ALTERNATE`.
- New pin: `L5_BTC5M_ACCUMULATION_DOC_SHA256`. It is generated, and must equal
  the package's `campaign_document_sha256`.
- `L5_PERSISTENT_ENVELOPE` is generated with
  `"strategies": ["STRADDLE","ACCUMULATE"]`. The owner approves this
  explicitly.
- Fixed, as `analysis/l5/btc5m/exp40/fixed_vars.json` (e0f8d6b1):
  `L5_BTC5M_CAMPAIGN`, `L5_BTC5M_WINWIN_DECIDE`, `L5_BTC5M_TAKER_SLIPPAGE_TICKS`,
  `L5_BTC5M_TAKER_COMPLETION_MAX_USD`, `L5_BTC5M_TAKER_MIN_MARGIN`,
  `L5_BTC5M_RECOVERY_TAKER`, `PMUS_Q1_LIVE`, `PMUS_Q1_ARM` (reference to
  `PMUS_Q1_SESSION_ID`), `L5_BTC5M_LIVE`, `L5_SUBMIT_PAUSE`, `L5_SHADOW_ONLY`.
- **Maker-only, must hold:**
  - `L5_BTC5M_TAKER_COMPLETION` must be unset or not `YES`.
  - `L5_BTC5M_RECOVERY_TAKER` must be `0`.
  - The envelope must have `taker_allowed` false.
  Any one of these alone already blocks the completion cross
  (`completion_taker_granted` needs all three).
- Recommended: `L5_BTC5M_SUBMIT_EVIDENCE_LOG` (logging only).
- Limits: unchanged. The generator fixes window loss 0.20, campaign/exposure/
  daily loss 0.60. The existing side, unmatched and clip variables stay as
  deployed. No capital, loss or ceiling variable changes.

## 6. Preflight checklist (every item PASS, or do not arm)

1. **Approval.** An owner message names this release SHA, "accumulation
   campaign" and T0.
2. **Deployed SHA.**
   - The lane's active deployment is the release SHA, with no pending deploy.
     Check this from read-only deployment status.
   - The boot log shows `L5_BTC5M_EFFECTIVE_CONFIG`, MONITOR or disarmed, and
     `can_submit false`.
3. **Disarmed state.** Before arming, `L5_BTC5M_LIVE` is not `ARMED_BY_OWNER`,
   or `L5_SUBMIT_PAUSE=1`. No campaign variables from an earlier campaign are
   still set.
4. **No open orders, no residual.**
   - There are no open orders on the account.
   - The previous campaign's `close.clean` is true.
   - Reconciliation `agrees`.
   - There is no `submit_uncertain`.
5. **Fresh account and loss allowance.**
   - The UTC-day `max_daily_loss_usd` 0.60 counts any earlier campaign that day.
   - Account equity covers the campaign's 0.60 envelope. Equity room was about
     $0.38 on 2026-12-08: if it is still below 0.60, equity binds first, and
     the owner must accept that or fund the account. No limit is raised here.
6. **Watchdog.** `L5_HALT_URL` is set and readable, the halt latch is clear,
   and the halt endpoint has been tested read-only.
7. **Recorder.** Run
   `python3 analysis/l5/btc5m/exp40/analyze.py --recorder <dump> --check-recorder <first two slugs>`.
   It must PASS before arming, and again at T0 + 1 min.
8. **VA.**
   - `L5_VENUE_AUTHORITATIVE` stays as deployed.
   - The VA reader is healthy.
   - The $85 authorized ceiling is unchanged.
   - Venue balance and positions agree with the ledger.
9. **Generator.**
   - `validation.ok == true` and `windows == 24`.
   - The envelope has `taker_allowed` false.
   - The merged JSON holds the 7 generated keys (the 6 above plus
     `L5_BTC5M_ACCUMULATION_DOC_SHA256`), plus the 11 fixed keys, plus
     `L5_BTC5M_ACCUMULATION`.
   - The envelope's `strategies` is exactly `["STRADDLE","ACCUMULATE"]`.
   - The fixed values are unchanged.
   - Record `campaign_document_sha256`.
10. **Lead time.** Issued <= T0 - 25 min, and `NOT_AFTER` = T0 + 120 min.
11. **Attestation after arming.**
    - The first STEP lines show `accumulation_arm.document_sha256` equal to
      the recorded `campaign_document_sha256`.
    - Window 1 shows `arm: BASELINE` and window 2 shows `ACCUMULATION`.
    - The approval gate's `document_sha256` equals the sha256 of the generated
      `L5_CAMPAIGN_APPROVAL_BTC5M`.
    - If any of these differs: disarm.

## 7. Example UTC schedule (owner chooses the real T0)

The example is T0 = 2026-12-10 15:05Z.

- Issue and set the variables no later than **14:40Z** (T0 - 25 min).
- `NOT_AFTER` = 17:05Z.

Rules:

- **Never start late.** If the variables are not set and verified by
  T0 - 25 min, do not arm. Pick a new T0 and regenerate.
- **Never override a halt.** Any halt, loss halt, watchdog alarm, failed
  reconciliation or recorder FAIL ends the campaign. Nothing is resumed,
  extended or re-armed in the same campaign.

| # | start | end | market | arm |
|---|---|---|---|---|
| 1 | 15:05Z | 15:10Z | `cpc-btc-updown-5m-2026-12-10-1505z` | BASELINE |
| 2 | 15:10Z | 15:15Z | `cpc-btc-updown-5m-2026-12-10-1510z` | ACCUMULATION |
| 3 | 15:15Z | 15:20Z | `cpc-btc-updown-5m-2026-12-10-1515z` | BASELINE |
| 4 | 15:20Z | 15:25Z | `cpc-btc-updown-5m-2026-12-10-1520z` | ACCUMULATION |
| 5 | 15:25Z | 15:30Z | `cpc-btc-updown-5m-2026-12-10-1525z` | BASELINE |
| 6 | 15:30Z | 15:35Z | `cpc-btc-updown-5m-2026-12-10-1530z` | ACCUMULATION |
| 7 | 15:35Z | 15:40Z | `cpc-btc-updown-5m-2026-12-10-1535z` | BASELINE |
| 8 | 15:40Z | 15:45Z | `cpc-btc-updown-5m-2026-12-10-1540z` | ACCUMULATION |
| 9 | 15:45Z | 15:50Z | `cpc-btc-updown-5m-2026-12-10-1545z` | BASELINE |
| 10 | 15:50Z | 15:55Z | `cpc-btc-updown-5m-2026-12-10-1550z` | ACCUMULATION |
| 11 | 15:55Z | 16:00Z | `cpc-btc-updown-5m-2026-12-10-1555z` | BASELINE |
| 12 | 16:00Z | 16:05Z | `cpc-btc-updown-5m-2026-12-10-1600z` | ACCUMULATION |
| 13 | 16:05Z | 16:10Z | `cpc-btc-updown-5m-2026-12-10-1605z` | BASELINE |
| 14 | 16:10Z | 16:15Z | `cpc-btc-updown-5m-2026-12-10-1610z` | ACCUMULATION |
| 15 | 16:15Z | 16:20Z | `cpc-btc-updown-5m-2026-12-10-1615z` | BASELINE |
| 16 | 16:20Z | 16:25Z | `cpc-btc-updown-5m-2026-12-10-1620z` | ACCUMULATION |
| 17 | 16:25Z | 16:30Z | `cpc-btc-updown-5m-2026-12-10-1625z` | BASELINE |
| 18 | 16:30Z | 16:35Z | `cpc-btc-updown-5m-2026-12-10-1630z` | ACCUMULATION |
| 19 | 16:35Z | 16:40Z | `cpc-btc-updown-5m-2026-12-10-1635z` | BASELINE |
| 20 | 16:40Z | 16:45Z | `cpc-btc-updown-5m-2026-12-10-1640z` | ACCUMULATION |
| 21 | 16:45Z | 16:50Z | `cpc-btc-updown-5m-2026-12-10-1645z` | BASELINE |
| 22 | 16:50Z | 16:55Z | `cpc-btc-updown-5m-2026-12-10-1650z` | ACCUMULATION |
| 23 | 16:55Z | 17:00Z | `cpc-btc-updown-5m-2026-12-10-1655z` | BASELINE |
| 24 | 17:00Z | 17:05Z | `cpc-btc-updown-5m-2026-12-10-1700z` | ACCUMULATION |

## 8. Fail-closed authorization path

The path runs in this order:

1. **Owner approval.** The owner approves this SHA in their own words.
2. **Deploy.** The owner deploys it disarmed.
3. **Preflight.** Run section 6.
4. **Generate.** The owner generates the package offline.
5. **Set variables.** The owner sets them at or before T0 - 25 min.
   - `enter_armed` refuses a campaign whose first window has started.
   - The approval gate checks `window_starts`, `max_windows` 24 and expiry.
   - The probe campaign document must be valid for the market now, with the
     loss halt present and no looser than the document.
6. **Per window:**
   - **Arm selection.** The arm comes from the document's index. Each of the
     following gives BASELINE: unreadable document, missing `accumulation`
     field, probe verdict not ok, market not listed, or any error.
   - **Accumulation step.** The accumulation step refuses if any of these
     holds:
     - caps are unset;
     - an input is stale;
     - the loss room is 0 or less;
     - EV is negative;
     - the add would breach a cap or the floor.
   - **Submit.** `_place` then applies MAX_LIVE_ORDERS, reservation, arming,
     ceiling and halt checks.
7. **Stop.** `L5_BTC5M_CAMPAIGN_LOSS_HALT` or campaign loss 0.60 stops the
   campaign automatically. `NOT_AFTER` ends it. There is no auto-relaunch.

Manual stop:

1. Set `L5_SUBMIT_PAUSE=1`, or set `L5_BTC5M_LIVE` to anything else.
2. Cancel the exact owned ids and verify they are terminal.
3. Run the audit: SESSION_REPORT reconcile `agrees`, `close.clean`, and
   `analyze.py`.

Rollback: unset `L5_BTC5M_ACCUMULATION`. Every window is then BASELINE,
and the lane behaves bit-identically to 2c252665. Alternatively, redeploy
`7c53618e`.

## 9. Blockers and open points

1. **Resident arming is NOT required for this release.**
   - The combined release `dcac069b` (`dev/l5-btc5m-rc-combined`) is a separate
     branch, and it is not an ancestor of this one. This tree has no
     `src/l5_btc5m_resident_arming.py` and no `src/l5_runtime_attest.py`.
   - Its empty `RESIDENT_PUBKEYS` (fail closed, `NO_TRUSTED_KEY`) therefore
     neither applies nor blocks.
   - The existing **7c53618e env-var arming path** applies: the generator,
     variables set by the owner, `PMODE.enter_armed`, the approval gate, the
     probe campaign document and the loss halt.
   - Attestation here uses the existing pattern:
     - the generator's `campaign_document_sha256`;
     - the per-STEP `accumulation_arm.document_sha256`;
     - the approval gate's `document_sha256`.
   - It does not use `L5_RUNTIME_ATTEST`.
   - Merging the RC's resident arming or runtime attestation into this release
     would be a separate change needing its own approval. It would also need
     the key-registration commit before resident arming could ever arm.
2. **Deployment evidence.**
   - The PMUS production project and service IDs, and the lane's current
     active deployment SHA, have not been established in this session. This
     work was offline only, with no Railway access used.
   - The owner, or a session with read-only deployment access, must supply
     them before preflight step 2.
3. **Loss allowance.** Equity room was about $0.38 on 2026-12-08, against the
   0.60 envelope. A fresh account and loss check is required (step 5).
4. **Economics are unproven.**
   - `p_up` calibration and the 0.04 haircut are assumptions, not measured.
   - With the unchanged unmatched cap ($0.10) and window loss cap ($0.20),
     the arm can usually add only about one or two small extends a window.
   - The campaign measures execution and settled P&L by arm. It is not
     evidence of profitability until settled.
5. **Shared order slots.** `max_live_orders` is 2, so an accumulation order
   competes with straddle legs for the two live slots. This is by design,
   since the limits are unchanged.
