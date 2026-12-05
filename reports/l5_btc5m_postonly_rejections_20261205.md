# BTC5m post-only rejections: cause, economic value, and the correction (5 Dec 2026)

**Status.** Research plus one default-off, report-only commit on the local branch `l5-btc5m-next` (`68d9da418`, off `8f2cbe6f6`). Nothing is pushed, deployed or armed. Logs were read only. The live release `8f2cbe6f6` and its branch are untouched.

**Labels.**
- Venue states, timestamps and STEP books are logged facts.
- Every "would have filled" figure is MODELED: a fill whenever the offer reaches the price, with no queue.
- Settled values are leg sums of window outcomes. They are not realized P&L.

## 0. Answer in one paragraph

**32.5% of our post-only BUYs are rejected by the venue: 770 of 2,366 orders in 131 windows.** The 1500z A/B rate was 29.3% (106 of 362).

**The cause is the book moving onto our price between decision and venue insert, not a quoting error.**
- No rejected order was priced at or through the offer at decision (0 of 770).
- No self-cross was found.
- The book used for pricing was 0.04 s old.
- Submission latency, decision to venue insert, is the driver: median 1.82 s for rejected orders against 0.60 s for accepted ones.
- Most of that latency comes from **sequential submission within a step**. The second order of a step reaches the venue a median 2.0 s after the decision and is rejected 40.7% of the time; the first order, 27.6%.

**The rejections are protective.**
- Had the rejected bids rested one tick back, 80% would have filled (MODELED).
- Those fills: −6.7 c/contract settled [−10.2, −3.3], and −6.1 c at +30 s [−7.4, −4.8].
- In dollars: −$0.0171/window, i.e. **−$4.93/day [−8.24, −1.52] at 288 windows/day**.
- Had they been accepted at their own price: −3.5 c settled [−6.6, −0.4], against −0.6 c [−3.3, +2.0] for accepted orders that actually filled.

So clamping, re-pricing on reject, and cutting latency would each buy fills **worse than our average fill**.

**No economically justified price or latency correction exists, and none is implemented.** A pre-registered hold-off after a rejection also **FAILS** (§5).

The one change made is observability: the STEP line can now carry the evaluator and arm blocks (§6). It is default-off and changes no decision.

## 1. Data

- **Logs:** every lane log source of the 131-window settled study (`reports/evidence/residual_paths_20261205/dataset_summary.json`) plus the 1500z–1655z A/B logs. They are merged and deduplicated with `scripts/l5_btc5m_eval/live/campaign_monitor.py --save-merged`. The source list is in `reports/evidence/next_improvement_20261205/log_sources.txt`.
- **Coverage:** 12 campaigns, 21 Nov – 5 Dec, including:
  - 2026-12-04_1800z (the 1800z–1955z campaign);
  - 2026-12-05_0230z (R1);
  - the 1500z A/B.
- **Order states:** each window's `L5_BTC5M_SESSION_REPORT.orders[]`: `venue_state`, `createTime`, `insertTime`, `lastTransactTime`, price, side, `sent_post_only`.
- **Join:** each order is joined by venue id to the STEP that placed it. That STEP gives:
  - decision time = window start + `t_in_window_s`;
  - the authenticated book it was priced on (`pricing`, with `stream_age_s`);
  - `depth`, re-read after placement and the fill poll;
  - the public book.
- **Outcomes:** `windows_131.csv.gz` `out_up_won`.
- **Script:** `scripts/l5_btc5m_eval/live/postonly_rejections.py`. Full output: `reports/evidence/next_improvement_20261205/postonly_rejections_output.txt`. Per-order table: `postonly_orders_joined.tsv.gz`.

**Venue mechanics.** The venue quotes YES only. An UP buy at p is a YES bid at p; a DOWN buy at p is a YES **sell** at 1 − p. A post-only UP buy is rejected if the YES ask is ≤ p at insert; a DOWN buy if the YES bid is ≥ 1 − p. The executor already refuses, before sending, any post-only order at or through the authenticated offer at decision (`auth_post_only_guard`).

## 2. Causes, per rejection (first match wins; the venue reports no reason)

| Cause | Rule | Count | Share |
|---|---|---|---|
| Book moved, seen | ≥ 1 tick below the offer at decision; at or through it in the post-step book | **666** | **86.5%** |
| Book moved, not seen in a snapshot | ≥ 1 tick below at decision and after the step, and on the public book | 80 | 10.4% |
| Auth book behind the public book | public book already at or through at decision | 24 | 3.1% |
| Self-cross (our own opposite-side order live at insert with p + p' ≥ 1) | | 0 | 0% |
| At or through at decision (quote construction, tick or rounding) | | 0 | 0% |

**Stale pricing is not the cause.** Auth-book age at decision has a median of 0.038 s (rejected) against 0.036 s (accepted), and no order was priced on a book older than 1 s.

**Quote construction is not the cause.**
- 762 of 770 rejected orders **joined our side's bid**, 1 tick below the offer on a 1-tick spread.
- Orders placed below the bid are rejected 2.7% of the time, against 36.8% for joins.
- Rejection is 37.2% at a 1-tick margin and 22.7% at a margin of 2 ticks or more.
- None was at or through at decision, so there are no tick or rounding errors.
- The completion and recovery paths reject at similar or lower rates. RECOVERY_MAKER: 3 of 20. The STRADDLE_COMPLETING_CROSS step reason: 10 of 24 (a post-only leg in that step, not a taker).

**Latency is the driver.** createTime → insertTime is 2 ms in both groups, so the delay is all on our side, before the order is sent.

| Order | n | Rejected | Decision → venue, median / p90 |
|---|---|---|---|
| First order of the step, no cancel before it | 1,483 | 27.6% | 0.49 s / 1.56 s |
| Second or later order of the step | 868 | **40.7%** | **2.02 s / 4.30 s** |
| First order after a cancel in the step | 15 | 46.7% | 2.54 s |

Rejection rate by latency bucket:

| Latency | < 0.5 s | 0.5–1 s | 1–1.5 s | 1.5–2 s | 2–3 s | > 3 s |
|---|---|---|---|---|---|---|
| Rejected | 25.1% | 27.6% | 35.9% | 43.5% | 39.7% | 35.1% |

The executor places a step's orders one after another. Each placement does its own account and exposure reads, so the second leg waits for the first.

Even at under 0.5 s, a quarter of joins are rejected. On a 1-tick spread the offer reaches our bid within half a second about a quarter of the time.

By campaign the rate ranges from 22.6% to 40.5%. The large campaigns are 29.3–40.5%: 1800z 29.8%, R1 0230z 30.3%, A/B 29.3% (`postonly_by_campaign.txt`).

## 3. What the controller did next on that side (770 rejections)

| Next action | Count |
|---|---|
| Re-placed at the very next step: filled | 51 |
| Re-placed at the very next step: rejected again | 31 |
| Re-placed at the very next step: cancelled | 9 |
| Re-placed at a later step | 654 |
| Nothing more on that side in the window | 25 |

The re-placed price is a median **4 ticks lower** than the rejected one. The controller re-prices from the new, lower book. A rejection therefore costs a missed fill at the old price, and the requote buys lower.

## 4. Economic value of the rejected orders (MODELED)

| Counterfactual | Filled | Settled per contract | +30 s side-mid markout | +60 s |
|---|---|---|---|---|
| **Re-sent one tick back**, held to the next same-side placement or 30 s | 613 of 770 (80%) | **−6.7 c [−10.2, −3.3]** | **−6.1 c [−7.4, −4.8]** | −5.8 c [−7.6, −4.1] |
| Accepted at its own price (zero latency) | assumed all | −3.5 c [−6.6, −0.4] | −2.6 c [−3.7, −1.5] | −3.0 c [−4.6, −1.5] |
| Reference: accepted post-only orders that actually filled | 1,080 | −0.6 c [−3.3, +2.0] | | |

**Time split.**

| Half | Rejected | One tick back, settled | +30 s | Own price, settled |
|---|---|---|---|---|
| First (< 2026-12-04-1830z) | 440 of 1,259 (34.9%) | −6.7 c [−11.1, −2.3] | −6.2 c | −4.2 c |
| Second | 330 of 1,107 (29.8%) | −6.8 c [−12.3, −1.2] | −6.0 c | −2.5 c [−7.4, +2.4] |

**By campaign.**
- The one-tick-back **+30 s markout is negative in all 6 large campaigns**, from −3.9 c to −8.0 c.
- Settled value is noisier: it is positive in 0315z (+1.3 c) and 1800z (+2.1 c).

**Dollars.** One tick back would have added −$2.24 over 131 windows, i.e. −$0.0171/window [−0.0286, −0.0053], or **−$4.93/day [−8.24, −1.52]** at 288 windows/day. This is an upper bound on fills, because there is no queue.

**Reading.** A rejection means the offer moved down onto our bid: the side was being sold. That is the momentum and adverse-selection class already measured (calibration: deteriorating while resting −13 c; a side that fell ≥ 20 c is −1.3 c). A bid that survived the move would have filled into it.

**Corrections and their effect:**
- **Clamp to best ask − 1 tick at send:** −6.7 c/contract. Rejected.
- **Re-price once on reject:** the same class. Rejected.
- **Faster sending or parallel legs:** turns rejections into own-price fills, about −3.5 c. Rejected.
- **Converting a rejected maker order to a taker:** forbidden by the owner, and not done. Its value would be worse still: it pays the spread plus the fee into the same move.

## 5. Pre-registered hold-off after a rejection: FAILS

- **Pre-registration:** `reports/l5_btc5m_postonly_reject_holdoff_preregistration_20261205.md`, commit `266208e7d`, sha256 `8abf1641ee1c728f397a288fadfe3b80c05f95692ef569441f90381a3eef619c`. It was committed before the outcome was computed.
- **Script:** `scripts/l5_btc5m_eval/live/reject_holdoff_test.py`. Output: `reject_holdoff_test_output.txt`.
- **H-R1:** our non-recovery fills from orders placed within H s after a same-side rejection settle worse.

| H | After-reject fills | Difference per contract | First half | Second half | Beats random drops | Replay value |
|---|---|---|---|---|---|---|
| 15 s | 438 | −2.3 c [−8.7, +4.9] | −8.2 c | +4.4 c | 84% | +$0.91/day [−1.10, +2.83] |
| **30 s (primary)** | 625 | **+0.9 c [−6.3, +8.4]** | −3.6 c | **+5.8 c** | **1.9%** | +$0.09/day [−2.27, +2.33] |
| 60 s | 740 | −2.2 c [−10.0, +6.1] | −9.0 c | +4.9 c | 100% | +$1.01/day [−1.31, +3.29] |

**Verdict: FAIL on all four pre-registered conditions (a–d).** Rejections happen in 122 of 130 windows, so "after a reject" covers most fills and carries no signal. No hold-off is implemented.

## 6. The change made: STEP-log observability (`l5-btc5m-next` `68d9da418`)

The executor computes `action_eval` (with `L5_BTC5M_ACTION_EVAL=SHADOW`), `no_avg_down_arm` and `lock_grow`, but the runner's STEP line never carried them. This forced the 2200z campaign to drop the evaluator, and its first-STEP check to be rewritten.

**`L5_BTC5M_STEP_LOG_EVAL=YES`** (exact spelling) adds those three keys to the STEP line, each only when the executor reported it.

| | Detail |
|---|---|
| Unset, or any other spelling | The STEP line is built exactly as before. |
| Decisions | Never changed. |
| Size cost | About 2–4 KB more per STEP while the evaluator is on. |
| Tests | 20 in `tests/test_l5_btc5m_step_log_eval.py`:<br>• off for every other spelling;<br>• copies exactly the three blocks;<br>• invents nothing;<br>• non-mapping safe;<br>• reads only its own switch;<br>• end-to-end runner sessions in the default configuration **and in the 2200z campaign configuration** (evaluator SHADOW, guard ALTERNATE, lock YES): every STEP field other than the three blocks, and every order sent, is identical with the switch off and on. |
| Parity, 12,000 states (`scripts/l5_btc5m_eval/release/parity_driver.py`, states from `reports/evidence/release_8f2cbe6f6_20261205/gen_states.py`) | `decide()` output byte-identical between 8f2cbe6f6 and `l5-btc5m-next` for R2, R2_GUARD, R2_GUARD_EVAL and R2_EVAL (`parity_12000_states.txt`). The controller is unchanged; the change is in the runner's log line only. |
| Regression | `pytest tests/ -q -k "btc5m or action_value"` in `/home/user/wt-next`: see `regression_l5-btc5m-next.txt`. |
| Patch | `reports/evidence/next_improvement_20261205/l5-btc5m-next_8f2cbe6f6..68d9da418.patch` |

**Live validation.** It can be run with variables only, on a release that contains `68d9da418`: set `L5_BTC5M_STEP_LOG_EVAL=YES` with `L5_BTC5M_ACTION_EVAL=SHADOW` in any campaign.
- **Pass:** every STEP carries `action_eval`, and `no_avg_down_arm`/`lock_grow` when they are configured.
- **Check:** the campaign monitor's LOGGED and REPLAYED evaluator agreement agree.
- No order-level effect is possible.

## 7. What would actually reduce the cost of rejections

Nothing, economically. A rejection is the venue refusing to let our join fill into a down-move, and that refusal is worth about +$4.9/day of avoided adverse fills (MODELED).

The rejection rate is a **symptom of the same adverse selection** that makes the residual the largest blocker (`reports/l5_btc5m_next_improvement_20261205.md`). It is not a separate defect. It should not be "fixed" for its own sake.

The campaign monitor now reports it per window (`rej`, from SESSION_REPORT pull D).
