# BTC5m: marginal economics of a first leg taken from a held lock (2026-12-08)

**Status: offline analysis of existing recordings and our own venue-confirmed
fills. No new shadow or live campaign, nothing deployed or armed, no approval
sought.** Owner direction: issue #251, 14:54Z (evaluate before promoting
`a0bda585`). Counts over actual fills carry their settled outcome. Every
"replay" figure is a subset-replay counterfactual and is never a realized
result. Nothing here is a proven rule.

## Verdict

**A bounded live comparison of the accumulate-pairs flag is not justified
now.** No approval package (`deploy/BTC5M_ACCUMULATE_COMPARISON_1.md`) is
written. Reasons, each measured below:

1. We already hold 421 actual fills of exactly this kind (a leg that lowered
   a held lock) in 119 live windows. They completed at a pair cost <= 0.96 in
   34.7% of cases, left a stranded part in 18.3%, and the stranded parts
   settled worthless 91% of the time. Their net was **-$0.32** (95% interval
   -$0.61 to -$0.02), negative in all four chronological blocks.
2. The bounds that distinguish `a0bda585` from the earlier trajectory dip do
   not select among those fills. With the Win-Win step off it would have
   admitted 242 of the 245 audit fills (all 204 `TRAJECTORY_ADD`). The reach
   gate at its default refused none.
3. A bounded campaign cannot measure the effect. The estimated difference is
   about -$0.002 per window against a per-window noise of about $0.016. 24
   windows per arm gives a 95% half-width of $0.009 per window; resolving
   $0.002 needs about 1,260 windows per arm.

So a live A/B of this variant would repeat an experiment whose answer is
already in our own fills, without a new hypothesis, and could not distinguish
the result from noise at any size that deserves the word bounded.

## Data

| Set | Source (commit) | Live windows | Fills |
|---|---|---|---|
| A | `reports/evidence/residual_paths_20261205/` (`d4095a413`) | 131, 2026-11-21 .. 12-05 16:55Z | 1,129 |
| B | `reports/evidence/navd_ab_20261205/frozen_eval/` (`641ec7b32`) | 24, 12-05 22:00-23:55Z | 133 |

- 155 windows, 154 with fills, 1,262 venue-confirmed fills, settled total
  -$0.3688 (0 settled mismatches in either source set).
- Each fill carries the sizing path that placed its order and maps to the
  lane's own STEP record (best UP bid/ask, model `p_up`, time in window).
- **The 2026-12-05 audit reproduces exactly:** on its 93 windows, 245 fills
  lowered a held lock and 204 of them were `TRAJECTORY_ADD`; the
  lock-preserving subset replay gives losing windows 52 -> 15 and loss sum
  -0.98 -> -0.52.
- The other 62 windows (FRESH 14, AB 24, NAVD 24) were not in that audit and
  add 176 such fills. No fill-level set after 12-05 23:55Z was found in the
  repository, and later campaigns ran with lock preserve on, so they contain
  few or no legs of this kind.
- Reproduce: `marginal_economics.py` beside this file (usage in its header);
  full output in `MARGINAL_ECONOMICS_RESULT.txt`.

**Unit of analysis.** A "leg" is an actual fill that lowered the worst
settlement outcome while that outcome was >= 0 and inventory was held. Its
completion is read from our own later fills on the other side, first in
first out. Its value is the pair margin (1 - leg price - completing price) on
the part that was completed plus the settlement result on the part that
never was. These values are exact for the fills as they happened.

## 1. Completion probability (actual fills)

| | Legs | Fully completed | Completed, pair <= 0.96 | Quantity matched |
|---|---|---|---|---|
| All | 421 | 344 (81.7%) | **146 (34.7%, 95% 30.3-39.3)** | 71.8% |
| Audit 93 windows | 245 | 79.6% | 33.9% | 73.2% |
| FRESH | 64 | 85.9% | 40.6% | 74.4% |
| AB | 69 | 82.6% | 36.2% | 63.8% |
| NAVD | 43 | 86.0% | 27.9% | 74.7% |

- Pair cost of the matched part: median 0.97 (quartiles 0.93 / 0.99). 45%
  at <= 0.96, 38% between 0.96 and 1.00, **16% above 1.00**.
- Time from the leg's fill to full completion: median 11 s, 90th percentile
  47 s. A leg that has not completed inside a minute mostly never does.
- The worst outcome returned to at least its pre-leg level later in the
  window for 304 of 421 legs (72.2%).

**Conditional on the state when the order was placed** (417 legs with a
book):

| State | Legs | Completed | Pair <= 0.96 | Stranded legs | Value per contract |
|---|---|---|---|---|---|
| Spread 1 tick (= reach 3) | 325 | 84.6% | 34.8% | 50 | -0.7c |
| Spread 2 ticks (= reach 2) | 86 | 74.4% | 34.9% | 22 | **-5.7c** |
| Spread >= 3 ticks | 6 | 83.3% | 50.0% | 1 | +0.1c |
| 240-300 s left | 124 | 90.3% | 35.5% | 12 | -1.3c |
| 180-240 s left | 135 | 87.4% | 32.6% | 17 | -1.9c |
| 120-180 s left | 88 | 76.1% | 34.1% | 21 | -2.4c |
| 60-120 s left | 52 | 69.2% | 44.2% | 16 | -0.1c |
| < 60 s left | 18 | 61.1% | 27.8% | 7 | -4.1c |
| Model below price by >= 0.05 | 131 | 92.4% | 37.4% | 10 | -0.7c |
| Model within 0.05 below price | 77 | 88.3% | 36.4% | 9 | -0.7c |
| Model 0 to 0.02 above price | 36 | 77.8% | 30.6% | 8 | -3.5c |
| Model 0.02 to 0.05 above (Win-Win passes) | 47 | 87.2% | 34.0% | 6 | -1.0c |
| Model > 0.05 above (Win-Win passes) | 125 | **68.0%** | 32.8% | **40** | -2.5c |
| Leg price < 0.20 | 36 | 33.3% | 19.4% | 24 | -0.9c |
| Leg price 0.20-0.40 | 87 | 71.3% | 29.9% | 25 | -5.6c |
| Leg price 0.40-0.60 | 141 | 86.5% | 41.8% | 19 | -0.8c |
| Leg price 0.60-0.80 | 106 | 93.4% | 37.7% | 7 | +0.7c |
| Leg price >= 0.80 | 51 | 96.1% | 27.5% | 2 | +0.9c |
| Side UP | 270 | 84.4% | 38.9% | 42 | -1.1c |
| Side DOWN | 151 | 76.8% | 27.2% | 35 | -3.0c |

What this shows:

- **Reach ticks carries no information beyond the spread.** The leg rests at
  its own bid, so partner bid minus the capped completion price is
  `4 - spread` (416 of 417 legs). Reach 3 means a 1-tick spread; reach 2
  means a 2-tick spread. The default (3) admits every book; a setting of 2
  would refuse the tight books and keep the 2-tick ones, which are the worse
  group. Checked against the function itself: at reach 2 a 1-tick book
  returns `ACCUMULATE_COMPLETION_NOT_REACHABLE` and every wider book sizes.
- **Completion falls with time left**, from 90% to 61%, as expected. The
  share completing at <= 0.96 does not improve with more time.
- **The Win-Win fair-band test selects the legs that strand most.** A leg
  passes when the model is more than 0.02 above its price, i.e. when the
  book has moved against the model. Those legs completed 73% of the time
  against 88% for the legs it refuses, and hold 46 of the 77 strands.
- **Cheap legs strand; dear legs complete.** Below 0.40: 49 strands in 123
  legs. At or above 0.60: 9 in 157. This is a cell read off the table after
  the fact, not a tested rule (see the last section).

## 2. Stranded loss when the leg does not complete (settled)

- 77 of 421 legs (18.3%) kept a stranded part: 5.03 of 17.83 contracts
  (28.2%).
- **Settled: -$0.7616.** The stranded side won 7 times in 77 (9.1%).
- Per stranded leg: mean -$0.0099, median -$0.0126, 10th percentile
  -$0.0192, 90th -$0.0010, worst -$0.0200, best +$0.0228.
- 70 losers sum to -$0.8078 (mean -$0.0115); 7 winners sum to +$0.0462.
- Mean stranded price 0.177. The leg was bought, the price kept falling, the
  partner never came back to a completable price.
- By block, stranded legs won 14.0% (audit), 0% (FRESH), 0% (AB), 0% (NAVD).
- Per contract: **a stranded contract lost 15.1c; a matched contract earned
  3.4c.** Break-even is a stranded share of about 18.5% of contracts. The
  actual share was 28.2%.

## 3. Fees

- Venue fees recorded on all 155 windows: **$0.0000**, fees-complete flag
  true on every window, including 64 taker fills. 4 of the 421 legs were
  taker fills.
- The modelled taker fee is `0.095 * p * (1 - p)` per contract: 2.4c per
  contract at 0.50, i.e. $0.0024 on a 0.10-contract clip. The venue rounds a
  fill's fee to the cent, which is why none was charged at this size.
- Maker fee 0. No rebate or reward is assumed or counted anywhere here.
- So fees are not what decides this at the current clip. They would matter
  at larger size: 2.4c is most of the 3.4c average matched margin.

## 4. Incremental settled net versus the lock-preserving baseline

**Per leg, actual fills (no replay):**

| Block | Legs | Windows | Matched | Stranded | Net | Per leg | 95% interval of net |
|---|---|---|---|---|---|---|---|
| All | 421 | 119 | +0.4379 | -0.7616 | **-0.3237** | -$0.00077 | -0.610 to -0.024 |
| Audit 93 | 245 | 69 | +0.3148 | -0.4650 | -0.1502 | -$0.00061 | -0.369 to +0.082 |
| FRESH | 64 | 14 | +0.0799 | -0.0917 | -0.0118 | -$0.00018 | -0.119 to +0.125 |
| AB | 69 | 19 | +0.0327 | -0.1304 | -0.0977 | -$0.00142 | -0.199 to +0.015 |
| NAVD | 43 | 17 | +0.0105 | -0.0745 | -0.0640 | -$0.00149 | -0.154 to +0.017 |

Intervals are a window-cluster bootstrap. Per contract the net is -1.8c.

**Per window, subset replay** (154 windows; fills are only dropped or
truncated, never added). `lockkeep` is the 12-05 audit's rule. `acc` adds
the `a0bda585` allowance on top of it: from a held lock one maker leg,
truncated to the clip bound, allowance $0.05, reach 3, unmatched cap $0.10,
then only fills that do not lower the worst outcome.

| Policy | Settled (replay) | Losing windows | Loss sum | Worst window |
|---|---|---|---|---|
| Actual | -0.3688 | 87 | -1.4238 | -0.0530 |
| Lock-preserving baseline | -0.1091 | 23 | -0.6750 | -0.0509 |
| Accumulate, Win-Win step off | -0.4158 | 83 | -1.2261 | -0.0509 |
| Accumulate, one leg at a time | -0.4064 | 83 | -1.2261 | -0.0509 |
| Accumulate + Win-Win band | -0.3123 | 83 | -1.1287 | -0.0509 |
| Accumulate + Win-Win band, one leg at a time | -0.2657 | 79 | -1.1040 | -0.0509 |

| Accumulate minus baseline | Legs | Delta | Per window | t | 95% interval of delta | Per leg | Windows better / worse |
|---|---|---|---|---|---|---|---|
| Win-Win off | 397 | **-0.3067** | -$0.00199 | -2.36 | -0.553 to -0.047 | -$0.00077 | 44 / 75 |
| Win-Win off, one leg at a time | 390 | -0.2973 | -$0.00193 | -2.28 | -0.545 to -0.036 | -$0.00076 | 44 / 75 |
| Win-Win band | 253 | -0.2032 | -$0.00132 | -1.48 | -0.458 to +0.078 | -$0.00080 | 40 / 70 |
| Win-Win band, one leg at a time | 242 | -0.1566 | -$0.00102 | -1.12 | -0.414 to +0.130 | -$0.00065 | 42 / 69 |

By block, Win-Win off: audit 93 windows -0.1555 (interval -0.352 to +0.052);
the 62 later windows -0.1512 (-0.300 to +0.002). The largest single-window
loss against the baseline was $0.023.

**Honest uncertainty.**

- The sign is negative in every block and for every variant. The size is
  about -$0.001 to -$0.002 per window, -$0.0007 per leg.
- Only the pooled Win-Win-off comparison has an interval that excludes
  zero, and only just. With the Win-Win band the interval includes zero. I
  ran several variants, so a t of -2.3 is not strong evidence of harm. It is
  no evidence at all of benefit.
- The 12-05 audit's statement (removing these fills cut losing windows
  sharply while the net change was not distinguishable from zero) still
  holds on its own 93 windows. Adding 62 later windows tightens it toward
  slightly negative.
- Economically the whole effect is small: $0.31 over 154 windows at this
  clip. What is large is the change in shape: losing windows 23 -> 83.
- Limits of a subset replay: it cannot add the completions a different
  policy would have placed, it keeps our historical prices and queue
  position, and the historical controller is not the current one (see
  below). It is our own execution, which is why it is used instead of an
  offline simulator that failed parity with live.

## How `a0bda585` would have filtered the historical lock-breaking fills

Judged on the actual state each order was placed in (allowance $0.05, reach
3, clip $0.05):

| Set | Win-Win step | Admitted | Refused, and why |
|---|---|---|---|
| Audit, 245 (204 `TRAJECTORY_ADD`) | off | **242** (all 204) | 3: no placement book (venue-final fills) |
| Audit, 245 | on | 105 (87 of 204) | 137 fair band, 3 no book |
| All, 421 (364 `TRAJECTORY_ADD`) | off | 417 (all 364) | 4 no book |
| All, 421 | on | 172 (143 of 364) | 244 fair band, 4 no book, 1 no model |

Settled outcome of each group, audit set:

| Group | Legs | Completed | Pair <= 0.96 | Stranded legs | Stranded settled | Net | Per contract |
|---|---|---|---|---|---|---|---|
| Admitted, Win-Win off | 242 | 80.6% | 34.3% | 47 | -0.4446 | -0.1298 | -1.3c |
| Admitted, Win-Win on | 105 | 72.4% | 35.2% | 29 | -0.3264 | -0.0776 | -1.4c |
| Refused by the fair band | 140 | 85.0% | 32.9% | 21 | -0.1386 | -0.0726 | -1.5c |

On all 421: admitted with Win-Win on 172 legs, 73.3% completed, 46
stranded, net -0.2105 (-2.2c per contract); refused 249 legs, 87.6%
completed, net -0.1132 (-1.4c).

- **Reach gate:** refused 0 fills.
- **Clip bound:** truncates 23 of the 242 (43 of 417); refuses none.
- **Allowance:** no historical leg dropped the lock by more than $0.05, so
  it refuses none.
- **Unmatched and window-loss caps:** already in force then.
- **Win-Win fair band:** the only test that removes a material number, and
  the group it keeps did no better (audit) or worse (all) than the group it
  removes.

So the differences between this variant and the 12-03 trajectory dip do not
change which fills are taken, and where the Win-Win step does, it does not
improve the outcome.

## One-leg lifecycle and selective completion without forced hedging

**One leg per cycle.** 360 of the 421 legs were the first of a cycle (no
earlier leg still open); 61 were stacked on an open one.

| | Legs | Completed | Pair <= 0.96 | Stranded | Net | Per contract |
|---|---|---|---|---|---|---|
| First leg of a cycle | 360 | 82.2% | 33.3% | 64 | **-0.3294** | -2.1c |
| Stacked on an open leg | 61 | 78.7% | 42.6% | 13 | +0.0057 | +0.3c |

The loss is in the first legs. Restricting to one leg per cycle removes the
part that was not losing, and the replay shows the same: -0.2973 against
-0.3067.

**Selective taker completion, stranded legs not force-crossed.**

- *Actual:* campaigns from 2026-12-04 14:05Z ran with taker completion
  (64 taker fills in 122 windows). Their legs: 365, of which **66 stranded
  (18.1%)**, net -0.2635. Earlier campaigns without it: 56 legs, 11 stranded
  (19.6%). Having taker completion live did not reduce stranding.
- *Inferred (adds fills; ~5 s STEP books, no latency; not a result):* cross
  the partner's ask the first time `leg + ask + fee <= 0.99`. That would
  have applied to 91 legs, 67 of which end worse than they actually did
  because they give up a cheaper maker completion that arrived seconds
  later. Net -0.3237 -> -0.1673, still negative. 57 legs stay stranded: the
  partner's ask never came back inside 0.99.
- Force-crossing those 57 would lock a loss on every contract by
  construction, which is why it is excluded.

## Secondary evidence: the public recorder quote series

`MISSED_ACCUMULATION.md` section 4 counted, on one window, first legs
resting at the bid and treated a later "ask at or through our price" as a
fill. It found 55% to 65% of filled first legs completing at <= 0.96 (30 of
55 on the lane's steps, 104 of 161 on the recorder).

On our own fills the same quantity is **34.7%** (146 of 421). Fill inference
from quotes roughly doubles the completion rate, and its two samplings
already disagreed with each other. Its limits stand: no trade prints, no
queue position, no size at our price, unobserved path between snapshots. It
is not used for any number above.

## Defect found and fixed (flag stays default OFF)

`_accumulate_pairs_active` granted the allowance whenever the worst outcome
was >= 0. A lock larger than one leg's cost therefore allowed a second leg
from the already-lowered level: +0.06 -> +0.01 -> -0.04 with a $0.05
allowance, i.e. $0.10 below the lock that was held, against the stated "one
maker leg, at most the allowance below the held lock". Still inside the
unmatched and window-loss caps, and rare (7 of 397 replayed legs), but not
what the flag documents.

Fix: while the two sides differ by a tradable quantity the allowance is 0,
so only completion is sized until the pair is closed. An unreadable minimum
quantity reads as "a leg is open". Two tests added in
`tests/test_l5_btc5m_accumulate_pairs.py`; the flag-off golden digests are
unchanged (byte-identical off).

Not changed, reported as design limits: the reach gate (a spread test, not
a reachability test) and the Win-Win band's selection of fading legs. Fixing
either is a new design, not a defect repair.

## What evidence would change the verdict

1. **A state variable, fixed in advance, under which stranded contracts are
   below about 18% of leg contracts** at the same margins, shown on our own
   fills that were not used to choose it. Break-even is 18.5%; the actual
   figure is 28.2%.
2. **Candidate, not established: favourite-side legs only (leg price >=
   0.60).** 157 legs, 94% completed, 9 stranded, net +$0.027. Per block the
   net per contract is +0.4c, +2.6c, +3.5c, -1.8c. In replay against the
   baseline: +$0.030 over 154 windows, interval -0.152 to +0.218, t +0.32.
   It was read off a five-bucket table after the fact, and the 12-05
   residual-path study found price level did not separate bad extending
   buys. It is a hypothesis for a pre-registered check, nothing more. It
   would also be a code change, since `a0bda585` has no such gate.
3. **No holdout exists for it.** Lock preserve has been on since, so no new
   legs of this kind are being produced. New evidence can only come from
   live legs, and that is the owner's decision, not a recommendation here.
4. **If a live test were ever approved for a new hypothesis, settled P&L per
   window is the wrong endpoint at this clip.** It needs about 1,260 windows
   per arm for $0.0018, or 315 for $0.0036 (the gain of one extra 0.96 pair
   per window). The measurable endpoint is the mechanism: the stranded share
   of leg contracts and the rate of completion at <= 0.96. Roughly 115 legs
   separate a 9% stranding rate from the historical 18%.

## Verified / inferred / not established

- **Verified (own fills, settled, and code):** the 245 / 204 reproduction
  and the audit's 52 -> 15; every count, rate, settled sum and per-leg value
  in sections 1 to 4; zero recorded venue fees; reach = 4 - spread, in data
  and in the function; the two-leg defect and its fix; which historical
  fills the variant's static tests admit; taker completion was live in the
  later campaigns and stranding was unchanged.
- **Inferred:** every subset-replay total and delta; the clip truncation and
  one-leg-at-a-time replays; the taker-completion counterfactual; the
  Win-Win admission test, which uses `p_up +/- 0.02` at the fill price and
  omits the step's two-tick repricing; the sample sizes, which assume
  per-window noise like the historical one.
- **Not established:** that any variant of a leg from a lock has positive
  settled value; that the >= 0.60 cell is more than a post-hoc pattern; how
  the current release (Win-Win 0.95 opening pairs, venue-authoritative
  reader) would differ from the historical controller, which produced these
  fills with locks, clip sizes and completion pricing of its own; any fill,
  completion or P&L from quote series.

## Decision record

- (a) Running state: not read or changed by this work. No Railway call was
  made.
- (b) New evidence: 421 actual legs from a held lock with settled outcomes
  (176 beyond the 12-05 audit), conditioned on entry state.
- (c) P&L status: settled for the per-leg figures; replay (counterfactual)
  for the per-window comparison. Nothing realized is claimed for the flag.
- (d) Bottleneck: no entry-state variable that keeps stranded contracts
  under the 18.5% break-even.
- (e) Next action: none on this flag. Keep `L5_BTC5M_ACCUMULATE_PAIRS` off.
- (f) Cost / deployments: none.
- (g) Owner authorization: not requested.
