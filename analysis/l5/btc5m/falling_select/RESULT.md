# BTC5m falling-side selective admission (L5_BTC5M_FALLING_SELECT) — MODELLED, offline

Label: historical replay / MODELLED only. Nothing here is a submitted, filled, settled or realized result.
Base commit bd3bfbe97cfa1d1f27706778b94495531f1e1e98. Data: 2026-12-11 tape, 1094 STEPs, 23 windows 0550z-0745z (fcvtape/steps.json), 113 fills (fcvwork/fills.json).
Scripts: `feat.py` (decision-time features), `sep.py` (separation), `lowo.py` (leave-one-window-out). Paths inside point at the session scratchpad.

## Populations
- **Blocked (main)**: 58 DACC_SIDE_FALLING episodes with own ask <= 0.20 that would have filled under the conservative rule from accum_freq.md (maker at bid, ask trades through within 30 s, 0.05 qty). Good = a later opposite ask gives pair <= 0.96 (23); bad = never (35). 22 windows.
- **Actual fills (cross-check)**: 67 directional/straddle fills; good = later <= 0.96 completion available (56/11). Of these, 29 went into a falling side (slope30 < 0; 23/6).

## Features (decision time only, no lookahead)
Side mid slope over 10/30/60 s; new 60 s low; distance off the 60 s low; bid stepped up over last 3 steps; own-side depth imbalance (bid-ask shares)/(sum); time left; FCV edge (p_up side minus bid); price; held / other_held.

| feature | blocked: med good / bad | AUC (blocked, n=23/35) | AUC (falling fills, n=23/6) |
|---|---|---|---|
| slope10 | -0.075 / -0.075 | 0.53 | 0.50 |
| slope30 | -0.120 / -0.140 | 0.55 | 0.38 |
| slope60 | -0.185 / -0.155 | 0.53 | 0.64 |
| new 60 s low | 1 / 1 | 0.56 | 0.51 |
| off 60 s low | 0 / 0 | 0.40 | 0.60 |
| bid stepped up | 0 / 0 | 0.47 | 0.67 |
| **depth imbalance** | +0.06 / -0.47 | **0.61** | 0.67 |
| **time left (s)** | 188 / 118 | **0.80** | 0.72 |
| FCV edge | 0.092 / 0.095 | 0.43 | 0.51 |
| price (bid) | 0.15 / 0.12 | 0.64 | 0.83 |
| held / other_held | — | 0.45 / 0.45 | — |

Findings:
- **Rate of deterioration and stabilization/reversal signals do not separate** (AUC 0.40-0.56). This tape gives no evidence that "the drop has stopped" can be read at decision time.
- **Time left separates** (AUC 0.80). This is largely mechanical: more time means more chances for a complementary <= 0.96 ask.
- **Own-side book imbalance separates weakly** (AUC 0.61).
- FCV fair value does not separate (0.43).

## Leave-one-window-out (threshold re-chosen on 22 windows, applied to the held-out one)
Value per episode, worst case: completed = q x (1 - pair cost); not completed = -q x price (the unpaired add expires worthless).

| rule family | admitted | good / bad | precision | worst-case value | added cost |
|---|---|---|---|---|---|
| admit all (blanket removal) | 58 | 23 / 35 | 0.40 | -0.0695 | 0.362 |
| t_left >= T | 30 | 13 / 17 | 0.43 | -0.0495 | 0.194 |
| imbalance >= I | 34 | 16 / 18 | 0.47 | -0.0145 | 0.209 |
| t_left >= T and imbalance >= I | 21 | 10 / 11 | 0.48 | -0.0285 | 0.139 |

In-sample, the frozen rule t_left >= 120 and imbalance >= -0.5 gives n 26, 16 good, locked +0.108, worst case +0.047, across 11 windows. **Its sign does not survive LOWO**: the thresholds move between folds, and 0710z alone carries +0.05. Without 0710z, t_left >= 120 has worst case -0.028.

Conclusion: weak, real-looking separation (time left, book imbalance) that reduces the loss of a blanket removal by ~60-80%, but **no validated positive rule**. The sample is one morning: n = 58 episodes, 22 windows, 21 of 23 windows settled DOWN.

## Implementation (branch dev/l5-btc5m-falling-select)
`L5_BTC5M_FALLING_SELECT=OFF|SHADOW|ON`, default OFF; any other value fails closed (`DACC_FALLING_SELECT_CONFIG_INVALID`, withdraw, no add). Active only under market-dominance dynamic accumulation, the only path that has the guard.
- Admit condition (per side, every step, no one-add cap): side flagged falling, own ask <= 0.20, t_left >= 120 s, own-side depth imbalance >= -0.5 (`bid_shares`/`ask_shares` from the book; missing depth means not admitted).
- **SHADOW**: orders unchanged. Adds `accumulation_eval.falling_select = {mode, sides: {UP|DOWN: {would_admit, features: {own_ask, t_left_s, imbalance}, reason}}}` on every STEP that reaches candidate evaluation (not on early stops such as DACC_TOO_LATE). Reasons: FS_ADMIT, FS_NOT_FALLING, FS_NOT_CHEAP, FS_TOO_LATE, FS_DEPTH_UNAVAILABLE, FS_BOOK_AGAINST.
- **ON**: for an admitted side only, waives DACC_SIDE_FALLING, the falling-side requote cancel of our own resting add, and the zero directional size for falling sides. Everything else still applies: NOT_MARKET_FAVOURED / NEGATIVE_MARGINAL_EV, deterioration, adverse, one-order-at-a-time, candidate ranking, minimum-presence dominance weight (falling side = DOM_MIN_SHARE of clip), clip, side/unmatched/window-loss/exposure caps, gross ceiling, and the 0.96 completion target.
- Tests: `tests/test_l5_btc5m_falling_select.py` (8): env parsing, invalid fails closed, OFF byte-identical to unset, SHADOW orders and trace byte-identical except the field, SHADOW reasons, ON admits within clip/exposure caps, ON keeps the guard when not admitted, ON places when the falling side is the best candidate and does not cancel its own resting add.

## $0.02 minimum acquisition price (px_lo 0.05 -> 0.02), offline only
DACC_BOUNDARY_PRICE episodes with bid >= 0.02: 42; conservative fills 24; later <= 0.96 completion 5 (3 in 0615z, 2 in 0715z). Locked about +0.032 against ~0.05 of added cost; worst case (19 unpaired fills at 0.02-0.07 expire) is about -0.006, i.e. roughly zero. Fills at 0.02-0.04 also depend on the venue tick and on queue position behind large displayed size, which are not verified. **Not clearly positive: not implemented, no flag recommended.**

## Recommendation
- Do **not** use ON. There is no LOWO-validated positive rule.
- SHADOW is safe to carry: it changes no order and only adds a log field. It can be merged into the sizing release as a separate default-off commit if the release owner wants the sizing campaign tape to score it (unset/OFF = byte-identical). Otherwise wait for a later release. Either way, judge it on would_admit episodes that later complete at <= 0.96, with worst-case and settled accounting, across many more windows, before any ON proposal to the owner.
