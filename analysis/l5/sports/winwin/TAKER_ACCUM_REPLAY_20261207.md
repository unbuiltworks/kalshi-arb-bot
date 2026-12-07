# Win-Win extended replay: accumulation + selective taker (OFFLINE, SIMULATED)

Script: `winwin_taker_accum_replay.py`; output: `winwin_taker_accum_result.json`.
Data: real sports evidence 22-30 Nov, 69 settled markets (hash split A=32 / B=37).
Only AS_RUN is real fills; every other row is simulated. Nothing here is realized.

Fair sources: the intl band or a sportsbook fair (age <= 120 s, +-0.02). Never our own midpoint.
Coverage: only 6/69 markets have an independent fair, and 35/69 have touch.

| variant (theta 0.0695) | settled | paired | residual | fees | taker legs | worst mkt |
|---|---|---|---|---|---|---|
| AS_RUN (real) | -18.64 | +4.79 | -23.43 | 0 | 0 | -4.12 |
| FG | -8.50 | +4.13 | -12.63 | 0 | 0 | -1.00 |
| FG+TC (<=0.96 incl. fee) | -4.69 | +5.46 | -10.14 | 0.29 | 15 | -1.00 |
| FG+TO (held-out edge) | -7.38 | +4.41 | -11.78 | 0.04 | 2 | -1.00 |
| FG+EVACC(+TC+TO) | 0 / +0.32 | | | 0.14 | 4 | 0 |
| FG+FORCE | -6.48 | +1.17 | -7.65 | 0.35 | 24 | -1.00 |
| FORCE | -17.38 | -2.51 | -14.87 | 0.31 | 14 | -4.12 |

- theta 0 and 0.10 give the same ordering: FG+TC is -5.28 at theta 0 and -4.64 at theta 0.10.
- Held-out: every FG variant is negative on both halves. The +0.32 for the TO combination comes from half B only, from 4 taker legs in 1 market, so it is not evidence.
- Adverse selection: 300 s markout on kept maker fills is -1.92c as-run and -1.34c under FG+TC.
- Actual fees charged were $0 (all maker fills). Rewards paid: $0.

## Conclusions

1. Residual is the loss driver. The floor guard plus fee-safe taker completion reduces it but remains negative in both halves.
2. EV-gated accumulation cannot be evaluated. Without independent-fair coverage, the EV gate refuses every add, so fair coverage (FV_RANK, kalshi source) is the prerequisite.
3. Offensive taker is immaterial and unvalidated. Forced rebalancing does worse than patient completion.
4. No taker code is in the live order path.
