# L5 BTC5m completion priority — causal finding, switches, offline validation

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


## 3. The coordinator's follow-up questions (2026-12-15 ~14:45Z)

* **Per-market vs aggregate.** `binding_exposure_usd 2.00` in the STEP line is the per-market/approved exposure
  ceiling. The envelope's per-market check (`PMODE.may_submit`) and `BTC5M_EXPOSURE_CAP` would refuse with their own
  reasons (`ENVELOPE:*`, `BTC5M_EXPOSURE_CAP`); 1.57 + at most 0.37 = 1.94 ≤ 2.00 passes both. The string
  `SHARED_RESERVATION:RESERVATION_WOULD_EXCEED_CAP` is produced in exactly one place: `RESV.reserve`,
  `held + amount > cap_usd`, with `cap_usd = _reservation_cap(...)`. (PROVEN, code.)
* **The exact arithmetic.** `aggregate_usd / adding / cap_usd` are **not logged** (STEP `refused` and SUBMIT_EVIDENCE
  carry the reason only — 19 GUARD_REFUSED rows with that reason). Reconstructed: held = 1.57 (no fills, no accepted
  orders after t=140 s; end-of-window `reserved_usd 1.570000`, `freed 0`); cap ≤ min(2.00, campaign gross_room 1.6185)
  = 1.6185 (daily room only lowers it further); smallest refused notional 0.5×0.23 = 0.115 → 1.685 > 1.6185. Every
  refusal at t=143.7–266.9 s is explained by this inequality; none needs a stale hold. Not at $1/share and not with
  a fee buffer: `reserve` adds `price × qty` only. (PROVEN bound; exact cap value INFERRED = 1.6185.)
* **Earlier-window keys reduced at window end.** Yes, by design: at 14:25:02 the 1420z partial-fill key was reduced
  from its full notional to its filled cost (`freed 0.2385`); at 14:25:40 the venue settlement released all three
  1420z keys (`freed 0.4315`). Settled-window holds release only through this settlement path.
* **1430z traded to $1.0075 while 1425z "held $1.57".** Not reconcilable with the logs I hold (they end 14:30:11).
  The 1430z cap would be `min(2.00, room, room − pending_worst_case(1425z))`, and 1425z's pending worst case is only
  `cost − sure pairs` = 1.57 − 1.50 = **$0.07** (not 1.57) — but the reservation `held` would still include 1425z's
  $1.57 until settled, so 1.57 + 1.0075 > 2.00 is impossible under one shared file. INFERENCE: 1425z settled
  mid-window during 1430z (a `L5_BTC5M_MIDWINDOW_SETTLEMENT` line, the same pattern as 1420z at 14:25:40) and the
  `pending` list in each `PERSISTENT_WINDOW` line names only the windows still pending **at that moment**
  (1425z's line lists only 1425z). To verify: grep 1430z logs for `MIDWINDOW_SETTLEMENT` naming 1425z. The 1435z
  `freed 0.05 / released [one key]` is the normal per-step release of a venue-confirmed cancelled order.
  The 14:35:53 `ACCOUNT_RISK_UNREADABLE:TimeoutError` is a fail-closed block (one step), unrelated to the cap.

## 4. Controller checks (owner items 2–3)

* **Release only after confirmed cancellation.** Already the behaviour: `sync_reservation` runs every step and keeps
  the whole hold for NEW/LIVE/UNCERTAIN rows; only a venue re-read that moves a row to CANCELLED/FILLED releases or
  shrinks it, partial fills keep exactly their filled cost (tests `test_l5_btc5m_hold_release.py`, all pass).
  No bug found; **no change made** there.
* **Cancel unnecessary accumulation to fund completion.** Mechanically safe with the existing exact-id `_cancel` +
  per-step sync, but **it would not have helped 1425z**: from t=140 s there were zero resting orders. Not
  implemented (no evidence it is the bottleneck).
* **Completion priority and profit protection** — implemented as switches below.

## 5. Switches (all default OFF; exact value `ON`; commit `041c05287` + report commit)

| env | effect | can it raise anything? |
|---|---|---|
| `L5_BTC5M_COMPLETION_BUDGET_PRIORITY=ON` | An order classified **COMPLETION** (every leg on the light side, legs + our working orders on that side ≤ filled unmatched gap, and worst-case payoff of the whole market — fills, fees, every outstanding order worst-cased — strictly higher when it fills) is reserved against the envelope's **gross** `max_aggregate_usd` (2.00) instead of the loss-derived cap, **only if** `(other shared holds at gross) + max(0, −worst case after)` ≤ the loss-derived cap. Every other order: `min(base cap, gross − completion headroom)` where headroom = unfilled-and-unworked unmatched qty × max(0, 0.96 − heavy avg cost). | Gross reservation cap never above $2.00 (`reserve` still enforces it under its lock). Daily 5.00 / campaign 2.00 hold as worst-case-loss bounds (a completion never lowers the worst case: payoff is linear in the filled fraction, so the loss test uses the worse of filled/unfilled). Per-window loss 0.50/0.80, unmatched 0.40/0.80, per-market, envelope, BTC5M exposure and room ceilings all run unchanged before it. **Owner decision needed:** this re-interprets the loss rooms as worst-case-loss (not gross-outlay) bounds *for completions only*. |
| `L5_BTC5M_EXTEND_PROFIT_GUARD=ON` (+ `_RETAIN` ∈ [0,1], default 0) | When locked matched profit > 0, refuse a **same-side extend** (order on the side whose filled qty is strictly larger) that lowers the worst case below `RETAIN × locked profit`. Completions, light-side orders and new-pair legs from balanced inventory are never refused. Unreadable ledger state or RETAIN → refuse (fail closed). | Only refuses. |
| `L5_BTC5M_RESV_PRECHECK_BEFORE_CLAIM=ON` | Read-only `RESV.snapshot()` check of `held + notional > cap` **before** the single-use claim; unreadable → refuse. Removes the AUTHORIZATION_ALREADY_USED cascade and the burned COMPLETE tickets. `reserve` still re-checks under its lock. | Only refuses. |

New read-only `l5_shared_reservation.snapshot()`. Order in `_place`: reservation cap → (new, side-effect free) →
claim → reserve → ledger → venue. The atomic Win-Win set pre-check uses the same cap function.

## 6. Counterfactual on 1425z (MODELED; not realized; fills not proven)

Full per-step table: `counterfactual_1425z.md` (generated by `replay_1425z.py` from the lane log; no ids).
Summary of the decisions that matter:

| t (s) | order the planner wanted | live | OFF (base) | PRIORITY | GUARD |
|---|---|---|---|---|---|
| 66.8, 87.6 | MH_INIT pair legs (balanced) | placed | ok | ok | ok (not an extend) |
| 79.8, 100.5 | UP completion rungs 0.53 / 0.59 | placed | ok | ok (LIFTED, not needed) | ok |
| 108.2 | DOWN ladder extend 0.35 | cap-refused | refused | refused | refused (worst −0.155 → −0.33) |
| **126.3** | **DOWN ladder extend 0.50 @0.24** | **placed, filled** | ok | ok | **refused** (worst −0.155 → −0.275) |
| **143.7** | **UP completion 0.50 @0.54** | **cap-refused** | refused (1.57+0.27 > 1.6185) | **admitted** (cap 2.00, held→1.84) | n/a (inventory differs) |
| 149.6–266.9 | UP completion rungs 0.23–0.74 (23 steps, 26 legs) | cap-refused / ALREADY_USED | refused | admitted (each would raise worst from −0.07 to −0.005…+0.315) | — |

Modeled window outcomes (own-oracle outcome for 1425z = UP, **UNVERIFIED**, `SETTLE_RECON` status UNREADABLE):

| arm | inventory at close | cost | payoff UP / DOWN | vs live |
|---|---|---|---|---|
| live (all OFF) | UP 1.5 / DOWN 2.0 | 1.57 | **−0.07 / +0.43** | — |
| PRIORITY ON | UP 2.0 / DOWN 2.0 if the 0.54 bid fills (the UP bid later traded down to 0.39 at t=155 s, so a fill is plausible, not proven) | 1.84 | **+0.16 / +0.16** (Win-Win) | +0.23 if UP |
| GUARD ON | UP 1.5 / DOWN 1.5 (t=126 extend refused; resting UP 0.59 filled live at t=140 s) | 1.45 | **+0.05 / +0.05** (Win-Win) | +0.12 if UP |
| PRECHECK ON | as live | 1.57 | −0.07 / +0.43 | 5 ALREADY_USED → plain cap refusals; ~19 claims not spent |

Limits in every modeled arm: shared held ≤ 1.84 ≤ $2.00; worst-case window loss ≤ $0.07 (< 0.50/0.80); unmatched
≤ $0.19 (< 0.40); campaign worst-case loss 0.3815 + 0.07 < 2.00; daily < 5.00.

## 7. Tests (offline)

* `tests/test_l5_btc5m_completion_priority.py` (28): live-state payoff vectors, classification of every refused
  live completion, headroom, cap arithmetic (lift only to gross, only within loss room, ADD only lowers), guard on
  the t=126 extend and not on new-pair legs, exact-ON switches, fail-closed state, executor-level lift on the
  reconstructed 1425z ledger with the shared reservation enforcing $2.00, source order (pre-check before claim).
* `tests/test_l5_btc5m_completion_priority_parity.py` (7): all-off and non-enabling values send/cancel/rest
  exactly what base `64a31756` does on the seven maker-hybrid sim scenarios (base extracted with `git archive`),
  and ALL-ON (SIMULATED) still trades with no larger sends.
* Targeted: hold-release, shared reservation, campaign loss halt, atomic set, budget exhaustion, loss-cap
  completion, risk envelope, maker hybrid, undefined names — 287 passed.
* Full suite (serial, 33 min): 32 failed / 392 errors / 27353 passed. Compared with the 43 base ids in
  `f1234reg/base_ids.txt`, 381 ids were new. All of them fall in an alphabetical block that ran while the disk was
  full (~14:56–14:58Z). Rerunning those 15 files alone: 434 passed and 2 failed. Both were real:
  `src/l5_btc5m_completion_priority.py` was missing from `deploy/l5_btc5m_live/Dockerfile`; that is fixed. The
  image/Dockerfile tests now fail only on ids already in the base list. **No new failures versus base.**

## 8. Risks / open items

* PRIORITY changes the meaning of the loss rooms for completion orders (worst-case loss instead of gross outlay).
  It is the economically correct bound and is still capped at the $2.00 gross aggregate, but it is a policy change
  the owner must approve explicitly for an exact SHA.
* The lift's loss test reads other holds outside the reservation lock; safe because a completion never raises its
  market's worst-case loss and `reserve` re-checks the gross cap under the lock (argument in module docstring).
* GUARD with RETAIN 0 refuses every heavy-side extend while matched profit is locked and the floor would fall below
  zero; it would have blocked 8 DOWN ladder attempts in 1425z. That reduces accumulation frequency; it is not proven
  profitable (one window, modeled).
* Fill of the counterfactual completion is not proven (queue position unknown). One window is not evidence of edge.
* Not addressed: the 1430z/1435z arithmetic needs those windows' logs (section 3).
