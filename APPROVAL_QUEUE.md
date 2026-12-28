# Owner approval queue (consolidated) — updated 2026-12-16 17:05Z

## 16:50Z 28 Dec — BTC5m independent accumulation `9bd68df20` signed (commission-evidence fix); regression running; awaiting owner approval

- `a7d7e880d` was deployed disarmed at 13:10Z by owner approval; the 14:30/14:45/15:00Z windows were held by the owner and lapsed unarmed. No orders.
- Finding: a stale commission value let new risk through when the terminal read omitted the commission, and an earlier window's unevidenced fill held nothing later.
- Signed `9bd68df20b2420985019bce752f22892f96d65b6` (parent `a7d7e880d`, GitHub verified): same-window and later-window commission-evidence holds, covers preserved, settings fingerprint logged at boot. No strategy, sizing, timing or limit change.
- Review: one blocker and one major found, repaired, confirmed closed. Admission 53/53 independent lines PASS. Full regression in progress.
- Production: lane disarmed, envelope expired, halt clear, 0 open orders.
- Needed from owner: approval to deploy `9bd68df20` disarmed for 19:00/19:15/19:30Z (expiry 19:35Z) and to set the watchdog BTC5m hard expiry and redeploy the watchdog; then fresh preflight with fingerprint comparison and a separate arming approval.

## 21:10Z 27 Dec — BTC5m independent accumulation `94437d0a0` signed; regression clean; awaiting owner inputs

- Signed `94437d0a075118211f44ce1d8fe3e7eb3fcd756b` (parent `43cb5b25c`): arming requires full pin; limits pinned by figure; waiver table audited; 37 strategy scenarios.
- Full regression: failing set identical; 91 new ids pass; parity 167/167; every unpinned/loosened arming attempt refused.
- Production unchanged: lane disarmed, halt clear, 0 open orders.
- Needed from owner: order cap (4), retention on thin locks, fee reserve; three window starts + hard expiry; disarmed deployment approval for the exact commit; then preflight and arming approval.

## 19:25Z 27 Dec — BTC5m independent accumulation `43cb5b25c` signed; regression clean; awaiting owner decisions

- Owner direction 16:5xZ: independent accumulation is primary; opening-pair line parked (`663114052` preserved).
- Signed `43cb5b25c777dbaa39c9b774630a1fb091f967dd` on `dev/l5-btc5m-independent-accum-1798391049` (patch verbatim `8dba63362`, safety fixes `ca70aa6f4`, hardening + strategy admission).
- Full regression: failing set identical to `663114052`; 269 new tests pass; parity 167/167; mode-absent parity byte-identical.
- Strategy admission 31/31 (simulated). Legacy 43-line set 18/25, waived by listed reason only; waiver table not independently audited.
- Production unchanged: lane disarmed, halt clear, 0 open orders.
- Owner decisions: order cap (4), retention on thin locks, assumed fee reserve, closing the bare-set arming hole; then window times + hard expiry, disarmed deployment approval, preflight, arming approval.

## 15:00Z 27 Dec — BTC5m successor `663114052` signed; regression clean; awaiting owner inputs

- Signed commit `663114052980e805937861e7ce65ad97f9f8a297` (parent `618961c01`), branch `dev/l5-btc5m-recovery-rc-1798307643`. Book-integrity tightenings, first-check closure, pre-send abort counting, honest simulated IOC model. Re-entry off.
- Full regression: failing set identical to parent; 81 new ids pass; archive parity 167/167; cycle-off parity byte-identical.
- Admission default package 2/6 on both venue models (tests unchanged, red). Earlier 6/6 at re-entry 2 was a simulator artifact.
- Simulated IOC fills 5/3/1/0 of 5 at 0/1/2/3 s arrival latency; filled recovery −0.015 to −0.03 per window.
- Production unchanged: lane disarmed, halt clear, 0 open orders.
- Needed from owner for a three-window test: taker permission for the exact commit; three window starts + hard expiry; disarmed deployment approval; decision on one tick of IOC slippage (not applied); then fresh preflight and arming approval.

## Update (2026-12-27 07:45Z) — opt-in re-entry rule signed; regression clean; owner inputs needed for a live test

- **Signed commit:** `618961c01a09cd5c821a321efebd73be566a08a9` (tree `7cfb011a…`, parent `2fe9d1f9b`), branch `dev/l5-btc5m-recovery-rc-1798307643`, GitHub-verified. Adds `WINWIN_SURPLUS_REENTRY_V1` behind `L5_BTC5M_CYCLE_WINWIN_REENTRY` (off by default). Not deployed.
- **Full regression (two runs):** no new failures vs parent; one known load intermittent in run 1 only; archive parity 167/167; default-off admission byte-identical to parent.
- **Admission, unchanged grader:** new package 6/6 at setting 2, 5/6 at 1; old package 2/6 (its two tests unchanged, red).
- **Economics (simulated):** about +$0.001 per paired window; stranded outcomes unchanged (−0.48 / −0.265 / −0.075 over three adverse windows). A mechanism fix, not evidence of profit.
- **Loss accounting with unstated fees:** tested; losses count in full against campaign, consecutive-loss and daily limits (inherited code). Residual: unstated maker fee booked at zero.
- **Owner inputs needed for a live three-window test:** exact commit and setting (off recommended, or 2); taker permission in own words; window times and hard expiry; disarmed deployment approval. None given.
- **Not received:** the paced-cover and maker-wire patches.
- **Production 06:45Z:** lane disarmed, watchdog halt clear, open orders 0.

## Update (2026-12-27 00:20Z) — recovery successor signed; regression as expected; admission 2/6 by design of the four-send rule

- **Signed successor:** `2fe9d1f9bc123d52fe8fdc14bff730076d66cd06` (tree `d0626971…`, parent `5c61cc2ff`), branch `dev/l5-btc5m-recovery-rc-1798307643`, GitHub-verified. Supersedes `5c61cc2ff`. Not deployed.
- **Full regression (two runs):** baseline 43 ids plus exactly the two admission tests left red by owner direction; one known intermittent (opening-order arrival race, pre-existing) in run 1 only; archive parity 167/167.
- **Admission:** 2/6 under the chronological four-send rule (opening and recovery submission pass; accumulation grades cannot fit). No new-risk send after the fourth; sends 4–5 per scenario, bound 10.
- **Offline three-window rehearsal (adverse script, simulated):** campaign −0.48 (IOC unfilled), −0.265 (half filled), −0.075 (fully filled); stop never exceeded; third window refused when room is below worst case; retirement refused without own ownership record.
- **Owner decisions open:** how to resolve the accumulation limit under four sends; taker permission for an exact SHA; window times; disarmed deployment. None given.
- **Production 23:45Z:** lane disarmed, watchdog halt clear, open orders 0.

## Update (2026-12-26 21:45Z) — recovery candidate signed, regression clean; owner inputs needed for the package

- **Signed candidate:** `5c61cc2fff3092da417b8bacce43bcd109d5a58d` (tree `55f24202…`, parent `d85bcbca4`), branch `dev/l5-btc5m-recovery-rc-1798307643`, GitHub-verified. Supersedes the unsigned 04:45Z position-cycle tree. Not deployed.
- **Full regression:** 33,688 passed / 29 failed / 14 errors; failing set is exactly the 43-id baseline; no new failures; archive parity 167/167. Admission at 4 new-risk orders per window: 6/6 for both recovery variants.
- **Simulated shape (not evidence of profit):** about +0.01 when a window pairs; −0.24 to −0.34 when it stays one-sided; the recovery order is sent but does not fill in the admission scenarios.
- **Owner inputs needed:** (1) three window start times and hard expiry; (2) explicit approval of the capped taker recovery for this exact commit, or maker-only; (3) separate approval for a disarmed deployment of this commit on the BTC5m lane, then fresh preflight.
- **Open:** the 30-second recovery variant is still accepted by the profile (package will use the immediate variant only); retirement helper blanks by value equality; "4 orders" means 4 new-risk orders (bound 11 sends); stopped attempts now capped at 6 per window in every mode.
- **Production 21:45Z:** lane disarmed, watchdog halt clear, open orders 0.

## Update (2026-12-26 04:45Z) — position-cycle patch verified but NOT signed; owner decision needed

- **Request:** #251 comment 8083369531, parent `d85bcbca4`, patch SHA-256 `b3ab1933…048e`, tree `2f48dfa42b5f355471647d582de3477ab3aa8f04`. Hash and tree match. Staged uncommitted on local branch `dev/l5-btc5m-position-cycle-1798256715`.
- **Tests:** new and touched files 437 passed, 1 failed (the stale-recompute safety test already failing on the parent). Full regression not run; nothing signed.
- **Why stopped:** opt-in taker (IOC) recovery up to pair 1.15 / 0.04 loss, above the 0.98 ceiling; 210 s add cutoff moved to 260 s and 295 s to 270 s; taker allowance reused for maker adds; three changes not behind the switch; package closeout blanks a shared approval variable name. Detail on #251.
- **Owner decision:** (A, recommended) maker-only revision; (B) sign as is for offline verification only; (C) explicit approval of the taker recovery and moved cutoff.
- **Production 04:45Z:** lane disarmed, watchdog halt clear, open orders 0.

## Update (2026-12-25 20:00Z) — inventory-first three-window test finished; lane disarmed; cap fix needs an owner decision

- **Campaign `a23ef6de8`, 19:15/19:30/19:45Z, expired 19:50Z.** Live switches back to disarmed 19:57Z; lane MONITOR, cannot submit; watchdog halt clear, open orders 0, nothing submitted after expiry.
- **Results (venue-confirmed fills, maker fees 0; settlement NOT yet confirmed by the venue):** 19:15Z one order sent, cancelled unfilled, three attempts stopped pre-send, per-window cap then closed openings. 19:30Z two DOWN fills (0.50 @ 0.35, 0.50 @ 0.08), cost 0.215, no complement, payoff −0.215 if UP / +0.785 if DOWN; market was pricing UP near certain. 19:45Z UP 0.50 @ 0.37, DOWN 0.50 @ 0.61, DOWN 0.01 @ 0.36, cost 0.4936, payoff +0.0064 if UP / +0.0164 if DOWN (pair cost 0.98).
- **Expected campaign result if 19:30Z settles UP: about −0.20.** Not a settled figure.
- **Cap fix `d85bcbca40567dc70141475f65b8475c7e036b89` (signed, NOT deployed):** pre-send aborts no longer count against the per-window cap. Full regression NOT clean: one existing safety test (`test_the_window_order_cap_refuses_the_recompute`) pins the old behaviour and fails. Owner decision needed: retire that expectation, or bound aborts separately.
- **Finding to weigh before another live test:** in 19:30Z the mode re-opened the losing side at 0.08 after the first leg; the cap was what stopped further same-side buys.

## Update (2026-12-25 18:45Z) — inventory-first three-window test ARMED for 19:15/19:30/19:45Z, expiry 19:50Z

- **Owner approval (chat, ~18:34Z):** arming on `a23ef6de8ab3d94923142d5d3ebca8eef01c68cb`, those three windows only, maker-only, existing limits, no late start, no rearm, no extra windows.
- **Sequence:** lane latch reset to MONITOR at 18:00Z (owner-authorized, separate from staging); 19:15Z package staged disarmed 18:19Z; account-risk refusal `OWN_LEDGER_MISSING_SETTLED_MARKETS` found by the owner's independent check (missed by the 18:20Z read-back, which did not cover step lines); owner added their manual market to the lane's attested not-this-lane list; refusal gone from 18:30Z; live switches set and lane restarted 18:40Z.
- **Production 18:41Z (read-only):** lane armed, preflight passed, only window-time blockers; inventory-first on, no fault; watchdog halt clear, expiry 19:50Z, open orders 0, registries OK. Reset variables neutral on lane and watchdog.
- **Caution:** the lane service source still pins an old commit; a settings change without skip-deploy builds it (happened once at 18:25Z, removed before running).
- **Next:** results after 19:50Z, labelled by evidence; live switches back to disarmed. No approval item open.

## Update (2026-12-25 17:35Z) — inventory-first three-window test approved but NOT RUN; lane stopped; no order sent

- **Candidate:** `a23ef6de8ab3d94923142d5d3ebca8eef01c68cb` (signed, verified). Full regression clean against the 43-id baseline (32,897 / 29 / 14; archive parity 167/167). Admission 6 replaced + 43 mode scenarios PASS, also on a production-matching set.
- **Owner approval (chat):** three windows 17:15/17:30/17:45Z, expiry 17:50Z, existing limits, conditional on production read-back, built image and fresh preflight; later, emptying ten standing lane settings the mode refuses.
- **Outcome:** release deployed disarmed and configured; read-back clean after the ten were emptied; pre-arm snapshot check passed. Not run because the lane was restarted with a valid configuration before the shared halt was cleared (it latched itself STOPPED at 16:41Z, no orders), and the operator session then stalled past 17:15Z. Shared halt reset completed late (17:27Z). Detail on #251.
- **Production 17:30Z:** lane on `a23ef6de8`, STOPPED, latched, cannot submit; shared halt clear; watchdog open orders 0, BTC5m expiry 17:50Z.
- **Approval items for another attempt:** (1) reset of the lane's own latch; (2) new slot and regenerated package on `a23ef6de8`; sequence must clear the halt before the lane restarts. (3) Seven of the ten emptied settings are not recoverable from logs; the control package needs their values from the dashboard history to be restored exactly.

## Update (2026-12-25 12:45Z) — owner resolved the four items; account snapshot RESERVED; admission rebuilt, independent review running

- **Owner resolutions (chat, ~12:00Z; recommendations, not production authorization):** replace inapplicable admission scenarios without waiving safety; accept removal of obsolete settings after verifying shared safety; dynamic sizing ON, retention 0.5; send cap 4 with capacity for risk-reducing orders; verify the accounting bound before adding the manual market to the allowlist.
- **Done (owner approved in chat):** account service accepted-bound allowlist set to the four earlier markets plus the settled manual market; redeployed on the same commit `2ba6a87f9` (12:18Z); submission disabled before and after; snapshot `RESERVED` at 12:37Z, no reasons, headroom figures unchanged.
- **Inventory-first (uncommitted on `d77be0f0f`):** all six standard admission scenarios replaced by gating mode scenarios; 26 pass at cap 4, dynamic sizing ON, retention 0.5. Open items under independent review before signing: complements have no count limit; the mode now accepts three opening switches it previously refused; place-level profit guards are refused; 0.01-share orders possible. Then: signed commit, full regression, pinned package, fresh preflight, approval request.
- **Production 12:45Z (read-only):** lane disarmed, cannot submit; watchdog no open orders, halt latched.
- **Daily sports report 12:42Z:** paused and locked since 2026-12-08, no activity; credited rewards +10.97 since 2026-11-17 against a book-settled change of −41.17 (book figure, not venue-realized).
- **Not yet requested:** any BTC5m release, halt clear or arming.

## Update (2026-12-25 08:45Z) — inventory-first package rehearsed offline; waiting on four owner decisions

- **Rehearsal on `d77be0f0f`** (placeholder id and times, nothing staged): package generates and validates; frozen limits equal the last approved; official admission passes (twelve mode scenarios; standard a, b, d, e, f reported, not gating); readiness ready in-window with a skipped window and post-expiry refused. Lane change: 1 key set, 12 changed, 56 removed.
- **Owner decisions open:** (1) accept not-gating standard admission scenarios under this selector; (2) the lane configuration change, including dynamic sizing OFF to ON, the unread 0.50 imbalance value and retention 0.5 in place of the lane's 0.60; (3) per-window send cap (recommendation 4; admission identical with it); (4) account snapshot `UNRECONCILED` on `LEDGER_UNRESOLVED_COST_BASIS`, clears through `L5_ACCEPT_BOUND_MARKETS`.
- **Production 08:45Z (read-only):** lane disarmed, cannot submit; watchdog no open orders, halt latched. No comment from the owner on #251 since 04:20Z.
- **Not yet requested:** any BTC5m release, halt clear or arming.

## Update (2026-12-25 05:45Z) — inventory-first candidate signed and regression-clean; four owner decisions before an approval request

- **Candidate:** `d77be0f0f434d1edbdd950848890216b9b01a6a4` on `dev/l5-btc5m-inventory-first-int-1798172575` (fee fix `780313691` + owner patch `273d77d44` + review fixes, promotion to an exact-value selector, mode admission set, maker-only package option). GitHub verified. Full regression: 32,753 passed / 29 failed / 14 errors, same 43-id baseline set, 183 new ids pass, archive parity 167/167. NOT deployed.
- **Promotion, stated plainly:** this commit changes what can be armed; tests that asserted the selector is refused as research-only were replaced by tests of its own conflict check. Bounded probe candidate, not an established accumulation rule.
- **Owner decisions open:** (1) admission: under this selector standard scenarios a, b, d, e, f are reported but do not gate; the twelve mode scenarios pass; (2) lane configuration: 55 settings active in the last approved lane set are refused by the mode and would be unset for the test; (3) per-window send cap (unset in the last approved package; recommendation 4); (4) account snapshot still `UNRECONCILED` on `LEDGER_UNRESOLVED_COST_BASIS`, clears through `L5_ACCEPT_BOUND_MARKETS` (owner action).
- **Production 05:45Z (read-only):** lane disarmed (`ENVELOPE_EXPIRED`, cannot submit); watchdog no open orders, halt latched; account service on `2ba6a87f9`, submission disabled.
- **Not yet requested:** any BTC5m release, halt clear or arming.

## Update (2026-12-25 04:45Z) — account service deployed on the approved SHA; inventory-first under review fixes; two owner decisions open

- **Deployed (owner-approved in chat, exact SHA):** account service `l5-pmus-live` on `2ba6a87f9ca8e3fd4666ca9dea5cd64a466534aa`, 04:21:42Z, source pin only, no setting change; submission disabled before and after (verified read-only). No BTC5m production change: lane disarmed, halt latched, no open orders.
- **Account blocker now:** snapshot `UNRECONCILED`, single reason `LEDGER_UNRESOLVED_COST_BASIS` (manual sports market retired at settlement at the upper-bound cost, booked result zero). Clears through the existing owner mechanism `L5_ACCEPT_BOUND_MARKETS` or cost attestation, not by time. **Owner decision 1:** add the market there (owner action, or supply the full list for an approved set).
- **Inventory-first (owner direction, #251 8055126508 / 8055720702):** patch applied unchanged and signed as `273d77d443f5cc0500d971b353891ac381629d4e`; integration with the fee fix signed as `b345540def236d9d781d34b4b940b268356d4cd3`. Regression on `273d77d44` NOT clean: 3 new failures (two image-packaging checks, one ordering pin). Independent review: two blockers (stale book not failed closed; complement has no price ceiling) plus churn, fee-in-sizing, pre-send re-read and inert-control findings. Fixes, promotion out of the research-only list, mode-specific admission scenarios and a maker-only package option are in build, offline. **Owner decision 2:** whether a late complement may lock a loss above pair cost 1.00 (recommendation: no for the first test).
- **Signed and regression-clean, unchanged:** BTC5m fee fix `7803136910d4fa05f1ca21df953f2e8bb27e4c06` (control package candidate; admission 6 of 6; recovery fill unproven).
- **Not yet requested:** any BTC5m release, halt clear or arming.

## Update (2026-12-25 03:45Z) — no change; account-service deploy request still awaiting the owner

- Read-only check at 03:45Z: lane disarmed (`ENVELOPE_EXPIRED`), halt latched, watchdog sees no open orders, no new account snapshot line and no settlement line since 02:45Z (snapshot last printed `UNRECONCILED`, `POSITION_MISMATCH:1`). No new owner comment on #251.
- Open items unchanged from the 02:45Z update below. Nothing deployed, staged, reset or armed.

## Update (2026-12-25 02:45Z) — both lines signed and regression-clean; one approval requested, awaiting the owner

- **Nothing deployed, staged, reset or armed.** Read-only check at 02:45Z: lane disarmed (`ENVELOPE_EXPIRED`), halt latched (`BTC5M_CAMPAIGN_HARD_EXPIRY`), watchdog sees no open orders, account snapshot still `UNRECONCILED` (`POSITION_MISMATCH:1`), no settlement line for the manual market.
- **BTC5m, signed:** `7803136910d4fa05f1ca21df953f2e8bb27e4c06` (fee reconciliation with bounded read-only re-read; parent `4d4112f31`). Full regression 32,570 passed / 29 / 14 / 146 / 2 xfailed, same 43 failing ids as baseline; archive parity 167/167; official admission 6 of 6 with selector absent and payoff sizing ON; `SIMULATED_STRANDED_RECOVERY_FILL=UNPROVEN`.
- **Account service, signed:** `2ba6a87f9ca8e3fd4666ca9dea5cd64a466534aa` (foreign-order quantity read, parent fix `13e9d6a70`, plus closure of a never-traded position its owner sold, on journal evidence only). Full regression 22,812 passed / 36 / 14, same 50 failing ids as the deployed parent `bdba9630f`.
- **Requested in owner chat, not yet answered (1):** deploy the account service on exact `2ba6a87f9`, kept unable to submit, no setting change. Uncertain: whether the real journal's sale record satisfies the closure rule; a refusal changes nothing. Rolling back after a closure does not restore the row.
- **To follow (2):** BTC5m release `780313691` with the three-window package, including the halt clear. Still needed from the owner first: reserve allowlist decision for the new campaign id; read-back of payoff sizing and foreign-exposure mode on the lane. Then fresh preflight and window times.

## Update (2026-12-25 01:45Z) — account-service fix signed; a BTC5m dependency on the account service traced; fee fix still in build

- **Nothing deployed, staged, reset or armed.** Read-only check at 01:38Z: lane disarmed (`ENVELOPE_EXPIRED`), halt latched (`BTC5M_CAMPAIGN_HARD_EXPIRY`), no open orders at the venue, both drawdown rooms positive (figures in owner chat only).
- **Signed, not deployed:** `13e9d6a702a34d5b209a2423f7388f3e9c5e9840` (branch `dev/l5-account-foreign-order-qty-1798160472`, parent `bdba9630f`) — account service reads a foreign order's remaining quantity from the venue's own fields. Full regression versus parent: same 50 failing ids both sides, 80 new tests pass, no existing test file changed.
- **Dependency traced (read-only):** the published account snapshot is `UNRECONCILED` (`POSITION_MISMATCH:1`) because the account service's book still carries a manual position the venue no longer shows. The BTC5m pre-arm headroom gate and pre-trade check refuse on that status. It does not clear by time or by restart. A second narrow fix is in build on the same branch (closure only on positive journal evidence, never on venue silence alone; no tolerance, limit, baseline or allowlist change).
- **Fee reconciliation fix (on `4d4112f31`):** in build. Finding: nothing re-read a settled order's commission, so the fix adds a bounded read-only re-read triggered only by an account mismatch. Owner additions from #251 8051697206 included (upward corrections must survive a rollback; verdict recomputed from the persisted correction).
- **Package:** settings compared key by key with the last approved package; last approved effective imbalance setting (2 shares) kept per owner; assembly script ready locally. Open for the owner: reserve allowlist entry for a new campaign id; read-back of payoff sizing and foreign-exposure mode on the lane.
- **Approvals that will be requested, in order, each for an exact SHA:** (1) an account-service release carrying both account fixes, once tested and regression-clean; (2) the BTC5m release and three-window package, including the halt clear. Neither is requested yet.

## Update (2026-12-25 00:50Z) — owner direction on #251 (8050705323): fee reconciliation fix and package preparation, offline only

- **Owner direction (owner account on #251, development and offline preparation only):** baseline `4d4112f31`; fix fee reconciliation so a settled window follows the actual commission when authenticated order evidence corrects it, downward included; keep the selector unset and its admission gate unchanged; payoff sizing on; prepare the three-window package unsigned (0.50 per side, $1.00 exposure, $0.40 unmatched, $0.50 window and campaign stop, $4 daily, 15 minutes start to start, overlap absent, selector absent). No live authorization.
- **This settles the three decisions that were open:** selector gate kept; lower-commission case to be reconciled to the actual fee; `4d4112f31` is the baseline.
- **In progress (offline):** the late-fee reconciliation build; a key-by-key comparison of the three-window package settings with the last approved package.
- **Next:** sign the fix, full regression on the exact SHA, admission with the selector absent and payoff sizing on, fresh read-only preflight and account status, then one exact-SHA approval request or the draft with remaining blockers.
- **Blockers outside the code (owner's reading at 00:01Z):** both drawdown rooms negative; shared halt asserted; one unreadable foreign order. Midnight did not change eligibility.
- **State at 00:45Z:** lane disarmed, cannot submit; watchdog halt asserted, 1 open order. Nothing changed by me.

## Update (2026-12-24 23:45Z) — `4d4112f31` regression-clean and ready to carry forward; three owner decisions open

- **`4d4112f31ca8f7a56726f6a54c5f0188b1ad20ca`** (signed, GitHub-verified, branch `dev/l5-btc5m-simple-rules-followup-1798148722`, not deployed) = combined candidate `37231a157` + open-lot bound for an order already resting and the sizing-study tests (`bc9de6f63`) + tests of what the loss limits read with payoff sizing on. **Full regression clean on each of the three SHAs**: on `4d4112f31` 32,433 passed, failing + error id set identical to the 43, no existing test changed, 26 new pass, 2 strict expected failures by design.
- **Official admission on `4d4112f31`, selector absent, last live settings:** PASS 6 of 6 with payoff sizing off and on (my runs, 23:45Z). With the selector ON it is as on `37231a157`: refused research-only; when promoted in a scratch copy `c`–`f` fail.
- **Fee-inclusive stops with payoff sizing on (the live configuration, inferred):** every figure a loss limit reads is the same as with it off, each fee once. Known difference: a commission stated lower after settlement is not read back, so the limits read 0.01 more loss (stricter only).
- **DECISIONS OPEN (owner):** (1) selector admission — keep the gate (recommended: first test with the selector absent) / waive the fast-reversal requirement for this test / change the behaviour; (2) lower-commission case — leave stricter (recommended) / read the actual fee back (code change, new SHA); (3) confirm the SHA to carry forward.
- **Still required before any live test:** drawdown rooms positive under existing limits (negative at 21:45Z; they do not reset at 00:00Z); halt cleared by the owner with the watchdog's BTC5m expiry moved in the same restart; payoff sizing left as it ran; overlap unset on the lane; manual BTC5m trading paused; exact-SHA approval with window times (15-minute spacing suggested); fresh preflight.
- **State at 23:45Z:** lane disarmed, cannot submit; watchdog halt asserted, 1 open order (owner's manual trading). No new comment on #251 since mine. Nothing changed.

## Update (2026-12-24 22:45Z) — follow-up commit signed; fee finding corrected; headroom unchanged

- **Follow-up `bc9de6f6340ef63ad02d96d4edfa05252ca64ce5`** (signed, GitHub-verified, parent `37231a157`, own branch, not deployed): a second open-lot cost check for an order already resting (closes the last known gap from review 8042368962; applies only where such an order is involved), and the 31-case sizing-study tests re-pinned. My run: 358 passed across the simple-rules, sizing, admission and fee files. **Full regression requested, result pending.**
- **Fee finding corrected (posted on #251, 8048480187):** the lane ran the last campaign with payoff sizing on (inferred from its logs; a standing setting outside the package, owner to confirm). In that configuration fees were already inside the cost of filled inventory, the fee correction counts each fee once, and lane and account service compare like with like. With the switch off they would differ by the fee. Evidence is one fee-bearing window.
- **Admission on `37231a157` re-run with payoff sizing on:** selector absent PASS 6 of 6; selector ON with the promotion in a scratch copy unchanged (`c`–`f` fail).
- **Account headroom, read-only 21:45Z:** unchanged since 18:26Z; both drawdown rooms still negative; the manual sports position still open. Daily figures reset at 00:00Z; the drawdown rooms do not.
- **DECISIONS OPEN (owner):** (1) selector admission — keep the gate (recommended: first test with the selector absent), waive the fast-reversal requirement for this test, or change the behaviour; (2) which SHA to carry forward — `37231a157`, or `bc9de6f63` once its regression is back.
- **Still required before any live test:** drawdown rooms positive under existing limits; halt cleared by the owner with the watchdog's BTC5m expiry moved in the same restart; payoff-sizing setting left as it ran; overlap unset on the lane; exact-SHA approval with window times; fresh preflight.
- **State at 22:45Z:** lane disarmed, cannot submit; watchdog halt asserted, 1 open order (owner's manual trading). No new comment on #251 since mine. Nothing changed.

## Update (2026-12-24 20:45Z) — combined candidate signed, full regression clean; one owner decision open

- **Combined candidate `37231a157b1b076092d46628b1471f204dead284`** (signed, GitHub-verified, not deployed): simple-rules overlay with the strict one-tick rule and rest timer, the four review fixes (`6f00bbb1a`), fee-inclusive loss stops (`b475d2ee4`), selector admission scenarios (`0e76f5891`), package tool with explicit window list and the small 0.50 stage (`3b85b5d5c`).
- **Full regression on that exact SHA: clean.** 32,373 passed; failing + error id set identical to the 43 on `531349182`; no existing test changed outcome; 366 new ids all pass; archive-parity 167 of 167.
- **Official admission on that SHA, last live settings, no masking:** selector absent PASS 6 of 6; selector ON refused research-only (all 14 lines); selector ON with the one-line promotion in a scratch copy: eight strategy lines pass, `a` and `b` pass, `c`–`f` fail on the fast-reversal path.
- **DECISION OPEN (owner):** (1) keep the gate — a three-window test could run this candidate with the selector absent, which is the existing controller plus the fee correction; (2) explicitly waive the fast-reversal requirement for this selector for this test (signed change, new SHA); (3) change the behaviour so a thin completion does not end accumulation (strategy change, new SHA). Recommended: (1) for the first test.
- **Window spacing (measured read-only from the 01:00–02:00Z campaign, 7 traded windows):** settlement reached the lane 32–52 s after close; the account service booked the same result 32–51 s after close; no reconciliation refusal. With overlap off the lane reads settlement only at each window boundary, so 10 minutes start to start gives one read and 15 minutes gives two. Overlap-off behaviour has not been observed live.
- **Approval draft** (unsigned, placeholders) updated for alternating windows, overlap off, manual BTC5m trading paused: `kb/liveprep/APPROVAL_DRAFT.md` (local) and sent to the owner in chat.
- **Still required before any live test, all owner actions or conditions:** drawdown rooms positive under the existing limits (no limit raised, no baseline reset); halt cleared on the watchdog with its BTC5m expiry moved in the same restart; exact-SHA approval with window times; fresh preflight. Account headroom to be re-read at that time.
- **Known follow-ups not in the candidate:** an attribution-free bound for the exact open-lot check on an already-resting order; re-pinning the sizing-study test file under the strict rule; the promotion patch's two side effects.
- **State at 20:45Z:** lane disarmed, cannot submit; watchdog halt asserted, 1 open order (owner's manual trading). No new comment on #251 since mine. Nothing changed.

## Update (2026-12-24 19:45Z) — three more signed commits; one decision open for the owner

- **Signed and GitHub-verified since 18:50Z (none deployed):**
  - `b475d2ee453f21e651fb0574d6ca7e63842448d3` fee-inclusive loss stops (parent `531349182`). **Full regression clean**: 32,106 passed, failing + error id set identical to the parent's 43, no existing test changed, 99 new tests pass, archive-parity tests 167 of 167. No switch: active in any build that contains it, stricter only.
  - `3b85b5d5c7294fdeb57e83c169eb79132744faa6` package tool: explicit window list and the small 0.50 stage, tooling only (parent `77c14639`). Not yet through full regression.
  - `0e76f5891102bb9f079012aad69fe4b2daaedeae` strategy-specific admission scenarios for the selector (parent `77c14639`). Selector not promoted. Not yet through full regression.
- **In progress:** the four findings of review #251 8042368962 on the overlay (built; one lot-matching instruction of mine reversed, awaiting hand-back). Then one combined candidate, full regression and admission on that exact SHA.
- **DECISION OPEN (asked in chat 19:26Z, unanswered):** admission with the selector ON fails even when promoted. The eight new strategy lines pass; the four official accumulation scenarios fail on the fast-reversal path, because a 0.99 completion locks 0.005 and the strict 50% retention leaves no room for a further add. Options: (1) keep the gate, so the selector is not admissible; (2) explicitly waive the fast-reversal requirement for this selector for a three-window execution test; (3) change the behaviour so a thin completion does not end accumulation (strategy change, new tests). No diff for (2) or (3) has been written.
- **Window spacing with overlap off:** the account service's restatement delay is unmeasured; by the code's own figures 20 to 25 minutes between traded windows is the defensible spacing. To be measured from logs before a spacing is proposed.
- **Live-test blockers unchanged:** shared halt latched; account drawdown rooms negative at last reading (18:42Z); selector research-only; no candidate SHA.
- **State at 19:45Z:** lane disarmed, cannot submit; watchdog halt asserted, 1 open order (owner's manual trading). Nothing changed.

## Update (2026-12-24 18:50Z) — strict one-tick rule signed; review and admission work in progress; live-test blockers

- **Signed:** `77c14639638ed30ab51ec4509ade5286d53523f1` (strict one-tick resting rule, 3 s rest timer, restored replay cases; parent `a0da3d086`; GitHub-verified). Full regression runs on the combined candidate. Status and evidence: #251 comment posted 18:50Z.
- **In progress (offline):** fee-net loss stops (branch `dev/l5-btc5m-fee-net-stops-1798132426`); four findings of independent review #251 8042368962; strategy-specific admission scenarios for the selector (existing scenarios preserved; promotion kept as a separate patch); alternating-window package validation.
- **Owner direction (chat, 18:45Z):** alternating windows with overlap disabled; manual BTC5m trading paused during a campaign; prepare the admission correction after establishing why four scenarios fail; no drawdown-limit increase and no baseline reset.
- **Live-test blockers at 18:47Z:** shared halt latched (owner-only watchdog reset, with the watchdog expiry moved in the same restart); account drawdown rooms negative; selector research-only; no candidate SHA; no official three-window 0.50 package stage.
- **Decisions the owner will be asked for, not yet asked:** promotion of the selector (exact SHA); halt reset; approval of an exact release and window times. None is pending now.
- **State at 18:47Z:** lane disarmed, cannot submit; watchdog halt asserted, 1 open order (owner's manual trading). Nothing changed.

## Update (2026-12-24 17:45Z) — overlay regression clean; fee-net loss stops approved for offline development; one-tick rule in progress

- **Overlay `a0da3d086b8b20f542afa2e30870139edef51520`: full regression clean** (32,099 passed; failing + error id set identical to the parent's 43; no existing test changed). The commit holds 88 new tests, not the 99 first reported: a campaign-window replay test (11 cases) was removed by an editing mistake and is being restored in the next commit. It does not implement the strict one-tick rule.
- **Sizing runs done (#251 8040396677):** per-window reset, restart preservation, cancel race, carried stop and cutoffs hold when run on the test venue. The 5 per side / $10 / $4 profile with stops unchanged is refused at every layer; shortfalls are tabled there.
- **Finding:** with the last package's configuration the campaign, consecutive-loss, lane daily and window stops read a settled figure that leaves out venue fees (same lines in deployed `1e5b1a19c`). Reported results are net; the stops are not.
- **Owner approval (chat, 17:10Z), development and offline testing only:** narrow correction so that all window, campaign, daily and consecutive-loss stops use fee-inclusive net P&L, fees counted once, conservative estimates for pending orders, reconciled to actual. No change to the payoff-sizing switch, strategy rules or limits. Separate signed commit, targeted tests, full regression. In progress on branch `dev/l5-btc5m-fee-net-stops-1798132426` (from `531349182`); nothing signed yet.
- **In progress:** strict one-tick rule (#251 8038927370), rest timer and timing comparison (#251 8039012826) on the overlay branch.
- **Nothing pending approval.** No package built; no deployment, arming or live authorization.
- **State at 17:45Z:** lane disarmed, cannot submit; watchdog halt asserted, 1 open order (owner's manual trading). Nothing changed.

## Update (2026-12-24 16:40Z; heading first written as 16:55Z in error) — simple-rules overlay signed; sizing request blocked by the campaign stop; timing tests started

- **Overlay signed:** `a0da3d086b8b20f542afa2e30870139edef51520` (branch `dev/l5-btc5m-simple-rules-1798120219`, parent `531349182`, GitHub-verified). Research-only, default off, one selector `L5_BTC5M_SIMPLE_RULES`. 99 new tests pass; 85 existing files touching the edited code: 2,548 passed, 2 failed (same on the parent). Official admission with the 01:00Z live settings: PASS 6 of 6. **Full regression running; not yet reported.** Details: #251 comment 8039410517.
- **Sizing request (#251 8038003289: 5 per side / $10 / $4, three windows), read-only analysis, not yet run through the controller:** cannot run with the $0.50 campaign stop unchanged. The limits table is validated as a set (window loss ≥ unmatched, campaign loss ≥ window loss, daily ≥ campaign + exposure). One leg alone of a 5-contract opening risks 2.45 to 4.00 against 0.50. Largest opening passing every unchanged loss gate: about 0.95 contracts at 0.49, 0.60 at 0.80. Per-window reset already exists (per-market bounds recomputed from the durable ledger). Three-window runs through the controller are in progress offline.
- **Decision for the owner (open):** at the larger size either the opening size or the loss stops gives way. Minimum values for 5 contracts are listed on #251 for review only; none is proposed.
- **Timing request (#251 8039012826: rest 2 / 3 / 4 / 5 s, measured from venue confirmation):** second research commit in progress (every order one tick under the bid; competitive orders kept; correction when more than one tick behind, bounded by break-even). Note: the loop steps every 5 s by its constant, so shorter timers may be indistinguishable at the current cadence; being measured from the live traces.
- **Resolved by #251 8038927370 (16:07Z, read at 16:45Z):** the bound is a strict one tick behind the actual same-side bid for every working maker order. New orders exactly at bid minus one tick or not at all; a resting order further behind is cancelled and replaced only after confirmed cancellation at an eligible price, otherwise withdrawn. No deeper bid is left resting. Being built into the second research commit; the consequence for completions (no resting bid while the market is above the lot's break-even) is being measured offline.
- **Nothing pending approval.** No package built; nothing authorized. Any future arming request must include the halt latch clear and reconciliation of the owner's manual BTC5m positions.
- **State at 16:45Z:** lane disarmed, cannot submit; watchdog halt asserted, 1 open order (owner's manual trading). Nothing changed.
- **State at 15:45Z:** lane disarmed on `1e5b1a19c`, cannot submit; watchdog halt asserted, 2 open orders (owner's manual trading, confirmed in chat). Nothing changed.

## Update (2026-12-24 13:50Z) — owner direction: freeze the current system, build a simpler rule overlay

- **Direction (#251 8034537759, 8034641536; confirmed by the owner in chat):** freeze the current BTC5m decision logic and build a simplified deterministic rule policy as a separate signed research branch, default off, behind one mutually exclusive strategy selector. If it does not work, revert to the current system.
- **Frozen, no further commits:** deployed release `1e5b1a19c741f18727abcdf6950e44ef5410c0de`; recovery + queue research tip `531349182e483a8c02ba4d8d2ad6e0d23f6cd97a`.
- **Supersedes** the earlier open decision about a promotion candidate for fresh pricing, the zero-fill retry and queue protection. That question is withdrawn.
- **In progress (offline):** read-only audit of the placement path (which legacy repricers and filters are binding, where the selector branches). Then the overlay, its tests, full regression and official admission on the exact SHA.
- **Nothing pending approval.** No package built; nothing authorized.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 13:45Z.
- **14:50Z addendum:** the watchdog latched the account-wide halt at 13:50Z (`BTC5M_CAMPAIGN_HARD_EXPIRY`) on BTC5m orders submitted after the 02:00Z expiry that no lane owns. The owner confirmed in chat that these are the owner's own manual orders. Nothing was changed. **Before any future arming:** the latch must be cleared (owner decision), and manual BTC5m positions must be settled and reconciled.

## Update (2026-12-24 12:05Z) — recovery + queue protection regressed together; one decision for the owner

- **Combination branch:** `531349182e483a8c02ba4d8d2ad6e0d23f6cd97a` (signed merge of recovery tip `3e202dd97` and queue-protection tip `c9ee43ba8`). Regression clean: 32,007 passed, same 43 failing ids as both parents. Regression branch only; all three switches remain research-only.
- **Decision for the owner (unanswered):** whether to prepare a promotion candidate for fresh pricing and the zero-fill retry, and whether queue protection should be part of it. A candidate would be a new commit on this branch, with full regression and admission run with the switches on.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 11:45Z. No package built; nothing authorized.

## Update (2026-12-24 10:55Z) — queue protection fixed and regressed; one decision for the owner

- **Queue protection research tip:** `c9ee43ba84c572bd352060e00f767a2ed98c7766` (on top of `fdc3da07f`): fixes a stale verification flag surviving a poll that reads nothing (not reachable in production as far as found), adds 75 restart and mirror tests. Regression clean (31,981 passed, same 43 failing ids). Research-only.
- **Recovery line tip:** `3e202dd979dee723d6b23f15ff33b66bac04962f`, regressed. Both recovery switches research-only.
- The two tips are siblings on `a97628705`; no combination has been built or regressed.
- **Decision for the owner (unanswered):** whether to prepare a promotion candidate for fresh pricing and the zero-fill retry, and whether queue protection should be part of it.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 10:45Z. No package built; nothing authorized.

## Update (2026-12-24 10:10Z) — queue-protection research patch signed; one decision for the owner

- **New research commit:** `fdc3da07f10285325f9febc06c03ddf715ebaad1` (branch `dev/l5-btc5m-open-queue-research-1798105542`, parent `a97628705`): `L5_BTC5M_OPEN_PROTECT_QUEUE`, research-only, default off. Keeps the original opening complement resting instead of withdrawing it when the polls age the decision quote. Targeted 357 pass; admission with the 01:00Z live settings passes; full regression requested.
- **01:40Z root cause, from the live trace:** after the DOWN fill the UP 0.36 order was withdrawn on `OPEN_KEEP_BID_BOOK_STALE` and replaced at 0.31. The recorded ask later fell to 0.35 and 0.33. On that quote path the original order would have been reached (pair 0.98). Counterfactual from one window, not a fill.
- **Open items before any promotion of that switch:** a test for a persisted verification flag across a restart; a mirrored DOWN-complement test.
- **Decision for the owner (unanswered):** whether to prepare a promotion candidate for fresh pricing and the zero-fill retry, and whether queue protection should be part of it.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 09:45Z. No package built; nothing authorized.

## Update (2026-12-24 09:25Z) — recovery line tip `3e202dd97`; one decision for the owner

- **Recovery line tip:** `3e202dd979dee723d6b23f15ff33b66bac04962f` (test-only on top of `a97628705`: pins the recorded cancelled-order response; 26 tests). Regression: run 2 exact (31,915 passed, same 43 failing ids); run 1 had three known intermittents in untouched files, each 10 of 10 alone on both commits.
- **Decision for the owner (unanswered):** whether to prepare a promotion candidate making fresh pricing and the zero-fill retry eligible for a live package (new SHA, full regression, admission with the switches on). Not started.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 08:45Z. No package built; nothing authorized.

## Update (2026-12-24 07:55Z) — response shapes confirmed from existing logs; one decision for the owner

- **Response shapes:** the read-only run of 22 December logged full exact-id responses for 32 cancelled BTC5m limit orders. They carry every field the zero-fill retry requires (id, market, quantity, explicit zero filled and remaining quantity, side and intent echoes, YES-denominated price). The confirmation code on `a9762870552a7ee2720ea4e2ef65ac0481cb28fa` accepts that shape for both sides and refuses the controls. The proposed production lookup is withdrawn as unnecessary.
- **Decision for the owner:** whether to prepare a promotion candidate that makes fresh pricing and the zero-fill retry eligible for a live package (new SHA, full regression, admission with the switches on). Not started.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 07:45Z. No package built; nothing authorized.

## Update (2026-12-24 06:55Z) — latency fix regressed clean; one open question; nothing pending approval

- **Latency research:** `ff52d92e2a4583cb66194f291f99975ff7cd9e35` (fix on top of the failing `d14f34726`) regression clean against `196c0bdfb`: 31,991 passed, same 43 failing ids, all 65 earlier failures pass. Research-only; not proposed for promotion (departs from three in-code design rules when on; gain not measured in production).
- **Recovery line:** unchanged at `a9762870552a7ee2720ea4e2ef65ac0481cb28fa`, regression clean, admission passes; promotion on hold.
- **Open question for the owner (asked in chat, unanswered):** one authenticated read-only lookup of the cancelled 01:40Z recovery order to confirm the response fields the retry requires. Repository records do not show them for a cancelled order.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 06:44Z. No package built.

## Update (2026-12-24 05:45Z) — recovery line regressed at `a97628705`; one open question; nothing pending approval

- **Recovery line:** `a9762870552a7ee2720ea4e2ef65ac0481cb28fa` regression clean (31,889 passed, same 43 failing ids as every parent), admission with the 01:00Z live settings passes six of six. Both recovery switches research-only; promotion on hold.
- **Latency research `d14f34726`: FAILED regression** (65 default-path failures in five existing test files). Do not use. Corrective follow-up in progress on the same research branch.
- **Accumulation research `196c0bdfb`:** regression clean; sibling of the recovery tip, combination not regressed.
- **Research diffs 02 to 05 (#251):** reviewed, none signed. The pair-entry controller in no-history mode equals the rejected freeze-at-first-Win-Win rule; findings in #251 comment 8021472138.
- **Open question for the owner (asked in chat, unanswered):** one authenticated read-only lookup of the cancelled 01:40Z recovery order, to confirm the response fields the retry requires. It blocks promotion of the recovery switches.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 05:44Z. No package built.

## Update (2026-12-24 04:50Z) — recovery line at `a97628705`; promotion on hold; nothing pending approval

- **Recovery line** (`dev/l5-btc5m-recovery-proof-1798083454`): `91d95ae2b` (reproduction, fresh quote, zero-fill retry) -> `5f306520c` (corrective patch, regression clean, admission passes) -> `a9762870552a7ee2720ea4e2ef65ac0481cb28fa` (identity checks on every poll; targeted 312 pass; regression queued). Both recovery switches remain research-only. Promotion is on hold at the reviewer's request until real venue response shapes are confirmed.
- **Research branches, not for release:** accumulation `196c0bdfb` (regression clean); latency `d14f34726` (regression running; departs from three in-code design rules when on).
- **Under review:** research diffs 02 to 05 from #251 comments 8020278646 and 8020335510.
- **Open questions for the owner (asked in chat, unanswered):** (1) one authenticated read-only lookup of the cancelled 01:40Z recovery order to confirm the response fields the retry needs; (2) whether to prepare the promotion commit once the shapes are confirmed.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 04:45Z. No package built.

## Update (2026-12-24 03:45Z) — recovery change signed and regressed; one read-only question open

- **Recovery candidate:** `91d95ae2bda6d4be6bf62c30c347e04fe86572a9` (parent `1e5b1a19c`): 01:40Z loss reproduced; fresh-quote recovery and zero-fill-only retry as research-only, default-off switches. Full regression: 31,860 passed, same 43 failing ids as the parent, 85 new tests pass.
- **Owner's corrective patch** (#251 comment 8018983315): signed unmodified as `5f306520c8e15bda29c0107c95345def63fc529f` on `dev/l5-btc5m-recovery-proof-1798083454`. Targeted 250 pass; the 13 new controls fail without the patch. Admission with the 01:00Z live settings passes six of six; either new switch is refused as research-only. Full regression running.
- **Open question for the owner (asked in chat, not approved):** one authenticated read-only lookup of the cancelled 01:40Z recovery order, to confirm the venue returns the fields the retry requires. Without it the retry may never fire.
- **In progress, offline:** completion re-price and latest-add-time parameter (accumulation); per-step history memo (latency).
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders. No campaign package built; nothing authorized.

## Update (2026-12-24 02:50Z) — offline work after the 12-window campaign; nothing pending approval

Owner direction (chat, after the final report): reproduce the 01:40Z loss and test fresh-quote recovery and bounded taker retries after a confirmed zero-fill cancellation; trace the 23 accumulation orders; continue latency work. All offline, signed and regression-tested. Next 12-window package only after the owner reviews the results.

- **01:40Z recovery:** in progress on local branch `dev/l5-btc5m-recovery-retry-1798078295` (from `1e5b1a19c`, uncommitted). Default-off, zero-fill-only retry path; no limit changes.
- **Accumulation trace:** done (read-only). 23 sent, 17 filled, 7 pairs, 3 unmatched, −$0.0154. The 1.12 completion raised the floor; the costly decision was the late add. Candidate default-off changes identified, none proven.
- **Latency:** breakdown done (read-only). Median 2.28 s decision to pair ready; first change to implement is reuse of history scans within a step.
- **Review comments on #251** (8017272596, 8017409650, 8017693471, 8017982111) answered in 8018064945; the turn-capture test file is not yet applied.
- **State:** production disarmed on `1e5b1a19c`, not latched, 0 open orders at 02:45Z. No approval is outstanding or requested.

## Update (2026-12-24 02:10Z) — 12-window campaign finished: −$0.2004 ledger-settled; production disarmed; nothing pending approval

- **Ran:** `1e5b1a19c741f18727abcdf6950e44ef5410c0de`, 01:00Z–01:55Z, owner approval in chat (Option A). First-rung fallback and fast history ON, timed lock-in OFF. Approval is spent.
- **Result:** six windows +$0.1096, one stranded opening leg −$0.3100 (01:40Z), two windows sent nothing, the last three were blocked by the campaign-loss guard. Fees booked $0.01. Not evidence of profitability.
- **Accumulation:** 23 orders sent, 17 filled, 7 additional pairs (0.28 contracts), net −$0.0154. First-rung fallback alone: 14 sent, 10 filled, 4 pairs, net −$0.0042.
- **Open items for the owner:** (1) the 01:20Z taker order reads a $0.00 fee at the venue against a modelled $0.0122; (2) whether to keep the first-rung fallback and ladder adds on, given the negative result; (3) how to treat a stranded opening leg, which cost about 15 to 30 typical winning windows.
- **State:** `l5-btc5m-live` runs `1e5b1a19c` disarmed, not latched, 0 open orders; watchdog healthy. Reports: #251 comments 8014917000, 8015765874, 8016155952, 8016562101 and the final report after them.

## Update (2026-12-24 00:10Z) — 12-window candidate signed, regressed, packaged; NOT approved

- **Commit:** `1e5b1a19c741f18727abcdf6950e44ef5410c0de` (owner patch from #251 comment 8013229791, 59,211 bytes, applied unmodified on `f15a991ad`; signed, GitHub-verified). Three switches, all default off: `L5_BTC5M_FIRST_RUNG_FALLBACK`, `L5_BTC5M_OPEN_FAST_HISTORY`, `L5_BTC5M_FB_TIMED_LOCKIN`.
- **Passed:** 92 new tests; admission on the exact settings unchanged and with each switch, the first two together and all three; the nine rejection scenarios unchanged. Details: #251 comment 8013635689.
- **Regression (00:06Z):** candidate 31,775 passed / 29 failed / 14 errors, parent 31,683 / 29 / 14; identical 43 failing IDs; 92 new tests pass. #251 comment follows 8013635689.
- **Owner decision (chat, 23:56Z):** first-rung fallback and fast history ON, timed lock-in OFF; imbalance setting and limits unchanged. Package digest `b94bc381…72e3e`, built for 01:00Z, 01:15Z and 01:30Z starts on 24 Dec.
- **12-window draft (local, not issued):** limits copied from the 0.50 × 3 table, only the window count changed; campaign loss stays $0.50 total.
- **For the owner to decide:** which switches to turn on (draft default: first rung + fast history ON, timed lock-in OFF); whether to write `max_imbalance_shares` explicitly (the live package leaves it at the controller default of 2).
- **Approval item (owner, exact SHA):** disarmed staging and conditional arming of the chosen release for 12 named windows and a hard expiry. About 40 minutes are needed from approval to the first window.
- **State:** production disarmed on `f15a991ad`, 0 open orders. The 21:55Z window is matched but its ledger settlement is still pending.

## Update (2026-12-23 22:40Z) — opening-repair campaign finished: 3 of 3 windows opened and matched; lane DISARMED

- **Authorized by owner in chat (21:04Z):** disarmed staging and conditional arming of `f15a991ade15d4835b6cd0dc5b034f9fba72910b` for 21:45/21:50/21:55Z, hard expiry 22:00Z, limits and zero slippage unchanged. Consumed.
- **Result:** 21:45Z pair UP 0.64 + DOWN 0.34 both filled as maker, ledger-settled +$0.01. 21:50Z UP 0.77 filled as maker, DOWN completed by capped taker recovery at 0.26 (fee $0.01), ledger-settled −$0.025. 21:55Z pair UP 0.37 + DOWN 0.61 both filled as maker, locked +$0.01, settlement not yet recorded. 8 orders sent, 6 filled. Not evidence of profitability.
- **Opening:** pair preparation 1.65–4.14 s (median about 2.9 s) against 6.2 s before; 3 of 9 prepared pairs sent, 6 aborted by pre-send guards; retry cap refused 3 attempts in 21:50Z. No venue rejection, so the reject-retry switch was not exercised live.
- **Not seen:** any accumulation order (controller held after each opening).
- **State:** lane stopped itself at 22:00Z (envelope expired), state MONITOR, not latched; watchdog healthy, nothing submitted after expiry, 0 open orders. Disarm switches written at about 22:32Z (late: session worker restarted at 22:00Z). No latch clear used.
- **Details:** #251 comments 8009638699 (staging and arming) and 8011434020 (result).
- **Review note (22:50Z, from the saved window rows, offline):** after both maker-matched openings (21:45Z, 21:55Z) every later step ended `NO_RUNG_FITS` — the ladder found no clip size that passes the whole-position fit check at 0.50 contracts with $0.49 of the $1.00 exposure already used, so nothing was proposed. In 21:50Z, after the taker recovery, the engine proposed 0.06-contract two-sided adds and refused them (`NO_PROVEN_REPAIR_QUOTE` / `NO_RUNG_ADMITTED`). No tuning was done; this is the limits and existing rules as configured. The 21:55Z settlement is still not recorded: the lane records settlements only while a window process runs, so it will appear at the next boot.
- **Waiting on owner:** nothing further is authorized. The next step on the roadmap (12 windows) needs a review of these results and a separate approval for an exact SHA. Open items for that review: the 21:55Z settlement record, the 30 s recovery wait that passed on a cheaper quote in 21:50Z, the retry cap of 3, and why no accumulation rung fit.

## Update (2026-12-23 20:50Z) — opening repair signed and regressed; package ready for 21:45Z; NOT approved

- **Commit:** `f15a991ade15d4835b6cd0dc5b034f9fba72910b` (owner patch from #251 comment 8007376028, applied unmodified on `cb344fcba`; signed, verified).
- **Regression:** 31,683 passed; the same 43 failing/error IDs as the parent; 87 new tests pass. Details: #251 comment 8008304179.
- **Admission:** PASS with `L5_BTC5M_OPEN_FAST_PAIR` and `L5_BTC5M_OPEN_REJECT_RETRY` ON (digest `57db0773…badc648`); OFF digest unchanged (`c31ce930…da28c49`).
- **Speed:** local 417 → 268 ms; estimated live pair preparation about 5.1 s against 6.2 s measured. Remaining: 1.6 s before the first leg, sequential reservations, full 11.5 MB ledger rewrite per save, retry cap of 3 per window.
- **Approval item (owner, exact SHA):** disarmed staging and conditional arming of `f15a991ad` for 21:45/21:50/21:55Z, expiry 22:00Z, limits unchanged, including one latch clear if the watchdog restart latches the lane. Needed by about 21:10Z or the package is rebuilt for a later slot.
- **State:** production disarmed on `cb344fcba`, 0 open orders.

## Update (2026-12-23 19:18Z) — Package 1 finished: 2 orders, 0 fills, lane DISARMED

- **Result:** windows 19:00/19:05/19:10Z on `cb344fcba0cd63776b43899e233cea3e9df8e2c8`: two orders sent (window 3 only), no fills, no exposure, fees 0, nothing to settle. Campaign loss used $0.00 of $0.50.
- **Why no trades:** opening pair takes 4–17 s to prepare (legs sequential); book moved before send in 8 of 9 attempts and pre-send guards aborted; per-window recompute cap then refused further attempts; in window 3 the venue rejected one post-only leg and the retention stop blocked reopening for the rest of the window.
- **Evidence gained:** resting-quantity readback confirmed on one order (2 of 2 reads); one venue-timestamped cancel took 3.8 s; zero slippage held.
- **Evidence NOT gained:** at-bid retention with a full pair, opening recovery, accumulation, settlement.
- **State:** lane disarmed (switches reset 19:15:45Z, envelope expired), stored state MONITOR, 0 open orders, watchdog healthy.
- **Waiting on owner:** Package 2 is NOT authorized. Recommendation recorded on #251: do not rerun the same release unchanged; decide first on opening latency, the retry cap and the reopen block (code changes need a new signed SHA, regression and a new approval).
- **Staging procedure note:** the watchdog redeploy latched the running lane on 23 Dec; next staging must sequence the watchdog first and confirm its halt record is readable before touching the lane, or include a latch reset in the authorization.

## Update (2026-12-23 18:42Z) — Package 1 ARMED for 19:00–19:15Z under owner chat authorization

- **Authorized by owner in chat:** disarmed staging and conditional arming of `l5-btc5m-live` on `cb344fcba0cd63776b43899e233cea3e9df8e2c8` for 19:00, 19:05, 19:10Z, hard expiry 19:15Z, exact B0K settings, limits unchanged.
- **Incident during staging:** watchdog redeployed with the lane at 18:08Z; old lane process latched `STOPPED` (`halt_state_unavailable`) at 18:09:54Z. Reported; owner authorized clearing that one latch; cleared to `MONITOR` at 18:32Z. Watchdog not restarted again. **Lesson: do not redeploy the watchdog while a lane process is running; set its expiry and redeploy it only when the lane is down, or redeploy the lane first.**
- **Checks passed before arming:** three-window plan, on-lane headroom `ARM_OK`, watchdog `ARM_OK`, venue preflight, offline admission at current headroom.
- **Armed boot 18:40Z**; only window-timing blockers remain until 19:00Z.
- **Next:** per-window execution trace after each window; disarm after 19:15Z. Package 2 NOT authorized (separate approval; combined $0.50 campaign loss allowance requested by owner). No automatic extension.

## Update (2026-12-23 17:45Z) — two B0K three-window packages prepared; awaiting owner

- **Owner (chat):** keep the three-window package ready; prepare a second for follow-up under separate approval; full per-window trace; preserve limits; no automatic extension.
- **Release** `cb344fcba0cd63776b43899e233cea3e9df8e2c8`; settings digest `c31ce930f82d9f68a5bcee189312500ab10bef07f7369e7a780157434da28c49`.
- **Package 1:** built for 19:00–19:15Z (approval needed by 18:15Z; rebuilt for a later slot otherwise).
- **Package 2:** placeholder 20:00–20:15Z; separate approval after reviewing Package 1; rebuilt for the approved slot.
- Each package: exactly three windows, own hard expiry, same limits. Package 2 has its own $0.50 campaign loss limit (worst case $1.00 across both, inside $4 daily).
- **Trace tool** ready (local): steps, resting quantities, fills, cancellations, missed recoveries, accumulation decisions, both payoffs, ledger-settled net.
- **No live authorization exists.**

## Update (2026-12-23 17:22Z) — B0K candidate moved to cb344fcba; awaiting owner

- **Owner (chat):** integrate the retention and order-read evidence patch, regress, repeat exact B0K admission; earliest three-window test today; remain disarmed.
- **Signed:** `cb344fcba0cd63776b43899e233cea3e9df8e2c8` on `f358ea2b2` (owner patch unchanged; GitHub-verified).
- **Full regression exact:** 31,596 / 29 / 14 against 31,565 / 29 / 14; 33 new tests pass, two replaced; known 43 unchanged.
- **B0K digest** `c31ce930f82d9f68a5bcee189312500ab10bef07f7369e7a780157434da28c49`; validation clean; admission 6 of 6 at both headrooms.
- **Package** rebuilt locally for 18:30–18:45Z (three windows). The f358ea2b2 package is retired. Lead time 45 minutes from approval.
- **Open:** late-confirmation recovery miss (unchanged); live resting-order readback unverified; fresh preflight and headroom at approval time.
- Report: #251 comment posted 17:22Z. **No live authorization exists.**

## Update (2026-12-23 16:50Z) — B0K prepared on f358ea2b2; awaiting owner

- **Owner (chat):** prioritize B0K three-window test on `f358ea2b22f2abec0cb45a3a6fab18473bb0019b`; hold Package A; preparation only.
- **Signed chain on `0f25bd402`:** `1d8730d7f` (tests), `fb427ec7f` (retention controls), `f358ea2b2` (recovery-room precheck). Owner diffs applied unchanged; all GitHub-verified.
- **Full regression exact:** 31,565 / 29 / 14 against 31,521 / 29 / 14; +44 are the new tests; known 43 unchanged.
- **B0K settings digest** `c31ce930f82d9f68a5bcee189312500ab10bef07f7369e7a780157434da28c49`; validation clean; admission 6 of 6.
- **Package** built locally for 18:00–18:15Z (three windows). Later slots need a rebuild; lead time 45 minutes from approval.
- **Open blocker:** recovery is lost when the resting order's withdrawal is confirmed a step late (all three live cases on 22 December; unchanged here).
- **Unverified:** remaining quantity on a live resting order; if absent, each window withdraws its opening and does not trade.
- Report: #251 comment posted 16:50Z. **No live authorization exists.**

## Update (2026-12-23 15:54Z) — Package A on hold; B0K post-loss accumulation diagnosed

- **Owner (chat):** hold Package A; focus on B0K; next problem is accumulation stopping after a recovery loss. No approval given.
- **Harness correction** (owner 7998419494): signed test-only `0f25bd40214b40d6a52fa543b3559879268dce09`; B0K and A still 6 of 6. Full regression running.
- **Cause of the stop:** `L5_BTC5M_WW_FINISH_GAP=REPAIR` admits an add after a losing pair only if it repairs the loss at today's prices. Deliberate rule, in the set since 22 December.
- **Existing alternative value `ON`** (research copy B0KG): accumulation continues inside all limits and passes admission, but recovers at most 1.2 cents of a 3.9 cent loss and ended 2.5 cents worse in one scenario.
- **Underlying limit:** adds are 0.05–0.08 and are paired promptly at about 0.98–0.99, so accumulation earns about a cent per small lot.
- Report: #251 comment posted 15:54Z. **Awaiting owner:** direction on post-loss behaviour. No live authorization exists.

## Update (2026-12-23 15:30Z) — retention regression exact; zero-slippage copy of B evaluated; finding on Package A's recovery

- **Retention commit `669ab6955`:** full regression exact against `ab7b3bbf5` (31,521 passed; known 43 unchanged; six new pass). #251: 7997785129.
- **Owner comment 7997413658 (zero slippage on B, research only).** Report: 7998300856. Local copies B0 and B0K pass standard admission 6 of 6 with no allowance change. A .49 fill then recovers at an ask of .56; .57 and deep strands stay refused; a faded quote leaves one unfilled order, withdrawn at once.
- **Finding that also applies to Package A:** when the recovery order fills, the pair closes at a small locked loss (about −0.02 to −0.04 with the fee) and accumulation stops. The earlier positive scenario results for A came from runs where the taker did not fill. Limits are not exceeded; three such windows are about −0.12 at most.
- **Package A:** still awaiting the owner. 16:00Z lapsed; 16:30Z prepared (approval by 15:45Z); later slots are rebuilt on approval. No live authorization exists.

## Update (2026-12-23 14:58Z) — opening bid retention signed for offline review; Package A still awaiting approval

- Owner comment 7995842667 (bid retention patch, default off). Signed as `669ab69550549acca731e8482b746c96a57fc903` on `dev/l5-btc5m-open-keep-bid-research-1798037137` (parent `ab7b3bbf5`, tree matches the owner's, GitHub-verified). Report on #251: 7997237172.
- Local: 6 new tests pass; 339 pass across ten related files. **Full regression against the parent is running.**
- On the exact Package B settings: the standard six are unchanged in outcome (still 5 of 6); a rebound inside the 30 s wait completes the pair from the two original orders (+0.01); a later rebound does not; a 0.98 first pair leaves no room for later accumulation (+0.010 against +0.045 in a swings scenario).
- Open flags: the remaining-quantity field on a live resting order is unverified, and the hold's own stale-book check is not reached by any scenario.
- Not in any package. Packages A and B unchanged.
- **Package A:** the 15:30Z slot lapsed. Prepared slots: 16:00Z (approval by 15:15Z) and 16:30Z (approval by 15:45Z). No live authorization exists.

## Update (2026-12-23 14:17Z) — Package A approval terms; Package B re-bid explained; nothing staged or armed

- Owner (chat) chose Package A for final approval with no limit change. Terms on #251: 7995887367.
- **Package A:** release `ab7b3bbf56a871b2dad3b5b646d059e45ec4f42f`; settings digest `b504ad3295fd7e5bb53af6bc6c6144add4b7483d0eb90aa906fa2eda00d8aed9`; 3 windows, 0.50 per side, $1.00 exposure, $0.50 campaign stop; capped opening recovery only (pair cap 1.15, $0.04). Standard admission passes 6 of 6.
- **Prepared slots:** 15:30Z (approval by 14:45Z) or 16:00Z (approval by 15:15Z). No slot shifts without the owner.
- **Package B re-bid:** after one at-bid leg fills, the other is capped by the 0.90 pair target (0.41). Keeping the bid did not improve completion in any simulated scenario and stops all later accumulation, because adds are funded from the first pair's locked margin. The simulation cannot measure at-bid fill frequency.
- The per-window report tool now also records recovery evaluations and unfilled orders with the bid's closest approach.
- **Awaiting owner:** approval of the exact commit and slot for disarmed staging and conditional arming, including taker permission for the capped recovery; fresh preflight follows. No live authorization exists.

## Update (2026-12-23 14:04Z) — final preparation: two packages on `ab7b3bbf5`; nothing staged or armed

- Owner (chat) asked for an at-bid opening with capped recovery (pair cap 1.15, $0.04). Report on #251: 7995491804.
- **Package A** (22 December opening + capped recovery): admission **passes 6 of 6**, every limit unchanged. It does not open at the bid (about four ticks behind).
- **Package B** (at-bid opening + capped recovery): admission **fails 5 of 6**. The dearer first leg leaves too little of the $0.04 allowance to recover a mild strand. Offline what-if only: it passes with $0.045 and $0.09 per contract, which is a limit change.
- The fee counts inside the allowance. For 0.50 contracts the allowance stops recovery at a pair of about 1.05; the 1.15 cap never binds.
- Prepared slot: 16:00Z, 16:05Z, 16:10Z, expiry 16:15Z; approval needed by about 15:10Z.
- **Awaiting owner:** package A or B (with the allowance decision); taker permission; approval of the exact commit for disarmed staging and conditional arming. No live authorization exists.

## Update (2026-12-23 13:52Z) — three-window campaign prepared offline on `ab7b3bbf5`; nothing staged or armed

- Owner (chat) selected signed commit `ab7b3bbf56a871b2dad3b5b646d059e45ec4f42f` as the release candidate and asked for a bounded three-window campaign. Report on #251: 7995092427.
- Three setting sets built and validated locally (not committed): maker-only primary, primary with the existing capped taker recovery, and an experimental set with pre-pair accumulation. Limits in all three: 0.50 per side, $1.00 exposure, $0.50 campaign stop, 3 windows.
- Admission: primary and experimental **fail** (5 of 6, stranded recovery); primary with capped recovery **passes 6 of 6** on the standard gate. The stricter recovery-fill check fails on every set and cannot pass offline.
- Two differences from the owner's wording, left unchanged: the opening is priced to the 0.90 pair target (about four ticks behind each bid in a normal book), and the profit-keep rule holds 60%, not 50%.
- Venue readbacks: field names and state words confirmed from 22 December evidence; the remaining-quantity value on a resting order is not confirmed.
- **Awaiting owner:** taker permission for the capped recovery (or another admission decision); opening price and retention wording; approval of the exact commit for disarmed staging and conditional arming; fresh preflight. No live authorization exists.

## Update (2026-12-23 12:45Z) — pre-pair coverage patch signed and exercised on the rebuilt set; nothing staged or armed

- Signed `0f7b2f54425714db886025bff0a251379c114ce5` on `4157c7f59` (owner comment 7992845894); both tree hashes match. Local 148 passed. Two full regression runs, both exactly the known 43; 21 new tests pass.
- The owner's activity check passes on the rebuilt maker-only set once pre-pair accumulation and the speculative option are added (two new keys; the set has neither today).
- In the unchanged six admission scenarios the opted-in profile improves none, makes the stranded case $0.038 worse and raises the per-window worst case from $0.225 to $0.263. Admission stays **5 of 6 (failed)**.
- Three consecutive stranded windows: the $0.50 campaign stop holds either way; total −$0.450 unchanged against −$0.488 with the profile on (the add is refused in window 2, no opening in window 3).
- Owner (7993154969): the rebuilt-set results support keeping the pre-pair feature off in production. Signed the optional tests-only follow-up `ab7b3bbf5` as a separate child; regression exact. Under load the opening-order swap still fails that commit at an untreated comparison in the same file (1 run in 20 on each commit).
- **Awaiting owner:** which line is the candidate; whether to fix the opening-order swap once in the test simulator instead of per assertion; any live authorization (none exists).

## Update (2026-12-23 10:37Z) — separate Bosona research line signed; nothing staged or armed

- `c53eb2382` (second integrated research candidate): two full runs, both exactly the known 43.
- New separate line on `9dc3e7c1d`: tip `4157c7f59e4644d6046d2012305cf1d396e78a0e`, seven owner patches applied unchanged; all four joint checksums match. Local 538 passed. Two full runs, both exactly the known 43; 70 new tests pass.
- That line changes trading code with no switch (observed reserve, ordinary-recovery book age, resting-time hold). Simulated admission on the rebuilt set and the 22 Dec control is unchanged against `9dc3e7c1d`; maker-only stays **5 of 6 (failed)**.
- Reach trace on our settings (11:47Z): the observed reserve runs and refuses sizing proposals but changes no order in the six admission scenarios; the resting-time hold, the booking-floor correction and the book-age aborts are not exercised there.
- The three-window fixture uses two settings (`TAKER_FEE_BOOKING_FLOOR`, `STRADDLE_PAYOFF_SIZING`) that are absent from the rebuilt set, the 22 Dec control and the 14:45Z set.
- **Awaiting owner:** which line is the candidate (`c53eb2382` or the Bosona line); whether those two settings enter any set; `1c1720494`; any live authorization (none exists).

## Update (2026-12-23 10:16Z) — regression batch exact; second integrated research candidate assembled; nothing staged or armed

- Regression, all exact against parents: `2dc9c59c8` (two runs), `9dc3e7c1d` (two runs), sports `0e8b8e13c` (same 10 failures as `23c27c89d`), `0ab7cd79e` (one run).
- Second integrated research candidate: `c53eb23824e43b14b28c5369ec9e7dda535dae24` = `9dc3e7c1d` plus four signed tests-only commits (`860a2344d`, `b4384ca3d`, `0ab7cd79e`, `3f55ca07d`). `src/` and `scripts/` identical to `9dc3e7c1d`. Two full runs, both exactly the known 43; 33 new tests pass. Not a release.
- At that tip the rebuilt reduced-cap maker-only set validates, is ready on its three slots only, and simulated admission is **5 of 6 (failed, fail-closed)** with no taker.
- Sports correction: under the corrected accounting, the edge-taker lane takes no new entry on an overlapping game after a closing sale until that market has a final price and a resolution. Asserted by the new test; duration of such holds on real data not measured.
- **Awaiting owner:** adding `1c1720494` to the candidate; how to close the remaining opening-order swap sites in tests; any live authorization (none exists).
- Open before any live test: recovery fills unproven; account headroom not cross-checked against the venue; live timing of the new code unmeasured; exact release. Trading service is disarmed on `cccd66662`.

## Update (2026-12-23 09:50Z) — exclusion policy and follow-ups signed; sports correction signed; nothing staged or armed

- Owner decision (chat): reject the experimental switches outright in live configurations. Signed `2dc9c59c8` (five switches; package, readiness, boot and arming) and follow-up `9dc3e7c1d` (adds position build and incremental repair; book-age limit includes the wait to dispatch). On the rebuilt reduced-cap set all seven are refused unless absent, empty or `OFF`; the unchanged set stays ready.
- Signed tests only: `b4384ca3d` and `0ab7cd79e` (three-window recovery review with release-pin assertion; 15 pass with and without the shared fixture).
- Sports: signed `b4fcc2498` → `feff7595d` → `0e8b8e13c` on `23c27c89d` (eligibility rechecks, accounting fixes, owner's correction, test isolation). The signed tree matches the owner's combined checksum. The edge-taker test failure on `b4fcc2498` is corrected by `feff7595d`; locally zero outcome differences across 5,005 shared sports test IDs.
- Regression: `2dc9c59c8` two full runs, both exactly the known 43 (36 new tests pass). Requested and not back: `9dc3e7c1d`, `0e8b8e13c`, `0ab7cd79e`.
- **Awaiting owner:** adding `1c1720494` and `3f55ca07d` to the integrated candidate; how to close the opening-order swap in tests; any live authorization (none exists).
- Open before any live test: admission 5 of 6 (failed, fail-closed); recovery fills unproven; account headroom not cross-checked against the venue; exact release. Trading service is disarmed on `cccd66662`.

## Update (2026-12-23 07:45Z) — fee-fit source reviewed; validator gap on experimental switches; nothing staged or armed

- Fee fit `c77ca1493` reviewed line by line (#251 comment 7982725646): no default-off difference by reading; switched on it can only shrink the first recovery order and is fail-closed where stricter. Not verified in combination with the rebound or cancel-reconcile switches.
- **Gap:** the package validator accepts a set carrying any of the five experimental switches as `ON` (`OPEN_FEE_FIT`, `OPEN_FEE_ROOM`, `OPEN_REBOUND`, `OPEN_CANCEL_RECONCILE`, `WW_RUNG_EDGE`). Keeping them out of live packages is held by procedure only. Readiness and the arming allowlist were not checked.
- **Awaiting owner (unchanged plus one):** validator rule rejecting experimental switches; adding `1c1720494` and `3f55ca07d` to the integrated candidate `bbbfa850d`; how to close the opening-order swap in tests; whether fee fit enters any candidate; any live authorization (none exists).
- No new owner comments since 04:11Z. No regression runs in progress. Trading service is disarmed on `cccd66662`.

## Update (2026-12-23 05:45Z) — regression batch complete; nothing staged or armed

- `c77ca1493` (`L5_BTC5M_OPEN_FEE_FIT`, default off, research only): two full runs, both exactly the known 43; default-off parity holds. Switched on with ample loss room, orders are identical to off in all six admission scenarios on the taker and maker-only sets. Not reviewed line by line; not approved for live use.
- `860a2344d` (fee-aware screen tests): one full run, exactly the known 43.
- `3f55ca07d` (whole-position parity test fix): target test passes; the same opening-order swap appeared in another untouched parity file in that run. Seen in seven parity files across full runs, never alone. A 30-run loaded loop passed on both the fix and its parent, so it gives no before/after evidence.
- Process-pool hang: seven occurrences in full runs, none alone. Signed fix `1c1720494` is not in the integrated candidate.
- **Awaiting owner:** whether to add `1c1720494` and `3f55ca07d` to the integrated candidate `bbbfa850d`; whether the opening-order swap is closed per test file or in the test simulator; whether fee fit enters any future candidate; any live authorization (none exists).
- Open before any live test: admission 5 of 6 (failed, fail-closed); recovery fills unproven; account headroom not cross-checked against the venue; exact release.
- No regression runs in progress. Trading service is disarmed on `cccd66662`.

## Update (2026-12-23 04:55Z) — regressions reported; fee-fit research patch signed; nothing staged or armed

- Integrated research candidate `bbbfa850d`: three full runs, two exact, one with a single unreproduced opening-order intermittent in an untouched test. No deterministic pass → fail. Owner's tests-only fix signed as `3f55ca07d` (child of `bbbfa850d`); regression requested.
- `55a169760` (missing side limit rejected): no deterministic pass → fail; the known process-pool hang occurred in both of its full runs. Signed fix `1c1720494` exists and is not in the candidate (owner decision).
- `c76c647ba` (reservation figures on a loss-room refusal): one full run, clean against its parent.
- Signed, regression requested: `860a2344d` (tests, fee-aware reservation screen) and `c77ca1493` (`L5_BTC5M_OPEN_FEE_FIT`, default off; **new trading behaviour, research only, not approved for live use**).
- Fee-fit controls on the 22 Dec taker settings (simulated): with campaign room 0.24 the refused 0.50 recovery becomes a 0.37 order; outcomes depend entirely on scripted liquidity; racing maker fills shrink or cancel the taker; the reduced-cap maker-only set is unaffected.
- **Admission remains 5 of 6 (failed, fail-closed).** Recovery fills unproven. Account headroom read once from the account service heartbeat, not cross-checked against the venue.
- **Awaiting owner:** whether to add `1c1720494` and `3f55ca07d` to the integrated candidate; any live authorization (none exists). Trading service is disarmed on `cccd66662` (lane heartbeat 04:42Z: cannot submit, 0 pending).

## Update (2026-12-23 03:50Z) — integrated research candidate assembled; reduced-cap maker-only set validated offline; admission still failed

- Owner's selected test configuration (chat): 22 Dec accumulation strategy with the four latency switches, 3 windows, 0.50 contracts, $1.00 exposure, $0.50 campaign loss stop, maker-only. Roadmap 3 → 12 → 48 windows, each needing review and separate approval. No live authorization exists.
- Integrated research candidate: `bbbfa850d9cd08eeaf1cb1fe5cc22be640190863` (branch `dev/l5-btc5m-integrated-research-1797996826`) = `fa93defc9` + seven signed tool/test patches; `src/` identical to `fa93defc9`. Full regression running; not back. Not a release.
- Signed children, regression queued: `55a169760` (validator rejects a missing side limit), `c76c647ba` (numeric reservation figures on a loss-room refusal, evidence flag only; touches `src/l5_btc5m_execution.py`).
- Rebuilt reduced-cap maker-only set (local only): unchanged validator passes; readiness ready on the three slots and refused otherwise; third-window loss stop refuses after two losses; scheduled expiry cancels at 270 s, nothing live at the end, settlement recorded read-only. All simulated.
- **Admission remains 5 of 6 (failed, fail-closed).** Stranded recovery is unproven in simulation and live; the maker-only set sends no taker.
- 15:30Z reservation refusal on 22 Dec: recorded campaign gross room 0.24 against a need of 0.245; the refusal follows from the guard as written, by $0.005. Reproduced offline on the 22 Dec settings. No guard changed.
- 22 Dec 14:45Z campaign attribution (ledger, not independently confirmed): three stranded windows −0.685, three others +0.2394, total −0.4456.
- Open: integrated regression; recovery economics; account headroom (not read); cause of the live 32–34 s delay; fee and credit cross-check of ledger settlements.
- **Awaiting owner:** any live authorization (none exists). Nothing is armed or staged. Trading service is disarmed on `cccd66662`.

## Update (2026-12-23 00:50Z) — latency chain regressions, diagnostics signed, repeat runs re-ordered

- Latency chain full runs (one each): `ed0737fa3` known 43 + one intermittent parity failure; `8e90f60e1` clean; `1ac50e972` known 43 + process-pool hang (also seen on parent `1b678bb5a`); tip `e1c10bd66` clean (31,261 passed).
- Stability patch `fafb74ae1`: third full run clean; the two earlier parity failures are not reproduced. **Still held** until the remaining repeat runs report.
- Signed on isolated branches off `e1c10bd66`, full regression running: `fa93defc9` (prepare I/O detail; touches shared transport, authorization and reservation code), `6439071f8` (parity test, tests only), `1c1720494` (reservation process tests, tests only). Also signed: `a379679dd` (test speed fix, tests only) and `e9bee1cab` (storage I/O probe, child of `7f3924664`).
- Storage probe: owner ran it once on the research service; research storage did not reproduce the 32–34 s delay. Not to be rerun.
- Open: the operation behind the live 32–34 s decision-to-send delay is not identified; slower local processing after the Dec 22 volume move is measured but not attributed.
- **Awaiting owner:** any live authorization (none exists).
- Nothing is armed or staged. Trading service is disarmed on `cccd66662`.

## Update (2026-12-22 22:50Z) — latency research chain integrated; stability patch held pending repeat runs

- Signed research chain on the safety commit `1b678bb5a`: `fafb74ae1` (opening stability) → `ed0737fa3` (faster scans) → `8e90f60e1` (parity test) → `1ac50e972` (simulator fix) → `7338dad8e` → `860c71e5d` → `bcb32b6e6` → `e1c10bd66` (timing detail, optional joint abort, optional pre-claim recheck). All switches default off; none is in any package.
- `fafb74ae1`: two of two full runs each had one switch-off parity failure (different tests); not reproduced in 40 file-level repeats per commit. Owner reproduced the mechanism on the parent (test simulator race). **Held** until full regressions of the simulator fix and repeat full runs report.
- Sports correction `23c27c89d`: clean on second full run. Admission tooling `259a9bb13`: clean. Safety `1b678bb5a`: clean on second run.
- 0.50 research copy (zero slippage, $0.40 window loss, reference stage): validator, readiness and admission pass offline; at one tick the 14:55 analogue stays stranded.
- Open: cause of the 32–34 s live decision-to-send delay is not established; benchmark tops out near 1.3 s.
- **Awaiting owner:** any live authorization (none exists); a recorder-only deployment would need its own approval.
- Nothing is armed or staged. Trading service is disarmed on `cccd66662`.

## Update (2026-12-22 20:45Z) — research regressions reported; nothing armed

- BTC5m safety branch `1b678bb5a` (order boundary, shutdown reconcile, fixture correction; on `d3724c98b`): second full run clean (known 43 only); first run had two extra intermittent failures that pass 10/10 alone on branch and parent.
- Admission tooling `259a9bb13` (tests only; on `b83f334c3`): clean.
- Sports audit completeness `c171c71a7` (on `a6d32227b`): **not clean** — two stress campaign-stop test IDs fail; needs an owner correction.
- Sports journal coverage tool `80d1f27d3` (on `bdba9630f`): 45 tests pass; no frozen journal snapshot available locally, so not run on real data.
- 0.50 draft finding: taker slippage setting is absent, so it inherits one tick; the zero-tick recovery shown in the isolated test would not occur as drafted.
- **Awaiting owner:** sports audit correction; slippage decision; window loss $0.40 or $0.50; the inert `SIZE_S1_LIMITS` variable; explicit live authorization for an exact SHA. No slot is held.
- Nothing is armed or staged. Trading service is disarmed on `cccd66662`.

## Update (2026-12-22 19:00Z) — seven owner research patches integrated; regressions queued

- Signed, verified, separate research branches (none is a release): recorder taker side `232457c63`; fill-evidence tools `69a729d09`; settled attribution `a75d0861c`; BTC5m safety `d8050238b` → `ada7a6704` (on `d3724c98b`); admission tooling `2a56a501e` (on `b83f334c3`); sports audit completeness `c171c71a7` (on `a6d32227b`).
- Full regressions by test ID queued for `ada7a6704`, `2a56a501e`, `c171c71a7`. Recorder suites: 118 passed, same 3 failures as parent. Fill-evidence checks: 30 passed.
- Findings: the 20-hour local calibration archive has no trade direction on any of 1.29M public trades; the 0.40 accumulation stop reproduces from the inherited post-pair sizing input alone (#251 comment for details).
- **Awaiting owner (unchanged):** window loss $0.40 or $0.50; the inert `SIZE_S1_LIMITS` variable; explicit live authorization for an exact SHA. A recorder-only deployment of the taker-side fix would need its own approval. No slot is held; the 18:15Z slot passed unused.
- Nothing is armed or staged. Trading service is disarmed on `cccd66662`.

## Update (2026-12-22 17:45Z) — research chain regression-clean; 0.50 draft for a next campaign awaits owner decisions

- Signed chain on `cccd66662`: `edfafb78a` (opening recovery, fee room, rung edge, incremental repair, parity fix) → `d3724c98b1b44201b73c2a1bf51040bf521e1d52` (position build) → `b83f334c3` (packaging validator, settlement-grace mode). Full suite clean on all three: only new tests added, failing set identical to the baseline 43.
- Draft package (local only) on the full 14:45Z settings: at 0.40 contracts admission fails four of six scenarios (post-pair accumulation not admitted; cause untraced). At 0.50 with the same tighter limits it passes all six and all 12 readiness checks. Details on #251 (comments 7960433086, 7960931856).
- **Awaiting owner:** (1) window loss $0.40 (stock table) or $0.50; (2) whether to remove the inert `SIZE_S1_LIMITS` variable so the exact set validates; (3) explicit live authorization for an exact SHA, switch list, size and limits. No slot is held.
- Nothing is armed or staged. Trading service is disarmed on `cccd66662`.

## Update (2026-12-22 16:45Z) — owner's recovery/accumulation patches integrated; regression rerun in progress

- Research branch `dev/l5-btc5m-open-recovery-research-1797954882` on `cccd66662`: `fd8e941b3` (patch 1), `12eb080a8` (patch 2), `edfafb78ab897202703305364e5818a6b4fd5e83` (parity fix). All verified signed.
- Full regression of `12eb080a8` was not clean: 47 switches-off parity tests failed from one changed call in patch 1. Fixed in `edfafb78a`; full-suite rerun against `cccd66662` is pending. Details on #251 (comment 7959114964).
- Nothing is armed, staged or awaiting approval. A live test of this candidate needs a clean regression first, then owner approval for the exact SHA naming which switches are on (opening rebound changes taker timing; incremental repair adds up to $0.01 worst-case loss per add).

## Update (2026-12-22 15:55Z) — 14:45Z BTC5m campaign closed, disarmed; settled −$0.4456

- Campaign on release `cccd666620f31c641f82be6f417abce5ca827802` ran 14:45–15:45Z and is disarmed. Zero open orders, nothing submitted after expiry, all traded windows settled. Closeout on #251 (comment 7957576749).
- Settled net −$0.4456: opening −$0.5500, accumulation +$0.1044, completion recovery $0. Three one-sided openings (14:55, 15:00, 15:30) lost −$0.22, −$0.24, −$0.225.
- Day total across three campaigns: +$0.0147 settled, 14 profitable windows of 17 traded. Profitability is not demonstrated.
- Nothing is armed and nothing is awaiting approval. No rearm without a new owner approval for an exact SHA.
- Next (offline only): timing tests on the three stranded-opening cases — Patient trigger timing, cancellation-confirmation delay, and the loss reservation refusing the recovery leg at 15:32Z.

## Update (2026-12-22 14:32Z) — account service fixed; BTC5m armed for 14:45–15:40Z
- l5-pmus-live on bdba9630f1cbef30c36d7df6271f292e1966fa47 since 13:37Z, paused (owner-approved). No restart since; memory about 11.5 GB of 32 GB, flat; first full journal pass done 14:18Z; snapshot reconciliation back to its pre-outage status.
- BTC5m armed on cccd666620f31c641f82be6f417abce5ca827802 for twelve windows (owner-approved in chat). Staged disarmed 14:19Z, checks passed, armed 14:26Z. Hard expiry 15:45Z on lane and watchdog; settlement-only to 16:00Z. No automatic rearm.
- CLOSED: the two open items below (journal fix deployment; 13:00Z campaign replacement).
- Not addressed: each full journal pass still appends several thousand revisions on disk.

## Update (2026-12-22 13:01Z) — journal loading fix ready, not deployed
- SUPERSEDED by bdba9630f1cbef30c36d7df6271f292e1966fa47 (atomic tail repair + benchmark; old peak 1,570 MB vs new 61 MB on a 286 MB input). Was 6f9e29396 (signed; branch dev/l5-publisher-journal-stream-1797944400; parent c1b19c264).
- 496 related tests pass; full regression vs parent requested from the regression session.
- OPEN, owner: approve deploying l5-pmus-live on this exact SHA, paused, after regression parity. Until then no BTC5m campaign can pass its headroom check.

## Update (2026-12-22 12:57Z) — 13:00Z campaign did not run; account service cannot start
- One approved redeploy of l5-pmus-live on c1b19c264 done 12:44Z; restart cycle continued. BTC5m stays disarmed on cccd66662.
- Likely cause: account journal (328,844 events) loaded whole into memory at boot, exceeding the 32 GB limit. No journal lines since 08:48Z.
- Account risk snapshot not published: every pre-arm headroom check will refuse until fixed.
- OPEN, owner: approve a streaming-replay fix for the journal (code change, tests, then a deployment approval for an exact SHA).

## Update (2026-12-22 12:20Z) — 13:00Z campaign staged disarmed on cccd66662, NOT armed
- Owner authorized the 13:00Z-14:00Z twelve-window campaign in chat. Staged disarmed; watchdog expiry 14:00Z.
- BLOCKED: pre-arm headroom check failed. Account service l5-pmus-live restarts every ~3.6 min since 08:51Z (host move 08:40Z), unreachable ~25% of the time.
- OPEN, owner: redeploy the account service on its current commit c1b19c264, arm anyway, or stand down.

## Update (2026-12-22 06:41Z) — cccd66662 full regression clean
- 30923 passed; failing ids identical to the 43 known. Venue verification also done (11 of 11).
- OPEN, owner: start time for the 12-window test, then exact-SHA live approval. Nothing staged or armed.

## Update (2026-12-22 06:37Z) — venue verification done, 11 of 11 windows pass
- Read-only recovery run approved and CONSUMED (one run, exited, start command restored). All required fields stated on filled, cancelled and rejected orders.
- 7b9786fe7 full regression: no failures outside the 43 known. cccd66662 outstanding.
- OPEN: 12-window test needs exact-SHA approval and a start time. Nothing armed.

## Update (2026-12-22 06:27Z) — previous-window check fixed; release under test cccd66662
- cccd666620f31c641f82be6f417abce5ca827802 (signed): the previous-window check and the loss proof share one strict venue parser, always on. Limits unchanged. Replaces 7b9786fe7.
- d29090405 full regression: no failures outside the 43 known. 7b9786fe7 and cccd66662 runs outstanding.
- OPEN, owner: whether to run the existing read-only recovery service once, to see if order lookups (cancelled ones above all) state id and market. It is a deployment, so not done.
- OPEN: 12-window test needs exact-SHA approval and a start time. Nothing deployed or armed.

## Update (2026-12-22 06:07Z) — d29090405 WITHDRAWN after owner review, replaced by 7b9786fe7
- Confirmed: one venue fill named by two ledger rows was charged zero loss. Fixed in 7b9786fe768957c10c5d83a750f3f071a7b2aae1 (signed); incomplete or contradictory evidence stays at gross.
- 11 historical windows on venue data alone: 0 verified, 11 unknown (logs keep a trimmed record).
- OPEN, owner: the deployed previous-window check (matched_no_row_evidence) has the same gap. Not changed; needs a decision.
- OPEN: full regression on 7b9786fe7. A 12-window test then needs exact-SHA approval and a start time. Nothing deployed or armed.

## Update (2026-12-22 05:58Z) — f694adf53 WITHDRAWN, replaced by d29090405
- Full regression on f694adf53: 5 new failures. The live image lacked the two new modules (startup crash); the proof call was reached with its switch off. Both fixed in d290904056d494237134240ba442da81d6696a90 (signed).
- Sample package rebuilt on d29090405: offline readiness and admission pass. Full regression running. Nothing deployed or armed.

## Update (2026-12-22 05:46Z) — hourly check
- Watchdog 05:46Z: 0 open orders, no halt, nothing submitted after expiry. BTC5m lane 05:41Z: cannot submit, transport disarmed, nothing pending settlement.
- Recorder: logging at 05:46Z. Full regression on f694adf53 still running. No new approval items.

## Update (2026-12-22 05:46Z) — loss-reservation study, accumulation attribution, next package (offline)
- Release under test f694adf53 (signed, on 10f19aa2c), branch dev/l5-btc5m-finished-loss-profit-keep-1797918000. Two new default-off switches. Not deployed. Lane stays DISARMED.
- Both campaigns match venue accounting exactly: +0.2464 and +0.2139, total +0.4603 over 11 windows.
- 221 steps in 8 windows were refused only because a finished window counted at gross. Limits unchanged by the fix.
- Accumulation net -0.0559. The profit-keep switch limits give-back; it is not evidence that accumulation is profitable.
- Sample 12-window package passes offline readiness and admission at unchanged size, with retained share 60% (75% fails admission: too small for a minimum purchase).
- OPEN: full regression on f694adf53 (running). A live test needs the owner's approval for the exact SHA and a start time.

## Update (2026-12-22 05:18Z) — twelve-window campaign COMPLETE; lane DISARMED
- 631b6c9a6: 7 of 12 windows traded, all 7 ledger-settled positive, +0.2139 net of fees. Account cross-check outstanding. Watchdog 05:17Z: 0 open orders, no halt, no late submissions. No rearm.
- Five windows without trades: mainly the 0.70 campaign loss room, because an unsettled earlier window is counted at gross cost. No previous-window sit-outs; retry patch 10f19aa2c would not have helped.
- Accumulation changed the result by -0.0511 against openings alone (+0.2650).
- Settlement-only grace worked (05:05Z settled after trading ended).
- AWAITING OWNER: whether to study, offline, counting a finished matched window at its proven worst case. Live use would need exact-SHA approval. No arming authority remains.

## Update (2026-12-22 04:46Z) — hourly check: BTC5m twelve-window campaign in progress on 631b6c9a6
- Seven windows started, all with preflight PASSED and transport armed; no previous-window sit-outs.
- Ledger-settled so far: 04:15Z +0.0402, 04:20Z +0.0350, 04:25Z +0.0224, 04:35Z +0.0152 (total +0.1128). 04:30Z no fills; 04:40Z no orders counted on the submission budget (reasons not yet established).
- Watchdog 04:44Z: 0 open orders, no halt, hard expiry 05:15Z. Disarm and verification scheduled 05:16Z. No rearm.
- Retry patch 10f19aa2c: full regression clean on one run (no id outside the 43 baseline). Not deployed.

## Update (2026-12-22 03:44Z) — BTC5m ARMED, twelve windows 04:15Z-05:10Z on 631b6c9a6
- Owner authorized in chat (own words, exact SHA). Staged disarmed 03:26Z, checks passed, armed 03:35Z. Trading hard expiry 05:15Z (lane + watchdog); envelope 05:30Z settlement only.
- Config and limits identical to the 02:30Z campaign; window count 12. Retry patch 10f19aa2c not included.
- AT EXPIRY: disarm variables, verify 0 open orders, settlements, no rearm.

## Update (2026-12-22 03:22Z) — campaign SETTLED in ledger; retry patch built; 12-window package prepared; lane DISARMED
- Owner-authorized disarmed redeploy of 631b6c9a6407b14f495bbc6b0cba2d438138ce6e booted 03:15:46Z and recorded the 02:55Z settlement. Four traded windows ledger-settled +0.2464 in total. 0 open orders, lane cannot submit. Independent fee/account cross-check outstanding.
- Retry patch: dev/l5-btc5m-prev-window-retry-1797908600 @ 10f19aa2c5ed550540e0df106a4696303fdb127c (signed), switch L5_BTC5M_PREV_WINDOW_READ_RETRY default OFF. 22 new tests; 147 passed with related suites. Full regression requested. NOT deployed.
- 12-window package prepared offline (pkg/live_12w, not committed): window count 6 -> 12 and envelope expiry +15 min for settlement only; all limits and the seven switches unchanged. Readiness READY for first/last window, refused after the campaign end; admission PASS.
- AWAITING OWNER: start time; release choice (631b6c9a6 as run, or 10f19aa2c with retry ON after regression, exact-SHA approval); then staging and live authorization as before.

## Update (2026-12-22 03:05Z) — CAMPAIGN COMPLETE; lane DISARMED; 0 open orders; results FILLED, NOT SETTLED
- Owner authorized in chat (own words, exact SHA) one six-window campaign on 631b6c9a6407b14f495bbc6b0cba2d438138ce6e. Armed by exact-commit deploy, booted 02:20Z; watchdog expiry 03:00Z.
- Four of six windows traded (02:30, 02:35, 02:40, 02:55Z), each closing positive on both outcomes on a filled basis; sum of worst-case figures +0.2464. Two windows (02:45, 02:50Z) sat out fail-closed because the previous window's venue settlement could not be read. One opening taker used (02:35Z). REPAIR not exercised.
- Disarmed at expiry: lane cannot submit, disarmed variables written, watchdog shows 0 open orders and no late submissions. No rearm.
- OPEN: settlement confirmation for all four traded windows; taker fee confirmation.

## Update (2026-12-22 02:08Z) — STAGED DISARMED on 631b6c9a6407b14f495bbc6b0cba2d438138ce6e; NOT ARMED
- Owner approved disarmed staging in chat with an explicit exception for the four pre-existing order-dependent test failures. Deployment 3deebbd9, booted 01:51Z, submission paused, shadow-only.
- Verified: effective config (move-from-fill on, patient wait 30, limits unchanged), six-window plan 02:30Z-02:55Z, preflight attempt PASSED with only disarmed/timing blockers, headroom 2.0395 (admission PASS), reservations, book feed (two windows passing), watchdog clean, recorder writing.
- Second full baseline run: exactly the 43 ids. Third candidate run in progress.
- AWAITING OWNER: live authorization for the six-window campaign (arming, watchdog hard expiry 03:00Z). No arming without it.

## Update (2026-12-22 01:45Z) — STAGING WITHHELD pending owner decision; nothing deployed; lane DISARMED
- Watchdog 01:44Z: open_orders 0, no halt, registries OK; hard expiry still the expired 2026-12-20T15:30Z value. Recorder 01:44Z: writing (278842 since restart), refused 0, 2.318 of 4 GiB, free 56.9 GB.
- The four extra failures in the confirming run fail in isolation on BASELINE 5e13a8e2c too (4 of 4, 3 runs) and on 631b6c9a6: pre-existing order-dependent tests in tests/test_l5_live_oneshot.py (#251 7933413934). Run 1's single extra (accum_measure) remains an unexplained non-reproducing one-off. Second full baseline run in progress.
- DECISION NEEDED FROM OWNER: does this meet the condition "no additional failures or errors against baseline" for disarmed staging of 631b6c9a6407b14f495bbc6b0cba2d438138ce6e? Staging must begin by about 02:05Z for 02:30Z, 02:20Z for 02:45Z. Package ready for both.

## Update (2026-12-22 01:44Z) — STAGING NOT DONE: owner's regression condition not met; nothing deployed; lane DISARMED
- Owner authorized disarmed staging of 631b6c9a6407b14f495bbc6b0cba2d438138ce6e conditional on a confirming regression with no additional failures or errors against baseline.
- Run 1: 43 baseline ids + 1 (accum_measure, opening send order). Run 2: 43 + 4 different ids, all in tests/test_l5_live_oneshot.py. Neither set reproduces alone (66 of 66 here, serial and 4 workers); files untouched by the patches. Baseline has only one full run, so its own flake rate is unmeasured.
- Package ready offline for 02:30Z and 02:45Z (pkg/live_631b, not committed): Campaign F lane set + 12 campaign-scoped keys + seven switches (payoff slots, keep-valid-resting, fill reassess, finish gap REPAIR, simul open, patient wait 30, move from fill). Readiness READY, admission PASS, limits unchanged (campaign halt 0.70, opening taker max loss 0.04, pair cap 1.15).
- Fee-inclusive exact-config trace: with the reference taker fee the opening starts at -0.015 to -0.025 and REPAIR finds no proven quote after the taker step.
- DECISION NEEDED FROM OWNER: wait for a clean run, or explicitly accept non-reproducing failures in untouched test files for disarmed staging of this exact SHA. Staging must begin by about 02:05Z for 02:30Z, 02:20Z for 02:45Z.

## Update (2026-12-22 01:13Z) — DRAFT approval package posted (#251 7932645464 reply); NOT VALID until regression on 631b6c9a6 is clean; nothing deployed; lane DISARMED
- Regression on 0719894fd: same 43 baseline ids plus one new: a 900 s hang in tests/test_l5_shared_reservation.py::TestConcurrentLanes (forked pool join). Not touched by the diff; passed 5 of 5 alone and with 3 workers here on 631b6c9a6. Not dismissed; 631b6c9a6 full run in progress since 01:10:57Z.
- Draft package: exact SHA 631b6c9a6; options A 02:00-02:25Z (expiry 02:30Z, staging approval by 01:30Z), B 02:15-02:40Z (02:45Z), C 02:30-02:55Z (03:00Z).
- Existing limits from the lane's 20 Dec boot echo, unchanged: open 0.50 per side, exposure 2.00, side 1.20, unmatched 0.80, window loss 0.80, account cap 7.50. Estimated maximum loss 4.80 for six windows (3.00 if the owner chooses the tighter 0.50 window cap).
- Taker scope: one opening-recovery order per window, pair cap 1.15, max loss 0.08. Separate approval.
- REPAIR vs ON cannot be attested by the running code before a balanced loss; proposed operator check: owner reads that one variable in the Railway dashboard after staging.
- Two separate owner approvals required (staging, then arming). Neither requested yet.

## Update (2026-12-22 01:03Z) — APPROVAL ITEMS BEING PREPARED, NOT READY; nothing deployed; lane DISARMED
- Candidate pinned: 631b6c9a6407b14f495bbc6b0cba2d438138ce6e (signed, verified). No Railway staged changes; lane on 2e76f9333, source branch dev/l5-btc5m-firstfill-fix, so the candidate branch cannot auto-deploy.
- Fee check: the enabled-path trace was fee-free. With the taker commission booked once (0.01 or 0.02), the controller floor after opening is -0.015 or -0.025 and the scripted repair finds no proven quote. Harness payoff helper excludes commission.
- L5_BTC5M_WW_FINISH_GAP is not yet a lane variable name. No in-service match/mismatch check exists; REPAIR vs ON cannot be told apart from the disarmed trace.
- Proposed (pending regression on 631b6c9a6): six windows 02:30-02:55Z, watchdog expiry 03:00Z; fallback 02:45-03:15Z. Needs two separate owner approvals for the exact SHA: (a) disarmed staging with the listed configuration, by about 02:00Z; (b) arming, including one opening taker order per window.
- Previous entry's time corrected from 01:10Z to 00:57Z.

## Update (2026-12-22 00:57Z) — no approval item ready yet; nothing deployed; lane DISARMED
- Depth fix applied unchanged: 631b6c9a6 on research/l5-btc5m-finish-gap-1797898200 (parent 0719894fd), signed, verified. 54 of 54 new-file tests; 395 passed, 1 xfailed with related suites. This is the proposed release candidate.
- Full regression: 0719894fd running, 631b6c9a6 queued. Exact-release parity not confirmed.
- Enabled-path trace (scripted, not live) posted on #251: losing opening, repair, partial fill, complement, repeat, ending +0.0020 on both outcomes.
- Blockers before an approval item for the six-window test: regression on 631b6c9a6; effective flags verifiable only by a disarmed staging that itself needs approval; separate opening-taker permission; watchdog expiry reset; fresh headroom; loss-opening budget, lot ceiling and cheap-ladder values not yet enumerated.
- Earliest realistic first window about 02:30Z if parity is clean and approval is prompt.

## Update (2026-12-22 00:55Z) — no approval item pending; nothing deployed; lane DISARMED
- Watchdog 00:45Z: open_orders 0, no halt, registries OK. Recorder 00:44Z: writing (191160 since restart), refused 0, 2.296 of 4 GiB, free 56.8 GB.
- Full regression, finish-gap 9141487bd vs 5e13a8e2c: 30606 passed / 29 failed / 14 errors vs 30591 / 29 / 14; identical 43 failing ids, +15 passes = the new tests (#251 7932034171). REPAIR 0719894fd full run in progress.
- Patient package: Dec 16 19:10Z logs still readable. Recovered so far from step and session records: accumulation arm ALL over 24 windows, adaptive completion arm B (budget 0.05, margin 0.002, dwell 20 s), max window loss 0.50, binding exposure 2.00, entry cap 2.00, submission budgets 960 each. Full environment not echoed in logs; searching the repository for the campaign document.
- Previous entry's time corrected from 00:50Z to 00:42Z.

## Update (2026-12-22 00:42Z) — no approval item pending; nothing deployed; lane DISARMED
- REPAIR follow-up applied unchanged: 0719894fd on research/l5-btc5m-finish-gap-1797898200 (parent 9141487bd), signed, verified. New tests 27 of 27; with related suites 383 passed, 1 xfailed.
- Full regression: 9141487bd vs 5e13a8e2c running in a separate session; 0719894fd queued behind it. Parity not confirmed yet.
- Guard question raised on #251 (7931955516): repair depth field pairs the opposite bid price with the opposite ask size.
- Six-window Patient-equivalent package (#251 7931848614): started. c7559a125 is an ancestor of deployed 2e76f9333, 100 commits and 26 src files behind (+8404/-213 lines). Effective Patient config not yet recovered.

## Update (2026-12-22 00:35Z) — no approval item pending; nothing deployed; lane DISARMED
- Owner patches applied unchanged on isolated signed research branches (diff checksums match the posted ones):
  - BTC5m finish-gap: 9141487bd on research/l5-btc5m-finish-gap-1797898200 (parent 5e13a8e2c). New tests 15 of 15; seven related suites 341 passed, 1 xfailed on both trees. Full regression running in a separate session; parity not yet confirmed.
  - Sports account audit: 63deb4f3f on research/sports-audit-integrity-1797898300 (parent a6d32227b). New tests 11 of 11; 60 sports files serial 1663 passed, 1 failed vs base 1652 passed, 1 failed, same id.
    - With exactly 3 parallel workers two loop-liveness tests fail on the patch only; cause not identified (ordering sensitivity is my inference).
- Not started: Dec 16 Patient reconstruction, C8 / Campaign F economics reconciliation, bounded validation proposal (#251 7930704226, 7930941081).

## Update (2026-12-21 23:45Z) — no approval item pending; no live proposal advanced; lane DISARMED
- Watchdog 23:44Z: open_orders 0, no halt, all three registries OK.
- Recorder 23:43Z (deployment e0897fd9 on 56b4d5c9f): free 56.6 GB, calibration 2.273 GiB of 4 GiB, written 96493 since the 22:53Z restart and rising, refused 0.
- No new owner comment on #251 since my 7930615486. No background agent running.
- Next focus stated by the owner (when an add is economically justified) not started: waiting for its scope, per "no further sweeps" and "keep scope fixed".

## Update (2026-12-21 23:43Z) — no approval item pending; no live proposal advanced; lane DISARMED
- Fixed 4 s post-add delay, 239 windows (research 5e13a8e2c, signed, verified; no src change). Modeled, simulated $0.04.
  - Settled sum: stop -6.44; B -7.65; B + 4 s delay -7.47 (+0.18 vs B, -1.03 vs stop). Unmatched side lost in 92 of 94.
  - Realised wait 5.0 to 9.9 s (median 7.6 s) because decisions sit on a 5 s grid. One value, no sweep.
- Timing corrected: book reach and prints separated. Campaign 8 sum below 1.00 at book reach 6 of 16 and at logged fill 6 of those 16: no aggregate improvement.
  - 4.2 s is lane loop cadence (about 5.5 s), not notification latency; no exchange fill timestamps in the fixture. Earlier claim withdrawn.
- Every accumulation rule tested in replay (B, three behind-bid variants, delay) loses to stopping after the opening.
- Owner's stated next focus: when accumulation is economically justified before committing capital. Not started.

## Update (2026-12-21 23:16Z) — no approval item pending; no live proposal advanced; lane DISARMED
- Behind-bid replay, 239 windows (research c07d53d4f, signed, verified; no src change). #251 7929967531. Modeled, simulated $0.04.
  - Settled sum: stop -6.44; B -7.65; adds 3 behind -8.05; complements 3 behind -7.24; both -7.52. No arm beats stop.
  - Unmatched side lost in 89 of 90, 54 of 57, 45 of 45 two-sided unequal windows. Controls reproduce exactly.
- Campaign 8 controls corrected (supersedes the earlier entry's table): 83 filled timed, 1 filled timing unknown, 41 canceled, 20 rejected.
  - 78 resting fills: THROUGH 61, TOUCH 17, NEITHER 0. Canceled 41: replay rule could falsely fill at most 17 (proven bound, to window end).
- Earlier 0.96/0.91/0.96 vs 208 of 208 comparison withdrawn (different moments). Like for like at complement placement: 9 of 19 below 1.00 live, 44 of 162 modeled.
  - Live, the logged fill came a median 4.2 s after first book reach; the replay acts at the instant of reach.
- Not checked: a replay arm with the live notification lag; queue position; partial fills.

## Update (2026-12-21 23:00Z) — no approval item pending; recorder export done; lane DISARMED
- Owner approved in chat one recorder-only deployment on 56b4d5c9fd546ac61f8cb58aa38c85b0aa9197ad. Done: deployment e0897fd9 SUCCESS 22:53:46Z; one variable changed (export window); no other service touched.
  - Recording resumed 22:53:45Z (gap under one minute), refused 0. Upload complete 22:55:31Z, 4 objects, 309,759 records. No second restart.
  - Three hourly files downloaded; sha256 equal to manifest and source. All 24 Campaign 8 windows covered.
- Campaign 8 orders vs recorded book (research 5011da902, 447b8ed5b; signed, verified). #251 7929561868.
  - 76 resting fills: top of book reached our price in 60, public print only in 16, neither in 0. Replay rule misses or delays 16 (21%).
  - 44 canceled controls: replay rule would fill at most 12 (upper bound; cancel times unknown). Errors in both directions.
  - 05:50 and 06:00: adds and complements rested 2 to 9 ticks behind the bid and filled as the market traded back through. 14 Dec was not more volatile than 12-13 Dec.
- Not shown: that quoting behind the bid is profitable (small sample; 7 of 7 unmatched adds lost); queue position; partial fills.

## Update (2026-12-21 22:50Z) — APPROVAL ITEM: recorder-only redeploy for the Campaign 8 calibration export; lane DISARMED
- Watchdog 22:49Z: open_orders 0, no halt, all three registries OK.
- Recorder 22:48Z: free 56.4 GB, calibration 2.248 GiB of 4 GiB, written 900412 rising, refused 0.
- Item: one recorder redeploy pinned to 56b4d5c9fd546ac61f8cb58aa38c85b0aa9197ad (dev/l5-recorder-export-c8, signed, verified; parent = deployed 0622700a0), plus one non-secret variable (the export window). Package: #251 7929276260.
  - Patch: 9 source lines; accepts exactly 2026-12-14T05Z/08Z with sources ["calib"]; every other new window or source refused; unset flag unchanged.
  - Recorder regression: baseline 348 passed / 3 failed; candidate 363 passed / 3 failed (same 3 ids; cause not investigated).
  - Cost: one restart, about 36 s recording gap last time. No second restart. No trading service involved.
  - Not deployed, no variable changed, no export run. Needs explicit owner approval for the exact SHA.
- Owner's earlier chat approval covered a read-only export; the redeploy path is a production change and is not covered by it.
- Completion pricing and complement findings: see 22:25Z entry below.

## Update (2026-12-21 22:25Z) — one owner decision open (14 Dec calibration export); no live proposal advanced; lane DISARMED
- Watchdog and recorder 21:51Z: clean (open_orders 0, no halt, registries OK; calibration 2.22 GiB of 4 GiB, refused 0).
- Complement trace per cycle, B arm (research 6d5881e9b, 4b820c7c1; signed, verified). #251 7927865439. Modeled.
  - 42 windows: 77 cycles, 42 closed (median 6 s), 35 unfinished; 34 of those end with the complement resting behind the best bid.
  - Wrapper re-price drop is minor: 8 decisions, re-entry median 5 s (38 across all 239 windows, 10 never re-entered).
  - Replay fill rule: in 208 of 208 cycles the add price plus the other side's best bid is at least 1.00 when the add fills.
- Completion pricing path and reconciliation (research 82b3eb11f, signed, verified; trace-only wrapper change, rerun identical). #251 7928200760.
  - Controller trace: locked high water present on all 1,081 unequal decisions; price equals the payoff cap on 1,035. The cap binds, not hysteresis or dwell.
  - 35 equal returns / 39 terminal gaps (incremental fills) vs 42 closed / 35 unfinished (whole holdings): 37 windows agree; the 5 differing are where the stop arm ends unequal.
- 14 Dec data: export bucket has no 14 Dec object. Recorder logs show continuous calibration writes 05:30-07:15Z; file completeness on the volume not verified. Order alignment not started.
- Owner decision open: a read-only export of the 14 Dec 05Z, 06Z and 07Z calibration hours. Not requested from the recorder, not attempted.
- Sports reward check 21:51Z (read-only): credited 25.10 (127 paid rows); accrued not credited 5.05 (93 skipped); unmatched cost 0 of the 12 cap; locked edge -1.1154. Lane paused, no positions.
- Not checked: fill-model parity with live; partial fills; any completion policy other than the current cap (owner: no cap relaxation).

## Update (2026-12-21 21:45Z) — no approval item pending; no live proposal advanced; lane DISARMED
- Watchdog 21:44Z: open_orders 0, no halt, all three registries OK.
- Recorder 21:44Z: free 56.2 GB, calibration 2.219 GiB of 4 GiB (about 23 MB/h), written 779963 rising, refused 0; raw parts 101, none deleted (21:40Z).
- Alternatives A and B (research 33d283959, signed, verified; no src change, owner's selector unchanged). #251 7927190643. Modeled replay at bid, 239 windows, simulated $0.04; not fill evidence.
  - Settled sum: baseline -7.84; stop -6.44; A -7.65; B -7.65. Both alternatives +0.19 vs baseline and -1.22 vs stop.
  - Windows with both payoffs positive: baseline 92, stop 86, A 87, B 119. Two-sided ending unequal: 133 / 5 / 38 / 92.
  - Owner keeps B as the research candidate (not a live candidate).
- Attribution of B minus stop in the 42 windows stop settles positive (research 004700c9e, signed, verified). #251 7927337302. Existing traces only.
  - -0.7023 = completed extra pairs +0.0836, terminal unmatched cost -0.7859; the unmatched side won in 0 of 39.
  - 71 of 115 extra fills were new adds from equal holdings admitted by the older selector logic under protected profit; fallback B opened no gap. In the 39 unmatched windows a light-side bid rested unfilled on 943 of 1,041 decisions.
  - Campaign 8 authenticated fills completed adds within 11-16 s (05:50, pair costs 0.90-0.94); the replay's complements rest for a median 204 s. Fill model remains unvalidated.
- Not checked: fill-model parity with live; why the resting light-side bid did not follow the book. No full regression for 33d283959 or 004700c9e (research and test files only).
- Repair allowance stays at zero outside research. No new owner comment on #251 since 21:31Z.

## Update (2026-12-21 20:45Z) — no approval item pending; lane DISARMED
- Watchdog 20:44Z: open_orders 0, no halt, all three registries OK.
- Recorder 20:44Z: free 55.9 GB, calibration 2.197 GiB of 4 GiB (about 23 MB/h), written 689344 rising, refused 0; raw parts 100, none deleted (20:39Z).
- Opposite-leg trace done (research 972ce8a22, signed, verified; no src, gate or limit change). #251 7924474384. Modeled replay, not fill evidence.
  - At bid, $0.04 arm: 90 charged-fill windows; 4 ended equal, 6 ended positive on both outcomes.
  - The controller proposed a gap-reducing bid on every unequal decision. Furthest stage: selector refused every one 75; rested unfilled 5; full fill 10; executor veto 0; no proposal 0.
  - 2,824 of 2,846 refusals were the selector's standalone test qty*(value-price) > fee. The value supplied (side mid less 0.02 haircut and adverse ticks) is below any bid at the bid by construction, although each first refused bid would have raised the floor (+0.012 to +0.040).
  - Hypothetical only: a refused quote that restores the pre-cycle floor existed and was reached by a recorded ask in 68 windows (both outcomes positive: 40); buying the gap at a recorded ask before 270 s restores it in 57 (positive: 33); neither in 17.
  - Not run: the replay with the standalone test waived for gap-reducing bids (a gate change; owner said none). Awaiting owner direction on #251; no new owner comment since 19:20Z.
- Repair allowance stays at zero outside research (owner, #251 7923740064).

## Update (2026-12-21 19:45Z) — no approval item pending; lane DISARMED
- Watchdog 19:44Z: open_orders 0, no halt, all three registries OK.
- Recorder 19:45Z: free 55.8 GB, calibration 2.174 GiB of 4 GiB (about 19 MB in 40 min), written 597374 rising, refused 0; raw parts 99, none deleted (19:39Z).
- Regressions (separate session, relayed, not re-run here), both posted on #251:
  - 904756d38 vs 757ab0d33 (7923500106): 29 failed / 14 errors on both, identical ids; +1 pass = the new test. The order-dependent failure did not reproduce on the baseline either, so the runs do not by themselves demonstrate the fix.
  - 7491a6e64 vs 904756d38 (7923871442): same 43 ids on both; +6 passes = the owner's selector tests. No src change in either step.
- Owner review of 9fbae2185 (#251 7923740064): repair allowance stays at zero outside research. Requested: trace the missing opposite leg in the at-bid $0.04 replay (no wider sweep, no gate change). In progress: same replay re-run with per-decision tracing.

## Update (2026-12-21 19:05Z) — no approval item pending; no live proposal advanced; lane DISARMED
- Watchdog 19:04Z: open_orders 0, no halt, all three registries OK.
- Recorder 19:04Z: free 56.4 GB, calibration 2,315,367,280 bytes (2.156 GiB of the 4 GiB cap), written 522452 rising, refused 0; raw parts 98, none deleted (18:39Z).
  - Correction: the "2.25 / 2.278 / 2.294 of 4 GiB" figures in earlier entries were decimal GB, not GiB. Usage is lower than stated, not higher.
- Portfolio selector and allowance sensitivity (research 9fbae2185, signed, verified; no src change vs 757ab0d33). #251 7922969794 and 7923277577. All figures modeled replay, not realized, and the fill model is not at parity with live.
  - The first three-arm figures (#251 7922654300, commit a4e73d32c) are SUPERSEDED: the wrapper passed a negative peak to the selector, and ladder-rung orders bypassed the filter. Both corrected; negative-floor tests added.
  - 239 windows, settled sum, default / at bid: unchanged -12.16 / -9.78; stop after initial purchases -8.88 / -6.44; selector at $0 -9.04 / -6.93; $0.01 same as $0; $0.02 -9.10 / -6.97; $0.04 -10.14 / -7.84.
  - No allowance improves on stopping after the initial purchases. At $0.04, 3 of 114 (default) and 6 of 117 (at bid) initially losing pairs end positive on both outcomes; 85 / 84 repairs fail.
  - Allowances are simulation sensitivity values only, not approved live limits. Exploratory on 239 windows; no tuning.
- Not checked: fill-model parity with live fills (needs 14 Dec 05-07Z calibration hours from the recorder volume); why each repair failed; executor restart inside replay.
- Regression 904756d38 vs 757ab0d33 (separate session, relayed, not re-run here): full run 29 failed / 14 errors / 146 skipped on both trees with identical ids; candidate has one extra pass matching the one new test; 2 of 4 repeat runs clean at last report (18:34Z), rest unreported. Final report and the 7491a6e64 comparison requested again at 19:05Z; pending.

## Update (2026-12-21 18:45Z) — no approval item pending; lane DISARMED
- Watchdog 18:16Z: open_orders 0, no halt, all three registries OK.
- Recorder 18:15Z: free 56.2 GB, calibration 2.294 of 4 GiB, written 441482 rising, refused 0; raw parts 97, none deleted (17:38Z).
- Research fc4ebb46a (signed, verified; analysis only, no src change vs 757ab0d33), posted on #251 as 7922345213:
  - Trace of 13 Dec 14:35Z and 02:40Z: one small add raised the gap above 0.50, and the full-gap crossing was refused by the 0.04 loss cap (LOSS_ABOVE_MAX). Not a cancellation delay.
  - Tape replay corrected to show no book before the first receipt: all 239 windows impacted. Combined minus recovery flips sign in both openings (default +0.307 to -0.053; at bid -0.092 to +0.405). Not distinguishable from timing noise. Modeled, not realized.
- Export coverage (logs only): calibration was being written during Campaign 8 (14 Dec 05:35-07:10Z); none exists for Campaign F (20 Dec, cap full). Raw hourly parts are kept from 17 Dec 17Z; their content is not verified.
- Pending: regression of 904756d38 vs 757ab0d33 (separate session); fill-model parity with live fills.

## Update (2026-12-21 17:45Z) — no approval item pending; export approved by owner; lane DISARMED
- Watchdog 17:44Z: open_orders 0, no halt, all three registries OK.
- Recorder 17:44Z: free 55.74 GB, calibration written 380314 rising, refused 0; raw parts 97, none deleted (17:38Z).
- Calibration cap: 2.278 of 4 GiB used, growing about 27 MB/h measured over the last hour, so roughly 3 days to the cap at this rate.
- Owner approved a one-time read-only export of public calibration data (no restart, deployment or config change). Not executable from the research environment (no SSH route); owner has Mac commands. Bucket l5-calib-export-tmp already holds a checksummed export for 12 Dec 19:00Z-13 Dec 15:00Z; download not yet done. Research environment network now allows t3.storageapi.dev (owner approved on the card).
- Campaign 8 attribution from authenticated fills (1c700f2a1, analysis only): post-pair +0.1262 = 12 completed extra pairs +0.3152 locked, 7 unmatched adds -0.1890 (all lost); 3 one-sided openings -0.4510.
- Regressions (relayed, not re-run here): 8a3994e32 vs bbeea31e1 and 757ab0d33 vs 8a3994e32 each show only the two simultaneous-opening tests failing intermittently under parallel runs; all other ids identical.
- Owner's test-only patch integrated unchanged as 904756d38 (signed, verified; no src change vs 757ab0d33). Targeted suites 51 passed, 1 xfailed, serial and 4x parallel. Full regression vs 757ab0d33 running in a separate session; pending.
- Next offline: download the 12-13 Dec export; fill-opportunity frequency for add-then-complete; same split on Campaign F.

## Update (2026-12-21 16:50Z) — ONE approval item: read-only copy of recorder calibration files; feature freeze; lane DISARMED
- Watchdog 16:49Z: open_orders 0, no halt, all three registries OK.
- Recorder 16:45Z: free 55.91 GB, calibration written 274964 rising, refused 0, 2.25 of 4 GiB cap used; raw parts 96, none deleted (16:38Z).
- Owner decisions today: lost-acknowledgment work stopped at 757ab0d33 (attribute matching diagnostic-only, OFF for live use; an unresolved order halts until manually reconciled). No further controller development.
- Research branch research/l5-btc5m-combined-1797863049: 757ab0d33 is the code candidate; af87cdebf and a1e4a5b47 add analysis only (signed, verified).
- Per-order attribution (modeled, not fill evidence): every filled add was admitted under LIGHT_ABOVE_CAP; the LOSS_ABOVE_MAX add never filled; PAIR_ABOVE_CEILING_ALL_IN adds only on recorded 15:15/15:20, none filled. Late reversal equals no reversal (no crossing sent).
- BLOCKED: recorded-trade check (#251 7919481865). Public trade/depth rows exist only on the recorder volume; no export path; venue serves no historical prints.
- APPROVAL ITEM 1: one-time read-only copy of calib/btc5m_*.jsonl (public market data only) from the recorder volume to the research environment. Not attempted.
- Regressions pending: 8a3994e32 vs bbeea31e1 (session status mentions a candidate-only failure being rerun; unconfirmed) and 757ab0d33 vs 8a3994e32.
- Calibration cap: 2.25 of 4 GiB used. Byte growth rate not measured this hour (rows grow about 92,000/h); next check-in records bytes to estimate when the cap is reached. Writes stop at the cap (raw tape unaffected).

## Update (2026-12-21 15:45Z) — bbeea31e1 regression clean against parent; no approval item; lane DISARMED
- Watchdog 15:44Z: open_orders 0, no halt, all three registries OK.
- Recorder 15:44Z: free 56.10 GB, written 170487 rising, refused 0; raw parts 95, none deleted (15:38Z).
- Regression bbeea31e1 vs ef453ada7 (separate session, one run each): 67 failed ids and skips identical; one candidate-only collection error in an unchanged file (missing git object in the shallow clone), passes on re-run; 26 new tests pass. #251 comment 7916542546.
- That container shows 67 failed / 26 errors on the parent against 31 / 14 in the earlier session; same on both commits, cause not investigated.
- Uncertain crossing POST: ledger row stays UNCERTAIN to window end while the simulated venue filled, in recovery alone and combined alike (pre-existing). Harness limit or executor gap not yet established.
- Still open: off-volume archive; fill-model calibration against recorded trades; owner view on adds during NO_CROSS.

## Update (2026-12-21 14:45Z) — combined-mode research candidate bbeea31e1 posted; no approval item; lane DISARMED
- Watchdog 14:44Z: open_orders 0, no halt, all three registries OK.
- Recorder 14:44Z: free 56.49 GB, written 91050 rising, refused 0; raw parts 94, none deleted (14:38Z).
- Regression ef453ada7 vs 2e848c484: identical failing ids on the confirming run; the 99 data-dependent tests pass with the original datasets.
- Combined accumulation + recovery (owner directive #251 7915271829): research/l5-btc5m-combined-1797863049 bbeea31e1 (signed, parent ef453ada7), flag L5_BTC5M_WW_COMBINED_ACCUM_RECOVERY default OFF. New tests 26 passed; neighbouring suites 329 passed. Report: #251 comment 7915678764.
- Modeled only: benefit on one scripted reversal path at zero fee; UP payoff below recovery alone under a flat simulated fee; worse worst case without reversal; no difference on the three recorded windows.
- Full regression bbeea31e1 vs ef453ada7 running in a separate cloud session (started 14:36Z); result pending.
- Still open: off-volume archive; fill-model calibration against recorded trades.

## Update (2026-12-21 13:45Z) — recorder volume 50 -> 100 GB APPLIED (owner approved); no approval item; lane DISARMED
- Cause of the free-space fall: the raw websocket tape (uncompressed hourly parts gzipped ~3 h later). Its sweeper deletes oldest parts below 7 GiB free; it deleted 8 parts of 17 Dec on 20 Dec.
- Resize applied 13:37Z. Deviation: the recorder restarted (7f6330db removed, cb1ce2cd SUCCESS, same commit 0622700a0); capture gap about 36 s.
- Recorder 13:43Z: free 56.75 GB, written rising, refused 0; raw parts 93, none deleted; thresholds and cap unchanged.
- Watchdog 13:44Z: open_orders 0, no halt, all three registries OK. No other service redeployed.
- Candidate ef453ada7: pre-pair accumulation and opening taker recovery are mutually exclusive by construction (execution.py:11259); prepair tests 28 passed. Regression passing would certify two separate modes only.
- Exact-SHA regression ef453ada7 vs 2e848c484 running in a separate cloud session (started 13:31Z); result pending.
- Still open: off-volume archive (about three weeks of headroom at ~2.2 GB/day).

## Update (2026-12-21 12:45Z) — no approval item; lane DISARMED; recorder free space to watch
- Watchdog 12:43Z: open_orders 0, no halt, managed sports lane OK, all three registries OK.
- Recorder 12:43Z: written 39743 and rising, refused 0, calibration bytes 2,157,998,403 of 4,294,967,296.
- Recorder free space 7.89 GB (8.41 GB at 12:17Z, 8.16 GB at 12:31Z); floor 5.37 GB. Earlier today it fell and recovered (9.40 GB 04:00Z, 8.35 GB 09:00Z). Cause of the fall not established; nothing changed. Re-check next hour.
- Daily sports report: rewards credited 25.10 (unchanged); book-settled -64.41 over 247 markets (not venue-audited); no fills in 24h; submission locked since the 8 Dec window end.

## Update (2026-12-21 12:17Z) — recorder restore APPLIED (owner approved); lane DISARMED
- Owner approved in session. Set PMUS_BTC5M_CALIB_MAX_BYTES=4294967296 on pmus-ws-evidence-recorder only; redeployed the existing build. New deployment 7f6330db, same SHA 0622700a0.
- Verified 12:13-12:16Z: max_bytes 4294967296, written advancing, refused 0, free 8.41 GB above the 5.37 GB floor. No other service redeployed. Watchdog 12:16Z: open_orders 0, no halt, registries OK.
- Watch: free space was falling ~17 MB/min from other writers in the first minutes (buffer ~0.9 GB above floor after the cap fills). Re-check next hour. Record timestamps not directly verified.
- No approval item pending.

## Update (2026-12-21 11:45Z) — no change; lane DISARMED
- Watchdog 11:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Still PENDING OWNER APPROVAL: recorder cap 4 GiB on the same SHA 0622700a0 (#251 comment 7901130232).

## Update (2026-12-21 10:45Z) — no change; lane DISARMED
- Watchdog 10:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Still PENDING OWNER APPROVAL: recorder cap 4 GiB on the same SHA 0622700a0 (#251 comment 7901130232).

## Update (2026-12-21 09:45Z) — no change; lane DISARMED
- Watchdog 09:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Still PENDING OWNER APPROVAL: recorder cap 4 GiB on the same SHA 0622700a0 (#251 comment 7901130232).

## Update (2026-12-21 08:45Z) — no change; lane DISARMED
- Watchdog 08:45Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Still PENDING OWNER APPROVAL: recorder cap 4 GiB on the same SHA 0622700a0 (#251 comment 7901130232).

## Update (2026-12-21 07:45Z) — no change; lane DISARMED
- Watchdog 07:45Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Still PENDING OWNER APPROVAL: recorder cap 4 GiB on the same SHA 0622700a0 (#251 comment 7901130232).

## Update (2026-12-21 06:45Z) — no change; lane DISARMED
- Watchdog 06:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Still PENDING OWNER APPROVAL: recorder cap 4 GiB on the same SHA 0622700a0 (#251 comment 7901130232).

## Update (2026-12-21 05:45Z) — no change; lane DISARMED
- Watchdog 05:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Still PENDING OWNER APPROVAL: recorder cap 4 GiB on the same SHA 0622700a0 (#251 comment 7901130232). Nothing else pending.

## Update (2026-12-21 04:45Z) — recorder restore package awaiting owner approval; lane DISARMED
- Watchdog 04:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- PENDING OWNER APPROVAL (recorder only, not trading): set PMUS_BTC5M_CALIB_MAX_BYTES=4294967296 on pmus-ws-evidence-recorder. This redeploys the same SHA 0622700a0. About +2.15 GB, ~1.3 days at 1.67 GB/day; the 5 GiB free-space floor is kept. Package: #251 comment 7901130232.
- C8 trace validation: reproducible (24 windows x 4 runs identical), but the replay does not reproduce historical economics (-2.21 floor vs +0.97 settled). The three-window divergence points to fill modelling. Further simulator tuning was stopped by owner direction.
- Full regression still pending (disk).

## Update (2026-12-21 03:45Z) — C8 audit work; lane DISARMED
- Watchdog 03:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Signed test-only research commits:
  - 70613a9e9 (C8 action audit, 26 passed);
  - f6692d108 (rejected-opening injection). Flaky here: 18-25 of 25 pass across runs; the end-of-window resting-order check fails nondeterministically. Reported on #251.
- C8 trace: the six rejected openings were rejected at insert, with no reason logged. The executor re-quoted within 9.4-12.9 s; my earlier "window-end detection" claim is withdrawn. 06:10 loss: the opposite UP bid was left 23c behind.
- Next, offline: make the replay deterministic, then test synchronized repricing. No approval item pending.

## Update (2026-12-21 02:45Z) — signed replacements and pre-pair patch on research branches; lane DISARMED
- Watchdog 02:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Signed replacements, GitHub Verified, trees identical to the originals:
  - research/l5-btc5m-campaign-f-signed-1797819854 (tip 839520713);
  - research/l5-recorder-recount-signed-1797819854 (b26b8b8e8).
- Pre-pair patch (default-off) on research/l5-btc5m-prepair-signed-1797820669: bcfb90b13 (implementation), 16105a9e2 (24-window test). Both Verified; trees match the owner's expected trees. 130 focused tests passed, 0 skipped.
- Full regression deferred (low disk; needs a history-complete checkout). C8 sim: pre-pair ON worsens the worst-case floor sum; not proposed. No approval item pending.

## Update (2026-12-21 01:45Z) — opening-cap sweep reported; lane DISARMED
- Watchdog 01:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Opening-cap sweep (other session, simulated): existing -0.1519; extension -0.1149; cap 0.20 -0.1149; 0.10 -0.0688; 0.04 -0.0199. None profitable; smaller caps also shrink the completed windows. Next: recovery re-pricing during a pending cancel, tested together with the cap.
- Open: three unsigned research commits; signed cherry-picks offered to the owner, not yet done. Recorder redeploy needs owner confirmation. No approval item pending.

## Update (2026-12-21 00:45Z) — no change; lane DISARMED
- Watchdog 00:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Open items unchanged: three unsigned research commits need re-signing; recorder redeploy needs owner confirmation. No approval item pending.

## Update (2026-12-20 23:45Z) — no change; lane DISARMED
- Watchdog 23:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Open items unchanged from 22:45Z: three unsigned research commits need re-signing; recorder redeploy needs owner confirmation. No approval item pending.

## Update (2026-12-20 22:45Z) — Campaign F reconciled; corrected replay; lane DISARMED
- Watchdog 22:44Z: open_orders 0, no halt, all registries OK. No live action, deployment or limit change.
- Campaign F settled per the executor ledger: -$0.1636. Four completed windows +$0.1064; two stranded openings -$0.27. Independent account-statement check outstanding.
- Corrected replay (phantom fills, look-ahead and stale-tail fixes): existing -0.1519; selection+extension -0.1149; AT BID+extension -0.4130. These supersede the 20:45Z figures. Simulated only.
- Unsigned commits awaiting re-signing: 84a77e887, a662dbf81, dcb0547f6. dcb0547f6 changes src/pmus_btc5m_calib_capture.py, so redeploying the recorder needs owner confirmation.
- Next, offline: re-price recovery during a pending cancel (other session's branch). No approval item pending.

## Update (2026-12-20 21:45Z) — 20:45Z candidate figures in doubt; lane DISARMED
- Per owner relay (~21:00Z): BTC5m DISARMED on 2e76f9333, 0 open orders. No live action, deployment or limit change.
- Commit 84a77e887 (research branch, test-only) removes phantom inside-spread fills from the queue harness. GitHub reports it UNSIGNED; it needs re-signing before it is accepted.
- The 20:45Z candidate figures (+0.0832 independent, +64.8%, robust to queue alpha) depended on those fills. Treat them as unconfirmed until the corrected harness is rerun. AT BID's rejection stands.
- No approval item is pending. Next, offline only: rerun 6 windows x 3 arms x 4 alphas on the corrected harness, run the full regression, correct #251/#259.

## Update (2026-12-20 20:45Z) — queue-aware harness delivered; AT BID not included; lane DISARMED
- Lane remains DISARMED; no live action, deployment or limit change.
- Queue harness a8863cd93 (test-only; src = 855067fbb). Regression: no new failures (only the known low-disk environmental test).
- Candidate for owner decision: 855067fbb with PROFIT_INTERVAL + EXTEND ON (independent windows +0.0832 vs +0.0505 sim, robust to queue alpha 0.5-2). Simulated only, not realized.
- AT BID + selection + extension: worse (-0.0115 independent). Not proposed. Both-legs-at-bid needs a pair ceiling >= 0.99; the 0.98 ceiling is unchanged.
- Needed: owner approval of an exact SHA for a bounded probe; settlement audit. Optional: free the recorder's calibration capture (ops change, not made).

## Update (2026-12-20 19:45Z) — research sizing delivered (default-off); WAIT_S=0 withdrawn; lane DISARMED
- Watchdog 19:45Z: open_orders 0, no halt, all registries OK. Lane DISARMED since Campaign F (15:32Z). No live action taken.
- Research branch `research/l5-btc5m-winwin-sizing` e92226f28 (signed): default-off worst-outcome completion quantity selection (owner $5 -> $5.75 -> $8 sequence exact) and opening worst-case sizing. Duplicate reserve removed (existing PCT 0.5 retention covers it; 0 reserve violations at every executor step). Full regression: no new failures vs the 45-name base (one disk-space test fails on frozen 2e848c484 too: environmental).
- Opening cap = smaller exposure only (matched plain size reproduces 15:15/15:20 exactly). WAIT_S=0 recommendation WITHDRAWN (-0.0676 on 8 openings; -0.0439 at 15:00).
- Pending owner decisions: none ready for approval. Next: independent-window replays, venue-settled evidence. Details: #259 comment 7893319374.

## Update (2026-12-20 18:45Z) — stranded-opening findings; owner decision pending; lane DISARMED

- Two-sided accumulation audit (`l5_durable/acc2s/`): whole-cycle loss −$0.0135 (the isolated −$0.114 overstated it). No change supported.
- Stranded openings (00:50 −0.325, 15:15 −0.125, 15:20 −0.145; −$0.595) are the bottleneck. In 15:15 and 15:20 the missing side never got cheaper than at the first check (0.79→≥0.82, 0.72→≥0.77), and the held side went to about 0.01–0.02. The averaging-down restriction (`l5_btc5m_controller.py`, stop_adding_below_cost / heavy_underdog) blocked adds that would have deepened both losses.
- Immediate full recovery (existing `L5_BTC5M_WW_OPEN_TAKER_WAIT_S`=0, no code) over 8 openings: net −$0.068; worst case capped at $0.04/window. Break-even stranding rate about 30% (observed 2/8 to 3/9). See `l5_durable/strand_decision/DECISION.md`.
- **OWNER DECISION PENDING:** keep WAIT_S=30 (keep 15:00-style margins, accept the trending-market tail) or a bounded six-window measurement on approved release 2e76f9333 with WAIT_S=0. No new code; no limit changes. The frozen candidate 2e848c484 is unchanged.

## Update (2026-12-20 18:30Z) — final integrated candidate 2e848c484; causal ladder shows no economic effect; lane DISARMED

- Signed integrated branch `dev/l5-btc5m-f1500-integrated`, head **2e848c484a7708e2057605bce2c3f24e3203d38c**. It adds the owner's boundary safeguards (venue minimum; no asym growth after causal admission; neither reachable in the approved config) and the session-level gap differential test. Full regression: 30319 passed; failures are the 45-name baseline only.
- 74-order replay (`l5_durable/gapreplay/`, pinned 9a8222de7, only CAUSAL_LADDER toggled): with the flag OFF it reproduces all 26 recorded ladder orders exactly. With it ON: 0 blocked, 1 reduced (04:35z, unfilled), 25 unchanged. Direct attribution $0.0000; 15:00 unchanged. Of the −$0.140 excess-fill net, −$0.114 is from ACCUM_2S (outside the flag) and −$0.026 is ladder excess that the rule re-admits. Bounded: per-step fits, surplus anchor and cancel-in-flight are not logged.
- Partial protection 25%: unproven (see the earlier entry); keep it OFF.
- **No campaign proposed:** no new switch has shown an economic effect. Open economic problems are stranded openings and ACCUM_2S excess adds.

## Update (2026-12-20 17:45Z) — integrated candidate verified (offline); lane still DISARMED

- Signed integrated branch `dev/l5-btc5m-f1500-integrated`, head **ba016384ba343cd33074a002c90f84d78eba2da1**: validated candidate 3329892566 (runtime arm, asym floor budget), plus the owner's opening-recovery and causal-ladder commits (re-signed, same code), plus an executor-level integrated accumulation test.
- Full regression on ba016384b: 30316 passed; failures are the 45-name baseline only. The one ordering flake seen on 3b56c4ec4 (`test_accum_measure ... [RuntimeError]`) passed on its own 3/3 and did not recur.
- New switches, all default OFF: `L5_BTC5M_CAUSAL_LADDER`, `L5_BTC5M_FB_PROTECT_PCT`, `L5_BTC5M_FB_LOCKIN_RECHECK`, plus the earlier runtime-arm and asym switches.
- Evidence: the causal ladder admits all 8 of 15:00's ladder orders. In the executor-level simulated scenario it behaves identically to OFF, so its distinctive effect is untested there. Partial protection at 25% across 8 historical openings: anchored net −0.008..+0.023, unbounded range −0.93..+0.93; it also cancels the maker before pricing the hedge, and the price worsened in 6/8. Not proven; keep it OFF.
- **No campaign proposed yet:** none of the new switches has demonstrated economics. Any campaign needs the owner's explicit approval for an exact SHA and settings.

## Update (2026-12-20 16:45Z) — opening-recovery candidate verified (offline); lane still DISARMED

- Signed candidate branch `dev/l5-btc5m-lockin-recheck-signed`, head **25bd6242b7af476b6994811ca65bd70d82c67dde** (based on the running release 2e76f9333). It contains the owner's 10 commits from `dev/l5-btc5m-confirmed-lockin-recheck` (e04826d99), re-signed with the same tree, plus a one-line fix so the transport-isolation safety test passes again (`D(t).quantize`, same value). GitHub shows every commit as verified.
- Full regression: 30171 passed; failures are the 45-name baseline only (31 failed, 14 errors); nothing new. Targeted tests: 27 passed.
- New switches, all default OFF: `L5_BTC5M_FB_PROTECT_PCT` (25/50/75, one-shot partial taker protection) and `L5_BTC5M_FB_LOCKIN_RECHECK` (re-check lock-in after a confirmed cancel). Partial protection also fires in a state like 15:00's opening (at 25% about −$0.02 on 1500, about +$0.02–0.04 each on 1515/1520). The re-check would not have changed any F window at lock-in 0.00.
- **Not approved for deployment.** Using it live requires the owner's explicit approval for this exact SHA and the campaign settings. No campaign until reviewed. No limit changes.

## Update (2026-12-20 15:45Z) — Campaign F COMPLETE, lane DISARMED

- F (15:00–15:30Z, lane 2e76f9333, settings 3630594b): **−$0.1636** on the venue/publisher day result (+0.0356 → −0.128), which equals the sum of the six window results: 1500 +0.0494, 1505 +0.047, 1510 −0.005, 1515 −0.125 (stranded), 1520 −0.145 (stranded), 1525 +0.015. E+F = +0.0269.
- Disarm deploy SUCCESS on 2e76f9333 at 15:32Z; watchdog 0 open orders, nothing submitted after 15:30. No rearm.
- Forensics (offline, `l5_durable/ww5_1500/forensics/REPORT.md`): in 1515/1520/1525 a taker completion inside the existing limits was available at the first check after the opening fill and was refused as WAIT_TRIGGER (wait 30 s / move 20 ticks not met; lock-in 0.00 not met). 1520 also lost its cross while waiting about 4 s for the cancel to confirm. 1500 waited under the same conditions and then got a 0.89 maker pair, so the logged state does not separate 1500 from the failures.
- **OWNER DECISION PENDING:** which default-off candidate change to build: (a) cross immediately when the plan fits the existing limits, (b) re-check immediately after a confirmed cancel, or (c) both as separate switches. No campaign until reviewed. No limit changes proposed.

## Update (2026-12-20 02:56Z)

- Package prepared (not applied): lane 2e76f9333b5333f6b2f7bcc92b030aad2125e6dd (signed), shared service c1b19c264b6b5a39ccd2fa528b234cd2088078e5 unchanged. Campaigns btc5m-ww4-20261220-0330z and -0430z, 6 windows each. Vars identical to the 0030 package except campaign-scoped keys plus L5_BTC5M_ORDER_READ_RETRY=ON and L5_BTC5M_FB_LOCKIN_TRIGGER=0.00. Admission PASS at 1.8501; readiness READY at window start.
- Headroom (publisher 01:02Z): realized lifetime -101.9799 (Campaign A -0.3174 booked, matches lane), conservative -102.1399, lifetime headroom 1.8601, binding 1.8501, RESERVED with only the allowlisted 0150z item.
- dynamic_sizing: L5_BTC5M_DYNAMIC_SIZING=OFF by package config (separate from DYNAMIC_ACCUM=ON). Cheap ladder: needs min(UP,DOWN) >= open threshold 0.5; most steps OPENING_NOT_ESTABLISHED / LATE_PHASE; it did admit 17 times (OK / OK_WHOLE_POSITION_REBALANCE). Speculative surplus adds fail closed (p_edge_validated=0). The reversal counter and surplus decisions are not emitted in STEP.
- PENDING OWNER: approval deadline 03:00Z for A (03:30Z), 04:00Z for B (04:30Z).

## Update (2026-12-20 01:45Z)

- Offline fixes pushed on dev/l5-btc5m-firstfill-fix: 9cd097834 (code; regression run here) and 2e76f9333 (report only). Both signed. Targeted 17/17 pass (re-verified); full regression 45 names = baseline.
- L5_BTC5M_ORDER_READ_RETRY=ON (default off): bounded read-only retry of the post-submit order read (0.25/0.5/1.0 s); the same failure hit 4 of 6 windows, fills always booked on the next read.
- L5_BTC5M_FB_LOCKIN_TRIGGER=0.00 (default off): existing fallback may fire at break-even or better before its timer; caps/allowance/deadline unchanged. Only 0050 would have changed.
- Findings: dynamic_sizing never active; the opening is gated 30-50 s per window by the previous window's settlement booking (safety gate, not changed).
- PENDING OWNER: approve deploying lane 2e76f9333 disarmed with both flags + the earlier taker firing, then campaign times. Production disarmed on de1997b.

## Update (2026-12-20 01:20Z)

- OWNER APPROVED: campaigns A 00:30Z / B 01:30Z on lane de1997b + publisher c1b19c2. A armed 00:10Z (preflight ARM_OK), ran 00:30-01:00Z; lane self-disarmed at expiry 01:00:10Z, disarm vars applied; watchdog 0 open orders, nothing submitted after expiry.
- Campaign A venue-confirmed fills per window (arithmetic on own-index outcomes, only 0030 venue-verified; NOT realized until credited): 0030 +0.004, 0035 +0.010, 0040 +0.0175, 0045 -0.0139, 0050 -0.325 (stranded UP-only), 0055 -0.010. Total about -0.317. Fees 0.03.
- Issues: 0030 fallback order ORDER_READ_FAILED:HTTPError -> ledger halted for the window; 0050 opening stranded one-sided.
- Campaign B SKIPPED by owner decision (01:30Z).
- Offline fix underway on dev/l5-btc5m-firstfill-fix (from de1997b): stranded-opening recovery, first-fill trigger, order-read retry. No deploy/arm/taker/limit change without separate approval.

## Update (2026-12-19 23:50Z)

- OWNER APPROVED (chat): lane de1997b, publisher c1b19c2, ceiling 102 -> 104, campaigns A 22:30Z and B 23:00Z (conditional).
- Deployed: publisher c1b19c2 at 104 (SUCCESS 21:28Z); lane de1997b disarmed. Preflight passed only after 22:14Z, once the publisher completed its first journal pass (venue throttling until then): headroom ARM_OK (lifetime 2.1775, binding 2.1675), RESERVED with only the allowlisted 0150z item, VA OK at 104, watchdog ARM_OK, 3 registries OK, 0 open orders.
- Campaign A: armed 22:29Z, deploy finished 22:35Z -> lane refused CAMPAIGN_ALREADY_STARTED; disarmed. Campaign B: preflight ARM_OK 22:37Z, but the arm call was delayed to 23:03Z by a session restart -> refused CAMPAIGN_ALREADY_STARTED; disarmed. No orders, no fills, no P&L in either.
- State: lane disarmed on de1997b, publisher on c1b19c2 with ceiling 104, watchdog expiry 23:30Z (passed).
- PENDING OWNER: new start times for A/B on the same SHAs. Arm at least 15 min before start (deploy takes ~5-6 min).
- Sports reward check: no REWARD_CHECK line in the last 24h on pmus-spring-l5-probe (only ACCOUNT_AUDIT). Book-settled -64.41 over 247 markets (not venue-audited); rebates credited 0.

## Update (2026-12-19 20:55Z)

- OWNER APPROVED (chat, ~20:10Z): 4c1074c for campaigns A 21:00-21:30Z and B 21:30-22:00Z; ceiling 102 -> 104 conditional on verifying 102 (verified from lane boot logs).
- Executed: publisher ceiling set 104 (deploy SUCCESS 20:44Z); lane 4c1074c deployed disarmed with campaign A vars (SUCCESS 20:45Z). Fresh preflight REFUSED: PREARM_HEADROOM ACCOUNT_SNAPSHOT:HASH_MISMATCH. Not armed, no orders.
- Cause: AUTHORIZED_CEILING_USD = 102 hard-coded in src/l5_venue_authoritative.py (lane 4c1074c and publisher 7e398997); any ceiling above 102 is refused. Raising it is a code change needing a new SHA, regression and separate approval.
- Reverted publisher ceiling to 102 (redeploying). Campaign A skipped (missed start); B blocked. Watchdog: 0 open orders, 3 registries OK.
- PENDING OWNER: approve an offline code change raising AUTHORIZED_CEILING_USD 102 -> 104 in lane and publisher.

## Update (2026-12-19 19:45Z)

- 4c1074c09 full regression: 45 failure/error names = baseline (R06 PASS).
- Package for 4c1074c BLOCKED: conservative lifetime headroom ~0.1775 after WW2 (0.7075 - 0.530, arithmetic). Admission preflight FAIL at 0.1775 (CAMPAIGN_CAP_EXCEEDS_CONSERVATIVE_HEADROOM), PASS at 0.7075. Any campaign needs an owner decision on the lifetime loss limit (a limit change).
- PENDING OWNER: lifetime loss limit decision; separately, whether first-fill taker (existing 0.08/0.04 caps) is wanted. Production disarmed on 131121f6f.

## Update (2026-12-19 18:45Z)

- r9 4c1074c09 (signed, pushed): R03 executor lifecycle tests (rejection, restart with resting orders, fill during cancel, uncertain status), S10 reconciliation tests, offline first-fill taker hook (default off, existing 0.08/0.04 caps and permission). Switch-off parity 17/17 vs R10b f0c6fab21 and 131121f6f. 453 targeted pass.
- 82164b276 full regression: 45 failure/error names = baseline. Full regression on 4c1074c09 running.
- Accumulation economics negative in replay (adverse selection on falling side). No approval requested. Production disarmed on 131121f6f.

## Update (2026-12-19 16:45Z)

- r8 82164b276 (signed, pushed): owner four-step example test. Step 3 refused by default STRICT retention (DI.set_ok); admitted only by existing default-off SPLIT_BUDGET. Replay with SPLIT_BUDGET 0.20: -0.50 OPT [-0.80,-0.24] / -0.41 PES [-0.64,-0.21]; recommend keep off.
- Full regression on 82164b276 running. Still open: taker executor wiring (owner sign-off, 0.08/0.04), executor rejection/restart + S10 tests, R10b-code parity.
- No approval requested. Production disarmed on 131121f6f.

## Update (2026-12-19 15:45Z)

- Candidate chain on dev/l5-btc5m-bosona-surplus (signed, pushed): ac518e9 (full regression 45 names = baseline), 97029f08f (0.90 baseline opening restored; offline taker eval), 9ae672dc3 (R10b patient opening/recovery + p-free bounded asymmetric accumulation; 428 targeted pass).
- r7 replay (101 windows, hypothetical fills): ON-OFF -0.13 OPT / -0.11 PES, CIs include zero. Accumulation activates (basis A 251, B 365) but no benefit shown.
- Open: owner four-step accumulation example test (in progress), taker executor wiring (needs owner sign-off within 0.08/0.04), executor rejection/restart and S10 tests, R10b-code parity, exact-SHA full regression.
- No approval requested. Production disarmed on 131121f6f.

## Update (2026-12-19 14:45Z)

- Canonical specs committed: L5_BTC5M_STRATEGY.md (b8b81770d), L5_BTC5M_ACCEPTANCE.md (6679fb849). CLAUDE.md / L5_OPERATING_MODEL.md alignment reviewed at c78672fbc (docs only; GitHub shows unsigned); being integrated into dev/l5-btc5m-bosona-surplus by its single writer, to land in the signed candidate commit.
- Integrated controller (S01-S10) in progress; compliance matrix S01-S10/R01-R06 required before any live-ready claim.
- No approval requested. Production disarmed on 131121f6f. WW2 venue settlement booking still pending.

## Update (2026-12-19 14:07Z)

- WW2 btc5m-ww2-20261219-1330z closed. Disarmed 14:01Z (deploy SUCCESS 14:03:49Z, can_submit false, watchdog 0 open orders, no late submits). No rearm.
- 1330z -0.255 and 1335z -0.275: both stranded one-leg openings (maker fill on one side, other side never filled). 1340-1355z skipped by CAMPAIGN_LOSS_HALT (worst case exceeds remaining 0.17). Fees 0. Lane settlement total -0.530; venue-confirmed settlement pending.
- WHOLEPOS_SIZING never activated: whole-position logic requires an established (two-leg) opening.
- Development (offline, default-off): consolidated opening-placement + first-fill whole-inventory + surplus candidate on dev/l5-btc5m-bosona-surplus. No live authorization requested.

## Update (2026-12-19 12:57Z)

- OWNER APPROVED (~12:36Z): one bounded six-window campaign on 131121f6fbd7bce69e1c066d6df803b38bfe6716; WHOLEPOS_SIZING ON, WINWIN_PROTECT/INV_RECOVERY off; limits, loss stops and taker permissions unchanged. No further campaigns or capital/taker changes authorized.
- Deployed disarmed 12:41Z (SUCCESS). Pre-arm: headroom ARM_OK 0.7075, watchdog ARM_OK, 0 open orders, 3 registries OK; effective config matches R10b reference (19/19); admission 6/6 PASS; readiness READY.
- Campaign btc5m-ww2-20261219-1330z: windows 13:30-13:55Z, hard expiry 14:00Z (lane + watchdog). ARMED 12:55:04Z. Fallback 14:00Z slot unused.
- At expiry: disarm delta without skipDeploys, verify, reconcile all windows. No automatic rearm. R10b f0c6fab2 remains rollback.

## Update (2026-12-19 04:45Z)

- Package candidate 131121f6fbd7bce69e1c066d6df803b38bfe6716 (dev/l5-btc5m-winwin-sizing-r2): L5_BTC5M_WHOLEPOS_SIZING=ON; WINWIN_PROTECT and INV_RECOVERY absent; all other settings identical to R10b.
- Full regression (4-way parallel): 31F/30055P/14E; failing and erroring tests identical to R10b (45 names).
- Admission preflight PASS on all six scenarios at conservative headroom 0.7075 (0.0075 above the 0.70 cap). Readiness READY.
- Simulated-venue parity: with the switch off, identical to R10b across 17 sessions and 125 orders. With it on, 5 reversal sessions place fewer or smaller adds; no complement upsizing was seen.
- Sizing-only replay is still negative (-0.008 optimistic / -0.028 pessimistic); the stranded-opening losses are unresolved. No profitability claim.
- Rollback reference frozen (R10b f0c6fab2).
- PENDING OWNER: approve deploying 131121f6f to l5-btc5m-live and arming one six-window campaign (slot times regenerated at approval; the 05:00Z primary is now too close).

## Update (2026-12-19 03:45Z)

- Regression on 9ddff60ff: 31F/30017P/14E; failing and erroring tests identical to R10b. Predictive trigger stays OFF.
- 0eb992995 (L5_BTC5M_WHOLEPOS_SIZING, default off; pushed on dev/l5-btc5m-winwin-sizing): 18-window component replay, all in-sample: protect + sizing + conditional accumulation +0.049 optimistic / +0.026 pessimistic, vs R10b -0.054. Full regression: 30253 passed, 31 failed, 14 errors; the 45 failing names are identical to the baseline.
- Independent review blockers (indicative-not-executable lock label, never-below-clip rule, bypass paths, venue netting) are being fixed on dev/l5-btc5m-winwin-sizing-r2. This is the critical path for the six-window package.
- Parallel development on dev/l5-btc5m-bosona-mechanisms: heavy-side sizing, complement pricing, late path, recorder replay.
- PENDING OWNER: none yet. The six-window package follows the r2 SHA and its regression. Shadow deployment withdrawn per owner.

## Update (2026-12-19 02:45Z)

- Account reconciled: realized P&L went from -100.7878 to -101.1325, a change of -0.3447, which equals the 6 settled windows. Lane disarmed (0e8c8874).
- Name-by-name regression: Candidate E b5d97e576 31F/29996P/14E vs R10b f0c6fab2 31F/29987P/14E; the failing and erroring tests are the same in both.
- Recovery candidate 9ddff60ff (L5_BTC5M_INV_RECOVERY, default off, on top of E): 30 targeted tests pass. Full regression is running.
- Replay over all 18 R10b windows (development data): actual -0.0541; candidate +0.2659 with optimistic fills (only at kappa 0.10), -0.1241 with pessimistic fills (negative at every setting). NOT supported for live use.
- Blocker: at decision time, nothing yet separates strands from windows that complete profitably by maker.
- PENDING OWNER: (a) deploy 9ddff60ff to l5-btc5m-live in disarmed shadow (no arming) to log recovery signals; (b) a decision on replacing the 0.08 per-contract loss gate with a "worst case must improve" check for partial sizing.

## Update (2026-12-18 22:45Z)

- Campaign btc5m-r10b-20261218-2120z (release f0c6fab2): 6 windows settled, net -0.3447 (two stranded openings, 21:30 -0.17 and 21:45 -0.39). Campaign loss halt engaged from 21:50; no new openings since. Disarm and reconciliation due 23:21Z.
- Candidate E (switch L5_BTC5M_WINWIN_PROTECT, default off) at b5d97e576 on dev/l5-btc5m-opening-only (pushed). Targeted tests pass (9). Full regression rerunning against R10b f0c6fab2.
- Recovery audit: the 21:30 loss came from the 30 s / 20-tick fallback trigger, not from the limits. No limit change recommended. Next offline step: test an opening lone-leg exposure check across all windows.
- 2026-12-19 00:45Z: campaign expired 23:20Z. Lane fail-closed (ENVELOPE_EXPIRED, can_submit false); watchdog 0 open orders, 0 submits after expiry. Disarm delta applied 01:13Z without skipDeploys; deployment 0e8c8874 SUCCESS 01:14:30Z; gate refusing (can_submit false, MONITOR) at 01:18Z. Reconciliation: 6 windows with fills settled (+0.0355, +0.0474, -0.1700, +0.0936, +0.0388, -0.3900 = -0.3447); 21:50-23:15 no fills (loss halt). The account realized-P&L check against -100.7878 is still to do.
- PENDING OWNER: none. No package is proposed until regression and held-out evidence are complete.

## Update (2026-12-17 23:00Z)

- Lane release `ad9ff1a97b683ca44746e0b290ddda3b5e9c6617`: ceiling 102 and the venue-authoritative check now also runs at pre-arm. Deployed DISARMED. Full regression: 29852 passed; the 32 failed and 14 errors are the parent commit's existing set (no new failures).
- Publisher release `7e3989975ef5ab8539c257360911755c77d5769c` (branch dev/l5-publisher-ceiling-102): ceiling 102 in venue_authoritative and lane_allocation. Deployed 22:50Z; transfer rebuild in progress. Related tests: identical results to 5a1d52f3.
- Disarmed end-to-end walk on the real executor: passes; packages now set L5_VENUE_AUTHORITATIVE=ENFORCE. Caveat: lifetime room is $3.31, so one unrecovered 5-lot (about -2.50) ends the campaign.
- PENDING OWNER: approve arming campaign btc5m-p5t-20261217-2330z (fallbacks 23:45Z, 00:00Z, 00:15Z).

## Update (2026-12-17 22:21Z)

- Campaign btc5m-p5s-20261217-2215z (release f49685c3, retention budget 0.40) armed and passed preflight at 22:15Z, but every step was refused with ACCOUNT_RISK:VENUE_AUTHORITATIVE:CEILING_ABOVE_AUTHORIZED. Cause: `AUTHORIZED_CEILING_USD = 100` is hard-coded in src/l5_venue_authoritative.py:48, while the publisher lifetime ceiling is now 102. No orders were sent. Lane disarmed at 22:18Z; watchdog shows 0 open orders.
- 22:00Z start was refused as a late start (CAMPAIGN_ALREADY_STARTED). No orders.
- PENDING OWNER: approve a code change raising the constant to 102 (new SHA, regression and pre-arm checks again), or restore the publisher ceiling to 100 (about $1.31 room, below the $3 campaign limit). New start times are needed.
- Sports daily reward check: no REWARD_CHECK lines in the last 24h. The Sports heartbeat also shows account_limit blocked by the same CEILING_ABOVE_AUTHORIZED; Sports stays locked anyway.

## Update (2026-12-17 20:57Z)

- Release `f49685c3dce427d6f1b9215c1e17235129447041` (dev/l5-btc5m-early-recovery): early recovery (default off). Deployed to the BTC5m lane DISARMED at 20:26Z.
- Pre-arm checks: early wake (4 ticks, then 6) PASS; fast cancel (exact id, terminal confirmation, partial fill, no duplicates) PASS; full regression shows no new failures versus 6deaf440 (identical pre-existing failure set).
- Accumulation after a losing completion is blocked by `L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD=0.05`. The code only accepts 0 to 0.40; 1.00 is treated as 0. At 0.40: one-sided adds only, worst case -0.73 per window (was -0.38). No simulated path reached positive under both outcomes.
- PENDING OWNER: approve budget 0.40 and arm campaign btc5m-p5s-20261217-2115z (fallback 2130z). 20:45Z and 21:00Z slots missed (no late start).
- Publisher limits 102 / 6.50 applied, reconciliation RESERVED, lifetime room 3.3134, daily room 3.1388.

## Update (2026-12-17 19:46Z) — btc5m-p5i-20261217-1900z COMPLETE (−$0.9511 venue-settled, windows +0.2752/+0.1874/+0.4695/+0.3168/−2.2000/0); lane DISARMED on 6deaf440; watchdog 0 open orders; Sports locked

- Integrated release 6deaf440 (five default-off corrections ON) deployed by owner approval; 18:00/18:15/18:30/18:45Z slots missed (publisher equity-transfer rebuild after the limit restart; approval timing); 19:00Z fallback ran on time, preflight PASSED.
- 19:20z stranded opening (UP filled, DOWN maker lost; DOWN ask .60→.96, recovery refused LIGHT_ABOVE_CAP / PAIR_ABOVE_CEILING_ALL_IN). 19:25z: openings refused by BTC5M_ROOM_WORST_LOSS.
- Headroom after campaign: lifetime 1.3134 (binding), daily 2.6388, drawdown 6.5682, equity baseline 5.3034. Reconciliation RESERVED, no alerts.
- Offline: portfolio-recovery study (dev/l5-btc5m-portfolio-recovery-study 4722fe953, not pushed): above-ceiling accumulation does not salvage stranded windows; only first-tick equal completion inside existing limits does (modeled −6.20 → −0.80).
- In progress offline: default-off early-recovery correction on 6deaf440, adverse-move trigger (timer-only would fire on all 7 successful maker openings, 5–23 s leg gaps).

Pending owner decisions: (1) early-recovery correction release after validation; (2) lifetime ceiling vs. $1.31 headroom (a $3 campaign needs ≥ ~$1.69 more; change restarts publisher, ~17 min transfer rebuild); (3) next campaign slot.

## Update (2026-12-17 15:45Z) — btc5m-p5x6-20261217-1500z COMPLETE (−$1.7084 venue-settled); lane DISARMED on d42b1a57 (ENVELOPE_EXPIRED, MONITOR, can_submit false); watchdog 0 open orders, no post-expiry submits; Sports locked

- Deployed d42b1a577aa76121cfc588191d8996a5353b5cf6 (partial recovery) disarmed, then armed for 15:00–15:30Z per owner approval.
- Windows: 1500z $0 (9 presend touch-moved + strict-5 refusals); 1505z $0; 1510z +0.4416 (paired 5/5 maker, ladder 0.12 fills); 1515z −2.1500 (UP 5@0.43 filled, DOWN maker never filled; partial recovery WAS eligible at 15:16:45 (0.018/contract) but the 30 s/20-tick trigger was unmet and the deadline was mis-anchored at t=120 because seed rows lacked placement time; ineligible from 15:16:51; later ACCOUNT_RISK RESERVE_ALLOWLIST block); 1520z $0; 1525z $0 (campaign loss halt).
- Offline corrections (all default-off, none deployed):
  - opening re-decide 3cd38b3f (dev/l5-btc5m-presend-fresh-open) — 26 tests verified;
  - adaptive opening size fe9cc46b (dev/l5-btc5m-adaptive-open-size) — 26 tests verified;
  - reservation gross/loss 509ddd5b (dev/l5-btc5m-resv-gross-loss) — NOT releasable (owner); rework in progress;
  - reservation v2 02b58d9ac (atomic loss under lock, fees, reconcile, re-read; coverage gaps closed);
  - adaptive opening a722c1c76 (venue 0.01 min/grid, five-contract scaling target, lifecycle e2e);
  - ladder rung scaling 6c22a9afc (dev/l5-btc5m-ladder-rung-scale);
  - opening re-decide v2 2841d1569 and recovery-deadline fix 614629c20 — pushed, agent tests finishing;
  - integration branch dev/l5-btc5m-integration-5fix in progress (combined e2e, per-correction, full regression).
- Studies (offline, modelled only): progressive opening v2 0795d37f (undecided); early recovery 2803ac98 (no detectable benefit; kept out).
- Next approval item (not yet ready): one integration candidate of the four corrections with full regression and a bounded five-contract package, for an exact SHA.

## Update (2026-12-17 12:50Z) — btc5m-p5x6-20261217-1000z COMPLETE (−$0.5020 venue-settled); lane DISARMED on fb7f535a (MONITOR, can_submit false, verified 12:41Z); watchdog 0 open orders; Sports locked

- Windows (settled): 1000z +0.5552, 1005z 0, 1010z +0.3572, 1015z +0.4356, 1020z 0, 1025z −1.85 (5 DOWN stranded @0.37). No fees.
- 10:25Z root cause: at 10:25:52 full taker completion (UP @0.68, $0.074/ct incl. fee) was within the $0.40 allowance and the 1.15 ceiling but refused WINDOW_RISK/SHARED_RESERVATION_ROOM — the legacy gross `agg+add > cap` check in the three recovery `risk_ok` functions still runs after `_scaled_loss_fault`. Every later tick failed the per-contract price gate (ask 0.71–0.84, then one-sided 0.99).
- Recovery is all-or-nothing (`plan_light` prices exactly the gap); its dollar loss counts the sunk held leg, so a partial buy can never pass when full fails. The per-contract marginal gate is size-independent, so partial recovery only helps where room/depth/gross binds (10:25:52 only, across the three regression strands 0145z, 0315z, 1025z).
- Accumulation stayed small because cheap-ladder rung_qty (0.12) is not scaled by the opening size.
- Sell == buy-opposite on PMUS (same order); economics identical; sell unwind plan is default-off and not integrated.

### Pending owner decision (offline only, no deploy/arm)
1. Build on a new branch from fb7f535a: (a) skip the gross comparison in scaled-stage recovery `risk_ok` after the worst-case check passes; (b) partial-quantity recovery priced on marginal pair cost, replanned each tick; (c) regression tests for 0145z/0315z/1025z plus unchanged profitable-window golden.
2. Opening increments (1 → 5 per side, stop after a strand): measure in disarmed shadow; not provable offline.

## Update (2026-12-17 03:25Z) — btc5m-p1x6-20261217-0315z ARMED on dd6c287d (owner-approved, 03:15–03:45Z, running); five-contract package awaiting owner decision; Sports locked

- 0315z arming: the watchdog hard expiry is 03:45Z and passed its pre-arm check (ARM_OK). Headroom check ARM_OK at $4.56. Preflight PASSED at 03:15:04Z with no readiness blockers and transport armed.
- **Five contracts per side, six windows.** dd6c287d cannot carry the owner's conditions. Without a stage table the generator caps campaign loss at 2.00, exposure at 2.00 and recovery at 0.10; with one, its stage-5 table is fixed at 24 / 28.80. Proposed release **2033a4a5f4119d417f86ac87ca0fcc3bfd7c3a7e** (`dev/l5-btc5m-p5-accum`) is dd6c287d with only the stage-5 limits table changed:
  - unmatched = window loss 3.00
  - side 4.00
  - gross exposure 7.50
  - recovery 0.40 (0.08 per contract)
  - campaign loss 3.00
  - lane daily 10.50
  Account-wide limits are unchanged (worst-case exposure 3.00, daily halt 5). The stop rule is unchanged (3 consecutive windows each losing more than 0.15).
- Earliest start is 04:30Z (fallback 04:45Z), after the 1x campaign stops and 2033a4a is deployed disarmed and verified. This needs owner approval for both the deploy and the arming of that exact SHA. Branch `dev/l5-btc5m-p5-min` (4c353b5) is superseded.

## Current state (2026-12-17 02:35Z) — btc5m-p1x6-20261217-0145z COMPLETE (+$0.0046 venue-settled); lane DISARMED on dd6c287d; next 1x6 package (03:15Z) awaiting owner approval; 5x6 package built offline only; Sports locked

**Release.** dd6c287d307ed6904c562c4bc07312bbd9fde2c6 (branch `dev/l5-btc5m-patient-1x`). It is 8575551e0 plus one Dockerfile COPY line for `src/l5_btc5m_stage_limits.py`; the 8575551e0 disarmed boot failed closed with ImportError. Deployment-specific tests pass 809/809. In the full regression on 8575551e0, the only new failures not explained by the Dockerfile line, two load flakes or environment artifacts were none.

**Campaign btc5m-p1x6-20261217-0145z** (owner-approved; one contract per side; six windows 01:45–02:15Z). Every fill was a maker fill, fees were $0 and the taker allowance was never used.

| Window | Matched | Residual | Venue-settled |
|---|---|---|---|
| 0145z | 0 | 1.00 UP | −0.3200 |
| 0150z | 1.41 (+0.1610) | 0.22 DOWN (−0.0875) | +0.0735 |
| 0155z | no orders | – | 0.0000 |
| 0200z | sat out | – | 0.0000 |
| 0205z | 1.56 (+0.1511) | 0 | +0.1511 |
| 0210z | 1.00 (+0.1000) | 0 | +0.1000 |

Total **+$0.0046** (matched +0.4121, residual −0.4075). Boundary stop STOPPED_CLEAN at 02:15:02Z with venue reconciliation agreeing; the new container runs in MONITOR with can_submit false; watchdog hard expiry passed with 0 open orders. No rewards or rebates counted. Six windows are not evidence of profitability.

**Post-campaign findings.**
- 0145z stranded opening: the UP maker filled at 0.32 and the DOWN maker at 0.59 never filled. The recovery check at 17.7 s (ask 0.78) was refused LOSS_ABOVE_PER_CONTRACT, a projected loss of 0.12 against 0.08. DOWN then rose above the pair-cap price of 0.83 (LIGHT_ABOVE_CAP), and adaptive completion was refused COMPLETION_LOSS_BUDGET. The binding allowance was DOLLAR. At one contract the per-contract allowance (0.08 x 1) equals the $0.08 dollar cap, so it was not more restrictive. At five contracts a $0.08 dollar cap would be $0.016 per contract; the 5x6 package therefore uses the stage table's $0.40 (0.08 per contract).
- 0155z: zero orders. All 15 opening candidates were on the DOWN side, priced 0.60–0.86, and every one was dropped by the Win-Win filter (no_positive_conservative_ev). This is patient behaviour, not a size restriction.
- 0200z: at 02:00:05Z the read of 0150z's settlement failed with a venue HTTPError, giving CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED. The window was then sat out for its whole length under the 2026-11-21 owner rule (CAMPAIGN_WINDOW_SAT_OUT). 0150z settled at 02:00:44Z. This was fail-closed by design.
- Size-aware restrictions: across 01:44–02:15Z there were 0 refusals for MAX_IMBALANCE_SHARES, IMBALANCE_CAP, IMBALANCE_INCREASE_SUPPRESSED, OPEN_QTY_STRICT_NO_TWO_SIDED_QUOTE, STRICT_OPENING_NOT_ON or stage limits. The only limit refusals were the four LOSS_ABOVE_PER_CONTRACT recovery refusals (0145z, 0210z). Each binds identically on the dollar cap at one contract, and 0210z completed as a maker anyway. Note that the package sets max_imbalance_shares 1, where the patient reference used the default of 2; it never bound.

**Awaiting owner approval (exact SHA dd6c287d).**
1. Arm **btc5m-p1x6-20261217-0315z**: 03:15–03:45Z, with 03:30–04:00Z as the fallback. The configuration and limits are identical to 0145z; the package differs only in campaign id, nonce, times and document hashes. Offline readiness: READY, no blockers.
2. **btc5m-p5x6** (five contracts): built offline only, NOT deployed or armed. It uses the stage-5 table: campaign loss $24, window/unmatched/side $4, exposure $4.80, daily $28.80, taker allowance $0.40 ($0.08 per contract), max_imbalance_shares 5. It cannot trade as-is: the publisher's account-wide max_total_exposure_usd is 3.00, daily_realized_loss_halt is $5, and portfolio drawdown room is about $4.56. Any five-contract campaign needs separate owner decisions on those account limits, and on whether the 0.15 consecutive-stop threshold should scale.
3. Stale-book correction b9968f582 (`dev/l5-btc5m-integrated-rc`): still awaiting review.

## Current state (2026-12-16 17:05Z) — btc5m-wwlot98-20261216-1700z ARMED on c7559a12 until 19:00Z (owner-approved, exact SHA); latency build offline on dev/l5-btc5m-exec-latency, NOT deployed; Sports locked

- CLOSED: btc5m-wwladder-20261216-1430z (f9dd0352), 24 windows venue-settled = +0.1839 (17 positive, 7 negative). Per window: 1430 -0.0708, 1435 +0.0156, 1440 +0.0456, 1445 +0.0656, 1450 +0.0423, 1455 +0.0068, 1500 +0.0114, 1505 +0.0176, 1510 +0.0505, 1515 -0.0900, 1520 -0.0945, 1525 +0.1320, 1530 -0.0764, 1535 +0.0014, 1540 +0.0320, 1545 +0.0254, 1550 +0.0700, 1555 +0.0607, 1600 +0.0185, 1605 +0.0158, 1610 +0.0050, 1615 -0.0640, 1620 -0.0116, 1625 -0.0250. Publisher chain consistent; UTC-day figure -0.4961; 0 unresolved rows; exposure 0. Lane stopped at expiry, not latched; watchdog sweep 0 open orders.
- OWNER APPROVAL (verbatim scope): deploy c7559a1258779a7dfb8e33b33f5047bb115f9be9 and arm btc5m-wwlot98-20261216-1700z 17:00-19:00Z with the 0.98 lot-based complement ceiling; all limits, opening-only taker permissions, laddering and replenishment preserved; Sports locked; no other changes.
- DEPLOYED: lane source dev/l5-btc5m-lot-complement @ c7559a12, deployment SUCCESS 16:35:02Z, exact SHA verified. Only config change vs the previous campaign: L5_BTC5M_WW_LOT_COMPLEMENT_CEILING=0.98 (limits byte-identical per package builder).
- PRE-ARM (all passed): disarmed boot; live_order_bound 2; PREARM_HEADROOM ARM_OK (daily room 4.5039); PREARM_WATCHDOG ARM_OK; no CAMPAIGN_LEDGER_NOT_RECONCILED; watchdog expiry set to 19:00Z at 16:41Z with the lane disarmed (watchdog back at 16:53:38Z; sweep: registries OK, 0 open orders, expiry 19:00Z).
- ARMED 16:55Z; armed boot 16:58:49Z; steps show lot_complement ceiling 0.98 on. 17:00Z window trading (first maker order placed, no refusals, no halt).
- Reconstruction of the four early losing windows under the 0.98 rule (HYPOTHETICAL, ~5 s sampled books): demonstrated trade-through fills only in 14:30Z (0.12 of 0.36 at 0.95) and 15:20Z (0.12 at 0.65); 15:15Z at touch only; 15:30Z never reachable. Four-window loss -0.33 -> about -0.28.
- Bottleneck audit (subagent, 18 windows, not independently verified): pre-fee +0.315 = openings +0.035 (ten loss openings -0.325) + paired rungs +0.449 - unpaired residual 0.168. Top three buildable without limit change: opening cost (maker repricing before taker), remove dead steps (20% of pre-210 s steps were cancel-only or pre-send aborts), fix measurement gaps (step ledger omits taker fee). No rebate or reward verified.
- Opening recovery study (18 openings, HYPOTHETICAL): actual -0.245; take now -0.460; 10 s -0.195; chase <=1.05 then take at 20 s -0.160; chase <=1.05 never take -0.110. Owner: keep recovery timing unchanged.
- LATENCY BUILD (offline, all switches default OFF, NOT deployed): dev/l5-btc5m-exec-latency = c7559a12 + 6 commits (OPEN_STALE_FRESH_RETRY, LATENCY_DETAIL, PREFLIGHT_FAST, EVENT_LOOP tests, HTTP_KEEPALIVE, PREPARED_PREFLIGHT). Full regression: base 43 failures + 1 extra (test_l5_btc5m_cycle_profit_guard_parity::test_switch_off_matches_base_c557ccb5) under investigation; branch is NOT ready for a validation package until that is resolved.
- 17:35Z SIX-WINDOW REPORT, btc5m-wwlot98-20261216-1700z (c7559a12, venue-settled, fees 0.00 venue-stated, no rewards counted): 1700 -0.2500, 1705 -0.0745, 1710 -0.0500, 1715 -0.0450, 1720 +0.0516, 1725 +0.0277 = -0.3402 (2 up, 4 down). Baseline first six +0.1051; baseline 24 = +0.1839 (avg win +0.0362 x17, avg loss -0.0618 x7).
  - By lot: openings -0.3050 (1700 one-sided DOWN 0.5@0.50 lost; 1705 1.12 taker; 1710 1.10 maker pair; 1715 1.09 taker; 1720 0.91; 1725 0.89). Accumulation -0.0352 (pairs +0.0090, unpaired residual -0.0442).
  - 0.98 lot complements: 1705 0.12@0.85, 1720 0.33@0.83-0.86, 1725 0.08@0.67. Versus not having those fills: about +0.018, +0.050, +0.026. 1720 ended fully matched. No added cost seen in a winning window so far (sample of two).
  - 17:00Z reconstruction (tape; counterfactuals HYPOTHETICAL): DOWN filled ~7.4 s; UP ask 0.51-0.54 until 10.6 s; fill seen at 12.5 s, ask 0.64 -> 1.16 refused by one cent. Fill wake + fast cancel confirmation would have allowed a taker at ~1.04-1.05 (window about -0.02..-0.03). Faster opening submission or maker repricing alone would not reliably have helped.
  - Watchdog restart 16:41-16:53Z: Railway created the replacement deployment 11 min after the variable change; the old deployment kept sweeping every minute until 6 s after the new one was live. Independent protection continuous. Cause of the delay not established.
  - Latency branch dev/l5-btc5m-exec-latency @ b186bc40a (not deployed, all switches default off): review found no blocker with switches unset and no effect on Sports or watchdog; prepared preflight NOT ready (transport built without the book; background thread keeps using a transport the session has taken; rate limiter unlocked across two threads). Full-suite failure test_switch_off_matches_base_c557ccb5 is a pre-existing thread-order race in the test, reproduced on c7559a12.
  - Second audit (18 baseline windows, sampled): corrects earlier figures: actual opening result was -0.085..-0.165 depending on fee rounding, not -0.245; the "re-price to 1.05" -0.160 result is withdrawn (counted price-above-bid as a fill). 12 taker completions about -0.37 after fees, 6 maker completions +0.285. Order: (C) fee ledger + per-window attribution line, (B) dead-step removal, (A) opening re-price shadow only.
  - Opening distribution / fixed-price / lull study: running on 32 tape samples (Dec 10-16). No result yet.
- 17:52Z PRE-WINDOW TRADING CHECK (read-only, public gateway; no orders): NOT CONFIRMED for production 5m markets. Docs (crypto-schema) describe 15m/1h Up/Down families "listed in the preprod environment"; 5m not named. 17:50Z market polled every 0.6 s from T-197 s: MARKET_STATUS_CLOSED / ep3Status CLOSED, no book, until T-0.3 s; OPEN at T+0.32 s (venue updatedAt 17:50:00Z), priceToBeat already published at T+0.32 s. Tape, 103 windows Dec 10-16: earliest book row T+0.06 s, earliest trade T+0.27 s, zero pre-window trades. Code: five layers block pre-start orders (runner waits, arming WINDOW_NOT_OPEN, per-order BTC5M_WINDOW_NOT_OPEN, controller t<0, sequential one-market loop); watchdog halts the account on any order older than 300 s. No implementation prepared (condition not met). 17:55Z/18:00Z/18:05Z observations still being collected.
- 17:50Z OPENING STUDY (HYPOTHETICAL sims; tape 103 windows + 2 s set 1,084 windows): no post-open lull beyond the first 5-10 s; current 4-behind opening is in effect a taker pair at ~1.03 (-0.015..-0.020 per window at every entry time); predetermined pairs 48/48, 53/45, 55/45, 60/40, 58/40, 65/33 all negative or CI spanning zero, 56-74% with a rejected post-only leg; one-cent matrix rankings do not persist out of sample (rank corr -0.19). Only robust effect: waiting ~8-10 s with spread <=2 ticks cuts dispersion (sd 0.035 -> 0.014, worst -0.16 -> -0.055), not the mean. Files in session scratch only.
- 18:20Z PRE-WINDOW INVESTIGATION CLOSED: four production markets (17:50Z, 17:55Z, 18:00Z, 18:05Z) polled from T-200 s on the public gateway: MARKET_STATUS_CLOSED until the start, OPEN first seen at T+0.3, +0.5, +0.1, -0.2 s (clock skew). No pre-window matching on production BTC5m.
- 18:20Z OPENING HISTORY (live step logs, openings = first 0.5/1.0 fill per side; pair P&L pre-fee; settled figures from publisher):
  | campaign (commit) | opened | maker/maker | maker/taker | one-sided | mean pair cost | median s between fills | pair opening P&L | settled campaign |
  | 12-14 0525z (0973c6bc) | 23 | 20 | 0 | 3 | 0.872 | 32 | +1.285 (sizes 0.5/1.0) | +0.9652 (24 w; two fully one-sided -0.485) |
  | ref 0050z (a6ab5825) | 15 | 11 | 0 | 4 | 0.891 | 52 | +0.600 | +0.3169 (16 w; three one-sided -0.645) |
  | wwfix 0400z (34d2c759) | 5 | 3 | 1 | 1 | 0.963 | 19 | +0.075 | -0.1010 (5 w) |
  | wwfix2 0515z (40edb0d5) | 21 | 14 | 5 | 2 | 0.983 | 13 | +0.165 | -0.9101 (23 w) |
  | wwladder 1430z (f9dd0352) | 24 | 12 | 12 | 0 | 1.007 | 14 | -0.085 | +0.1839 (24 w) |
  | wwlot98 1700z (c7559a12), first 14 | 14 | 10 | 3 | 1 | 1.018 | 14 | -0.100 | in progress |
  All six placed the initial pair ~10 s in, ~5 ticks behind, summing to ~0.90. The change is AFTER the first fill: before 04:00Z today the second leg stayed resting (patient maker); since the opening-recovery release it is re-priced up / taken within ~13 s. Trade-off seen live: patient = pairs at 0.87-0.89 but 13-27% one-sided windows (-0.14..-0.27 each); recovery = 0-8% one-sided but pairs at ~1.00-1.02. Exact code/config diff being extracted (no change made).
- 18:20Z COMPONENT SIM (HYPOTHETICAL, 103 windows): tail removed only by fast fill detection + fast cancel confirm together, with delay or spread gate (worst -0.21 -> -0.065, one-sided 8% -> 0%); mean opening cost unchanged; repricing under the existing taker trigger ~no effect; earlier "-0.16 -> -0.055 from delay alone" corrected (it assumed 1 s reaction). 48/48 maker-only indistinguishable from current, 3-5x variance; Nov data negative.
- Latency branch dev/l5-btc5m-exec-latency @ 59a71a83e: three prepared-preflight/limiter findings and the parity-test race fixed; regression = 43-id baseline + one disk-space test that also fails on the unmodified base (disk was 99% full; since cleared). Candidate build on dev/l5-btc5m-open-candidate in progress.
- OWED: six-window report vs previous campaign (~17:35Z); close-out after 19:00Z; one-contract-per-side configuration and capital figures (not implemented); latency validation package for approval.

## (previous header) Owner approval queue (consolidated) — updated 2026-12-16 15:05Z

## Current state (2026-12-16 15:05Z) — btc5m-wwladder-20261216-1430z ARMED on f9dd0352 until 16:30Z, unchanged; lot-complement candidate c7559a12 built offline, NOT staged, NOT deployed; Sports locked

- LIVE, six windows venue-settled (publisher L5_LIVE_SETTLED): 14:30Z -0.0708, 14:35Z +0.0156, 14:40Z +0.0456, 14:45Z +0.0656, 14:50Z +0.0423, 14:55Z +0.0068 = +0.1051. Publisher running figure moved by exactly this. Not rewards; nothing estimated.
- Ladder live: two rungs rested together from 14:35Z, filled and were paired by complements; four of six windows ended fully matched. 14:30Z (expensive taker opening 0.80, complements never reached) is the only loss.
- FINDING (14:30Z complements at 0.68-0.78 while market was 0.93-0.98): existing cap = 0.96 pair target minus the average cost of the WHOLE held side, matched opening contracts included, and sized to make the whole window Win-Win. Buying the 0.36 unmatched contracts at 0.93-0.97 would have lifted the worst case from -0.0708 to about -0.046..-0.060 (maker) while giving up the +0.2892 other-side payoff; roughly EV-neutral, floor-improving. Taker completion after opening is not authorized.
- BUILT, default-off: dev/l5-btc5m-lot-complement @ c7559a1258779a7dfb8e33b33f5047bb115f9be9 = f9dd0352 + switch L5_BTC5M_WW_LOT_COMPLEMENT_CEILING (unset = unchanged; valid 0.90-0.99; only with the ladder on). Complement priced on the weighted cost of UNMATCHED lots only, fee inside the ceiling, never above our own-side bid, quantity capped at the unmatched quantity (matched inventory cannot be paired twice), must pass the same budget/limit check as every ladder order. Maker only.
- Ceiling evaluation, 14:30Z case (unmatched 0.03): 0.96 -> bid 0.93; 0.98 -> 0.95; 0.99 -> 0.96. SIMULATED sessions: 0115z complement 0.45 -> 0.71 (0.96) / 0.74 (0.99), filled, rungs kept replenishing, worst case -0.0499 vs -0.0895 ladder-only; 0140z 0.67 -> 0.87 / 0.90, placed. Simulation is not live evidence.
- Tests: 26 focused + 114 related pass. Full exact-SHA regression on c7559a12: 28,616 passed; failures = the 43-entry base list exactly, no new failure.
- FEES (venue-stated, taker 0.5 contracts): 0.48 -> 0.01, 0.29 -> 0.01, 0.33 -> 0.01, 0.65 -> 0.01, 0.68 -> 0.01, 0.74 -> 0.01, 0.85 -> 0.00, 0.80 -> 0.00; raw formula 0.007-0.014. All eight fit round-down to the cent; nearest-cent fails the 0.85 and 0.80 fills (raw 0.007 and 0.009, charged 0.00). Eight fills at one size: UNVERIFIED; conservative estimates retained. Maker fills charged 0.
- 15:45Z owner: keep campaign unchanged to 16:30Z; after close-out reconcile and have the next two-hour package ready on c7559a12 with a 0.98 ceiling; only the complement pricing changes; deploy and arm need separate approval. PACKAGES BUILT OFFLINE (not staged): btc5m-wwlot98-20261216-1700z (17:00Z-19:00Z) and btc5m-wwlot98-20261216-1715z (17:15Z-19:15Z); 90 keys = running package + L5_BTC5M_WW_LOT_COMPLEMENT_CEILING=0.98; limits and taker permissions byte-identical to the running package; readiness READY, no blockers.
- OWNER APPROVED (~15:50Z): deploy c7559a1258779a7dfb8e33b33f5047bb115f9be9 and arm btc5m-wwlot98-20261216-1700z (17:00Z-19:00Z) or the 17:15Z fallback, 0.98 ceiling. CONDITIONS: clean close-out reconciliation, zero open orders, headroom, exact-SHA verification, correct configuration, all pre-arm and watchdog checks. Nothing else changes. Report first six windows vs this campaign; quantify complement benefit net of extra cost in winning windows.
- Through 15:35Z: +0.0571 venue-settled over 14 windows (10 up, 4 down). Losses 14:30Z -0.0708, 15:15Z -0.0900, 15:20Z -0.0945, 15:30Z -0.0764 share one shape: opening pair 1.06-1.14, cheap-side rungs filled while that side collapsed, other side won.
- RECONSTRUCTION (0.98 rule vs ~5 s sampled live books; hypothetical, not fills): 14:30Z 0.12 of 0.36 traded through at 0.95; 15:20Z 0.12 traded through at 0.65; 15:15Z at touch only (0.72-0.74), no demonstrated fill; 15:30Z never reachable (market 3-8 ticks above cap). Four-window loss -0.33 -> about -0.28 on demonstrated fills. Late rungs in one-way moves are not fixed by this rule.
- EXECUTION LATENCY (owner top engineering priority, ~16:00Z; offline only, branch dev/l5-btc5m-exec-latency, nothing deployed). LIVE MEASURED (17-18 windows): opening pair sent p50 10.9 s / p95 28.6 s / max 30.1 s after window start; decision->ack p50 0.79 s; submit round trip p50 0.105 s (us-east4, network not the bottleneck); fill->next decision p50 4.7 s; cancel->confirm p50 5.9 s; confirm->replacement p50 2.5 s p95 16.9 s. CAUSES: preflight passes first try but takes 3.8-13.2 s (serial REST reads, new TLS per call, book-retry sleeps); 25-30 s openings = repeated PRESEND_BOOK_STALE refusals, each a 5 s pass; fixed 5 s loop sleep; fills learnt by poll; NEXT_WINDOW_PREP prepares nothing while PREOPEN_ARMING is off. Pre-window resting orders: not documented for 5m markets; our code reads them CLOSED before open; untested.
- CUTOFFS (unchanged, owner: keep): opening maker until 90 s; ladder rungs/replenishment until 210 s; complements until 295 s in the controller but the loop stops placing and cancels at 270 s (CANCEL_LEAD_S=30), so 270 s is effective. The 150 s setting only affects the disabled maker-hybrid controller.
- OPENING RECOVERY (18 recorded openings, ~5 s sampled, HYPOTHETICAL): 3-tick trigger is evaluated once per loop pass and fired at first detection in all 18; the 20 s wait never bound. All-in pair cost: actual 1.027; immediate 1.051; 5 s 1.026 (2 over cap); 10 s 1.022; 20 s 0.995 but 4 of 18 over cap/one-sided. Faster taker recovery alone would raise opening cost; late opening is the larger cause.
- OPENING P&L BY ALTERNATIVE (18 openings, HYPOTHETICAL, one-sided settled at actual outcome): actual -0.245; taker at detection -0.460; taker 10 s -0.195; taker 20 s -0.300 (2 one-sided); reprice maker leg to touch with pair cap 1.05, never take -0.110 (0 one-sided); cap 1.05 then taker at 20 s -0.160; original maker left resting +0.260 but 3 one-sided losses of -0.16/-0.19/-0.26. Owner (~16:08Z): recovery timing unchanged; after latency validation and the 98c campaign's evidence, evaluate together (a) opening at first tradable book, (b) initial maker distance from market, (c) repricing the remaining maker leg before taker (incl. the 1.05 candidate), on whole-window settled economics incl. accumulation lost while one-sided; taker stays a controlled fallback; existing controller only. NOT built.
- RESEARCH BACKLOG (owner ~16:15Z; investigate later, reuse existing data/studies, nothing implemented, no new controller, do not repeat rejected research without new evidence; ranks BELOW the 98c campaign, latency and opening economics): (1) can the existing BTC reference-price feed help avoid adverse-selection ladder fills; (2) does checking the complementary book before adding cheap inventory improve accumulation; (3) can selling excess inventory beat buying the complement (research only: selling is not an authorized behaviour); (4) targeted comparison of RN1, Bonereaper, k9Q2, 0x8dxd, 0x1f0e against our opening / accumulation / replenishment / residual problems (behavioural references, not gates); (5) profitability attribution across oscillating, trending, quiet and reversal windows, separating real-time observable conditions from hindsight.
- BOTTLENECK AUDIT (running, read-only, 18 windows): dollar impact per restriction both ways, no double counting, top three buildable changes that need no safety-limit change.
- Owner priorities after validation, in order: (1) complements via 0.98 lot rule, (2) lower opening cost without losing reliability, (3) better ladder economics. No new controllers/models. Size doubling only after improved settled economics, under separately approved limits. SIMULATED note: one contract per side is clipped to 0.5 by the 0.40 unmatched / 0.50 window-loss limits; 0.08 taker allowance caps a one-contract opening near 1.08.

## (previous header) Owner approval queue (consolidated) — updated 2026-12-16 12:55Z

## Current state (2026-12-16 12:55Z) — all BTC5m trading DISARMED; cheap-side ladder built into the seed controller, package built offline, NOT staged, NOT deployed; Sports locked

- Owner ~12:20Z: do not arm ab0ca347; build the multi-rung cheap-side ladder into the current controller, keep the 0.05 budget and all limits.
- BUILT: dev/l5-btc5m-fee-rounding @ f9dd035236574f6f15fb62ea852e2713f3e0dd2b = ab0ca347 + switch L5_BTC5M_WW_CHEAP_LADDER (default unset = unchanged). After the opening pair is established, the lower-bid side is quoted as several small resting maker bids anchored on the other side's actual acquisition cost (FIFO pair ledger reused from maker_hybrid): 48 -> 35/30/25/20. Sizes come from the unchanged exposure cap, any-subset limits, retention (incl. the 0.05 loss-opening budget) and the existing extend profit guard, on the whole outstanding set. Opening, maker/taker recovery untouched.
- LIMIT THAT BINDS: the lane's hard live-order bound is 2 (unchanged). The ladder therefore rests at most TWO rungs at a time (or one rung + one complement on the other side); deeper levels are placed as rungs fill or the market moves. Four simultaneous rungs needs the bound raised = a safety-limit change needing explicit owner approval; NOT built.
- Under the 0.05 budget two rungs are about 0.07-0.12 contracts each.
- Tests: 24 focused (rule + whole session, SIMULATED venue) pass. Full exact-SHA regression: 28,589 passed; 43 failures = base list; plus test_l5_btc5m_completion_priority_parity::test_other_non_enabling_values_match_unset[on] failed once in the parallel run and passed 3 of 3 reruns alone (ladder switch unset in that test).
- 14:36Z LIVE: owner approved latch reset (~14:14Z). Latch fab25726 cleared 14:16:33Z (watchdog clear, 0 orders, 0 exposure, lane unable to submit); lane armed 14:18:46Z on f9dd0352, campaign btc5m-wwladder-20261216-1430z 14:30Z-16:30Z, watchdog expiry 16:30Z. Window 14:30Z: maker DOWN 0.5@0.32 filled, UP 0.5 recovered @0.80 (pair 1.12); ladder side DOWN anchored on UP 0.80 -> one level 0.03; three rungs 0.12@0.03 filled and replenished, then guard/budget refused more; UP complements 0.68/0.75/0.78 unfilled; settled UP, lane settlement record -0.0708 (opening -0.06, rungs -0.0108).
- 14:08Z BLOCKED, NOT TRADING: owner approved f9dd0352 + ladder campaign (13:5xZ). Lane deployed on f9dd0352, booted disarmed, preflight/ledger/watchdog checks passed; watchdog expiry set 16:30Z at ~13:58:40Z. The watchdog restart overlapped the 14:00:00Z window roll: the (disarmed) lane read HALT:halt_state_unavailable and latched STOPPED (latch fab25726...). Arming at 14:01Z was refused STATE_STOPPED; no order sent. Lane returned to disarmed settings 14:07Z. NEEDS OWNER APPROVAL: one-time L5_PERSISTENT_LATCH_RESET for that latch on a disarmed restart, then arm. Lesson: never restart the watchdog within ~2 min of a five-minute boundary while the lane process is up.
- AWAITING APPROVAL (owner chose two rungs 13:3xZ; live-order limit stays 2; not armed): deploy f9dd0352, stage and arm btc5m-wwladder-20261216-1415z 14:15Z-16:15Z if approved by ~13:50Z, else btc5m-wwladder-20261216-1430z 14:30Z-16:30Z if approved by ~14:05Z (later: rebuild). Both offline packages READY, no blockers; limits byte-identical to the last campaign; 89 lane keys = last campaign's 86 + fee rounding VENUE + loss-opening budget 0.05 + cheap ladder ON. Price-reversal rule check: after a DOWN rung fill, UP collapsing makes UP the ladder side, anchored on the unmatched DOWN lot, first rung COMPLEMENT.
- Sports daily read (12:37Z, read-only, lane locked, 0 open exposure): rewards credited 25.10 (was 14.13 on 11-17); venue-settled trading -37.65 (was -24.39); book-settled -64.41.

## (previous header) Owner approval queue (consolidated) — updated 2026-12-16 12:25Z


## Current state (2026-12-16 12:25Z) — all BTC5m trading DISARMED (owner approval ~12:13Z); candidate ab0ca347 package built offline, NOT staged, NOT deployed; Sports locked

- Disarm settings applied to l5-btc5m-live 12:14Z (watchdog healthy, 0 open orders beforehand). Lane restarted and logs RESIDENT_DISARMED can_submit false. Still on 40edb0d5. Watchdog expiry untouched.
- UTC-day settled figure (publisher, account-wide): -0.6800 = +0.2301 before the last campaign, -0.9101 in btc5m-wwfix2-20261216-0515z.
- AWAITING APPROVAL: deploy dev/l5-btc5m-fee-rounding @ ab0ca347d5e89cb0da80be515b41fc6f37e50394, stage and arm btc5m-wwfix3-20261216-1330z for 13:30Z-15:30Z (rebuilt for a later start if approval comes after ~13:05Z). Offline package: readiness READY, no blockers; dollar/size limits byte-identical to the last campaign; 88 lane keys = last campaign's 86 + L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING=VENUE + L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD=0.05; opening taker recovery terms unchanged (cap 1.15, allowance 0.08, 20 s / 3 ticks); taker completion NO; hybrid and inventory planner off.
- Budget semantics (confirmed in code): after an opening completed at or above $1, all outstanding orders together may lower the worst-case floor by at most $0.05 below the opening's level, once per window, never re-granted after an adverse fill. Unreadable value = 0.
- NOT delivered by this candidate: a multi-level resting cheap-side ladder. It rests ONE cheap-side maker order, re-priced each step.

## (previous header) Owner approval queue (consolidated) — updated 2026-12-16 08:50Z


## Current state (2026-12-16 08:50Z) — btc5m-wwfix2-20261216-0515z ENDED 07:15Z; lane cannot submit (envelope expired) but disarm settings NOT yet applied; next candidate prepared, NOT deployed; Sports locked

- Campaign over. Watchdog sweeps 07:16Z and 07:45Z: hard expiry passed, 0 orders submitted after expiry, 0 open orders. Lane logs RESIDENT_DISARMED can_submit false, reason ENVELOPE_EXPIRED.
- DISARM PENDING: the four disarm settings on l5-btc5m-live were attempted three times (07:16Z, ~07:25Z, ~07:48Z); each approval prompt went unanswered, so nothing was changed. Needs the owner present. Watchdog expiry untouched until then.
- LIVE VENUE-SETTLED campaign total, after fees: -0.9101 over 23 traded windows (15 positive, 1 zero, 7 negative; 07:00Z no fills). Later windows: 06:40Z -0.0100, 06:45Z 0.0000, 06:50Z +0.0474, 06:55Z +0.0296, 07:05Z -0.1400, 07:10Z +0.0161. Publisher UTC-day figure moved 0.2301 -> -0.6800 = -0.9101, the same amount; 0 unresolved accounting rows, account exposure 0. Limit 2.00, no automatic stop.
- Loss split through 07:05Z (opening = fills until both sides hold 0.5): opening -0.2975, later accumulation -0.6287. By opening outcome: profitable opening (7 windows) opening +0.3400 / accumulation -0.0504; opening at or above $1 (13 windows) opening -0.2575 / accumulation -0.5783; opening never completed (05:20Z, 07:05Z) -0.3800.
- 05:25Z, 05:35Z, 06:05Z, 06:15Z (-1.2338 together): each had a taker-recovered opening above $1 (-0.01 to -0.03), then a full 0.5 lot filled alone 4-11 s later and its partner never filled (-0.215 to -0.364 each).
- Cause in code: retention check (winwin_seed.set_reserve_ok, dynamic_inventory.retention) only binds when the opening locked a profit; after an opening at or above $1 a full 0.5-a-side set is judged on hard limits only.
- AWAITING APPROVAL (not deployed, no package built): dev/l5-btc5m-fee-rounding @ 0456a641d88288fa40eb2ccd0a000a5c3a679a6c = 40edb0d5 + L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING=VENUE + L5_BTC5M_WW_LOSS_OPEN_RETAIN_BUDGET_USD=<B>. Both default unset = unchanged. Full exact-SHA regression clean (28,554 passed; 43 failures = base list; 0 new). Owner to choose B: 0 = no floor-lowering adds after an opening at or above $1; 0.05 = one cheap-side 0.12 clip; 0.10 = 0.12 clips both sides. Not tested end to end with both switches on.
- UPDATE 10:10Z: candidate is now dev/l5-btc5m-fee-rounding @ ab0ca347d5e89cb0da80be515b41fc6f37e50394 (0456a641 + one test file, no source change). End-to-end session test with both switches on, SIMULATED venue: fee switch changes no order; budget 0 sends nothing after an opening at or above $1; budget 0.05 rests cheap-side maker orders only (0.12 clip first, larger only at lower prices, each within 0.05); profitable opening and limits unchanged. Full exact-SHA regression: 28,566 passed; 43 failures = base list; 0 new. Still NOT deployed; disarm settings still pending owner.
- Audit result: the running seed controller does NOT keep a resting cheap-side ladder (one order per side, re-priced off the current bid each ~5.6 s step, blended averages, no lot ledger). The cost-anchored ladder exists in the maker-hybrid controller + inventory planner, switched off; tonight's opening recovery is not verified on that controller.

## (previous header) Owner approval queue (consolidated) — updated 2026-12-16 06:45Z


## Current state (2026-12-16 05:55Z) — btc5m-wwfix2-20261216-0515z still ARMED on 40edb0d5, unchanged; fee-rounding commit prepared, NOT deployed; Sports locked

- LIVE VENUE-SETTLED so far, after fees: 05:15Z +0.0310, 05:20Z -0.2400, 05:25Z -0.3938, 05:30Z +0.0536, 05:35Z -0.3200, 05:40Z +0.0128, 05:45Z +0.0286; total -0.8278 (campaign limit 2.00; no automatic stop). One transient order-read halt at 05:46:30Z cleared by itself; 05:50Z started with preflight PASSED.
- 05:20Z taker refusal: at the 0.65 offer the cost check charged a 0.02 fee (formula rounded UP) -> pair 1.17 > 1.15. Venue rule (docs.polymarket.us/fees): nearest cent, half to even, order total never above that. All 7 taker fills on record are at or below it (6 equal, 1 charged 0.00); 1 of 7 equals round-up.
- AWAITING APPROVAL (not deployed): dev/l5-btc5m-fee-rounding @ bdfb6d4f3b958f7b4e86e31904f36d87702af737 — switch L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING=VENUE (default unset = unchanged) uses the venue rule in the opening-recovery cost check only. Cap 1.15, allowance 0.08, booking and all limits unchanged. Focused tests pass; full exact-SHA regression in progress.
- Pre-window resting orders: NOT possible (venue). Public market status CLOSED from 99 s before the start to the start for 05:45Z (and 42 s for 05:40Z); OPEN at the first sample after.
- 05:25Z / 05:35Z losses came AFTER the opening pair: the seed controller's post-pair step posts a new 0.5-a-side set priced off current bids (winwin_seed.propose_set), the dearer side filled, its partner did not, and the heavy side was then extended. Inside the limits (unmatched 0.364 of 0.40).
- Audit: the cost-anchored complement ladder and FIFO lot ledger exist in the maker-hybrid controller (maker_hybrid.cycle_plan / pair_ledger, ww_inventory planner, c7 small paired adds) — all switched OFF on the live lane, which runs the seed controller. Missing: deep rung margins (0.17-0.32), accumulation beyond the unmatched quantity, and the approved opening recovery verified on that controller.
- UPDATE 06:45Z, LIVE VENUE-SETTLED: 05:50Z +0.0116, 05:55Z +0.0550, 06:00Z +0.1764, 06:05Z -0.2250, 06:10Z +0.1450, 06:15Z -0.2950, 06:20Z +0.0474, 06:25Z +0.0462, 06:30Z +0.0330, 06:35Z -0.0200; campaign total -0.8532 over 17 windows (11 positive, 6 negative). Still armed, unchanged; ends 07:15Z.
- Fee commit bdfb6d4f: full exact-SHA regression clean (28,537 passed; 43 failures = base list; 0 new). NOT deployed; needs owner approval + the new switch.
- Offline comparison done (SIMULATED, 33 windows, parity with live NOT achieved: -1.34 sim vs -0.97 live on 10 windows, 2 sign errors): every arm net negative; current -1.77, faster -1.87/-2.89, ladder -0.54 (a third less deployed), combined -0.73; no difference distinguishable from noise. Venue fee rounding in the cost check: slightly worse in 11 windows, better in none (accuracy fix, not a profit lever).
- Code finding (confirmed): winwin_seed.set_reserve_ok passes whenever the high-water locked profit is <= 0, so after an opening completed above $1 a full 0.5-a-side post-pair set is judged on hard limits only (05:25Z, 05:35Z). Engine's separate retention check not yet read.

## (previous header) Owner approval queue (consolidated) — updated 2026-12-16 04:56Z

## Current state (2026-12-16 04:56Z) — btc5m-wwfix2-20261216-0515z ARMED for 05:15Z-07:15Z on 40edb0d5 (owner approval ~04:45Z); Sports locked

- Owner approved 40edb0d540fdd219738e96e6f4d8ca8abf921ee9 conditional on a clean exact-SHA regression; same execution parameters and limits as the 04:00Z campaign.
- Regression on 40edb0d5 (full): 43 failures = the base list, 0 new (28,525 passed).
- Expired unsettled inventory in aggregate risk: the change touches only the unrelated-residual check; exposure and pending worst-case functions are unchanged and a seeded expired window raises both by its cost / unmatched cost while the recovery check passes.
- Sequence: lane confirmed disarmed (04:45Z window NOT_ARMED), watchdog healthy, 0 open orders -> staged disarmed + commit switched (boot 04:49:51Z: watchdog ARM_OK, headroom ARM_OK 5.2301, stale stored state demoted and re-armed for the new campaign in the same boot, transport off) -> watchdog expiry 07:15Z confirmed in sweep 04:53Z -> armed 04:53Z (boot 04:54:38Z ARM_OK).
- Ledger reconciliation before arming: publisher day figure 0.2301 = 0.3311 - 0.1010 (lane total of the stopped campaign); RESERVED, no alerts, zero CAMPAIGN_LEDGER_NOT_RECONCILED lines today.
- Monitoring owed: consecutive-window execution, opening recovery, accumulation profitability, residual exposure. No strategy changes during the campaign.

## (previous header) Owner approval queue (consolidated) — updated 2026-12-16 04:40Z

## Current state (2026-12-16 04:40Z) — all BTC5m trading DISARMED; residual-check fix 40edb0d5 awaiting owner approval; Sports locked

- btc5m-wwfix-20261216-0400z (34d2c759) stopped on owner instruction: disarmed 04:24:19Z before the 04:25Z window, 0 open orders (watchdog sweep 04:30Z), every traded window venue-settled.
- LIVE VENUE-SETTLED, 5 windows, after fees: 04:00Z -0.0800, 04:05Z +0.0078, 04:10Z -0.1900, 04:15Z +0.0550, 04:20Z +0.1062; total -0.1010. One taker order (04:00Z, fee 0.01, inside the window result). Publisher UTC-day figure 0.3311 -> 0.2301, equal to the lane total; reconciliation RESERVED, no alerts.
- Balanced opening acquired in 4 of 5 windows: 04:00Z by taker recovery (pair all-in 1.06), 04:05Z by maker recovery (pair 1.07), 04:15Z maker 0.89, 04:20Z maker 0.85. 04:10Z stayed one-legged.
- Defect (04:10Z): opening taker recovery refused UNRELATED_RESIDUAL:UNMATCHED_ELSEWHERE while the lane's own 04:05Z window was only awaiting settlement; by the time it cleared the light side was above the cap.
- Fix on dev/l5-btc5m-completion-payoff @ 40edb0d540fdd219738e96e6f4d8ca8abf921ee9 (NOT deployed): the seed opening recovery skips a pending market of this lane's own ledger whose window ended before the current one began. Open orders elsewhere, unexpired or unreadable markets, and all other taker paths keep the strict check; unsettled inventory still counts in every dollar limit. 12 consecutive-window tests added; 187 focused tests pass; full regression in progress.
- 04:00Z complements: UP ran 0.81 -> 0.91 in 14 s and 0.97 by 51 s; the post-only UP complements (0.79, 0.73) sat below a rising bid and were never reached, while the DOWN adds (0.08, 0.06) filled on the falling side. Cost of the unmatched adds 0.05 of the -0.08. No code change proposed.
- Next package built offline (nothing staged): btc5m-wwfix2-20261216-0515z, 05:15Z-07:15Z, same approved terms (cap 1.15, allowance 0.08, 20 s or 3 ticks, one taker order, completion payoff ON); READY, no blockers; dollar limits byte-identical; differs from tonight's set only in campaign identity and expiry documents. Needs owner approval for 40edb0d5.

## (previous header) Owner approval queue (consolidated) — updated 2026-12-16 03:45Z

## Current state (2026-12-16 03:45Z) — btc5m-wwfix-20261216-0400z ARMED for 04:00Z-06:00Z on 34d2c759 (owner approval ~03:28Z); Sports locked

- Owner approved 34d2c759afbde4657461474943f85e61a493f04d in place of b73dbd5f: opening taker recovery only, all-in pair cap 1.15, allowance 0.08, one taker order per window, trigger 20 s or 3 ticks, both maker completion classes on; all limits unchanged. Superseded regression on b73dbd5f stopped on owner instruction.
- Sequence: lane confirmed disarmed -> staged disarmed + commit switched (deploy 03:31Z, boot 03:32Z: watchdog ARM_OK, headroom ARM_OK 5.3311, steps NOT_ARMED) -> watchdog expiry 06:00Z confirmed in sweep 03:39Z (0 open orders) -> armed 03:40Z (boot 03:41Z: ARM_OK, state ARMED).
- Ledger reconciliation before arming: publisher day figure 0.3311 = lane 0.3169 + 0.0142; publisher reconciliation RESERVED with no alerts, no bookings without venue result, no corrections awaiting approval; zero CAMPAIGN_LEDGER_NOT_RECONCILED lines today; no taker fees booked today before this campaign.
- Reporting owed per window: balanced-core acquisition rate, maker vs taker opening cost, opening recovery losses avoided, additional matched inventory and its profit, residual losses, venue-settled net after fees.
- No strategy changes during the campaign.

## (previous header) Owner approval queue (consolidated) — updated 2026-12-16 03:22Z

## Current state (2026-12-16 03:00Z) — all BTC5m trading DISARMED; corrected Win-Win package ready for owner approval; Sports locked

- Reference campaign btc5m-ref-20261216-0050z (seed controller, a6ab5825, maker-only): stopped on owner instruction, disarmed 02:06:49Z, 0 open orders, all windows venue-settled. LIVE VENUE-SETTLED +0.3169 over 16 windows, fees 0. 13 completed-opening windows +0.9619; 3 one-legged openings (01:15Z, 01:40Z, 02:00Z) -0.6450. UTC-day total incl. C104 (+0.0142): +0.3311, lane and publisher agree.
- Root cause (seed controller): the light-side completion price is capped from the heavy side's average cost against the pair target; the adaptive-completion evaluator is advisory on this lane and never places; the two existing completion switches act only before the initial pair. So complements are under-priced after the opening and a one-legged opening is never recovered.
- Correction branch dev/l5-btc5m-completion-payoff @ b73dbd5fce1869f4111b7716fe4db30a8823f9db (base a6ab5825; NOT deployed). All default-off:
  - L5_BTC5M_WW_COMPLETION_PAYOFF (ON | ACCUMULATION): maker-only completion priced from the whole-position payoff under either outcome; never above the bid; accumulation class never locks a loss and keeps the highest locked floor; recovery class (one-legged opening only) bounded by the existing 0.05 completion loss budget.
  - L5_BTC5M_WW_OPEN_TAKER_RECOVERY=ON with _PAIR_CAP (all-in incl. fee, 0.80..1.20), _MAX_LOSS_USD (<= 0.10, cent grid, no default), optional _WAIT_S (20), _MOVE_TICKS (3), _DEADLINE_S (120), _MAX_ORDERS (1): reuses the existing hybrid opening fallback step for the seed controller; price-protected limit order; only to complete the opening core; needs the envelope taker grant; all limits, reservation and pre-send checks unchanged.
  - Arming-package generator flags --ww-open-taker-* / --ww-completion-payoff (grant validated through the lane's own parser).
- 03:22Z UPDATE: final commit is 34d2c759afbde4657461474943f85e61a493f04d (adds: half-cent allowance so 0.075 is accepted; move trigger measured from the book of the step that placed the opening). Full regression on 34d2c759: 28,513 passed, 43 failures = the base list, 0 new. Owner terms: cap 1.15, allowance 0.075, wait 20 s or 3-tick move, both maker completion classes. Package btc5m-wwfix-20261216-0345z built (READY, limits byte-identical); awaiting owner approval; nothing deployed.
- 02:00Z replay (SIMULATED): with the terms above the opening is completed by one taker order on first sight, projected loss 0.065 incl. fee, vs live -0.255. 01:40Z: 0.03 vs live -0.14. 01:15Z: 0.06 vs live -0.25. 00:50Z: no taker (maker leg fills), unchanged.
- Trial package (offline, nothing staged): cap 1.15, allowance 0.08, wait 20 s or 3-tick move, 1 taker order/window, completion payoff ON; readiness READY, no blockers; dollar limits byte-identical; differences vs the reference package = the six new keys, the envelope taker grant, campaign identity/expiry documents.
- Replays are SIMULATED decisions, not fills. Not verified: no venue fill of the new paths; 02:00Z not replayed; taker recovery never exercised live with the seed controller.

## Pending owner decisions (03:00Z)

- Approval, in the owner's own words, for: deploying b73dbd5f to the BTC5m lane (disarmed), the envelope taker grant limited to opening recovery, the cap / allowance / trigger, and staging + arming a two-hour campaign for a named slot.
- Pre-arm ledger-reconciliation gate (c32b5426) is not on this branch; the day ledger currently reconciles (+0.3311 both sides).
- Publisher fix 3005e59b daily-figure option (a/b/c); deploy of the two permanent fixes; repository privacy / identifier remediation (unchanged).

## (previous header) Owner approval queue (consolidated) — updated 2026-12-15 00:46Z (12-16)

## Current state (2026-12-16 00:46Z) — reference campaign ARMED for 00:50Z-02:50Z on a6ab5825 (owner approval ~00:16Z); Sports locked

- C104 (btc5m-c104-20261216-0000z) started cleanly at 00:00Z (no ledger block; planner on), then was disarmed at 00:12Z on owner instruction after 3 windows. LIVE SETTLED +0.0142 (+0.0076, -0.0375, +0.0441), fees 0, lane and publisher agree. Peak locked profit 0.1642, surrendered 0.1500 by two late unmatched falling-side adds (planner retain 0 let one add spend the whole cushion).
- Reference campaign btc5m-ref-20261216-0050z: Win-Win seed controller, plain opening arm; hybrid/planner/size-alternate/AB off; WW_OPEN_SYNC, OPEN_SIBLING_RESYNC, WW_STALE_LEG_TICKS, WW_COMPLETION_CONTINUOUS off; EXTEND_PROFIT_GUARD and COMPLETION_BUDGET_PRIORITY ON; maker-only (taker_allowed false); limits byte-identical to C104. Pre-arm 00:18Z headroom ARM_OK (5.01), watchdog ARM_OK; watchdog expiry 02:50Z confirmed 00:23Z; armed 00:24:51Z. Publisher untouched.
- Reporting owed: first six windows ~01:20Z; per window opening cost, adds, matched profit, residual loss, settled net, plus highest locked profit / final / surrendered; counts of pre-send refusals, extend-guard and budget-priority suppressions.
- Permanent fixes (not deployed): dev/l5-btc5m-prearm-recon c32b5426 (pre-arm live-gates incl. campaign ledger reconciliation) full regression 28,479 passed, 43 failures = base, 0 new. dev/l5-publisher-market-corrections 3005e59b (corrected markets published at corrected result) regression running.
- Core-open b2885674 regression = base; not deployed, no cell justified on net.

## Pending owner decisions (00:46Z)

- Publisher fix side effect: lane daily-loss figure becomes $0.01 less conservative for a corrected market. Options: (a) accept; (b) fold corrections into published day/lifetime totals and stop the snapshot adding them; (c) lane adds back the correction from the new corrections_reflected key.
- Deploy of the two permanent fixes (separate approval, exact SHAs) after regressions.
- Giveback control for accumulation: candidate is the existing profit-retention setting (how much locked profit an unmatched add may risk); completion re-pricing while pair <= 0.96. No change without approval.
- Opening taker option; repository privacy / identifier remediation (unchanged).

## Current state (2026-12-15 23:46Z) — C104 ARMED for 00:00Z-02:00Z on a6ab5825 (owner approval 23:2xZ); Sports locked

- 23:15Z attempt: armed, started, but every window sat out on ACCOUNT_RISK:CAMPAIGN_LEDGER_NOT_RECONCILED (19:10Z row: lane -0.215 incl. taker fee, publisher per-market row -0.205; the approved -0.01 correction is booked beside the row, not in it). No orders, no fills. Disarmed 23:22Z on owner instruction.
- Re-staged as btc5m-c104-20261216-0000z (24 windows, hard expiry 02:00Z, same SHA/config/limits). Pre-arm 23:34Z: headroom ARM_OK, watchdog ARM_OK (expiry 02:00Z). The reconciliation check is UTC-day scoped and was verified on the release code to pass from 00:00Z; live confirmation due at 00:00Z. Publisher 5a1d52f3 stays untouched during the campaign.
- First-six-window report due 00:30Z.
- Offline, in progress: (1) publisher per-market corrections in published results + lane pre-arm campaign-reconciliation check and audit of all window-blocking checks (branches dev/l5-publisher-market-corrections, dev/l5-btc5m-prearm-recon); (2) full regression on opening build dev/l5-btc5m-core-open b2885674 (default-off; replay says no cap/wait cell improves whole-window net).
- Reference comparison (winwin 081d7f99, REFERENCE_0973.md): the +0.9652 campaign btc5m-ab-20261214-0525z ran the Win-Win seed controller, not the maker-hybrid CYCLE controller C104 runs. Draft reference-controller configuration on a6ab5825 (hybrid, both taker fallbacks, size alternation, planner unset; limits byte-identical; taker_allowed false) builds READY offline.

## Pending owner decisions (23:46Z)

- After C104: run the reference (seed) controller configuration on a6ab5825 as the next bounded campaign? Needs approval for exact SHA + settings.
- Deploy of the permanent publisher/pre-arm fixes once regressions are done.
- Opening taker option (core-open): no cell justified on net; decision whether to pursue at all.
- Repository privacy / legacy identifier remediation (unchanged).

## Current state (2026-12-15 22:45Z) — C104 staged DISARMED, preflight clean, arming ~22:57Z under owner approval; Sports locked

- Publisher 5a1d52f3d2ac1735845289f34ad6bf3b41a06460 deployed 21:59Z; prior fee correction skipped as already applied; 1 allowlisted reserve row.
- Lane a6ab58251585c57347afdc7c2eff9a2406967d6c deployed disarmed. First pre-arm check refused (publisher transfer walk not finished after restart); second (22:19Z) ARM_OK on headroom and watchdog.
- Watchdog campaign expiry set to 2026-12-16T01:15Z (lane disarmed first), confirmed in sweep.
- Lane regression a6ab5825: 28,450 passed, 43 failures = base, 0 new.
- Owner's five pre-arm release checks verified (budget not regenerable, outstanding/cancel races counted, completions after cutoff, commissions once, planner enabled in staged config; first live step trace still to confirm).
- Campaign btc5m-c104-20261215-2315z: 23:15Z-01:15Z, planner ON, risk budget 0.05, C103 limits unchanged. First six windows report due 23:45Z.
- Studies complete (SIMULATED, one night): PREFILL_SIGNAL (winwin 9f2ec087) no usable pre-fill signal; CORE_ACQUISITION (open-reliability 2d0d0faf) maker 20 s then taker removes one-legged openings at break-even mean, lower variance.
- In progress: default-off maker-then-taker core opening on dev/l5-btc5m-core-open from a6ab5825; cap grid 1.00/1.02/1.05/1.10/1.20/1.31.

## Pending owner decisions (22:45Z)

- After C104: opening recovery cap above 0.98 (and code bound above 1.12 if > 1.12), max loss per order above 0.10, taker orders per window, then deploy/arm of the new exact SHA.
- Repository privacy / legacy identifier remediation (unchanged).

## Current state (2026-12-15 21:50Z) — all BTC5m trading DISARMED; Sports locked

- Publisher candidate dev/l5-publisher-commission-accounting 5a1d52f3d2ac1735845289f34ad6bf3b41a06460 (commission booked once; synthetic order ids): full regression 22,622 passed, failing set = the 50 base failures of 95ef05e4 plus one load-flaky test that fails equally on the base under load. Not deployed.
- Lane candidate dev/l5-btc5m-c104 639902a04f6ae6c52f7c4eb2b0c5c9c18c21ee5e (Win-Win inventory planner default OFF + cycle-leg-risk + taker-fee report fix + synthetic ids): full regression 28,443 passed, failing set identical to base (43). Not deployed. SHA will change if the opening-reliability correction lands.
- Win-Win controller findings (MODELED/SIMULATED, no live parity): accumulation is limited by the controller's own rules (price-fall admission, locked-profit floor, 150 s cutoff), not by capital limits; ratio does not change with core size; a risk budget does change it; no setting distinguishable from opening-only on net; all arms lose on the 91 windows because of one-legged openings. Reports: analysis/l5/btc5m/winwin_inventory/ on dev/l5-btc5m-winwin-inventory (5694cd9d).
- In progress (owner direction 21:40Z, no redesign): one-legged opening autopsy and smallest correction; $0.05 risk-budget candidate vs default; economic contribution of the 3-tick fall, 4-tick bid-distance and 150 s rules.
- Private-data safeguard on its own branch dev/l5-private-data-guard 84b840df (not a C104 dependency); exposure record docs/SECURITY_EXPOSURE_20261215.md there. Repository is public; no visibility change or history rewrite made.

## Pending owner decisions (21:50Z)

1. Deploy publisher 5a1d52f3 — needed before any campaign with taker fills.
2. C104: review package (final lane SHA pending), then approval for the exact SHA and settings (controller ON with risk budget 0.05 is a settings decision).
3. Participation block from prior-window reservation/residual under the $2.00 exposure limit (unchanged).
4. Repository privacy / legacy identifier exposure remediation (assessment in the exposure record).


## Current state (2026-12-15 20:50Z) — all BTC5m trading DISARMED; Sports locked

- C103 (c2c8bb95) closed early at owner instruction, disarmed 19:56Z. Settled per lane ledger: net -$0.415 over nine windows (venue independent settle check unreadable throughout).
- 19:10Z booked result corrected through the lowering-only publisher path (owner-approved), applied 20:23Z; reserve list back to the single pre-existing item. First attempt was refused (evidence field format) and changed nothing.
- Cycle-risk branch dev/l5-btc5m-cycle-leg-risk d21f04d78608dc89f5433481b33829421220e83c: full regression 28,334 passed; failing/erroring ids identical to base (43), 0 new.
- Permanent publisher commission fix dev/l5-publisher-commission-accounting 99cd28284f2695e97299833e7cf2b59743539d50 (parent 95ef05e4): commission booked once inside leg cost; 40 new tests pass; full regression in progress. Not deployed; needs owner approval for this SHA.
- Session-report taker-fee fix dev/l5-btc5m-taker-fee-booking 9242e8f54 (from d21f04d7): targeted tests only so far.
- Win-Win inventory controller: building on dev/l5-btc5m-winwin-inventory (default-off). Owner requires walk-throughs (30/70 and 49/51 starts, with and without reversal), comparison with C103 on identical paths and limits, and guard-interaction check before C104 review.

## Pending owner decisions (20:50Z)

1. Deploy publisher 99cd2828 (after full regression) — required before any campaign with taker fills, otherwise the reserve block repeats.
2. C104 release (lane candidate = d21f04d7 + 9242e8f54 + Win-Win controller, when validated): review package, then approval for the exact SHA.
3. Participation: a prior window's unsettled reservation/residual blocks the next opening under the $2.00 exposure limit (three C103 sit-outs). Limit change is an owner decision; not altered.
4. Opening admission at prices outside 0.40-0.60: offline evaluation in progress; live band unchanged.


## Next campaign package (prepared 14:16Z, not deployed) — btc5m-c100-20261215-1615z, 16:15-18:15Z, release 2c69f7655ee24465118d12e65a737390700e9f93

- Release: dev/l5-btc5m-cycle-f1234 = F1 ladder + F2 stale-refusal recompute + F3 cycle taker + F4 INIT partial recovery + recon accept-bound, all default OFF. All-off parity vs 0c14ada3 shown (7 sim scenarios, identical sends/cancels/open orders). Full suite: failing/erroring ids identical to base (43).
- Variant ON (68 vars): L5_BTC5M_MAKER_HYBRID_PARAMS adds ld_dynamic=true; L5_BTC5M_STALE_REFUSAL_RECOMPUTE=ON; L5_BTC5M_MAKER_CYCLE_TAKER_FALLBACK=YES (new taker path: max 0.50 qty, $0.03/order, 1 order and $0.50/window, $1.00 and $0.10 loss per campaign); L5_BTC5M_MH_INIT_PARTIAL_RECOVERY=ON. Each switch is separable.
- Variant OFF (65 vars): same release, no feature switches.
- Limits byte-identical to the current campaign; readiness READY; watchdog hard expiry would be 18:15Z.
- Earliest start 16:15Z: the lane can be redeployed only after the 16:00Z expiry (disarmed boot and validation, then arm).

## In progress (offline, default-off): latency/event-driven execution; opening admission study; submission regression bisect (owner comment 14:14Z).


## Current state (2026-12-15 13:45Z) — campaign btc5m-c99-20261215-1400z ARMED on e652c6f5; Sports locked

- 13:00Z campaign btc5m-c98-20261215-1300z stopped early: every window sat out with CAMPAIGN_LEDGER_NOT_RECONCILED (lane ledger vs account bound on 0240z). Disarmed 13:07Z; no orders sent.
- Fix e652c6f500c9930b039d594978772bd846b6fadd (branch dev/l5-btc5m-recon-accept-bound): owner-named markets whose account figure is the more conservative one reconcile. Full regression: failing set identical to 0c14ada3.
- Owner approved e652c6f5 for 14:00-16:00Z (24 windows). Validated disarmed, watchdog hard expiry 16:00Z, armed 13:40Z; pre-arm checks ARM_OK; only pre-window blockers remain.
- In parallel (offline, off by default): CYCLE F1 ladder 8023192d, F2 wake e88833f1, F3 taker a3f32458, F4 partial recovery fb8d55e8; integration branch dev/l5-btc5m-cycle-f1234 in regression.


## Current state (2026-12-15 12:45Z) — campaign btc5m-c98-20261215-1300z ARMED on 0c14ada3; Sports locked

- Step A done: publisher on 95ef05e4; 0240z accepted at the conservative bound (correction path preserved).
- Step C done: 0c14ada3 validated disarmed (CYCLE+FALLBACK, params valid, INIT pair prevalidate ON, no submissions, watchdog registry OK).
- Step D: watchdog hard expiry 15:00Z confirmed in sweep; lane armed 12:42Z, pre-arm checks ARM_OK; remaining blockers are pre-window only.

## Pending owner decisions (12:45Z)

1. Publisher sibling transport-retry fix ee57a02966f23a47c1cd43b60391876fd5038796 (branch dev/l5-publisher-sibling-transport-retry, parent 95ef05e4): transport faults no longer spend venue-cost attestation attempts (cap 48). 39 new tests; full-suite failure set identical to 95ef05e4. Not deployed; needs approval for this SHA.
2. 0240z stays at the bound under that fix. Options: count only the proven transport attempt as un-spent, or a one-off owner-named reopen for an exact SHA.

## Current state (2026-12-15 12:10Z) — consolidated package ready; lane DISARMED; Sports locked
- Release `0c14ada314eb76d6a7b2ef66104ead3a3c1d3c00`: 0.96 preferred all-in; exposure-reducing top-rung completion up to 0.98 all-in when the 0.96 price is off the touch. Full regression: no new failures.
- 0240z is the only unresolved market on the publisher. Accepting it at the bound leaves a later venue-confirmed restatement possible (proven at publisher SHA 95ef05e4).
- Watchdog healthy (0 open orders, halt clear).
- Package `btc5m-c98-20261215-1300z` (13:00–15:00Z): limits byte-identical to the last campaign; readiness READY.

## Pending owner decisions (12:10Z)
1. Steps A–C:
   - publisher `L5_ACCEPT_BOUND_MARKETS` += 0240z, plus redeploy (optional daily halt 50 → 5);
   - watchdog check;
   - lane → 0c14ada3 DISARMED (stage set), exact-SHA validation.
2. Step D: arm 13:00–15:00Z (taker fallback ≤ 0.98 all-in, or maker-only) + watchdog hard expiry 15:00Z.


## Current state (2026-12-15 04:20Z) — revised release 0c14ada3 ready; lane DISARMED; Sports locked
- Release `0c14ada314eb76d6a7b2ef66104ead3a3c1d3c00` (`dev/l5-btc5m-cycle-096`):
  - 0.96 all-in for acquisition and preferred completion;
  - exposure-reducing top-rung completion up to 0.98 all-in, only when the 0.96 price is off the touch, and the opening fallback all-in ≤ 0.98;
  - INIT-pair pre-validation; resident on pre-arm refusal.
  - Full regression: no new failures (43 = 43 pre-existing ids).
- Package `btc5m-c98-20261215-0500z` (05:00–07:00Z): limits byte-identical to the last campaign, readiness READY.
- 0240z: owner acceptance at the bound does not block a later venue-confirmed correction (owner-approved restatement path, proven at publisher SHA 95ef05e4). Keep it accepted after a restatement.

## Check-in 04:45Z
- No change: lane disarmed (exited, db5aba52); no new deployments. Release branch at 0c14ada3 and this branch at 0ad95122 confirmed on the remote.
- The 05:00Z start is no longer feasible. The approved sequence (publisher redeploy, reconciled snapshot, lane deploy disarmed and validation) needs about 30 minutes from approval. The package is regenerated in about a minute for the first 5-minute boundary after that; limits unchanged.

## Pending owner decisions (04:20Z)
1. Publisher: accept 0240z at the bound + redeploy (95ef05e4); optional daily halt 50 → 5 in the same redeploy.
2. Deploy lane 0c14ada3 disarmed for the exact-SHA validation.
3. Arm 05:00–07:00Z (taker fallback ≤ 0.98 all-in, or maker-only).


## Current state (2026-12-15 03:30Z) — campaign closed; corrected release 2e1456c6 prepared offline
- The 02:10Z campaign is closed. Closeout on #251 (comment 7721847554). Lane 455e6e7f disarmed (exited on a pre-arm refusal). The watchdog and publisher are unchanged. Sports stays locked.
- Corrected release on `dev/l5-btc5m-cycle-096` at `2e1456c604b55920404095f83f2d3e1f7977127b`:
  - every completed CYCLE pair is ≤ 0.96 all-in, fees and fallback included (rung caps 0.96/0.94/0.88);
  - MH_INIT pair pre-validated as a set (`L5_BTC5M_MH_INIT_PAIR_PREVALIDATE=ON`);
  - the lane stays resident on a pre-arm refusal (`L5_BTC5M_RESIDENT_WHEN_DISARMED=YES`);
  - no duplicate (side, price) orders.
- The 2-hour campaign package is built offline. Limits are byte-identical to the last campaign; readiness READY. Placeholder T0, regenerated for the approved time.
- Settlement blocker: the 0240z cost attestation went final while the lane's fills feed was down. The publisher books it at the bound and every loss gate refuses until the owner accepts it.

## Pending owner decisions (03:30Z)
1. Accept the 0240z market at the bound (publisher `L5_ACCEPT_BOUND_MARKETS` + publisher redeploy, same SHA).
2. Optional, in the same redeploy: publisher `L5_DAILY_REALIZED_LOSS_HALT_USD` 50 → 5 (code default and floor 5).
3. Deploy lane 2e1456c6 disarmed with the package vars for the exact-SHA disarmed validation.
4. Arm the 2-hour campaign (start time to be named). Taker fallback YES under the 0.96 all-in cap, or maker-only.
5. Optional: `L5_BTC5M_EVENT_WAKEUP=ON` (existing, default-off, no live history).


## Current state (2026-12-15 02:45Z) — Package 1 ARMED and running (02:10-04:10Z)
- Lane `455e6e7f` deployment db88704c ARMED 01:59Z for btc5m-mhfb-20261215-0210z; watchdog hard expiry 04:10Z. Taker completion off; Sports locked; no mid-campaign changes.
- Findings so far (detail in the session report, no account data here): first window all opening sends refused by the pre-send book guard in a fast market; a later window completed CYCLE pairs maker-only at zero fees and closed Win-Win; the CYCLE first completion rung (margin 0.02) allows a completed pair at 0.98, above the 0.96 spring discipline (the 0.96 limit applies to straddle completion only); lane settlement verification against the venue remains UNVERIFIED for every window.
- Offline investigation requested on #251 (02:13Z): execution responsiveness, read-only.

## Pending owner decisions (02:45Z)
1. Continue the armed campaign as approved, or disarm now (disarm is always permitted).
2. For the next release: CYCLE completion margin floor consistent with the 0.96 discipline (default-off correction, new SHA, regression).

## Current state (2026-12-15 01:54Z) — preflight PASSED disarmed; awaiting owner arming authorization
- Settlement evidence (pin d86ae69e...) applied on publisher redeploy of `95ef05e4` (deployment 88d3430b); journal resumed from its 01:23Z checkpoint (3-page short pass); headroom unchanged. Transfer history complete about 01:50Z; snapshot RESERVED, 1 allowlisted reserve item.
- Watchdog healthy 01:51Z. Lane `455e6e7f` deployment ea1a4669, DISARMED: venue preflight PASSED, prearm headroom PASSED, prearm watchdog ARM_OK. Remaining blockers are only the disarm switches and the not-yet-started window.
- Package 1: campaign btc5m-mhfb-20261215-0210z, T0 02:10Z, 24 windows, hard expiry 04:10Z; limits byte-identical to C4.

## Pending owner decisions (01:54Z)
1. Explicit live arming authorization for `455e6e7f`, campaign btc5m-mhfb-20261215-0210z (arm by about 02:07Z for the 02:10Z start).

## Current state (2026-12-15 01:40Z) — journal pass complete; lane preflight REFUSED; lane DISARMED
- Journal complete pass recorded 01:23:44Z; accounting snapshot OK. Publisher NOT redeployed (conditional recovery approval for `2f233b06` not triggered).
- Watchdog healthy. Package 1 rebuilt for T0 02:10Z on `455e6e7f` (READY; limits byte-identical to C4). Lane redeployed DISARMED; prearm headroom gate REFUSED: RESERVE_ALLOWLIST:ITEM_COUNT_MISMATCH. Two small worst-case reserves from the 2026-12-14 19:00Z campaign are not covered by the allowlist (its hard cap is a code constant and cannot cover them).
- Prepared offline, existing supported path: publisher `L5_ACCOUNT_SETTLEMENT_EVIDENCE` list (2 entries, venue public status RESOLVED) with pin `d86ae69e782f3d83eeea7f7c47cf94a13a1b0542aa360a9d10e4ad8d98771f28`. Headroom unchanged by it.

## Pending owner decisions (01:40Z)
1. Set the settlement-evidence list and pin on `l5-pmus-live` and redeploy the publisher on `95ef05e4`, then re-run lane preflight and rebuild Package 1 for the next feasible T0.
2. After preflight passes: explicit live arming authorization.

## Current state (2026-12-15 01:15Z) — journal full walk in progress; lane DISARMED; contingency ready offline
- Journal full walk running since about 00:37Z with no failures; no rate-limit responses since 00:36Z. Accounting snapshot still JOURNAL_PASS_STALE; expected to clear about 01:35-01:40Z. Package 1 will be rebuilt for the next feasible start once it clears.
- Cause of the three restarts: one 429 on the journal's own request, then two local limiter refusals (VenueThrottled) during cool-offs caused by other activity-feed readers' 429s. Five readers were walking the feed at once.
- Why it restarted from page 1: by design, a failed complete walk is dropped. No supported mid-walk resume existed; the boot checkpoint only helps when the last pass is under 6 h old.
- Contingency (NOT deployed): `2f233b0663a644b4f9a2766c403dd67fad5e3b61`, branch `dev/l5-journal-walk-resume`, on `95ef05e4`. Default-off flag `L5_ACCOUNT_JOURNAL_WALK_RESUME=1` keeps a complete walk's cursor after a transport fault and retries the same page (6 consecutive faults still drop it; ingest errors still drop it; a pass is still recorded only at end of feed). 12 new tests. Full regression: 36 failed, 22,595 passed, 14 errors; the 36 failures are identical to the `95ef05e4` baseline and the 14 errors are the known `test_pmus_status_live_handoff` errors.
- Operational note: avoid restarting the publisher more than 6 h after its last complete journal pass.

## Pending owner decisions (01:15Z)
1. Only if the journal walk fails again: deploy `2f233b06` to `l5-pmus-live` with `L5_ACCOUNT_JOURNAL_WALK_RESUME=1` (the redeploy restarts the journal walk once).

## Current state (2026-12-15 00:45Z) — publisher on 95ef05e4; lane DISARMED, waiting for the accounting snapshot
- Owner approved (in their own words) deploying `95ef05e4` with `L5_EQUITY_FEED_BACKGROUND=1` and `L5_EQUITY_FEED_PAGES_PER_STEP=8`, then Package 1 on `455e6e7f` at the earliest feasible start, if every check passes.
- Deployed 00:06Z (deployment `5b54c872`). The watchdog was healthy beforehand.
- Transfer-history read: COMPLETE, END_OF_FEED, 405 pages in 634 s; the equity refusal is cleared. The 15-minute refresh is running.
- Accounting snapshot: REFUSED (CASH_NOT_READ, then JOURNAL_PASS_STALE). The boot came more than 6 h after the journal's last complete pass (about 18:27Z), so the journal must re-read the whole feed with no short passes beside it. That rule is pre-existing.
- The journal's full walk failed at 00:33Z (HTTP error) and twice more at 00:35 and 00:36 (venue throttling), and restarted from page 0. There have been no failures since 00:36. The publisher logged 5 rate-limit responses in total, all recovered.
- Package 1 for 00:40Z was built and checked (READY; only times, IDs and digests differ) but NOT used. It must be rebuilt for the next feasible start.

## Pending owner decisions (00:45Z)
1. Only if the journal keeps failing: whether the background walker should yield while another account-activity walk is running. This would be a code change needing a new SHA and approval.

## Current state (2026-12-14 23:45Z) — publisher pace fix built, awaiting deploy approval
- Publisher `l5-pmus-live` remains on `1b760ac0` (all 15 approved commits; ceiling $100). Lane on `455e6e7f`, DISARMED. Sports locked. Watchdog healthy.
- Pace fix candidate: `95ef05e4f9af990cb9826a73783246bfeeba5260` (branch `dev/l5-publisher-feed-pages-per-step`, on `1b760ac0`). Opt-in background transfer walker, 8 pages per step, gated behind the publisher's own trading reads; resume-retry backoff 5 s doubling to 60 s.
- Campaign-conditions model (3 h, 36 windows): continuously fresh in every realistic scenario; max read age 1,654–1,806 s against the 2,100 s limit. Stated envelope: about 600 feed pages under every stress at once (today about 420). STALE_S, REFRESH_S and all limits are unchanged.
- Full regression on `95ef05e4`: 36 failed, 22,583 passed, 14 errors. The 36 failures and 14 errors are the same tests as on `1b760ac0` (unrelated to this change); 83 new pace tests pass.

## Pending owner decisions (23:45Z)
1. Deploy `95ef05e4` to `l5-pmus-live` with `L5_EQUITY_FEED_BACKGROUND=1` and `L5_EQUITY_FEED_PAGES_PER_STEP=8`, once the regression has been reported.
2. Package 1 on `455e6e7f`: a new T0 after deployment and fresh preflight (the 23:10Z T0 has lapsed).

## Current state (2026-12-14 22:55Z) — PREFLIGHT BLOCKER, lane disarmed (exited at boot)
- Publisher l5-pmus-live is on 1b760ac0 (deployment 71322229). It contains all 15 commits between ee6710f1 and 4ffc5306; ceiling constant $100. Venue-authoritative block OK at 22:45:04Z: ceiling 100, headroom 25.8929.
- Lane l5-btc5m-live deployed disarmed on 455e6e7f (deployment c3cdbd3c) with the P1 package for T0 23:10Z (btc5m-mhfb-20261214-2310z). At 22:46:52Z it refused before arming: PREARM_HEADROOM_REFUSED:ACCOUNT_SNAPSHOT:RECONCILIATION_UNRECONCILED (EQUITY_BASELINE:EQUITY_TRANSFERS_NOT_ESTABLISHED). It exited cleanly: no state written, 0 orders.
- Root cause: the equity-baseline transfer read (src/l5_equity_feed.py) must walk the whole venue activity feed to `eof`. It does 2 pages per step, the result is stale after STALE_S = 2100 s, and a new walk starts REFRESH_S = 900 s after the last one completes. The feed is now about 380+ pages, so a walk takes roughly 45–50 min, longer than the stale limit. The old 4ffc5306 publisher showed the same condition at 22:14Z (STALE, 376 pages into the walk), so this is not caused by the publisher fix. MAX_PAGES = 800 is a later hard ceiling.
- The lane re-checks the equity block before every new order. Whenever the transfer read is stale (about 25 of every 60 min), all new exposure is refused, including completion orders.
- Watchdog healthy, 0 open orders; Sports locked; hard expiry not changed.

## Pending owner decisions (22:55Z)
1. Publisher change to make the transfer walk finish well inside STALE_S, e.g. an env-configurable PAGES_PER_STEP (default 2 unchanged; proposed 8), no change to STALE_S, REFRESH_S or any limit. Needs a new SHA, a regression and your approval.
2. Package 1 (455e6e7f) then re-runs preflight at the next feasible T0.

## Current state (2026-12-14 22:30Z) — PREFLIGHT BLOCKER, lane remains disarmed
- 22:15Z: publisher l5-pmus-live deployed at approved ee6710f1 (deployment c561137d).
- First snapshot (22:19Z): REFUSED CEILING_ABOVE_AUTHORIZED.
- Cause (operator error): ee6710f1 was built on 6527c988, but the publisher had been running 4ffc5306 (dev/l5-publisher-journal-pass-fix) since 12-12. ee6710f1 therefore dropped 15 owner-approved publisher commits, including 761f86d5 (authorized lifetime ceiling $85 -> $100), settlement evidence, RESULT corrections and the unexplained-credit pin. With the code constant back at $85, the account ceiling of $100 was refused (fail closed). No orders were placed; the lane was down and disarmed throughout.
- 22:22Z: publisher restored to 4ffc5306 (deployment c6e514c3). The boot reports the stored corrections as already applied, so the journal is intact.
- The same fix has been rebased onto 4ffc5306 as 1b760ac01468e499073d8759a93486f4173ca9c8 (branch dev/l5-publisher-fast-settle-v2). It is a clean cherry-pick of the 3 files; the targeted publisher tests pass (126), and the full regression against the 4ffc5306 baseline shows 0 new failures (36 failed and 14 errors, identical ids on both; 22500 vs 22457 passed, +43 new tests).
- Package 1 (455e6e7f) has NOT been deployed or armed.

## Pending owner decisions (22:30Z)
1. Approve publisher 1b760ac0 (replacing ee6710f1) for l5-pmus-live; flags already set: FEED_SKIP_NEVER_SENT=1, MISMATCH_REFRESH_S=60. OR approve running Package 1 on the restored 4ffc5306 publisher without the fast-settle fix.
2. Package 1 (455e6e7f) then starts at the next feasible T0 after fresh preflight.

## Current state (2026-12-14 21:45Z)
- BTC5m lane disarmed, 0 open orders; Sports locked. No deploys.
- Pushed, full regression clean:
  - BTC5m maker-only release ef2727ad0a6d75d90664f163eace11a5d6500bfe;
  - publisher fix ee6710f124aca860ed9aec5b03b0556bba16a641.
- Hybrid branch dev/l5-btc5m-taker-open-hybrid (local):
  - H1 commit 17938f42: full regression clean apart from one disk-space flaky wallet test, which passes on rerun;
  - CYCLE (maker-first + fallback + continuous cycles + ladder-down, ld_max_adds) is being committed.
- Offline (MODELLED, fee 0.0695, rebate separate):
  - no hybrid beats the all-maker baseline;
  - CYCLE+LD with max 1 add is the least bad;
  - the fallback costs about 0.03/window;
  - the price path type drives results.
- Fees verified: API taker coefficient 0.0695 and a 70% API taker rebate paid daily (11-21 to 12-31). Neither has been verified as credited to our account yet.

## Pending owner decisions (21:45Z)
1. Deploy publisher ee6710f1 (L5_BTC5M_FEED_SKIP_NEVER_SENT=1, L5_POSITION_MISMATCH_REFRESH_S=60). Recommended before any hybrid campaign.
2. Hybrid live packages (to follow, exact SHA). Each requires a taker_allowed envelope grant; dollar limits unchanged:
   - CYCLE + fallback (priority);
   - CYCLE without fallback;
   - H1.
3. Maker-only ef2727ad campaign (superseded by the hybrids unless the owner prefers it).


## Current state (2026-12-14 20:45Z)
- BTC5m lane disarmed, 0 open orders; Sports locked. No deploys since the 19:21Z stop.
- Pushed: BTC5m release ef2727ad0a6d75d90664f163eace11a5d6500bfe (dev/l5-btc5m-exec-corrections-v3). Full regression: 0 new failures (43 baseline ids).
- Pushed: publisher fix ee6710f124aca860ed9aec5b03b0556bba16a641 (dev/l5-publisher-fast-settle). Full regression: 0 new failures vs deployed 6527c988. Default-OFF flags: L5_BTC5M_FEED_SKIP_NEVER_SENT, L5_POSITION_MISMATCH_REFRESH_S. This is the root cause of the post-window settlement blocks.
- Offline economics (MODELLED): maker-only fills edge ~0 (+$0.0021/share, CI ±0.024); no controller-limit lever is material.
- In progress:
  - maker/taker hybrid offline study (A–D + taker-open caps 1.00–1.06), which selects the live config;
  - live hybrid implementation (taker-open pair + immediate C7 maker rests; H2 + selective taker completion) on dev/l5-btc5m-taker-open-hybrid.

## Pending owner decisions (20:45Z)
1. Deploy publisher ee6710f1 to l5-pmus-live with L5_BTC5M_FEED_SKIP_NEVER_SENT=1 and L5_POSITION_MISMATCH_REFRESH_S=60 (shared with Sports; neither flag touches Sports).
2. Arm maker-only BTC5m ef2727ad (24 windows, limits unchanged; start time to choose; fresh preflight).
3. To follow: hybrid H1/H2 release SHA and campaign packages. This requires granting taker permission (envelope taker_allowed) for the test; dollar limits are unchanged.


## Current state (2026-12-14 19:50Z)
- BTC5m campaign btc5m-size-20261214-1900z stopped at the owner's instruction at 19:21Z. Lane disarmed (the fail-closed boot refusal is expected; nothing is running). Watchdog healthy, 0 open orders. Sports locked.
- Settled net for 1900z–1915z: -0.0023, matching the venue exactly. Recordings are preserved in scratchpad camp1900/.
- Release candidate dev/l5-btc5m-exec-corrections-v3 @ ef2727ad0a6d75d90664f163eace11a5d6500bfe (not yet pushed; full regression running):
  - pre-validated opening pair with exact-id rollback and orphan withdrawal;
  - presend touch tolerance of (1,2) ticks;
  - the L5_ALLOWLIST_OWN_SETTLED_LAG_TOLERANT flag.
  - All are default OFF.
- Package go25 (scratchpad):
  - provisional T0 20:30Z, campaign btc5m-size-20261214-2030z;
  - limits byte-identical to C4, 0.5/1.0 alternation unchanged, maker-only;
  - readiness True. It must be rebuilt for the actual T0.
- The publisher (l5-pmus-live) books settlements late, which caused the remaining blockers. An offline fix is being investigated; any publisher deploy needs owner approval.

## Pending owner decisions (19:50Z)
1. Arming of ef2727ad (after the regression shows no new failures, the push, and a fresh preflight). Owner approval of the exact SHA and the start time is required.
2. Later: publisher fast-settle change (SHA to follow).


## Current state (2026-12-14 02:45Z)
- BTC5m lane l5-btc5m-live disarmed (self-disarmed after the 23:35–00:35Z Arm D campaign, provisional net -0.1255). Watchdog healthy, 0 open orders. Sports disarmed.
- Arm D + two-unsettled release fc64b2ea52204dc1ff28e69c7663bf881091bf5a (dev/l5-btc5m-two-unsettled): full suite no new failures vs the 43-id baseline; 12-window package ready (offline). 03:00Z window missed for lack of approval.
- Campaign 7 inventory-first controller (dev/l5-btc5m-prepair-adds): in implementation, scope frozen; no SHA yet.
- Account reconciliation (account_history 0e75685b run script): awaiting owner run.

## Pending owner decisions (02:45Z)
1. Approve Arm D release fc64b2ea for a 12-window maker-only campaign (next whole hour), L5_BTC5M_MAX_UNSETTLED_WINDOWS=2, settle retry off, limits unchanged. Package rebuilt for the chosen start.
2. Run the read-only reconciliation command (previously provided).
3. Later: Campaign 7 bounded 12-window package once its regression passes.

## Current state (2026-12-12 16:45Z)
- Publisher deploying 4ffc5306 (owner-approved; unexplained-credit pin fb50b80e). Prior boot 217b783c (16:36Z): all 30 corrections + 28 settlements applied; realized -94.0221, reserve -0.16 (0150z only), lifetime headroom 5.8179.
- Open before live: equity baseline reason (expected to clear after walk ~17:25Z), 0.82 alert (expected cleared by 4ffc5306), 0150z -0.16 (quantified-reserve lane policy in progress).
- A/B/C release ed2dac9c approved (not armed). Pair-economics Win-Win agent running.
- BTC5m disarmed, sports locked.

## Current state (2026-12-12 14:45Z)
- No deploys since 16db56f9 (publisher 761f86d5, 13:35Z). Recorder bb20df83 SUCCESS. BTC5m disarmed, sports locked.
- Status RESERVED, no reasons; alert REWARD_TRANSFER_ATTRIBUTION_OPEN:10.82. Lifetime headroom +5.82, new-exposure headroom 5.70.
- Win-Win seed controller built at 5619fd81 (dev/l5-btc5m-divergence-accum), default off, 90 tests; simulation negative for all policies.

## Pending owner decisions (14:45Z)
1. Approve ed2dac9cb2089ea746dcf189cc67d3757936d2e0 (logging-only profit_trace) as A/B/C release in place of 531a4aad, parameters unchanged. Release only, not arming.
2. Approve deploying 92fcfdc9 to the publisher alone with L5_ACCOUNT_RESERVE_LOG_EVIDENCE=1 (report-only) to finalize the 59-item lists.
3. Owner statement: the 2026-09-06 $10.00 transfer — own deposit or promotional bonus.

## Current state (2026-12-12 13:45Z)
- Publisher on 761f86d5 (deployment 16db56f9) with the $100 ceiling, owner-approved. Lane ceiling variable set to 100 (takes effect on next lane deploy).
- Lifetime headroom +5.8179. Realized -80.3086 and reserve -13.8735 unchanged.
- Status UNRECONCILED. Reason EQUITY_BASELINE:EQUITY_TRANSFERS_NOT_ESTABLISHED; alert REWARD_TRANSFER_ATTRIBUTION_OPEN:10.82. Venue walk running.
- A/B/C campaign candidate 531a4aad (owner-accepted, pending preflight and authorization). Preflight agent running.
- Recorder bb20df83 healthy. Upload variables removed (owner-verified). Bucket kept until retrieval after the campaign.
- BTC5m disarmed, sports locked.

## Pending owner decisions (13:45Z)
- None until reconciliation passes. Then: live authorization of the 24-window A/B/C campaign on 531a4aad.

## Current state (2026-12-12 08:45Z)
- BTC5m disarmed, sports locked. Publisher on 2ea91135, report-only.
- Extended recon release a019a45c (dev/l5-publisher-recon-release, supersedes 369b2738):
  - per-reserve holdings logging and unmatched-transfer logging;
  - owner-pinned settlement-evidence path and UNBOOKED loss booking, both default off.
- All 29 reserve markets are resolved per public venue data. zhavit-sukiho -1.84 is a real loss. The 28 windows' release is between 0 and 4.48, needing the holdings logs.
- Recorder cleanup/upload agent is waiting on an owner permission prompt.

## Pending owner decisions (08:45Z)
1. Deploy a019a45c to the publisher with no lists set (logging only).
2. Arming gate: strict RECONCILED (A) or narrow RESERVED exception (B).

## Current state (2026-12-12 06:45Z)
- BTC5m disarmed, sports locked. Watchdog healthy.
- Publisher running 2ea91135 (becc8d8a), report-only. Venue walk completed 05:41Z: 646 markets, no market contradicted.
- UTR (+5.00) and Valorant (+0.25 vs booked -5.45) verified by venue records. Not booked. Headroom still -9.18.
- Recon release 369b2738 (dev/l5-publisher-recon-release) built offline:
  - adds sale handling to the cash check and an owner-pinned raise path, default off;
  - 316/317 tests pass; the single failure is environmental and also fails on 2ea91135.
- Even with list 1 applied, status would be RESERVED, not RECONCILED, because of about -6.32 settlement-unknown reserves and the 10.82 reward alert.
- Recorder cleanup/upload agent is waiting on an owner permission prompt.

## Pending owner decisions (06:45Z)
1. Deploy 369b2738 to the publisher, with list 1 raises (UTR, Valorant) pinned after the walk confirms them.
2. Arming gate: keep strict RECONCILED (A), or build offline a narrow RESERVED exception (B).

## Current state (2026-12-12 05:45Z)
- BTC5m disarmed (lane e8fe8226, 0 open orders). Sports locked. Watchdog healthy.
- Publisher: owner-approved report-only fix 2ea91135 (venue walk resumes after errors) being deployed and monitored; walk not yet complete.
- Reconciliation: UNRECONCILED, headroom about -9.18. No upward correction verified except a negligible one.
  - The 4 disputed markets are BTC 11-18 1535/1540/1545/1605z (fee corrections, already booked).
- A/B/C packages ready on dev/l5-btc5m-profit-lock 190b6375 (release fcd52313):
  - PACKAGE_FULL needs headroom >= 2.50.
  - PACKAGE_REDUCED needs headroom >= 0.65.
  - Generator command corrected (dynamic sizing OFF, dynamic accumulation ON, hybrid C with taker locked off).
- Recorder: preview showed 13 raw-tape files (Dec 7 19Z to Dec 8 07Z) to delete. Owner approved real cleanup and the upload release; agent executing.

## Pending owner decisions (05:45Z)
- None new. Arming request waits on verified headroom.

## Current state (2026-12-12 04:45Z)
- BTC5m lane DISARMED, 0 open orders; sports LOCKED. Watchdog healthy.
- Publisher on 6adac4bd (report-only parser fix, deployment 8e11699e). Booked nothing. Unquantified markets 0 and bookings without venue result 0; upward pending 17.37 (32 markets). Headroom -9.18, UNRECONCILED. Venue-basis walks failed after boot (throttled / HTTP error); confirmation of Valorant/UTR is pending.
- Journal sales change bc247cef (offline, not deployed).
- A/B/C package ready: release fcd52313 (dev/l5-btc5m-profit-lock). Full suite gives the same 43 baseline failures. Spec in analysis/l5/btc5m/profit_lock/PACKAGE_DRAFT.md.
- Recorder: export release 3a492b43 NOT deployed. Precondition failed: volume near the 5 GiB floor and the calib capture refusing writes intermittently since 12-11. Upload mode (option C) is being built offline.
- Raw-id guard on 4 branches; exposure documented in docs/security/ORDER_ID_EXPOSURE.md.

## Pending owner decisions (04:45Z)
1. Upward corrections Valorant +5.70 and UTR +5.00, once venue-confirmed (would bring headroom to about +1.52).
2. A/B/C live campaign authorization (exact SHA, window, limits) once headroom > 0 and the account is RECONCILED.
3. Bucket creation and recorder upload release, once ready.

## Current state (2026-12-12 03:45Z)
- BTC5m lane PAUSED and DISARMED; 0 open orders. Sports LOCKED. Nothing deployed. Headroom -9.18, UNRECONCILED.
- Safety-only candidate dev/l5-btc5m-fcv-safety cfc9c68c (bd3bfbe9 + watchdog gate, deploy sequencing, headroom gate). Clean full-suite comparison and risk-feed check are in progress.
- 61/61 positive-campaign windows venue-confirmed: +0.181 total.
- Bosona 2,044 intervals (5395cbeb): the edge fails the chronological holdout (early half about breakeven). Sizing is close to fixed-share. Incentives can't be attributed to BTC5m.
- 60-market dry-run diff reviewed (scratchpad only): no path to positive headroom. Even with every upward row it stays at -2.58.

## Pending owner decisions (03:45Z)
1. Book the 28 unbooked sports losses (-7.55)? Moves them from reserve to realized; headroom unchanged. The 4 fee rows must NOT be re-booked.

## Current state (2026-12-12 02:45Z)
- BTC5m lane PAUSED and DISARMED; 0 open orders. Sports LOCKED. Nothing deployed.
- 4 fee corrections booked at 23:17Z (hash verified). Headroom still -9.18 (UNRECONCILED). A new publisher dry-run diff (60 markets, net -1.47) is NOT booked and is being reviewed.
- Bosona/almach reconstruction, 1,101 / 1,075 windows (3794aec6): both positive in total (+8,719 / +7,262), but the 95% CIs include zero. The advantage comes from cheaper completion after waiting for the price to move (completion price 0.39 vs L5 0.57). No controller change yet.
- In progress (offline): bd3bfbe9 + safety-only release branch, venue confirmation of the positive campaigns, replay-bias calibration, and patient completion within 0.96 and the hard caps.

## Pending owner decisions (02:45Z)
- None. A future release candidate would need explicit approval for an exact SHA.

## Current state (2026-12-12 00:45Z)
- BTC5m lane PAUSED and DISARMED; 0 open orders. Lifetime ceiling unchanged. Nothing deployed since 23:45Z.
- 4 fee corrections: still pending at the next complete publisher feed pass (~01:44Z).
- Held-out replay (95616d87, MODELLED, 71 windows, conservative fills): baseline net -1.67 vs full controller -2.67. The controller matches more (+2.39 vs +0.86) but residual doubles (-5.06 vs -2.53). Per-lot vs average-cost: noise. Open-from-flat: no net gain. NOT promoted; no release prepared.
- Regression: the 26 extra failures came from a sparse tree without data/; 0 regressions. The 43-id baseline is committed (97ada50a).
- Offline: residual attribution, ablations and a residual-budget candidate are in progress (4675e3e1 pushed); a fresh chronological holdout is required.
- Chained handover stays OFF.

## Pending owner decisions (00:45Z)
- None new. Per-lot pricing is authorized for offline use only; live activation needs separate approval.

## Current state (2026-12-11 23:45Z)
- BTC5m lane still PAUSED and DISARMED; 0 open orders. Lifetime ceiling unchanged (owner).
- Owner-approved 4 BTC fee corrections (-0.52): publisher on 4c75f54e (deployment 8199ba85) with hash-pinned apply list; applies at next complete feed pass (~01:44Z). Headroom unchanged by it.
- Accumulation controller c26284a0 (dev/l5-btc5m-accum-controller, default OFF): quote refresh, replenishment, per-lot completion, dynamic sizing, inventory policy; 41 new tests. Held-out replay and baseline-drift triage (69 vs 43 failing ids, none in BTC5m) running.
- Chained handover 8dd3426bf stays OFF (owner).

## Pending owner decisions (23:45Z)
1. Per-lot 0.96 completion cap in the controller (window blended pair cost may exceed 0.96).


## Current state (2026-12-11 22:45Z)
- BTC5m lane PAUSED and DISARMED at owner request (22:11Z: L5_SUBMIT_PAUSE=1, L5_BTC5M_LIVE empty, L5_SHADOW_ONLY=1); watchdog 0 open orders. Campaign btc5m-integ24-20261211-2110z stopped after 2210z; provisional (lane own-oracle) 13 windows matched +0.0861 / residual -0.1622 / net -0.0761.
- Publisher redeployed on owner-approved reconciliation fix ab6242f7 (deployment 60f615c7). Conservative lifetime headroom remains negative vs the unchanged $85 ceiling; status UNRECONCILED. Account figures are not recorded in this public file.
- Offline, pushed, not deployed: capacity report 8f073948; successor tool + chained handover 8dd3426bf (includes headroom gate and its Dockerfile fix); lifetime headroom gate 6590fa0c (do NOT deploy alone: image misses its module); publisher fix ab6242f7 (deployed); acquisition-quality candidate 1a40b574 (default OFF; worse on held-out under conservative fills: do not enable).

## Pending owner decisions (22:45Z)
1. Book the 4 venue-verified BTC 2026-11-18 fee-gap corrections (one-off journal append + publisher restart). Other diff rows lack per-fill venue evidence.
2. Lifetime ceiling: headroom is negative on verified figures; arming is blocked until it is positive. Owner-only decision; not proposed here.
3. Chained successor handover (default OFF) vs CLAUDE.md no-relaunch rule.


## Current state (2026-12-11 21:45Z)
- Owner-approved campaign btc5m-integ24-20261211-2110z ARMED and running on e8fe8226 (lane deployment 05338ded, watchdog f0ef2186 redeployed alone first, expiry 23:10Z). Pre-arm gate ARM_OK first attempt; START preflight PASSED at 21:10Z; no halts; MAKER_EXEC FACTORIAL and SEG_SIZING active in STEP logs. Gross campaign losses $0.0059 of $2.00 at 21:22Z. Limits unchanged.

## Pending owner decision
1. Next campaign package (23:10Z start, same release/settings/limits) to be prepared by 22:50Z for approval before this campaign expires.


## Current state (2026-12-11 20:45Z)
- Owner-approved 20:45Z campaign btc5m-integ24-20261211-2045z NOT started: a Railway call stalled 11 min, so watchdog/lane could not be verified before 20:45Z; no late start. Lane remains on a6c3a24e in MONITOR (envelope expired 20:30Z, not latched); arming variables reset to disarmed (L5_BTC5M_LIVE empty, L5_SHADOW_ONLY=1). Watchdog unchanged. Nothing deployed, armed or traded.

## Pending owner decision (20:45Z)
1. Replacement campaign btc5m-integ24-20261211-2105z on e8fe8226, 21:05-23:05Z, 24 windows, nonce btc5m-integ24-20261211-2105z-appr-6795ce1a; identical settings and limits to the approved 20:45Z package (SEG_SIZING ON, DYN_SIZE ON, MAKER_EXEC FACTORIAL, sequencing gate); only ids/nonces/expiry differ.


## Current state (2026-12-11 20:30Z)
- Campaign btc5m-dsob24-20261211-1830z (release a6c3a24e, 18:30-20:30Z): every window closed with still_open []; no halt. Campaign-loss gate gross losses $0.0941 of $2.00 at 19:44Z (gross basis, losing rows only); UTC-day realized net +$0.1049 at 20:21Z (net basis, publisher). Gross vs net reported separately; final per-window settlement after all 24 resolve.
- **Integrated release e8fe8226** (dev/l5-btc5m-integrated-2035) = a6c3a24e + seg sizing e3c32a05 + maker-exec A/B 039b2fd4 + deploy sequencing c7cfb94d. Clean merges. Full regression: 43 failures, byte-identical IDs to the a6c3a24e baseline (26400 passed). Timing test test_l5_shadow_ledger_retention 10/10 on both e8fe8226 and a6c3a24e (earlier failure was environmental). Candidate suites 98/98.
- Safety review of the pre-arm gate: runs only before arming; ARM_OK requires a readable, fresh, not-halted record and then every existing arming/preflight/freshness/expiry check still runs; an asserted halt passes through to the existing latching path; REFUSE writes no state and exits (no relaunch); post-arm unreadable still latches. No limit touched.

## Pending owner decision (20:30Z)
1. Campaign btc5m-integ24-20261211-2045z on e8fe8226, 20:45-22:45Z, 24 windows, hard expiry 22:45Z: SEG_SIZING=ON (DYN_SIZE ON so sizing is identical in every window/arm), MAKER_EXEC=FACTORIAL (slug-seeded, durable across campaigns), sequencing gate default 120 s. Limits unchanged (exposure 2.00, daily 5.00, window 0.50, unmatched 0.40, campaign 2.00, stop 3x<=-0.15, 40 orders/window, 960/960), maker-only, taker NO, Sports locked. Nonces in the package; not deployed or armed.


Nothing below is applied unless marked done. Every item needs explicit owner approval, in your own words, for an exact SHA.
Account figures are kept out of this public file.

## Current state (2026-12-11 05:45Z)
- Campaign btc5m-acab24-20261211-0315z final, all 24 venue-settled: A (no AC) -$0.0077, B (AC) +$0.0404; fees 0; day realized +$0.0671. Every unbalanced window's residual lost.
- **Owner-approved FCV A/B campaign btc5m-fcvab24-20261211-0550z ARMED** on lane **bd3bfbe9** (watchdog 6a38acb0, hard expiry 07:50Z): AC ON both arms; odd slot = fill-aware acquisition valuation. Limits unchanged. Reconciliation scheduled 07:58Z.
- Offline, not deployed: d2529d29 (dev/l5-btc5m-residual-control) residual-extend gate, default off; tested gates do not beat random thinning -> recommend not arming (shadow at most). $5/window needs ~76 pairs/window (~665x today) and higher pair edge; binding constraints: valuation/price gates, clip, $2 cap, then depth.

## Current state (2026-12-11 04:45Z)
- Owner-approved A/B campaign btc5m-acab24-20261211-0315z running on lane **ccd2b79e** (watchdog **6a38acb0**), 03:15Z-05:15Z, hard expiry 05:15Z; frozen (no change/redeploy/re-arm). Arms by UTC slug index (odd = B), so this campaign runs B,A,B,A. Settled A/B reconciliation scheduled 05:22Z.
- Offline, pushed, not deployed:
  - **5f002fcd** (dev/l5-btc5m-ac-steplog): logging-only; adaptive-completion arm + full B decision trace in STEP and SESSION_REPORT, no ids; decisions byte-identical; fixes emergency-cancel caller-count test. BTC5m 3F/4031P (same 3 stale failures as ccd2b79e), watchdog 276P, persistent 230P, package 55P; py3.11 image import OK.
  - **eaabdc46 / 238e5109** (dev/l5-btc5m-size-bottleneck): analysis only. Size is bound by valuation/price, not the $2 cap or clip (Win-Win rejected 129/156 adds, median 8.7c above conservative fair; completions rest ~13.5c under bid). Fill-conditioned valuation evidence inconclusive (all 95% CIs include 0); no sizing or admission change recommended.
  - In progress: Win-Win per-candidate trace logging on top of 5f002fcd (join keys to order lifecycle/fills/markouts, settlement joined post-resolution only), plus fixture fix for 3 stale package tests (missing --day-realized-usd).

## Pending owner decisions (04:45Z)
1. Next release = 5f002fcd + Win-Win trace (SHA pending), logging-only, no behaviour/limit change.
2. Next bounded campaign package on that SHA after 05:22Z reconciliation, with predefined evidence criteria for valuation alternatives; start on an even 5-minute slot so slug and campaign-index arm rules agree; limits unchanged.

## Current state (2026-12-11 02:00Z)
- Campaign btc5m-larger24-20261210-2325z complete: 21 traded windows venue-settled, **+$0.0107 realized net**, zero fees, no stop fired. 0100z/0105z traded past the owner's intended 01:00Z end (package carried 01:25Z; root cause in hard-expiry README).
- Lane l5-btc5m-live runs owner-approved safety release **077cf208** (deployed 01:19Z), disarmed: arming refused CAMPAIGN_ALREADY_STARTED, L5_SUBMIT_PAUSE=1, no exposure, no open orders.

## Pending owner decisions (02:00Z)
1. **A/B release `ccd2b79e3a85b70e321c90476acb0768da04d331`** (dev/l5-btc5m-release-ab) = 077cf208 + hard expiry (e84ef9c2) + adaptive completion B default-off (00696aa6).
   - Regression (134 BTC5m/persistent/watchdog/package suites) vs 077cf208: same pre-existing package-CLI failures (DAY_REALIZED_NOT_SUPPLIED), one fewer failure; one test updated for the intended hard-expiry behaviour change (expired campaign-loss doc now latches MONITOR; still submits nothing). Py3.11 import smoke from Dockerfile COPY set passes.
2. **Bounded A/B campaign** (needs owner start time, hard expiry and B loss budget): 24 windows, `L5_BTC5M_ADAPTIVE_COMPLETION=ALTERNATE` (odd = B, even = A), `--hard-expiry` = last window end, proposed `L5_BTC5M_AC_LOSS_BUDGET_USD=0.05` inside the existing $0.50 window cap. Unchanged: $2 campaign loss, $2 exposure, $0.50 window, $0.40 unmatched, $5 daily, 3×$0.15 consecutive-loss stop, maker-only, taker off.
3. **Watchdog** l5_halt_watchdog redeploy from the same SHA with `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC` = the campaign end (cancel needs existing L5_WATCHDOG_CANCEL=YES). Note the watchdog halt is account-wide (also stops sports).
- Offline B vs A (modeled, not realized): Friday +0.0313, 12-10 live −0.0091, 4 windows changed. Not promotion evidence; the live A/B is the measurement.

## Current state (2026-12-10 23:45Z)
- l5-btc5m-live: running 49df6654 (pinned; var-triggered redeploys build branch head, so every change is pinned after setting vars with skipDeploys). Lane exposure cap 2.00, account-wide 3.00.
- Owner-approved larger campaign btc5m-larger24-20261210-2325z armed 23:13Z: 24 windows 23:25Z-01:20Z, loss 2.00, window 0.50, exposure 2.00, unmatched 0.40, daily 5.00, maker-only, stop after 3 consecutive windows losing >= 0.15.
- Fill-based, unsettled (not realized): 2325z matched 0.12 @ avg pair 0.92 (+0.0096); 2330z matched 0.23 (+0.0116); 2335z DOWN 0.08 residual, never completed (-0.0448 if UP). Fees 0.
- Pre-arm audit: analysis/l5/btc5m/econ2/larger_package/PREARM_AUDIT.md (336deffc, docs only).

- 00:45Z: through 0035z fill-based, own-index outcome (UNSETTLED, not realized): about +0.003 net; no window venue-settled yet. Stops not triggered.
- Offline, ready for review (not deployed): safety fixes bad39f69 (dev/l5-btc5m-safety-fixes: missing ledger fails closed, same-boot re-arm); inventory mgmt 71d56760 (dev/l5-btc5m-inventory-mgmt, flag OFF; guard alone replays -0.0291 vs +0.0312 on settled Friday -> recommend shadow only).

## Pending owner decisions (23:45Z)
1. After this campaign: sizing proposal (clip size) based on the settled campaign evidence. Not prepared until settlement.

## Previous state (2026-12-10 19:45Z)
- l5-btc5m-live: running 8fb20213, source pinned to that commit. Campaign btc5m-hybridcycle20 re-issued for 18:30-19:45Z (16 windows), ends 19:50Z. Settled through 1855z: -0.0762 of 0.087 campaign room.
- Temporary owner-approved changes for this campaign only: daily ceiling 0.2627 (envelope + approval), L5_LIVE_AUTH_MAX_WINDOWS=16. Restore to 0.087 / 20 after 19:50Z (scheduled 19:56Z).
- Incidents: 229c35f9 image missing two modules (no orders sent; fixed 8fb20213). Daily ceiling exhausted by earlier day losses (preflight fix b5f75e4e / c3c4a1a8). An unpinned var-triggered deploy of c3c4a1a8 started and was removed before running; service now pinned.

## Pending owner decisions (19:45Z)
1. Next bounded BTC5m measurement: candidate 6af51e8f (dev/l5-btc5m-deterioration-candidate), L5_BTC5M_DACC_MARKET_DOMINANCE=ON, all limits unchanged, maker-only. Replay: held-out -0.0022/window [-0.0070,+0.0024], +0.016 vs FILL_EV baseline; UNPROVEN, paid measurement only. Needs fresh reconciled room + exact package (after 19:50Z).
2. Kalshi BRTI probe merge (held). 3. Owner runs calib copy command.

## Previous state (2026-12-10 16:45Z)
- The BTC5m lane runs b2130c63. It is expired and disarmed (ENVELOPE_EXPIRED, can_submit=false). Campaign 1300z is venue-reconciled at −$0.2008 (recon branch 23119081).
- Fresh equity room is **$0.087**.
- The recorder runs 0e7513b9 with PMUS_BTC5M_CALIB=1. Raw retention is **live** (dry run off, owner-approved, 20 GB budget; it deletes only raw/pmus_ws_*.jsonl[.gz], oldest first).
- The watchdog is OK, with 0 open orders.

## Pending owner decisions (newest)
1. **DONE, owner-approved in chat 17:3xZ:** BTC5m bounded maker-only measurement at SHA 229c35f9, deployed to l5-btc5m-live (deployment 7d56d359).
   - Campaign btc5m-hybridcycle20-20261210-1810z: 20 windows, 18:10–19:50Z; campaign and window loss 0.087, exposure 0.60.
   - Flags: FILL_EV, PASSIVE_TICKS=2, HYBRID_CYCLE=ON; taker off.
   - Preflight PASSED at 17:38Z.
   - The stop "3 consecutive windows each ≤ −0.03" is monitored manually (L5_SUBMIT_PAUSE=1 if it triggers).
2. **Kalshi BRTI probe**, 0a82f650 (pinned, GET-only, runs on the self-hosted kalshi-bot runner). It is held by the owner pending least-privilege credential and licensing review.
3. **Recorder calib copy**: option A was chosen; the owner runs the `railway ssh` tar command locally.
4. **BRTI public-book approximation**: needs CF Benchmarks consent. Owner call.

## Previous state (2026-12-09 19:45Z, superseded)

- BTC5m lane runs 4888d91b, PAUSED (L5_SUBMIT_PAUSE=1) and NOT_ARMED since the owner stop at 19:13Z. Watchdog: 0 open orders.
- Campaign btc5m-baseline-dyn-20261209-1900z traded 3 windows. It is venue-settled at -$0.0145 (matched +0.0012, residual -0.0157, fees 0). Remaining room is $0.2421. Details: #251 7563111678.
- Recorder runs 8b9ce170 (freshness endpoint). Subscribed 82, cap 160.
- Sports is locked.

## Pending approvals (newest)
A. **Recorder storage dry run**, SHA a2f9fc42 (`PMUS_WS_RAW_SWEEP_DRY_RUN=1`, 60 min, abort below 3 GB free). Tests re-run: 228 pass. Package: #251 7563349676.
B. **Hourly/daily BTC recorder coverage**, SHA ec90b08c (`PMUS_WS_ADDON_SERIES` and `PMUS_WS_SERIES_NEAR_MONEY`). Applies only after A passes and after checking the discovered count is 112 or less, storage, subscription continuity and book format. Tests re-run: 233 pass.
C. **Campaign log storage destination.** No writable existing private storage was found (#251 7563133734). Logs are kept in the scratchpad, gzipped, with checksums.

## BTC5m offline results (not for live)
- 9c2fb258: sizing telemetry and corrected sizer (flag off). Every held-out arm loses.
- 9b3dae9e: safety fix. Resting orders are never counted as inventory or protection.
- 156157b8: fill lifecycle (55% of losses from queue selection). Maker back-off is no better than a random control. Selective taker made 0 completions; always-cross is worse.
- In progress: hybrid A (competitive post-only maker) and B (A plus selective taker completion of stranded legs), offline only (#251 19:39–19:40Z).

## Earlier items (15:45Z; mostly superseded)
## Items
1. **BTC5m experiment, package A:** lane 7c53618e, package e0f8d6b1. Arming ≥25 min before T0, fresh preflight. Package B needs a separate approval, only after A ends cleanly.
2. **Recorder.** Two options:
   - (a) Book cap only: code 8e34412e, package 54dc561d.
   - (b) Book cap plus bounded Sports coverage: code e3e31a5b, package 777d514b (deploy/RECORDER_SPORTS_COVERAGE_APPROVAL.md). Adds PMUS_WS_SPORTS_LEAGUES=nba,nhl,epl,lal,sea,ucl, SPORTS_MAX=12, LADDER_SPORTS=YES, BOOK_LOG_MARKETS_PER_DOC=2, Sports prefixes appended to BOOK_LOG_MARKETS, and RAW_GZIP_AFTER_HOURS=1.
   Both options set LADDER_HISTORY=240, LADDER_LOG_CAP=80, TRADES_LOG=500, TRADES_LOG_MARKETS_PER_DOC=2.
   Preconditions: confirm PMUS_WS_MAX_MARKETS ≥ 64. Rollback: deployment f3ceecd3.
3. **Sports Win-Win shadow:** code 78a8e346, package 39d2a822 (deploy/SPORTS_SHADOW_APPROVAL.md). Set PMUS_SPORTS_WINWIN_CONTROLLER=1 and SPORTS_WINWIN_SHADOW=1. Start command unchanged; no railway.json.
4. **Combined BTC5m release:** dcac069b (7c53618e + resident arming + runtime attestation, with the campaign-file hash). Cannot arm until the owner key is registered. Steps: the owner posts the public key hex and fingerprint, then approves the one-line registration commit, then approves the deploy of THAT new SHA.
5. **Fresh-book check (default off):** 6cb0e555. Timing logs and a shadow run come first.
6. **Midpoint fair value (default off):** bcb35c21. No net improvement shown.
7. **BTC5m submit-evidence logging (default off, logging only; disarmed deploy):** 2c252665 on dev/l5-btc5m-submit-evidence-log (supersedes 104ced89).
   - Sets L5_BTC5M_SUBMIT_EVIDENCE_LOG=YES.
   - Logs every submit outcome (ACCEPTED, VENUE_REJECTED, EXCEPTION, TIMEOUT, GUARD_REFUSED), adds STEP/evidence sequence numbers, and adds tools/check_btc5m_log_continuity.py.
   - Targeted tests: 362 passed. Full suite: 26 failed, 14 errors; same tests by name as the 7c53618e baseline (no new failures or errors); 19 more passed.

8. **Sports accumulation shadow (P1, offline, default-off):** 80f5432b (review fixes on e618892c) on dev/l5-sports-accumulation (on 39d2a822).
   - Sets SPORTS_WINWIN_SHADOW=1 + SPORTS_WINWIN_ACCUMULATION=1. Log only; taker never executable.
   - Inputs are read-only engine wiring. Flag-off engine parity is bit-identical on 4 flag settings.
   - Full suite: 0 failed (baseline 1 flaky port-bind failure, passes alone).
   - Independent review done; all 5 findings fixed with tests (time to expiry from game progress, missing ages fail closed, all new-exposure blocks stop, same-side orders aggregated). Full suite clean vs 39d2a822.
   - Limitation: international fair band has no age, so those markets STOP.
   - Needs owner approval for the exact SHA. No economic ranking until replay parity.

9. **[DONE: campaign ran 14:15Z on 27407d98, 12/24 windows, now PAUSED; see Current state. Historical text follows.] [27407d98 (code 73dc98c5; adds arm/eval/strategy logging to b9c7c6e5, which passed independent re-review); supersedes 942d933b, b9c7c6e5] BTC5m 24-window alternating accumulation campaign (per #251 7541577569; disarmed release candidate):** 942d933b on dev/l5-btc5m-accumulation-campaign (code 8044f109; includes deployed c4565cbc and submit evidence 2c252665).
   - Sets L5_BTC5M_ACCUMULATION=ALTERNATE; the campaign doc has accumulation: ALTERNATE_BASELINE_FIRST.
   - Maker-only; taker EV is logged only. Limits unchanged; completion frozen.
   - New envelope strategy ACCUMULATE (only with --accumulation), plus the L5_BTC5M_ACCUMULATION_DOC_SHA256 hash gate. Tests: 61 accumulation tests. Full suite 26F/14E with ids identical to 2c252665. Default-off decide() grid and executor hashes are identical.
   - Uses the existing env-var arming path (not dcac069b).
   - Blockers: fresh account/loss-allowance check (room was ~$0.38 vs 0.60 envelope on 12-08); owner confirms TAKER_COMPLETION unset and RECOVERY_TAKER=0; disarmed deploy first; owner approval naming 942d933b and an exact T0.
   - Readiness: deploy/BTC5M_ACCUMULATION_CAMPAIGN_READINESS.md.

#251 7539146182 recommends 2(b) e3e31a5b, 3 and 7, subject to owner approval. The combined release stays held. Traceability: analysis/l5/TRACEABILITY.md (2388801e).

## Research concluded (no-go, analysis only)
- Completion: 4345c4b5.
- Opening quality: e380c062.
- Adverse cancel: 4f2f3045.
- Price buckets: 1f1462fe.
- Price-restricted openings: 63f9aa4e.
- Accumulation paradigms: 02c9aa4c.
- AS-binary quoting and queue calibration: 32c0b548.
- BTC5m maker-hybrid reproduction: 4dfeecff (the +0.95c was a fill-model artefact).
- BTC5m execution attribution: 7a50da2f.
- Replay parity: 87f9c37a (order-level parity reached).
- Frozen-controller replay: 0383c14a (controller parity not reached on recorder tape; 34/34 on lane inputs).
- Sports fill calibration: bf59d71f (undecidable, no Sports coverage).
- Wallet cohort: 9743143c (no validated wallet-derived rule).
- Lane-tape parity: f4091539 (openings 36/36; P&L +$0.0148 vs $0.010 tolerance: FAIL; strategy ranking stopped).
- Sports cross-market arb: 5ae44708 (NO-GO standalone, ~$1/day modeled).

## In progress
- Wallet cohort (100+ wallets).

---
## Earlier queue (06:45Z; items may be superseded)

Nothing below is applied unless marked done. Every item needs explicit owner approval, in your own words, for an exact SHA.
Account figures are kept out of this public file and are in the private session package.

## Done (owner-approved)
- Publisher lane share Sports -> BTC5M=1 (05:45Z). VA OK since 06:16Z.

## 1. BTC5m live arming — release 5f547e46, config B, 12 windows
- Needs: owner dashboard read of the five values (TAKER_SLIPPAGE_TICKS must be set explicitly to 0; the release defaults to 1), a fresh preflight (VA OK, gate mode ENFORCE, disarmed, no open orders) and arming at least 10 min before T0.
- Documents generated and parser-validated by scripts/l5_btc5m_arming_package.py (dev/l5-btc5m-attest 746e0345).
- Owner-only: PMUS_Q1_LIVE=YES, PMUS_Q1_ARM = existing PMUS_Q1_SESSION_ID.
- Optional instead of the dashboard read: disarmed deploy of logging-only attestation release 746e0345.

## 2. Publisher RC1 — dev/l5-publisher-rc1 3a78890a (do this BEFORE BTC5m arming)
- VA cash-freshness fix (2c972ab4): VA was REFUSED ~19% of the time (CASH_STALE / CASH_NOT_READ) because cash was paired with a long pass. Balance reads were fine. Bounds and ceiling unchanged.
- Fast restart resume (L5_ACCOUNT_JOURNAL_RESUME=1) + shared allocation (0b5d3734; gate stays off unless L5_LANE_ALLOCATION_PATH is set).
- Full test_l5_* suite: RC 19 fail / c63f051e 20 fail; no new failures.
- The BTC5m 5f547e46 image reads the RC's VA block unchanged (same schema). The BTC5m-side lane gate is ported to dev/l5-btc5m-lane-gate cbe18af9 (3131 pass, 0 fail; off unless the allocation path is set). Not needed for the next campaign.
- Proposed: deploy 3a78890a to l5-pmus-live with L5_ACCOUNT_JOURNAL_RESUME=1, no allocation path, lane shares unchanged (BTC5M=1).

## 3. Accounting corrections (not required for BTC5m)
- Correction list sha c9e068ba (verified dry run).
- Nov-16 11:45Z market: unreadable fills.

## 4. Sports shadow RC: dev/sports-shadow-rc1 35ce335e (full suite 9117 pass, 0 fail). Proposed log-only flags: PMUS_L5_HYBRID_SHADOW=1, PMUS_SPORTS_WINWIN_CONTROLLER=1, SPORTS_WINWIN_SHADOW=1. Order-affecting flags (PMUS_FAIR_SPREAD_AWARE*, PMUS_RACKET_LINES) and recorder/tape settings excluded. Contains:
- 26f76795: unified Win-Win + pre-existing test fixes.
- 7031e298 + recorder ba8a18b2: recording coverage.
- 3fb96694: candidate breadth.
- 3c23d5de: two-tick maker shadow.
- Replay does not yet support a live Sports probe.

## 5. Owner inputs
- Kalshi export: fills, orders incl. cancelled, settlements, credited rewards.

## 2026-12-10 20:45Z — 6af51e8f campaign BLOCKED on owner action
- Approved package (6af51e8f, 20 windows, daily 0.3452) is not deployed. Lane still pinned 8fb20213, disarmed, 0 open orders.
- Cumulative ceiling verified: $85 vs lifetime −$74.64 → $10.36 headroom; unchanged.
- Blocker: equity_baseline room $0.0045. The approved max_drawdown_usd 0.60→1.00 lives inside the L5_EQUITY_BASELINE JSON on l5-pmus-live; it can't be edited without reading the variable value. Owner: edit that one field in Railway, or allow reading that one variable.

## 2026-12-11 08:45Z — FCV A/B campaign btc5m-fcvab24-20261211-0550z (release bd3bfbe9) result
- Lane disarmed at expiry (ENVELOPE_EXPIRED). No re-arm.
- Settled: A (existing valuation) +0.0133 over 12 windows. B (FCV) +0.1267 over 11 windows; 0605z pending.
- B−A: +0.0104 per window, 95% CI [−0.0031, +0.0275]. Not established.
- The gap is driven by A 0740z (−0.0624 one-sided residual), which FCV would not have prevented. B's top wins do not depend on FCV.
- Status: FCV remains a default-off candidate. Not recommended for promotion on this evidence.
- In progress offline: default-off Win-Win residual-stop gate (dev/l5-btc5m-resid-stop). No approval requested yet.

## 2026-12-11 09:45Z — residual-stop gate (c7799e74, dev/l5-btc5m-resid-stop): NOT RECOMMENDED
- Default-off flag L5_BTC5M_WINWIN_RESID_STOP_QTY.
- Modelled replay on the FCV campaign, by threshold:
  - 0.10: −0.0137, equal to random thinning.
  - 0.20: −0.0144, worse than 95% of random draws.
  - 0.30: never fires.
- It trims profitable cheap pre-completion adds, e.g. 0725z. Kept as a shadow diagnostic only. No approval requested.

## 2026-12-12 17:45Z check-in
- Next live campaign: pair-economics Win-Win (A/B/C postponed by owner). Corrected controller in progress on dev/l5-btc5m-winwin-live-fix (from 558a5200); awaiting SHA + scripted traces + tests.
- Account: publisher 4ffc5306, snapshot 17:06Z RESERVED, no reasons/alerts, equity baseline cleared; only reserve 0150z -0.16 (owner accepted worst case, kept deducted).
- Reserve allowlist release 82a8b193f (off by default) merged into 558a5200; activation needs owner approval of pin.
- Watchdog clean (0 open orders). Nothing armed or deployed. No new research per owner direction.

## 2026-12-15 15:10Z — campaign btc5m-c99 (e652c6f5) closed early at 15:00Z; HALT LATCHED
- Close: owner asked to close at 15:00Z. Watchdog expiry was set to 15:00Z; the lane's disarm redeploy started late (15:01Z). The old process placed a 1500z order at 15:00:46 that the watchdog could not cancel in time → account halt BTC5M_CAMPAIGN_HARD_EXPIRY / LATE_SUBMISSION_NOT_CANCELLED latched 15:00:52Z. The lane cancelled that order at 15:00:58 under the halt.
- Now: lane disarmed (22d6b254 SUCCESS); watchdog sweeps show 0 open orders, 0 unverified. Halt remains latched until the owner-gated boot reset. No campaign can start before it is cleared.
- Lesson: disarm the lane (and confirm the new deployment is running) BEFORE the watchdog expiry, not after.
- Fills (venue-confirmed, unsettled at close): 1420z, 1425z, 1430z, 1435z, 1445z (Win-Win +0.125 both outcomes), 1500z (partial window; ledger from steps, no session report). Worst-case sum across windows −0.88; best-case +2.32. Settlement to be audited.
- Next: candidate 64a31756 (F1–F4 + pre-decision account read). Owner added explicit end-to-end acceptance criteria (two-sided open, opening recovery, repeated pairs, profit protection, reservation release). E2E acceptance harness in progress on dev/l5-btc5m-e2e-acceptance; completion-priority on dev/l5-btc5m-completion-priority. 15:30Z start withdrawn; earliest safe start depends on E2E results and the halt reset.

## 2026-12-15 15:22Z — halt reset executed (owner-approved, watchdog 6a38acb0)
- One-time boot reset, deployment c54ba660. Cleared 15:21:07Z; reviewed latch digest matched (reason BTC5M_CAMPAIGN_HARD_EXPIRY). Reset id spent.
- Machine-verified at clear: venue 0 working orders, 0 positions; registries (Sports probe, BTC5m lane, publisher) all readable, 0 live orders, submission_disabled true.
- Reset gates disarmed afterwards (AT_BOOT=NO, confirm/expect/reason/attest/who emptied, INSPECT=YES). Watchdog sweeping, heartbeat halt false, open_orders 0.
- Nothing armed. Watchdog BTC5m expiry still 15:00Z (passed) until the next approved arming sets it.

## 2026-12-15 15:35Z — APPROVAL PACKAGE: campaign btc5m-c102-20261215-1615z on c557ccb56dda8c3ad759ac1ce7a5652e8980c37c
- Branch dev/l5-btc5m-e2e-acceptance. = 64a31756 (F1–F4 + PREDECISION_ACCOUNT_READ) + completion-priority f950652c3 + MH_OPEN_REF_BID + Dockerfile fix + e2e harness.
- Window 16:15–18:15Z, 24 windows, size 0.5 (S0/S1 alternation as before). Watchdog L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC=18:15Z at arming; lane hard expiry/not-after 18:15Z.
- Dollar limits byte-identical to C4: aggregate/per-market 2.00, daily loss 5.00, campaign loss 2.00 (stop 0.15/window, 3 consecutive), window loss 0.50 (S1 0.80), unmatched 0.40 (S1 0.80), side 1.20. Taker terms unchanged (open/cycle fallback YES, taker completion NO).
- New switches ON: COMPLETION_BUDGET_PRIORITY (completion orders charged by worst-case loss, gross cap 2.00 unchanged — owner decision), EXTEND_PROFIT_GUARD (RETAIN 0), RESV_PRECHECK_BEFORE_CLAIM, MH_OPEN_REF_BID, LATENCY_MEASURE (instrumentation).
- Validation: targeted 324 passed; e2e matrix R1–R6 PASS/N/A on all 12 scenarios (sim); completion-priority property test 32k states, no counterexample; full suite running (2 shards). Exact-SHA disarmed boot 8b2d1d1f: clean, PREARM watchdog ARM_OK, headroom ARM_OK (daily 4.4385 binding, lifetime 5.7543).
- Blocker: lane persistent latch STOPPED (15:02:04Z, WATCHDOG:HALT:halt_asserted, latch ab9a7dbb…) — needs owner-approved L5_PERSISTENT_LATCH_RESET on a disarmed restart before arming.
- Known residual risks: late new cycle can erase locked profit (sim scenario a: +0.05 → −0.21/+0.29); completion follows best bid so later pairs ~0.94–0.98; no separate initial-acquisition allowance; taker fee not reserved on non-lifted path (≤0.014).

## 2026-12-15 15:50Z — c102 approved (owner, exact SHA c557ccb5); arming at ~16:06Z
- Lane latch ab9a7dbb cleared 15:42:45Z (owner-approved, all reset conditions passed); lane MONITOR, transport disarmed.
- Full suite on c557ccb5: 43 failing = base 43, 0 new. Targeted 324 passed.
- Offline next: default-off late-cycle profit guard (dev/l5-btc5m-late-cycle-guard) for the late-cycle erosion seen live in c99 1425z/1430z and sim scenario (a). Not part of c102.
- Event-driven exec study (dev/l5-btc5m-exec-eventdriven 593b77fa): PREDECISION_ACCOUNT_READ alone removes the stale gap; EDX adds speed at 1.4–2.2× signed reads; faster opens raise one-sided adverse-selection risk. Default off; not proposed.
- Opening admission study (dev/l5-btc5m-open-admission bb7304e0): not distinguishable from noise; not proposed.

## 2026-12-15 16:45Z — C102 live status and next-candidate work

- C102 (c557ccb5, btc5m-c102-20261215-1615z) armed 16:07Z, watchdog expiry 18:15Z (6a38acb0). Sports locked.
- Windows 1615z–1640z: 5 of 6 placed no opening (mids outside the 0.40–0.60 band in the first 60 s). 1625z traded and settled −0.37 (lane ledger): opening UP filled in a fast drop; same-side ladder adds preceded recovery; fallback evaluated 3× and refused (pair cap 0.98; executable completion cost 1.057–1.163 all-in); then `HANDED_OVER:LADDER_ACTIVE` (execution.py `_mh_fallback_step`).
- Owner direction (offline development only; live taker terms need separate approval): explicit OPENING → OPENING_RECOVERY → ACCUMULATION states; no same-side adds before the initial pair completes; separate initial recovery cap studied at 1.02/1.06/1.10/1.12 all-in within the existing $0.10 fallback loss allowance; fallback deadline relative to the opening; pair-cost-based opening admission vs 40/60, 30/70, 20/80 bands; opening deadlines 60/120/180 s; 1625z sequence as mandatory regression.
- In progress: `dev/l5-btc5m-open-admission-v2` (admission, state machine, recovery cap) and `dev/l5-btc5m-late-cycle-guard` (cutoff study 60/90/120/150 + adaptive). No approval item pending until the integrated candidate, full regression and exact proposed taker terms are ready.

## 2026-12-15 17:40Z — C102 closed; C103 candidate awaiting owner choice

- C102 closed early at owner's instruction. Lane disarmed 16:57:30Z on c557ccb5 (deployment 358cd66e; CAMPAIGN_ENDED, can_submit false); previous deployment removed 16:57:33Z; watchdog 0 open orders, no halt; watchdog expiry left at 18:15Z (not moved). Result: −0.2424 settled (lane ledger) over 8 completed windows; 1625z −0.37, 1640z +0.0526, 1650z +0.075; no taker fills, $0 fees.
- Candidate: `dev/l5-btc5m-open-admission-v2` @ c2c8bb959abe00724c6657e52855d2f7a39209f7 (c557ccb5 + late-cycle guard OFF + opening states / recovery cap / admission switches, all default OFF). Baseline full regression on 7c718287: 0 new failures vs base 43. Full regression on c2c8bb95 in progress.
- Study (SIMULATED, 91 recorded windows, no live parity): every arm loses incl. current release (~−0.04/window); wider bands (30/70, 20/80) and recovery caps above 1.02 are worse; late-cycle cutoffs 60/90/120 change no replayed window. Reports: `analysis/l5/btc5m/open_admission_v2/REPORT.md`, `analysis/l5/btc5m/late_cycle_guard/REPORT.md` (on the candidate branch).
- PENDING OWNER DECISION: Option A (L5_BTC5M_MH_OPEN_STATES=ON, 40/60 band, recovery cap 0.98, taker terms as C102, guard OFF) or Option B (wider band and/or higher recovery cap; needs explicit new taker terms). Option A package pre-built offline: btc5m-c103-20261215-1815z, 18:15–20:15Z, READY, limits byte-identical. Not deployed, not armed.

## C103 armed (2026-12-15 18:21Z)

- Owner approved release c2c8bb959abe00724c6657e52855d2f7a39209f7 for campaign btc5m-c103-20261215-1830z, 18:30–20:30Z (fallback 18:45–20:45Z not used).
- Changes from C102: `L5_BTC5M_MH_OPEN_STATES=ON`; `L5_BTC5M_CYCLE_PROFIT_GUARD=ON`, `_MODE=LATE`, `_LATE_S=150`. Taker terms, limits and loss stops unchanged. Sports locked.
- Validation: targeted regression 399 passed; full suite 28,297 passed with the 43 base failures and 0 new; disarmed boot on the exact SHA passed headroom and watchdog pre-arm checks with no latch.
- Sequence: stage vars 18:13Z, disarmed deploy SUCCESS 18:15Z, watchdog expiry 20:30Z sweeping 18:17Z, armed 18:21Z (state ARMED). Pre-campaign windows refuse as WINDOW_BEFORE_AUTHORIZED_START.
- Initial acquisition quality study (SIMULATED, 91 recorded windows): no pre-fill signal separates adverse from benign first-leg fills beyond noise; deeper quotes and start delays are worse. No opening filter recommended. Report: analysis/l5/btc5m/acq_quality/REPORT.md. Untested input: BTC spot momentum (not recorded).

## C103 status (2026-12-15 19:46Z): self-blocked since 19:15:45Z

Settled per lane ledger (venue redemption cross-check unreadable): 18:30 −0.155, 18:35 0, 18:40 +0.045, 18:45 +0.065, 18:50 0, 18:55 −0.20, 19:00 0, 19:05 +0.045, 19:10 −0.215. Net **−0.415** over nine windows.

- Opening state machine: all five openings completed before any same-side add.
- Late-cycle guard (LATE 150): intervened in 18:40 and 19:05 after profit was locked.
- All three losses: a post-opening accumulation cycle whose first leg filled into a move (18:30, 18:55, 19:10), all within ~70 s of the open, so outside the guard's scope.
- Sit-outs (18:35, 18:50, 19:00): prior window's unsettled reservation/residual blocked the opening until ~25–45 s.
- Block: after 19:10Z settled, the account snapshot classed it UNEXPLAINED / BOOKED_TOO_OPTIMISTIC −0.01; lane refuses with RESERVE_ALLOWLIST:ITEM_COUNT_MISMATCH. 19:10Z held the campaign's first opening-recovery taker fill (DOWN, limit 0.41, filled 0.39). Lane armed, 0 open orders, no halt. Trace in progress on `dev/l5-btc5m-taker-fee-booking`.

### Pending owner decisions
1. Close C103 early (disarm) — recommended while blocked.
2. Guard mode LATE → BOTH (refuses post-opening cycles once the opening is profitable): branch `dev/l5-btc5m-cycle-leg-risk` @ d21f04d7 has replay (SIMULATED: −4.29/−4.03 as live vs −1.98/−1.74 over 91 windows), 18:30Z/18:40Z regression tests, and a default-OFF leg-fill log. Trade-off: gives up repeated accumulation.
3. Prior-window reservation blocking the next opening (participation) — needs a decision on how paired, unsettled inventory counts against the $2.00 exposure limit.

## 2026-12-16 18:40Z — 98¢ campaign ended early; patient-opening package ready (NOT approved)

**Owner direction (18:2xZ):** end `btc5m-wwlot98-20261216-1700z` after the active market, reconcile, lock submissions, prepare a two-hour configuration-only patient-opening validation on c7559a12.

**Close-out (venue-settled, all 19 windows 17:00Z–18:30Z):**

| | value |
|---|---|
| settled total | **−$0.5561** (5 winning windows, 14 losing) |
| matched inventory | +$0.2367 |
| residual inventory | −$0.7928 |
| commissions (inside the total, counted once) | $0.04 (four taker openings) |
| rewards / rebates credited | none counted |
| open orders after stop | 0 (watchdog sweeps 18:32Z onward) |
| account exposure / unresolved rows | 0 / 0 |
| lane | disarmed, shadow lock and submit pause set (boot 18:33:11Z) |

Per window: 1700 −0.2500, 1705 −0.0745, 1710 −0.0500, 1715 −0.0450, 1720 +0.0516, 1725 +0.0277, 1730 +0.0775, 1735 −0.0141, 1740 −0.0456, 1745 +0.0988, 1750 −0.0900, 1755 −0.0975, 1800 +0.0463, 1805 −0.0078, 1810 −0.0114, 1815 −0.0387, 1820 −0.0530, 1825 −0.0356, 1830 −0.0448. The ledger's day figure moved by exactly −0.5561 over the campaign.

**Stop sequencing note:** the disarm settings were applied at 18:26:05Z, but Railway replaced the process about seven minutes later, so the armed process opened the 18:30Z market and was stopped mid-window. Its resting complement did not fill; the 0.24 unmatched UP expired worthless (part of the −0.0448). Applying a variable does not control when the old process stops.

**Patient-opening package (built, validated offline, awaiting owner approval):** `btc5m-wwpatient-20261216-1910z`, 19:10Z–21:10Z, fallback `…-1925z` 19:25Z–21:25Z, same SHA c7559a12. Behavioural differences vs the 98¢ campaign, exactly three:

| setting | 98¢ campaign | patient |
|---|---|---|
| `L5_BTC5M_WW_OPEN_TAKER_WAIT_S` | 20 | 30 |
| `L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS` | 3 | 20 (maximum supported) |
| `L5_BTC5M_WW_COMPLETION_PAYOFF` | ON | ACCUMULATION |

Everything else differs only by campaign identity and time window. Limits file and permissions file byte-identical (same single bounded taker: pair cap 1.15, allowance $0.08, one order). 98¢ complement rule retained.

**Effective recovery deadline (code):** taker fallback is available until min(opening placement + 120 s, 285 s), i.e. about t=130 s. With the 30 s wait, a first fill later than about t=100 s gets no taker and the missing leg rests as maker. The deadline can be raised to 240 s by configuration; not included.

**Hypothetical/simulated and historical evidence only:** earlier patient campaigns averaged pair cost 0.87–0.89 but left 13–27% of openings one-sided, and those one-sided windows lost. Not proven profitable.

**Opening-study conclusions (hypothetical sims):** predetermined opening prices deprioritised; pre-window trading not supported by the venue (closed).

## 2026-12-16 18:56Z — patient-opening campaign ARMED (owner-approved)

Owner approved in their own words: apply the patient-opening configuration on c7559a1258779a7dfb8e33b33f5047bb115f9be9 and arm `btc5m-wwpatient-20261216-1910z` for 19:10Z–21:10Z (30 s maker recovery wait, 20-tick move trigger, accumulation-only payoff completion, matching watchdog expiry; everything else unchanged).

Sequence executed:
- 18:46:26Z lane variables staged disarmed; boot 18:47:23Z on c7559a12, preflight PASSED, only disarm/before-start blockers.
- 18:52:16Z watchdog hard expiry set to 21:10Z (lane disarmed, clear of a boundary); 18:53:56Z sweep: expiry 21:10Z, 0 open orders, registries OK, not halted.
- 18:54Z arm settings applied; 18:55:21Z `armed:true`, pre-arm watchdog ARM_OK, pre-arm headroom ARM_OK ($3.9478, daily limit binding). Remaining blocker is only "window before authorized start" until 19:10Z.

Reporting: every six windows — opening acquisition cost, maker/maker and maker/taker completion, unmatched inventory, accumulation result, venue-settled net.

Owner also asked for a window-boundary stop that does not depend on Railway restart timing: offline build started on `dev/l5-btc5m-boundary-stop` (default-off; nothing deployed).

## 2026-12-16 19:45Z — patient campaign first six windows; engineering state

**btc5m-wwpatient-20261216-1910z, windows 19:10Z–19:35Z (venue-settled): +$0.1350** (98¢ campaign first six: −$0.3402). Small sample.

| line | value |
|---|---|
| opening matched | +0.1400 |
| opening residual | 0.0000 |
| accumulation matched | +0.0565 |
| accumulation residual | −0.0515 |
| fees | −0.0100 |

Openings: pair costs 0.89, 1.02 (+0.01 fee, taker recovery), 0.91, 1.09 (recovery order, no commission booked — taker status unconfirmed), 0.92, 0.89; 4 of 6 maker/maker; none one-sided. Accumulation: +1.02 matched contracts on 3.0 opening; 0.41 unmatched expired worthless (19:20 and 19:35).

**Engineering (all offline, default-off, nothing deployed; scope frozen by owner after the watchdog-channel stop):**
- `dev/l5-btc5m-open-candidate` 8b8c96052: built; independent review found no blockers, three fixes (hold vs late completion; non-ASCII digit parse; wait 0 / shorter wait must not make the taker earlier) — being fixed on `dev/l5-btc5m-integrated`, with production-config scenarios, restart tests and book-freshness definition.
- `dev/l5-btc5m-boundary-stop` fe21c2b6e: SIGTERM/stop-file boundary stop built; watchdog-channel stop-after-window request in progress (lane branch + `dev/l5-halt-watchdog-stop-request`). Needs a drain setting and a disarmed restart test on Railway (requires approval).
- `dev/l5-btc5m-accum-candidate`: in progress (whole-inventory both-outcome evaluation, controlled asymmetry within existing budgets, slot ranking, measurement lines).
- `dev/l5-btc5m-size-aware`: in progress (opening quantity in every window, relative established threshold; size never raises a limit).
- One-contract requirements (read-only analysis): all-window 1.0 is not possible by configuration alone on c7559a12; needs code + owner-approved limits. Minimum-limit package pending the size-aware build.

**Pending owner decisions:** approval of the integrated release (lane + watchdog SHAs) when regression-cleared; whether to expose an authenticated stop endpoint on the watchdog (new access surface) to make an unplanned stop immediate.

## 2026-12-16 20:45Z — patient campaign windows 1–18 and integrated release candidate (NOT approved, NOT deployed)

**btc5m-wwpatient-20261216-1910z (c7559a12, live, unchanged)** — venue-settled, 18 of 24 windows:

| | W1–6 | W7–12 | W13–18 | Cum 18 |
|---|---|---|---|---|
| opening matched | +0.1400 | +0.1250 | +0.3450 | +0.6100 |
| opening residual | 0 | 0 | 0 | 0 |
| accumulation matched | +0.0565 | +0.0970 | +0.2018 | +0.3553 |
| accumulation residual | −0.0515 | −0.0601 | −0.0150 | −0.1266 |
| fees | −0.01 | −0.01 | 0 | −0.02 |
| net settled | +0.1350 | +0.1519 | +0.5318 | +0.8187 |

16 of 18 windows positive, no one-sided opening. One session, small sample; not proof of profitability.

**Integrated RC: `dev/l5-btc5m-integrated-rc` 460467f6e7d16f387d8d03f4915801d082ea0112** — opening candidate + latency + accumulation (default off) + boundary stop. Independent full regression, single clean pass: 43 failing ids, identical to the baseline set on the deployed line (0 new, 0 removed).

Prepared packages (readiness READY, no blockers; limits and permissions byte-identical to the live patient campaign): `btc5m-rc1-20261216-2135z` (21:35–23:35Z) and fallback `btc5m-rc1-20261216-2150z` (21:50–23:50Z). Switch differences vs live config, all others unchanged:
EVENT_LOOP, PRIVATE_ORDER_STREAM, OWN_FILL_WAKE, SIMUL_OPEN, PREPARED_PREFLIGHT, L5_PMUS_HTTP_KEEPALIVE, OPEN_MOVE_FROM_FILL, FB_FAST_CANCEL_CONFIRM, OPEN_ATTRIBUTION, BOUNDARY_STOP, ACCUM_SPLIT_LOG = ON; OPEN_PATIENT_WAIT_S = 30. Left off: WW_PAYOFF_SLOTS, WW_FILL_REASSESS, opening entry gates, quiet-confirm, PREOPEN_ARMING.

Not verified against the real venue: private order stream, keep-alive, request load, cancel-confirm timing; late-window cancel/replace churn is about 2.2x more frequent with the event loop in offline runs.

Separate, not merged, not approved: watchdog stop-request `dev/l5-halt-watchdog-stop-request` 5d646a629; size-aware `dev/l5-btc5m-size-aware` b6650b52e (one-contract openings need two limit changes: unmatched 0.40→0.80, window loss 0.50→0.80).

## 2026-12-16 21:16Z — btc5m-wwpatient-20261216-1910z CLOSED (reference configuration)

24 windows 19:10–21:10Z on c7559a12, venue-settled: **+$1.0242** (21 positive, 3 negative). Ledger day figure moved by exactly +1.0242. Watchdog after expiry: no submission after expiry, 0 open orders, not halted. Lane disarm settings applied 21:15Z.

| | W1–6 | W7–12 | W13–18 | W19–24 | Total |
|---|---|---|---|---|---|
| opening matched | +0.1400 | +0.1250 | +0.3450 | +0.1200 | +0.7300 |
| opening residual | 0 | 0 | 0 | 0 | 0 |
| accumulation matched | +0.0565 | +0.0970 | +0.2018 | +0.1065 | +0.4618 |
| accumulation residual | −0.0515 | −0.0601 | −0.0150 | −0.0110 | −0.1376 |
| fees | −0.01 | −0.01 | 0 | −0.01 | −0.03 |
| net settled | +0.1350 | +0.1519 | +0.5318 | +0.2055 | +1.0242 |

Correction: openings earlier labelled maker/maker with pair cost above 1.00 and no fee (19:25, 20:00, 20:05, 20:40, 21:00) were taker-recovery orders. At 20:05Z the move trigger fired on a stale reference (logged 23 ticks, true 4–5) and bypassed the 30 s wait. Owner direction 21:05Z: this campaign is the reference configuration; first integrated validation uses lane-only boundary stop, accumulation admission in measurement mode; watchdog stop endpoint activation deferred; partial-fill queue preservation goes on the size-aware branch.

## 2026-12-16 22:47Z — integrated RC: f0de444cd restart test FAILED, fixed in 066f5de88 (owner-approved)

- f0de444cd (merge of `dev/l5-btc5m-rc-stop` into the RC): full regression = 43 baseline failures, 0 new. Disarmed boot clean. **Disarmed restart test failed**: fleet pid 1 forwarded SIGTERM then exited immediately, tearing the container down before the runner child could run its boundary stop (no drain-probe line; container gone ~1 s after "Stopping Container").
- Fix `066f5de88392324b40c8d32ac9a3584e6bbb5ac2`: fleet parent waits for children up to `L5_5M_FLEET_DRAIN_S` (default 400 s, under the 420 s Railway drain set on the lane). Full regression on 066f5de88 = 43 baseline failures, 0 new, 0 gone (29,281 passed). tests/test_l5_5m_fleet_drain.py added.
- Owner approval 22:28Z: deploy 066f5de88 disarmed, restart test, then arm btc5m-rc2-20261216-2330z (23:30–01:30Z) or 2345z fallback, same switch set, limits/taker unchanged.
- **Restart test on 066f5de88 PASSED (22:42–22:45Z)**: SIGTERM received between windows, no new window opened, fleet waited 182.5 s for the child, lane reported STOPPED_CLEAN with venue reconciliation read (0 own open at venue, 0 unreconciled), Railway honoured the drain (container stopped only after the parent exited on its own). Stored state MONITOR, no latch, no stored stop in force; next boot re-armed the envelope normally with the three disarm gates still blocking submission.
- Remaining graceful-stop limitation: stop routes tonight are hard expiry, emergency halt, and Railway restart → boundary stop. The watchdog stop endpoint (b0fbcf8c0) is not deployed; the watchdog-variable route would halt rather than stop gracefully.
- Size-aware branch 19736f389: partial-fill queue preservation (`L5_BTC5M_OPEN_KEEP_PARTIAL`), OPEN_QTY range to 20 with strict mode; code ceilings cap live size at ~1 contract; $0.08 allowance stops covering recovery at 5 contracts. Scaling packages through 20 in preparation (engineering only).

## 2026-12-17 00:50Z — rc2-2330 stopped early (owner); patient one-contract package in preparation

**btc5m-rc2-20261216-2330z** (066f5de88, armed 23:05Z). Owner stop 00:10Z via disarm settings; boundary stop at 00:15:00Z: STOPPED_CLEAN, 0 own orders before/after, venue reconciliation agreed, 0 foreign/own open, no latch, state ARMED→MONITOR; fleet exited after 139.8 s. Disarmed boot confirmed 00:18Z (STATE_NOT_ARMED). Watchdog: 0 open orders, not halted.
Venue-settled, 9 windows 23:30–00:10Z: **−$0.5167**. One-sided openings −0.60 (23:30 −0.165 stale-book recovery; 23:40 −0.225 recovery correctly refused, light side above cap; 23:55 −0.05 recovery sent within caps, unfilled; 00:10 −0.16); matched/accumulation ≈ +0.17; fees −0.03 included. Order reads failed (HTTPError) right after two taker submits (23:45, 23:55): orders marked uncertain, step halted fail-closed, both resolved on the next reconciliation; cause not established.
Stale-book recovery correction `L5_BTC5M_FB_REFRESH_AFTER_CANCEL` (default off, not in any package): b9968f582 on `dev/l5-btc5m-integrated-rc`; awaiting owner review. Integrated execution development closed by owner; patient is the primary scaling configuration.

**Patient one-contract candidate `8575551e0941cea318cec8c657d56df5a0163e70`** (`dev/l5-btc5m-patient-1x`): 066f5de88 + size-aware cc7eee815 + stage-1 table capped at the owner's $2 campaign loss + arming-package fix (staged accumulation packages hashed the probe document before the stage table was added, which would have dropped accumulation to BASELINE in every window; test added).
- Parity (simulated venue, 40 scenarios incl. recorded 0050z/0115z/0140z): identical send/cancel/inventory/payoff vs c7559a12 with patient switches (+BOUNDARY_STOP, OPEN_ATTRIBUTION, ACCUM_SPLIT_LOG). OPEN_KEEP_PARTIAL=ON changes only partially filled openings (keeps resting opening rows).
- Limits vs patient: contracts 0.5→1 (strict); unmatched 0.40→0.80; window loss 0.50→0.80; daily 5.00→4.00; campaign 2.00, exposure 2.00, side 1.20, taker allowance 0.08 / pair cap 1.15, consecutive stop 3 / 0.15 unchanged; 6 windows.
- Draft package for 01:45Z: readiness READY, no blockers. Full regression running (first attempt invalidated by a full scratch disk). Earliest start with sequential checks: 02:00Z. Not approved.

## 2026-12-17 04:45Z — p1x6-0315z result, selling verdict, five-contract status

- **btc5m-p1x6-20261217-0315z on dd6c287d (venue-settled): −$0.0819.** 0315z −0.2600 (stranded UP opening @0.26), 0320z +0.0549 (fee 0.02), 0325z 0, 0330z 0, 0335z +0.1232, 0340z 0 (opening refused, no two-sided quote). Clean boundary stop 03:45:24Z outside a window; lane disarmed (MONITOR, can_submit false); watchdog open_orders 0, nothing submitted after 03:45Z expiry.
- Both one-contract campaigns combined: −$0.0773 settled. All 5 two-sided windows positive (+$0.5027); both losses are stranded openings (−0.32, −0.26). Diagnosis of stranded openings from actual fills: in progress.
- **Sell appreciated inventory then replenish (MODELED, not realized):** refuted on venue-settled Friday tape — all 36 cells worse than hold (−0.02 to −0.175/contract), worst-case floor lower in every cell. Evidence: `dev/l5-btc5m-sell-study` 4d1d28654 (`SELL_REPLENISH.md`). Not to be integrated; decisive test would need deeper books, trade feed and ~300 settled windows.
- **Five contracts with accumulation (option 2):** engineering on `dev/l5-btc5m-p5-accum2` (in progress). 2033a4a5 deployment HELD (superseded). Approval package pending: no deploy, arming or limit change requested yet.

## 2026-12-17 05:45Z — PENDING OWNER APPROVAL: five contracts with accumulation (option 2)

- Candidate `fb7f535a5330b36ad88c1c59b3c577fabf699fce` (`dev/l5-btc5m-p5-accum2`), offline only. Opt-in stage-5 scaling (stage table field + matching campaign document + OPEN_QTY=5); stages 1/10/20 unchanged; stage-1 golden matches 2033a4a.
- Changes: stage-aware exposure cap (5.00 → stage 7.50), accumulation clips × opening size, worst-case-loss (not gross) vs account loss room and $3 campaign room, no half-filled two-sided opening.
- Tests: new e2e 32 passed; affected modules 1,766 passed (2 baseline failures); full suite 45 failures = 43 baseline + 2 failing identically on 2033a4a.
- Approvals needed: (1) disarmed deploy of fb7f535a to l5-btc5m-live; (2) raise lane `L5_ACCOUNT_MAX_EXPOSURE_USD` 2.00 → 7.50 (minimum 6.40). Daily halt $5, campaign $3, lifetime headroom unchanged. Then (3) separate arming approval for a regenerated 5x6 package.

## 2026-12-17 09:30Z — fb7f535a deployed DISARMED; account cap 7.50; 5x6 arming package PENDING

- Owner-approved: l5-btc5m-live now runs fb7f535a (pinned), disarmed (MONITOR, can_submit false); `L5_ACCOUNT_MAX_EXPOSURE_USD` 2.00 → 7.50 (boot shows account_cap_usd 7.50). Prior container stopped clean outside a window. Watchdog 0 open orders.
- Pre-checks: all prior settlements reconciled; lifetime headroom ≈ 4.47 (≥ 3); equity ≈ $292 (≥ 7.50); deployment/safety tests on exact SHA 1,159 passed.
- PENDING: arming btc5m-p5x6-20261217-1000z (10:00Z–10:30Z, fallback 10:15Z–10:45Z). Package READY, blockers []. Diff vs the 1x campaign is size only: OPEN_QTY 5, stage-5 table, side 4, unmatched/window 3, imbalance 5, recovery allowance 0.40 (= 0.08 × 5), campaign loss 3.

## 2026-12-18 00:45Z — campaign btc5m-p5t-20261217-2330z result and raced-fill fix

**Campaign (release ad9ff1a9), expired 00:00Z, disarmed; watchdog 0 open orders, 0 post-expiry submits.**
- 23:30Z: UP 5 @0.40 filled at t≈8 s during a reprice cancel; DOWN never filled. Settled −$2.00 (lane settlement record; maker fees $0).
- 23:35Z–23:55Z: no orders. Every opening refused `BTC5M_ROOM_WORST_LOSS` (lifetime room ≈ $1.31 after the loss).

**Root causes (23:30Z)**
1. Recovery skipped in the raced step. The fill was booked at t=8.36 s, but `not raced` also skipped the opening-recovery fallback. The first evaluation came at t=19.46 s (DOWN 0.87 > 0.75 cap). The authenticated ladder shows a DOWN 5-lot at 0.60–0.64 from +0.1 s to +4 s, a pair all-in of about 1.03–1.07, within every cap.
2. The private order stream ran in SHADOW. A pre-existing service variable `L5_BTC5M_PRIVATE_ORDER_STREAM_SHADOW=ON` wins over `PRIVATE_ORDER_STREAM=ON`. The stream was healthy and received the FILLED update, but by design no event reached the session. Not binding here: a public print hint found the fill 0.4 s later.

**Fix:** `c5da49f5bc3a959efb1bae0358432c43b9cd547d` (branch dev/l5-btc5m-early-recovery), `L5_BTC5M_RACED_FILL_RECOVERY=ON`, default off. Five tests pass; full regression shows no new failures. Estimated (SIMULATED from the recorded book) 23:30Z outcome with the fix: a pair at about 1.046, roughly −$0.23 instead of −$2.00.

**Needs owner approval:**
- (a) the release c5da49f5 with the switch ON;
- (b) clearing the PRIVATE_ORDER_STREAM_SHADOW service variable so stream hints reach the session;
- (c) any campaign. Remaining lifetime room is about $1.31, so a 5-lot two-sided opening is refused until room is restored or the size is reduced. Both are limit or strategy decisions.

## 2026-12-18 01:15Z — progressive opening release e71d0ec8 (awaiting owner)
- c5da49f5 deployed DISARMED (00:39Z) with raced-fill recovery ON and stream SHADOW cleared. Stream: mode HINTS, effect HINTS_ACTIVE, connected, verdict PASS. Session attachment can only be observed in an armed window.
- e71d0ec86052a7de0343569b223ce3dff990f3f9 (branch dev/l5-btc5m-early-recovery) adds two default-off switches: L5_BTC5M_PROGRESSIVE_OPEN=1,3 (open 1 contract, expand to 3, then 5 once paired) and L5_BTC5M_OPEN_ROOM_SHRINK=ON (one retry at the largest pair inside the reported loss room; the authoritative precheck still runs). Full regression shows no new failures (31 failed / 14 errors, all pre-existing).
- SIMULATED comparison for 17 Dec (12 full-size windows): stranded opening losses -8.20 full vs about -1.64 progressive. Up to -2.75 of opening-pair edge is lost if no expansion fills. Each stranded 3-lot expansion costs about -0.90. Net range is +3.81 to +6.56 before expansion strands. Not realized P&L.
- Campaign package btc5m-p5g (6 windows): limits identical to the previous stage-5 package; only the four switches differ. Readiness: READY, no blockers. Needs: approval of the e71d0ec8 disarmed deploy, then separate approval to arm.

## 2026-12-18 01:20Z — Win-Win lifecycle replay of e71d0ec8 (SIMULATED, no parity)
- The live proposer was stepped over the recorded 17 Dec public quotes (~2 s) for 1900–1920, 1515, 1025 and 23:30 after the modelled recovery. Fills are assumed.
- Lot sizes are not reduced by the progressive opening: rungs of 2.50 and 5.00 appear in both modes.
- Reversal case 1910: progressive ends UP +3.82 / DOWN +0.47, against full-size UP +5.04 / DOWN +0.06.
- One-way collapses (1515, 23:30): the falling-side ladder adds raise one outcome and lower the other. No complement is affordable, so the other outcome settles negative in both modes.
- Totals: FULL −9.82, PROG −3.87. The replay does not match live on 1900, 1905 and 1515, so it is diagnostic only.
- No new code change. The package for e71d0ec8 is unchanged.

## 2026-12-18 01:47Z — e71d0ec8 deployed DISARMED; campaign awaiting arming approval
- Deployment 1ed69b81 (01:44Z). Stream mode HINTS. execution_resolved shows raced_fill_recovery true, progressive and room-shrink unset (the campaign package sets them), and limits unchanged. Lane is RESIDENT_DISARMED with can_submit false. Watchdog: 0 open orders.
- Packages built, READY with no blockers: btc5m-p5g-20261218-0200z and btc5m-p5g-20261218-0230z. Arming needs separate owner approval.
- Accumulation-economics investigation (offline, not in any package): a per-decision diagnostic computes p* = (qH−C)/(qH−qL), the complement quantity needed and whether it is fundable.
  - 23:30: each falling-side add raises p* (0.60 → 0.74), but the complement ask rises faster (0.75 → 0.87) and the needed quantity grows from 2.6 to 9.4. Win-Win was never reachable within limits.
  - Candidate "keep Win-Win fundable" sizing:
    - full-size 1515: −1.07 → −0.47; 23:30: −1.26 → −0.65; 1910 reversal unchanged;
    - progressive 1910 reversal: +0.47 → −0.00 (worse);
    - it does not see one-leg fills of two-sided expansion orders.
  - Not ready for promotion: the replay does not match live.

## 2026-12-18 03:04Z — campaign btc5m-p5g-20261218-0230z result (e71d0ec8)
- Armed 02:10Z after pre-arm checks: headroom ARM_OK (lifetime 1.3134), reconciliation RESERVED (allowlisted −0.16 only), watchdog ARM_OK, expiry 03:00Z. Disarmed at 03:01Z; lane is RESIDENT_DISARMED, watchdog shows nothing submitted after expiry and 0 open orders.
- Venue-settled: 0230 −0.146, 0235 +0.1343, 0240 +0.1898, 0245 −0.118, 0250 +0.1139 = +0.1740. 0255 is Win-Win at +0.156 on both outcomes but awaits venue settlement.
- 03:02:45Z update: 0255 venue-settled (UP won) +0.156. Campaign venue-settled total over 6 windows: +$0.3300 (4 positive, 2 small negative). Lane disarmed; no open exposure.
- All six openings were 1 contract per side. Progressive expansion to 3 was never placed; cause under investigation.
- The opening's missing leg was taken by recovery 9–35 s after the first fill.

## BTC5m live-validation baseline (owner, 2026-12-18)

- Baseline release: `e71d0ec86052a7de0343569b223ce3dff990f3f9` (branch `dev/l5-btc5m-early-recovery`), package configuration P5G (progressive 1,3; room shrink; raced-fill recovery; stream HINTS; limits campaign 3 / window 3 / unmatched 3 / side 4 / exposure 7.50 / daily 10.50).
- Reference result: campaign btc5m-p5g-20261218-0230z, six windows venue-settled +$0.3300, fees $0.05.
- Next six-window package: the builder reproduces P5G byte-for-byte except campaign ids and times (dry run checked). Approval-freshness rule requires building it shortly before the approved slot. Needs a slot and separate arming approval.
- Expansion finding: expansion (2.00/side) was proposed 62 times; the 50%-of-locked-profit reserve rule cut it to ~0.08. Not account room. Default-off candidate `8138231e` on `dev/l5-btc5m-expand-reserve` uses the approved $0.40 retention budget for expansion orders only (about 1.7-1.9 per side, not 3). Not for live without separate approval.
- 04:45Z: campaign btc5m-p5g-20261218-0430z running on e71d0ec8 (armed 04:01Z, all pre-arm checks ARM_OK). Approved next: deploy 8138231e disarmed after 05:00Z, arm btc5m-p5x-20261218-0530z (05:30-06:00Z).
- Candidate `638ed0e2` on `dev/l5-btc5m-complement-first` (default-off L5_BTC5M_WW_WINWIN_COMPLEMENT=ON): full regression clean apart from one parallel-order flake that passes alone. Not approved for live.

## 2026-12-18 05:45Z — status
- Campaign btc5m-p5g-20261218-0430z (e71d0ec8) closed at 05:00Z; watchdog: nothing submitted after expiry, 0 open orders. Venue-settled: 0430 +0.0888, 0435 +0.130, 0440 −0.072, 0445 −0.420, 0450 +0.0452; 0455 Win-Win +0.054 (UP won, credit pending). Net ≈ −0.174.
- 8138231e deployed disarmed 05:04Z; campaign btc5m-p5x-20261218-0530z armed 05:11Z (headroom/watchdog ARM_OK, expiry 06:00Z). Expansion reserve confirmed active live (reserve RETAIN_BUDGET, expansion room 2.00/side). Settled so far: 0530 −0.75 (dead opening leg), 0535 +0.004 (Win-Win 2.2/2.2).
- Finding: every loss tonight started with a failed or late opening leg; every two-sided window was profitable. Opening completion is the primary engineering priority (owner, 05:4xZ).
- Offline candidates (local, not pushed, not approved): seed immediate recovery ba39000aa/da063ee5b — FAILED validation (worst window −0.13), parked. Ladder repair floor 1807759de — kept disabled (weak evidence). Own-fill wake during pending cancel 7ddc9a37d (L5_BTC5M_OWN_FILL_WAKE_CANCEL_EVENT) — full regression running. Opening-method comparison and market-making repo review in progress.

## 2026-12-18 07:45Z — p5x campaign closed (hourly check-in)

- Campaign btc5m-p5x-20261218-0530z (release 8138231e) expired 06:00Z; lane self-disarmed (RESIDENT_DISARMED, ENVELOPE_EXPIRED, can_submit false). Explicit disarm variable delta still to be applied in the main session.
- Per-window settlement: 0530 −0.75, 0535 +0.004, 0540 +0.107, 0545 +0.072, 0550 −0.37, 0555 Win-Win floor +0.09 (venue credit pending). Venue-settled total −0.937; with 0555 ≈ −0.85. Not profitable.
- No 1→3 progressive expansion order observed; extra inventory came from 0.6-ct ladder rungs (rung cap) and completions.
- Candidates (local, not pushed, not approved): opening touch cap 1e9606dee; own-fill-wake-through-cancel 7ddc9a37d (full regression: no new failures vs 8138231e); pivot trigger 5cc1c808c (default-off; earlier opening recovery within existing taker limits — needs owner approval as taker use).
- Pending owner decision: integrated package of the above on 8138231e for a bounded probe.

## 2026-12-18 12:45Z — release candidate r9 (awaiting owner approval)

- Lane explicitly disarmed 12:05Z (no redeploy); watchdog passed, open_orders 0, no submissions after expiry.
- p5x reconciled: 0530 −0.75, 0535 +0.004 (after 0.02 fee), 0540 +0.107, 0545 +0.072 (after 0.02 fee), 0550 −0.37, 0555 +0.09 Win-Win (credit pending). Total ≈ −0.85.
- Candidate SHA 5bd29ab381bf1e9782262c11fdb1db8ba5339698 (branch dev/l5-btc5m-release-r9) = 8138231e + opening touch cap + own-fill wake through pending cancel + pivot trigger (stays OFF: replay negative) + expansion fill.
- Full regression: 29928 passed; 31 failed + 14 errors, identical set to the 8138231e baseline (pre-existing).
- Package config delta vs p5x: WW_OPEN_TOUCH_TICKS=2, OWN_FILL_WAKE_CANCEL_EVENT=ON, EXPAND_FILL=ON, KEEP_VALID_RESTING=2. No limit, capital or taker change.
- Owner decisions open: (1) deploy+arm r9 for one six-window campaign; (2) release locked Win-Win reservations before venue settlement (delayed 0540/0550 openings ~35–45 s); (3) floor-improving completions beyond 0.08/ct (modeled upper bound only).

## 2026-12-18 14:40Z — R9 result and baseline-reproduction package (pending owner approval)

R9 (5bd29ab38, 14:00–14:30Z), venue-settled: +0.1285 over five windows. The 14:25 window is locked Win-Win (+0.01), credit pending. Five of six windows were Win-Win. Zero stranded openings, maker share 83%, fees 0.03. One loss (14:10, −0.186): the opening was completed by taker at a pair cost above 1.00. The lifetime headroom blocked nothing. Lane disarmed 14:31; watchdog passed, open orders 0.

Next package btc5m-base-20261218-1600z (16:00–16:30Z, six windows). Release 5bd29ab38 is already deployed and needs no redeploy.
- Strategy and sizing: Dec 16 19:10 baseline (c7559a12): 1 contract; side/unmatched/window limits 1.20/0.40/0.50; retain budget 0.05; taker max loss 0.08/ct. The R9 strategy flags are off: EXPAND_FILL, PROGRESSIVE_*, ADAPTIVE_OPEN_SIZE, KEEP_VALID_RESTING, TOUCH_TICKS, LADDER_RUNG_SCALE, EARLY_RECOVERY.
- Kept fixes made after the baseline: own-fill wake (+ through a pending cancel), private order stream, fast cancel confirm, raced-fill recovery, recovery deadline from placement, boundary stop, keep partial, presend redecide, reservation gross-loss split, venue-authoritative ENFORCE, attribution logs.
- Offline readiness: READY, no blockers. A fresh preflight is required at arming.

## 2026-12-18 15:05Z — 16:00 baseline arm withdrawn; two decisions
- Armed 14:48Z (preflight ARM_OK), then disarmed 14:50Z and redeployed. Clean boundary stop at 15:00Z; zero orders were placed. Reason: the arming check binds on the conservative ledger figure (lifetime headroom 0.7604), but the in-window check uses the venue-authoritative figure (headroom 20.71). A campaign with a $2.00 loss cap could therefore pass the 0.7604 figure.
- Proposed: identical package with campaign loss halt 0.70 (btc5m-base70-20261218-1600z). Offline READY. This is a tightening only.
- 14:10 diagnosis: after the final DOWN fill the window held 1.3 UP / 2.2 DOWN (worst −0.186). The UP complement rested at 0.79 against a 0.88–0.98 book. The loss-reducing joins at 0.87–0.88 would have left both outcomes at about −0.07/−0.08, but they were refused by COMPLETION_LOSS_BUDGET (0.05). That budget counts the absolute locked loss, not the improvement over the current worst case. Crossing was disabled.

## 2026-12-18 15:45Z — base70 armed; two offline corrections ready (default-off)
- btc5m-base70-20261218-1600z armed 15:40Z on 5bd29ab38 (owner-approved). Preflight passed (watchdog ARM_OK; conservative lifetime headroom 0.7604 > 0.70 campaign cap). Watchdog expiry 16:30Z.
- Pending owner decision: L5_BTC5M_WHOLE_POSITION_REBALANCE (b1819cde9). Loss-budget and per-lot cap exemptions for complements that strictly improve the worst case. 7 new tests and 573 related tests pass. Known gaps: quantity = imbalance; seed lot path unchanged; cancel-pending orders not counted in the keep-touch check.
- Pending owner decision: L5_BTC5M_RUNTIME_CONSERVATIVE_LIFETIME (cb69dd5c0). Caps the in-window loss room at the conservative lifetime headroom; fails closed. 6 new tests and 200 account-risk tests pass, the same results as the base release.

## 2026-12-18 16:45Z — base70 result; R10b in preparation
- base70 (16:00) made no trades. The two-leg 1-contract opening needs a reservation of about 0.90, which exceeds the 0.70 campaign cap (SET_PRECHECK:SHARED_RESERVATION). Disarmed 16:09Z, process NOT_ARMED. Watchdog 16:31Z passed: 0 open orders, nothing submitted after expiry.
- Correction to an earlier report: the effective unmatched and window limits were 0.80 (stage 1x6 approval docs), not 0.40/0.50.
- R10b (dev/l5-btc5m-release-r10b, 6436b1a3c, pushed): Win-Win seed-path rebalance, conservative lifetime fix, admission harness and preflight. Admission passes in all six capabilities only with OPEN_QTY 0.5 plus the size-scaled stage; the owner approved preparing that configuration. Live-profile rerun, package and regressions are in progress. Deployment and arming still need owner approval.

## 2026-12-18 17:12Z — R10b ready for owner approval
- Release f0c6fab21a36102d0e6dd7a4104ac903e3831828 (dev/l5-btc5m-release-r10b). Full regression: 31 failed / 29988 passed / 14 errors. Failure set identical by name to R9 (pre-existing).
- Package btc5m-r10b-20261218-1900z (19:00–19:30Z, six windows): OPEN_QTY 0.5, size-scaled stage, WHOLE_POSITION_REBALANCE=ON, RUNTIME_CONSERVATIVE_LIFETIME=ON. No loss limit raised. Taker allowance is 0.04 per opening (0.08/ct × 0.5).
- Checks passed: admission preflight with all six capabilities (live straddle profile, headroom 0.7604) and offline readiness READY.

## 2026-12-18 17:45Z — R10b campaign live (owner-approved)
- Owner approved release f0c6fab21a36102d0e6dd7a4104ac903e3831828, package btc5m-r10b-20261218-1745z (17:45–18:15Z), fallback 1800 unused.
- Deployed disarmed 17:21Z; watchdog expiry 18:15Z (0 open orders); armed 17:27:16Z: PREARM_WATCHDOG ARM_OK, PREARM_HEADROOM ARM_OK (conservative headroom 0.7604 >= 0.70).
- Effective config: open_qty 0.5, exposure 2, side 1.20, unmatched/window 0.80, taker completion off. Limits unchanged. Sports locked.
- Regression parity with R9 (identical failure set). Readiness READY; admission preflight PASS.
- Disarm at expiry 18:16Z with redeploy; settlement reconciliation to follow. No pending approval items.

## 2026-12-18 18:40Z — R10b 1745 campaign reconciled (functional baseline)
- Venue account ledger: realized trading P&L moved -101.0796 -> -101.0031 = **+0.0765 settled and credited** (snapshot 18:15:36Z, status RESERVED). Matches the lane's sum across 6 windows: +0.0261, -0.0248, +0.0226, +0.0189, -0.0165, +0.0502. 47 fills, fees 0.03 (3 taker opening completions). Conservative lifetime headroom now 0.8369.
- Diagnosis: the result of every window tracks the worst case locked when the opening completes (+0.045, -0.020, +0.045, +0.035, -0.010, +0.045). Both losses come from a one-sided opening fill during a fast move, completed by taker at pair cost 1.00-1.02. The later 3-6c lot + 94-98c complement pairs were roughly neutral (-0.0048 in 1750, about 0 in 1805). Whole-position rebalancing activated and improved the worst case each time (1805: -0.0525 -> -0.0165).
- No correction adopted (only two instances). Next validation proposed on R10b unchanged; awaiting owner time and approval.

## 2026-12-18 18:45Z — PENDING OWNER APPROVAL: next R10b validation
- Package btc5m-r10b-20261218-1900z (19:00–19:30Z, watchdog 19:30Z); fallback btc5m-r10b-20261218-1910z (19:10–19:40Z, watchdog 19:40Z).
- Release f0c6fab21 already deployed and disarmed. Settings identical to the 1745 package apart from IDs and times. Admission preflight PASS (headroom 0.8369); readiness READY.
- Action needed: approve setting the watchdog and arming.

## 2026-12-18 19:45Z — R10b 1950 campaign armed (owner-approved fallback)
- 1910: missed. The arm variables were saved but Railway only redeployed at 19:11:38. The lane refused with CAMPAIGN_ALREADY_STARTED, the disarm values were restored, and no orders were placed.
- 1940 primary: missed because of tool latency. Its package was never applied to the lane.
- 1950 fallback: new deployment started 19:40:14 and the lane logged ARMED at 19:41:13 (prearm watchdog and headroom checks ARM_OK, headroom 0.8369). Watchdog expiry 20:20Z, 0 open orders, configuration identical to 1745.
- Disarm scheduled at 20:21Z. No pending approval items.

## 2026-12-18 R10b 1950z campaign — complete, disarmed, reconciled
- Release f0c6fab21a36102d0e6dd7a4104ac903e3831828, campaign btc5m-r10b-20261218-1950z (19:50–20:20Z).
- Disarm applied 20:21Z; new deployment SUCCESS 20:22:21Z; gate ENVELOPE_EXPIRED; watchdog 0 open orders.
- All 6 windows Win-Win; each settled at its locked floor: +0.0150, +0.0278, +0.0176, +0.0863, +0.0275, +0.0411 = +0.2153.
- Account realized trading P&L delta: −101.0031 → −100.7878 = +0.2153 (matches). Fees 0.02 (two taker opening completions). No venue rejections.
- Lifetime headroom now 1.0522. Lane disarmed; no further campaign authorized.

## PENDING APPROVAL — R10b 24-window validation (prepared offline, not deployed, not armed)
- Release f0c6fab21a36102d0e6dd7a4104ac903e3831828 (unchanged). Configuration identical to R10b 1950z except ids/times/window count.
- Primary btc5m-r10b-20261218-2105z 21:05–23:05Z, watchdog expiry 23:05Z. Fallback btc5m-r10b-20261218-2120z 21:20–23:20Z, watchdog expiry 23:20Z.
- 24 windows; campaign loss halt $0.70 (unchanged); stage 0.5x24 (per-window/side/exposure/unmatched limits unchanged).
- Admission preflight PASS (headroom 1.0522), offline readiness READY for both.
- Opening-lock reconciliation (venue avgPx): 12 windows opening locks +0.440, settled +0.2918; post-opening activity −0.148.

## 2026-12-18 R10b 24-window campaign — ARMED (fallback)
- Primary 2105z invalidated (never applied; worker restart left no safe buffer). Fallback btc5m-r10b-20261218-2120z applied.
- Watchdog expiry 23:20Z (sweep healthy, 0 open orders). Lane deployment SUCCESS 20:50:41Z; PREARM_WATCHDOG ARM_OK, PREARM_HEADROOM ARM_OK (1.0522), L5_BTC5M_ARM armed:true 20:50:40Z.
- Campaign 21:20–23:20Z, 24 windows, $0.70 campaign loss halt; all strategy/limits unchanged. Disarm scheduled 23:21Z.

## 21:45Z status — R10b 2120z campaign running (unchanged)
- Settled: 2120 +0.0355, 2125 +0.0474, 2130 −0.1700 (stranded opening), 2135 +0.0936 → +0.0065. Gross loss 0.17 / 0.70.
- 2130: DOWN 0.5 @0.34 filled t=37.8; UP completion affordable (loss 0.0247/ct, $0.012) but WAIT_TRIGGER; t=49 UP 0.78 → LOSS_ABOVE_PER_CONTRACT (0.1389/ct > 0.08). Offline trigger study running.
- Offline: Candidate E (Win-Win protect switch, default off) implementation + regression in progress; no approval item yet.

## 2026-12-20 Campaign B 04:30–05:00Z (lane 2e76f9333, account c1b19c2) — COMPLETE
- Executed and disarmed (envelope expired 05:00:10Z; disarm delta applied). Watchdog: 0 open orders, nothing submitted after expiry.
- Four of six windows traded, and every one reached Win-Win with no stranded openings. In 0445 and 0455 the opening order rested and never filled.
- Settlement arithmetic is about +0.1625. Publisher booked utc_day moved from −0.3174 to −0.1549 (+0.1625, matches).
- Two taker completion crosses (0430, 0440), both inside the caps. No order-read retries were needed.
- Status: RESERVED, binding headroom 2.0126. No rearm; new owner approval is required.

## PENDING OWNER APPROVAL — Campaigns C 07:00–07:30Z and D 08:00–08:30Z (2026-12-20)
- Same release and config as Campaign B. Only campaign-scoped keys change.
- Admission PASS at 2.0126; readiness true.
- Approval deadline for C: 06:30Z (arming starts by 06:40, armed confirmed by 06:50).
- D requires C reconciled, arming by 07:40, and armed confirmed by 07:50.

## 2026-12-20 C/D approved (owner, 05:38Z)
- Hashes approved: C 39372f34…, D b0b657a6….
- C 06:00Z was skipped because approval arrived after the arming deadline.
- D 07:00–07:30Z: settings deployed disarmed at 05:39Z, watchdog expiry 07:30Z. Arming will start by 06:40Z after preflight.

## Standing permission (owner, 2026-12-20 ~05:55Z)
- I may stage campaign-specific settings disarmed on an already-approved release and configuration, before the final arming approval.
- Before and after each staging, verify that submission is disabled, the watchdog is healthy and there are 0 open orders.
- Arming, live orders, new releases, taker expansion, capital increases and safety-limit changes still need explicit approval.
- The 20-minute arming and 10-minute confirmation rules are kept.
- Runtime arming mechanism (removing the second deploy): development and testing only, on branch dev/l5-btc5m-runtime-arm.

## Campaign D 07:00Z — SKIPPED (06:45Z)
- The arm-settings call was waiting on a tool permission prompt when the worker restarted. It never ran, and the 06:40Z start-arming deadline passed.
- The lane stayed disarmed throughout (submission paused, shadow-only, NOT_ARMED); no orders were placed. The D settings stay staged disarmed until their 07:30Z expiry.
- Campaign B therefore remains the only validation result on release 2e76f9333.
- Offline work under way:
  - runtime-arm race tests on dev/l5-btc5m-runtime-arm (da6657ce7 plus follow-ups);
  - dynamic sizing and asymmetric accumulation on dev/l5-btc5m-dynsize-asym;
  - opening vs accumulation decomposition.

## Overnight engineering (07:45Z), all offline, nothing deployed
- dev/l5-btc5m-runtime-arm 4090f9586: runtime arming without redeploy, flag default OFF.
  - 87 tests cover replay, concurrency, restart, expiry, halt races and disarm during arming.
  - 3 race bugs found and fixed.
- dev/l5-btc5m-dynsize-asym e1ab895bb:
  - Dynamic sizing is inert by design: the seed path bypasses the sizer, and the sizer needs a forecast edge.
  - New controlled asymmetric accumulation, default OFF, floor-gated within existing caps. 23 tests.
- Candidate dev/l5-btc5m-cand-rtarm-asym fbc6544f4 = 2e76f9333 + both of the above. Full regression: 30253 passed, 31 failed, 14 errors; the 45 failing names are identical to the baseline.
- Decomposition, Campaign B: openings +0.140, accumulation pairs +0.048, residual −0.026.
  - The 00:30 campaign lost on one stranded opening.
  - Lane session reports differ from the publisher's venue booking by 0.04 on 00:30 (publisher authoritative).

## Next approval items
1. Repeat of Campaign B on exact release 2e76f9333 (no code change). Settings staged disarmed after the owner returns. Approval needed ≥20 min before start.
2. Candidate fbc6544f4 as a future release, both flags OFF initially. This is a separate approval: a new money-capable release.

## Update (offline)
- dev/l5-btc5m-dynsize-asym 0a35bac01: per-window cumulative floor-give-up cap (window_floor_budget_usd, default 0.05). Full regression: 45 names, identical to the baseline.
- The 0.04 gap on the 00:30 campaign was a bug in the offline decomposition tool, which priced taker fills at their limit instead of avgPx. The lane report and the publisher agree at −0.3174.
  - Corrected opening pairs: B +0.140, 00:30 +0.015.
- Candidate updated: dev/l5-btc5m-cand-rtarm-asym 8d7bdb983 (focused suites 114 passed).
- Candidate 8d7bdb983 full regression: 30257 passed; the 45 failing names are identical to the baseline.

## 2026-12-20 Campaigns E/F on 2e76f9333 (owner-approved; settings 59122a16… / 3630594b…)
- E 14:00–14:30Z: 6 of 6 windows Win-Win, settlement arithmetic +0.1905. The publisher's booked day moved by the same +0.1905. Close clean.
- F 15:00–15:30Z: staged and preflight passed at headroom 2.2031. Armed boot at 14:40:12Z.
- Candidate review: final 3329892566 (regression on 8ee7023d9; the 45 failing names are identical to the baseline).
  - Fixes: durable asym floor budget and single-process lock.
  - Staged sequence is in analysis/l5/btc5m/RELEASE_REVIEW_8ee7023d9.md.

## 2026-12-28 05:30Z — BTC5m independent accumulation, signed successor `a7d7e880d`

- Release candidate: `a7d7e880d46b0adb39a8a9c3bd3e2a61eaf93070` (signed, GitHub-verified), on `dev/l5-btc5m-independent-accum-1798391049`.
- Full regression clean (failing set = 45 baseline ids, 0 pass→fail); admission preflight PASS on the exact default package, 42/42.
- Awaiting owner: (1) decision to stage three standing lane switches empty (own-fill wake, pre-send touch tolerance, first-rung fallback), without which admission fails for this mode; (2) approval to deploy `a7d7e880d` disarmed; (3) window times; (4) separate arming approval after a fresh preflight.
- Nothing deployed or armed. Production lane still disarmed on `a23ef6de8`.
