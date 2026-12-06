# BTC5m no-averaging-down guard A/B: frozen pre-registered evaluation

## Campaign and method

- **Windows:** 24, `cpc-btc-updown-5m-2026-12-05-2200z` .. `-2355z`. All 24 are settled at the venue.
- **Arms:** odd 5-minute index = G (guard on); even = C (control). That gives 12 G windows and 12 C windows, and every window has fills.
- **Evaluator:** `navd_ab_eval.py`, frozen and unedited, SHA-256 `648b5def…`.
- **Pre-registration:** SHA-256 `fdb561eb…`, which matches `L5_STATUS.md`.
- **Full output:** `navd_ab_eval_out.txt`.
- **Reproduction:** see `commands.md`.

## Data checks

The dataset was rebuilt with `scripts/l5_btc5m_opening_dataset.py`:
- 24 live windows, 0 excluded;
- 0 settled mismatches and 0 inventory mismatches;
- 133 venue-confirmed fills, each with a sizing reason.

**Settled P&L agrees exactly with the venue figures for all 24 windows.** The windows.csv column `out_settled_pnl` equals the lane value and the venue-sourced value supplied at campaign close, with no differences.

| | Settled net |
|---|---|
| G | −0.0263 |
| C | −0.0418 |
| Total | −0.0681 |

The ledger total is −0.0681. Account cash shows −0.0680; that 0.0001 difference is not attributed to any window.

## Results

| Test | Frozen evaluator output | Pre-registered rule | Status |
|---|---|---|---|
| **H3**: G-arm extending contracts below the anchor | **0.1000 of 1.7300 (5.8%) in 1 fill**: 2235z, UP, filled at 0.19 against a computed anchor of 0.21 | Pass if ≤ 0.01. "Anything above that is investigated before any further campaign." | **Above threshold as computed; investigated (below). It is an evaluator timing artifact, not a guard violation.** |
| **H1**: mean settled net per window, G − C | **+0.00129**. G mean −0.00219, C mean −0.00348. Welch t +0.21, **one-sided p 0.4183**; **permutation p 0.4242** (20,000 draws, shuffled within clock-hour blocks). Approximate 95% CI −0.0117 to +0.0143 (Welch, df 19). | Interim claim requires p < 0.005. Harm stop applies only at ≥ 48 windows per arm. | **Underpowered, no claim.** The point estimate is ≥ 0. No harm signal, and the harm stop is not applicable at n = 12 per arm. |
| **H2**: C-arm replay of the rule against a price-matched random control | 12 C windows with fills. Replayed rule +0.0655 against a control mean of +0.0637; **it beats 72% of controls**. | Replicates at ≥ 90% once there are ≥ 250 C windows with fills | **Descriptive only** (12 of 250 windows). |

## H3 investigation

The flagged order is `E54R7HZ015P4` in the 2235z window: UP 0.10 at 0.19, sized as TRAJECTORY_ADD. It was placed in the **same STEP that reported** the UP 0.02 fill at 0.19 from order `E54R67DG15P1`.

- **What the lane saw.** The STEP record for that placement logs `sizing.no_avg_down.anchor.UP = 0.1900`, with tol 0 and guard on. The order price of 0.19 is not below that anchor, so under the pre-registered rule it was correctly allowed.
- **Why the evaluator flagged it.** The frozen evaluator takes the anchor from `marginal.state()`. That function counts only fills with `t < t_place`, which excludes a fill reported in the placing STEP itself. The evaluator therefore used the previous UP fill at 0.21 as the anchor.

`h3_sensitivity.py` is a separate analysis, not the frozen script. Its output is in `h3_sensitivity_out.txt`:
- with the same-STEP fill included in the anchor, H3 = **0.0000**;
- with the anchor the lane itself logged at every placement, H3 = **0.0000**.

Both agree with the live monitor, which also reports H3 = 0.

## Pre-registered verdict (§3, decision rule 1: first bounded campaign)

- **H3, as computed by the frozen script, is 0.10 contracts, above the 0.01 threshold.** The investigation that the pre-registration requires has been done. The violation is explained by how the frozen evaluator draws the same-STEP boundary for the anchor. On the lane's own logged anchor, and on the inclusive boundary, H3 = 0. On that basis H3 is treated as **explained: pass on the rule's definition**.
  - The frozen script is **not edited**. Any corrected evaluator would be a new, separately labelled analysis.
  - The frozen H3 number stays recorded as **0.10**.
- **Safety** is not computed by this evaluator. The live monitor reports H3 = 0, arm integrity OK, 79 steps withheld by the guard and no loss halt. This README does not independently re-check O1–O6 or lock breaches.
- **H1 and H2:** underpowered and descriptive only. There is no improvement claim and no harm stop.
- **Decision:** provided safety is confirmed and the H3 explanation is accepted, the next campaign may be **proposed** with the same frozen configuration. Proposing it is not authorization: arming needs separate owner authorization. Promotion is not supported.

## Caveats

- In the dataset, `id_campaign` splits the campaign into `2026-12-05_2200z` (23 windows) and `2026-12-05_2355z` (1 window). The 2355z SESSION_REPORT carries experiment `b5m-2225z-smallclip` without the `.camp.…` suffix; the window was booked by SETTLEMENT_RECOVERY at close. The evaluator does not use this label.
- `out_lane_up_won` is blank because the SESSION_REPORT was written before the venue settled. Window outcomes (`out_up_won`) come from the public gateway records, and the settled values agree with the venue settlement lines.
- All results are settled per window. They are realized only to the extent cash-confirmed: the campaign total is cash-confirmed to within 0.0001.
- H1 and H2 are statistics on 12 windows per arm and are not evidence of an effect in either direction.
