# BTC5m last-fill guard: release package for a bounded A/B (2026-12-05)

**Status:** prepared, **not deployed, not armed**, no campaign requested.
- **Candidate:** `abbac799c` on local branch `l5-btc5m-no-avg-down`. It is a fast-forward of the deployed `3e261e46e` (`release/l5-btc5m-recovery-rc5`).
- **Patch:** `reports/evidence/residual_paths_20261205/no_avg_down_release_abbac799c.patch` (3 commits).
- **Frozen criteria:** `reports/l5_btc5m_no_avg_down_preregistration_20261205.md`, hashed in `L5_STATUS.md`.

Lock-and-grow and recovery are unchanged and stay on as configured in R2. With the guard variables unset, every decision is identical to `3e261e46e`. The regression gate (below) is what checks this.

## 1. Verification asked for, and what was found

| Check | Result |
|---|---|
| **Outstanding orders cannot extend together** | Property test, 3,000 random cases (resting, new, pending-cancel and recovery orders, tolerance 0–0.02). Everything kept below a threshold never exceeds the deficit left after every other order that can fill on that side. A defect was found in this review and fixed (next row). |
| **Pending cancellations** | **Defect fixed.** The first version left an order cancelled by *this step's* plan out of the budget, so its replacement could be placed while the old order could still fill. The two together could have extended. Now:<br>• every order whose cancel is in flight (this step's plan, `pend`, or resting `cancel_pending`) consumes the budget at any price, and is never cancelled twice;<br>• outside unified sizing, `cancel_pending` orders arrive in `rest`, and they are handled there too.<br>Cost: a below-anchor completion that is requoted waits one step for its cancel to be confirmed. |
| **Partial fills** | The executor books each partial fill at its own price (the venue's average-price difference) and updates the anchor. The controller sees the remaining quantity only. Test: partial fill, then restart, then fill the rest; anchor and quantity correct at every stage. |
| **Restarts and anchor durability** | The anchor (`last_px`) is written on the ledger's inventory leg at every booked fill while the guard is configured. It is persisted with the ledger and identical after restart; the ledger validator ignores the extra key. |
| **Anchor reconstruction** | **Added.** When a held side has no recorded anchor (fills booked before the guard was set, or an older ledger), it is rebuilt as the **highest** average fill price among our filled orders on that side. That is never looser than the true last fill. If a held side still has no anchor, the controller treats it as **completion-only** (fail closed), never as unguarded. |
| **Same-pass fills** | If two fills on one side are booked in the same poll (about 1–2 s), the anchor is the one booked last. That follows the ledger's order iteration, not venue time. This is rare, the difference is at most the gap between the two prices, and it is documented as a known approximation. |
| **Recovery** | **Changed to an explicit exemption.** `STRADDLE_RECOVERY` orders are never trimmed, withheld or cancelled; what they can buy is counted. Before, a resting recovery order below the anchor could have been cancelled on the next step. End to end, a runaway's recovery order is identical with the guard on (test). In replay, exempting recovery changes nothing, because no recovery fill extended below the anchor. |
| **Completion** | A completion up to the deficit is kept at any price (test at prices from 0.02 to 0.95). Through `decide()`, a pure completion step is identical. |
| **Lock-and-grow** | Through `decide()` with lock-and-grow on, 300 random states: the guard only ever removes or shrinks orders and never removes a cancel. The test checks that the guard did change orders in some of the 300 states, so the pass is not vacuous. |
| **A/B arm** | `L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM=ALTERNATE`:<br>• arm by slug parity, odd = guard on;<br>• same parity as `lock_grow_arm`;<br>• an unparseable slug falls back to control;<br>• reported on every STEP as `no_avg_down_arm`. |
| **Tests** | 37 guard tests: 22 original, plus 15 verification tests including the arm tests. |
| **Regression** | `pytest tests/ -k btc5m`: 2567/2567 on base `3e261e46e`, **2604/2604** on `abbac799c` (+37 new), 0 failures (`regression_release.txt`). |

## 2. Frozen threshold and criteria

- **tol = 0.00, arms alternate by window, lock-and-grow on in both arms.** The guard is the only difference.
- **Decisive at small N:**
  - fidelity: 0 extending contracts below the anchor in G windows;
  - safety: O1–O6 pass, no lock breach, completions untouched.
- **Primary: settled net per window, G minus C.**
  - The replay effect is +$0.0014/window against a per-window spread of about $0.015–0.017 (`ab_power.txt`).
  - So 80% power needs about **1,100–1,500 windows per arm**. A 24-window campaign can only test fidelity and safety, and can stop for harm. It cannot show the P&L gain.
  - Interim looks every 100 windows per arm require p < 0.005. The harm stop is cumulative G − C < −$0.30.
- **Secondary: out-of-sample replay on control windows against the price-matched control.** This needs about 250 C windows with fills.
- The evaluation script is frozen: `scripts/l5_btc5m_eval/residual_paths/navd_ab_eval.py`. A dry run on the 2026-12-05 A/B windows reproduces that campaign's per-arm sums (−$0.0684 / −$0.0421). Its fidelity detector flags the below-anchor buys an unguarded arm makes.

## 3. $0.140 against about $0.24

| Step | Window set | Comparison | Value |
|---|---|---|---|
| Pooled figure | all 130 | guard alone vs actual | **+$0.237** |
| Remove the older build | current 97 | guard alone vs actual | +$0.189 (EARLY contributed +$0.048) |
| Add lock-and-grow | current 97 | guard + lock-and-grow vs actual | +$0.194 |
| Subtract lock-and-grow alone | current 97 | lock-and-grow vs actual | +$0.054 |
| **Increment the A/B tests** | current 97 | guard + lock-and-grow vs lock-and-grow | **+$0.140** |

**Why the increment is smaller than the guard alone.** The guard and lock-and-grow remove some of the same fills: $0.189 + $0.054 − $0.194 = **$0.049** of overlap. Once lock-and-grow is on in both arms, that overlap cannot be credited to the guard again.

**The other "about $0.24".** The +$0.245 bootstrap figure is a different quantity: guard minus its *equal-volume random control*, whose mean is negative. It is not guard minus actual.

**What the A/B expects.** About +$0.14 per 97 windows, or **+$0.0014 per window**, above control.
- **Selection.** Of that, about $0.08 is selection beyond removing equally priced contracts at random: the price-matched control earns +$0.060.
- **Where the $0.140 comes from** (current build, FIFO):
  - matched-pair profit falls by $0.108 (0.470 → 0.363);
  - residual loss falls by $0.248 (−0.575 → −0.327).

## 4. Keeping more matched profit without weakening residual protection

Matched profit lost under the rule (current build, over lock-and-grow): **−$0.108**. Candidates were evaluated in replay only. None is in the A/B.

| Variant | Current-build increment | Price-matched control (rule vs control, AB split) | Matched | Residual | Verdict |
|---|---|---|---|---|---|
| **Frozen guard** | **+$0.140** | +$0.140 vs +$0.062; beats 100% (AB 100%) | 0.363 | **−0.327** | candidate |
| Exempt windows already locked | +$0.140 | identical | identical | identical | no-op: lock-and-grow already stops below-anchor extension once locked |
| Anchor expires 15 s after our last fill | +$0.001 | beats 100%, but tiny | 0.423 | −0.526 | rejected: gives the residual back |
| Anchor expires 30 s | +$0.145 | +$0.145 vs +$0.088; **AB 1%** | 0.443 | −0.403 | rejected: +$0.08 matched for −$0.076 residual, and weaker selection |
| Anchor expires 60 s | +$0.111 | beats 100% (AB 92%) | 0.392 | −0.385 | rejected: lower on the current build |

**Conclusions:**
- The effect is not monotone in the expiry (15 s worse, 30 s better, 60 s worse). That is noise, not a dose-response, and choosing 30 s after seeing it would be fitting.
- **No variant keeps matched profit without giving back residual protection.** The lost matched profit sits in pairs that only exist because of the cheap extension: about 40% of those contracts are never completed and settle near 0.
- **The remaining lever is outside this rule.** The guard frees about 22% of capital on the current build ($15.72 → $12.24). Whether the controller spends that room on at-or-above-anchor accumulation and on completion is exactly what the live G arm measures, and the replay cannot.
  - The pre-registration reports room freed and room re-spent, by arm.
  - Any retention change waits for that evidence and gets its own pre-registration.

## 5. Release steps (for when authorization is given; none taken)

1. Fast-forward `release/l5-btc5m-recovery-rc5` from `3e261e46e` to `abbac799c`. Pushing does not auto-deploy that lane; it has deployed through a branch re-attach before.
2. Deploy disarmed. Verify:
   - envelope expired;
   - 0 open orders;
   - with the guard variables unset, the STEP output has no `no_avg_down*` keys.
3. At arming, build the A/B set with the existing set builder:
   - R2 set with `..._LOCK_PRESERVE=YES`;
   - `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL=0`;
   - `L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM=ALTERNATE`;
   - the same budgets.
4. Close: the A/B set is removed by the close set. Run `navd_ab_eval.py` on the cash-confirmed windows.
5. **Rollback:** unset both guard variables (identical to `3e261e46e` behaviour). Deployment rollback target: the current `3dee78d2`.
