# L5 BTC5m completion priority — causal finding (INTERIM)

Branch `dev/l5-btc5m-completion-priority`, base `64a31756d2440907c69416c25e23d53d346ff1a4`.
Evidence: campaign `btc5m-c99-20261215-1400z`, release `e652c6f5`, windows 1420z / 1425z
(lane STEP / SESSION_REPORT / PERSISTENT_WINDOW / MIDWINDOW_SETTLEMENT lines). OFFLINE only.
Labels: everything below the "counterfactual" heading is MODELED, not realized.

## 1. Why orders were refused with $1.57 committed against $2.00 (PROVEN unless marked)

The hypothesis "the 1420z hold / a stale partial-fill hold consumed the cap" is **refuted**:

| time (UTC) | event (from log) | 1420z hold | 1425z holds |
|---|---|---|---|
| 14:25:02 | PERSISTENT_WINDOW: partial-fill hold of the 0.05/0.50 DOWN order **reduced** by $0.2385 to its filled cost | $0.4315 (= 1420z filled cost) | 0 |
| 14:25:40 (t≈40 s) | MIDWINDOW_SETTLEMENT: 1420z settled, `settlement_pnl −0.3815`, **all three 1420z holds released** (freed $0.4315) | 0 | 0 |
| 14:27:20 (t≈140 s) | last fill (UP 0.5 @0.59) | 0 | $1.5700 (all terminal-filled cost) |
| 14:30:00 | PERSISTENT_WINDOW `reserved_usd 1.570000` (no resting orders) | 0 | $1.5700 |

So at every refusal from t=143.7 s the shared `held` was **$1.57 (this window's filled cost only)**,
and the partial-fill hold sizing and terminal-cancel release (`sync_reservation` → `settle_to`) worked as designed.

**The binding number was the cap, not `held`.** `_place` passes `cap_usd = _reservation_cap(...)` to
`RESV.reserve`, and under a standing envelope that is

`min(envelope max_aggregate 2.00, daily room 5.00 − today's losses, campaign room, campaign room − pending worst case)`.

After 1420z settled at −$0.3815 the step logs show `campaign_loss.gross_room_usd = 1.618500`
(`max_loss_usd 2.00 − gross_lost_usd 0.3815`, `loss_basis GROSS_LOSSES`). The effective reservation cap
was therefore **$1.6185** (proven upper bound; daily room ≥ that unless today's earlier losses exceed $3.38 —
inferred, the daily figure is not logged). Room left: 1.6185 − 1.57 = **$0.0485**.
Every completion the planner asked for was an `MH_RUNG` UP 0.50 (or 2×0.25) at 0.23–0.74, notional
$0.115–$0.37 > $0.0485 → `RESERVATION_WOULD_EXCEED_CAP`.
`binding_exposure_usd 2.00` in the STEP line is the per-market exposure figure, not this cap — that is why the log looked like "1.57 < 2.00".

**Structural cause.** The campaign/daily rooms are *loss* budgets, but the reservation charges every
filled contract and every order at **gross outlay** (a losing contract pays 0). For matched pairs that is
very conservative (1.5 pairs cost ~$1.38 but redeem $1.50 whichever side wins), and a **completion order
is charged its full notional although it raises the worst-case payoff** (here −0.07 → +0.13..+0.33).
So once gross filled cost approached the loss room, the controller could not reduce its own risk.
The same cap also refused the t=108 s DOWN ladder extend (correctly, it would have worsened the floor).

**Contributing (MODELED):** the DOWN 0.50 @0.24 extend at t=126 s moved the worst case from −0.155 to
−0.275 (incl. the resting UP 0.50 @0.59) and consumed $0.12 of the last room. Without it the resting UP
0.59 fill at t=140 s would have left UP 1.5 / DOWN 1.5, cost $1.45, payoff +$0.05 both outcomes (Win-Win).

## 2. Why AUTHORIZATION_ALREADY_USED repeats (PROVEN from code + log)

* `coid = sha256(market | seq | side | price | qty | slot)`; `seq` = count of this market's TERMINAL orders.
* In `_place` the single-use claim (`AUTH.claim_btc5m_submission`) is taken **before** `RESV.reserve`.
  A reservation refusal writes no ledger row, so `seq` does not move and the claim lock stays spent.
* The next step that wants the **same price** builds the same coid → `claim_held` → `AUTHORIZATION_ALREADY_USED`.
  Log: refused 0.59 @205.85 s → ALREADY_USED 0.59 @211.4 s; 0.57 @200.32 → @222.41; 0.51 @194.74 → @244.73;
  0.60 @149.56 → @255.83; 0.59 again @261.37. Every ALREADY_USED is a repeat of an earlier cap-refused price.
* Effect: each cap refusal also burned one COMPLETE claim ticket (COMPLETE spent 1 → 21 between the 1425z and
  1430z START lines); bounded (960) but wasted. No money moved; nothing reached the venue.

(Validated candidate switches, counterfactual table and tests follow in the final version of this report.)
