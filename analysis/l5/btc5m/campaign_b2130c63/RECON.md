# BTC5m campaign btc5m-dynaccum24-20261210-1300z recon, all 24 windows 1300z–1455z (lane b2130c63)

## Venue reconciliation (sources: lane L5_BTC5M_SESSION_REPORT / PERSISTENT_WINDOW, publisher L5_LIVE_HB; Railway logs, read-only)
Per-window figures are the lane's venue-confirmed order/fill reads (SESSION_REPORT "venue-confirmed orders and fills only"). Sequence numbers only; no order ids.

| seq | win | submitted | filled | cancelled | fill qty | fill cost | venue fees | lane-vs-venue net position | venue settlement seen by lane | implied outcome | lane settled net |
|---|---|---|---|---|---|---|---|---|---|---|---|
|1|1300z|12|8|4|0.62|0.2707|0.0000|agrees|no|n/a (matched)|+0.0393|
|2|1305z|5|3|2|0.41|0.0727|0.0000|agrees|no|DOWN|−0.0727|
|3|1310z|10|4|6|0.42|0.1999|0.0000|agrees|no|UP|−0.0099|
|4|1315z|16|7|9|0.90|0.1857|0.0000|agrees|no|UP|+0.0443|
|5|1320z|11|3|8|0.36|0.1014|0.0000|agrees|no|DOWN|−0.1014|
|6|1325z|6|4|2|0.20|0.0986|0.0000|agrees|no|n/a (matched)|+0.0014|
|7|1330z|3|2|1|0.10|0.0480|0.0000|agrees|no|n/a (matched)|+0.0020|
|8|1335z|3|3|0|0.23|0.1003|0.0000|agrees|no|UP|−0.1003|
|9|1340z|1|1|0|0.05|0.0035|0.0000|agrees|no|DOWN|−0.0035|
|10–24|1345z–1455z|0|0|0|0|0|0|agrees (flat)|—|—|0|
|Σ| |67|35|32|3.29|1.0808|0.0000|9/9 agree| | |−0.2008|

- Fills: 35 filled orders in 9 windows; every window's venue_fees.complete=true, unreadable=0, submit_uncertain=0, close clean. The venue charged **0 fees** on all fills (maker).
- Position reconcile: our UP/DOWN quantities agree with the venue's netted position rows in all 9 windows, both at close and after the settlement check (`reconcile.agrees` and `reconcile_after_settlement.agrees` true).
- Settlement: the lane's in-window settlement read returned MARKET_STATE_OPEN / VENUE_SETTLEMENT_NOT_SEEN for all 9 traded windows (it reads once at close; no later PERSISTENT_WINDOW record settled them). So **no per-window venue settlement price or BRTI candle is in these logs**. The outcome column is implied by the lane's settlement arithmetic (cost vs payout), not read from venue BRTI candles; it matches the earlier recon table.
- Equity (publisher L5_LIVE_HB, venue-read buying power + min(UP,DOWN)): baseline 293.675 (2026-12-03). Pre-campaign 293.3628 (12:30–12:55Z), i.e. −0.3122 pre-campaign drift, equal to the period measured_realized −0.3123 at 206 rows. Post-campaign 293.162 from 13:45Z through 15:24Z, transfers 0. **Campaign equity change −0.2008**, and measured_realized moved −0.3123 → −0.5131 (−0.2008) over 9 new rows (206→215). Both equal the lane's −0.2008 to the 4th decimal.

### What is venue-confirmed vs lane-computed
- Venue-confirmed: fill counts, quantities and costs per window; fees (0); net positions per window; aggregate account equity change −0.2008 (balance read; other services share the account, but none traded and transfers were 0 in the window).
- Lane-computed: per-window settled net and outcome; per-window payout. Per-window settlement/redemption cash was not seen in logs (the publisher's settlement_cash check reports NOT_CHECKED). The per-window split is therefore settlement arithmetic, while the −0.2008 total is corroborated by the venue balance.

## Earlier detail: 1300z–1335z (8 windows)
| win | UP/DOWN qty | cost | matched | residual | settled | outcome |
|---|---|---|---|---|---|---|
|1300z|0.31/0.31|0.2707|0.31|0|+0.0393 (all matched)|n/a|
|1305z|0.41/0|0.0727|0|0.41 UP|−0.0727 (all residual)|DOWN|
|1310z|0.19/0.23|0.1999|0.19|0.04 DN|−0.0099|UP|
|1315z|0.23/0.67|0.1857|0.23|0.44 DN|+0.0443|UP|
|1320z|0.36/0|0.1014|0|0.36 UP|−0.1014 (all residual)|DOWN|
|1325z|0.10/0.10|0.0986|0.10|0|+0.0014|n/a|
|1330z|0.05/0.05|0.0480|0.05|0|+0.0020|n/a|
|1335z|0/0.23|0.1003|0|0.23 DN|−0.1003 (all residual)|UP|
Total −0.1973. Matched-only windows +0.043; three fully one-sided windows −0.274. (1335z has now settled −0.1003.)

## Diagnosis of one-sided losers
Cheap-side adds (p_minus_mid in fill-side terms, from acquisitions.csv):
- 1305z UP: 0.06@0.20 (p .213 vs mid .18), 0.06@0.19 (.216/.185), 0.29@0.17 (.238/.125: +0.11). Mid fell 0.18→0.125 while orders filled.
- 1320z UP: 0.10@0.49 (.579/.445: +0.13), 0.05@0.25 (+0.07), 0.21@0.19 (.231/.15: +0.08).
- 1335z DOWN: 0.09@0.46 (P(dn) .518 vs .47: +0.05), 0.11@0.41 (.461 vs .345: +0.12).
Every losing add had the model MORE favourable to the side than the market, and the gap widened as the market moved away: the model lags the market (BTC-index p vs a book that already priced the move). Fills came while the book moved against the resting bid. That is adverse selection, and the stale/lagging model makes it look like +EV (ev_per_ct 0.06–0.10). DACC_P_STALE fired 1–9 times per window, so part of the lag is literal staleness, but the gap persists on non-stale steps too.
Across all 13 fills where the fill-side model edge > 0.05: 3 won (+0.131), 10 lost (−0.295), net ≈ −0.16. Edges < 0.05 were roughly flat. That is 13 fills from about 5 windows, so this is directional evidence only, not significant.

## Completion availability (contemporaneous asks, no hindsight; taker fee assumed 0.11·p(1−p))
Taker completion was never locked-profit in the losers. Opposite asks were 0.82–0.99 (1305z), 0.56–0.98 (1320z), 0.54–0.66 (1335z), with depth ample (hundreds+ shares). It was only loss reduction: completing right after the first add costs −0.004 (1305z), −0.008 (1320z) and −0.003 (1335z), against realised −0.073/−0.101/−0.100. After the second or third add, completion already cost −0.03 to −0.05. The loss is mostly created by EXTENDing into a falling side, not by a missed lock. 1310z/1315z: completion was briefly locked at +0.002–0.004 (1310z t≈100–122 s) and +0.084 (1315z t≈203 s, shallow 63 sh).

## Limits
8 windows, ~40 fills, sub-$0.30 notional per window. The fee formula is assumed. Outcome attribution for the matched windows is not identifiable. Nothing here establishes a rule. It only motivates a default-off guard to be shadow-tested.

## Proposal (default-off, PROPOSAL ONLY)
`L5_BTC5M_DACC_MAX_MODEL_MID_EDGE` (unset = off; suggested 0.05). In `l5_btc5m_dynamic_accum` candidate scoring, when the position is unmatched on side S (residual > 0) or the candidate would create one, refuse OPEN/EXTEND on S if (model P(S) − market mid(S)) > edge. Reason code DACC_EDGE_VS_MID_REFUSED. COMPLETE candidates are unaffected. Equivalent softer variant: evaluate EV with p_eff = mid + clip(p − mid, ±edge).
Evidence: it would have blocked 0.29@0.17 (1305z), 0.10@0.49, 0.05@0.25, 0.21@0.19 (1320z) and 0.11@0.41 (1335z), about 0.21 of the 0.274 one-sided loss. It also blocks 3 winning 1315z UP adds (+0.131 payoff) and 1300z's DOWN 0.17@0.29. Validate in shadow (log would-refuse counts and the settled P&L of refused fills) for ≥24 windows before any owner-approved activation.
