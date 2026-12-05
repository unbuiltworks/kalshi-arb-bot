# PRE-REGISTRATION: BTC5m no-averaging-down guard, live A/B (frozen 2026-12-05, before any data)

This document is frozen. Its SHA-256 is recorded in `L5_STATUS.md` (2026-12-05 entry) at the commit that adds it. Any later change is a new, separately labelled analysis. It does **not** authorize a campaign: arming, deployment and every campaign need separate owner authorization.

## 1. What is tested

| Item | Frozen value |
|---|---|
| Code | commit `abbac799c` (local branch `l5-btc5m-no-avg-down`), a fast-forward of the deployed `3e261e46e` (`release/l5-btc5m-recovery-rc5`). Patch: `reports/evidence/residual_paths_20261205/no_avg_down_release_abbac799c.patch` |
| Rule | Below our last fill price on a side (the anchor), an order may only complete that side's deficit: other side's quantity minus this side's, net of every order on that side that can fill and is not judged (cancels in flight, recovery orders, orders at or above the anchor). The guard never adds or enlarges an order, never touches recovery, and treats a held side with no anchor as completion-only. |
| Threshold | **tol = 0.00** (`L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL=0`). tol 0.02 was rejected on the price-matched control and is not tested. |
| Arms | `L5_BTC5M_STRADDLE_NO_AVG_DOWN_ARM=ALTERNATE`. 5-minute window index since 00:00Z from the slug: **odd → G (guard on)**, even → C (control). An unparseable slug is C. |
| Held constant in both arms | The R2 configuration with **lock-and-grow on in every window** (`L5_BTC5M_STRADDLE_TRAJECTORY_LOCK_PRESERVE=YES`, `..._LOCK_MIN_USD=0.01`, `..._TRAJECTORY_DIP_USD=0.02`), the existing recovery settings, completion pair cost 0.96, and the same budgets as the 2026-12-05 A/B (max window loss $0.20, campaign loss halt $0.60). Built with the same set builder as `ab_set_20261205-1500z.json`. The only difference between arms is the guard. |
| Not in this A/B | Any retention variant (lock exemption, anchor expiry), any other strategy change. |

## 2. Hypotheses and analysis (script frozen: `scripts/l5_btc5m_eval/residual_paths/navd_ab_eval.py`)

Inputs:
- the A/B windows' fill table, built with `load.build()` exactly as in the 131-window study;
- `windows.csv` from `scripts/l5_btc5m_opening_dataset.py`.

Every window the lane was armed for counts, including windows with no fills (settled 0). Windows the lane could not trade because of an infrastructure block are reported separately and excluded from H1. The P&L variable is settled net **after cash confirmation** at campaign close.

- **H3, implementation fidelity (decisive at any N).**
  - Measure: in G windows, the extending contracts bought by orders priced below our last same-side fill at placement, recovery excluded.
  - Expected: **0**.
  - Pass: ≤ 0.01 contracts in total per campaign. Anything above that is investigated before any further campaign.
- **Safety (decisive at any N).** All of these must hold:
  - frozen O1–O6 acceptance;
  - 0 lock breaches in either arm;
  - completions unaffected: no G-window completion withheld or trimmed by the guard within the deficit, checked from `sizing.no_avg_down` against the order log;
  - the campaign loss halt not reached.
- **H1, primary economic.**
  - Estimand: the mean settled net per window, G minus C.
  - Tests: Welch one-sided t and a permutation p, with arm labels shuffled within clock-hour blocks (20,000 draws).
  - **Power is the binding limit.** Using the replay's effect (+$0.0014/window) and per-window spread (sd $0.015–0.017), 80% power at one-sided 5% needs about **1,500 windows per arm**; at 10%, about 1,100.
  - A bounded 24-window campaign cannot confirm H1, so H1 is accumulated across campaigns:
    - **Interim looks** at every 100 windows per arm. No claim of improvement unless one-sided p < 0.005.
    - **Final look** at 1,100 windows per arm: one-sided p < 0.05.
    - **Harm stop** at any look with ≥ 48 windows per arm: cumulative G − C < −$0.30, or a one-sided p < 0.05 for G < C. Either stops the A/B and leaves the guard off.
- **H2, out-of-sample replication (secondary).**
  - On C windows only, the frozen replay of the rule, composed with lock-and-grow M = $0.01, is compared against the per-window price-bucket-matched random control (200 seeds).
  - Replicates if it beats ≥ 90% of controls once ≥ 250 C windows with fills are accumulated (≈ 80% power from the replay's paired spread). Before that, report it descriptively.
- **Descriptive, every campaign, by arm:**
  - matched-pair P&L and residual P&L (FIFO);
  - contracts and capital deployed;
  - windows ending win-win;
  - unbalanced endings and how often the heavier side lost;
  - the guard's withheld, trimmed and cancelled counts;
  - room the guard freed and whether it was spent elsewhere.

**Labels.** Replay results are counterfactual. Live arms are settled per window, and realized only once cash-confirmed. Success is never claimed because the G arm trades less: the economic test is H1, and H2's control removes equally priced contracts.

## 3. Decision rules

1. **After a first bounded campaign:**
   - If H3 and safety pass, the next campaign may be *proposed* with the same frozen configuration.
   - H1 and H2 are reported with confidence intervals and labelled underpowered.
2. **Promotion** (the guard on in every window, the A/B ended) requires **either**:
   - H1 passing at the final look; **or**
   - H1 passing at an interim look (p < 0.005); **or**
   - H2 replicating (≥ 250 C windows) **together with** no H1 harm signal and the G-arm point estimate ≥ 0.

   Promotion is a separate owner decision.
3. **Stop and revert to C everywhere:** any harm stop, an H3 failure that is not explained and fixed, or a safety failure.

## 4. Context the A/B must not be confused with

- The replay effect being tested is the **increment over lock-and-grow on the current build**: **+$0.140 over 97 windows**, against +$0.060 for the price-matched control.
- The pooled **+$0.237** (130 windows) is a different quantity:
  - it is the guard alone compared with actual fills;
  - it includes 33 windows from the older build;
  - it overlaps with what lock-and-grow already removes.

  See `reports/l5_btc5m_no_avg_down_release_package_20261205.md` §3.
