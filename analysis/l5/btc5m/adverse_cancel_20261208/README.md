# BTC5m: cancel / step back a resting OPENING bid on adverse tape. Offline replay, 12-08 (verdict: NOT ROBUST, not implemented)

OFFLINE only. Base `7c53618e`. Nothing deployed, armed or traded. Only code and aggregates are committed: no tapes, order ids or wallet rows. The rule set and decision criteria were frozen in `PREREGISTRATION.md` before any trigger was run. Labels: every number is an **offline replay** on our recorder tapes and live order records. Nothing here is shadow, live or realized P&L. Completion logic is untouched (frozen).

## Inputs (not committed)
- Lane `SESSION_REPORT`/`STEP` logs for C1630, C1845 and C2105 (36 windows).
- Recorder 4-rung ladder and trade tape, 16:28–22:08Z.
- Venue BRTI 1 s index and settlement (fv-model data).
- Loader: `analyze.py` from `dev/l5-btc5m-exp40` e0f8d6b1. It reproduces the exp40 rows exactly (157 rows, 36 windows).

## Cancel latency (measured)
- We measured `cancel_sent_at` to the venue's terminal `lastTransactTime` on 21 CANCELED orders: min 0.109 s, median **0.130 s**, max 0.206 s.
- Three outliers were excluded: two cancels that lost to a fill, and one negative clock row.
- The **base model** adds 0.04 s (print receipt p50) and 0.02 s (compute) to each measured value, so the total is about **0.19 s**.
- A 50 ms total is physically unreachable: the venue ack alone is at least 0.109 s. It is reported only as a bound.

## Why the timing matters
- Our live OPENING fills land a median **1.08 s** after venue create: 18 of 37 within 1 s, 5 of 37 within 0.25 s.
- The lane steps every 5 s (`STEP_S = 5.0`).
- In **step-cadence mode**, where the trigger is acted on at the next logged step, the mid-drop trigger never fires before a fill (0 of 37). The other triggers catch 1–5 fills.
- So the rule needs a new WS-triggered cancel path (see Feasibility).

## Results A: our 37 live OPENING/EXTEND fills, exact fill times
- The table is in `out/live_replay_table.txt` and the placebo results in `out/placebo_out.txt`.
- Clip is about 0.08 shares, so the dollar amounts are tiny.
- Baseline net per available window: train −$0.0004, test −$0.0008.

| rule (CANCEL, base latency) | train Δnet/w | test Δnet/w | fills avoided tr/te | pairs lost tr/te | pooled placebo p | 5 s markout of avoided fills |
|---|---|---|---|---|---|---|
| T1a prints ≥50 sh at/above our px in 1 s | +0.0006 | +0.0053 | 15/24, 9/13 | 12.7 / 6 | 0.05 (train alone 0.26) | −0.021 |
| T2b level ≤25% of placement size | −0.0007 | +0.0033 | 5, 1 | 5 / 0 | 0.22 | −0.017 |
| T4b flow ≤ −500 sh in 2 s | +0.0009 | +0.0028 | 3, 3 | 2 / 2 | 0.04 | +0.007 |
| T5a mid −1 tick | +0.0002 | −0.0009 | 9, 3 | 8 / 3 | 0.60 | −0.020 |
| T5b mid −2 ticks | +0.0007 | −0.0003 | 5, 1 | 4 / 1 | 0.33 | −0.033 |
| T3a/b BRTI 60 s avg −$5/−$10 | 0 | 0 | never fires before a fill (fills come in about 1 s) | | | |

- **STEP_BACK** (re-place 1 tick lower, calibrated refill) brings every rule to between −0.0020 and +0.0002 per window on both halves.
- When the order keeps trading, the CANCEL "gain" disappears. That is the signature of gaining by trading less: the CANCEL rows assume no re-entry.

## Results B: modelled at-bid OPENING population, larger n
- **Population:** a hypothetical at-bid bid every 5 s on both sides of every tape window, 2,613 modelled fills.
  - Train: 29 windows, 1,704 fills.
  - Test (≥21:00Z): 14 windows, 909 fills.
- **Fill rule:** a fill on the first at-or-through own-side sell print within 5 s. This is the calibrated rule, 7/7 on live fills.
- **Completion proxy:** a pair if an opposite-side sell print at or below 0.96 − px arrives before close − 10 s. The pair is valued at +0.04 per share; otherwise the fill is valued at settlement.
- **Statistics:** window-clustered bootstrap, and a placebo that removes the same number of fills at random.
- Full output: `out/synth3_out.txt`.

| rule | latency | train gain/w (95% CI), placebo p | test gain/w (95% CI), placebo p | avoided share tr/te | 5 s markout of avoided (tr/te) |
|---|---|---|---|---|---|
| T5b mid −2 ticks | 0.05 s (bound) | +0.106 (−0.015, 0.225), 0.23 | +0.152 (−0.031, 0.362), **0.005** | 9% / 7% | −0.027 / −0.028 |
| T5b | **0.19 s (base)** | +0.131 (0.028, 0.235), 0.04 | **+0.021 (−0.069, 0.133), 0.22** | 6% / 4% | −0.029 / −0.022 |
| T5b | 0.5 s | +0.035 (−0.031, 0.107), 0.34 | +0.027 (−0.034, 0.127), 0.15 | 3% / 2% | −0.022 / −0.030 |
| T5a mid −1 tick | base | +0.193 (0.007, 0.38), 0.06 | **−0.058** (−0.158, 0.056), 0.59 | 12% / 9% | −0.009 / −0.003 |
| T2a level ≤50% | base | +0.355 (0.041, 0.709), 0.03 | **−0.103** (−0.338, 0.108), 0.53 | 25% / 21% | −0.007 / **+0.004** |
| T1a prints | base | +0.065, 0.79 | +0.159, 0.01 | 21% / 20% | **+0.002 / +0.001** |
| T4a flow −200 | base | +0.009, 0.82 | +0.102, 0.05 | 11% / 10% | −0.004 / −0.004 |

Gain units: settlement dollars per share-clip, summed per window. At the live clip of 0.08 shares, multiply by 0.08.

## Root cause
- **The signal is real.** A mid drop while our bid rests (T5) picks fills that mark out −0.02 to −0.03 at 5 s and are worth −0.06 to −0.13 at settlement. This holds on both halves and at every latency. It confirms the fv-mid finding: we fill when the market trades down through a blind resting bid.
- **But the signal leads the fill by less than our cancel round-trip.**
  - With a measured ~0.19 s detect-plus-cancel, only 4–6% of fills are still avoidable. At 0.5 s it is 2–3%.
  - On TEST the gain at base latency is +0.021 ± ~0.1 per window, about +$0.002 per window at the live clip. That cannot be distinguished from zero or from random removal (p = 0.22).
- **Every other trigger fails at least one pre-registered test:**
  - it reverses sign on TEST (T2, T5a);
  - its avoided fills mark out positive, so it is not adverse-selection avoidance (T1a, T4b);
  - or it beats the placebo on one half only (T1a, T4a).
- **Bosona's edge is not reproducible this way at our latency.** It is consistent with a faster or private signal (fv-mid: (a) and (c) are inseparable) rather than tape-reactive cancelling.

## Pair-tolerance views (pre-registered criterion 4)
- **(A) at most 1 matched pair lost on TEST:** fails for every rule in modelled B at base latency (24–175 pairs lost), and in live A for T1a/T2a/T4/T5a.
  - Live T2b (0 lost) and T5b (1 lost) pass A, but they do not improve TEST net.
- **(B) dollars, stranded loss avoided ≥ pair profit sacrificed:**
  - On TEST at base latency it passes for T1a, T4a and T5b, by $0.29–$2.2 per 909 fills, before scaling by the 0.08 clip.
  - It fails for T2a/T2b/T5a.
  - None of these passes also clears criteria 1–3.

## Verdict against the pre-registration
- **No rule is ROBUST.** Criterion 1 (improves on TRAIN and TEST at base and 0.5 s) and criterion 2 (beats placebo) are not met together by any of the 16 trigger × action variants.
- Multiplicity: 16 variants × 6 latency settings were run. Isolated p ≈ 0.01–0.05 cells are expected by chance.
- **Not implemented.** Branch `dev/l5-btc5m-adverse-cancel` carries this analysis only.

## Feasibility (for the record, if new evidence revives it)
- **Exact-order cancel exists:** `Btc5mExecutor._cancel` (exact venue id, ledger-owned).
- **No WS-triggered cancel path while an order rests.**
  - `L5_BTC5M_EVENT_WAKEUP` decides early only while NO order of ours is open.
  - `OWN_FILL_WAKE` only pulls the reconciliation step forward.
  - A tape-reactive cancel would be a new path in `wake_wait` (0.1 s slices) reading `ws_book.snapshot` (L1 bid/ask and sizes). T5 and an L1-only T2 are computable there; the 4-rung T2 is not.
- **Detection floor:** the 0.1 s slice, plus about 0.13 s venue cancel ack.
- **Budgets:** a step-back re-place is classed `REPLACE` in the shared submission budgets. The PMUS docs in scope (`orders.md` etc.) publish **no cancel rate limit**, so the venue limit is unknown and would need measurement.
- **Bosona validation:** not feasible. The public tape is taker-only, with no book. T2/T5 cannot be computed, and the touch reconstructed from trades is up to 30 s stale.

## What would change the verdict
A measured detect-to-venue-cancel latency of at most about 0.05 s. It needs either co-located/faster transport, or a leading signal that precedes book moves by more than 0.2 s. The index does not: fills come in about 1 s, and the BRTI 60 s average cannot move $5 in that time. Re-run `replay/` with `synth3.py` on new tapes before any implementation.
