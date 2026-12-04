# L5 BTC5m first-fill study: all live windows with fills (2026-12-04)

This is read-only research. No deployments, variable changes or code changes were made, and no new variant is proposed.

## Data

- **Source:** service l5-btc5m-live (09271601), all deployments, read by serviceId. The `L5_BTC5M_SESSION_REPORT` logs go back to 2026-11-13.
- **Live windows with fills (transport_armed and at least one fill):** n=48 BTC windows. The other session reports were shadow runs, had no fills, or were for ETH/SOL/XRP.
  - 2026-11-21 (older code): 11 windows.
  - 2026-12-03: 7 windows.
  - 2026-12-04 03:15–05:00: 15 windows.
  - 2026-12-04 14:05–16:10: 15 windows.
  - Scored: n=47. 1610z had no settlement read.
- **Fills:** the venue's avgPx and lastTransactTime, taken from the session reports. For DOWN, own price = 1 − avgPx.
- **Book:** `L5_BTC5M_STEP` bid/ask and depth-at-decision, sampled about every 5 s. For DOWN, own ask = 1 − YES bid, and its depth is the YES bid_shares.
  - Because of the 5 s cadence, "+1 s" is in fact the first step after the fill (median lag 3.5 s). "+5 s" has a median lag of 7.1 s.
- **Settlement for scoring:** the account's `L5_LIVE_SETTLED` yes_value. For 12-04 afternoon this was cross-checked against the root-cause report. Settlement is used only for scoring.
- **P&L:** own-ledger settlement P&L computed from venue fills (venue fees were 0 throughout).
- Campaign totals:

| campaign | windows | P&L | losers | worst window |
|---|---|---|---|---|
| 11-21 | 11 | −0.1574 | 10 | −0.0530 |
| 12-03 | 7 | +0.0008 | 3 | −0.0462 |
| 12-04 early | 15 | +0.0139 | 5 | −0.0469 |
| 12-04 afternoon | 14 | +0.0249 | 5 | −0.0459 |
| all | 47 | −0.1178 | | |

Caveats:
- 11-21 ran older controller code with different limits. The pooled statistics mix regimes.
- n is small. Standard errors are given.
- The account-service attested figures differ by fractions of a cent in a few windows (e.g. 1405z), which does not matter at this resolution.

## 1. Adverse selection

First fill, own-side mid minus fill price, n=47:

| horizon (actual median lag) | mean | se | median | share < 0 |
|---|---|---|---|---|
| +1 s (3.5 s) | −0.0087 | 0.0069 | +0.005 | |
| +5 s (7.1 s) | −0.0179 | 0.0097 | −0.005 | 26/47 |
| +10 s (12.6 s) | −0.0064 | 0.0141 | +0.005 | |
| +30 s (33 s) | +0.0076 | 0.0254 | 0.000 | |

All fills (n=438 at +5 s, n=395 at +30 s): −0.0029 (se 0.0046) and −0.0067 (se 0.0092).

Reading:
- There is mild short-horizon adverse selection on the first fill: about −1.8c at about 7 s, roughly 1.8 se.
- It does not persist to 30 s on average.
- The tails are large: sd 0.066 at +5 s and 0.17 at +30 s.
- Correlation of first-fill move with window P&L: +0.23 at +5 s and +0.21 at +30 s (n=47). These are weak.
- Windows with a +5 s move of −5c or worse: mean P&L −0.0074 (n=16, se 0.0078). Others: 0.0000 (n=31, se 0.0063). The difference is not significant.

## 2. First clip vs later fills

| | mean | sd |
|---|---|---|
| first fill qty | 0.0757 | 0.012 |
| first fill notional | $0.0386 | 0.012 (median $0.0448) |
| mean qty of later fills | 0.0589 (n=41) | 0.032 |

The first clip is the **largest** single fill in a typical window. It is sized as `qty = clip_usd / max(book-relative rung)` (controller.py:2101, `clip_usd` default 0.10 at :98), giving about 0.07–0.09 contracts. Later straddle and completion legs are smaller: they are paced, payoff-sized, or split.

## 3. Instant one-sided leg death (post-only reject or immediate cancel)

Definition: filled 0, no cancel sent, and lastTransact − create < 50 ms.

| instant deaths per window | n | mean P&L | se | losers |
|---|---|---|---|---|
| 0 | 3 | −0.0156 | 0.030 | 2 |
| 1–5 | 16 | −0.0080 | 0.0047 | 9 |
| ≥6 | 28 | +0.0020 | 0.0073 | 12 |

Correlation with P&L is +0.05. Instant deaths are routine in winning and losing windows alike (median about 7 per window), so the count does not predict losses. The specific pattern in 1550z (the opposite leg of the very first straddle dies, so the first fill is naked) was not separable at this resolution.

## 4. Time from first fill to first opposite fill

| bucket | n | mean P&L | se | losers |
|---|---|---|---|---|
| never | 6 | −0.0204 | 0.0166 | (median −0.0454) |
| 0–5 s | 14 | +0.0095 | 0.0127 | 5 |
| 5–15 s | 14 | −0.0054 | 0.0040 | 9 |
| 15–30 s | 7 | −0.0091 | 0.0075 | 3 |
| >30 s | 6 | +0.0020 | 0.0129 | 2 |

Correlation among windows that did reach an opposite fill: +0.005 (n=41). **The only clear signal is "never".** 4 of the 6 "never" windows are single-fill windows that lost the whole clip: 12-03 2015z, 12-04 0315z, 1545z and 1550z, together −0.184. That is more than the campaign's net −0.118.

## 5. Does exposure size predict residual loss?

- Correlation of first-clip notional with P&L: −0.03 (n=47). The clip notional barely varies.
- Unmatched notional at first fill + 30 s:

| unmatched at +30 s | n | mean P&L | se | losers |
|---|---|---|---|---|
| 0 | 14 | −0.0053 | 0.0033 | 6 |
| (0, 0.03) | 16 | +0.0061 | 0.0058 | 6 |
| [0.03, 0.045) | 8 | −0.0016 | 0.0109 | 4 |
| ≥ 0.045 (a whole clip still naked) | 9 | −0.0142 | 0.0215 | 7 (median −0.041) |

Reading: when the first clip is still fully unmatched 30 s later, the losers outnumber the winners 7 to 2, with a fat left tail. This is decision-time information. But n=9 and the se is about as large as the mean.

## 6. Counterfactual: scaling the first clip

Assumption: only the first fill is scaled, by factor f. Every other recorded fill is kept unchanged. No new fills are invented, and the replenishment is not scaled up, because larger maker fills are not evidenced.

| f | total P&L | sum of losing windows | worst window |
|---|---|---|---|
| 1 (actual) | −0.1178 | −0.5775 | −0.0530 |
| 0.5 | −0.0650 | −0.5853 | −0.0764 |
| 0.25 | −0.0386 | −0.6769 | −0.0892 |
| 0.01 contracts (min) | −0.0242 | −0.7348 | −0.0968 |

Reading: total P&L rises mechanically, because the first leg alone settled at a mean of −0.0022 (median −0.0126) and removing it removes that. But the **losses and the worst window get worse**. In paired windows the first leg was half of the hedge, so shrinking it alone leaves the later legs naked.

So naive first-clip shrinking is not supported. A consistent "small first clip, larger justified replenishment" counterfactual would need the later legs re-sized jointly with the first. That cannot be scored from recorded fills without assuming larger maker fills would have occurred. For the 4 single-fill windows only, scaling is exact: their −0.184 scales linearly, to −0.092 at 0.5×.

## 7. Code: separate sizing for the initial clip vs later fills

There is **no** separate initial-vs-subsequent sizing parameter in the deployed controller (99e4a7bc3). Relevant code in `src/l5_btc5m_controller.py`:

| line | what it is |
|---|---|
| :98 | `clip_usd` (0.10) |
| :104 | `clip_shares` (share alternative) |
| :2101 | `qty = clip_usd / ladder` |
| :2122–2131 | completion reserve, which can only shrink qty (`COMPLETION_UNFUNDABLE`) |
| :2245–2256 | `straddle_pace_side_cap` paces the per-side cap by elapsed fraction, with a floor of `clip_usd`; this caps cumulative side cost, not the first clip |
| :175, :2910 | `late_favorite_clip_usd` applies only to the late-favourite path |

Completion and payoff legs are sized by the payoff module, not by `clip_usd`. The runner exports `clip_usd` at runner.py:3362. I found no env var dedicated to first-clip size.

## 8. Hold vs exit / hedge

**Selling is not supported.** In the executor, any crossing order that is not a completion ("a SELL, an exit, a flip, a taker entry") falls through to `TAKER_NEVER_SENT` (execution.py:2890–2896). The controller emits only buys of UP or DOWN. So "exit" was evaluated only as a loss-reducing hedge: buy the opposite side at the recorded ask, quantity equal to the imbalance, depth ≥ qty, fee c·p(1−p)·q with no rounding. The rest of the window is assumed not traded.

Rules were evaluated during the unmatched period, before the first opposite fill. Where a rule never triggers, the actual P&L is kept. n=47.

| rule (trigger) | c | total | sum of losses | worst | triggered | Δ mean vs hold (se) |
|---|---|---|---|---|---|---|
| hold (actual) | | −0.1178 | −0.5775 | −0.0530 | | |
| hedge at first step after fill | 0.095 | +0.0014 | −0.1592 | −0.0530 | 44 | +0.0025 (0.0034) |
| hedge at first step after fill | 0.07 | +0.0199 | −0.1431 | −0.0530 | 44 | +0.0029 (0.0034) |
| hedge when own mid ≤ fill − 5c | 0.095 | −0.0729 | −0.4051 | −0.0530 | 16 | +0.0010 (0.0027) |
| hedge when own mid ≤ fill − 10c | 0.095 | −0.1683 | −0.5021 | −0.0530 | 11 | −0.0011 (0.0024) |
| hedge when p_own < fill − 5c | 0.095 | −0.2090 | −0.5107 | −0.0530 | 17 | −0.0019 (0.0025) |
| hedge if still unmatched at t ≥ 120 s | 0.095 | −0.1003 | −0.5456 | −0.0530 | 7 | +0.0004 (0.0008) |

Reading:
- **None of these differences is statistically distinguishable from zero.** Every |Δ| is under 1 se.
- The p_up rule is the worst: the model lagged the book, as in 1545z and 1550z.
- "Hedge immediately" cuts the loss sum sharply (−0.58 → −0.16), but it also flattens the winners. Its total gain is +0.12 ± 0.16 (n=47).
- The worst window is unchanged under every rule. That window, 11-21 1925z, had its opposite fill 0.08 s after the first fill, so no rule ever triggered.
- **Overfitting risk is high:** 6 rules × 2 fee levels were tried on 47 windows.

## Bottom line

- First-fill adverse selection exists but is small on average (about −1.8c at about 7 s). The tails are large.
- What predicts the losses is **a first clip that never gets an opposite fill** (6 windows, median −0.045 each), or one that is still fully naked at +30 s (n=9, 7 losers).
- First-clip size barely varies, so its predictive power cannot be tested.
- Shrinking only the first clip worsens tail losses in paired windows.
- No hedge or exit rule built on decision-time information is shown to beat holding at this n. Selling is unsupported.

## 9. The 16 "feasible completion" losing windows, step by step

Read-only. Scripts are in the scratchpad (`act.py`, `cls.py`, `diag.py`, `pnl.py`). The whole-position module (Variant D) was run unmodified from `origin/claude/l5-btc5m-whole-position-1796399132:src/l5_whole_position.py` (`taker_completion`: coefficient 0.095, slippage 0, $0.10 cap, depth haircut 0.25, margin 0.0005, worst case over every subset of resting fills).

### Method

**Inventory.** I rebuilt the inventory as the controller saw it at each step: venue fills with lastTransact before the step, excluding fills first reported in that step's `fills`.
- §8 had counted in-step fills. That alone produced 1420z's "feasible" steps. Under the controller's view, 1420z has none.

**When a step counts as feasible.**
- The light side (the side that wins less) is bought at the recorded own ask.
- Quantity limits: displayed depth × 0.75, the $0.10 taker order, and $0.30 per side.
- Fee: c·p(1−p)·q.
- After the buy, the worse of if_up and if_down must be ≥ 0.

**Labels.**

| label | rule |
|---|---|
| STALE | A fill landed in this step (the book snapshot predates it), or the post-decision live ask on the completing side was worse than the decision ask. |
| ACTIONABLE | Not stale; still feasible at the next step with the same inventory (persisted at least one decision cycle); required qty ≤ 25% of displayed depth. |
| HINDSIGHT/ARTIFACT | Neither of the above (single-step, no persistence). |

**Freshness fields.** stream_age_s was 0.001–0.10 s on every row. `public_agrees` only exists on 12-04 rows; it was False on several 1505z/1525z rows and is shown but not used to classify.

### Per-window summary (81 feasible steps)

| window | actual P&L | feasible steps | STALE | ARTIFACT | ACTIONABLE | why it was not captured | D (branch, as-is) | D + cancel-then-cross |
|---|---|---|---|---|---|---|---|---|
| 11-21 1420z | −0.0408 | 0 (only with in-step fills counted) | – | all | 0 | artifact of counting a same-step fill | – | – |
| 11-21 1630z | −0.0196 | 2 | 2 | 0 | 0 | stale (fill in step) | – | – |
| 11-21 1830z | −0.0058 | 16 | 9 | 4 | 3 | 11-21 code had no taker-completion path (0 non-post-only fills that day); maker legs rested at the 0.96 − held_avg cap | 1 step (t74) | 3 |
| 11-21 1835z | −0.0235 | 1 | 1 | 0 | 0 | stale | – | – |
| 11-21 1845z | −0.0128 | 1 | 0 | 1 | 0 | one step only | – | – |
| 11-21 1855z | −0.0358 | 1 | 1 | 0 | 0 | stale | – | – |
| 11-21 1920z | −0.0367 | 2 | 1 | 1 | 0 | stale / one step | – | – |
| 11-21 1925z | −0.0530 | 1 | 0 | 1 | 0 | one step only | – | – |
| 12-03 2250z | −0.0119 | 1 | 1 | 0 | 0 | stale | – | – |
| 12-03 2255z | −0.0113 | 4 | 2 | 2 | 0 | stale / not persistent | – | – |
| 12-04 0335z | −0.0125 | 9 | 4 | 4 | 1 (t110) | light-side maker resting at DOWN 0.42 (the 0.96 − avg 0.54 cap); legacy per-pair cross refused (0.54 + 0.62 > 0.96); heavy side HEAVY_SIDE_BELOW_COST | 0 | yes (t115) |
| 12-04 0415z | −0.0076 | 5 | 0 | 3 | 2 (t96, t112) | maker resting at DOWN 0.57 (cap 0.96 − 0.383); per-pair cross refused; HEAVY_SIDE_BELOW_COST / PAYOFF_NO_QUANTITY | 0 | yes (t102) |
| 12-04 0430z | −0.0070 | 1 | 1 | 0 | 0 | stale | – | – |
| 12-04 0435z | −0.0148 | 4 | 3 | 1 | 0 | stale / not persistent | – | – |
| 12-04 1505z | −0.0098 | 12 | 5 | 2 | 5 | maker resting at UP 0.21 (cap 0.96 − 0.743) or DOWN 0.71; per-pair cross refused; PAYOFF_NO_QUANTITY; HEAVY_SIDE_BELOW_COST | 1 step (15:07:38, worst after +0.0069) | yes (t95) |
| 12-04 1525z | −0.0089 | 21 | 7 | 1 | 13 | maker resting at UP 0.35 (cap 0.96 − 0.608) or DOWN 0.61; per-pair cross refused; HEAVY_SIDE_BELOW_COST for about 80 s (t108–t165) and again t232–t247 | 0 | yes (t91) |

**Count.** 24 ACTIONABLE steps in 5 windows; 37 STALE; 20 ARTIFACT. 11 of the 16 windows have **no** actionable opportunity.

**Nothing else blocked capture.** No account-service block, BOOK_UNUSABLE, UNMATCHED_CEILING, SIDE_CAP or min-qty limit appears on any ACTIONABLE step.

### Why each ACTIONABLE step was not captured

1. **Production code (99e4a7bc3).** In every case the light side already held a maker completion resting at the per-pair cap `straddle_max_completed_pair_cost − held_avg` (`src/l5_btc5m_controller.py`:2064–2068), with 0.96 as the configured cap. Crossing was refused because it compares the light-side ask with the heavy side's *average* cost:
   - controller `_completion_cross` (`src/l5_btc5m_controller.py`:1785, held_avg + all-in > pair_target);
   - executor `completion_taker_fault`, dearest-lot basis (`src/l5_btc5m_execution.py`:1394, `TAKER_PAIR_NOT_PROFITABLE` at :1503 and `_AT_VENUE_FEE` at :1510).

   On the whole position these crosses were win/win, because the light side already held inventory.

   HEAVY_SIDE_BELOW_COST and PAYOFF_NO_QUANTITY only stopped heavy-side adds on those steps. They did not block the completion.

2. **Variant D as written fails 22 of the 24 ACTIONABLE steps** with `WORST_BELOW_MARGIN`.
   - The cause is the resting light-side legacy completion. D's worst case over fill subsets includes "the taker and the resting maker both fill". That over-buys the light side and flips it negative, so no quantity is safe.
   - With that resting order removed, D's own `taker_completion` admits **23 of 24** (all except 1525z 15:29:02).
   - D captures as-is only 1830z t74 (older code, so not attributable) and 1505z 15:07:38.

3. **11-21 (1830z) ran older code.** It had no `sizing`, `pricing` or `behaviour_probe` blocks and no taker fills anywhere that day. A taker completion did not exist, so it is reported but not counted as fixable.

### Recoverable P&L (ACTIONABLE only)

Assumptions:
- Taker at the recorded ask.
- Minimal win/win quantity.
- Fee coefficient 0.095 (0.07 differs by ≤ 0.0002).
- Capture happens at the next persisted step whenever a light-side maker had to be cancelled first.

| window | actual | capture | payoffs after (UP / DOWN) | locked, then stop | locked + later actual fills kept |
|---|---|---|---|---|---|
| 11-21 1830z (older code) | −0.0058 | t44 UP 0.01 @ 0.52 | +0.0014 / +0.0014 | +0.0014 | +0.0365 |
| 12-04 0335z | −0.0125 | t115 DOWN 0.04 @ 0.65 | +0.0006 / +0.0006 | +0.0006 | +0.0006 |
| 12-04 0415z | −0.0076 | t102 DOWN 0.03 @ 0.67 | +0.0104 / +0.0004 | +0.0004 | +0.0017 |
| 12-04 1505z | −0.0098 | t95 UP 0.02 @ 0.28 | +0.0006 / +0.0006 | +0.0006 | −0.0158 |
| 12-04 1525z | −0.0089 | t91 DOWN 0.03 @ 0.70 | +0.0101 / +0.0001 | +0.0001 | −0.0005 |
| **12-04 subtotal** | **−0.0388** | | | **+0.0017 (Δ +0.0405)** | **−0.0140 (Δ +0.0248)** |
| all 5 | −0.0446 | | | +0.0031 (Δ +0.0477) | +0.0225 (Δ +0.0671) |

Caveats:
- **Margins are thin** (+0.0001 to +0.0104). At the executor's 0.11 fee-coefficient floor, the 1525z t91 capture is borderline. 1525z's later persisted steps (t108–t165, UP 0.44–0.58) carry +0.0015 to +0.0054.
- **"Later fills kept" is not a simulation.** The legacy accumulation that followed a capture would have started from a different state. In 1505z the 7 later fills lose 0.016 in this naive replay.
- Variant D (COMPLETION_ONLY) keeps legacy accumulation, so the post-lock legacy adds that lost in this replay would still be placed. Variant E (RECOVERY_GUARD) re-gates each later add on recovery cost, but I did not simulate it.
- n = 4 fixable windows.

### Smallest correction that captures the ACTIONABLE steps

This is a sequencing fix inside the existing whole-position completion path. It is not a new strategy, and no limit changes.

**1. Use the whole-position taker test on the completion path only.** This is the D change already on the branch: the controller's `_completion_cross` (`src/l5_btc5m_controller.py`:1785) and the executor's per-pair basis check (`src/l5_btc5m_execution.py`:1503/1510) are replaced by `l5_whole_position.taker_completion` / `taker_fault` for `STRADDLE_COMPLETION` orders. On its own this captures 1 of the 4 fixable windows.

**2. Add cancel-then-cross**, in `l5_whole_position.apply` (branch `src/l5_whole_position.py`:482–520, where `live = resting + pend` and the plan is built):
- **When it applies:** `taker_completion` fails with the light side's resting legacy completion(s) counted, but passes without them.
- **This step:** emit CANCEL for those resting orders and place nothing.
- **Next step:** `taker_completion` is re-run, with pending cancels still counted in `live` until they are acknowledged, so it fails closed if a cancel has not landed.
- **Why it is enough:** every ACTIONABLE step persisted at least one cycle by construction, and 1525z persisted up to 7.

With both parts, 4/4 of the 12-04 fixable windows are captured at the next cycle. Each fill subset stays ≥ margin, and nothing is sent while a cancel is pending.

### Conclusion

**Most of the "feasible completion" signal in §8 was stale or artifact: 57 of 81 steps, and 11 of 16 windows.** In particular, 1420z and every 11-21 window except 1830z had no actionable opportunity.

**Real, persistent, depth-backed win/win completions existed in 4 windows on 12-04 (0335z, 0415z, 1505z, 1525z),** plus 1830z under older code.
- They were missed because of per-pair completion economics: a maker resting at 0.96 − held_avg, and crossing refused on held_avg + ask.
- Variant D as written would still miss 3 of the 4, because the resting legacy maker leg makes every taker quantity unsafe across fill subsets.

**Size of the recoverable P&L:** about +0.04 on locked completions over these 4 windows (−0.0388 → +0.0017), or about +0.025 if the later legacy fills are kept. This is small next to the campaign losses, and **it does not touch the single-leg trend losses (1545z, 1550z, 0315z, 2015z), which had no decision-time recovery.**

Full per-step table below.

| window | utc | t | inv UP qty/cost | inv DOWN qty/cost | if_up / if_down before | buy side @ask | depth (sh) | req qty | best after (0.095) if_up/if_down | best worst 0.07 | age s | pub agrees | persist (steps) | D (as branch) | D w/o resting | class | what prevented capture |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 11-21-1630z | 16:31:04.89 | 64 | 0.16/0.0608 | 0.08/0.048 | +0.0512/-0.0288 | DOWN @0.61 | 460 | 0.08 | +0.0006/+0.0006 (q 0.08) | +0.0011 | 0.093 | None | 0 | OK q0.08 | — | STALE | fill landed in this step (pre-fill snapshot); REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1630z | 16:31:17.08 | 77 | 0.16/0.0608 | 0.15/0.0942 | +0.0050/-0.0050 | DOWN @0.47 | 1077 | 0.01 | +0.0001/+0.0001 (q 0.01) | +0.0001 | 0.021 | None | 0 | WORST_BELOW_MARGIN q0.01 | — | STALE | fill landed in this step (pre-fill snapshot); live ask 0.5 > decision ask; REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1830z | 18:30:31.23 | 31 | 0.09/0.0432 | 0.1/0.05 | -0.0032/+0.0068 | UP @0.53 | 444 | 0.01 | +0.0013/+0.0013 (q 0.01) | +0.0013 | 0.005 | None | 2 | OK q0.01 | — | STALE | live ask 0.54 > decision ask; REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1830z | 18:30:39.42 | 36 | 0.09/0.0432 | 0.1/0.05 | -0.0032/+0.0068 | UP @0.54 | 435 | 0.01 | +0.0012/+0.0012 (q 0.01) | +0.0012 | 0.001 | None | 1 | WORST_BELOW_MARGIN q0.01 | OK | ACTIONABLE | light-side maker resting @0.53 (0.96−held_avg cap); 11-21 code: no taker completion path |
| 11-21-1830z | 18:30:46.88 | 44 | 0.09/0.0432 | 0.1/0.05 | -0.0032/+0.0068 | UP @0.52 | 3268 | 0.01 | +0.0014/+0.0014 (q 0.01) | +0.0014 | 0.03 | None | 0 | OK q0.01 | — | STALE | fill landed in this step (pre-fill snapshot); REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1830z | 18:31:14.86 | 74 | 0.18/0.0909 | 0.2/0.099 | -0.0099/+0.0101 | UP @0.21 | 8 | 0.02 | +0.0056/+0.0056 (q 0.02) | +0.0057 | 0.053 | None | 2 | OK q0.02 | OK | ACTIONABLE | REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1830z | 18:31:21.75 | 80 | 0.18/0.0909 | 0.2/0.099 | -0.0099/+0.0101 | UP @0.21 | 236 | 0.02 | +0.0056/+0.0056 (q 0.02) | +0.0057 | 0.007 | None | 1 | WORST_BELOW_MARGIN q0.01 | — | STALE | live ask 0.22 > decision ask; light-side maker resting @0.2 (0.96−held_avg cap); 11-21 code: no taker completion path |
| 11-21-1830z | 18:31:29.52 | 87 | 0.18/0.0909 | 0.2/0.099 | -0.0099/+0.0101 | UP @0.22 | 1039 | 0.02 | +0.0054/+0.0054 (q 0.02) | +0.0055 | 0.001 | None | 0 | WORST_BELOW_MARGIN q0.07 | — | STALE | fill landed in this step (pre-fill snapshot); 11-21 code: no taker completion path |
| 11-21-1830z | 18:31:34.98 | 95 | 0.24/0.1029 | 0.2/0.099 | +0.0381/-0.0019 | DOWN @0.84 | 105 | 0.02 | +0.0040/+0.0040 (q 0.04) | +0.0041 | 0.039 | None | 0 | OK q0.04 | — | HINDSIGHT/ARTIFACT | REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1830z | 18:31:41.88 | 100 | 0.24/0.1029 | 0.26/0.1488 | -0.0117/+0.0083 | UP @0.17 | 1100 | 0.02 | +0.0046/+0.0046 (q 0.02) | +0.0047 | 0.005 | None | 0 | WORST_BELOW_MARGIN q0.01 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.16 (0.96−held_avg cap); 11-21 code: no taker completion path |
| 11-21-1830z | 18:31:48.79 | 107 | 0.24/0.1029 | 0.25/0.1415 | -0.0044/+0.0056 | UP @0.15 | 43 | 0.01 | +0.0040/+0.0040 (q 0.01) | +0.0040 | 0.053 | None | 0 | OK q0.01 | — | STALE | fill landed in this step (pre-fill snapshot); 11-21 code: no taker completion path |
| 11-21-1830z | 18:32:02.02 | 121 | 0.3/0.1125 | 0.31/0.1913 | -0.0038/+0.0062 | UP @0.09 | 140 | 0.01 | +0.0052/+0.0052 (q 0.01) | +0.0052 | 0.02 | None | 0 | OK q0.01 | — | HINDSIGHT/ARTIFACT | REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1830z | 18:32:15.94 | 135 | 0.3/0.1125 | 0.31/0.1913 | -0.0038/+0.0062 | UP @0.06 | 1583 | 0.01 | +0.0055/+0.0055 (q 0.01) | +0.0056 | 0.025 | None | 0 | OK q0.01 | — | STALE | fill landed in this step (pre-fill snapshot); REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1830z | 18:32:40.89 | 161 | 0.45/0.121 | 0.31/0.1913 | +0.1377/-0.0023 | DOWN @0.96 | 378 | 0.07 | +0.0413/+0.0013 (q 0.1) | +0.0014 | 0.072 | None | 0 | WORST_BELOW_MARGIN q0.09 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.94 (0.96−held_avg cap); 11-21 code: no taker completion path |
| 11-21-1830z | 18:32:58.59 | 177 | 0.5/0.123 | 0.31/0.1913 | +0.1857/-0.0043 | DOWN @0.91 | 1194 | 0.06 | +0.0939/+0.0039 (q 0.1) | +0.0041 | 0.035 | None | 1 | WORST_BELOW_MARGIN q0.10 | OK | ACTIONABLE | 11-21 code: no taker completion path |
| 11-21-1830z | 18:33:06.05 | 184 | 0.5/0.123 | 0.31/0.1913 | +0.1857/-0.0043 | DOWN @0.91 | 551 | 0.06 | +0.0939/+0.0039 (q 0.1) | +0.0041 | 0.035 | None | 0 | OK q0.10 | — | STALE | fill landed in this step (pre-fill snapshot); live ask 0.92 > decision ask; light-side maker resting @0.9 (0.96−held_avg cap); 11-21 code: no taker completion path |
| 11-21-1830z | 18:33:13.12 | 191 | 0.55/0.1275 | 0.36/0.2348 | +0.1877/-0.0023 | DOWN @0.88 | 12 | 0.03 | +0.1254/+0.0054 (q 0.07) | +0.0056 | 0.007 | None | 0 | OK q0.11 | — | STALE | fill landed in this step (pre-fill snapshot); 11-21 code: no taker completion path |
| 11-21-1830z | 18:33:50.76 | 230 | 0.6/0.131 | 0.41/0.2798 | +0.1892/-0.0008 | DOWN @0.95 | 319 | 0.02 | +0.1701/+0.0001 (q 0.02) | +0.0001 | 0.099 | None | 0 | OK q0.10 | — | STALE | fill landed in this step (pre-fill snapshot); step why SIDE_CAP_REACHED; 11-21 code: no taker completion path |
| 11-21-1835z | 18:37:35.08 | 154 | 0.35/0.158 | 0.42/0.2303 | -0.0383/+0.0317 | UP @0.31 | 345 | 0.06 | +0.0086/+0.0086 (q 0.07) | +0.0090 | 0.035 | None | 0 | OK q0.07 | — | STALE | fill landed in this step (pre-fill snapshot); step why SIDE_CAP_REACHED; 11-21 code: no taker completion path |
| 11-21-1845z | 18:45:48.51 | 48 | 0.17/0.0862 | 0.09/0.0477 | +0.0361/-0.0439 | DOWN @0.39 | 1129 | 0.08 | +0.0031/+0.0031 (q 0.08) | +0.0036 | 0.001 | None | 0 | OK q0.08 | — | HINDSIGHT/ARTIFACT | REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1855z | 18:56:36.19 | 96 | 0.25/0.116 | 0.17/0.0997 | +0.0343/-0.0457 | DOWN @0.39 | 31 | 0.08 | +0.0013/+0.0013 (q 0.08) | +0.0018 | 0.046 | None | 0 | OK q0.08 | — | STALE | live ask 0.4 > decision ask; REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1920z | 19:21:28.79 | 87 | 0/0 | 0.07/0.0448 | -0.0448/+0.0252 | UP @0.27 | 1073 | 0.07 | +0.0050/+0.0050 (q 0.07) | +0.0053 | 0.078 | None | 0 | WORST_BELOW_MARGIN q0.10 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.26 (0.96−held_avg cap); 11-21 code: no taker completion path |
| 11-21-1920z | 19:22:33.71 | 153 | 0.28/0.0893 | 0.27/0.1831 | +0.0076/-0.0024 | DOWN @0.69 | 982 | 0.01 | +0.0005/+0.0005 (q 0.01) | +0.0006 | 0.064 | None | 0 | WORST_BELOW_MARGIN q0.01 | — | STALE | fill landed in this step (pre-fill snapshot); REQUOTE/CANCEL_PENDING; 11-21 code: no taker completion path |
| 11-21-1925z | 19:26:21.83 | 80 | 0.16/0.0928 | 0.08/0.0336 | +0.0336/-0.0464 | DOWN @0.39 | 1162 | 0.08 | +0.0006/+0.0006 (q 0.08) | +0.0011 | 0.023 | None | 0 | WORST_BELOW_MARGIN q0.13 | — | HINDSIGHT/ARTIFACT | 11-21 code: no taker completion path |
| 12-03-2250z | 22:51:01.51 | 60 | 0.2/0.058 | 0.09/0.0631 | +0.0789/-0.0311 | DOWN @0.66 | 955 | 0.1 | +0.0040/+0.0040 (q 0.11) | +0.0046 | 0.046 | None | 0 | WORST_BELOW_MARGIN q0.09 | — | STALE | fill landed in this step (pre-fill snapshot); light-side maker resting @0.64 (0.96−held_avg cap) |
| 12-03-2255z | 22:56:03.32 | 61 | 0.08/0.0496 | 0/0 | +0.0304/-0.0496 | DOWN @0.27 | 33 | 0.07 | +0.0073/+0.0073 (q 0.08) | +0.0077 | 0.069 | None | 0 | OK q0.10 | — | STALE | fill landed in this step (pre-fill snapshot) |
| 12-03-2255z | 22:56:15.53 | 74 | 0.1/0.0652 | 0.08/0.0272 | +0.0076/-0.0124 | DOWN @0.22 | 37 | 0.02 | +0.0029/+0.0029 (q 0.02) | +0.0030 | 0.077 | None | 0 | WORST_BELOW_MARGIN q0.01 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.21 (0.96−held_avg cap) |
| 12-03-2255z | 22:56:26.16 | 86 | 0.1/0.0652 | 0.17/0.0461 | -0.0113/+0.0587 | UP @0.81 | 1050 | 0.07 | +0.0010/+0.0010 (q 0.07) | +0.0012 | 0.028 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | STALE | live ask 0.82 > decision ask; light-side maker resting @0.68 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-03-2255z | 22:56:36.45 | 96 | 0.1/0.0652 | 0.17/0.0461 | -0.0113/+0.0587 | UP @0.81 | 1051 | 0.07 | +0.0010/+0.0010 (q 0.07) | +0.0012 | 0.023 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.68 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0335z | 03:35:43.80 | 42 | 0.15/0.0855 | 0.09/0.0378 | +0.0267/-0.0333 | DOWN @0.41 | 5 | 0.06 | +0.0007/+0.0007 (q 0.06) | +0.0011 | 0.007 | None | 0 | WORST_BELOW_MARGIN q0.04 | — | STALE | fill landed in this step (pre-fill snapshot); live ask 0.42 > decision ask; light-side maker resting @0.4 (0.96−held_avg cap) |
| 12-04-0335z | 03:35:56.40 | 54 | 0.15/0.0855 | 0.17/0.0692 | -0.0047/+0.0153 | UP @0.56 | 1201 | 0.02 | +0.0036/+0.0036 (q 0.02) | +0.0038 | 0.01 | None | 0 | WORST_BELOW_MARGIN q0.04 | — | STALE | fill landed in this step (pre-fill snapshot) |
| 12-04-0335z | 03:36:08.68 | 67 | 0.21/0.1133 | 0.17/0.0692 | +0.0275/-0.0125 | DOWN @0.58 | 1095 | 0.04 | +0.0034/+0.0034 (q 0.04) | +0.0036 | 0.054 | None | 0 | OK q0.04 | — | HINDSIGHT/ARTIFACT | - |
| 12-04-0335z | 03:36:19.26 | 79 | 0.21/0.1133 | 0.17/0.0692 | +0.0275/-0.0125 | DOWN @0.55 | 1221 | 0.03 | +0.0046/+0.0046 (q 0.04) | +0.0048 | 0.005 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.42 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0335z | 03:36:29.57 | 89 | 0.21/0.1133 | 0.17/0.0692 | +0.0275/-0.0125 | DOWN @0.63 | 1274 | 0.04 | +0.0014/+0.0014 (q 0.04) | +0.0016 | 0.004 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.42 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0335z | 03:36:45.02 | 105 | 0.21/0.1133 | 0.17/0.0692 | +0.0275/-0.0125 | DOWN @0.57 | 1049 | 0.04 | +0.0038/+0.0038 (q 0.04) | +0.0040 | 0.05 | None | 2 | WORST_BELOW_MARGIN q0.02 | — | STALE | live ask 0.58 > decision ask; light-side maker resting @0.42 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0335z | 03:36:50.17 | 110 | 0.21/0.1133 | 0.17/0.0692 | +0.0275/-0.0125 | DOWN @0.62 | 1098 | 0.04 | +0.0018/+0.0018 (q 0.04) | +0.0020 | 0.017 | None | 1 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.42 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0335z | 03:36:55.39 | 115 | 0.21/0.1133 | 0.17/0.0692 | +0.0275/-0.0125 | DOWN @0.65 | 9 | 0.04 | +0.0006/+0.0006 (q 0.04) | +0.0009 | 0.075 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.42 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0335z | 03:37:21.17 | 141 | 0.21/0.1133 | 0.17/0.0692 | +0.0275/-0.0125 | DOWN @0.64 | 11 | 0.04 | +0.0010/+0.0010 (q 0.04) | +0.0013 | 0.08 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | STALE | live ask 0.65 > decision ask; light-side maker resting @0.42 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0415z | 04:15:57.96 | 58 | 0.07/0.0231 | 0.11/0.0614 | -0.0145/+0.0255 | UP @0.49 | 1515 | 0.03 | +0.0050/+0.0050 (q 0.04) | +0.0052 | 0.071 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.4 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0415z | 04:16:36.83 | 96 | 0.15/0.0575 | 0.11/0.0614 | +0.0311/-0.0089 | DOWN @0.71 | 1050 | 0.04 | +0.0019/+0.0019 (q 0.04) | +0.0021 | 0.083 | None | 1 | WORST_BELOW_MARGIN q0.01 | OK | ACTIONABLE | light-side maker resting @0.57 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0415z | 04:16:41.97 | 102 | 0.15/0.0575 | 0.11/0.0614 | +0.0311/-0.0089 | DOWN @0.67 | 1236 | 0.03 | +0.0035/+0.0035 (q 0.04) | +0.0037 | 0.026 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.57 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0415z | 04:16:52.28 | 112 | 0.15/0.0575 | 0.11/0.0614 | +0.0311/-0.0089 | DOWN @0.71 | 38 | 0.04 | +0.0019/+0.0019 (q 0.04) | +0.0021 | 0.002 | None | 1 | WORST_BELOW_MARGIN q0.01 | OK | ACTIONABLE | light-side maker resting @0.57 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0415z | 04:16:57.42 | 117 | 0.15/0.0575 | 0.11/0.0614 | +0.0311/-0.0089 | DOWN @0.61 | 819 | 0.03 | +0.0058/+0.0058 (q 0.04) | +0.0060 | 0.083 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.57 (0.96−held_avg cap); step why PAYOFF_NO_QUANTITY |
| 12-04-0430z | 04:32:57.20 | 175 | 0.12/0.0318 | 0/0 | +0.0882/-0.0318 | DOWN @0.70 | 1210 | 0.12 | +0.0018/+0.0018 (q 0.12) | +0.0024 | 0.018 | None | 0 | OK q0.12 | — | STALE | fill landed in this step (pre-fill snapshot) |
| 12-04-0435z | 04:36:13.04 | 71 | 0.08/0.0304 | 0/0 | +0.0496/-0.0304 | DOWN @0.58 | 603 | 0.08 | +0.0013/+0.0013 (q 0.08) | +0.0018 | 0.056 | None | 0 | WORST_BELOW_MARGIN q0.06 | — | STALE | fill landed in this step (pre-fill snapshot); live ask 0.61 > decision ask; light-side maker resting @0.57 (0.96−held_avg cap) |
| 12-04-0435z | 04:36:43.46 | 103 | 0.08/0.0304 | 0.13/0.0644 | -0.0148/+0.0352 | UP @0.68 | 350 | 0.05 | +0.0002/+0.0002 (q 0.05) | +0.0004 | 0.091 | None | 0 | WORST_BELOW_MARGIN q0.02 | — | STALE | live ask 0.7 > decision ask; light-side maker resting @0.46 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0435z | 04:36:59.03 | 119 | 0.08/0.0304 | 0.13/0.0644 | -0.0148/+0.0352 | UP @0.59 | 735 | 0.04 | +0.0046/+0.0046 (q 0.05) | +0.0049 | 0.023 | None | 0 | WORST_BELOW_MARGIN q0.03 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.46 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-0435z | 04:37:09.38 | 129 | 0.08/0.0304 | 0.13/0.0644 | -0.0148/+0.0352 | UP @0.59 | 1049 | 0.04 | +0.0046/+0.0046 (q 0.05) | +0.0049 | 0.071 | None | 0 | WORST_BELOW_MARGIN q0.03 | — | STALE | live ask 0.6 > decision ask; light-side maker resting @0.46 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1505z | 15:05:51.58 | 50 | 0.2/0.0499 | 0.08/0.0622 | +0.0879/-0.0321 | DOWN @0.65 | 363 | 0.1 | +0.0073/+0.0073 (q 0.12) | +0.0080 | 0.097 | False | 0 | OK q0.10 | — | STALE | fill landed in this step (pre-fill snapshot); live ask 0.72 > decision ask; light-side maker resting @0.64 (0.96−held_avg cap) |
| 12-04-1505z | 15:06:30.25 | 90 | 0.2/0.0499 | 0.22/0.1635 | -0.0134/+0.0066 | UP @0.22 | 1 | 0.02 | +0.0019/+0.0019 (q 0.02) | +0.0020 | 0.034 | False | 3 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.21 (0.96−held_avg cap); step why PAYOFF_NO_QUANTITY |
| 12-04-1505z | 15:06:35.40 | 95 | 0.2/0.0499 | 0.22/0.1635 | -0.0134/+0.0066 | UP @0.28 | 1074 | 0.02 | +0.0006/+0.0006 (q 0.02) | +0.0007 | 0.036 | True | 2 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.21 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1505z | 15:06:40.55 | 100 | 0.2/0.0499 | 0.22/0.1635 | -0.0134/+0.0066 | UP @0.26 | 133 | 0.02 | +0.0010/+0.0010 (q 0.02) | +0.0011 | 0.004 | True | 1 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.21 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1505z | 15:06:47.43 | 106 | 0.2/0.0499 | 0.22/0.1635 | -0.0134/+0.0066 | UP @0.21 | 1 | 0.02 | +0.0021/+0.0021 (q 0.02) | +0.0022 | 0.091 | True | 0 | WORST_BELOW_MARGIN q0.01 | — | STALE | fill landed in this step (pre-fill snapshot); live ask 0.28 > decision ask; light-side maker resting @0.2 (0.96−held_avg cap) |
| 12-04-1505z | 15:06:59.74 | 118 | 0.3/0.0733 | 0.22/0.1635 | +0.0632/-0.0168 | DOWN @0.76 | 27 | 0.08 | +0.0010/+0.0010 (q 0.08) | +0.0014 | 0.057 | True | 0 | WORST_BELOW_MARGIN q0.06 | — | STALE | live ask 0.79 > decision ask; light-side maker resting @0.75 (0.96−held_avg cap) |
| 12-04-1505z | 15:07:10.34 | 130 | 0.3/0.0733 | 0.24/0.1785 | +0.0482/-0.0118 | DOWN @0.72 | 1130 | 0.05 | +0.0039/+0.0039 (q 0.06) | +0.0042 | 0.008 | False | 1 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.71 (0.96−held_avg cap); step why PAYOFF_NO_QUANTITY |
| 12-04-1505z | 15:07:15.49 | 135 | 0.3/0.0733 | 0.24/0.1785 | +0.0482/-0.0118 | DOWN @0.76 | 1050 | 0.06 | +0.0016/+0.0016 (q 0.06) | +0.0018 | 0.005 | False | 0 | WORST_BELOW_MARGIN q0.01 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.71 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1505z | 15:07:27.55 | 146 | 0.3/0.0733 | 0.24/0.1785 | +0.0482/-0.0118 | DOWN @0.75 | 1183 | 0.06 | +0.0021/+0.0021 (q 0.06) | +0.0024 | 0.01 | True | 0 | WORST_BELOW_MARGIN q0.04 | — | STALE | fill landed in this step (pre-fill snapshot); live ask 0.76 > decision ask; light-side maker resting @0.73 (0.96−held_avg cap) |
| 12-04-1505z | 15:07:38.48 | 158 | 0.3/0.0733 | 0.32/0.2357 | -0.0090/+0.0110 | UP @0.19 | 1086 | 0.02 | +0.0069/+0.0069 (q 0.02) | +0.0070 | 0.01 | False | 1 | OK q0.02 | OK | ACTIONABLE | step why PAYOFF_NO_QUANTITY |
| 12-04-1505z | 15:07:43.88 | 163 | 0.3/0.0733 | 0.32/0.2357 | -0.0090/+0.0110 | UP @0.15 | 1057 | 0.02 | +0.0078/+0.0078 (q 0.02) | +0.0078 | 0.004 | True | 0 | OK q0.02 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.14 (0.96−held_avg cap); step why PAYOFF_NO_QUANTITY |
| 12-04-1505z | 15:08:15.31 | 193 | 0.38/0.0941 | 0.32/0.2357 | +0.0502/-0.0098 | DOWN @0.70 | 10 | 0.04 | +0.0070/+0.0070 (q 0.06) | +0.0073 | 0.1 | False | 0 | OK q0.04 | — | STALE | live ask 0.72 > decision ask; light-side maker resting @0.69 (0.96−held_avg cap) |
| 12-04-1525z | 15:25:57.64 | 56 | 0.12/0.0438 | 0/0 | +0.0762/-0.0438 | DOWN @0.60 | 1272 | 0.12 | +0.0015/+0.0015 (q 0.12) | +0.0022 | 0.061 | True | 0 | OK q0.12 | — | STALE | fill landed in this step (pre-fill snapshot) |
| 12-04-1525z | 15:26:08.44 | 68 | 0.12/0.0438 | 0.07/0.0434 | +0.0328/-0.0172 | DOWN @0.58 | 1202 | 0.05 | +0.0026/+0.0026 (q 0.05) | +0.0029 | 0.041 | False | 0 | WORST_BELOW_MARGIN q0.02 | — | STALE | live ask 0.59 > decision ask; light-side maker resting @0.57 (0.96−held_avg cap); step why PAYOFF_NO_QUANTITY |
| 12-04-1525z | 15:26:25.91 | 86 | 0.18/0.063 | 0.14/0.0853 | +0.0317/-0.0083 | DOWN @0.70 | 93 | 0.03 | +0.0029/+0.0029 (q 0.04) | +0.0031 | 0.051 | False | 2 | WORST_BELOW_MARGIN q0.01 | OK | ACTIONABLE | light-side maker resting @0.61 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:26:31.04 | 91 | 0.18/0.063 | 0.14/0.0853 | +0.0317/-0.0083 | DOWN @0.70 | 1188 | 0.03 | +0.0029/+0.0029 (q 0.04) | +0.0031 | 0.029 | False | 1 | WORST_BELOW_MARGIN q0.01 | OK | ACTIONABLE | light-side maker resting @0.61 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:26:37.90 | 96 | 0.18/0.063 | 0.14/0.0853 | +0.0317/-0.0083 | DOWN @0.61 | 10 | 0.03 | +0.0064/+0.0064 (q 0.04) | +0.0066 | 0.015 | True | 0 | WORST_BELOW_MARGIN q0.02 | — | STALE | fill landed in this step (pre-fill snapshot); live ask 0.62 > decision ask; light-side maker resting @0.6 (0.96−held_avg cap) |
| 12-04-1525z | 15:26:48.54 | 108 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.46 | 388 | 0.03 | +0.0048/+0.0048 (q 0.03) | +0.0050 | 0.011 | True | 7 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:26:53.68 | 114 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.44 | 1166 | 0.02 | +0.0054/+0.0054 (q 0.03) | +0.0056 | 0.055 | False | 6 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:26:58.81 | 119 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.55 | 1187 | 0.03 | +0.0021/+0.0021 (q 0.03) | +0.0023 | 0.004 | False | 5 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:27:03.95 | 124 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.49 | 430 | 0.03 | +0.0039/+0.0039 (q 0.03) | +0.0041 | 0.034 | False | 4 | WORST_BELOW_MARGIN q0.02 | — | STALE | live ask 0.51 > decision ask; light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:27:09.07 | 129 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.57 | 1171 | 0.03 | +0.0015/+0.0015 (q 0.03) | +0.0017 | 0.012 | True | 3 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:27:14.21 | 134 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.52 | 80 | 0.03 | +0.0030/+0.0030 (q 0.03) | +0.0032 | 0.034 | False | 2 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:27:19.34 | 139 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.45 | 1024 | 0.03 | +0.0051/+0.0051 (q 0.03) | +0.0053 | 0.022 | True | 1 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:27:24.50 | 144 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.54 | 1050 | 0.03 | +0.0024/+0.0024 (q 0.03) | +0.0026 | 0.04 | False | 0 | WORST_BELOW_MARGIN q0.02 | — | STALE | live ask 0.55 > decision ask; light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:27:34.80 | 155 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.45 | 408 | 0.03 | +0.0051/+0.0051 (q 0.03) | +0.0053 | 0.012 | False | 2 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:27:39.96 | 160 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.58 | 944 | 0.03 | +0.0012/+0.0012 (q 0.03) | +0.0014 | 0.038 | True | 1 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:27:45.13 | 165 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.53 | 143 | 0.03 | +0.0027/+0.0027 (q 0.03) | +0.0029 | 0.012 | True | 0 | WORST_BELOW_MARGIN q0.02 | — | HINDSIGHT/ARTIFACT | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:28:52.10 | 232 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.50 | 1138 | 0.03 | +0.0036/+0.0036 (q 0.03) | +0.0038 | 0.036 | False | 3 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:28:57.24 | 237 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.57 | 95 | 0.03 | +0.0015/+0.0015 (q 0.03) | +0.0017 | 0.011 | False | 2 | WORST_BELOW_MARGIN q0.02 | OK | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:29:02.39 | 242 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.62 | 350 | 0.03 | +0.0000/+0.0000 (q 0.03) | +0.0002 | 0.014 | False | 1 | WORST_BELOW_MARGIN q0.02 | WORST_BELOW_MARGIN | ACTIONABLE | light-side maker resting @0.35 (0.96−held_avg cap); step why HEAVY_SIDE_BELOW_COST |
| 12-04-1525z | 15:29:09.26 | 247 | 0.18/0.063 | 0.21/0.1277 | -0.0107/+0.0193 | UP @0.30 | 1050 | 0.02 | +0.0097/+0.0097 (q 0.03) | +0.0099 | 0.02 | False | 0 | OK q0.05 | — | STALE | fill landed in this step (pre-fill snapshot) |
| 12-04-1525z | 15:29:21.61 | 260 | 0.3/0.0924 | 0.23/0.1417 | +0.0659/-0.0041 | DOWN @0.79 | 80 | 0.03 | +0.0095/+0.0095 (q 0.07) | +0.0098 | 0.007 | False | 0 | OK q0.07 | — | STALE | fill landed in this step (pre-fill snapshot) |
