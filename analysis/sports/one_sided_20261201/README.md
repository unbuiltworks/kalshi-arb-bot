# Sports bot: one-sided markets — pre-entry signals and selective-taker replay (2026-12-01)

Read-only analysis from production logs of `pmus-spring-l5-probe`, 14–30 Nov 2026.
No production change, no controller change, no taker authorization. Label: historical replay only.

## Files
| File | What |
|---|---|
| `fills.json`, `settlements.json` | Every `FILL` (1,234) and `SETTLEMENT_RECORDED` (63) log row |
| `venue_audit_20261201T1211Z.json` | The bot's `ACCOUNT_AUDIT` at 12:11Z 1 Dec (venue realized per market) |
| `markets.json` | Per-market reconstruction (244 markets), output of `reconstruct.py` |
| `events.jsonl.gz` | Per-market quote/price events for 162 markets (built by `build_events.py` from raw log pages; the raw pages, 142 MB, are not committed) |
| `task1_pre_entry_features.json`, `task2_taker_replay.json` | Per-market outputs |
| `results_*.txt` | Printed results |

Reproduce, inside this directory:
`python3 reconstruct.py && python3 analyze_pre_entry_and_taker.py && python3 analyze_wait_then_take.py`

## Method
- **Periods:** A = 14–17 Nov (legacy two-sided), B = 17–21 Nov (reward-only), C = 22 Nov+ (RN1 controller).
- **One-sided** = no change of side between consecutive fills (43 markets).
- **Prices:** YES best bid/ask from `jump_pause`, `RN1_QUOTE`, `BEST_BID_QUOTE`, `SELECTED` and
  `RN1_JOIN_TOUCH` rows. This is an event series, not a full tape: between events the price can move
  up to 2 ticks unseen. Depth is not logged, so the replay assumes the touch could absorb our
  1–10 contracts.
- **Taker completion:** buy the opposite side at the touch (NO at 1 − YES bid, YES at YES ask);
  fee = 0.095 × qty × p × (1 − p), rounded up to the cent (the bot's own formula).
- **No look-ahead:** Task 1 uses only rows before the market's first fill. Task 2 rules trigger on the
  first quote that meets the rule.

## Not available in logs
Trade direction, traded volume and book depth exist only on the production tape volume. Task 1
therefore covers spread, price range, reversals, jump counts, volatility pauses, phase, quote count
and drift.

## Coverage
- Task 1: 116 of 197 targeted markets have at least 2 pre-entry quotes (31 of 43 one-sided).
  Most gaps are 14 Nov.
- Task 2: 41 of 43 one-sided markets have post-fill quotes (−$39.09 of the −$43.41). Missing:
  `aec-setkameua-tremyk-helval-2026-11-15` (−2.48) and `aec-setkameua-zhavit-sukiho-2026-11-18` (−1.84).
- Phase tags exist only from 23 Nov.

## Reconciliation
- **Fills are not missing.** Reconstructed contracts (2,186.05) and matched pairs (1,013.94) equal
  the bot's book exactly, and pair edge (+$0.6021) equals the audit. The venue's 1,342 trade rows
  against 1,234 `FILL` rows is the venue splitting fills into several trade rows.
- **Residual: −$59.02 here against −$64.02 in the audit.** Decomposition (about −$5.06):
  - −$8.09: the audit computes residual as venue settled realized (−55.93) minus the book pair
    margin of those settled markets (+8.09). In this reconstruction the venue per-market figures
    match residual outcomes alone, so that subtraction looks like a double count. To be confirmed
    by the production owner.
  - +$4.18: three markets where venue and book disagree. `aec-utr-gaskan-hanbra-2026-11-17` (+5.00)
    and `aec-cs2-all-nvo-2026-11-14` (+3.18) are flat in the book (the book missed fills);
    `aec-itfwo-carlee-varpan-2026-11-17` (−4.00) has venue activity but no `FILL` log row.
  - −$1.15: trade-level realized amount the audit reports separately.

## Results (details in `results_*.txt`)
- **Task 1.** In period C no pre-entry feature separates one-sided from two-way markets
  (AUC 0.45–0.66; best is adverse drift over the last 10 minutes, 0.66). In period A a wide spread
  and a large 30-minute range separate strongly (AUC 0.87–0.91), but on only 7 one-sided markets.
- **Task 2.** On the 41 covered one-sided markets, holding lost $39.09. Taking the opposite side at
  the first quote after the fill would have lost $9.38; "take at first pair cost ≤ 1.05" $16.05;
  "≤ 1.00" $31.06. The hindsight best is +$3.51 (an upper bound, not achievable).
- **Selection caveat.** These figures are conditioned on markets already known to be one-sided. A real
  rule would also fire on two-way markets that had not yet paired. Their post-fill prices were not
  collected, so the portfolio effect is an estimate only (`results_wait_then_take.txt` lists how many
  would be affected at each waiting time).
- **Lock effect.** Eight period-C one-sided markets (−$9.6) had completion bids refused by the
  submission lock after the window closed.
