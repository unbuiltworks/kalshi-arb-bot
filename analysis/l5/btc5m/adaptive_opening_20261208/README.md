# Adaptive opening selection: audit, pre-registered holdout test, blocker (2026-12-08)

Branch `dev/l5-btc5m-adaptive-opening` from `c4565cbc`. Owner directive: #251 comment 7531393248.
Labels: everything below is **offline replay / live-log analysis**, not realized profit. This commit
changes no code path, flag, risk limit or deployment.

## Inputs audited (live STEP logs of the 2026-12-08 16:30Z and 18:45Z campaigns, 24 windows; Friday 12-04 rows)

1. **"Opposite completion executable now" is vacuous.** On the unified book the DOWN ask is
   `1 - UP bid`, so `opening bid + opposite ask = 1.00 > 0.96` at every decision, by construction.
   As a gate it would refuse every opening. Completion is never guaranteed: it always needs a
   favourable move after the fill (18:45Z: first unmatched-step `cross_ask + p1` ranged 0.93-1.11,
   above the 0.96 cap in 11 of 12 windows).
2. **Decision-time FV disagreement does not separate strands.** At the placing step, `|p_up - mid|`
   was 0.076 (1640z), 0.086 (1700z) and 0.047 (1915z) for the strands, against 0.003-0.203 for pairs
   (1650z 0.088, 1720z 0.088, 1725z 0.203). The large FV edges in the fill table (1640z 0.156, 1700z
   0.091) are measured at the *fill* price after the book moved. They come after the decision, so the
   controller cannot select on them.
3. **The FV-gap sign flips across days.** On Friday 12-04 (n=9 with p_up) both strands had pgap
   -0.112 (model *below* the side). On 12-08 the strands had positive edge. A directional "buy where
   bid <= FV - margin" rule helps one day and hurts the other.
4. Prior results reused, not rerun: the 0.40 price floor (bc2849fb, failed holdout), favourite-first
   (278d7a14e, tied UP-always, sign flips with decision time), and depth, momentum, imbalance and
   model-gap rules (noise). The one consistent signal, conditional-on-fill markouts (favourite
   positive, underdog negative), is measured after the fill. The favourite rule that tries to use it
   before the fill already tied the baseline.

## Replacement-trajectory replay (scratch tool, not committed: it reads account logs)

Disagreement guard `|p_up - mid_up| > m` at each flat step. A refused step is re-evaluated on the next
step, which places the replacement opening on the same side at that step's bid. Fills come from the
recorder tape: strict means a trade through our price, optimistic means a trade at our price. Queue
position is unknown, so the two bound it. The completion rests at 0.96 - p1 until t=285 s. Per share,
over 22 windows with both tape and STEP data:

| m | fills | pairs (strict/opt) | strands (strict/opt) | net / window strict | optimistic |
|---|---|---|---|---|---|
| off (baseline) | 22 | 18 / 19 | 4 / 3 | -0.0605 | -0.0200 |
| 0.12, 0.10 | 22 | 18 / 19 | 4 / 3 | -0.0605 | -0.0200 |
| 0.08 | 22 | 18 / 19 | 4 / 3 | -0.0591 | -0.0186 |
| 0.06 | 22 | 19 / 20 | 3 / 2 | -0.0382 | +0.0023 |

The guard almost never binds at decision time. When it does, the replacement re-opens one step later
and the same strands recur. The 0.06 row improves only by re-timing one or two openings, in-sample,
n=22, within noise. Replay parity is imperfect: there is no post-only reject model, so 1910z replays
a rejected 0.85 bid as a strand. Replay arms are therefore not promotable.

Economics: at live qty 0.07-0.10 a pair earns +$0.003-0.006 and a strand loses $0.025-0.035, so the
break-even strand rate is about 12-14%. Observed strand rates: 21% (12-04), 16.7% (16:30Z), 8%
(18:45Z). With 12 windows per campaign the binomial sd is about 10 pp, so a 12% rate cannot be told
from a 17% one: **one campaign cannot validate any opening rule.**

## PRE-REGISTERED HOLDOUT TEST (frozen before reading btc5m-ww-20261208-2105z)

Holdout: campaign 2105z-2200z, first opening legs that filled. Data read is STEP and settlement
lines only.

- **H1 (owner candidate, FV-edge side selection):** flag an opening if `p_side - placed_price >= 0.05`
  at the placing step. PASS iff the strand rate among flagged openings is below the rate among
  unflagged ones AND dropping the flagged openings raises settled net per available window.
  Prediction (from points 2-3): FAIL, no separation.
- **H2 (disagreement guard):** flag if `|p_up - (bid+ask)/2| > 0.08` at the placing step. Same PASS
  rule. Prediction: binds on at most 1 window, no separation.
- Baseline record: strand rate, settled net per window, pair count.

No candidate is promoted on either outcome unless it passes this holdout and a fresh one.

## HOLDOUT RESULT (read after freeze f2295f10, 21:46Z; windows 2105z-2140z settled, 2145z+ not yet)

Settled net, 8 windows: +0.0003 total (7 pairs +0.0028..+0.0045; 1 strand, 2110z, -0.0238). Strand
rate 1/8 = 12.5%.

- The 2110z strand opened UP 0.33/0.34 with edge 0.046/0.020 and disagreement 0.041/0.005. **Neither
  H1 nor H2 flags it.**
- H1 (edge >= 0.05) flags placements in 2105z, 2115z, 2125z, 2130z and 2140z. All five windows paired.
  Dropping them removes only pair margin: **FAIL** (as predicted).
- H2 (disagreement > 0.08) flags one placement (2125z, 0.137), and that window paired: **FAIL** (as
  predicted).

## Blocker

No observable available before the fill separates strands from pairs, across 12-04, 12-08 16:30Z,
18:45Z or the 2105Z holdout. The strand outcome is set by the price path *after* the fill. A pair
cap of 0.96 needs a favourable move that the market does not provide in about 8-21% of windows. An
opening-selection rule cannot be supported on this evidence, and running another identical campaign
will not change that (binomial sd about 10 pp per 12 windows).
