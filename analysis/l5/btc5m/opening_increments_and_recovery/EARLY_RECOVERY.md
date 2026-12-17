# Early cheap-recovery trigger — modelled study (offline, no src change)

**Status: MODELLED ONLY. The TAPE replay used here has NOT shown parity with live execution** (CLAUDE.md: replay
counts only where parity is shown; the Friday replay failed parity). Nothing here is realized P&L or a decision.

Question: after a stranded heavy-leg fill, would crossing the light leg at once when the all-in pair cost is
≤ 1 + ε (and loss/ct ≤ 0.08) — before the deployed 30 s wait / 20-tick move trigger — improve economics without
giving up patient maker completion?

## Data and method
- Book data: openstudy TAPE (PMUS ladder rows ~0.1 s, Dec 10–16, 103 usable windows; scratchpad `openstudy/`,
  `lib.py` reused read-only). No 0.1 s book exists for 1515z 2026-12-17 or the golden windows (1510z, 1000–1015z);
  for those only lane logs / queue summaries exist, with no light-leg fill timing → not replayable.
- Opening: seed set 4 ticks behind each own-side best bid at first tradable book (openstudy CURRENT). N = 5,
  fee = ceil-cent(0.11·N·p(1−p)) (reproduces 1515z 5@0.56 → 0.14). Fill = trade-through, 1 s reaction.
- BASE = deployed seed recovery (wait ≥ 30 s or light bid ≥ resting + 20 ticks; cap 1.15, ≤ 0.08/ct;
  deadline max(120 s, entry+60)). EARLY(ε, W) = BASE plus: within W s of the heavy fill, cross if all-in ≤ 1+ε.
- Script: `early_recovery.py <openstudy_dir>`; output reproduced below (bootstrap 95% CI, 2000 resamples).

## Results (modelled, 103 windows, 5 contracts)
- BASE: 100 opened; 32 maker pairs, 49 base takers, 19 one-sided; −0.2497 $/win (the 4-behind tape opening is
  not the live golden distribution; use differences only).
- Gap between the two maker fills: median 30.6 s (p25 10.4, p75 66.2); 37/100 never both by 210 s. So one-sided
  heavy fills lasting > 5 s are the norm, not the exception.
- Light-side ask after the heavy fill (ticks vs ask at +1 s, median / share > +2 ticks worse):
  +2 s 0 / 13%, +5 s +1 / 29%, +10 s +4 / 55%, +20 s +8 / 68%, +30 s +8.5 / 64%. Adverse selection is real
  and starts within seconds — consistent with 1515z (0.56 → 0.66 in 6 s).

| arm | early | base tk | maker | one-sided | $/win | diff vs BASE [95% CI] | maker surplus given up | saved vs base |
|---|---|---|---|---|---|---|---|---|
| ε=0.00 W=10 | 41 | 36 | 10 | 13 | −0.2143 | +0.0354 [−0.053, +0.138] | 9.38 | 13.03 |
| ε=0.01 W=10 | 47 | 33 | 8 | 12 | −0.2115 | +0.0383 [−0.053, +0.146] | 10.76 | 14.70 |
| ε=0.02 W=5 | 48 | 32 | 8 | 12 | −0.2238 | +0.0259 [−0.070, +0.143] | 11.85 | 14.52 |
| ε=0.02 W=10 | 57 | 28 | 4 | 11 | −0.2200 | +0.0297 [−0.070, +0.146] | 13.40 | 16.46 |
| ε=0.02 W=30 | 67 | 23 | 0 | 10 | −0.2546 | −0.0049 [−0.119, +0.118] | 15.22 | 14.72 |
| ε=0.04 W=5 | 69 | 18 | 5 | 8 | −0.1968 | +0.0529 [−0.070, +0.190] | 15.41 | 20.86 |
| ε=0.08 W=10 | 92 | 4 | 0 | 4 | −0.2415 | +0.0083 [−0.141, +0.165] | 21.17 | 22.02 |

(full grid ε ∈ {0, .01, .02, .04, .08} × W ∈ {5, 10, 30} in the script output.)
Stability, ε=0.02 W=10: train Dec 10–15 +0.080 [−0.052, +0.244]; test Dec 16 −0.105 [−0.208, +0.005] — sign flips.

## Findings
1. Every arm's difference vs BASE has a CI spanning zero; point estimates +0.00 to +0.05 $/win at 5 contracts,
   and the sign reverses between train and test days. **No detectable improvement.**
2. The mechanism is a near wash: savings on windows that would have stranded or crossed later (≈ $13–22 over
   103 windows) are matched by maker surplus forgone where the light leg would have filled as a maker
   (≈ $9–21). Larger ε / longer W converts nearly all maker completions into taker pairs (ε=0.02, W=30: 0 maker).
3. Short windows (W ≤ 10 s) preserve more maker completion than W = 30 s and are the only region with a positive
   point estimate; this is the shape that would have caught 1515z (eligible at +0 s, gone by +6 s; modelled
   counterfactual −0.09 vs −2.15, from RECOVERY_1515Z.md).
4. Golden windows (1510z +0.4416, 1000z/1010z/1015z): an early trigger would only have cost them if a gap > 1 s
   separated the two fills and the light ask was ≤ 1+ε−heavy−fee/N in that gap. Fill timing is not in the
   available evidence, so the forgone amount is not determinable; upper bound ≈ (maker surplus) ≈ each window's
   full result (≈ $0.36–0.56) if crossed at ~1.00.

## Data limits
- No parity: tape replay ≠ live (queue position, latency, live opening prices differ). Trade-through fill rule.
- 103 windows, one week, BTC5m only; 2 live stranded cases (1025z, 1515z) are not in the tape.
- Rule assumes a fresh book read and all existing cost/risk checks at the cross; reservation / ACCOUNT_RISK blocks
  (seen at 1515z) are not modelled.

## Recommendation (not a decision)
Do not add an early trigger to the integration candidate on this evidence. If pursued, the only candidate shape
is narrow — ε ≤ 0.01, W ≤ 10 s, default-off — and it needs (a) light-leg fill timestamps for the golden windows
from recordings or durable history, and (b) a disarmed/shadow comparison with parity before any approval.
Keep the 30 s / 20-tick trigger unchanged, as instructed.
