# Favorite-weighted accumulation against Route B (1 Dec 2026)

Offline only. Nothing deployed, no production setting changed, no release
branch touched. Every new flag is default off. Replay figures are
**SIMULATED**. "Settled" in a replay row means the simulated inventory
valued at the venue's settlement of each market; it is not realized P&L.
The only ACTUAL settled figures are in section 4A (our real fills, 22-27 Nov).

## 1. What changed (branch `dev/l5-favorite-accumulation`)

| Flag | Default | Effect |
|---|---|---|
| `PMUS_BEST_BID_ACQ` | unset (Route B) | `favorite` / `balanced` / `hold` / `underdog`; anything else = unset |
| `PMUS_BEST_BID_ACQ_HYST` | 0.02 | hysteresis of the favourite |
| `PMUS_BEST_BID_ACQ_CLIP` | 1 | contracts per new-exposure bid under the policy |

`favorite` on the single-level best-bid path (`PMUS_BEST_BID_LEVELS=0`;
the ladder path ignores the flag):

- **Favoured side** = higher fresh independent fair probability (the band
  `rn1_directional_prob` returns; never the traded price). From none it
  needs |p - 0.5| > hyst; a held favourite changes only when the other
  side leads by more than hyst. Re-evaluated every pass, stored as
  `mk["acq_fav"]`, logged `BEST_BID_ACQ_FAVORITE`.
- **Only the favoured side gets new exposure** (open / extend), 1-contract
  clips, replenished after each fill while `best_bid_admit` (conservative
  fair - px - fee - 0.01 AS >= 0.01) and the caps allow.
- **The unfavoured side is a hedge only**: a pairing bid (price + held
  average <= `PMUS_RN1_PAIR_CAP`), sized to the unpaired contracts. With
  `PMUS_BEST_BID_PAIR_ADMIT=0` it is never bought.
- **Reversal**: the old favourite's resting new-exposure bid is cancelled
  (`acquisition:acq_favorite:not_favored`); its held inventory is then
  hedged by the pairing rule.
- No fair -> no favourite -> nothing new (pairing bids still allowed).
- The policy only refuses or shrinks. Unchanged: $1 joint residual cap
  (filled + resting + reserved + uncertain), $12 per market, $3 campaign
  stop counting resting bids, maker-only (post-only), strict sports,
  final_gate, pauses, halts, submission lock, watchdog.

**Effect of the $1 cap.** At a favourite price p > 0.50 a 2-contract clip
does not fit ($1.00 / p < 2), so the favourite imbalance is at most one
contract filled plus nothing resting, or zero filled plus one resting; at
p <= 0.50 it is two contracts. "Weighting toward the favourite" can
therefore never exceed about one contract per market under the current
cap. Most of the policy's effect is which side is NOT bid.

Files: `src/pmus_directional_alloc.py` (`acq_mode`, `favorite_side`,
`acquisition_why`, pure), `src/pmus_sports_two_sided.py` (flags,
`_bb_acquisition`, `_bb_acq_note`, three hooks in `_rn1_best_bid`),
`src/pmus_directional_backtest.py` (policy `bb_acq`, `bb_acq_hyst`,
`bb_acq_clip`, in both best-bid models), `tests/test_pmus_best_bid_acquisition.py`,
`throughput/favorite_accumulation_replay.py`, `throughput/favorite_predictive.py`.

## 2. Regression

- Flag-off harness vs `git archive 3e2c7ccbd src tests` (same day):
  byte-identical in all 4 configurations (68,805 / 101,625 / 63,238 /
  77,634 bytes).
- Route B harness (`flags_on_runtime.py`, `AB_STRESS_ROUTE_B=1`,
  400 steps), brain off and observing: exit 0 in both trees, identical
  order/cancel/fill streams (7,870 bytes) and stdout.
- Replay: the Route B row reproduces the published Route B figures
  (3 slots: 35 fills / 26 pairs / 3 unpaired / +$3.22 [+1.94, +4.91]).
- Full suite: see the commit report (identical failing set to 3e2c7ccbd).

## 3. Economic comparison (SIMULATED)

Identical inputs and risk budget: 21 Nov + 28 Nov tapes (9.5 h), queue
fills, touch only, $1.00 joint residual, $12/market, pair cap 0.97, 2-
contract ceiling, $60 campaign, pauses, 3 opens/min. Maker fee 0; rewards
0 (none verified per order). Settled = venue settlement of each market.
CIs: 90% bootstrap by market. "vs B" = paired difference by market.
Max DD = cumulative settled P&L, markets in order of last fill.

**One slot (the live single-market configuration):**

| Row | Mkts | Fills | Fill rate | Pairs | Unpaired | Pair P&L | Residual P&L | Settled [90%] | vs B [90%] | Max DD |
|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 3 | 11 | 0.054 | 7 | 3 | +0.67 | +1.34 | +2.02 [+0.88, +3.16] | 0 | 0.00 |
| favorite (clip 1, hyst 0.02) | 4 | 12 | 0.097 | 5 | 2 | +0.33 | +0.60 | +0.93 [+0.67, +1.21] | -1.08 [-3.59, +0.90] | 0.00 |
| favorite, clip 2 | 4 | 12 | 0.097 | 5 | 2 | +0.33 | +0.60 | +0.93 [+0.67, +1.21] | -1.08 [-3.59, +0.90] | 0.00 |
| favorite, hyst 0 | 4 | 12 | 0.097 | 5 | 2 | +0.33 | +0.60 | +0.93 [+0.67, +1.21] | -1.08 [-3.59, +0.90] | 0.00 |
| favorite, hedge cap 0.95 | 4 | 10 | 0.083 | 4 | 2 | +0.30 | +0.60 | +0.91 [+0.61, +1.21] | -1.10 [-3.59, +0.90] | 0.00 |
| balanced | 3 | 12 | 0.057 | 5 | 2 | +0.32 | +0.79 | +1.11 [+0.62, +1.60] | -0.91 [-1.59, -0.22] | 0.00 |
| hold | 3 | 5 | 0.031 | 2 | 1 | +0.28 | +0.23 | +0.52 [+0.35, +0.68] | -1.50 [-2.66, -0.34] | 0.00 |
| underdog (complementary) | 4 | 13 | 0.115 | 6 | 2 | +0.75 | -0.84 | -0.09 [-1.17, +0.99] | -2.10 [-4.54, -0.25] | -0.58 |

**Three slots:**

| Row | Mkts | Fills | Fill rate | Pairs | Unpaired | Pair P&L | Residual P&L | Settled [90%] | vs B [90%] | Max DD |
|---|---|---|---|---|---|---|---|---|---|---|
| Route B | 7 | 35 | 0.062 | 26 | 3 | +1.81 | +1.41 | +3.22 [+1.94, +4.91] | 0 | 0.00 |
| favorite (clip 1, hyst 0.02) | 7 | 18 | 0.044 | 7 | 4 | +0.49 | +0.24 | +0.73 [-1.07, +1.96] | -2.49 [-6.04, +0.27] | -0.71 |
| favorite, clip 2 | 7 | 18 | 0.044 | 8 | 4 | +0.57 | +0.24 | +0.81 [-1.01, +2.04] | -2.41 [-5.93, +0.34] | -0.71 |
| favorite, hyst 0 | 8 | 20 | 0.051 | 8 | 4 | +0.56 | +0.24 | +0.80 [-0.91, +2.04] | -2.42 [-5.96, +0.41] | -0.71 |
| favorite, hedge cap 0.95 | 7 | 16 | 0.040 | 6 | 4 | +0.47 | +0.24 | +0.71 [-1.08, +1.94] | -2.51 [-6.06, +0.25] | -0.71 |
| balanced | 7 | 32 | 0.057 | 15 | 2 | +0.91 | +0.88 | +1.78 [+1.05, +2.63] | -1.44 [-2.38, -0.83] | 0.00 |
| hold | 7 | 14 | 0.033 | 7 | 0 | +0.52 | 0.00 | +0.52 [+0.35, +0.70] | -2.71 [-4.26, -1.47] | 0.00 |
| underdog (complementary) | 8 | 31 | 0.076 | 16 | 2 | +1.21 | -0.92 | +0.28 [-0.71, +1.09] | -2.94 [-5.19, -1.13] | -0.51 |

Reading:

- Every alternative earns less than Route B on these tapes. For favorite
  the shortfall is -$1.08 (1 slot) and -$2.49 (3 slots), with CIs that
  just include zero; for balanced, hold and underdog the shortfall is
  significant at 90%.
- The mechanism: Route B pairs often (26 pairs on 35 fills) because both
  sides rest whenever each is EV-positive. Favorite stops bidding the
  unfavoured side until a pairing price appears, so it pairs about a
  quarter as often and fills about half as many contracts.
- Clip and hysteresis barely matter (the $1 cap binds first); a stricter
  hedge cap (0.95) changes little.
- Underdog-first loses on residuals (-$0.84 / -$0.92), consistent with
  Configuration D (every one-sided buy below 0.50 lost) and with the
  learned value of an unpaired contract; favorite residuals are positive
  but small (+$0.24 to +$0.60 on 2-4 contracts), which is not evidence.
- Sample: 3-8 markets with fills per row. Positive Route B residual P&L
  here (+$1.34 on 3 contracts) is luck relative to the measured -32c
  average of real unpaired contracts.
- Not modelled: rewards (0 verified), uncertain/reserved orders (the
  replay has none; the engine tests cover them), the 27 s US book
  refresh limits fill realism, no queue competition from our own size.

## 4. Does pre-entry favourite strength or two-way flow predict settled economics?

`throughput/favorite_predictive.py`, causal features only.

**A. ACTUAL (our real fills 22-27 Nov, venue settlement, 184 contracts,
quantity-weighted per contract, 90% CI by market):**

| | Contracts | Markets | Settled per contract |
|---|---|---|---|
| bought at > 0.50 (market favourite) | 68.7 | 29 | +3.1c [-15.6, +22.3] |
| bought at <= 0.50 (market underdog) | 115.7 | 36 | -13.6c [-25.1, -1.4] |
| difference | | | +16.7c [-12.2, +43.7] |

Underdog-priced contracts lost significantly; favourite-priced contracts
are not distinguishable from zero, and the difference is not established.
These are all fills (first legs, extensions, completions), price-based
only (no fair or flow was recorded with them).

**B. TAPE (SIMULATED hypothetical touch purchase, not fill-conditioned;
in-sample 21 Nov, out-of-sample 28 Nov; 63 / 83 markets):**

| Feature | In-sample slope [90%] | Out-of-sample top - bottom third [90%] |
|---|---|---|
| fav (independent fair - 0.5) | -0.14 [-0.48, +0.16] | +3.7c [-9.2, +15.9] |
| edge (fair - touch) | +0.04 [-2.29, +1.99] | -2.9c [-7.3, +1.5] |
| book imbalance | +0.02 [-0.03, +0.07] | +2.8c [-3.6, +9.4] |
| two-way flow | +0.005 [-0.005, +0.016] | +0.05c [-0.01, +0.10] |

Favourite minus underdog side: -7.2c [-27.8, +11.6] on 21 Nov,
+8.1c [-3.7, +19.0] on 28 Nov; the sign changes between dates.

**Result: not established.** No feature has an effect whose CI excludes
zero both in and out of sample. The two-way flow measure is weak by
construction: the US book refreshes about every 27 s, so traded volume
can rarely be signed by the mid move (most windows read 0); a real test
needs trade prints with aggressor side.

## 5. Recommendation

- The `favorite` mode is implemented, safe inside every existing bound and
  ready for a bounded single-market probe if the owner wants to observe
  it. On the evidence here it should be expected to trade **less and earn
  less** than Route B, not more; the probe is a behaviour check, not a
  profit expectation.
- Under the $1 joint cap the "weighting" is at most about one contract;
  no cap change is proposed or authorized.
- In live markets where the fair is close to the price (e.g. VMI ~0.58 vs
  book 0.58), the favourite bid needs conservative fair - touch >= 0.02 and
  may not trade at all; the hedge needs the other touch <= 0.97 - the
  favourite's average cost.
- Do not run underdog-first or hold. Keep Route B as the baseline.
