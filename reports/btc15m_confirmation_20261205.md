# BTC15m confirmation: pre-registered test FAILS (5 Dec 2026)

**Labels.** Every figure here is a **REPLAY**: hypothetical orders on a recorded book, settled at the venue outcome.
None of it is a fill of ours, and none of it is realized P&L. The BTC5m reference rows are settled values of actual
venue fills from the live campaign. No orders were placed, nothing was deployed or armed, and no Railway setting was
changed. The only Railway access was read-only logs.

## Bottom line

- **Verdict: FAIL** under the pass condition fixed in advance
  (`reports/evidence/btc15m_confirm_20261205/PREREGISTRATION.md`).
  - BTC15m net per $ is **−2.09%** (BACK) and **−1.79%** (FRONT) in configuration (a).
  - It needed to be at least +1.29%. BTC5m live (a) is +0.29%, so BTC15m is about 2 points *worse*.
  - `analyze.py` rounds the reference to +0.32%, so its threshold is +1.32%. This does not change the outcome.
  - The residual condition passes: −1.49% / −0.98% per $ against BTC5m's −2.69%. That is not enough on its own.
- **Configurations (b) and (c) also fail** under both fill models.
- **Matched-pair P&L is negative on BTC15m** (−0.5% to −0.7% per $). On BTC5m live it is +2.9% per $. So the
  longer window does not convert into locked pair economics under the live controller.
- **The completion claim partly survives; the money does not.** The naive replay on the full tape completes 77% of
  first legs at ≤ 0.96 (BACK). The 42-minute claim was 69%.
  - BTC5m, same harness, completes 66% (the claim was 40%).
  - Pairs per window are 3.45 against 1.87. **Per hour that is 13.8 against 22.4**: BTC5m makes more pairs per unit
    time.
  - The naive policy also loses money on 15m: −2.5% / −1.9% per $.
- **Capacity is not the constraint.** The claimed $58 recomputes to **$37** under the report's own 10% rule.
  - The touch flow is about 32,000 fillable shares per window (median, back of queue).
  - The binding constraint is the edge, not size.
- **No bounded live probe is recommended.**

**Ranked line (realistic, replay, config (a) BACK):** net about **−$0.005 per window × 96 windows/day ≈ −$0.48/day**.
FRONT gives about −$0.44/day.

| Item | Value |
|---|---|
| Frequency | 96 windows/day; about 11 fills/window at live clip sizes |
| Capacity | $37 (10% rule) |
| Capital | about $0.24 per window, one market at a time |
| Rank | below BTC5m live: settled actual fills, (a) +$0.0004/window × 288 windows/day ≈ +$0.12/day, +0.29%/$ |

## Data

- **BTC15m:** 122 complete windows, 2026-12-04 14:00Z → 2026-12-05 20:30Z.
  - Source: the `pmus-ws-evidence-recorder` tape, read as Railway logs.
  - PMUS_LADDER_ROWS: 4 rungs per side, sampled in bursts of about 4 s.
  - PMUS_TRADE_ROWS: signed trades.
  - Coverage: `coverage.json`.
- **Settlement:** the venue resolution from the `l5-btc15m-straddle-shadow` `won` field. All 122 windows agree with
  the ladder's final mid (`outcomes.json`).
- **BTC5m:**
  - 98 current-build armed windows of step-log books (top of book), for the same-harness comparison.
  - 97 live-fill windows, for the reference.

## Method

- **Controller:** the existing `decide()` (`src/l5_btc5m_controller.py` at 8f2cbe6f6), unchanged.
- **Parameters:** the live BTC5m set, resolved through `Btc5mExecutor.effective_params()`, plus the probe grants.
  Only the six window-position parameters are multiplied by 3.
- **Parameter fidelity:** on the first armed step of each current-build BTC5m window, the replay's orders match the
  live placed orders in 95 of 98 windows (`fidelity.txt`).
- **Venue emulation:** 5.5 s steps, place and cancel latency, CANCEL_PENDING, at most 2 live orders, post-only cross
  refusal, IOC taker capped at $0.10 with fee 0.095·p(1−p).
- **Fill models:**
  - **BACK:** join the back of the displayed queue; the queue is consumed by signed prints at our price; a fill also
    occurs on a print or book through our price.
  - **FRONT:** zero queue ahead.
  - **THROUGH:** book-through on step snapshots only.

## Results: controller replay (`summary.txt`)

| Config | 15m BACK net/$ | 15m FRONT net/$ | 15m residual/$ (B / F) | BTC5m live net/$ | BTC5m residual/$ | Pass? |
|---|---|---|---|---|---|---|
| (a) guard + lock | −2.09% [−2.88, −1.37] | −1.79% [−2.42, −1.18] | −1.49% / −0.98% | +0.29% | −2.69% | **FAIL** |
| (b) + extend cutoff | −1.99% | −1.62% | −1.30% / −0.83% | +0.83% | −2.02% | FAIL |
| (c) lock only | −2.05% | −1.15% | −1.49% / −1.10% | −0.68% | −3.64% | FAIL |

- **Configuration (a), BACK:**
  - −$0.0050 settled per window on $0.241 of capital per window.
  - Matched P&L −$0.0012/window; residual −$0.0036/window.
  - Worst window: 2026-12-04-2345z at −$0.040.
  - Per day: 4 Dec −2.97%/$ (40 windows); 5 Dec −1.68%/$ (82 windows).
- **Same harness on both markets (THROUGH):** 15m −6.78% against 5m −11.75% per $ in (a), so 15m is better by
  about 5.0 points; (b) +4.96 points; (c) +5.29 points.
  - THROUGH is badly pessimistic: on BTC5m it shows −11.75% against the live −0.89% per $.
  - So this relative gain does not translate into a positive level. BACK and FRONT, which use the actual signed flow,
    are both negative.
- **Where the fills come from:** most fills are book-through fills at about −1.6c per contract. Queue fills from
  prints are positive, at about +2.9c. Taker completions (about −6c) and recovery fills are negative.

## Task 2: naive "simple replay" and capacity (`naive.txt`)

| Market, fill model | First legs per window | Completed at ≤ 0.96 | Pairs at ≤ 0.96 per window | Net per $ |
|---|---|---|---|---|
| 15m BACK | 4.48 | 77% | 3.45 | −2.5% |
| 15m FRONT | 4.40 | 76% | 3.35 | −1.9% |
| 15m THROUGH | 4.24 | 78% | 3.29 | −7.9% |
| 5m THROUGH | 2.84 | 66% | 1.87 | −12.3% |

- Completed pairs cost a mean of 0.960, so each locks 4c. The residual on the uncompleted legs loses more than that
  (about −$0.37 per window against +$0.18 matched, at 1 contract, BACK).
- **Capacity, 10% rule:** median touch 378 shares, 23.7k shares traded per 5 min (a floor; see limitations), median
  price 0.49. That gives **$37**, not $58.
- **Capacity, back-of-queue:** an unlimited bid always at both touches would be filled for about 31.6k shares per
  window (median; FRONT 42k).

## Task 4: straddle shadow (`shadow_xcheck.txt`)

- The shadow is a different strategy: a fixed 0.08/0.08 straddle.
- Over 125 windows: 119 one-side fills, 6 both-side fills; −$0.036 per window per share. This contradicts the earlier
  22-window +31.45c claim.
- On the 122 windows it shares with the tape:
  - every side fill agrees with the tape (128 both, 0 shadow-only, 0 tape-only) under THROUGH, BACK and FRONT;
  - P&L matches exactly (−4.24 per share in total).
  - This validates the tape and the settlement source.
- The shadow carries no information on the controller's economics.

## Limitations

- **Trade rows are capped** at 200 per market per ~5 s recorder message, and some bursts were truncated. BACK and
  FRONT therefore undercount print fills, and the traded volume is a floor. Book-through still catches the large
  moves.
- **The ladder is sampled, not continuous.** About 4% of rows were STALE but two-sided; these were kept.
- **Single regime:** 2 days, 122 windows. The BTC5m reference comes from live fills, a different method from replay
  fills. The same-harness THROUGH comparison covers that gap and points the same way: the level is negative.

## Task 6: what a probe would need (not recommended; nothing implemented)

The result is FAIL, so no BTC15m probe is proposed. For the record, BTC15m is **not** an env-only change on
`l5-btc5m-live`. It would need all of the following, each with separate owner authorization:
- **Runner window length:** the runner hard-codes `WINDOW_S = 300`.
- **Market:** the 15m slug.
- **Extend cutoff:** `LATE_EXTEND_CUTOFF_MAX_S = 300`, so a 540 s cutoff from env would be read as 0.
- **Adapter:** it refuses 15m markets (`tests/test_l5_btc5m_btc15m_isolation.py`).

## Reproduce

All scripts are in `scripts/btc15m_confirm/`:
1. `chunk_cov.py` and `build_tape.py` turn the saved logs into the tape.
2. `settle.py` builds `outcomes.json`.
3. `run_replay.py`, then `analyze.py`.
4. `naive_completion.py`.
5. `shadow_xcheck.py`.
6. `param_fidelity.py`.

The 25 MB tape is not committed. It can be rebuilt from the recorder logs for the window span above.
