# BTC5m fill / completion model with competing risks (lifelines) — 2026-12-06

**Status.** L5 replication in validation (unchanged). Execution: no change — read-only research; nothing deployed,
armed or ordered; the CLS hook is default-off and research-only (no `src/` change). Accounting: every number is
REPLAY (simulator) or SETTLED (venue-confirmed fills priced at the settled outcome; fees were 0 on every fill), never
realized. Owner direction: issue #251 (2026-12-06T01:29Z). This is a fill/execution model, not a rule search: no
opening-plan or extension-reallocation variant was run.

Code: `scripts/l5_btc5m_eval/lifelines_fill/` (`attempts.py`, `cif.py`, `fillmodel.py`, `accuracy.py`,
`completion.py`, `common.py`, `test_lifelines_fill.py` — 11 fixture tests pass). Evidence:
`reports/evidence/btc5m_lifelines_20261206/`. CLS hook: `scripts/l5_btc5m_eval/opening_plan/cls.py`
(`CLS_FILL_MODEL=<json>` / `set_fill_model()`; unset = byte-identical outputs, checked with `fill_diag.py`).

## 1. Coverage (attempt table)

* **2,682 order attempts in all 155 logged live windows; 1,910 in the 122 current-build windows** (S97 1,644 +
  NAVD24 266). Built from STEP `placed/fills/cancelled` + the per-order venue SESSION_REPORT states where the repo has
  them (72 windows: 12-05 0220–0425z, 1455–1655z, 2200–2355z; 57% of current-build attempts).
* Current build: FILL_FULL 964, CANCEL_POLICY 367, **REJECT 556 (29%)**, EXPIRY_UNFILLED 23,
  **FILL_PARTIAL_* 0** (no partial fill anywhere: venue filled qty == order qty on every filled order; categories kept,
  empty). 18 fills raced a cancel request (counted as fills); 14 late venue fills (SYNTHETIC_VENUE_FINAL rows) are
  attributed by order id with their venue time.
* 83 windows lack per-order venue states: an unfilled, never-cancelled order is REJECT or EXPIRY; the window's venue
  reject count per side fixes the split, the side's latest such orders are the expiries. **Replayed on the 72
  labelled windows with truth hidden: 315/315 correct** (310 rejects, 5 expiries).
* **Reconciliation: filled qty per window == fills tables (fills131 + NAVD fills.pkl, LATE rows included) in all 155
  windows (64.70 = 64.70).**
* Roles (by inventory geometry at placement): OPEN 378, EXTEND 987, COMPLETE 480, TAKER 65.
  **Support: every OPEN and all but 2 EXTEND orders were placed AT the own touch; only COMPLETE orders rest behind it
  (1–4 ticks: 72, 5+: 202).** No estimate here applies to deeper openings (e.g. 2 ticks below touch): there is no data.

## 2. Cumulative incidence (Aalen–Johansen; window-bootstrap 95% CI) — current build

Every attempt ends in an observed cause, so AJ equals the empirical CIF (lifelines AJ vs empirical: max diff 5e-15).
Times: fills at the STEP-interval midpoint (venue time where known), cancels at the cancelling STEP, rejects at venue
time.

| group | n | fill ≤5 s | ≤30 s | final fill [CI] | cancel | reject | expiry |
|---|---|---|---|---|---|---|---|
| OPEN | 378 | .33 | .43 | .434 [.39,.48] | .22 | .35 | .00 |
| EXTEND | 987 | .44 | .47 | .470 [.44,.50] | .16 | .36 | .01 |
| COMPLETE | 480 | .33 | .50 | .567 [.52,.61] | .22 | .15 | .03 |
| TAKER | 65 | .97 | .98 | .985 | 0 | 0 | .02 |
| COMPLETE at touch | 206 | .54 | .58 | .583 | .10 | .31 | 0 |
| COMPLETE 1–4 behind | 72 | .43 | .78 | .847 [.77,.91] | .10 | .03 | 0 |
| COMPLETE 5+ behind | 202 | .07 | .32 | .450 [.38,.52] | .37 | .03 | .06 |
| touch, queue < 100 | 403 | .40 | .44 | .442 | .11 | .44 | .01 |
| ≤ 90 s remaining | 227 | .33 | .37 | .383 [.33,.42] | .19 | .37 | .06 |

* Fills are immediate or never: 86% of fills are reported on the first STEP after placement (venue median ~2.4 s);
  a touch order that has not filled by ~10 s rarely fills. Rejects (post-only, the book moved in the ~0.6 s
  submit-to-arrival latency) are the largest non-fill cause at the touch, worst with a thin touch queue.
* **Why cancel ≠ censoring:** among ARRIVED orders, 1−KM with cancels censored claims OPEN fill 0.93 / EXTEND 0.89 /
  COMPLETE 0.74 by 120 s; the competing-risk CIF is 0.66 / 0.73 / 0.64.

**Cause-specific Cox (arrived maker orders, n 1,289, 900 fills; window-clustered robust SE; concordance 0.67):**
fill HR — EXTEND 1.57 (p 3e-7), COMPLETE 2.23 vs OPEN; 1–4 ticks behind 0.30; 5+ behind 0.10 (p 3e-31);
log(1+touch queue) 0.93 per unit (p 8e-4); spread ≥ 2, time remaining, |imbalance| not significant. Policy cancel
hazard rises with |imbalance| and falls with time remaining (both p < 3e-4) — cancels are policy-dependent, as stated.
**Ties:** coefficients under STEP-report times (Efron), interval midpoint, seeded jitter and the venue-exact subset
(745 orders) agree in sign and significance; magnitudes move ±30% (e.g. 5+ behind −2.73 / −2.30 / −2.16 / −2.46).

## 3. Conditional fill model (drop-in) and accuracy vs the simulator — out of time

`fillmodel_train.json`: post-only reject p by (role group, touch/behind, thin queue) + per-STEP fill hazard of a
live order by (book state at our price, first STEP after placement, role), Beta-shrunk (m = 10), **fitted on the 74
train windows (< 2026-12-05 12:00Z) only**; test = 48 windows (12-05 1500z campaign + NAVD24). Note: the CLS rule
sets LOW/CAL/HIGH/PESS were calibrated on all 122 windows (test included) — that favours them.

**Attempt level, P(fill reported on the first STEP) — no later policy action can censor it:**

| test (623 attempts, obs .390) | pred | Brier | log-loss | ECE |
|---|---|---|---|---|
| **fill model** | .450 | **.217** | **.622** | **.064** |
| CLS LOW | .299 | .224 | .713 | .092 |
| CLS CAL | .479 | .283 | 2.41 | .194 |
| CLS HIGH | .510 | .286 | 2.41 | .212 |
| CLS PESSIMISTIC | .273 | .233 | .756 | .118 |

**Simulator (controller in the loop, 10 seeds) — `accuracy_out.txt`:**

| | attempts/window | fills/attempt | fills/window | x actual | first-STEP fill share |
|---|---|---|---|---|---|
| ACTUAL train / test | 17.0 / 13.5 | .514 / .487 | 8.76 / 6.58 | | .86 / .84 |
| LOW train / test | 11.1 / 13.5 | .491 / .475 | 5.42 / 6.39 | .62 / .97 | .64 |
| CAL | 10.0 / 12.2 | .661 / .675 | 6.63 / 8.24 | .76 / 1.25 | .66 |
| HIGH | 10.6 / 12.8 | .696 / .710 | 7.39 / 9.08 | .84 / 1.38 | .68 |
| PESSIMISTIC | 10.8 / 13.2 | .457 / .437 | 4.94 / 5.79 | .56 / .88 | .63 |
| **FILL MODEL** | 11.3 / 13.3 | **.521 / .526** | 5.91 / **7.00** | .68 / **1.06** | **.85** |

* **The 5.8 vs 7.9 under-fill is mostly a placement gap, not a fill-probability gap.** In the 1505z (12-04) and
  0230z (12-05) train campaigns the CLS submits 10.9–11.9 orders/window where the lane sent 15.8–18.4; where
  placement matches (test: 13.3 vs 13.5) the fill model is within +6% of actual fills/window and +8% per attempt.
* **CAL/HIGH reach ~7.9 by over-filling each order by 35–45%** (in position, a cleared level always fills), i.e. they
  are right in total for the wrong reason, and over-fill out of time (×1.25/×1.38). Per-window fill counts are poorly
  predicted by every model (test r 0.05–0.18): the residual is path- and policy-driven.
* Fill timing: only the fill model reproduces "fill immediately or not at all" (.85 vs .86 actual; CLS .63–.68).
* Fill-conditioned completion (test, EXT states completed): actual .819; fill model .879, LOW .851, CAL .911,
  HIGH .923, PESS .813. First-leg completion Brier per window: fill model .020 (CAL .020, LOW .024).

## 4. Sequence completion: P(pair the held inventory before expiry)

State = every inventory-growing fill (505: FIRST 121, EXT 384). Target: the light side reaches the heavy qty held
right after that fill by the end of the window (completed: FIRST .94, EXT .82). Cox on time since state, censored
at the window end (fixed horizon), window-clustered SE, train only (`completion_model_train.json`). Key driver: the
**completion distance** = ticks the light-side maker must rest below its own bid to keep pair cost ≤ 0.96
(HR 0.917/tick, p 1e-10); EXT vs FIRST HR 0.50 (p 2e-4); imbalance qty (p 5e-6); time in window n.s.
EXT completion by distance: 0 ticks .96 (n 174), 1–4 .86 (59), 5+ .64 (151).

| test states (out of time) | n | obs | pred | Brier | log-loss | AUC |
|---|---|---|---|---|---|---|
| hazard model, EXT | 116 | .819 | .801 | **.089** | **.302** | **.873** |
| base rate by kind, EXT | 116 | .819 | .817 | .148 | .473 | .50 |
| base by kind × distance, EXT | 116 | .819 | .805 | .127 | .390 | .771 |
| hazard model, FIRST | 48 | .979 | .948 | .023 | .092 | .957 |

Test EXT calibration: pred .32 / .69 / .85 / .97 vs obs .36 / .85 / .87 / .95 (n 22 / 13 / 15 / 66).

## 5. Economic attribution — where the −2.83c/$ extension loss sits (out of time, settlement-only)

FIFO lot lens of `net_per_dollar/sequence_lens.py` (reproduced: EXT_TRAJ −2.83c/$ on 121 windows). Each extension
lot gets the train-fitted P(complete) of its state; **test lots bucketed at TRAIN terciles**; nothing tuned.
Priced at the **placing STEP** (decision time: placement book, the order assumed filled at its limit):

| test EXT lots | lots | capital | settled per $ [window-boot CI] | matched part | residual part | paired |
|---|---|---|---|---|---|---|
| LOW P (< .853, mean .50) | 28 | 0.948 | **−14.6c [−29.7, −3.9]** | +0.6c | −15.1c | 35% |
| MID | 35 | 1.165 | −7.3c [−16.4, −0.6] | −0.6c | −6.7c | 84% |
| HIGH P (≥ .968, mean .98) | 44 | 1.099 | **+2.8c [+0.6, +5.0]** | +3.2c | −0.4c | 99% |
| all test EXT | 111 | 3.252 | −5.9c [−10.7, −1.7] | +1.2c | −7.1c | 64% |

At the fill-time state: LOW −13.9c [−23.9, −5.9] (94% of the test EXT loss), HIGH +3.3c [+1.0, +5.5]. Train (in
sample, same cut points): LOW −8.0c, HIGH +2.1c. **The extension loss is concentrated in extensions whose pair is
unlikely to be completed: it is residual directional loss on the unpaired part (adverse selection — the heavy side
gets cheaper because it is losing), not matched-pair economics.** Extensions with high completion probability are
positive per $ out of time. Small samples (24–35 test windows per cell): a finding to pre-register, not a rule.

## 6. Verdict

* **Good enough to feed the decision engine as a research input**, in this order: (1) the completion model (P(pair
  by expiry | state)) — calibrated out of time, AUC .87, and it separates profitable from losing extensions out of
  time; (2) the per-attempt fill model — best-calibrated fill input available, fixes fill timing and per-order fill
  rate (CAL/HIGH do not).
* **Not good enough** for absolute window-level P&L simulation: the CLS placement gap (30–35% fewer orders in two
  train campaigns) is a controller-replay parity problem the fill model cannot fix; per-window fill counts are
  unpredictable for every model; test first-STEP fill drifted 4 pp. Fix CLS placement parity before any CLS
  counterfactual is trusted on totals.
* Next step (not done here): pre-register a completion-probability input for extensions on NEW windows (shadow
  first), with these train-fitted parameters frozen; do not tune a cut point on these 122 windows.

## 7. Limits

No partial fills observed (the partial categories are empty, not modelled). Queue ahead is only known at the touch;
exact fill/arrival times only in the 72 labelled windows. Fill model over-predicts test first-STEP fills by 6 pp
(observed .427 train → .390 test: drift); later-STEP hazard test obs .066 vs pred .054.
Opening/extension orders were only ever placed at the touch: **no extrapolation to deeper openings**; COMPLETE depth
covers 0–63 ticks. 83 windows' reject/expiry labels are inferred (rule exact on the 72 labelled windows). Fill times
outside labelled windows are interval-censored on the STEP grid (tie sensitivity above). NAVD24 G-arm windows ran a
guard the CLS LIVE params do not include. All economics SETTLED, not realized.

Reproduce (from `scripts/l5_btc5m_eval/lifelines_fill/`, `pip install lifelines`; controller = release 8f2cbe6f6):
`python3 -I attempts.py; python3 -I cif.py --json ...; python3 -I fillmodel.py; python3 -I accuracy.py <8f2cbe6f6
checkout> --seeds 10 --json ...; python3 -I completion.py --json ...; python3 -m pytest -q test_lifelines_fill.py`.
