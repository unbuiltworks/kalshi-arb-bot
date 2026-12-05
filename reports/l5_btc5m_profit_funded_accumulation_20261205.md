# BTC5m profit-funded accumulation: REPLAY study (5 Dec 2026). Not for R2.

**Question.** Once the position holds a guarantee w > 0, a new leg could lower the worst outcome only to a protected floor P = max(M, w − s), where s is surplus the leg itself justifies. This would replace the live fixed $0.02 dip. Can such a rule grow the position without giving back earned guaranteed profit, and does it beat strict lock-preserve (R2)?

**Everything here is REPLAY.**
- Data: 107 live windows, with venue-confirmed fills replayed subset-only: dropped or truncated in 0.01 steps, never invented.
- Placebo: the same contracts dropped at random, 200 seeds.
- Splits: EARLY 33, OOS 60, FRESH 14.

Script: `scripts/l5_btc5m_eval/profitfunded.py` (`freeze`, `eval`, `locksize`). Outputs: `reports/evidence/profitfunded_20261205/`.

**What replay cannot show.** It cannot show fills that would only happen under the new rule, such as a smaller leg sized to fit a surplus and posted where the live leg was not. Truncation approximates smaller legs only at prices and times where a live fill actually happened. This is a real limitation, and it favors the live and permissive rules no more than the strict one.

## Bottom line

1. **There is almost no surplus to fund accumulation at current scale.**
   - **Lock size:**
     - The guarantee at first lock has a median of **$0.0028** (p90 $0.0062).
     - The peak has a median of **$0.0070** (p90 $0.021).
   - **Cost of one leg:** a single lock-lowering fill costs a median of **$0.0171** of guarantee (p25 $0.015).
   - **Locks big enough to fund a leg:** only **7 of 88** locked windows ever peaked above M + one typical leg. A lock is typically smaller than one leg, so there is nothing to spend that would not break it.
2. **Economically justified surplus per leg is close to zero.**
   - On EARLY only, trajectory-add lock-lowering fills were bought **0.82¢/contract** below the pre-fill mid.
   - The mid then drifted **0.67¢** against them within 30 s (the adverse-selection haircut).
   - So the net expected value is **+0.15¢/contract**, about $0.0001 for a 0.05-contract leg. An EV-funded allowance is therefore effectively zero.
3. **No definition of s beats strict lock-preserve in any split.** The frozen rules are either identical to STRICT or slightly worse. The post-hoc M = 0 variants, which spend the lock down to zero, are worse than STRICT in every split.

| Policy (REPLAY) | Settled Δ vs live | Δ vs STRICT (R2) | Losing windows | End guarantee | Give-back | Capital | Extra contracts vs STRICT |
|---|---|---|---|---|---|---|---|
| LIVE (dip $0.02) | 0 | −0.0650 | 59 | 0.459 | 0.414 | 22.00 | +27.46 |
| **STRICT, M=0 (R2)** | **+0.0650** | **0** | **15** | 0.269 | **0.000** | **10.30** | 0 |
| Lock-and-grow M=0.01 (reference) | +0.0179 | −0.0471 | 52 | 0.530 | 0.176 | 19.84 | +22.07 |
| (iii) spend to M: s = w − M, M=0.01 | +0.0624 | −0.0026 | 15 | 0.266 | 0.003 | 10.30 | +0.26 |
| (i) EV-funded, M=0.01 | +0.0650 | 0.0000 | 15 | 0.269 | 0.000 | 10.30 | 0.00 |
| (i) EV-funded, M=0 | +0.0590 | −0.0060 | 15 | 0.263 | 0.006 | 10.30 | +0.02 |
| (ii) ρ·w, ρ=0.25 or 0.5, M=0.01 | +0.0624 | −0.0026 | 15 | 0.266 | 0.003 | 10.30 | +0.26 |
| *post hoc* spend to 0 (M=0) | +0.0217 | −0.0433 | 15 | 0.215 | 0.112 | 11.75 | +4.33 |
| *post hoc* ρ=0.5, M=0 | +0.0273 | −0.0377 | 15 | 0.231 | 0.050 | 10.75 | +1.88 |

**Per split, Δ vs STRICT (EARLY / OOS / FRESH):**
- spend to 0: −0.008 / −0.016 / −0.019;
- ρ=0.5, M=0: −0.009 / −0.017 / −0.012;
- lock-and-grow: +0.015 / −0.059 / −0.003.

Every rule's settled Δ vs live sits at or below its placebo median (percentile ≤ 0.52) on OOS and FRESH. Full rows are in `eval.txt`.

**Freeze.** The haircut (h = 0.0067/contract, EARLY only), M = 0.01, ρ ∈ {0.25, 0.5} and the policy list were written to `frozen.json` before any policy was evaluated on OOS or FRESH. STRICT and lock-and-grow had been evaluated earlier on all splits; they appear here only as references.

**One correction to the brief.** "s = w − M" does not mean the lock-and-grow rule. With s = w − M the floor is M itself, so everything above M is spendable: that is row (iii). Lock-and-grow protects everything at or above M and allows the live dip below M. Both are shown.

## Interpretation

- **Strict lock-preserve (R2) is the right next live step,** and nothing found here argues for adding accumulation to it.
- **Growth after a lock currently comes only from slack:** buying the lower-payoff side, which raises or holds w. STRICT already allows this.
- **Profit-funded accumulation becomes worth testing only when locks are bigger than a leg.** That happens with larger first locks (a lower combined opening cost), or with locks that grow repeatedly from slack within one window.
- **The binding constraint is lock size, not the floor rule.** The data points to the cost and size of the first lock as the next lever, not to spending it.

## Design (for later; default OFF; not built; not for R2)

**Rule.** A per-order allowance, applied to new and resting orders alike:
- floor_o = max(M, w − x_o · e_o), where e_o = (side mid before the step − (price + fee) − h)⁺.
- At every fill vertex S of resting orders, new orders and pending cancels, require min payoff ≥ max(M, w − Σ_{o∈S} x_o·e_o).
- This only adds a linear term to the existing check, so the vertex enumeration still covers partial fills and the bisection in `trajectory_quantity` still applies (worst(x) + x·e is concave).

**Params fields:**
- `straddle_trajectory_funded_floor_usd` (M; default 0 = OFF);
- `straddle_trajectory_funded_haircut` (h; required when on);
- `straddle_trajectory_funded` (bool; default False).

They take effect only together with `straddle_trajectory_lock_preserve`.

**Fail-closed cases.** A missing mid, an unreadable h, or a non-finite e each mean e = 0, which is exactly strict preserve. More than 8 resting orders means cancel everything (unchanged).

**Tests needed:**
- off is byte-identical;
- e ≤ 0 is identical to strict;
- a property test that no vertex, including partial fills and pending cancels, goes below M;
- `_lock_protect` cancels a resting order once its e turns non-positive because the mid moved;
- no interaction with recovery (w < 0) or completion;
- the env reader accepts only an exact spelling;
- a step-level report of e, s and floor per order.

**Gate before any live use.** All of these must hold:
1. R2 passes, with O6 = 0 and lock retention as specified.
2. R2's lock-size data shows a material share of windows (≥ 25%) with peak guarantee > M + one leg's guarantee cost.
3. A replay including R2 windows beats STRICT in every split and beats its placebo.
4. The rule then runs as an A/B against STRICT on the existing recorder, with identical limits.

Today, condition 2 holds in 7 of 88 windows and condition 3 fails.
