# Fair-value correction: pre-registration (written 2026-12-09 ~16:45Z, before any held-out data was read)

- Candidate correction: logit extremization of the lane's own p_up,
  q' = sigmoid(k * logit(q)), one parameter k. No favourite/longshot offset.
- Fit set (training): the 2026-12-09 accumulation campaign, every placement
  step 1415z-1510z (q of the placed side at placement vs tape outcome).
- Held-out set (never used for fitting): every BTC5m 5-minute window in
  analysis/l5/btc5m/evidence/brti_1s_20261117_20261120.jsonl.gz, with p_up
  recomputed by src/l5_btc_reference.probability_up (the lane's model) at
  t_in_window = 30, 90, 150, 210 s; outcome = 60 s index at window end >= the
  index at window start (proxy for the venue settlement, labelled as such).
- Metric: mean log loss of q' vs q on held-out; window-clustered bootstrap
  (2000 draws) 95% CI of the difference; also Brier, and tail bins (q<0.4 or q>0.6).
- Support rule: implement (default-off) ONLY if the held-out log-loss
  improvement has a 95% CI entirely above 0 AND k_fit > 1 is also the
  held-out-optimal direction. Otherwise document "not supported".
- Adverse selection is not testable on this held-out set (no own fills); it
  is reported from the campaign markouts only.

## Result (computed after the pre-registration commit f4119ea5)

- Fit (2026-12-09 campaign, 118 placements, 12 windows): k_fit = 3.2
  (log loss 0.4626 raw -> 0.3586 fitted, in-sample).
- Held-out (BRTI 2026-11-17..20, 1,127 windows, 4,508 evaluations):
  log loss raw 0.4635 vs corrected 0.5738; Brier 0.1528 vs 0.1634.
  Tails (q<0.4 or q>0.6, n=3,369): log loss 0.3888 vs 0.5276.
  Improvement (raw - corrected) 95% CI [-0.1419, -0.0787]: the correction
  is significantly WORSE out of sample.
- Held-out-optimal k = 1.3 (mild under-confidence), far from 3.2.
- Held-out calibration of the raw model: 0-0.2: q 0.085 / hit 0.052;
  0.2-0.4: 0.303 / 0.215; 0.4-0.6: 0.496 / 0.480; 0.6-0.8: 0.693 / 0.747;
  0.8-1: 0.917 / 0.940.

**Verdict: NOT SUPPORTED. Not implemented.** The campaign's tail gap was an
over-fit to 12 clustered outcomes. A mild k~1.3 was found by looking at
held-out data, so it is a hypothesis for a future pre-registered test, not a
result. Adverse selection is not testable on this held-out set; the
campaign's own markouts showed none at +5/+30/+60 s. Lower losses would not
mean profitability in any case.
