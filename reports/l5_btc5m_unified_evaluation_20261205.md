# BTC5m win-win: unified evaluation (opening, accumulation, adverse selection, fair value, jumps, attribution)

Status: RESEARCH ONLY. No deployment, arming, configuration or capital change. R1 continued unchanged.
Data: 93 live armed BTC5m windows, 2026-11-21 .. 2026-12-05 R1 through 0315z (opening-study dataset,
`scripts/l5_btc5m_opening_dataset.py`; inputs preserved under `reports/evidence/btc5m_opening_study/`).
Every counterfactual below is a SUBSET replay of venue-confirmed fills (fills are only dropped or
truncated) or a taker fill at a displayed top-of-book price with displayed depth, full taker fee
0.0695·p(1−p) and one tick of slippage. No maker fill is invented. Chronological split: EARLY =
campaigns before 2026-12-04 14:05Z (33 windows); OOS = 2026-12-04 14:05Z onward (60 windows).
Thresholds were fixed a priori or selected on EARLY only.

Labels: `settled` = settlement arithmetic on venue-confirmed fills with gateway outcomes. Not
`realized` until cash-confirmed.

<!-- SECTIONS FILLED BELOW -->
