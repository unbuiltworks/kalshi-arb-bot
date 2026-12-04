# BTC5m escape hatch for deteriorating positions — 48 live windows (2026-12-04)

**Status:** read-only study. Nothing was deployed, armed or restarted, and no capital or limit was changed.

**Labels:** everything here is a counterfactual on recorded books and fills, plus actual settlement. **Nothing is realized.**

**Tools:** `scripts/l5_btc5m_escape_hatch.py` for the main study. `scripts/l5_btc5m_close_audit/escape_hatch_significance.py` for the significance test, the maker form and the pair-cap blocking count.

**Data**
- 46 of 48 windows reproduce their settled result from fills. The exceptions are 1515z and 1955z, which are interruption windows.
- 1,376 decision points: every step at or after the first fill and before 270 s, the point at which the live controller stops entering.

## 1. Setup

At each decision point, five alternatives are priced from the inventory our fills had built by then and the recorded decision book:

| | Alternative | Executable form |
|---|---|---|
| A | Hold | — |
| B | Accumulate the current favourite (mid > 0.5) | taker buy at its offer |
| C | Average down on the first-fill side, only while its price is below its average cost | taker buy at its offer |
| D | Buy whichever side most raises the whole-position worst case, with **no** `0.96 − held avg` pair cap | taker buy at its offer |
| E | Reduce: sell the unmatched heavy side | taker sell at its bid |

"Executable" means all of the following:
- within 0.75 × displayed depth;
- one order ≤ $0.10 (the live taker cap);
- fee 0.11·p·(1−p) (the live floor);
- the live window caps still hold afterwards: side $0.30, aggregate $0.55, worst-case loss $0.20.

Two sizings are used:
- **FIXED:** the live clip, $0.05 / price.
- **DYNAMIC:** the quantity that maximises the post-trade worst case. If no quantity improves it, the alternative is not available.

For every alternative the script records qty, price, fee, notional, depth, total inventory cost, both settlement payoffs, EV at the step's mid, worst case, and the remaining side, aggregate and loss room.

Outcomes are measured two ways:
- **add-on:** the action, followed by everything the controller actually did. First-order: later fills are held fixed.
- **freeze:** the action, then stop.

**Real-time** means a trigger computed only from the state at that step.
**Hindsight** means the best action per window chosen knowing the winner.

## 2. Reduce = buy the other side (E ≡ D)

Selling q of UP at bid b and buying q of DOWN at 1 − b give identical payoffs. The taker fee p(1−p) is symmetric. Over all 1,376 states the maximum payoff difference is **0**.

The venue nets the two tokens: a matched pair reads as zero, and the 1825z reconcile shows `realized`. So on this market an "early position reduction" *is* a completion priced at the market. The question "reduce or expensive completion?" is therefore really "complete at the market, or only at `0.96 − held avg`?".

## 3. Every decision point (mean per decision; Δ vs holding at that point)

Each cell is add-on Δsettled / real-time ΔEV at mid / Δworst case.

| Sizing | Alternative | All (n) | Winners | Losers | Runaway (5) | Favourite later lost |
|---|---|---|---|---|---|---|
| FIXED | B favourite | −0.0029 / −0.0016 / **−0.0189** (1357) | −0.0156 / −0.0017 / −0.0291 | +0.0047 / −0.0015 / −0.0129 | +0.0085 / −0.0011 / +0.0083 | **−0.0482** / −0.0021 / −0.0279 |
| DYNAMIC | B favourite | +0.0001 / −0.0010 / +0.0085 (920) | −0.0172 | +0.0061 | +0.0114 | −0.0346 |
| FIXED | C average down | **−0.0311** / −0.0068 / **−0.0504** (752) | +0.0040 | −0.0429 | −0.0538 | +0.0518 |
| DYNAMIC | C average down | −0.0027 / −0.0011 / +0.0191 (43) | −0.0073 | +0.0105 | — | +0.0013 |
| DYNAMIC | D improve ≡ E reduce | +0.0006 / −0.0010 / +0.0107 (1122) | −0.0111 | +0.0063 | +0.0115 | −0.0165 |

Readings:
- The favourite later lost at **25%** of decision points (349 of 1,376).
- Fixed-size favourite accumulation worsens the worst case on average and loses −0.048 per decision when the favourite reverses. **Chasing the favourite at fixed size is rejected.**
- Fixed averaging down is the worst alternative everywhere. This confirms the `HEAVY_SIDE_BELOW_COST` stop. Dynamic C almost never exists (43 points), because averaging down rarely improves the worst case.
- Every taker action has a **negative real-time EV at mid** (spread plus fee). Dynamic favourite accumulation helps only when the favourite *is* the light side, and then it is the same trade as D.

## 4. Real-time triggers: act once at the first trigger point

Σ over the windows where the trigger fires; Δ is measured against the actual outcome.

### Trigger: whole-position mark ≤ −0.01

Fires in 19 windows: 5 winners, all 5 runaways.

| Alternative | Mode | Winners | Losers | Runaway | Favourite reversal | 1505z | 1800z | ΔEV at mid | Δworst |
|---|---|---|---|---|---|---|---|---|---|
| A hold | freeze | −0.1705 | 0 | 0 | +0.007 | −0.121 | −0.050 | 0 | 0 |
| B fixed | add-on | −0.029 | +0.118 | +0.095 | −0.096 | +0.025 | +0.064 | −0.024 | +0.139 |
| C fixed | add-on | −0.075 | **−0.478** | −0.259 | +0.080 | −0.286 | −0.267 | −0.081 | **−0.683** |
| **D ≡ E dynamic** | add-on | **−0.011** | **+0.133** | +0.111 | −0.094 | **+0.050** | **+0.072** | −0.028 | **+0.252** |
| D ≡ E dynamic | freeze | −0.182 | +0.133 | +0.111 | −0.087 | −0.071 | +0.023 | −0.028 | +0.252 |

### Trigger: single leg and own-side markout ≤ −0.05

Fires in 14 windows: 5 winners, 5 runaways.

| Alternative | Mode | Winners | Losers | 1505z | 1800z | ΔEV | Δworst |
|---|---|---|---|---|---|---|---|
| B fixed | add-on | +0.074 | −0.031 | +0.064 | −0.021 | −0.032 | −0.046 |
| B dynamic | add-on | +0.031 | +0.113 | +0.082 | +0.062 | −0.022 | +0.234 |
| **D ≡ E dynamic** | add-on | −0.009 | +0.198 | +0.077 | +0.113 | −0.034 | +0.430 |
| D ≡ E dynamic | freeze | −0.181 | +0.167 | −0.046 | +0.033 | −0.034 | +0.430 |

### Is the D ≡ E add-on gain real?

The realized result is positive in both campaigns at all six triggers tested. However, at the market's own probabilities the hedge **costs** money: it pays spread plus fee. Simulating outcomes at the trigger-time mid, 20,000 times:

| Trigger | Windows | Observed Δ | Expected at mid | Simulated 5–95% | P(sim ≥ observed) |
|---|---|---|---|---|---|
| mark ≤ −0.005 | 30 | +0.084 | −0.044 | [−0.296, +0.194] | 0.21 |
| mark ≤ −0.01 | 19 | +0.122 | −0.028 | [−0.248, +0.162] | 0.12 |
| mark ≤ −0.02 | 5 | +0.077 | −0.009 | [−0.163, +0.077] | 0.30 |
| single & markout ≤ −0.03 | 16 | +0.199 | −0.040 | [−0.291, +0.209] | 0.07 |
| single & markout ≤ −0.05 | 14 | +0.190 | −0.034 | [−0.280, +0.200] | 0.07 |
| single & markout ≤ −0.08 | 12 | +0.167 | −0.029 | [−0.244, +0.177] | 0.09 |

The six triggers overlap heavily (the same windows), so they are not independent confirmations.

The gain exists only if the deteriorating side wins less often than its mid says. Calibration at the mark ≤ −0.01 point: the first-fill side won 2 times against 3.98 implied (1505z) and 4 against 4.72 (1800z). That is the same direction as the entry adverse selection found earlier (first-fill side 17/43 vs 21.6), but **not significant**.

**Maker form** (rest the hedge at the light side's own bid; fills if its offer trades down to it within 30 s):

| Trigger | Filled | Winners filled | Observed Δ | 1505z / 1800z | Expected at mid | P |
|---|---|---|---|---|---|---|
| mark ≤ −0.01 | 13/19 | **5/5** | +0.101 | +0.022 / +0.079 | +0.005 | 0.23 |
| single & markout ≤ −0.05 | 8/14 | 2/5 | +0.093 | +0.007 / +0.086 | +0.003 | 0.26 |

The maker version saves spread, but it fills preferentially when the heavy side recovers: all 5 winners filled at mark ≤ −0.01. This is the same adverse fill selection that decided D′ under the queue-aware model.

## 5. The five runaway losses at their first mark ≤ −0.01 point (dynamic D ≡ E)

| Window | t | Hold: payoff UP / DOWN, worst | Action | Qty @ px | Fee | Depth | After: payoffs (flat) | Loss room left | Actual |
|---|---|---|---|---|---|---|---|---|---|
| 1545z | 44 s | +0.025 / −0.045 | buy DOWN ≡ sell UP | 0.07 @ 0.56 | 0.0019 | 566 | −0.0159 / −0.0159 | 0.184 | −0.0448 |
| 1550z | 39 s | −0.046 / +0.044 | buy UP ≡ sell DOWN | 0.09 @ 0.64 | 0.0023 | 76 | −0.0158 / −0.0158 | 0.184 | −0.0459 |
| 1620z | 25 s | +0.043 / −0.047 | buy DOWN ≡ sell UP | 0.09 @ 0.76 | 0.0018 | 8 | −0.0270 / −0.0270 | 0.173 | −0.0468 |
| 1630z | 73 s | +0.045 / −0.025 | buy DOWN ≡ sell UP | 0.07 @ 0.80 | 0.0012 | 106 | −0.0124 / −0.0124 | 0.188 | −0.0252 |
| 1915z | 26 s | +0.047 / −0.033 | buy DOWN ≡ sell UP | 0.08 @ 0.74 | 0.0017 | 1056 | −0.0137 / −0.0137 | 0.186 | −0.0328 |

Each hedge flattens the position and locks roughly a third to a half of the eventual loss. In every case the controller refused the trade only because of the `0.96 − held avg` pair rule, not because of capital, depth or caps. Fixed averaging down at the same points would have deepened every loss, to between −0.078 and −0.101.

**Hindsight is not a policy.** The best single action per window with the winner known adds +1.70 over winners and +1.36 over losers, mostly favourite buys and averaging down picked after the fact. None of it is identifiable in real time; the real-time triggers above are the honest comparison.

## 6. Answers

1. **Do we commit too much budget to initial orders?** No.
   - The first fill costs a median of **$0.044–0.046, about 22% of the $0.20 loss cap**, in every group.
   - In runaways the loss *is* that first fill: nothing more was bought by 30 s.
   - The earlier test of a smaller uniform entry helped 1505z and hurt 1800z.
2. **Would reserving capital for recovery help?** It would change nothing.
   - At the first deterioration point the median room left is **loss 0.155–0.186, aggregate 0.41–0.51**.
   - Capital never bound a recovery; the binding rule did.
3. **Do sunk-cost restrictions freeze the controller?** Yes, the pair rule does; the below-cost stop does not.
   - Of 1,122 decision points where a whole-position-improving buy was executable, the `0.96 − held avg` pair cap blocked **1,008**: 732 of 753 in losing windows and 276 of 369 in winning windows.
   - That freeze is what keeps a runaway single-leg open.
   - The other sunk-cost rule, `HEAVY_SIDE_BELOW_COST`, is **validated**: averaging down is the worst alternative everywhere.
4. **Can recovery orders be sized dynamically?** Yes, and dynamic sizing dominates fixed.
   - Sized to maximise the worst case (median 0.04, p90 0.09 shares), the recovery never worsens the worst case.
   - The fixed clip applied to the favourite worsens it by −0.019 per decision.
5. **Does early reduction beat holding or expensive completion?**
   - Reduction *is* market-priced completion (§2), so the real choice is hedge-then-continue versus hold.
   - Hedge-then-continue improves the worst case by +0.08 to +0.52 depending on the trigger, and was realized-positive in both campaigns. Its expected cost at mid is −0.0015 to −0.0025 per triggered window, and the realized gain is **not distinguishable from luck** (P = 0.07–0.30).
   - **Exit-and-stop is clearly worse.** Freeze variants cost winners −0.15 to −0.21, because winners recover after deteriorating.

## 7. Decision

**No controller behaviour change. Nothing here meets the evidence standard on expectation.**

The loss-limiting hedge (D ≡ E, dynamically sized, as an add-on) is a genuine new hypothesis:
- D′ and every earlier variant required a lock (worst after ≥ 0), which runaways never offer.
- Its mechanical worst-case benefit is certain.
- Its expectancy is unproven.

Enabling it would also relax the spring-discipline `≤ 0.96` pair rule for loss-limiting completions. That is a limit change and needs your authorization.

**Pre-registered for the next campaign; no shadow experiment or code change needed.** The trigger is "mark ≤ −0.01, dynamic D ≡ E add-on". The next campaign's STEP and SESSION_REPORT logs feed this script unchanged.

Detecting the observed effect (+0.15 over expectation per 19 triggered windows) at about 2σ needs roughly **53 triggered windows**. At this trigger rate that is about **130 windows**, around 11 hours of campaign time.

Rejected on this evidence:
- fixed-size favourite accumulation;
- any averaging down;
- exit-and-stop;
- a capital reserve;
- a smaller entry clip.
