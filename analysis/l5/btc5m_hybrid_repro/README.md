# BTC5m maker hybrid: reproduction, audit, untouched-tape comparison (2026-12-09, OFFLINE)

REPLAY / THEORETICAL only. Nothing traded, deployed or armed. Rewards credited: **$0**.
Pre-registration: `PREREGISTRATION.md` (a0991421d, committed before untouched results).
Script: `repro.py`; aggregates: `result.json`. Untouched tape read from
`dev/l5-btc5m-exp40:analysis/l5/btc5m/evidence/recorder_2s_quotes_rest_20261117_20261120.jsonl.gz`.

## Source and parity
"+0.95c vs -20.54c" = `econ.py` @ d718083f1 (#251 comment 7474958305), tape
`B_nov12_true_outcome_q1.0`: 187 settled windows 2026-11-11 21:00Z to 11-12 13:25Z, 1-share clip,
20 parameter seeds. Baseline is **STRADDLE** (post-only at both bids every step), not LIVE_SIM.
Fill model: Bernoulli per attempt from Dec-04 at-touch attempts (UP 199/369, DOWN 159/384),
joint ratio 1.125, **drawn independently of the price path**, plus a flat adverse charge of
2.33c per fill (30 s drift). Fees theta 0.095 cent-rounded (maker 0). Rewards none.
**Re-run is byte-identical** (MAKER_HYBRID +0.00948 [-0.017, +0.038]; STRADDLE -0.20542).

## Audit (Nov-12, original model)
- **Mechanism: trade avoidance of a modelled flat adverse charge.** With the charge set to 0,
  STRADDLE is +0.079/window and the hybrid (which then posts everywhere) +0.098. The charge alone
  accounts for -0.284 of STRADDLE's -0.205. The hybrid gate is fair - bid > 0.0233 with fair
  ~ mid (lag beta 0.043), i.e. it quotes only when half-spread > 2.33c: 1.98 fills vs 12.
  Its +0.215 paired gain = ~10 avoided fills x 2.33c. No spread capture, pair or skew edge.
- Outliers: median window -0.010, 37% of windows positive; drop top 1 = +0.0022,
  **drop top 5 = -0.0143**, top 10 = -0.0268.
- Overlap: Nov-12 is not untouched (it was the primary tape of compare_controllers.py, which
  shaped the arm design). Parameters were fit on Dec-04 only.
- Fees: maker 0, matches venue ($0 BTC5m fees observed). Rewards: none credited, none assumed.
- Fill assumption is the decisive flaw: independent fills cannot express adverse selection
  except via the flat charge. With path-conditional fills (calibrated "print at our price" rule,
  proxied as level-cleared or crossed, since these tapes have no prints), every arm is negative
  on Nov-12: hybrid -0.026 [-0.052, -0.002] touch-proxy, -0.027 strict.

## Untouched tape: 1,091 windows 2026-11-17 00:00Z .. 11-20 20:50Z, 1-share clip, $/window
Settlement = next window's strike vs this strike (verified 185/185 on Nov-12).

| arm | STRICT | TOUCH_PROXY (primary) [CI95] | OPT | matched | residual | fills | worst | p5 | drop top5 | turnover |
|---|---|---|---|---|---|---|---|---|---|---|
| STRADDLE | -0.381 | -0.364 [-0.383, -0.345] | -0.221 | -0.355 | -0.008 | 11.97 | -2.01 | -1.07 | -0.367 | 6.33 |
| LIVE_SIM_APPROX | -0.074 | -0.071 [-0.084, -0.059] | -0.040 | +0.031 | -0.102 | 1.77 | -0.81 | -0.53 | -0.072 | 0.84 |
| MAKER_HYBRID | -0.018 | -0.016 [-0.025, -0.007] | -0.012 | +0.008 | -0.024 | 0.28 | -1.59 | -0.22 | -0.021 | 0.12 |
| TAKER_HYBRID | -0.021 | -0.019 [-0.027, -0.009] | -0.015 | +0.011 | -0.028 | 0.34 | -1.59 | -0.27 | -0.024 | 0.15 |
| UNIFIED | -0.0014 | -0.0007 [-0.0019, +0.0008] | +0.0004 | -0.001 | +0.000 | 0.02 | -0.31 | 0.00 | -0.0012 | 0.011 |

Fees: taker arms -0.001/window; others 0. Incentives: 0. Chronological halves (touch proxy):
hybrid -0.026 / -0.006; UNIFIED -0.0002 / -0.0012. At the 0.05 clip all values scale by ~1/20
(hybrid -0.00079 [-0.0012, -0.0004]). Break-even rewards (touch proxy): hybrid 1.6c per
window at 1 share (~13c per $ notional); LIVE_SIM_APPROX 7.1c per window.
LIVE_SIM_APPROX is a quote-tape approximation of the frozen lane (true LIVE_SIM needs recorder
trades + lane logs; its 35/35 parity is not reproduced here).

## Decision (pre-registered rule): **NO-GO** for every arm
No arm has mean > 0 with lower CI > 0 under STRICT and TOUCH_PROXY. Mechanism of every loss:
opening fills are adversely selected (residual negative); matched pairs cannot pay for it.
UNIFIED is near zero only because it almost never acts (0.02 fills/window): its robust
payoff-vector value (mid +/- 0.05 band, 2.33c haircut) is rarely positive at the touch.
**Smallest correction supported:** none for trading. The only robust conclusion is negative:
do not straddle-join the bid each step; the earlier +0.95c should be cited as an artefact of
path-independent fills. AS-binary reservation quoting is not motivated (it adds presence, and
presence is what loses).

## BTC5m/15m cross-contract
Not verified here (no 15m tape joined; strike/index/end-time alignment unchecked). Treat any
5m/15m position overlap as **correlated risk, not arbitrage**. Verified only: a 5m window's
settlement direction equals sign(next 5m strike - this strike) on 185/185 Nov-12 windows.
