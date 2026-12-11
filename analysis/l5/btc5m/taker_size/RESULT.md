# BTC5m selective-taker: core edge vs fee rounding (OFFLINE, MODELLED, conditional)

No live meaning, no code reachable live, no taker authorization exists. Rerun: `python3 taker_size.py` (output `out.txt`).
Data: 21 windows with inferred outcome (STEP tapes fcvtape2/3/4, 2026-12 FCV campaign), 1 taker decision per window.
Fees: coef*q*p*(1-p) rounded up to the cent per order (`fees_paid`); 0.11 (code floor, live quoted) and 0.095 (schedule Tier-1); both reported, conclusions identical.
Rebates/rewards: 0 — none verified as credited to our account in repo evidence.
Slippage: tapes carry top-of-book only (`depth_at_decision` ask/ask_shares); no deeper levels in tapes or on dev/l5-recorder-depth-trades (quote recorders only). Overflow beyond top shares priced +1 tick (base) / +5 ticks (stress). Top depth covers $0.10-$1 fully; slippage is <=$1.8 per 21 x $10 even under stress.

## Calibration
Brier(p_up)=0.1226 vs Brier(UP mid)=0.1132 (t 15-240 s, p_age<=10 s); per-window diff +0.011 CI95 [-0.005,+0.024]. Fair value has **no edge over mid** (point estimate worse).

## Result (coef 0.11; per share: realized gross, raw fee, rounding overhead, net)
| arm | qual | $0.10 net | $1 net | $10 net | gross/sh | fee/sh | round/sh @0.10 / @10 |
|---|---|---|---|---|---|---|---|
| EDGE fv-ask>=0 | 21 | -1.13 | -10.65 | -106.6 | -0.118 | 0.019 | 0.010 / 0.0001 |
| EDGE >=0.03 | 21 | -0.92 | -8.43 | -84.0 | -0.084 | 0.018 | 0.011 / 0.0001 |
| EDGE >=0.06 | 20 | -0.53 | -4.72 | -46.9 | -0.049 | 0.021 | 0.011 / 0.0001 |
| STRONG (mid>0.55) | 20 | +0.05 | +1.72 | +18.0 | +0.085 | 0.022 | 0.047 / 0.0003 |
| STRONG & fv>=ask | 13 | +0.10 | +1.87 | +19.2 | +0.126 | 0.022 | 0.048 / 0.0003 |
| PAIR complete <=0.96 | 1-3 | -0.07 | -0.26 | -0.26 | n too small | | |
All STRONG CIs span zero and halves disagree in sign (unfiltered STRONG H1 +, H2 -). FV-selected EDGE is negative in both halves at every size.

Verdict: fair-value taker edge is negative at the core (realized gross per share is negative before any fee); rounding only matters at $0.10 (~1-5c/share) and is negligible from $0.50 up. The strong-side taker is indistinguishable from zero on 21 windows.
