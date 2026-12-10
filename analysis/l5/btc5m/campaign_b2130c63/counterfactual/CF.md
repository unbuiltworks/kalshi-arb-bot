# BTC5m chronological counterfactual: guards vs shrinkage vs adverse-cancel (OFFLINE)
Script `cf.py`; outputs `variants.csv`, `per_window.csv`, `calibration.json`, `taker_states.json`, `run.txt` (same dir).

**Data.** 228 real fills / 32 windows: Friday 12-04 (24 windows, venue fills + full step table, reproduces venue +0.0312 exactly) and 12-10 1300–1335z (8 windows, reproduces −0.1973). 125 maker ACQUIRE fills (side ≥ other side before the fill), 111 of them have a model p. 1300z/1325z/1330z outcomes are inferred from the late mid (they were matched in reality). Maker fills are conditional: a refused quote is just dropped. We do not assume a replacement would fill.

**Path dependence.** Bound A drops the refused fills only. Bound B also trims later completions in that window to the imbalance that is left. Trimming is the only dependence we can determine. Later same-side adds are kept, so both are bounds, not a replay. Figures are bound B, with A in brackets.

**Trades-less control.** Each variant was compared with 300 random thinnings of the same number of ACQUIRE fills. The percentile is the share of thinnings the variant beats.

| variant | refused | P&L (A) | Fri / live | acq quality $/ct | mk30 | winners kept (#/$) | adds/ct | P&L/worst | thin mean | pctile |
|---|---|---|---|---|---|---|---|---|---|---|
| baseline | 0 | −0.166 | +.031/−.197 | +0.001 | +.024 | 1/1 | 125/7.60 | −0.49 | – | – |
| guard E .03 | 52 | −0.071 (+.003) | −.031/−.040 | +0.050 | +.025 | .69/.61 | 73/3.62 | −0.35 | −0.112 | 0.68 |
| guard E .05 | 40 | −0.124 (−.015) | −.019/−.104 | +0.038 | +.011 | .74/.71 | 85/4.24 | −0.49 | −0.124 | 0.53 |
| guard E .08 | 25 | −0.060 (−.030) | +.008/−.068 | +0.029 | +.022 | .86/.80 | 100/4.95 | −0.29 | −0.142 | 0.84 |
| shrink w.5 (EV≥0) | 40 | −0.189 (−.319) | +.008/−.197 | −0.023 | +.030 | .55/.75 | 85/6.11 | −0.59 | −0.124 | 0.26 |
| shrink w1 (EV≥0) | 1 | −0.170 | +.031/−.201 | −0.005 | +.020 | .99/.97 | 124 | −0.50 | −0.163 | 0.22 |
| shrink w1, EV≥.01 | 89 | +0.011 (+.052) | +.042/−.032 | +0.103 | +.051 | .32/.48 | 36/2.21 | +0.11 | −0.056 | 0.80 |
| adv-cancel k=3 ticks/30 s | 51 | −0.261 | −.003/−.257 | −0.012 | +.021 | .62/.59 | 74 | −0.70 | −0.112 | 0.05 |
| shrink.5 + adv3 | 82 | −0.262 | −.004/−.257 | −0.048 | +.010 | .26/.40 | 43 | −0.74 | −0.070 | 0.01 |
| guard.05 + adv3 | 65 | −0.096 | −.004/−.092 | +0.020 | +.019 | .52/.51 | 60 | −0.47 | −0.094 | 0.50 |

Residual loss per residual contract is about −0.18 to −0.22 under every bound-B variant (baseline −0.197). No variant makes residual inventory better per contract. They only make less of it.

**Reading.**
- The guard improves the live 8 windows and hurts Friday at E = .03/.05. At E .05 it is no better than volume-matched thinning (53rd percentile). Most of the "improvement" is trading less. Per-fill acquisition quality does rise (+0.04/ct), but it costs about 30 % of winning fills, and repeated accumulation is cut about 40 %.
- Shrinkage with w = .5 is worse than thinning. With w = 1 and an EV ≥ 0 bar it is a no-op, because maker bids sit below mid. With w = 1 and a 0.01 margin it is the best point estimate, but it cuts adds by 71 % and keeps under half the winners' dollars. Thinning by the same amount also gets most of the gain (mean −0.056).
- Adverse-move cancel and its combos are worse than random thinning (pctile 0.01–0.21). The live data has step-granular mids only, so the live lookback is coarse. Friday uses the full step table. Cancel latency is not loggable: there is no cancel-acknowledgement timing for resting adds.
- **Evidence is insufficient to prefer any variant.** 32 windows give 32 binary outcomes, and no variant beats volume-matched thinning above the 84th percentile.

**Calibration (task 2).** Train = first 16 windows, test = the last 16, chronological. On held-out fills the Brier score is 0.254 for p, 0.230 for mid and 0.258 for Platt(p). Log loss is 0.73 for p and 0.67 for mid. Mid wins on ACQUIRE, COMPLETE and live-only fills. On fills where p − mid > .05 (n 62 / 22 windows) the outcome rate is .34, mid .35, p .46. The model gap is miscalibration, not edge. This matches FILL_CALIBRATION.md.

**Fees (task 3).**
- Source-confirmed: `src/pmus_fees.py` (docs.polymarket.us/fees, tier regime from 2026-11-14). Taker fee = θ·C·p(1−p) with banker's rounding to the cent. This account is Taker Tier 1 θ = 0.095. Maker Tier 1 pays no rebate. The 99-row published table is checked by tests.
- Code at b2130c63 also floors θ at 0.11, citing market objects that quoted `feeCoefficient` 0.11 on 12-03. Which applies is unresolved.
- Logged: all 19 Friday taker fills show venue_fee 0.0000 (qty ≤ 0.08, so the raw fee is < $0.005 and rounds to 0). Maker fees are 0. Fees at our larger sizes are not observed.

**Selective taker completion (task 4).** Ex ante, at 144 post-fill imbalanced states, with fee 0.11 unrounded:
- Using mid as p, completion EV is < 0 at every state (half-spread + fee).
- Using model p, 42 states are EV > 0, and the realized result vs holding is −0.283. As the first such state per window: 19 windows, −0.103.
- Locked profit: 96 states (22 windows) could lock P&L ≥ 0, mean only +$0.011. Completing at the first lockable state costs −0.163 vs holding, so winners are given up.
- In the three live one-sided losers completion was loss reduction only (RECON). The taker hedge as a rule is not supported.

**Grok sources (task 5).** Not checked, for lack of time. They are unverified.

## Notes added at publication
- `cf.py` reads unpublished inputs (Friday fills/steps/settlement with raw order ids) from `CF_INPUT_DIR`; outputs here are id-free.
- Replay limitation: deleting observed fills cannot create fills that never happened, nor show what a cancel would have changed. Variant results are bounds on observed-fill subsets, not simulations of new fills.
- "Locked profit" taker rows: the lock value is the guaranteed payoff after crossing (avg ~+0.011 over 22 windows); holding those same positions realized more on aggregate, so completing at the first lockable point was −0.163 *relative to holding*, not a negative locked payoff.
- Fees: `src/pmus_fees.py` = 0.095·C·p(1−p) (Tier 1, no maker rebate); the b2130c63 executor floors the coefficient at 0.11. Unreconciled; no taker fee at our live sizes has been observed.
