# C8 acquisition-quality correction (MODELED; offline; flags default OFF)

These files are on branch dev/l5-btc5m-c8-acq-quality, built from 705cf8c3. The scripts are `c8_study.py diag` and `c8_study.py eval '<rule>'`. Outputs are in `c8_diag_tune.txt` and `c8_holdout.txt`.

**Data.** No recorder windows after Nov 20 exist locally. `evidence/live_windows_20261121.json` has only 2 live windows, which is not enough to evaluate on. I therefore used a strict chronological holdout:
- Diagnosis and the rule freeze use Nov 17–18 only.
- Nov 19–20 and Nov 20 alone are the holdout. Nov 19–20 had already appeared as C7 test results. Nothing in C8 was tuned on it.

**Diagnosis (TUNE, 1,339 filled unconditional adds, add P&L −10.71).** I tested these features, each observable one row before the fill:
- 10 s velocity of the add side;
- drift since the first fill;
- distance from mid;
- time in window;
- existing same-side exposure;
- the complement's distance to filling;
- spread.

Book imbalance is unavailable because the recorder rows are top-of-book without sizes. **No quartile of any feature has positive add P&L.** The per-add mean is −0.004 to −0.011 in every bucket. The best buckets are falling drift (Q1) and large excess (Q4). Those adds lose least because they are small or cheap, not because they are profitable.

**Rules (src/l5_btc5m_c7.py, prepair only, default OFF):**
- **(a)/(b) `pre_stable_vel`:** no pre-pair add on a side whose signed mid move over the engine's fast-move lookback is below −v. A resting add on that side is withdrawn.
  - On the 2 s tape, (a) "cancel during an adverse move" and (b) "wait for stabilisation" are the same rule, and their results are identical.
- **(c) `pre_taper_k`:** clip / (1 + k × same-side excess over the 0.5 seed lot).

The frozen rule is the one with the best worst case on TUNE across both fill models: `pre_stable_vel` 0, `pre_taper_k` 3.

**How this differs from 1d8dd181.** That study cancelled arm D's resting seed/complement, which are the completing orders. Its signal could not tell adverse fills from completing ones, and live k-cancel was negative. C8 acts only on discretionary same-side accumulation adds, and never on D's seed or complement. So no completing fill can be lost: the trades lost are discretionary adds only.

Other rejected rules are not repeated:
- opening filters;
- C6 rest_scoring, which is unchanged;
- DEF_touch, which is not used.

**Holdout economics: net $ difference against arm D on identical windows and limits.**

| split / fill model | C7 uncond vs D | C8 vs D | C8 adds filled (C7U) | C8 add P&L in paired windows | C8 add P&L in one-sided windows |
|---|---|---|---|---|---|
| Nov 19–20 central | −6.53 | −4.02 | 1110 (1205) | +6.90 | −10.91 |
| Nov 19–20 pessimistic | −7.47 | −4.06 | 857 (1034) | +5.81 | −9.87 |
| Nov 20 central | −1.03 | −0.48 | 546 (544) | +4.08 | −4.56 |
| Nov 20 pessimistic | −1.75 | −0.91 | 432 (495) | +3.59 | −4.50 |

Decomposition of C8 against C7 uncond, Nov 19–20 central:
- profitable extra inventory kept: +6.90 of +11.48 (60%);
- residual loss avoided: +7.09 (−10.91 against −18.00);
- trades lost: 95 adds;
- net: +2.51 better than C7, still −4.02 against D.

**Verdict.** C8 roughly halves C7's loss but stays negative against D on both holdouts and under both fill models. With the honest calibrated C7 defaults, pre-pair adds remain off, which equals D. The flags are shipped default OFF for research only. **Not recommended for live use.**
