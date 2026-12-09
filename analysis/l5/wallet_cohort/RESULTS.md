# Wallet cohort: results (HISTORICAL, other traders' public activity; not our P&L)

Preregistration: `PREREGISTRATION.md` (commit 7fd99e9f, made before any outcome was computed). Full tables: `RESULT.txt`.
Scripts: `collect.py`, `analyze.py`, `stats.py`. Raw pulls and the anonymised-id map are kept outside the repository.
Window: activity 2026-11-09..12-09, at most 6,000 rows per wallet.

## Cohort
- 170 wallets were sampled; 141 are usable, with at least 5 resolved binary conditions.
- By frame: leaderboard top 33, tape tercile 1: 37, tercile 2: 35, tercile 3: 36. 17 wallets are heavy and truncated.
- Reconciled P&L is positive for 75 wallets and zero or negative for 66.
- By frame (profitable count; median reconciled P&L):

  | frame | profitable | median P&L |
  |---|---|---|
  | leaderboard top | 29/33 | +$62.6k |
  | tape tercile 1 | 22/37 | $0 |
  | tape tercile 2 | 13/35 | -$43 |
  | tape tercile 3 | 11/36 | -$84 |

  The tapes supply the median traders and the losers.
- Reconciled P&L is not the platform P&L. Its sign agrees with the MONTH leaderboard in 83% of cases (n=131; the
  windows differ). The leaderboard is a cross-check only.
- Total P&L is +$7.73M, and 71% of it comes from 5 wallets. The aggregates are dominated by survivors.

## Class table
See `RESULT.txt`. Classes are assigned by the preregistered rules, first match wins.
- No wallet met the cross-market arbitrageur rule (cross share >= 0.5).
- One wallet is an incentive farmer, and it is trivial.
- In aggregate the matched inventory is negative for profitable wallets (-$462k) and slightly positive for losers.
  Almost all profit sits in the directional residual: +$9.59M for profitable wallets, -$1.23M for unprofitable ones.
- Verified incentives (public REWARD/REBATE rows) are $442k: 5.7% of the cohort's P&L, almost all held by profitable
  wallets.
- Losing bots: 18 wallets, -$1.01M, median ROI -9%, matched +$81k, residual -$1.12M.

## Discriminating behaviours (preregistered: in-sample AND out-of-sample 95% CIs exclude 0.5)
- **Passes: low taker share** (measured from fees on activity rows).
  - In-sample AUC is 0.34 [0.25, 0.43]: the median is 0.32 for profitable wallets and 0.99 for unprofitable ones.
  - P1 to P2 sign AUC is 0.35 [0.27, 0.44].
  - Caveat: within the tape-only frames the association is weak (Spearman -0.15, p=0.11). Much of the signal comes
    from the leaderboard frame.
- The maker share computed from `takerOnly` was significant in-sample (0.68 [0.59, 0.77]). It was measured on recent
  fills, not P1, so it was not tested out of sample.
- **In-sample only, failed OOS or not tested OOS:**
  - lower sell share (0.35 in-sample; OOS 0.41 [0.31, 0.50], fails);
  - less averaging down (0.35);
  - shorter buy span per condition (0.37).
- **Not discriminating:**
  - median entries per condition: AUC 0.52. Both groups have a median of 1. Staggered accumulation is common
    to winners and losers alike;
  - extend share (0.49);
  - both-sides share (0.42 [0.32, 0.51]);
  - cross-market share (0.49);
  - trades per day (0.42 [0.32, 0.52]).
- P&L persists: P1 P&L predicts the sign of P2 with AUC 0.62 [0.52, 0.71].

## Limitations
- Activity is truncated for heavy wallets, so heavy accumulators are under-covered.
- The tapes come from the highest-volume events and their late fills.
- The matched/residual split uses average buy prices, and the exits bucket absorbs sells and merges.
- Markouts cover only fills inside the tape conditions.
- One month, one regime.
- Private quoting rules cannot be inferred from these fills, and none were.

## Implications for L5
- **NO-GO** on promoting any accumulation, pairing or extend rule on the strength of this cohort. Entry count,
  extending and two-sided completion do not separate winners from losers.
- **NO-GO** on cross-market structure as a lane: no wallet qualifies, so there is no evidence.
- **NO-GO** on treating incentives as the profit engine: they are about 6% of P&L, and only for already-profitable
  wallets.
- **Conditional GO** on maker-first execution as a design constraint. It is consistent with the controller's existing
  maker-first rule, and it is the only behaviour that passed the preregistered test. The effect is modest, and
  frame-dependent.
- Next executable action (offline, no money): rerun this preregistered OOS test on a fresh window
  (2026-12-09..2027-01-08), using the same `collect.py` sample frames and an untruncated pull for the 17 heavy wallets. The
  maker-share result stands only if the tape-only frame shows it with a CI that excludes 0.5. Until then there is no
  change to live progression.
