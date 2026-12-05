# Intl → PMUS lead as a short-duration trade: executable round trips (2026-12-05)

**Status.** Research only. No orders, no deploys, no Railway variable/config/service change, no credentials.
Every figure is **HYPOTHETICAL tape replay** against recorded public quotes; positions held to settlement are
valued at the venue's public `settlementPx`. **None of it is realized P&L.** No rebate or reward is counted.

Pre-registration: `reports/evidence/intl_lead_20261205/PREREGISTRATION.md`, commit `a1ab27bc5`, made before any
round-trip, maker-fill or filter outcome was computed. Evidence, re-run commands and the pending recorder
pipeline: `reports/evidence/intl_lead_20261205/README.md`. Scripts: `scripts/intl_lead/`.

## Verdict

**CREDIBLE POSITIVE in replay for taker-in / taker-out only. It is small at the executor's current size. It is
not yet confirmed on unseen data, and it has never been tested live.**

- **TT** (taker entry, taker exit with the engine's dynamic exit) passes every pre-registered check.
  - Selected on H1 only: θ = 2c, dynamic exit.
  - On H2: **+2.67c/share [+2.32, +2.99]**, 79% winners, 34 s mean hold, 8.4 round trips per market-hour.
  - At Q = 2: **$0.45 per market-hour [0.34, 0.55]**, which is about **$4.5/day for one market slot** and
    **$21/day for a 6-market lane**.
- The **existing `PMUS_EDGE_TAKER` defaults (ENGINE)** also pass: **+6.70c/share [+6.02, +7.33]**, 94% winners,
  but only 1.7 round trips per market-hour ($0.18 per market-hour, $1.8 to $8.6/day).
- **The executor's own in-play fair gate barely changes this.** ENGINE stays at +6.4c and the ≈TT env stays at
  +2.6c, at about 10–15% fewer $/h. But the gate exists only with `PMUS_LIVE_FAIR=1`; without it the executor
  never trades (§4).
- **Every mode with a maker leg fails, and so does hold-to-settlement.**
  - Maker entry (MM, MT): fills 1.5% of the time, and the fills are adversely selected.
  - TM (taker entry, maker exit): positive (+1.28c [+0.79, +1.68]) but rejected by the pre-registered
    per-family check (esports −2.7c). It is also below TT in every half.
  - HOLD-T: CI spans 0, and it does not beat the cross-market control.
  - HOLD-M: too few fills; inconclusive.
- **Maker acquisition filter.** "Skip or cancel a resting bid when intl is ≥ 1c against it" passes its
  pre-registered rule.
  - Per-fill +300 s markout improves by **+1.2c [+0.8, +1.5]** at a 66% cut in fills.
  - Fills stay negative (−1.1c at +300 s, −1.9c settled).
  - "Only bid the side intl favours" is **harmful** (−6.4c settled per fill).
- **Why this is not a green light:**
  1. **The halves are not unseen.** The 28–29 Nov tapes are where this lead was first found
     (`EXTERNAL_EDGE_SIGNAL_20261202.md` FIT/TEST). H2 is a test of *this study's* parameter choice, not of
     the phenomenon.
  2. **The recorder volume cannot confirm the winning mode.** Its ~45 s cadence cannot resolve a 1–5 s taker
     entry: in a 45 s emulation the taker entries miss about 90% of the time.
  3. **The replay assumes the displayed PMUS quote is still there for us about 1–5 s later.** The tape says it
     is 88% of the time. No live order has ever tested this.

## 1. What was already known (read first)

- **`analysis/l5-external-edge-signal`** (`EXTERNAL_EDGE_SIGNAL_20261202.md`):
  - PMUS closes about 90% of the gap to the intl mid within 30 s (slope 0.87).
  - Taker in / taker out at 30 s with a 3c threshold made **+2.9c/ct [+2.6, +3.2]** net of both fees on FIT, about
    $0.19 per market-hour at ≤ $1 per trade.
  - Maker at the touch with E ≥ 4c made +2.4c/ct but only $0.04/h. Maker 1 tick behind was negative.
  - It recommended skipping the side the fair is against by ≥ 1c.
  - TEST (2 Dec) had 5 taker trades.
- **`dev/l5-edge-taker` / `dev/l5-edge-taker-visibility`:**
  - Built the `PMUS_EDGE_TAKER` executor (IOC entry at the ask; position-reducing SELL exit; latches; exit grace).
  - Simulated +4.9c/ct.
  - A five-window campaign proposal (`analysis/l5/ops/EDGE_TAKER_CAMPAIGN_PROPOSAL_20261202.md`) was prepared.
    It was **never authorized or run**. The bot has never sent a SELL.
- **`dev/l5-edge-accumulation`:** edge-driven maker accumulation, default off.
- **RN1 G1** (this branch):
  - The same fair, used for a settlement-held favourite taker, failed (−3.98c), with +4.3c markouts at 30 s.
- **New here:**
  - all five modes under one execution model (depth walk, latency, IOC misses, partial fills, queue-modelled
    maker fills, failed-exit fallback, suspend/settle mid-hold), with fit/test halves, cells, controls and
    fee/latency/size sensitivity;
  - the executor's own rule replayed under the same model;
  - the maker filter measured against the unfiltered orders.

## 2. Data and method (summary; details in the pre-registration)

**Data.** Five paired intl+PMUS tapes: 198 markets passed the guards (17 dropped for too few fair samples),
328 watched market-hours.

| Tape | PMUS cadence |
|---|---|
| nov21, nov28, nov29us, nov29tn | 3.0 s |
| dec02 | 7.1 s |
| `l5-recorder` (pending) | ~45 s |

**Fair.** The intl CLOB mid, received ≤ 10 s before the decision, with intl spread ≤ 5c (G1 / engine rule).

**Halves.** The boundary is the median sample time, 28 Nov 19:22Z: H1 has 164 market-hours, H2 has 164.

**Execution.**
- **Taker legs:**
  - IOC at the worst level the decision-time depth walk needed;
  - executed on the first sample ≥ decision + 1 s (L1). Sensitivity L5 is 5 s, one engine loop;
  - fills only what is displayed inside the limit; zero fill = a miss.
- **Exits:**
  - taker exits re-decide any remainder at the next sample;
  - if a market suspends, closes, or leaves the tape mid-hold, the remainder is valued at settlement.

**Fees.**
- `src/pmus_fees.taker_fee_order`, θ 0.0695, banker's-rounded per fill, on **every taker leg**.
- Sensitivities: θ 0.095 and θ 0.11. Maker fee 0.

**Maker fills.**
- The tapes have no print tape, so volume is inferred from cumulative `sharesTraded` and displayed-size removal:
  - **BACK** (primary): behind the displayed queue, no credit for cancels, prints attributed to our side only
    beyond what the other side lost;
  - **FRONT**: an upper bound;
  - a "through" fills the order fully.
- Maker entries rest ≤ 30 s and are cancelled when the touch moves 2 ticks away or the fair falls below the
  price. Cancel latency is 2 s. Unfilled entries are no-trades and are counted.
- Maker exits rest until the horizon, then fall back to a taker exit (FB-T) or hold to settlement (FB-S).

**Selection and inference.**
- Each mode's configuration (θ ∈ {1, 2, 3, 4, 6}c; H ∈ {30, 60, 300 s, dynamic}; maker-exit price at the
  touch or at the fair) is chosen on **H1 only**, by net $ per market-hour at Q = 2, then tested on H2.
- CIs are 95%, from a market-cluster bootstrap with 2,000 resamples.

## 3. Ranked summary (Q = 2, θ_fee 0.0695, L1, BACK, FB-T; H2 = test)

| Rank | Mode | Selected on H1 | H1 c/share | **H2 c/share [95% CI]** | H2 $/market-h [95% CI] | Round trips / market-h | Win | Hold | **$/day, 1 slot × 10 h** | **$/day, lane** | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **TT** taker → taker | θ 2c, dynamic exit | +2.74 | **+2.67 [+2.32, +2.99]** | 0.446 [0.337, 0.554] | 8.37 | 0.79 | 34 s | **4.46** [3.37, 5.54] | **21.4** [16.2, 26.6] | **CREDIBLE POSITIVE** |
| 2 | TM taker → maker | θ 2c, 30 s, exit at the fair | +1.69 | +1.28 [+0.79, +1.68] | 0.214 [0.128, 0.291] | 8.38 | 0.73 | 28 s | 2.14 | 10.3 | REJECTED (esports cell −2.7c) |
| 3 | **ENGINE** (`PMUS_EDGE_TAKER` defaults) | not fitted | +7.29 | **+6.70 [+6.02, +7.33]** | 0.180 [0.126, 0.236] | 1.66 | 0.94 | 31 s | 1.80 [1.26, 2.36] | 8.6 [6.0, 11.3] | **CREDIBLE POSITIVE** |
| 4 | HOLD-T taker → settle | θ 2c | +8.30 | +6.22 [−5.49, +17.90] | 0.047 [−0.039, 0.137] | 0.38 | 0.52 | ≥ 65 min | 0.47 | 0.9 | REJECTED (CI spans 0; C2 p95 +9.0) |
| 5 | MT maker → taker | θ 3c, 300 s | −0.86 | +0.08 [−3.96, +4.66] | 0.000 [−0.024, 0.028] | 0.30 | 0.47 | 301 s | 0.01 | 0.0 | REJECTED |
| 6 | MM maker → maker | θ 3c, 300 s, exit at the fair | −1.59 | −2.13 [−4.58, +0.11] | −0.013 | 0.30 | 0.58 | 216 s | −0.13 | −0.6 | REJECTED |
| 7 | HOLD-M maker → settle | θ 3c | +8.58 | −8.32 [−25.5, +10.7] | −0.028 | 0.17 | 0.36 | ≥ 46 min | −0.28 | −1.2 | INCONCLUSIVE (28 fills) |

**How the $/day columns are computed:**
- **1 slot × 10 h** = H2 $/market-hour × 10.
- **Lane** = 6 concurrently watched markets × 8 h, one position at a time. Slot occupancy is below 1 for every
  mode except the holds, so this is 48 × $/market-hour.
- H2 had about 2× H1's trade rate (busier CBB evening plus tennis). With the pooled rate, TT is **$3.2 and
  $15.5/day** and ENGINE is $1.4 and $6.9/day.

### Execution, capacity and capital (H2)

| Mode | Round trips (markets) | Entry attempts | IOC misses / unfilled maker | Exit fallback rate (cost c/share) | Held to settlement | Fees c/share | Capacity inside limit, median shares ($) | Notional per round trip | Capital $·s per round trip |
|---|---|---|---|---|---|---|---|---|---|
| TT | 1,376 (94) | 1,554 | 178 / — | — | 17 | 2.35 | 576 ($212) | $0.98 | 33 |
| TM | 1,378 (94) | 1,569 | 191 / — | 50% (4.5c) | 15 | 1.77 | 534 ($199) | $0.99 | 28 |
| ENGINE | 273 (58) | 321 | 48 / — | — | 7 | 2.32 | 879 ($278) | $0.69 | 22 |
| HOLD-T | 62 (62) | 73 | 11 / — | — | 62 | 1.18 | 394 ($110) | $0.88 | 3,401 |
| MT | 49 (32) | 3,303 | — / 3,253 (98.5%) | — | 3 | 1.13 | — | $0.90 | 270 |
| MM | 50 (32) | 3,362 | — / 3,311 (98.5%) | 46% (12.5c) | 1 | 0.50 | — | $0.90 | 186 |

- **IOC fill rate** for TT is 88.5%.
- **"Held to settlement"** in TT/TM/ENGINE means the market suspended, closed or ended on the tape mid-hold.
  Those 1–3% of round trips are valued at `settlementPx`. Excluding them, TT is +2.62c (both halves).
- **Maker-exit failures** are frequent and expensive. Half of TM's exits fall back to a taker sale, which costs
  4.5c/share against the maker price. Holding them instead (FB-S) is +2.22c, but on only 130 round trips.

### Sensitivities and controls (H2 c/share)

| Mode | θ 0.095 | θ 0.11 | L5 (5 s) | Q 1 | Q 10 | FRONT | FB-S | Other maker-exit price | C3 stale fair (−120 s) | C2 cross-market fair, mean / p95 |
|---|---|---|---|---|---|---|---|---|---|---|
| TT | +2.22 | +2.04 | +2.48 | +2.63 | **+2.86** | — | — | — | −3.52 | −3.41 / −2.84 |
| ENGINE | +7.59 | +7.94 | +6.40 | +7.02 | +5.97 ($1 cap binds) | — | — | — | −2.94 | −3.11 / −2.54 |
| TM | +1.07 | +0.96 | +1.08 | +1.29 | +1.50 | +1.33 | +2.22 | −1.18 (touch) | −3.64 | −3.44 / −3.23 |
| MT | −0.45 | −0.59 | −1.44 | +0.05 | −0.30 | +0.97 | — | — | −4.36 | −3.66 / −2.74 |
| MM | −2.36 | −2.40 | −3.94 | −2.09 | −2.46 | −1.49 | −0.09 | −3.35 | −4.38 | −3.75 / −2.88 |

**Notes on the ENGINE row.** Under higher fee coefficients its trade count falls (154 at θ 0.095, 118 at θ 0.11)
and the survivors are better per share. Its $/market-hour still falls, to $0.11 and $0.09.

**Reading TT and ENGINE.**
- **The edge is the fresh intl fair.** The same rules fed a fair 120 s stale, or another market's fair, lose
  about 3–3.5c.
- **TT is stable in its cells:**
  - every tape with trades: nov21 +3.3, nov28 +2.6, nov29tn +2.7;
  - every family cell with ≥ 20 round trips: cbb +2.8, cfb +2.6, tennis +2.7, esports +2.1;
  - every price band: 2.3–2.8c from 0–0.2 to 0.8–1.0;
  - both sides.
  - Exceptions: dec02 has 6 round trips at −5.6c; nov29us has none.
- **TT is not concentrated.** 120 of 127 traded markets are net positive. Removing the best 5% of round trips
  leaves +1.8c.
- **Net rises steadily with the decision edge:** +1.4c at 2–3c, +2.9c at 3–5c, +5.7c at 5–10c, +13.5c above 10c.
- **The TT grid is smooth.** Every θ ≥ 2c at every horizon is positive on H2. The fixed 30 s exit is +1.5c; the
  dynamic exit (sell when fair − bid ≤ 0, else at 30 s unless ≥ 1c remains, at most 300 s) adds about 1.2c.

## 4. Size, capacity and executor configuration (DESCRIPTIVE — not pre-registered; `result_extra.json`)

| Configuration (H2) | Round trips | Shares per round trip | c/share [95% CI] | $/market-h | $/day, 1 slot | $/day, lane |
|---|---|---|---|---|---|---|
| ENGINE defaults (THR_US 0.03, MIN_RT 0.005, MAX_QTY 2, MAX_USD 1) | 273 | 1.6 | +6.70 [+6.02, +7.33] | 0.180 | 1.80 | 8.6 |
| ENGINE + MAX_USD 2 | 270 | 1.9 | +6.68 [+6.03, +7.30] | 0.204 | 2.04 | 9.8 |
| ENGINE + MIN_RT −1 | 911 | 1.6 | +3.65 [+3.24, +4.02] | 0.314 | 3.14 | 15.1 |
| ENGINE + THR_US 0.02 + MIN_RT −1 + MAX_USD 2 (≈ TT) | 1,374 | 1.8 | +2.62 [+2.34, +2.88] | 0.396 | 3.96 | 19.0 |
| ENGINE + MAX_QTY 10 + MAX_USD 10 | 253 | 8.5 | +6.76 [+6.14, +7.39] | 0.887 | 8.87 | 42.6 |
| ENGINE + THR_US 0.02 + MIN_RT −1 + MAX_QTY 10 + MAX_USD 10 | 1,193 | 8.4 | +2.77 [+2.48, +3.04] | 1.682 | 16.8 | 80.7 |
| TT Q 10 (depth walk) | 1,176 | 9.9 | +2.86 [+2.49, +3.20] | 2.03 | 20.3 | 97 |
| TT Q 25 | 1,126 | 24.6 | +2.85 [+2.52, +3.18] | 4.80 | 48.0 | 230 |
| TT Q 50 | 1,092 | 48.7 | +2.79 [+2.46, +3.12] | 9.03 | 90.3 | 434 |
| TT Q 100 | 1,053 | 95.9 | +2.74 [+2.40, +3.05] | 16.8 | 168 | 806 |

| **Executor's own in-play fair gate** (see below), ENGINE defaults, intl only | 256 | 1.6 | +6.42 [+5.77, +7.07] | 0.160 | 1.60 | 7.7 |
| Same, intl + Kalshi confirmation | 246 | 1.6 | +6.31 [+5.64, +6.96] | 0.152 | 1.52 | 7.3 |
| ≈ TT env (THR_US 0.02, MIN_RT −1, MAX_USD 2), executor gate, intl only | 1,299 | 1.8 | +2.60 [+2.32, +2.86] | 0.368 | 3.68 | 17.7 |
| Same, intl + Kalshi | 1,194 | 1.8 | +2.57 [+2.29, +2.84] | 0.338 | 3.38 | 16.2 |

**The executor's fair gate.**
- `_et_fair` accepts only a fair that has a known age, contains `intl`, and has band hi − lo ≤ 5c.
- On the in-play path (`PMUS_LIVE_FAIR=1`, `src/pmus_sports_live_fair.combine`) the band half-width is:
  intl half-spread + 0.5c + 0.1c per second of age + Kalshi disagreement. Kalshi must also agree within 4c.
- This is stricter than the replay's rule (intl spread ≤ 5c). It costs about 10–15% of $/hour and leaves
  per-share net unchanged.
- Kalshi quotes exist only on the nov29tn tapes; elsewhere the "+ Kalshi" rows equal intl only.
- **Without `PMUS_LIVE_FAIR`, the executor cannot take any trade.** The non-live path (`intl_fair_band`)
  carries no age, so `_et_fair` fails closed. That path also needs 10 s of ≤ 1c stability, which would remove
  exactly the moves that carry the lead.
- Every replay trade on the tapes with start times (nov21, nov28) was in-play. None was pre-game.

**Capacity.**
- In replay, per-share net does **not** decay up to 100 shares: the median displayed depth inside the limit is
  500–1,200 shares, and the entry rule is judged on the depth-walked price.
- This is the strongest and the least tested claim here. It assumes:
  - all displayed depth is ours at the next sample;
  - no other taker is racing for the same stale quote;
  - market makers do not pull after our first fill.
- Read Q ≥ 25 as an **upper bound** until a live probe measures fill rate and slippage at size.

**Capital.** One position at a time:
- ≈ $1 at Q 2;
- ≈ $5 at Q 10;
- ≈ $24 at Q 50;
- the hold is about 34 s.

A 6-market lane occupies its single slot about 52% of the time at the H2 rate, so roughly 11 markets saturate
one slot.

## 5. Maker acquisition and inventory (pre-registered filter)

**Setup.**
- Hypothetical 1-share BUYs at the touch, placed every 30 s per side per market where a fair was usable.
- 71,096 placements in 198 markets.
- Same fill model as above; abandoned at 2 ticks away or after 300 s.
- δ = intl fair − PMUS mid of the bid's side.

| H2 (test), BACK | Fills / placements | Per fill: settled | +30 s | +300 s | Per baseline placement, settled |
|---|---|---|---|---|---|
| Baseline (no filter) | 38.3% | −2.17c | −1.87c | −2.23c | −0.83c |
| F1 skip if δ ≤ −1c | 28.7% | −2.06c | −1.59c | −2.01c | −0.59c |
| F2 cancel when δ ≤ −1c | 15.3% | −2.33c | −0.94c | −1.35c | −0.36c |
| **F1 + F2 (primary)** | **12.9%** | **−1.89c** | **−0.61c** | **−1.07c** | **−0.24c** |
| Δ F1+F2 vs baseline [95% CI] | — | +0.28 [−1.45, +1.92] | — | **+1.16 [+0.81, +1.52]** | **+0.59 [+0.17, +1.02]** |
| F3 only the side intl favours by ≥ 1c | 2.1% | **−6.37c** | −2.51c | −2.47c | −0.14c |
| FRONT (upper bound) baseline → F1+F2 | 58.9% → 36.6% | −1.30 → −0.68c | −0.82 → +0.08c | −0.93 → −0.01c | −0.76 → −0.25c |

**Filter result: PASS by the pre-registered rule.** Per-fill settled value is higher, the +300 s Δ CI excludes 0,
and per-placement value is not lower. H1 agrees in sign on mk300 (+0.2c, CI −0.2 to +0.7).

**What it means for L5's maker OPEN / EXTEND decisions.** This is an **adverse-selection filter**, not an edge.
- It removes about 1.2c of the post-fill drift.
- It cuts fills by two thirds.
- It leaves touch fills negative.

By family (H2, BACK, per-fill settled / +60 s, baseline → F1+F2):

| Family | Baseline | F1+F2 |
|---|---|---|
| tennis | −4.8 / −2.2c | −1.6 / −0.9c |
| cbb | −3.4 / −2.5c | −5.6 / −1.0c |
| cfb | −0.2 / −1.4c | −0.5 / −0.6c |

- **The tennis baseline** (−2.2c at +60 s) matches the prior **tennis −1.5 to −2.5c** per touch fill. The filter
  brings it to about −0.9c.
- **Table tennis** is not on these tapes, so the TT prior of −4 to −5c is untested here.

**Only adding on the side intl favours is the wrong way round for a maker.** When intl says the price will rise,
a resting bid fills mainly if it falls instead. Use intl to **skip or cancel**, not to choose the side to bid.

**Repricing / completing faster when intl confirms** was not tested separately. The mode results bear on it:
- a maker exit at the touch after a taker entry loses (TM at the touch: −1.2c);
- a maker exit at the fair price makes +1.3c but falls back half the time.

## 6. Recorder data (29 Nov–5 Dec, PENDING owner access)

**Pipeline.** `scripts/intl_lead/run_rec.sh <legacy_dir>` is ready.
- It accepts the `rec_fetch.py --unpack` layout (`rec/`, `rec_soccer/`, `rec_mkts/`).
- It fetches settlements keylessly and re-runs the frozen configurations.
- It was tested on a 45 s subsample of the nov28 tape (`rec_emulation_45s_nov28.json`) and on synthetic
  soccer/mkts rows.

**What ~45 s per instrument can resolve:**
- 300 s exits;
- settlement holds;
- a coarse maker-filter check.

**What it cannot resolve:**
- any taker entry;
- 30 s, 60 s or dynamic exits.

In the emulation, TT's IOC entries missed 362 of about 400 attempts, and the 39 fills made −1.2c [−7.5, +5.0].
The lead converges within one sample. **The recorder volume is not a confirmatory test of TT or ENGINE.** It adds
power only for HOLD-T and the maker filter.

## 7. If pursued: bounded shadow → live validation, and the exact gap

**Why this order.** The replay's two untested assumptions are quote availability and fee/latency reality. Only
venue fills test them.

1. **Realtime shadow (read-only, no orders).** A ≤ 3 s paired capture of the pinned live markets.
   - Run it during a US-sports evening plus a tennis session.
   - Re-run `il_eval.py` unchanged on it as the **unseen confirmatory set**. Same frozen configurations;
     pass rule unchanged.
   - **Options:**
     - The existing `l5-recorder` with fewer instruments, e.g. `L5_REC_SPORTS_MAX=6` and the soccer/mkts
       recorders paused. This is a Railway variable change, so it is the owner's decision.
     - The intl WS plus PMUS book capture the engine already runs.
   - **Gap:** the executor has no shadow path. `_et_pass` only runs with `PMUS_EDGE_TAKER=1` and
     `PMUS_TWO_SIDED_ALLOW_TAKER=1`, so a shadow inside the bot would need a **new default-off flag** (e.g.
     `PMUS_EDGE_TAKER_SHADOW=1`). It would log `CANDIDATE_EVAL` enter/exit decisions and never call `place()`.
     Not implemented here.
2. **Bounded live probe = the existing, already-reviewed campaign** (`EDGE_TAKER_CAMPAIGN_PROPOSAL_20261202.md`;
   release candidates `52f3acc81` / `09425965d`). It needs **no code change**, using the executor's **defaults**
   (the ENGINE row: +6.7c/share, 94% winners).
   - Defaults are preferred to TT for the first probe: per-share edge is higher, a 20-trade sample can detect
     it, and it is more robust to the fee coefficient.
   - **Env:** `PMUS_EDGE_TAKER=1`, `PMUS_TWO_SIDED_ALLOW_TAKER=1`, `PMUS_EDGE_TAKER_ONLY=1`,
     `PMUS_TWO_SIDED_INTL_GUARD=1` (the intl WS book feed), `PMUS_LIVE_FAIR=1` (the only path that gives
     `_et_fair` an aged intl fair; without it nothing trades). Optionally `PMUS_LIVE_FAIR_SOURCES=intl`;
     replay says Kalshi confirmation costs about 8% of $/h.
     `PMUS_EDGE_TAKER_MAX_TRADES=20`, `PMUS_EDGE_TAKER_RT_LOSS_STOP=0.50`, `PMUS_EDGE_TAKER_CUM_LOSS_STOP=3`,
     `PMUS_TWO_SIDED_MAX_MARKETS=1`, `PMUS_RN1_PIN=<slug>`, lock window. Exit parameters stay at their
     defaults (30 s / 1c / 300 s), which are the dynamic exit replayed here.
   - **Exposure:** ≤ $1 per trade, one position, ≤ $4 worst case.
   - **Expected from replay:** about 1.7 round trips per live US-sports or tennis market-hour, so about 12
     market-hours for 20 entries.
   - **Pre-registered probe criteria (proposed):**
     - PASS needs ≥ 15 venue-filled round trips, realized mean ≥ +3c/share (half the replay), and an IOC fill
       rate ≥ 70%.
     - FAIL is realized ≤ 0 after ≥ 10 round trips.
     - Report realized vs replay slippage per leg and the fee actually charged.
     - Labels: submitted → filled → realized (both legs venue-filled). Rounding-to-$0 fees are not relied on.
3. **Then, in promotion order (PATIENCE → FREQUENCY → SIZE → CONCURRENCY), each only after a clean probe:**
   - **FREQUENCY:** `PMUS_EDGE_TAKER_THR_US=0.02`, `PMUS_EDGE_TAKER_MIN_RT=-1` (≈ TT: +2.6c, 2.2× the $/h).
     Env only.
   - **SIZE:** `PMUS_EDGE_TAKER_MAX_QTY` / `MAX_USD` of 10 / 10.
     - The executor sizes to the **touch** (≤ displayed ask and bid top size) and does not walk depth. In replay
       that caps it at 1.68 $/h, against 2.03 for the depth-walking TT Q 10.
     - A depth-walking IOC limit would be a **code change**.
     - A $5–10 taker position exceeds the sports lane's residual cap (`PMUS_RN1_RESIDUAL_CAP_USD`), so the
       owner must grant a risk exception.
   - **CONCURRENCY:** `PMUS_TWO_SIDED_MAX_MARKETS` > 1.
     - Needs fresh books at ≤ 3 s for each watched market.
     - The intl WS covers the fair; the PMUS book rate must fit the request budget.
   - **Not expressible by env:**
     - esports, doubles and other classes (`_et_class` returns never). Low value: TM's esports cell was negative.
     - a separate shadow flag.
     - a depth-walking entry or exit.

**What this does and does not do for L5.** The lead is a **timing and adverse-selection input** for L5's
inventory policy. It is not a new strategy identity.
- Its taker use is a separately bounded lane of spread/lead capture, about $2–20/day at sizes our caps allow.
- That is far from the $480/day target unless the untested size scaling holds live.
- Its maker use (F1+F2) is a direct, measured improvement to OPEN/EXTEND acquisition quality, at a fill-rate
  cost. It does not turn touch acquisition positive.

## 8. Deviations and limits

**Deviations from the pre-registration:**
- None in the rule.
- Not specified in the pre-registration: the ENGINE replay uses the executor's own touch-only exit limit, as the
  executor does. ENGINE "Q 10" in §3 keeps the $1 cap; the uncapped rows are in §4.

**Fill-model limits:**
- The maker fill model infers prints from cumulative volume and displayed-size removal at 3 s. It has no print
  tape.
- BACK is pessimistic about the queue. It can still over-count when cancels coincide with prints on the same
  side.

**Coverage limits:**
- Decision cadence is every sample (3 s), against the engine's 5 s loop. L5 covers the extra latency, not the
  sparser decisions.
- There are no NBA/NFL trades, and no hockey of size. The US-sports evidence is college (CBB/CFB).
- No competition for the stale quote is modelled beyond what the next sample shows.
