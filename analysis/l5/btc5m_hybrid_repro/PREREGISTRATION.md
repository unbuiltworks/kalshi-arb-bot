# BTC5m maker-hybrid reproduction and stress test: pre-registration (2026-12-09)

OFFLINE research only. No order, deployment, arming, limit or variable change.
This file is committed before any result on the untouched tape is computed.

## Source being reproduced
"+0.95c vs -20.54c on 187 windows" = `analysis/l5/btc5m_hybrid_act/econ.py` at
d718083f1, tape `B_nov12_true_outcome_q1.0`: MAKER_HYBRID +0.00948 $/window,
STRADDLE (post-only at both bids every step) -0.20542 $/window, 1-share clip, 20 seeds.
Reported on #251 comment 7474958305. The -20.54c baseline is the STRADDLE arm, not LIVE_SIM.

## Untouched tape (chronological, after every tape the arms were designed or fit on)
`analysis/l5/btc5m/evidence/recorder_2s_quotes_rest_20261117_20261120.jsonl.gz`
(branch dev/l5-btc5m-exp40, added in 6d90c712b), 2026-11-17..20, 2 s UP quotes,
no depth, no prints, no p_up. Settlement: UP iff next window's `to_beat` >= this
window's `to_beat`; verified 185/185 against true `settled_outcome` on the Nov-12 tape.
Windows without a next-window strike or with < 10 two-sided quotes are excluded.
Disclosure: other branches used this tape for unrelated hypotheses (settlement-index lead,
payoff hybrid). None of the arms below, nor any parameter, was fit or selected on it.

## Arms (parameters frozen here)
1. STRADDLE: econ.py STRADDLE (original -20.54c baseline).
2. LIVE_SIM_APPROX: frozen live lane approximated on a quote tape: open one clip at each
   bid until one fills, cancel the other, then rest a maker completion at
   min(0.96 - open price, ask - 0.01) until filled or t > 295 s; no taker, no repeat.
   (True LIVE_SIM at 4345c4b5 needs lane logs + recorder trades; not available here.)
3. MAKER_HYBRID: econ.py logic unchanged (adv gate 0.0233, skew 2 clips, cap 6/side,
   t <= 270). Fair = mid (no p_up on this tape; lag beta was 0.043 anyway).
4. TAKER_HYBRID: econ.py logic unchanged (taker margin 0.03, theta 0.095 cent-rounded).
5. UNIFIED: payoff-vector controller. Each step, for each side x, candidates: maker buy at
   bid_x, taker buy at ask_x (next-step execution, fee), or nothing. Robust marginal value
   = min over p_up in {mid-0.05, mid+0.05} of the change in expected terminal payoff,
   minus price, minus fee, minus 0.0233 adverse haircut for maker. Act if > 0 and the
   post-action worst terminal outcome >= -2.0 x clip. Cap 6 clips/side, t <= 270.
   Asymmetric inventory allowed; no forced completion.

## Fill models (path-conditional; no separate adverse charge in accounting)
An order placed at step i at price c is live until step i+1.
- STRICT (conservative bound): fills iff ask_x(i+1) <= c.
- TOUCH_PROXY (primary; proxy for the calibrated "any seller print at our price" rule,
  which needs prints this tape lacks): fills iff bid_x(i+1) < c or ask_x(i+1) <= c.
- OPT (upper bound): fills iff bid_x(i+1) <= c.
On Nov-12 the original Bernoulli/independent model is also re-run for parity.

## Metrics
Net $/eligible window (1-share clip primary, 0.05 reported); window-resampling bootstrap
95% CI (2000); paired difference vs LIVE_SIM_APPROX; per-window distribution, worst 1%/5%,
leave-top-k-out (k = 1, 5, 10); attribution matched / residual / fees / incentives
(incentives = $0: none credited); turnover (notional bought); break-even rewards.

## Decision rule
GO to a bounded *shadow* (never live) for an arm only if, on the untouched tape, under
both STRICT and TOUCH_PROXY: mean > 0, bootstrap lower 95% > 0, leave-top-5-out mean > 0.
Otherwise NO-GO. No arm is promoted to live by this analysis under any outcome.
