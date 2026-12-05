# BTC5m dynamic recovery: activation confirmations and live-validation proposal (2026-12-05)

**Status: proposal only.** Nothing is deployed, activated, exempted or armed, and no capital limit has changed. Every step below needs explicit authorization. The frozen hypothesis (`270240fca`) is unchanged.

## 1. Release identity

| | Full SHA | Content |
|---|---|---|
| Recovery release candidate | `7468d18663658a216b8100e83c3907f3ad875b58` | branch `claude/l5-btc5m-recovery-activation-checks-1796429500` |
| … its parents | `7a32580fb69b06d72f08fb1d87fd53b278e01bec` (confirmations) and `ae03e3c5c99ebce16afe13f9e60c7a987ed07a40` (release B) | merge |
| … recovery line | `a3a0eea51da79b102d6a7085b728a37efc1b463a` ← `e085b43470727af7757e91860edabace35605e02` ← `1f46df986213fb56996db7ead9939dc3168d0320` (deployed) | |

The candidate is release B (own-ledger fix) plus three additions:
- `e085b4347`: `trajectory_why` observability, report-only;
- `a3a0eea51`: the recovery capability, default OFF;
- `7a32580fb`: the confirmations below.

It touches only the BTC5m lane, so the account-service release A is unaffected.

**With every recovery variable unset, it behaves exactly as release B.**
- The same 24 randomized production-profile windows were run on `ae03e3c5c` and on the candidate (1,416 recorded lines of step reports and venue sends, trajectory dip off and on).
- After removing the report-only `trajectory_why` field, there are 0 differences.

**Tests**
- Full suite on the candidate: see §5.
- New tests: `tests/test_l5_btc5m_recovery_activation_checks.py` (33) alongside `tests/test_l5_btc5m_recovery_optin.py` (33); 66 pass.

## 2. The six confirmations

### 2.1 Recovery cannot repeatedly lock in losses

There are three layers. All are counted from the lane's own durable ledger, and none is fitted to any settlement.

| Layer | Rule | Proof |
|---|---|---|
| Window | At most **one maker and one taker** recovery order per window, both drawn from one $0.10 budget. A second deterioration in the same window gets nothing. | `test_one_episode_per_window_across_a_fluctuating_path`, `test_plan_repeated_attempts_are_refused`, 12 random end-to-end paths |
| Campaign, realized | **No new recovery order** once the recovery orders' *net* contribution this campaign reaches **−$0.20**, one window-loss cap. Each order's contribution is its redemption minus cost and fee. An unsettled leg is counted at its **worst** outcome, so settlement lag cannot hide a loss. | `test_locked_loss_limit_stops_every_new_recovery_order`, `test_campaign_record_from_the_ledger` |
| Campaign, cost | **No new taker** once the campaign's expected recovery trading cost at mid reaches **$0.05**. Maker recovery is required to have expected cost ≤ 0. | `test_expected_cost_limit_stops_the_taker_not_the_maker` |

**Scope and fail-closed behaviour**
- "Campaign" is every recovery order created at or after the campaign document's `started_utc`, so the guards reset only with a new, separately authorized campaign.
- A missing campaign document, an unreadable row, or a filled row without its recorded mid or fee means **no history**, and then no recovery.
- End to end, an exhausted campaign runs **exactly as OFF**: venue sends are identical (`test_exhausted_campaign_runs_exactly_as_off`).

**What a single recovery fill can lock in.** A filled recovery converts the position's current mark into a smaller, more certain loss. The completed pair it creates may cost more than $1. That is the purpose of the exemption (§2.6), and it is bounded by the $0.10/window budget and the −$0.20 campaign guard.

### 2.2 Recovery does not unnecessarily prevent later accumulation

- **A step where recovery takes no action is identical to OFF**: same orders and same reason, asserted at every step of an end-to-end run.
- **Changed in this release.** Another order's cancel in flight used to hold the hedge side even when no recovery could follow. Now the side is held only if a recovery order *would* be placed. A recovery refused for the pair cap, lack of room or the campaign limit holds nothing back (three parametrized cases).
- **Cancel-pending legs.** A cheaper hedge-side core leg whose cancel is already in flight is counted, never treated as withdrawn.
- **The held side is never blocked.** Only the hedge side's places are withheld, and only for the recovery's own episode: at most 30 s for the maker, plus one taker step.
- **Random check.** Over 8,000 random states, every `NONE` result had `drop_side = None` and no orders.
- **Measurement.** The number of core places withheld is logged per step (`recovery_eval.dropped_places`), so any blocking cost is measured.

### 2.3 Every outstanding-order fill combination stays within the existing limits

**The sizing rule.**
- Recovery is sized at the worst case over every fill state of every other order that can still fill: resting, cancel-pending, UNCERTAIN and this step's other places.
- It is bounded by:
  - the budget;
  - the deficit net of every working hedge-side order (never past flat);
  - the side cap, exposure cap, unmatched ceiling and window-loss ceiling;
  - the depth haircut for a taker.

**Random test against an independent oracle** (`test_random_states_every_fill_combination_within_limits`).
- 8,000 random states: random inventory, 0–4 resting orders in random states, 0–2 places, both modes, the exemption on and off, and the campaign guards.
- They produced 324 maker and 22 taker placements.
- For every placement, every subset of the other orders was checked, with the recovery unfilled, half filled and fully filled. In each case:
  - worst-case window loss ≤ max($0.20, before);
  - imbalance never grows and never crosses flat;
  - hedge side committed ≤ $0.30;
  - aggregate ≤ $0.55;
  - notional ≤ $0.10 less what earlier recovery filled;
  - a taker takes ≤ 0.75 × depth;
  - with the exemption off, price plus fee stays within the 0.96 rule;
  - worst-case improvement > 0.
- Both campaign guards held in every case.

**End-to-end random test** (`test_random_paths_and_random_fills_end_to_end`).
- 12 random paths through the real executor, with random full and partial fills of every working order, recovery orders included.
- The caps hold after every step, and the episode limit holds.

### 2.4 Maker and taker recovery are attributed separately

**Per-order record.** Each recovery order's durable ledger row carries `recovery`: kind (MAKER/TAKER), class (EV_ACCRETIVE/LOSS_REDUCTION), mid and fee per share at send, `d_ev_mid`, `d_worst`, and worst before and after. Non-recovery rows are unchanged.

**Per-window session report.** `SESSION_REPORT.recovery_by_kind` is present only in windows with a recovery order. For **MAKER** and **TAKER** separately it reports:
- orders, sent and filled quantity, filled cost;
- recorded fee, venue fees (by order id);
- expected cost at mid, planned worst-case improvement;
- the leg's settled result, and that result net of venue fees.

The net figure is `None` unless the outcome and every fee are readable. It is **reported, not realized**, until cash confirms it.

### 2.5 Expected trading cost and worst-case improvement are recorded independently

| Quantity | Definition |
|---|---|
| Expected trading cost | `d_ev_mid = q × (mid − price − fee)`; after fills, `filled × (price + fee − mid)` |
| Worst-case improvement | `d_worst = worst_after − worst_before` |

The two come from separate definitions; neither is derived from the other.
- At the same state, maker and taker both have `d_worst > 0`, while `d_ev_mid` is ≥ 0 for the maker and < 0 for the taker (`test_expected_cost_and_worst_case_are_independent_fields`).
- Maker recovery must have `d_ev_mid ≥ 0`.
- A taker is admitted only when its expected cost ≤ 10% of `d_worst`. That ratio is frozen a priori.

### 2.6 The pair-cap exemption applies only to authorized recovery orders

**Static.** `straddle_recovery_pair_cap_exempt` is read in exactly one function, `recovery_plan` (AST test).

**Behavioural (twin test).** Every decision across three paths, with the exemption on, was twinned on the same inputs with it off. Every non-recovery PLACE under the exemption also occurs without it, so it never admits an ordinary order.

**Without a mode.** `EXEMPT=YES` without a recovery mode changes nothing: identical venue sends and reasons, and no recovery evaluation.

**What an exempted order must still satisfy.** Every recovery order it reaches must:
- carry reason `STRADDLE_RECOVERY`;
- strictly raise the worst settlement outcome (loss-reducing by construction);
- stay within the budget, deficit, caps and campaign guards.

Ordinary accumulation and pair completion remain under the 0.96 rule.

## 3. Live validation proposal

### 3.1 Sequence (each step separately authorized)

1. **Reconciliation release** (A `a9bd0f14c…` and B `ae03e3c5c…`), verified per `reports/l5_reconciliation_release_package_20261204.md`.
2. **Deploy the recovery candidate OFF.**
   - Push `release/l5-btc5m-recovery-rc5` at `7468d18663658a216b8100e83c3907f3ad875b58` and point `l5-btc5m-live` at it.
   - No variable changes, so behaviour is identical to B.
   - Verify: SHA; disarmed boot; registry served to the watchdog.
   - Rollback: `release/l5-btc5m-own-ledger-rc4` (`ae03e3c5c…`).
3. **Campaign R1, maker recovery.** Set the activation variables below, issue a fresh campaign document, and arm, all disarmed until the arm.
4. **Campaign R2, maker-then-taker.** Only after at least one clean R1, and only by a separate decision.

### 3.2 Campaign R1: activation flags and scope

| Variable | R1 value | Note |
|---|---|---|
| `L5_BTC5M_STRADDLE_RECOVERY_MODE` | `MAKER` | one maker recovery per window at the hedge side's own bid, fee 0, `d_ev_mid ≥ 0` |
| `L5_BTC5M_RECOVERY_PAIR_CAP_EXEMPT` | `YES` | **recovery orders only** (§2.6); 0.96 unchanged for everything else |
| `L5_BTC5M_RECOVERY_TAKER` | unset | no recovery cross in R1 |
| Everything else | unchanged | |

**Unchanged production limits.**
- Clip $0.05.
- Side $0.30; unmatched $0.10; window loss $0.20; aggregate $0.55.
- Campaign and daily loss $0.60.
- Trajectory dip $0.02.
- Completion taker settings unchanged.
- 0.96 completed-pair rule and 0.90 taker-pair rule.

**Fixed recovery parameters.**
- Trigger −0.01; horizon 270 s; maker wait 30 s; $0.10 per window.
- Campaign guards −$0.20 locked and $0.05 expected cost.

**Why maker first.**
- Maker recovery is the frozen H2 arm. In-sample it had expected value at mid of +0.0051 and Σ Δsettled +0.1006; the taker H1 had expected value −0.0279.
- It never pays to trade. Its only cost is the upside it gives up, and that is exactly what the realized measurement tests.
- The order follows the promotion rule PATIENCE → FREQUENCY → SIZE.

**Expected activity.**
- In-sample, 19 of 46 windows triggered and 13 of 19 maker orders filled.
- So 24 windows should give roughly 10 triggers and about 6–7 recovery fills.
- The in-sample pair cap blocked 1,008 of 1,122 improving buys. Without the exemption, R1 would test almost nothing.

### 3.3 Duration

- **24 windows (2 h)**, one envelope and one campaign document with a fresh `started_utc`.
- The same close procedure as 1505z and 1800z.
- No extension and no automatic rearm.

### 3.4 Success criteria

**Operational. All are required before another recovery campaign is proposed.**
- **O1** Zero cap breaches in any STEP line: side, aggregate, unmatched, window loss, account, campaign.
- **O2** Recovery invariants on every recovery order:
  - at most one per window;
  - on the lower-outcome side;
  - post-only;
  - `d_worst > 0`;
  - class `EV_ACCRETIVE`;
  - notional within the window budget.
- **O3** No non-recovery order priced outside the 0.96 rule.
- **O4** Attribution reconciles:
  - `recovery_by_kind` is present in every window with a recovery order;
  - the window's settled net equals the sum of its strategy rows;
  - realized cash delta equals the settled sum, with $0 unexplained.
- **O5** Zero `RECOVERY_ERROR`, zero recovery `HISTORY_UNREADABLE`, and no new reconciliation refusal class.

**Economic: the objective is realized net profit.**
- **E1** Realized recovery contribution: the sum of settled recovery legs net of venue fees, cash-confirmed. Reported per window and per campaign, together with `dropped_places`, so any indirect cost to accumulation is visible.
- **E2** Campaign realized net, reported beside 1505z (+$0.0312) and 1800z (−$0.0375) as context only.
- **No profitability verdict from one campaign.** Per-campaign noise is about ±$0.15.

**Verdict rule, stated before any data.**
- Recovery is judged to have **improved realized net profit** only when ≥ 53 triggered live recovery windows have accumulated across R-campaigns and all of the following hold:
  - the sum of realized recovery contributions is > 0;
  - P < 0.05 against outcomes simulated at mid at the time of each recovery;
  - no window contributes more than 35% of the gain;
  - the sum is > 0 in both chronological halves.
- These are the frozen pre-registration's thresholds, applied to live fills.
- If it fails, recovery is turned off, with no re-fit to the same data.

### 3.5 Stop conditions

Any of these means **disarm immediately** (`L5_SUBMIT_PAUSE=1`, envelope not renewed, no rearm):
1. Any O1–O3 violation.
2. `CAMPAIGN_LOCKED_LOSS_LIMIT` reached. Recovery stops itself; the campaign also ends at that window's close rather than continuing OFF, so the two configurations never mix.
3. The existing campaign or daily loss halt ($0.60).
4. Any `RECOVERY_ERROR`, recovery `HISTORY_UNREADABLE` while the mode is on, or ledger write failure.
5. Any unattributed recovery fill, unexplained cash, or new reconciliation refusal class.
6. The 24-window end or envelope expiry.

**Between campaigns.** Recovery returns to OFF (variables unset) unless the next campaign is separately authorized.
- Proposing R1 again requires O1–O5 clean and a cumulative realized recovery contribution > −$0.10.
- Proposing R2 additionally requires an explicit decision on the taker's expected cost.

### 3.6 Frozen hypothesis measurement

- The frozen evaluator keeps running unchanged, from a detached worktree of `270240fca`, on ordinary campaign STEP and SESSION_REPORT logs. Nothing in it is tuned.
- **Recovery-ON windows are not eligible for the frozen evaluator.** Their inventory already contains the recovery fill, so the evaluator's counterfactual add-on would double-count. They are a separate configuration, as the pre-registration requires, and are measured by their own realized fills (§3.4).
- **Sequencing.** The pre-registration put live activation after its decision rule passes. Probing first is the owner's explicit choice. Live probe results are reported separately and are never pooled into the frozen test.

## 4. What this does not show

- **No profit evidence yet.** In-sample, P was 0.12 (H1) and 0.23 (H2). The capability and its guards make a bounded test safe, but they do not make it profitable.
- **Limited sample.** 24 windows give about 10 triggered episodes, far below the 53 needed for a verdict.

## 5. Full suite

| Tree | Passed | Failed + errors | Failure IDs |
|---|---|---|---|
| Release B `ae03e3c5c` | 24,386 | 27 + 14 | 41 pre-existing |
| Candidate `7468d1866` | **24,457** | 27 + 14 | **the same 41** |

The +71 passes are exactly the new tests: 33 for the recovery opt-in, 33 for these confirmations, and 5 for `trajectory_why`.
