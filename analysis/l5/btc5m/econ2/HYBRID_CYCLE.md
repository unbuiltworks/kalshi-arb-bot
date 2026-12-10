# BTC5m hybrid accumulation cycle: implementation and offline replay (OFFLINE, 2026-12-10)

Offline only. Nothing was deployed, armed or traded, and no cap or limit changed. Owner direction: #251, 16:00Z. The 1/2/3-tick passive-depth study was stopped at that direction; its replay table is kept below as one part of this result.

## What was implemented

All of it lives in the existing integrated step, `src/l5_btc5m_dynamic_accum.py`, and is default off. It reuses the current valuation, caps and executor gates. There is no taker path.

| flag | effect |
|---|---|
| `L5_BTC5M_DACC_PASSIVE_TICKS=1\|2\|3` | The accumulation BUY rests k ticks **behind** the own-side bid. It is never closer to the touch and never larger. When the target price moves, the order is requoted by exact-id cancel. A filled rung is replenished on the next step. Action-eval IMPROVE is disabled under this flag. Any other value fails closed (`DACC_INTEG_CONFIG_INVALID`). |
| `L5_BTC5M_DACC_HYBRID_CYCLE=ON` | Adds three pieces, listed below. |
| `L5_BTC5M_DYNAMIC_ACCUM_VALUATION=FILL_EV` | New opt-in valuation: side mid − `fill_ev.DELTA[class]`, where class is PASSIVE behind the bid and COMPETITIVE at it. It is a weak prior from ECON2 §2, not a validated edge. |

The three pieces added by `L5_BTC5M_DACC_HYBRID_CYCLE=ON`:

1. **Ledger.** `trace.ledger` carries the UP/DOWN settlement payoff vector of the *filled* inventory. Every resting or queued order counts as cost net of fees, never as payout. It also carries the worst case. The helper is `fill_ev.payoff_ledger`.
2. **Pair completion economics.** A buy on the short side is admitted when the average long-side cost + price + fee ≤ 1 − min_ev, even if its standalone EV is negative. It is preferred over any add and sized to the deficit, never more. Every cap then cuts it. There is no forced pairing above that cost.
3. **Two-way sizing and per-step reassessment.**
   - OPEN/EXTEND want = clip · min(1, EV/full_ev) / px, with no time-taper floor. It can go up (to the clip) or down; every existing cap still binds.
   - Direction is re-chosen every step from the per-side EV, and a resting add whose EV fell below min_ev is requoted away.
   - Adds continue after a pair completes.

With every flag unset the step is unchanged. `test_flags_off_parity` checks that unset env and the explicit default config give identical output across states and valuations. The other tests in `tests/test_l5_btc5m_hybrid_cycle.py` (25 in total):

- env parsing, and fail-closed handling of invalid values;
- passive price at k = 1, 2, 3 (further from the touch only);
- requote when the touch moves;
- the ledger vector;
- completion admitted on pair cost alone and sized to the deficit;
- no completion above the pair-cost limit;
- full-window scripted replays: winning (the cycle repeats after a completion), losing (bounded by the 0.087 room), reversal (direction switches), no-edge (nothing placed) and cap stop at the live caps.

## Offline replay (`hybrid_cycle_sim.py`, output `hybrid_cycle_out.txt`)

**Fills in this replay are simulated and are not blended with real fills.**

### Data

- 13 chronological settled 12-09 BTC5m windows (1425z–1540z). These are all the windows that have a recorded L2 book (4 levels, about 0.1 s) **and** a public trade tape.
- Outcomes are the venue `outcomePrices`.

### Replay mechanics

- The real `accumulate` step runs every 5 s, which matches the live median of 5.16 s.
- Caps are the live ones: loss room 0.087 per window, exposure 0.60, clip 0.05, side 0.30, unmatched 0.10, window loss 0.20.
- Valuation is FILL_EV.

### Fill models

| model | rule |
|---|---|
| BACK | FIFO behind the whole displayed queue at our level. Only aggressor prints at our level consume queue. A print strictly through our level fills us. |
| STRICT | Only prints strictly through our level fill us. |
| FRONT | Queue ahead = 0. This is an optimistic sensitivity. |

### Net per window, in USD, at current caps

95 % bootstrap CI by window. H1 and H2 are the two chronological halves.

| arm | fill model | fills | mean net/window [CI] | worst | H1 / H2 | losing | mean cost |
|---|---|---|---|---|---|---|---|
| touch k=0 (± cycle) | any | 0 | 0 | 0 | – | 0/13 | 0 |
| k=1 + cycle | BACK | 228 | −0.0056 [−0.0111, −0.0004] | −0.024 | +0.001 / −0.011 | 8/13 | 0.24 |
| **k=2 + cycle (proposal)** | BACK | 163 | **−0.0106 [−0.0192, −0.0020]** | −0.038 | −0.002 / −0.018 | 8/13 | 0.27 |
| k=3 + cycle | BACK | 115 | −0.0070 [−0.0171, +0.0017] | −0.047 | +0.001 / −0.014 | 7/13 | 0.26 |
| k=2 without cycle | BACK | 58 | +0.0083 [−0.0341, +0.0512] | −0.087 | +0.079 / −0.053 | 5/13 | 0.09 |
| k=2 + cycle | STRICT | 163 | −0.0105 [−0.0203, −0.0020] | −0.038 | – | 7/13 | 0.27 |
| k=2 + cycle | FRONT | 228 | +0.0033 [−0.0107, +0.0211] | −0.039 | +0.022 / −0.013 | 5/13 | 0.36 |

**Reading the replay**

- At the touch, FILL_EV refuses everything: half-spread − 0.021 is below min_ev 0.01.
- Behind the touch the model sees +0.01 to +0.03/ct, but conservative fills realise a loss. The per-window CI excludes zero on the negative side for k = 1 and k = 2.
- The cycle completes pairs in every window. Realised pair costs are 0.87–1.11 (median about 0.99), because most legs are EV adds, not cheap completions.
- The cycle cuts the losing tail from −0.087 to −0.038, but it does not create profit.
- Without the cycle, k=2 has a better mean but a cap-sized tail, and its CI spans ±0.04.

### Real risk-matched baseline (b2130c63, actual settled fills, same caps)

9 windows. Net per window (USD):

| window | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 |
|---|---|---|---|---|---|---|---|---|---|
| net | +0.039 | −0.073 | −0.010 | +0.044 | −0.101 | +0.001 | +0.002 | −0.100 | −0.004 |

- Mean −0.022/window; 5/9 losing; worst −0.101.
- These are real fills from different windows. They are not comparable one-for-one with the replay, and the two are not blended.

### Parity caveats

- Offline replay previously failed parity with live (CLAUDE.md).
- This replay has no send or cancel latency below the 5 s step: cancels are instant, and prints between steps are seen at once. It also has no own-impact, and it uses a 4-level book.
- Our real fills came faster and more adversely than any queue model predicts (ECON2: 13 of 35 under 1 s).
- Read the replay as a sign check, not as a P&L forecast.

### Capital needed for $5 average net per window

- **Not achievable on this evidence.** The mean is negative under BACK and STRICT, so no exposure produces +$5.
- Under the optimistic FRONT model (+0.0033 at $0.36 average cost, CI including 0), the linear scale-up would be about **$550 cost per window and roughly $1,500 of nominal loss room**. The worst window would be about −$59.
- These are non-evidence: liquidity at 2 ticks back is hundreds of shares, so a linear scale-up is not executable.

## Conclusion

**This is paid measurement, not a profitable strategy.**

- The mechanics work: the ledger, completion economics, the repeated cycle, two-way sizing and the passive baseline are all implemented.
- On conservative replay, passive k=2 with the cycle loses about $0.01 per window at current caps (CI below zero). It does have a shallow tail (worst −0.038 against −0.10 real).

### Binding caps at room 0.087 and exposure 0.60

- Per window, loss_cap = min(window loss 0.20, room 0.087) = **0.087 worst case**. The other caps that bind are **unmatched 0.10** and **clip 0.05/order**.
- Exposure 0.60 does not bind (the replay's mean cost is 0.27).
- The campaign guard counts **gross** losses (EXEC.md). At about −0.02 per losing window, the 0.087 room ends a campaign after about 4–5 losing windows, roughly 8–10 windows in total.

### Bounded measurement design (needs owner approval for an exact SHA; not done here)

- **Flags:** `L5_BTC5M_DYNAMIC_ACCUM=ON`, `L5_BTC5M_DYNAMIC_ACCUM_VALUATION=FILL_EV`, `L5_BTC5M_DACC_PASSIVE_TICKS=2`, `L5_BTC5M_DACC_HYBRID_CYCLE=ON`. Every other DACC flag is unset. Caps are unchanged.
- **Size:** at most 20 consecutive windows, one market at a time, maker only.
- **Stop rules:**
  - the existing gross campaign loss guard (0.087), which is the expected terminal stop at about 8–10 windows;
  - stop after 3 consecutive windows that each lose ≥ 0.03;
  - stop at any window worse than −0.087, which would be a cap breach and a bug;
  - stop at any fill on a non-accumulation reason that is attributed to this flag;
  - no automatic relaunch.
- **Expected distribution, from the replay with BACK fills:**
  - mean −$0.011 per window;
  - about 60 % of windows losing;
  - typical loss −0.02 to −0.04, typical win +0.003 to +0.005;
  - expected total over 10 windows about −$0.10, which is about the room.
- **What it measures:** real fill rate and time-to-fill at 2 ticks, the settled return per filled contract against the replay's prediction (parity), and pair-cost realisation.
