# Sports: does the BTC5m "no averaging down below our last fill" guard transfer? And event-driven whole-floor protection (5 Dec 2026)

**Status.** Research plus a default-off code change in a local worktree.
- Railway was read only: service config, deployment list and one log page. Nothing was set, deployed, restarted or pushed.
- No orders. No change to a money-capable service. Nothing committed in `/home/user/kalshi-arb-bot`.

**L5 fidelity status.** This is a Phase-2 adaptation question (a marginal-acquisition rule), not an L5 replication claim.

**Execution status.** No live sports campaign is proposed.

**Accounting labels.**
- **REPLAY**: recorded public books, conservative trade-through maker fills, settled at the real outcome. It is not P&L.
- **live-settled**: bot `FILL` rows from 14–30 Nov with a venue settlement. Subset replay on them is still a counterfactual.
- **MODELED**: the calibrated reward model. Never money.
- **PAID**: venue reward rows with status PAID. The only reward money.

## Verdicts

| Task | Verdict |
|---|---|
| 1. Guard transfer | **Does not transfer.** In sports, "below our last same-side fill" does not separate value. The guard improves settled P&L only by trading less. Random controls that remove the same contracts do as well or better: it beats **0%** of equal-volume and 0% of price-matched controls on R1, in both halves. Live fills are too thin and outcome-biased to show anything else. |
| 2. Reward-adjusted | Every policy stays negative. The guard cuts eligible live quoting time by 35% at R1 and 17% at RC. The calibrated reward falls $0.075 → $0.052 (R1) and $0.328 → $0.263 (RC). PAID is unchanged at $25.10 lifetime, $0 since 26 Nov. |
| 3. Event-driven whole floor | **Implemented, default off, tested.** In replay it closes **26 of the 32** floor-at-risk steps at R1 (22 with a realistic 5 s fill-discovery delay), and both RC steps. Settled P&L effect is **exactly $0.00**: in 218 markets no order placed before a lock ever filled below the floor. It is tail-risk protection, not profit. **The deployed sports lane does not contain `_payoff_whole_guard` at all.** |

---

## 1. Guard transfer

### 1.1 Rule and method

**Rule** (as in BTC5m, `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL`). A BUY priced below (our last fill on that side − tol) may only complete that side's deficit, net of the side's other outstanding orders. It may never extend.
- Main case: tol = 0 (**G0**).
- Sensitivity only: tol = 0.02 (**G2**).

The rule was applied in two ways:

1. **Sequential controller replay.** The guard runs *inside* the Phase 3/4 controller (`scripts/l5_sports_eval/guard_transfer.py`, class `GSim`).
   - Data: 218 settled tape markets.
   - Policies: R1 (1-contract clip), RC (cap-limited size) and R1+KP (Phase 4 whole floor).
   - Timing: 15 s steps, 1 s place / 5 s cancel latency.
   - A resting order the guard no longer wants is cancelled by the existing reconcile.
   - Control: the parent policy with fills dropped at random, matched on contracts per half, 100 seeds.
2. **BTC5m subset replay.** `scripts/l5_btc5m_eval/residual_paths/replay.py`, unchanged, run on each parent's fill stream and on the live fills (`scripts/l5_sports_eval/guard_transfer_eval.py`).
   - Fills are only dropped or truncated. Later completions shrink by exactly the amount the replayed deficit shrank.
   - Two controls, 200 seeds each:
     - **equal-volume**: the same extending contracts removed per market, chosen at random;
     - **price-matched**: the same, and also matched per 10 c price bucket.

Identity checks: the subset replay with no rule reproduces each parent's settled total exactly (asserted). `GSim` with no guard reproduces `KSim` exactly.

### 1.2 Sequential controller replay (REPLAY, 218 markets)

The pair / residual split is the sim's average-cost split. "Placebo" is random fill drops matched on contracts per half (100 seeds). "Beats" is the share of placebo seeds the policy is better than.

| Policy | Contracts | Settled $ | Pair / resid $ | Δ vs parent | Placebo mean (beats) | H1 Δ (beats) | H2 Δ (beats) |
|---|---|---|---|---|---|---|---|
| R1 | 1,290.5 | −40.37 | +2.21 / −42.58 | | | | |
| **R1+G0** | 739.4 | −27.05 | −23.31 / −3.74 | +13.32 | −24.77 (**37%**) | +0.35 (**4%**) | +12.97 (83%) |
| R1+G2 | 829.5 | −29.92 | −25.77 / −4.15 | +10.44 | | +1.85 | +8.59 |
| RC | 2,834.9 | −45.32 | −19.13 / −26.19 | | | | |
| **RC+G0** | 2,202.7 | **−78.75** | −48.79 / −29.96 | **−33.43** | −51.41 (**9%**) | −40.64 (6%) | +7.22 (76%) |
| RC+G2 | 2,297.3 | −75.34 | −44.18 / −31.16 | −30.01 | | −40.35 | +10.34 |
| R1+KP | 1,019.3 | −32.99 | +1.65 / −34.63 | | | | |
| **R1+KP+G0** | 602.8 | −19.81 | −16.25 / −3.55 | +13.18 | −20.92 (**56%**) | +1.11 (17%) | +12.07 (84%) |
| R1+KP+G2 | 659.6 | −21.11 | −17.79 / −3.31 | +11.88 | | +3.47 | +8.41 |

**Reading.**
- The guard removes 22–43% of contracts (G0). At clip 1 it stops nearly all cheap re-entry.
- The residual loss largely disappears, but the matched pairs turn negative: −23.31 at R1+G0. The pair now costs more than $1 because only the dearer side keeps being bought. The guard **moves** the loss into pair cost; it does not remove it.
- The sign flips between halves and between sizes. RC+G0 loses $33 more than RC, and H1 loses in every variant except R1.
- Against matched random thinning the guard is no better: 37% at R1, 9% at RC, 56% at R1+KP.

By sport (R1+G0 Δ vs placebo, from `tables.md` §A): tennis +2.45 (beats 90%), CBB +6.86 (59%), CFB −1.20 (1%). These come from 18–74 markets each. Not a basis for a sport filter.

### 1.3 BTC5m subset replay on the replay fill streams (REPLAY, 145 markets with fills, 200 seeds)

Each cell shows the rule's Δ, then the control mean with the share of controls the rule beats in brackets.

| Parent | Split | n | Δ G0 $ | Equal-volume control (rule beats) | Price-matched control (rule beats) | Δ G2 $ |
|---|---|---|---|---|---|---|
| R1 | ALL | 145 | +23.72 | +30.95 (**0%**) | +25.16 (**0%**) | +20.72 |
| R1 | H1 | 76 | +6.38 | +11.71 (0%) | +7.39 (0%) | +6.64 |
| R1 | H2 | 69 | +17.33 | +19.24 (0%) | +17.78 (0%) | +14.07 |
| RC | ALL | 145 | −2.32 | +8.16 (0%) | −2.69 (100%)\* | −0.56 |
| RC | H1 | 76 | −20.72 | −13.83 (0%) | −21.60 (100%)\* | −17.24 |
| RC | H2 | 69 | +18.40 | +21.99 (0%) | +18.91 (0%) | +16.68 |
| R1+KP | ALL | 145 | +20.58 | +26.16 (0%) | +20.98 (0%) | +19.12 |
| R1+KP | H1 | 76 | +5.09 | +8.82 (0%) | +5.14 (18%) | +5.48 |
| R1+KP | H2 | 69 | +15.49 | +17.34 (0%) | +15.84 (0%) | +13.64 |

\* The rule is above the price-matched mean by $0.37–0.88 on a −$2 to −$21 result. That is a near-tie, not evidence.

**Matched vs residual (FIFO), R1 ALL.**
- matched −15.94 → −3.57;
- residual −24.43 → −13.08;
- contracts 1,290.5 → 491.2 (−62%).

**Contrast with BTC5m.** There the same rule beat 100% of price-matched controls in OOS, FRESH and A/B. Here, removing *equally cheap* extending contracts at random gives the same or a larger gain. The sports gain is "trade less, extend less", which was already rejected as an explanation in Phase 3/4 (R1+LG placebo P = 0.50; R1+KP P = 0.45).

### 1.4 Marginal value per contract: does "below our last same-side fill" separate value?

Extending fills only. Value uses FIFO pairing: the matched part earns 1 − p − p_completer, and the unmatched part earns settlement − p. Values are in c/contract, with contracts in brackets.

| Data | No prior same-side fill | At or above last fill | **Below last fill** |
|---|---|---|---|
| BTC5m (reference, 130 windows) | +5.5 | +1.9 | **−3.5** |
| Sports R1, anchor at placement | −5.73 (145) | −4.44 (211) | −5.06 (431) |
| R1, H1 / H2 | −6.19 / −5.22 | −4.17 / −4.72 | **−2.65 / −7.44** |
| Sports RC, anchor at placement | −4.35 (868) | −2.63 (293) | **+3.04** (615) |
| RC, H1 / H2 | −4.14 / −4.61 | −3.11 / −2.05 | **+10.54 / −5.42** |
| Sports R1+KP | −5.73 (145) | −3.82 (147) | −5.70 (324) |
| **Live fills 14–30 Nov** (anchor at fill; 90 markets) | −19.13 (147.6) | −16.35 (35.5) | **−14.54** (76.5) |
| Live, era C 22–30 Nov (66 markets) | −8.38 (97.4) | −24.34 (19.5) | −19.16 (49.5) |
| Live, table tennis (26 markets) | −22.06 (45.2) | −13.71 (10.5) | −34.53 (17.5) |

- **No consistent separation.** Every category is negative. "Below" is sometimes the worst category (R1 H2, live table tennis) and sometimes the best (R1 H1, RC H1, live overall). It is never consistently worse in both halves.
- In live sports the worst category is **the first fill on a side** (−19 c), not averaging down. That matches earlier findings: the residual comes from never-completed openings (RN1 gap, one-sided markets −$43.41).
- Placement-time and fill-time anchors give the same table. With 15 s steps, at most one fill occurs per order.

### 1.5 Live fills (live-settled subset replay)

**Source.** `origin/analysis/sports-one-sided-20261201`: 1,234 bot `FILL` rows from 244 markets, 14–30 Nov, all from `pmus-spring-l5-probe`.

**Outcome known for 90 markets, 388 contracts:**
- 65 have a venue settlement price;
- 25 more are inferred from per-market venue realized, where it matches exactly one outcome;
- **154 markets are excluded**: 131 flat markets and 23 others, with no recorded outcome.

| Split | n | Δ G0 $ | Equal-volume control (beats) | Price-matched control (beats) | Δ G2 $ |
|---|---|---|---|---|---|
| ALL | 90 | +11.33 | +11.54 (0%) | +10.98 (100%) | −0.17 |
| A 14–17 Nov | 21 | +1.78 | +1.42 (100%) | +1.19 (100%) | +0.22 |
| B 17–21 Nov | 3 | 0.00 | — | — | 0.00 |
| C 22–30 Nov (RN1 controller) | 66 | +9.55 | +10.12 (0%) | +9.79 (0%) | −0.40 |
| table tennis | 26 | +7.15 | +7.34 (0%) | +7.30 (0%) | +0.34 |
| tennis | 36 | +3.03 | +2.98 (100%) | +3.10 (0%) | −0.34 |

**Too thin and biased to support the rule:**
- Outcomes exist mostly for markets that ended with a residual, so the sample is loss-selected.
- Only 63 extending below-last fills (76.5 contracts) are informative.
- On the most recent controller (era C) the rule loses to both controls.
- On the 154 unknown-outcome markets the guard would change 69 and remove 653 contracts. Its Δ there is bounded only to [−$14.20, +$5.05].
- G2 does nothing useful.

For reference, the live 30 s / 300 s markouts over 231 live fills were −0.37 c / −1.10 c. Fills are adversely selected in general, not specifically below the anchor.

**What was not repeated:** fair-value inputs, static extension filters, toxicity proxies, opening width, reward-led sizing (see the BTC report §5 and Phase 2–4). The only new hypothesis tested is the last-fill anchor.

---

## 2. Reward-adjusted profitability

**Sources.**
- **MODELED**: only the calibrated late-Nov model E_cal (Phase 3: venue-computed / modeled per league; pooled 0.365 where no late-Nov orders).
- **Money**: only venue PAID rows.
- The uncalibrated $8.16 / $56.64 rates are **not** used.

| Policy | Eligible live c-h (vs parent) | At-touch live c-h | E_cal $ MODELED | Settled REPLAY $ | Settled + E_cal $ |
|---|---|---|---|---|---|
| R1 | 159.3 | 130.4 | 0.075 | −40.37 | −40.30 |
| R1+G0 | 104.0 (65%) | 85.2 | 0.052 | −27.05 | −27.00 |
| R1+G2 | 115.3 (72%) | 94.6 | 0.057 | −29.92 | −29.86 |
| RC | 1,066.2 | 953.9 | 0.328 | −45.32 | −44.99 |
| RC+G0 | 885.2 (83%) | 801.2 | 0.263 | −78.75 | −78.49 |
| R1+KP | 132.6 | 109.4 | 0.052 | −32.99 | −32.94 |
| R1+KP+G0 | 90.3 (68%) | 74.6 | 0.046 | −19.81 | −19.76 |

**Reading.**
- Calibrated reward is 0.2–0.7% of the settled loss, and below the $1 per UTC-day payout floor on every day. The guard lowers it further, because it withdraws touch quotes after a fill.
- **PAID (actual):** $25.10 lifetime, $18.06 of it in the bot era, and **$0 since 26 Nov**. None of it is attributable to any guard.
- The live-fill sample has no per-order resting record, so live qualification time under the guard cannot be computed.

---

## 3. Event-driven whole-position protection

### 3.1 Where the guard runs today (Railway, read-only)

**The sports lane:**
- service `pmus-spring-l5-probe` (project `arb-ev-wallet-shadow`);
- source branch `release/pmus-edge-taker-86601f8a8`;
- **deployed SHA `09425965d52868e9c5fe2f5f74f2a9a65cde6d90`** (deployment `4ea51db3`, SUCCESS 2026-12-03 12:09Z, restart policy NEVER);
- running: its last log line at 17:55Z was a `LIVE_FAIR` line.

**`_payoff_whole_guard` is not on the deployed commit.**
- `src/pmus_l5_payoff.py` and every `L5_PAYOFF` path are absent (0 matches).
- `PMUS_L5_PAYOFF` is not among the service's variable names. Only names were read, never values.
- The guard exists only on this research branch (`66cdc67e0`, Phase 4) and was never deployed.
- Between `09425965d` and `66cdc67e0` the lane's sources differ **only** by the payoff commits: +530 lines in `pmus_l5_payoff.py`, +403 in `pmus_sports_two_sided.py`, one Dockerfile `COPY`, all additive and default off.

### 3.2 Code (worktree; local only, not pushed)

- **Worktree:** `/home/user/wt-sports-evguard`, branch `sports-payoff-whole-on-fill`.
- **Base:** `09425965d52868e9c5fe2f5f74f2a9a65cde6d90`, the deployed commit.
- **Commit 1: `eb165d1f7`.** Ports the payoff module and the Phase 4 whole floor unchanged. The files are byte-identical to `66cdc67e0`, along with the Dockerfile `COPY` and the three payoff test files.
- **Commit 2: `d808fc4bead4e41d02a571f8e57da83a88ccf2d7`.** Adds the option, `PMUS_L5_PAYOFF_WHOLE_ON_FILL`, default 0. It needs `PMUS_L5_PAYOFF=1` and `PMUS_L5_PAYOFF_KEEP=1` and never applies to crypto markets.
- Patches: `reports/evidence/sports_guard_transfer_20261205/patches/`.

**Design:**
- **No new thread, poll, timer, read or service.** `_record_fill` is the single path that books every fill (step refresh, cancel read-backs, recovery and taker paths). It now only **marks** the market: `payoff_fill_due` is set in the book, so the mark survives a restart.
- **Flush points.** The same thread runs the **existing** `_payoff_whole_guard` at the next one:
  1. right after the step's order refresh;
  2. at the end of a `_cancel_legs` batch;
  3. after each market's step in both service loops.
- **Idempotent with the pass.** Once cancels are confirmed closed, the guard in `_rn1_best_bid` finds nothing left to cancel. A test checks that the cancel count is the same as OFF, sent once.
- **Not re-entrant.** At most 4 rounds per flush. A market that failed is not retried within the same flush, so a failing cancel is never hammered.
- **Only cancels.** It uses the guard's newest-first rule. No limit, size or admission is changed.
- **Fail closed.** An evaluation error keeps the mark and sets `payoff_fill_unverified`. The `place()` backstop then refuses every new BUY on that market (`payoff:whole_floor_unverified`) until an evaluation succeeds. This also survives a restart. SELL exits are not blocked.
- **OFF.** Nothing is marked or run. `_payoff_whole_guard` gains a `strict=False` keyword whose default keeps its existing behaviour: on error, the engine's decision stands.

### 3.3 Tests

New file `tests/test_pmus_l5_payoff_whole_on_fill.py`, 14 tests:

| Test | What it checks |
|---|---|
| default off | The flag is off when the env is unset. |
| OFF byte-identical (KEEP=1 and 0.5) | Venue call sequence, resting orders and the book (excluding wall-clock stamps) are identical to the engine with the new hooks replaced by no-ops. |
| OFF never marks | With OFF, the gap stays open: the breaching bid still rests. |
| ON: locking fill | The breaching bid is cancelled in the same step, even when the pass returns before `_rn1_best_bid`. |
| ON needs KEEP=1 | Nothing happens with KEEP unset. |
| fill inside a cancel batch | A fill that raced a cancel is booked by `_cancel_legs` and evaluated at the end of that batch. |
| partial fills ×3 | The remainder is counted; the floor holds at every fill state. |
| restart + fail closed | Mark and unverified flag persist in the book. A new engine refuses BUYs until a successful evaluation clears them. |
| no extra REST calls / idempotent | No breach: identical calls to OFF. Breach: one cancel at fill time, none in the next pass, and the same total as OFF. |
| error path | BUYs and completions are refused; the existing non-strict guard still never raises. |
| engine property, 60 random cases | ON: 0 breaches. OFF control: breaches. |

**Negative control.** With `_payoff_fill_flush` patched to a no-op, all 9 ON tests fail and the 5 OFF tests pass.

**Regression.** The test files that import `pmus_sports_two_sided` or `pmus_l5_payoff`:

| | Files | Result |
|---|---|---|
| Base `09425965d` | 132 | **3,362 passed, 0 failed** |
| Candidate `d808fc4be` | 136 | **3,433 tests** = 3,362 + 57 ported payoff tests + 14 new |

On the candidate, two xdist runs each showed one or two failures in tests unrelated to the payoff module:
- `test_pmus_rn1_profit_first::test_a_drill_holds_the_loop_still…` (registry order count);
- once, `test_l5_brain_allocation::test_live_event_counts…`.

Both pass when run alone (3/3), and they touch no payoff code. The serial run, below (§3.5), passes in full.

### 3.4 Quantified on existing data (REPLAY, 218 markets, same harness as Phase 4)

**EV** evaluates the KP floor at the fill instant: cancels go out at the fill, and the order stays fillable for the 5 s cancel latency. **EV5** assumes the fill is learned 5 s later (`PMUS_TWO_SIDED_LOOP_S`).

| Policy | Floor-at-risk steps | EV cancels | Settled $ | Locks / guarantee $ | Fills that lowered a lock (placed before it) |
|---|---|---|---|---|---|
| R1+KP (15 s pass only) | **32** (32 markets) | — | −32.99 | 49 / 9.10 | 0 |
| R1+KP+EV | **6** | 32 | −32.99 (**Δ 0.00**) | 49 / 9.10 | 0 |
| R1+KP+EV5 | **10** | 32 | −32.99 (Δ 0.00) | 49 / 9.10 | 0 |
| RC+KP | 2 | — | −43.83 | 8 / 5.20 | 0 |
| RC+KP+EV / EV5 | **0** | 2 | −43.83 (Δ 0.00) | 8 / 5.20 | 0 |

By half (R1+KP → EV / EV5): H1 18 → 2 / 3; H2 14 → 4 / 7.

**Honest reading.**
- The option closes 69–81% of the latency window. What remains is the cancel latency and, in the engine, the fill-discovery delay. Neither can be closed without venue-pushed fills: the private stream here only proves an order unchanged.
- In these 218 markets **no pre-lock order ever filled during the window**, so the settled effect is exactly $0.
- The random control is not applicable: no contracts change, so an equal-volume control removes nothing.
- The option can only prevent a loss in the rare case a stale order fills inside the window. It cannot add profit, and it must not be read as one.
- In the real engine the existing guard already runs every ~5 s loop when the pass reaches `_rn1_best_bid`. The new option adds coverage for passes that return earlier (recovery, taker, pause, abandon, WS reactive pulls) and for fills found in cancel read-backs.

### 3.5 Serial regression

Candidate `d808fc4be`, 136 files, serial (`-p no:xdist`): **3,433 passed, 0 failed** (`regression_candidate_d808fc4be_serial.txt`). The xdist-only failures in §3.3 are a test-order artefact of the worker split, not the change.

---

## 4. Caveats

- Sports replay fills use the pessimistic trade-through rule, so every fill is adverse. That biases every category negative but does not explain the lack of separation.
- The live sample is small and loss-selected: 90 of 244 markets have a known outcome, mostly residual markets.
- Subset replay cannot model what the controller would do with freed room. The sequential replay does model it, and it agrees: no better than random thinning.
- No table-tennis or props tape exists for the replay. Live table tennis has 26 markets only.
- Nothing here is realized P&L.

## 5. Files

- **Scripts:**
  - `scripts/l5_sports_eval/guard_transfer.py`: sequential replay with `GSim` (G0/G2/EV/EV5) and placebos;
  - `scripts/l5_sports_eval/guard_transfer_eval.py`: all tables, subset replay and controls, marginal value, live fills.
- **Evidence** in `reports/evidence/sports_guard_transfer_20261205/`:
  - `tables.md` (full output);
  - `sim_summary.json.gz` and `ev_summary.json.gz` (per-market results);
  - `sim_run.txt`;
  - `regression_*.txt`;
  - `patches/0001-*.patch`, `patches/0002-*.patch`.
- **Reproduce**, with the inputs extracted as in the win-win report (`git archive` of `origin/data/l5-sports-evidence`, `origin/dev/l5-rc1`, `origin/analysis/sports-one-sided-20261201`):

  ```
  SIM_SEEDS=100 python3 -I scripts/l5_sports_eval/guard_transfer.py --repo . --sev <x>/data/sports_evidence \
      --rc1 <x>/analysis/l5/sports/rc1_completion_20261203 --os <x>/analysis/sports/one_sided_20261201 \
      --p3 reports/evidence/sports_winwin_20261205/phase3 --out <out> --procs 3          # ~25 min
  GT_POLICIES="R1+KP,R1+KP+EV,R1+KP+EV5,RC+KP,RC+KP+EV,RC+KP+EV5" ... guard_transfer.py ... --out <out_ev>
  python3 -c "import sys,json; sys.path.insert(0,'scripts/l5_sports_eval'); import winwin_opportunity as W; \
      json.dump(W.settlements('.', '<x>/analysis/sports/one_sided_20261201', '<x>/analysis/l5/sports/rc1_completion_20261203'), open('<settle.json>','w'))"
  SEEDS=200 python3 -I scripts/l5_sports_eval/guard_transfer_eval.py <out>/sim_runs.pkl \
      <x>/analysis/sports/one_sided_20261201 <settle.json> tables.md
  cd /home/user/wt-sports-evguard && python3 -m pytest -q tests/test_pmus_l5_payoff_whole_on_fill.py
  ```
