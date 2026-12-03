# RC1 live validation packet: maker-only candidate and adaptive maker/taker completion (3 Dec 2026)

**Status: prepared. NOT deployed, NOT armed, NOT approved.** Production was not touched:
* no Railway call;
* no order;
* no deploy.

Production at the time of writing: `release/pmus-edge-taker-86601f8a8 @ 09425965d` (IOC edge-taker campaign, ends 4 Dec ~06:15Z).

Labels:
* **SIMULATED**: replay of recorded books, nothing filled.
* **MODELLED**: reward estimate.
* **LIVE**: venue fills. A locked pair is realized only at settlement or redemption.

Nothing in this file is realized P&L.

## 0. Answer

1. **Adaptive taker completion is not a material improvement on the recorded data.** On the only time-series tapes with both books and settlement, the difference from maker-only is:
   * **+$0.008** with the 0.2 clip and the vol pause off: 3 IOC completions, 0.6 contracts, 2 of 15 markets changed;
   * **$0.000** with the vol pause on: no completion qualified outside a pause;
   * **−$0.04** in the 1-contract size sensitivity.

   The tapes are 15 ATP Challenger / ITF markets, 11.7 market-hours, 29 Nov. The sample is far too small to call a sign: **inconclusive**.
2. **Why it cannot move the result much: the completion it adds is the one that was going to happen anyway.**
   * The opposite ask only falls to `0.97 − held average − fee` when the held leg has gained.
   * The losing residuals, which carry every loss in A, never meet the condition. Residual at settlement is **identical** in A and B: 3.6 contracts / $2.35 cost in 5 markets with the pause off, and 1.2 contracts / $0.68 with it on.
   * B shortens time-to-complete on the episodes it touches: median 271 → 180 s with the pause off, and 182 → 90 s at clip 1. It turns a favourable directional residual into a locked pair at the ask. That is variance reduction, with no evidence of expectancy gain (CLAUDE.md: residual exposure has no demonstrated skill).
3. **Fees at our size.** The taker fee is banker's-rounded per order (`pmus_fees.taker_fee_order`):
   * 0.2-contract IOCs cost **$0.00**;
   * 0.4 contracts cost $0.01 (2.5c/ct);
   * 1 contract at 0.5 costs $0.02.

   The pair-cap-after-fee rule never bound in the replay: 0 passes inside the cap before the fee and outside it after.
4. **The 3 Dec min-lac live sequence cannot be replayed.** No book tape of it exists, in the repo or in scratch. The arithmetic of the sequence:
   * the held NO averaged 0.695 (0.2@0.78 + 0.2@0.61);
   * the maker completion needed YES ≤ 0.275, and it filled at 0.27 (pair 0.965, locked +$0.014, residual 0);
   * B would have crossed only at a YES ask ≤ 0.25 (0.4 qty: fee $0.01, i.e. 2.5c/ct);
   * after the first NO fill alone (avg 0.78) the maker needed ≤ 0.19, and B needed an ask ≤ 0.19 (0.2 qty: fee $0.00).

   Whether such an ask printed is unknown.
5. **Code.** B is implemented as `PMUS_ADAPTIVE_TAKER_COMPLETE` (default OFF) in `src/pmus_sports_two_sided.py`, with 29 unit tests. The full regression has the same 26 pre-existing failures as the baseline; 0 new, 0 fixed.
6. **Recommendation.** Validate the **maker-only candidate (i)** first. Run (ii) only as a separately authorised window, and only if the owner wants live evidence of the completion invariants. The data do not show (ii) to be better.

## 1. Branches and exact SHAs

| Item | Branch | SHA |
|---|---|---|
| Base (production) | `release/pmus-edge-taker-86601f8a8` | `09425965d52868e9c5fe2f5f74f2a9a65cde6d90` |
| Code commit (flag, tests) | `dev/l5-rc1` | `1da5fb376fa61301195878e5d0d5f479ab6b5e2c` |
| **Release candidate** | `release/pmus-rc1-1da5fb376` | **`0953f3d58862879c9cfe27daefaf2b2498012e74`** |

* The release is the code commit plus one `deploy/pmus_spring_l5/DEPLOY_TRIGGER` line. This mirrors `release/pmus-edge-taker-86601f8a8`, which is `86601f8a8` plus a trigger line.
* The release's diff against production `09425965d` touches four files:
  * `src/pmus_sports_two_sided.py`;
  * `src/pmus_micro_executor.py` (one stage name added to the IOC tuple);
  * `tests/test_pmus_adaptive_taker_complete.py`;
  * the trigger line.
* No limit or threshold default changed.
* This document and the replay are committed on `dev/l5-rc1` after the code commit. They are not part of the release.

## 2. Completion comparison (SIMULATED)

### Data and harness

There is no new simulator. `rc1_completion_20261203/completion_cmp.py` extends the existing ATP-hybrid replay harness, `sim.py`. That harness is copied unchanged from `analysis/l5-atp-hybrid-20261203 @ 1beac1765`, and it reproduces that branch's published A figures exactly: −$0.652 with the pause on, −$1.780 with it off, 2.8 / 16.8 contracts.

The harness's maker is the favourite-simple profile (min edge 0, AS 0):
* ladder 3 at touch − 1 tick, clip 0.2;
* pairing hedge at the highest tick with price + held average ≤ 0.97;
* $1 residual and $12 caps through `pmus_rn1_replica.committed`.

| Arm | Rule |
|---|---|
| A, maker-only completion | the hedge rests at the touch or below while price + held average ≤ 0.97 |
| B, adaptive | as A, plus: on an engine pass with an unpaired leg and no vol/jump pause, if light-side ask + held average + taker fee/ct ≤ 0.97, the resting hedge is cancelled and an IOC is sent for min(unpaired, displayed ask size). It fills at the next sample's ask if that is ≤ the limit (sim.py's taker model). It is not retried on the same (bid, ask, inventory). |

Tapes are committed under `rc1_completion_20261203/tapes/` (gzip copies of the scratch recordings; sha256/16 below):
* **FIT**, 29 Nov 14:00–15:45Z tri-venue frames, ~3 s: 15 selectable in-play ATP Challenger / ITF markets, 11.7 market-hours, all settled. Hashes `54fcd9d48a1124be`, `5e6a26de27acaac1`.
* **TEST**, 2 Dec 18:12–18:46Z capture: 3 ITF markets, 0.6 market-hours. **0 fills in every arm.**

`books_20261203.json` (order-size branch) is a single snapshot per market, not a time series, so it cannot replay completion. No NBA, NHL or ATP main-tour tape with both books exists.

To reproduce:

```
python3 analysis/l5/sports/rc1_completion_20261203/completion_cmp.py
```

Output is in `output.txt` and `result.json`.

### Totals (FIT, 15 markets, 11.664 market-hours; "settled net" = cash + venue settlement value − fees)

| Config | Arm | Pairs (ct) | Avg pair cost | Fees $ | Residual at settlement | Settled net $ | Net $/mh | TTC median / p75 (s) | Episodes closed / open at end | IOC completions (ct) |
|---|---|---|---|---|---|---|---|---|---|---|
| clip 0.2, vol pause on (0.03) | A | 0.8 | 0.9675 | 0 | 1.2 ct, $0.678, 2 mkts | −0.652 | −0.056 | 150 / 663 | 3 / 2 | — |
| | B | 0.8 | 0.9675 | 0 | 1.2 ct, $0.678, 2 mkts | −0.652 | −0.056 | 150 / 663 | 3 / 2 | 0 (632 passes paused) |
| clip 0.2, vol pause off | A | 6.6 | 0.9446 | 0 | 3.6 ct, $2.346, 5 mkts | −1.780 | −0.153 | 272 / 854 | 14 / 5 | — |
| | B | 6.6 | 0.9434 | 0.00 | 3.6 ct, $2.346, 5 mkts | **−1.772** | −0.152 | 180 / 854 | 14 / 5 | 3 (0.6) |
| clip 1 (size sensitivity), pause off | A | 11.0 | 0.9839 | 0 | 7.0 ct, $4.887, 6 mkts | −2.710 | −0.232 | 182 / 768 | 10 / 6 | — |
| | B | 11.0 | 0.9830 | 0.05 | 7.0 ct, $4.887, 6 mkts | **−2.750** | −0.236 | 90 / 768 | 10 / 6 | 3 (4.0) |

**B − A settled net, per-market paired bootstrap, 90% CI:**

| Config | B − A | 90% CI | Markets that differ |
|---|---|---|---|
| Pause on | $0.000 | — | 0 of 15 |
| Pause off | +$0.008 | [0.00, +0.02] | 2 of 15 |
| Clip 1 | −$0.04 | [−0.14, +0.02] | 2 of 15 |

TEST (2 Dec): no fills in A or B in any configuration.

### Per market (FIT, clip 0.2, vol pause off; markets with fills)

TTC = median time-to-complete per closed episode. "Open" = an imbalance episode still open at the tape end, i.e. a residual taken to settlement.

| Market | Arm | Pairs | Avg pair cost | Fees | Residual ct | Settled net $ | TTC median s | Open |
|---|---|---|---|---|---|---|---|---|
| atp-iirvas-antche | A=B | 0.0 | — | 0 | 1.40 | −0.994 | — | 1 |
| atp-jma-benjon | A=B | 1.4 | 0.946 | 0 | 0 | +0.076 | 60 | 0 |
| atp-johspe-ediamb | A=B | 0.0 | — | 0 | 0.60 | −0.276 | — | 1 |
| atp-josshe-petjov | A | 0.6 | 1.010* | 0 | 0 | −0.006 | 1102 | 0 |
| | B (1 IOC) | 0.6 | 1.007* | 0.00 | 0 | −0.004 | 1073 | 0 |
| atp-juaher-nichol | A=B | 0.0 | — | 0 | 0.20 | +0.022 | — | 1 |
| atp-mareha-karibr | A=B | 2.0 | 0.935 | 0 | 0 | +0.130 | 300 | 0 |
| atp-robgun-cemilk | A | 1.0 | 0.941 | 0 | 0.40 | −0.194 | 122 | 1 |
| | B (2 IOC) | 1.0 | 0.935 | 0.00 | 0.40 | −0.188 | 33 | 1 |
| atp-tomtal-micsav | A=B | 0.6 | 0.967 | 0 | 0 | +0.020 | 603 | 0 |
| itfwo-aleart-arabah | A=B | 0.6 | 0.875 | 0 | 1.00 | −0.570 | 1054 | 1 |
| itfwo-ilisag-majrad | A=B | 0.4 | 0.970 | 0 | 0 | +0.012 | 270 | 0 |

\* The average pair cost is avg YES + avg NO over the whole inventory. When later same-side extends are averaged in it can exceed the 0.97 at which each hedge was placed. It is not a per-pair FIFO cost.

### Reading

* Every loss in both arms comes from **residuals held to settlement on the losing side**: iirvas, johspe, aleart, robgun.
* A taker completion qualifies only when the opposite ask is cheap, i.e. when the held leg is winning. B cannot reach the losing residuals, so it leaves them unchanged.
* The few completions it adds change the result by fractions of a cent and pay the spread that the resting maker hedge would have earned. At clip 1 that is visible (mareha-karibr −$0.05).
* Sample: 15 markets, 2 changed, one 1.75 h tape that is in-sample for these parameters. **Inconclusive**, and not evidence of a positive effect.

## 3. The flag (code, `dev/l5-rc1` @ `1da5fb376`)

`PMUS_ADAPTIVE_TAKER_COMPLETE` (default `0`). It acts only when all of the following hold:
* the flag is set;
* `PMUS_TWO_SIDED_ALLOW_TAKER=1`, the existing final-gate authorization; without it `final_gate` returns `taker_not_authorized`;
* the favourite-simple profile is in force (`PMUS_BEST_BID_ACQ=favorite` + `PMUS_BEST_BID_ACQ_SIMPLE=1`).

`Engine._atc_pass` runs on the best-bid pass after the edge-taker pass:
* **Completion only.** It acts only when YES ≠ NO, and buys only the light side. It never opens or extends, and it never buys the held side.
* **Size.** qty = min(unpaired, displayed ask size, clip, `completion_room`), where `completion_room` is the held imbalance minus same-side resting and reserved orders. A resting same-side maker completion is cancelled first, and its fills are read back. If a fill raced the cancel, the pass re-decides on the next step.
* **Price.** ask + held average + `pmus_fees.taker_fee_order`/ct ≤ `PMUS_BEST_BID_ACQ_PAIR_CAP` (0.97). The final gate's own 0.97 pair-cost check also applies.
* **Execution.** A previewed IOC BUY (`stage adaptive_taker_complete`), sent through the edge taker's placement path in `Venue.place` → `pmus_micro_executor.place_limit_buy`. It refuses if the fresh ask is above the limit. An order still open one pass later is cancelled.
* **Gates.** The stage is **not** a completion stage, so every new-exposure gate applies:
  * submission lock: the timed window must be open; the completions-only grace does not count;
  * account-risk gate, combined exposure, at-risk budget, depth, scope;
  * safety latch, writer lease, shared halt;
  * the final gate: $12 per market, $1 residual, campaign $3 stop including resting orders, daily stop.

  It also declines under the following, and the maker path then runs unchanged:
  * any account block;
  * any new-exposure block except `max_markets` and `late:<x>` (the same risk-reducing exemption the maker hedge has);
  * any vol/jump pause;
  * the persisted edge-taker cumulative latch;
  * an edge-taker position in the market;
  * a pending reservation;
  * the same unfilled or refused opportunity.
* **Logs.** `ADAPTIVE_COMPLETE` lines record submitted / filled / no_fill / refused / declined, the latter once per reason.

**Tests.** `tests/test_pmus_adaptive_taker_complete.py`, 29 tests, cover:
* default off;
* flag-off pass never called;
* a declining pass leaves sends and log lines byte-identical;
* completion-only, light side only;
* qty ≤ residual / displayed / `completion_room`;
* pair cap judged after the fee;
* cancel-first, so the maker and taker never both rest;
* submission lock and completions-only grace;
* account-risk (step and per-order);
* safety latch, persisted taker latch, campaign and daily stops in the final gate, `ALLOW_TAKER` required, per-market spend;
* pauses and blocks;
* the no-retry rule;
* edge-taker position;
* the IOC body.

## 4. Regression

Full suite, sequential, `python -m pytest -q -p no:cacheprovider` (whole suite, no `-x`):

| Tree | Result |
|---|---|
| Baseline `09425965d` (worktree `w4rel`, `tests/`) | **26 failed, 8,578 passed**, 27 skipped, 1 xfailed (908 s) |
| RC code `1da5fb376` (repo root) | **26 failed, 8,607 passed**, 27 skipped, 1 xfailed (471 s) |

* 8,607 − 8,578 = 29, the new tests.
* **The failing set is identical**: `diff` of the sorted FAILED lists is empty, with 0 new and 0 fixed. The failures are the known pre-existing ones (spread scanner, deploy fall-through guard without `httpx`, and others).
* On the release SHA `0953f3d58`, the new tests and the edge-taker tests give 80 passed. The release adds only the trigger line.

## 5. Proposed markets and windows, 4 Dec after 06:15Z (read-only)

**Source.**
* Public gateway read at 2026-12-03 12:27–12:32Z, ≤ 1 req/s, no key. Script: `rc1_completion_20261203/markets_20261204/eligible_read.py`; data in `eligible_markets_20261203.json.gz`, sha256/16 `426b62978ab8e763`.
* Intl mapping uses the engine's own `pmus_sports_xv.resolve_market` (exact-slug and two-sided resolvers; the participant matcher is off by default), against the public gamma API. Script: `map_and_book.py`; data in `atp_4dec_map.json`.
* Books are a **pre-match snapshot, about 20 h before start**. They are not representative of live liquidity.

**Reward programme.** Every ATP/WTA singles market has the same programme:
* `liquidityProgram`, `live` pool $184 and `day_of` pool $40 per period;
* target 19,000, discount factor 0.3, no max spread;
* active 2026-10-18 → 2026-12-05T00:00Z.

MODELLED payable at clip 0.2 is **≈ $0** (ATP_HYBRID §3: P(UTC day ≥ $1) ≈ 0.01 at 4 market-hours). No reward is assumed in any economics here.

**Prioritised.** These are ATP singles with an independent intl fair mapped and a book mid inside the 0.20–0.80 selection band:

| Priority | Slug | Start (UTC) | Intl fair mapped | Book 12:31Z (bid / ask, top size) | Why |
|---|---|---|---|---|---|
| 1 | `aec-atp-milkar-robcat-2026-12-04` | 4 Dec 10:00 | yes | 0.63×100 / 0.67×3 | tightest, deepest pre-match book; mid 0.65; favourite clear (simple profile has a side) |
| 2 | `aec-atp-ivaiva-maxwis-2026-12-04` | 4 Dec 10:00 | yes | 0.37×0.09 / 0.53×0.09 | mid 0.45, near-even; book thin pre-match |
| 3 | `aec-atp-vikdur-svygul-2026-12-04` | 4 Dec 09:00 | yes | 0.25×3 / 0.45×0.25 | mid 0.35; wide pre-match |
| afternoon alt | `aec-atp-nicjar-felalv-2026-12-03` | 4 Dec 15:00 | yes | 0.39 / 0.74 | mapped; wide pre-match |
| afternoon alt | `aec-atp-gonvil-pausan-2026-12-03` | 4 Dec 15:00 | yes | 0.51 / 0.86 | mapped; wide pre-match |
| not proposed | `aec-atp-filmis-haznaw-2026-12-03` (09:00), `aec-atp-johmon-thofau-2026-12-03` (08:30) | | yes | 0.16/0.89; empty | no usable book yet; recheck live |
| excluded | `aec-atp-kilfel-kaiweh-2026-12-04`, `aec-atp-luklop-jaclog-2026-12-03`, `aec-atp-petmak-adroet-2026-12-04`, `aec-atp-carzar-igomar-2026-12-03`, `aec-atp-stehai-stekoz-2026-12-03`, `aec-wta-julrie-ipeoz-2026-12-04` | | **no** | — | no intl fair, so the simple profile places nothing (`bb_no_fair`) |

* **US sports after 06:15Z on 4 Dec** (US evening, 5 Dec UTC): `aec-nba-phi-atl-2026-12-04` (00:00Z) and `aec-nba-sa-dal-2026-12-04` (02:30Z), live pool $30 at target 75,000, so the reward is negligible. The 3 Dec min-lac sequence is the only live NBA evidence for this profile: one sequence, +$0.014 locked, not settled-audited here. NHL games carry a $350 live pool but were negative or unmeasured in prior analysis. They are not proposed.
* **Proposed single window:**
  * `aec-atp-milkar-robcat-2026-12-04`, pinned;
  * `PMUS_TWO_SIDED_SUBMISSION_LOCK=window:2026-12-04T10:00:00Z/2026-12-04T12:30:00Z`;
  * backup, same window, if it is not live or the mid leaves the band at the start: `aec-atp-ivaiva-maxwis-2026-12-04`;
  * re-read the book and mapping at the window start; do not substitute a market without the owner.

**Plain economics.** No market here has *evidenced* positive net for this maker profile:
* in-sample tennis replay A is −10.6c/ct (−$0.15/mh with the pause off, −$0.056/mh with it on);
* the order-size analysis puts the net peak at $5–10 orders, above the $1 residual cap.

This is a bounded validation of execution and accounting, not a profit expectation.

## 6. Exact env

**(i) Maker-only candidate.** These are the variables that matter. Every variable not listed stays exactly as on the 3 Dec 04:51–06:15Z maker run.

```
PMUS_RN1_PIN=aec-atp-milkar-robcat-2026-12-04
PMUS_TWO_SIDED_MAX_MARKETS=1
PMUS_TWO_SIDED_SUBMISSION_LOCK=window:2026-12-04T10:00:00Z/2026-12-04T12:30:00Z
PMUS_BEST_BID_MODE=1  PMUS_BEST_BID_LEVELS=0  PMUS_BEST_BID_PAIR_ADMIT=1
PMUS_BEST_BID_ACQ=favorite  PMUS_BEST_BID_ACQ_HYST=0.02  PMUS_BEST_BID_ACQ_SIMPLE=1
PMUS_BEST_BID_ACQ_LADDER=3  PMUS_BEST_BID_ACQ_OFFSET_TICKS=1  PMUS_BEST_BID_ACQ_CLIP=0.2
PMUS_BEST_BID_ACQ_MIN_EDGE=0  PMUS_BEST_BID_ACQ_PAIR_CAP=0.97
PMUS_RN1_PAIR_CAP=0.97  PMUS_RN1_RESIDUAL_CAP_USD=1.00  PMUS_RN1_PER_MARKET_USD=12
PMUS_RN1_PILOT_LOSS_USD=3            # campaign stop, counts resting orders
# daily loss stop $15: the deployment's existing daily setting, unchanged by this RC
PMUS_TWO_SIDED_ACCOUNT_RISK=1        # enforced
PMUS_EDGE_TAKER=0  PMUS_EDGE_TAKER_ONLY=0
PMUS_TWO_SIDED_ALLOW_TAKER=0         # maker-only: the final gate refuses any non-post-only order
PMUS_ADAPTIVE_TAKER_COMPLETE=0       # or unset (default)
```

**(ii) Adaptive maker/taker candidate** = (i) plus the new flag. Because the code requires the existing authorization switch, the delta is:

```
PMUS_ADAPTIVE_TAKER_COMPLETE=1
PMUS_TWO_SIDED_ALLOW_TAKER=1         # final-gate authorization the flag requires
```

If the owner prefers a single-line delta, run (i) with `PMUS_TWO_SIDED_ALLOW_TAKER=1`. On the sports RN1 / best-bid path with `PMUS_EDGE_TAKER=0` and the new flag off, no path sends a non-post-only order: `step_market` returns after `_rn1_step` while the RN1 path is on, so the older two-sided path's taker exits (`_recover`, `two_sided_exit`) are not reached. The crypto lane is not configured and was not re-audited here. (ii) is then exactly (i) + `PMUS_ADAPTIVE_TAKER_COMPLETE=1`. Everything else, including every limit, is identical.

## 7. Limits (unchanged by this RC)

* $1 residual (unpaired) per market;
* $12 per market;
* pair cap 0.97, which (ii) applies *after* the taker fee;
* $3 campaign stop, counting resting orders;
* $15 daily;
* 1 market, 1 window, pinned;
* no automatic repeat or relaunch;
* submission lock window only;
* account risk enforced (=1);
* maker post-only except the (ii) completion IOC;
* late cutoff, watchdog, safety latch and final gate as deployed.

## 8. Success and stop criteria

**Stop immediately, relock, no repeat:**
* any automatic stop fires (campaign $3, daily $15, account risk, safety latch, halt);
* any non-post-only order other than `adaptive_taker_complete` under (ii), or any non-post-only order at all under (i);
* any `adaptive_taker_complete` submission that buys the heavy side, exceeds the unpaired quantity, or has a logged `pair_cost_after_fee` > 0.97;
* residual above $1 or market spend above $12 in the book;
* an uncertain or unreconciled submission that is still unresolved after one account read;
* the venue's position disagreeing with the book.

**Success** (validation, not profit):
* every order and fill reconciles to the venue;
* every unpaired episode is accounted separately: pairs, pair cost, fees, residual, time-to-complete;
* under (ii), every `ADAPTIVE_COMPLETE` line satisfies the invariants above, and declines show their gate;
* settlement-only net is labelled through `submitted → filled → settled → realized`, and is realized only after redemption;
* loss stays within the $3 campaign stop.

**Promotion.** Not on one window. A positive settled result on one market is not evidence of expectancy. Moving from (i) to (ii), or to more size or frequency, needs repeated clean windows and an action-by-action comparison.

## 9. Draft owner authorization (not given; for the owner to edit and sign)

> I authorize deploying the disarmed release candidate `release/pmus-rc1-1da5fb376 @ 0953f3d58862879c9cfe27daefaf2b2498012e74` to the existing PMUS sports probe service, locked, with the environment in section 6(i) (maker-only; `PMUS_ADAPTIVE_TAKER_COMPLETE=0`, `PMUS_TWO_SIDED_ALLOW_TAKER=0`, `PMUS_EDGE_TAKER=0`), after the current edge-taker campaign has ended and relocked. I authorize ONE live window for the pinned market `aec-atp-milkar-robcat-2026-12-04` (backup `aec-atp-ivaiva-maxwis-2026-12-04` only if I confirm it at the window start) from 2026-12-04T10:00:00Z to 2026-12-04T12:30:00Z, with these limits unchanged:
> * $1 residual;
> * $12 per market;
> * 0.97 pair cap;
> * $3 campaign stop counting resting orders;
> * $15 daily;
> * one market;
> * account risk enforced;
> * no automatic repeat or relaunch.
>
> The service relocks at the window end. The adaptive taker completion (section 6(ii)) is NOT authorized by this paragraph. It requires a separate, explicit authorization naming its own window. No capital, limit or allowlist change is authorized.

## Files

* `analysis/l5/sports/rc1_completion_20261203/`:
  * `completion_cmp.py`: the extension;
  * `sim.py`: the harness, unchanged copy;
  * `settle_extra.jsonl`;
  * `tapes/`: recorded books, gzip;
  * `result.json`, `output.txt`;
  * `markets_20261204/`: read scripts and data.
* Code and tests: see section 3.
