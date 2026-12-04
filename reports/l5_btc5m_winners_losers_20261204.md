# BTC5m WINNERS vs LOSERS — all 48 windows (campaigns 1505z and 1800z, 2026-12-04)

**Status.** Read-only analysis of existing evidence. Nothing was deployed, armed or restarted, and no limit or capital changed. Everything below is a counterfactual on recorded fills and books; **nothing here is realized.**

**Tools**

- `scripts/l5_btc5m_winners_losers.py` builds the feature table, the A–E classes, the entry and accumulation rule tests, the permutation null, and the lock episodes.
- `scripts/l5_btc5m_close_audit/breaks_and_hedge.py` runs the break-level features, the trend gate and the stop-hedge.

**Data**

- Steps: `L5_BTC5M_STEP` records.
- Orders: the venue `SESSION_REPORT`, with sub-second insert, fill and cancel times.
- Settled values: campaign metrics.
- Coverage: 48/48 windows are characterised. 46/48 reproduce their settled result from fills; 1515z and 1955z do not. Counterfactual tests use those 46.

**Resolution limits**

- Books are logged once per decision step, about every 5.2 s. Price movement at **+1 s is not measurable** from retained evidence.
- Markouts at +5/+10/+15/+30 s use the first step at or after that horizon.
- No new polling was added.

## 1. Headline

| | Windows | Settled |
|---|---|---|
| Winners | 22 | +0.4045 |
| Losers | 26 | −0.4108 |

Losing windows split into three groups:

| Class | Windows | Loss | Share |
|---|---|---|---|
| **A**: single-leg runaway | 5 | −0.1955 | 48% |
| **B**: locked, then the lock was spent and never recovered | 19 | −0.1970 | 48% |
| **D**: execution/reconciliation interruption | 2 (1515z, 1955z) | −0.0183 | 4% |
| **C**: recoverable imbalance not addressed | 0 as a primary class | — | — |
| **E**: no viable recovery | 0 | — | — |

C is 0 because B takes priority. **17 of the 19 B windows also met the C test**: after the lock was spent, a fee-safe taker re-lock was executable inside depth, the $0.10 taker cap and room.

## 2. What distinguishes winners from losers

Columns: medians, AUC = P(winner > loser), and a permutation p on the median difference.

| Feature | When known | Winners | Losers | AUC | p |
|---|---|---|---|---|---|
| Entry latency (s) | pre | 24.6 | 21.5 | 0.57 | 0.52 |
| First fill price | pre | 0.525 | 0.530 | 0.50 | 0.94 |
| First fill qty | pre | 0.08 | 0.08 | 0.65 | 1.00 |
| First fill is the favourite | pre | yes | yes | 0.47 | 1.00 |
| Spread at entry | pre | 0.01 | 0.01 | 0.53 | 1.00 |
| Own-side depth at entry | pre | 292 | 362 | 0.47 | 0.63 |
| Opposite-side depth at entry | pre | 291 | 260 | 0.57 | 0.62 |
| Depth imbalance own/(own+opp) | pre | 0.41 | 0.38 | 0.45 | 0.95 |
| Entry edge vs mid | pre | +0.005 | +0.005 | 0.53 | 1.00 |
| Model p − mid | pre | −0.002 | −0.031 | 0.58 | 0.42 |
| Pre-entry step volatility | pre | 0.051 | 0.040 | 0.66 | 0.23 |
| Pre-entry own-side move | pre | +0.020 | −0.005 | 0.61 | 0.70 |
| Markout +5 s | early | −0.003 | −0.015 | 0.58 | 0.50 |
| Markout +10 s | early | −0.005 | −0.035 | 0.64 | 0.44 |
| Markout +15 s | early | +0.065 | −0.025 | 0.65 | 0.15 |
| Markout +30 s | early | +0.055 | −0.055 | 0.71 | **0.02** |
| Seconds to first opposite fill | post | 5.5 | 0.0 (same step) | 0.55 | 0.50 |
| Seconds to first opposite order | post | 1.7 | 3.8 | 0.47 | 0.36 |
| Both sides quoted simultaneously | post | 0 s | 0 s | — | by design: one outstanding order |
| Seconds with an order resting | post | 71 | 167 | 0.22 | **0.002** |
| Additions | post | 8 | 5 | 0.70 | 0.06 |
| Replenishments | post | 3.5 | 2 | 0.67 | 0.26 |
| Final pair avg cost | post | 0.940 | 0.964 | 0.34 | 0.07 |
| Final imbalance (qty) | post | 0.02 | 0.06 | 0.22 | **0.01** |
| Matched / heavy | post | 0.91 | 0.66 | 0.80 | **0.003** |
| Time locked (worst ≥ 0) | post | 58% | 12% | 0.84 | **<0.001** |
| Time with mark > 0 | post | 74% | 32% | 0.79 | **0.002** |
| Peak worst-case | post | +0.0116 | +0.0040 | 0.80 | **<0.001** |
| Side / unmatched / loss cap used | post | 36/46/23% | 30/46/23% | — | n.s. |
| BLOCKED events, post-only rejects | post | 0, 6 | 0, 3 | — | n.s., 0.05 |
| Window step volatility | post | 0.077 | 0.061 | 0.70 | **0.02** |
| Median spread / min depth | post | 0.01 / 109 | 0.01 / 181 | — | n.s. |

**No feature known before entry separates winners from losers.** Every pre-entry AUC lies between 0.45 and 0.66, and none is significant.

The separators are all post-entry:

- **Whether the position locked.** Winners were locked 58% of their in-position time; losers 12%.
- **How matched the position ended.** Matched/heavy was 0.91 for winners and 0.66 for losers.
- **Realised volatility over the window.** Volatility is what brings both sides through our bids.
- **The +30 s markout.** It is significant, but it arrives too late to size the entry.

Losers had orders resting longer: 167 s against 71 s. That is a consequence of losing, not a cause. The light-side bid is held at the 0.96 pair cap while the market moves away, and it rests unfilled.

## 3. Loser classes in detail

**A. Single-leg runaway (5 windows, −0.1955)**

| Window | Entry | +5 s markout |
|---|---|---|
| 1620z | UP 0.52 | −0.095 |
| 1550z | DOWN 0.51 | −0.075 |
| 1545z | UP 0.64 | −0.115 |
| 1915z | UP 0.41 | −0.145 |
| 1630z | UP 0.36 | −0.065 |

- In each window the first fill was picked off immediately.
- There was never an opposite fill and never an executable lock.
- Compared with every other window, A windows had *lower* pre-entry volatility (AUC 0.17) and a *negative* pre-entry own-side move (AUC 0.25). Five cases is too few to act on, and the same features failed out of sample in §5.

**B. Lock spent and not recovered (19 windows, −0.1970, median −0.0104)**

- Each window reached a small lock, median peak worst-case +0.004.
- A same-side or average-down add then took it below zero, within the $0.02 trajectory dip, and it never re-locked.
- B windows average only −0.010, which is the dip mechanism working as designed. The cost appears only when re-completion fails.

**D. Interruption (2 windows, −0.0183)**

- 1515z: 29 BLOCKED events.
- 1955z: 36 BLOCKED events, the campaign-end window.
- Neither reproduces from fills.

## 4. Was a profitable position subsequently destroyed?

Yes, and it happens equally in winners. Here a "break" is a fill that takes a locked position below zero.

| | Breaks | Windows | Re-locked | Median time of break | Median lock → after |
|---|---|---|---|---|---|
| Winners | 63 | 15 | **59 (94%)** | 102 s | +0.0054 → −0.0110 |
| Losers | 63 | 21 | **42 (67%)** | 78 s | +0.0039 → −0.0134 |

Breaking the lock to accumulate **is how winners are built**. Refusing every lock-breaking fill has these effects:

| Group | Δsettled |
|---|---|
| Winners | −0.2545 |
| Losers | +0.2614 |
| Net | ≈ +0.007, a wash |

The same rule makes 1505z worse (−0.054) and 1800z better (+0.061).

Re-lock rate by the time of the break:

| Time of break | Breaks | Re-locked |
|---|---|---|
| 0–60 s | 39 | 85% |
| 60–120 s | 47 | 81% |
| 120–180 s | 23 | 91% |
| 180–240 s | 10 | 60% |
| 240–300 s | 7 | 43% |

Refusing lock-breaking fills from T = 180 s on:

- 1505z: +0.027 settled, +0.067 worst-case.
- 1800z: −0.0065 settled, +0.0135 worst-case.
- Combined: +0.021 settled, worst-case better in both campaigns.
- Edge vs mid: +0.024 in 1505z, −0.016 in 1800z.

Only 17 breaks fall after 180 s, and 1800z disagrees on settled, so this is **a candidate, not evidence-supported**.

### Which breaks re-lock? (126 breaks)

At the break, the heavy side's 15 s mid trend separates them clearly: **+0.020 for breaks that re-locked and −0.095 for those that did not** (AUC 0.74, p = 0.003). Failed breaks were adds into a falling heavy side, which is exactly when the completion side moves away. By contrast:

- lock size, dip size and spread do not separate the two;
- role does only weakly: SAME_SIDE re-locks 83% of the time, AVG_DOWN 74%.

That signal is measured at **fill time**. Measured at **order placement**, which is when the controller decides (fill lag median 7 s), it does not generalise:

- A gate "refuse lock-breaking adds when heavy trend < thr" helps 1505z and hurts 1800z in 11 of 12 variants (lookback 10–30 s, thr 0 / −0.02 / −0.05).
- It costs winners −0.19 to −0.29.
- Edge vs mid is ≈ 0.
- The fill-time version works only because it includes the resting interval, which is the adverse selection of the maker fill itself. It cannot be known in advance.

## 5. Can the initial entry be sized dynamically on liquidity and adverse-selection risk?

**Not on this evidence.**

**Rule search.** Each rule has the form: entry k = k_hi if feature ≥ threshold, else k_lo. Variants: 11 pre-entry features × 6 (k_hi, k_lo) pairs, with the threshold fitted on one campaign and tested on the other in both directions. 6 rules improved settled and worst-case out of sample in both folds and in-sample.

**Permutation null.** Shuffling each feature across windows within its campaign, 300 times, gives a median of **7** such rules (95th percentile 11). **P(null ≥ real) = 0.68.** The survivors are what chance produces. Their edge vs mid out of sample is between −0.02 and +0.006.

**Uniform entry size.** The completion is coupled: it follows the gap.

| Entry k | Winners Δ | Losers Δ | 1505z Δsettled / Δworst | 1800z Δsettled / Δworst |
|---|---|---|---|---|
| 0 | −0.114 | +0.149 | +0.048 / +0.138 | −0.013 / −0.013 |
| 0.5 | −0.061 | +0.084 | +0.030 / +0.080 | −0.008 / −0.008 |
| 1.5 | +0.053 | −0.066 | −0.018 / −0.058 | +0.006 / +0.006 |
| 2 | +0.114 | −0.149 | −0.048 / −0.138 | +0.013 / +0.013 |
| 3 | +0.143 | −0.199 | −0.054 / −0.174 | −0.002 / −0.002 |

**Smaller entries are not uniformly better.** They help 1505z and hurt 1800z, and in winners they remove exactly the inventory the completions paired with.

The entry is adversely selected in both campaigns:

- Settle edge: −0.120 and −0.192 per share. Edge vs mid at the fill: −0.038 and −0.003.
- Calibration: our first-fill side won **17 of 43** windows against **21.6** implied by its own mid at +15 s (P ≈ 0.085). At +30 s it was 17 against 22.3 (P ≈ 0.05).

The entry still has positive value as the admission price for the pair: removing it costs winners more than it saves losers. **The selection is not predictable from pre-entry state**, so the right response is the current small clip, not a liquidity-scaled one.

## 6. Increasing accumulation as opportunities develop

The rules scale COMPLETION+OPPOSITE, REPLENISH or SAME_SIDE+AVG_DOWN, conditioned on the +5 / +10 s first-fill markout, which is known before any add.

**COMPLETION+OPPOSITE ×2 after an adverse markout**

- Settled: +0.085 in 1505z and +0.34 in 1800z.
- Worst-case: −0.31 and −0.09.
- The gain is concentrated in a few windows (1510z +0.19, 1905z +0.21, 1845z +0.12).
- It is directional: buying more of the side that just moved up. That is not edge, and we hold no evidence of directional skill.

**REPLENISH ×1.5 after an adverse +5 s markout**

- Settled: +0.010 and +0.029.
- Worst-case: +0.010 and −0.002.
- Per window it is about 50/50. Too small and too inconsistent to act on.

**Stop-hedge of the open leg at +15 s** (no opposite fill and own mid ≥ 0.03 below the fill → taker-buy the gap, stop)

- Fires in 9 windows: +0.021 / +0.016 settled; winners −0.08, losers +0.12.
- At mid the hedge costs **−0.022**.
- All 9 held legs lost, against 5.6 implied. That is the general entry adverse selection above, amplified by selection: "no opposite fill yet" already means the opposite side ran away.

So there is no exploitable stop signal beyond the entry bias, and it would be a new taker behaviour. **Not supported.**

**Caps never bound.** The loss room used was a median 23% in both groups. Accumulation is limited by the $0.05 clip and the $0.02 dip, not by the caps. More room would add variance without demonstrated edge.

## 7. Conclusions

1. **Winners are made after entry, by volatility and re-locking, not by a better entry.** No pre-entry feature separates winners from losers. Entry-size rules perform no better than the permutation null.
2. **Smaller entries are not uniformly better.** k = 0 or 0.5 helps 1505z, hurts 1800z, and removes the inventory that winners' completions paired with. Keep the current clip.
3. **Losses are two equal halves.**
   - **A**, single-leg runaways (5 windows), is entry adverse selection with no executable recovery.
   - **B**, spent locks (19 windows), is the trajectory dip failing to re-lock.
   - The dip is net neutral: winners re-lock 94% of the time, losers 67%. Disabling it trades about −0.25 of winner profit for +0.26 of loser savings.
4. **Late lock-breaking (≥ 180 s) re-locks only 53% of the time**, against 84% earlier. A time cutoff on the trajectory dip improves combined settled (+0.021) and worst-case in both campaigns, but settled disagrees in 1800z on 17 events. It is a **candidate for pre-registration**, not an evidence-supported change.
5. **The fill-time trend signal (AUC 0.74) is not available at decision time.** A placement-time trend gate does not generalise.

**Implemented:** no controller behaviour change. Per the evidence standard, nothing here is supported in both campaigns, in winners and losers, on expectation and worst case together.

**To make the next campaign decisive without a shadow experiment:**

- Pre-register hypothesis 4: the dip floor goes to 0 for adds placed at t ≥ 180 s.
- Evaluate it offline on the next campaign's own STEP and SESSION_REPORT logs with these same scripts.
- The `trajectory_why` field (branch `claude/l5-btc5m-sizing-audit-1796416025`) records which trajectory refusal applied, so those refusals become attributable.
