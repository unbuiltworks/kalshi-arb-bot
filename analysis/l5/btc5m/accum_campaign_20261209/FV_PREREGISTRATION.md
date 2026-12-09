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
