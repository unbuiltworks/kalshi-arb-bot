# BTC5m: the largest remaining economic blocker after the guard (2026-12-05)

**Status:** research on all existing live windows, plus one default-off controller change (`65ad797a8`, release candidate `084fbd031` after a rename). Nothing is deployed or armed.

**Labels.**
- Replay figures are counterfactual settled outcomes of actual fills, dropped or truncated.
- "Settled" is never "realized" until cash-confirmed.

**Evidence:** `reports/evidence/economic_blocker_20261205/`.

**Scripts** (all in `scripts/l5_btc5m_eval/residual_paths/`):
- `blocker.py`, `blocker_tables.py`: attribution;
- `complete_cf.py`: taker-completion counterfactuals;
- `calib.py`: residual calibration;
- `pair_cost.py`: pair cost and recovery;
- `incr_control.py`: the increment-over-guard control.

## 1. Where the money goes once the guard and lock-and-grow are on

Replay of the frozen guard (tol 0, recovery exempt) composed with lock-and-grow M = $0.01. Current build, 97 windows:

| | Value |
|---|---|
| Settled | **+$0.036** (+$0.0004/window) |
| Matched-pair P&L (FIFO) | **+$0.363** |
| Residual P&L | **−$0.327** |
| Capital deployed | $12.24; settled per $ +0.29% |

**Ranking by dollars** (97 windows unless stated):

| # | Source | $ | What it is |
|---|---|---|---|
| **1** | **Residual of never-completed legs** | **−0.327** | • Opening legs −0.167 (left side won 17% vs 48.5% price paid).<br>• Trajectory adds −0.144 (8% vs 37%).<br>• Same-side repeats −0.012.<br>• **6 one-sided windows alone: −0.148.**<br>• 71 balanced endings +0.258; 26 unbalanced −0.222. |
| **2** | **Pairs locked above $1.00** | **−0.139** (12 windows) | Mostly **recovery**: 0.61 contracts bought at an average pair cost of **1.22** (deficit side at 0.72, won 56%).<br>• Leg value −$0.10 under the guard.<br>• −$0.068 on the actual fills (1.20 contracts, pair 1.23).<br>Recovery is insurance that caps the worst window, paid at 6–16 c/contract. |
| 3 | **Late extensions (t ≥ 180 s)**, a subset of #1 | −0.062 | 0.80 contracts at **−7.7 c/contract**, against positive value in minutes 0–2:<br>• minute 0: +0.060;<br>• minute 1: +0.024;<br>• minute 2: +0.014;<br>• minutes 3–4: **−0.062**.<br>Trajectory adds in minutes 3–4: −0.063. |
| — | Not blockers | | • `BOOK_UNUSABLE`, 19% of armed steps: the decided-market tail in minutes 3–4, with one side of the book empty.<br>• `HEAVY_SIDE_BELOW_COST`, 43% of armed steps: the normal waiting-to-complete state.<br>• Caps bind on about 3% of sized fills. |

## 2. The residual cannot be recovered after it forms

Each of these was tested causally, using only what was known at each step:

| Idea | Result |
|---|---|
| **Sell the residual** once we are left holding it | **No edge.** At fixed times, our heavy side wins **at least** as often as its mid says, e.g. at 180 s: mid 0.309, won 0.438, z +2.0. The market overall is calibrated (z within ±0.6). Selling at the bid would give value away. A naive "12% win at the first step after the last fill" is look-ahead: it conditions on no later fill. |
| **Cross to complete** whenever pair ≤ X (taker, fee 0.095·p(1−p), displayed depth) | **Worse at every X:** −$0.012 (X = 0.90) to −$0.229 (X = 1.00) on the current build. An early cross displaces the cheaper maker completion that would have come. Crossing only after 240 s gives +$0.015, but it changes only 4 windows, so it is noise. |
| **Was completion available and missed?** | Only **1 of 26** unbalanced endings ever had a ≤ 0.96 taker completion after its last fill; 4 at ≤ 1.04. |

**Conclusion.** The residual's loss is fixed at the moment of the extending buy: adverse selection at the fill, then the move. The only levers are **which** extensions are bought and **when**.

- The guard removes the "below our last fill" ones.
- What is left is dominated by legs bought **too late to be completed**.

## 3. The change: late-extension cutoff (default off, `65ad797a8`; release `084fbd031`)

**`L5_BTC5M_STRADDLE_LATE_EXTEND_CUTOFF_S=C`.** From t ≥ C, every buy is completion-only on both sides. It is the guard's own machinery with both anchors at 1:
- cancels in flight are counted;
- recovery is never touched;
- completions up to the deficit are kept at any price;
- flat late means no new first leg.

Unset, decisions are byte-identical. A bad value is read as 0, the strictest.

**The grid was fixed in advance** (150/180/210/240 s). Increment over the guard, both arms with lock-and-grow, against a **price-bucket-matched random control**: the same extra contracts per 10 c bucket, removed at random from what the guard keeps.

| C | Current build (97) | All windows (130) | Matched / residual (current) | Capital freed (current) |
|---|---|---|---|---|
| 150 s | +$0.052 vs control +0.047, beats 74% | +$0.064 vs +0.031, beats 100% | −0.047 / +0.100 | $0.84 |
| **180 s** | **+$0.058 vs +0.032, beats 100%** | **+$0.075 vs +0.038, beats 100%** | **−0.034 / +0.092** | $0.49 |
| 210 s | +$0.034 vs +0.007, beats 100% | +$0.033 vs +0.001, beats 100% | −0.006 / +0.040 | $0.23 |
| 240 s | +$0.018 vs +0.003, beats 100% | +$0.016 vs +0.001, beats 100% | −0.005 / +0.022 | $0.13 |

**By split, C = 180:**
- EARLY beats 100% of controls;
- OOS 96%;
- AB 100%;
- **FRESH 0%**: 14 windows, −$0.006.

**Against lock-and-grow alone:** the composite guard + cutoff 180 adds **+$0.198 on the current build**, versus +$0.140 for the guard alone. Against price-matched controls it beats 99% in EARLY and 100% in every other split.

**Honest size of it.** About **+$0.0006/window** on top of the guard, so guard + cutoff ≈ +$0.001/window settled in replay. It removes the worst remaining contracts; it does not create profit.

- C = 180 is the grid's best point. C = 210 also passes everywhere, with a smaller effect.
- Choosing 180 after seeing the grid is mild fitting, so the live check is **fidelity only** (0 extending contracts after C), and P&L is tracked on pooled data.

**Tests: 15.**
- Off identical.
- Identical before the cutoff.
- After the cutoff: only removes, and never extends collectively (400 random states, with and without the guard; the test confirms some states change).
- Completion and recovery untouched.
- Flat late places nothing.
- Env parsing.
- STEP report.

Writing them found **a defect in the guard itself**, fixed in `dc7173e1b`: a leg the guard cancelled stopped counting while its cancel was in flight. See `reports/l5_btc5m_guard_2h_validation_20261205.md` §4.

## 4. What would be material, and what that needs

Under guard + cutoff, the replay gives about **+$0.001 per window on about $0.12 of capital**. The per-window profit ceiling at this size is the matched margin: about 3 c per pair × 0.12–0.18 pairs ≈ $0.004–0.006.

**Subtractive rules are now close to exhausted:**
- residual −$0.0034/window;
- recovery premium about −$0.001/window;
- late extensions −$0.0006/window.

Materially better economics therefore need more profitable pairs per unit of risk. In order:

1. **Bank the per-window edge.** Run guard + cutoff, with execution verified.
2. **Frequency.** Run more windows under the same per-window limits, once the pooled, cash-confirmed settled per window is ≥ 0. At +$0.001/window × 288 windows/day this is about **$0.29/day**.
   - The $480/day target needs about 1,600× that.
   - Only size closes that gap, and spring discipline puts size after frequency.
   - Size means the at/above-anchor clip and the lock-and-grow dip allowance. The 2-hour validation's redirection result (V2) says whether freed room is re-spent without a sizing change.
3. **Recovery premium (#2).** Under the guard it fires on half the contracts (0.61 vs 1.20), because the guard prevents some runaways.
   - The owner asked to preserve recovery, so it is unchanged.
   - Re-pricing that insurance is an owner decision. The existing `straddle_recovery_pair_cap_exempt=False` would keep recovery under the 0.96 pair cap, which in practice disables it on losing positions. That is a configuration choice, not new code.
4. **One-sided windows.** 6 windows cost −$0.148, the largest single concentration. These are opening legs whose other side never filled. Early crosses would fix these windows but cost more elsewhere (§2), so no rule is proposed here.

## 5. Proposed sequence (each step a separate authorization)

1. **2-hour guard validation** (`l5_btc5m_guard_2h_validation_20261205.md`). Fidelity, safety, redirection. Guard on in every window, existing limits.
2. **2-hour guard + cutoff run** (`..._LATE_EXTEND_CUTOFF_S=180`) on the same deploy, `084fbd031`. Decisive: 0 extending contracts after 180 s, and safety.
3. **Pool every live window** into the existing table and re-run §1–§3. Do not restart the evidence base.
4. **Frequency proposal**, if pooled cash-confirmed settled per window is ≥ 0. A sizing proposal only if V2 shows that room, not demand, limits profitable accumulation.
