# BTC5m profit A/B/C release fcd52313: pre-arm verification (OFFLINE, 2026-12-12)

* **Scope:** offline verification. Nothing was deployed, armed or set.
* **Railway:** read-only `list-deployments` and `get-logs` only. Lane `09271601`, fcvab24 deployment `e98e399a-7bbb-420e-be8e-6d8840304ccd` (bd3bfbe97, created 05:27:05Z, armed 05:28:04Z), and the latest lane deployment `57a45ba3` (e8fe8226, integ24).
* **Not read:** variable values. Raw logs are not committed.

Files written:
* `PACKAGE_FULL.md`, `PACKAGE_REDUCED.md` (executable specs);
* `CONTINUATION.md`;
* `campaign_report.py`;
* tests `tests/test_l5_btc5m_profit_abc_unreadable.py` and `tests/test_l5_btc5m_profit_abc_campaign_report.py`.

## 1. Exact 05:50Z configuration, and the package diff

**Logged at 05:28:04Z.**
* `L5_BTC5M_PLAN`: 24 windows 0550z–0745z, source OWNER_APPROVAL_WINDOW_STARTS, open budget 960, 2 orders/window.
* `L5_BTC5M_EFFECTIVE_CONFIG`: exactly as PACKAGE_DRAFT §3 lists it. Also: account_lanes 1, `p_*_set` all false, one_sided false, pace false, entry_bid_band 0:0, reprice_ticks 0, inventory_ranking false.
* `L5_BTC5M_ARM`: ok, nonce `…fcvab24-20261211-0550z-appr-…`.
* `L5_BTC5M_PERSISTENT_START`.
* `L5_BTC5M_START` (per window): preflight PASSED; budgets OPEN/COMPLETE/REPLACE 960.

**Arms proven from the STEP keys** (0550z idx 70 even, 0555z idx 71 odd):

| setting | fcvab24 | how |
|---|---|---|
| FCV | ALTERNATE: even A off, odd B on | `winwin_fcv_arm` |
| open-offset | **ALTERNATE, ticks 1: even C off, odd T ON** | `open_offset_arm`. PACKAGE_DRAFT said "on=false", which is wrong: it was on in every odd window, so it is **aliased with FCV B** |
| accumulation | mode ALL, on, 24 windows | `accumulation_arm` |
| dynamic accumulation | **ON** (`accumulation_eval.dynamic` true, gross_ceiling 10) with MARKET_DOMINANCE valuation | `accumulation_eval` |
| hybrid execution | **C, taker policy LOCK, granted false** | `hybrid_exec` |
| adaptive completion | ON, arm B, budget 0.05, ev_margin 0.002, min_dwell 20 | `adaptive_completion_arm` |
| Win-Win decide | on (`winwin_trace`, band 0.02, conservative-EV drops) | `winwin_trace` |
| straddle repeat / requote / leg age / resting | true / 2 ticks, join 0 / 240 s / max_resting 4, live bound 2 | EFFECTIVE_CONFIG |
| **dynamic sizing** | **effectively OFF** | see below |
| DYN_SIZE replenishment | absent (no module at bd3bfbe9) | no `dyn_size_arm` |

**Why dynamic sizing was off.**
* `L5_BTC5M_DYNAMIC_SIZING` routes every controller PLACE through `l5_btc5m_dynamic_sizing.apply` (controller `_decide_sized`). Whenever a PLACE exists, `apply` writes a `dynamic_sizing` block, and the executor copies it into the report.
* fcvab24 placed orders: window 0550z spent OPEN 2, COMPLETE 5 and REPLACE 7. Yet `dynamic_sizing` is null on all 1,094 STEPs, and no `slots_free` or `DYNAMIC_SIZING_ZERO` text appears in the deployment's logs.
* So the sizer was OFF in fcvab24. This matches the generator: `--dynamic-accum` emits `L5_BTC5M_DYNAMIC_SIZING=OFF` together with `L5_BTC5M_DYNAMIC_ACCUM=ON`.
* The controller and sizer modules are **byte-identical** between bd3bfbe9 and fcd52313; the diff touches only execution, runner, profit_* and account_snapshot. What `DYNAMIC_SIZING` does is therefore the same at both SHAs: ON resizes every PLACE in both directions and drops orders on thin edge. Only the value differs.

**DEFECT in the PACKAGE_DRAFT spec (documentation; no code change needed).** The draft command lacked `--dynamic-accum --hybrid C`. Dry-run diff, draft → corrected, both at fcd52313:

```
L5_BTC5M_DYNAMIC_SIZING      ON   -> OFF
L5_BTC5M_DYNAMIC_ACCUM       (absent) -> ON
L5_BTC5M_HYBRID_EXEC         (absent) -> C
L5_BTC5M_HYBRID_TAKER_POLICY (absent) -> LOCK
L5_BTC5M_ACCUMULATION_DOC_SHA256  differs (document content; expected)
```

* The draft would have run the dynamic sizer, which fcvab24 did not. That is a material behavioural difference: the sizer zeroed every order on 2026-12-09 19:00Z.
* The draft also relied on strategy variables being "unchanged from the fcvab24 lane service". That is false now: integ24 (deployment 57a45ba3, 23:08Z) logs `winwin_fcv_arm` mode **ON**, `dyn_size_arm` ON, and open-offset ON.

**Fix:** `PACKAGE_FULL.md` / `PACKAGE_REDUCED.md` add both flags, list the four strategy variables that must be set explicitly (`WINWIN_FCV=ALTERNATE`, `STRADDLE_OPEN_OFFSET_TICKS=1`, `STRADDLE_OPEN_OFFSET_ARM=ALTERNATE`, `DACC_MARKET_DOMINANCE=ON`), require the owner to restore the e98e399a variable set (names and values, compared in the dashboard), and extend the boot check to the STEP arm keys. PACKAGE_DRAFT §3/§5/§6 now carry a pointer to these files.

**Arm-A code path at fcd52313 versus bd3bfbe9.**
* The controller is unchanged.
* The executor adds:
  * the `profit_abc_arm` report key;
  * under ROTATE, `_profit_lock_on` and `_profit_accum_on` return False for arm A, so there is no veto and no accumulation step, whatever `PROFIT_LOCK`/`PROFIT_ACCUM` say.
* The runner adds the two pre-arm gates, which run before the arming ceremony and write no state.
* Tests: `test_arm_a_equals_unset_except_the_arm_key`, `test_flag_off_parity`, and `test_arm_a_is_baseline_even_with_lock_and_accum_flags_on`.

Arm A is therefore the bd3bfbe9 controller, **given the same environment**. With the variable set corrected, the only differences are the safety commits (pre-arm watchdog, headroom gate, Dockerfile snapshot copy) and the default-off profit paths.

## 2. Two-way rotation (FCV slot mod 2, ABC slot mod 3)

* (slot mod 2, slot mod 3) is determined by slot mod 6 (CRT). 24 consecutive slots are 4 full cycles, so **each of the 6 (FCV, ABC) cells gets exactly 4 windows for any T0 alignment**.
* T0 only permutes which cell comes first. For example T0 = 05:50Z is slot 70: FCV A, ABC B.

Table for s0 ≡ 0 (mod 6); for other s0 shift the labels:

| i | 1 | 2 | 3 | 4 | 5 | 6 | 7–12 | 13–18 | 19–24 |
|---|---|---|---|---|---|---|---|---|---|
| FCV | A | B | A | B | A | B | repeat | repeat | repeat |
| ABC | A | B | C | A | B | C | repeat | repeat | repeat |

Time and arm:
* Arms are interleaved with period 3, so each arm's windows are spread evenly over the 2 hours. The mean clock time of the three arms differs by at most 5 minutes; for FCV the gap is 5 minutes.
* There is no systematic time-of-window or alignment correlation beyond that one-slot offset.
* The factors are orthogonal: FCV is **not** a confound for the ABC main effect. It only adds variance, and it is aliased with open-offset, so "FCV" means FCV + open-offset T.

**Analysis.**
* Primary: a two-factor comparison of settled net per window, `net ~ ABC + FCV + block(6-slot)`, reporting the ABC main effect stratified within FCV.
* With 4 windows per cell, the ABC x FCV interaction is reported descriptively only.
* `campaign_report.py` prints the per-cell table.

**Recommendation: keep FCV ALTERNATE for this campaign.**
* Fixing FCV to ON or OFF would change the controller in half the windows relative to fcvab24, the execution baseline the owner accepted. The design is balanced, so the confound is not material.
* If the owner prefers lower variance at the price of departing from fcvab24, the config-only alternative is `L5_BTC5M_WINWIN_FCV=ON` (FCV B every window). That would also be inconsistent with the aliased open-offset unless `..._OPEN_OFFSET_ARM` is left ALTERNATE, so it is not recommended.

## 3. Unreadable windows cannot bypass a gate

* `PL.abc_arm(None or negative or non-int)` returns arm A (`SLUG_UNPARSEABLE`). The arm decision only **adds** a veto (B/C) or an accumulation order (C), and that order goes through `_place` with every existing check. Arm A removes nothing.
* Every gate sits upstream of the arm, or is independent of it:
  * **Campaign approval and nonce, hard expiry:** `L5_CAMPAIGN_APPROVAL_BTC5M` window_starts and nonce, envelope expiry, `L5_BTC5M_HARD_EXPIRY_UTC` and `NOT_AFTER` are checked by `arming_refusal` and `PMODE.enter_armed` per market and time. An unreadable slug is not an approved window start.
  * **Prearm watchdog and headroom gates:** run in `main()` before the arming ceremony, with no market input.
  * **Exposure:** the account cap and shared reservation are in `_place`.
  * **Unmatched and window loss:** the controller caps plus the probe document's per-market `max_window_loss_usd`.
  * **Campaign loss and stop rules:** `campaign_loss_verdict` runs per submission from the durable ledger, independent of the arm.
  * **One market:** `MARKET_ENV` match plus `NOT_A_BTC5M_MARKET`.
* **New tests** in `tests/test_l5_btc5m_profit_abc_unreadable.py` (11 pass). They run ROTATE with the slot forced to None and PROFIT_LOCK/ACCUM ON as loosely as possible, and check that:
  * every arming refusal still sends nothing: not armed, market not configured or mismatched, not 5m, NOT_AFTER passed or missing, L5_LIVE_HALT, shadow-only;
  * a lane without approval sends nothing;
  * the account cap still refuses;
  * the unreadable slot sends exactly what an unset rotation sends.
* The campaign loss halt and stop rule are already covered per submission by the existing executor tests, and nothing in the ABC path reads or bypasses them.

## 4. Loss versus headroom

**Gate rule** (`src/l5_btc5m_runner.py:prearm_headroom_gate`). It refuses unless:
* the snapshot is fresh, hash-valid and sequence-monotone;
* status is exactly RECONCILED;
* `lifetime_headroom_usd > 0`, and `SNAP.evaluate` also requires `new_exposure_usd > 0`.

**It compares against 0, not against the campaign's maximum loss.**

**Campaign maximum loss under the limits:**
* The campaign loss halt holds room = 2.00 − Σ gross window losses (winners offset nothing), and the room also caps the reservation of open exposure, so the design bound is **2.00**.
* The other limits do not bind before it: window loss 0.50 × 24 windows = 12.00; daily 5.00 ≥ 2.00 + 2.00; exposure 2.00 and unmatched 0.40 are capped by the room.
* Conservative planning bound **2.50** = 2.00 + one window loss (0.50). This covers a prior window whose settlement is not yet in the lane ledger when the next window reserves. Use it unless that window is shown to be counted.
* Rewards and rebates are never counted.

**Recommendation** (limits unchanged): the arming request must quote a fresh RECONCILED snapshot with

```
H = headroom.new_exposure_usd  >=  2.00 + 0.50 + E + R   (E = other open exposure, R = other lanes' reservations; reserve already netted in H)
with E = R = 0 :  H >= 2.50
current lifetime headroom = -9.18  ->  shortfall = 2.50 - (-9.18) = 11.68   (11.18 at the 2.00 design bound)
```

* Neither package is executable today.
* The reduced package parameterises L = H − E − R − 0.50 and needs L ≥ 0.15, that is H ≥ 0.65.

## 5. Campaign report tool

`analysis/l5/btc5m/profit_lock/campaign_report.py`.
* **Input:** lane STEP / CLOSE / SETTLE_RECON lines and publisher `L5_LIVE_SETTLED` lines, either as Railway JSON exports or as text. Rewards and rebates are taken only from `L5_REWARD_CREDITED` / `L5_REBATE_CREDITED` rows with `credited: true`; otherwise "unconfirmed".
* **Output:** per arm and per FCV x ABC cell, each item separate:
  * settled P&L, matched and residual (all venue-settled);
  * rewards and rebates;
  * capital peak, mean and capital-time;
  * C activation;
  * C floor gain;
  * accumulation-fill settled P&L;
  * markouts at 5/30/60 s.
* **Labels:** execution validation, not proof of profitability; small sample.
* **Sanitization:** ids are replaced with a sha256 prefix.
* **Tests:** `tests/test_l5_btc5m_profit_abc_campaign_report.py` (4 pass, sanitized fixtures).

## 6. Continuation

`CONTINUATION.md`. Two executable packages: `PACKAGE_FULL.md` (2.00) and `PACKAGE_REDUCED.md` (L = H − E − R − 0.50, window ≤ L, early stop and A/B/C balance analysis).

## 7. Tests run

On this branch, with data/ present:
* new tests: 15 passed;
* `test_no_raw_order_ids`, `profit_abc`, `profit_lock_package`, `prearm_headroom`, `prearm_watchdog`, `profit_lock`, `profit_accum`: 143 passed;
* `scripts/check_no_raw_ids.py`: clean.

No `src/` or `scripts/` change, so the release SHA is unchanged: **fcd52313046a13c622b013c69ce99b22c08851df**.
