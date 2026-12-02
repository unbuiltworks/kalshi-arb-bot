# Morning report — 2 Dec 2026

## 1. Completed changes (commits)

| What | Branch | SHA |
|---|---|---|
| Late-cutoff hedge exception: 3 defects fixed (+4 tests, one end-to-end trace) | dev/l5-favorite-simple | 4624c458f |
| Reliability (+12 tests). Market WS: the venue rejected our heartbeat, and error frames no longer count as liveness. Account-risk reason is now carried into log/heartbeat. First-audit delay is configurable. | dev/l5-reliability | 1d942ec04 |
| Integration merge | dev/l5-favorite-simple | e45eaad8e |
| Account risk: own-loss double count fixed (publisher list truncated alphabetically at 400). Reward-row count was taken after the 50-row cut; now taken before. | dev/l5-favorite-simple | a2290e996 |
| Pinned game no longer released when flat/idle (+3 tests) | dev/l5-favorite-simple | cb6d55699 |
| Release (deployed for the owner-authorized run) | release/pmus-integrated-a2290e996 | 3523dd94e |
| Next disarmed RC (not deployed) | release/pmus-integrated-cb6d55699 | 7ee9e8064 |
| Incremental venue-cost attestation (flag off) | dev/l5-incremental-attestation | da006acdd |
| Review fix: index save failure no longer wedges attestation; shadow mode; live mode gated by owner clearance; freshness rule | dev/l5-incremental-attestation-review | 88da14a7d, e6e449c96 |
| Publisher RC: shadow-capable, not deployed | release/l5-pmus-live-incremental-shadow-e6e449c96 | bd141f74b |
| Economics reconciliation report | analysis/l5-economics-20261202 | 05f86194c |
| Reliability report | dev/l5-reliability (analysis/l5/ops/RELIABILITY_20261202.md) | 1d942ec04 |

## 2. Regression
- **a2290e996 and cb6d55699, full suite (sequential):** 26 failed. The failing set is identical to the 26 baseline failures in rc_fail_ids.txt.
  - 8,168 passed on a2290e996.
  - 8,171 passed on cb6d55699.
- **Flag-off harness:** byte-identical to 3bedcf3ed in all 4 configs.
- **Route B stress:** order stream and stdout identical.
- **Incremental attestation, attestation suites:**
  - flag off: 394 passed, 2 xfailed;
  - shadow store writes identical to base across 359 tests;
  - shadow tests: 15/15.

## 3. Production / watchdog (verified 06:35–06:56Z)
- **pmus-spring-l5-probe:** deployment 54557d4e (release a2290e996).
  - Window 04:00–06:30Z; relocked at 06:30:04Z (`window_ended`, new exposure and completions locked).
  - 0 resting orders, no safety latch, ACCOUNT_RISK ok.
- **Watchdog l5-halt-watchdog:** sweeping every 20 s, 3 registries OK, no emergency cancel, no overdue or unverified orders.
- **Account-risk publisher l5-pmus-live:** unchanged (9b5f4995a). Readable since 03:36:08Z.
- **Recurring blip:** `ACCOUNT_DRAWDOWN_UNREADABLE`, a few seconds at a time, roughly every 5–20 min. It fails closed (3 orders refused at 04:54). The publisher briefly omits its drawdown figure; this is a publisher-side cause, not yet fixed.

## 4. Economics (venue-reconciled; labels strict)
- **Bot only, 21 Nov – 2 Dec:**
  - settled trading −$23.05 (pair cash +$4.99; residuals −$29.20);
  - PAID rewards +$2.31;
  - net −$20.75;
  - fees $0, rebates $0.
- **1 Dec ind-cle:** −$1.42 settled.
- **Owner manual, 2 Dec:**
  - jaljoh prop +$0.7904 (attested);
  - atl-mia +$0.272 (attested).
- **Rewards:** every row since 27 Nov is SKIPPED. Share is ~1e-6 of the pool at our size.
- **Overnight live run MIN–POR** (owner-authorized; `aec-nba-min-por-2026-12-01`; 04:17–06:01Z active):
  - 20 maker fills; 0 taker orders. The favourite flipped 6 times and the bot followed each flip without a restart.
  - Final position: NO 3.4 (cost $2.036) and YES 2.2 (cost $0.832). Of this, 2.2 was paired at an average pair cost of about 0.977, and 1.2 NO was residual.
  - Result: YES settled at 1 (Timberwolves won), public final price, recorded 06:37:18Z.
  - **Settled −$0.668**, made up of:
    - pair cash about +$0.05;
    - residual −$0.7186. The venue-reconciled unmatched cost was also $0.7186.
  - Rewards: PAID unchanged at $25.10, so +$0 for this run. `rows_on_our_markets` now counts correctly (116).
  - Observed behaviour: the ladder bought the favourite repeatedly as its price fell (0.75→0.54), the adverse-selection pattern. Hedges filled at 0.36–0.39. The $1 residual cap and pair cap bound the damage as designed.
- **Overnight bot total (2 Dec):** ind-cle −$1.42 plus MIN–POR −$0.668 = **−$2.088 settled**.

## 5. Remaining blockers
1. **Economics are negative.** The bot settled −$23.05 from 21 Nov to 1 Dec, and −$0.67 overnight.
   - Accumulating the favourite on dips is adversely selected: residuals lose more than pairs earn.
   - Rewards are effectively zero: every row since 27 Nov is SKIPPED.
   - No configuration tested so far shows positive settled expectancy.
2. **Publisher shadow deployment.** It needs owner approval before the incremental attestation can collect live agreement evidence. Until then each manual settlement blocks the account-risk reading for 16–32 min.
3. **Publisher drawdown blips** (`ACCOUNT_DRAWDOWN_UNREADABLE`). Fail-closed and short, not yet root-caused on the publisher side.
4. **The pinned-game idle-release fix** (cb6d55699) is not yet deployed. It needs owner approval.

## 6. Latest tested disarmed RC
- **Bot:** release/pmus-integrated-cb6d55699 @ 7ee9e8064.
- **Publisher:** release/l5-pmus-live-incremental-shadow-e6e449c96 @ bd141f74b (shadow first).

## 7. Infrastructure cost (estimate, 24 h averages at assumed list price)
- **Total:** ~$300–320/month across 30 running services (51 total, 21 idle). Over 90% of it is RAM.
- **Largest:**
  - l5-pmus-live ~5.3 GB;
  - l5-btc5m-live ~3.9 GB, growing (possible leak);
  - fidelity-runner ~3.9 GB;
  - native-shadow ~3.6 GB.
- **Retire candidates (owner to decide):**
  - 4 Gemini services, ~$37/month;
  - near-idle shadows, ~$16/month;
  - fidelity-runner + native-shadow, ~$77/month.

## 8. Next executable step
- **Owner approval:** deploy the publisher RC bd141f74b with `L5_INCREMENTAL_ATTESTATION=shadow`. This is observation only, and only the full walk writes.
- **Keep the bot locked.** cb6d55699 can be deployed locked at the same time.
- **Strategy decision for the owner.** The data does not support more size on the current rule. The two candidate changes are:
  - stop adding to the favourite while its price is falling (no-dip-buying / trend filter);
  - hedge earlier.

  Either would be one flag on the existing controller. I have not implemented either without your decision.
