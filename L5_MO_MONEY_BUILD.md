# L5 MO MONEY controller build (issue #260) — paper-first, default OFF

Status record for the MO MONEY research lane. Research only. Nothing in this file grants, implies or
requests live authority. The selector described here is refused by readiness, the runtime arm, package
validation and the admission harness; with it unset or OFF every executor code path is the pinned one.

## 1. Pinned checkout

| Item | Value |
|---|---|
| Source tree (base of this work) | `origin/dev/l5-btc5m-independent-accum-1798391049` @ `9bd68df20b2420985019bce752f22892f96d65b6` (2026-12-28, most recent BTC5m head) |
| Working branch | `claude/festive-cerf-0dqvyr`, reset to the pinned commit; no other commits beneath this work |
| Frozen deployed release (unchanged, not touched) | `1e5b1a19c741f18727abcdf6950e44ef5410c0de` |
| Simple-rules overlay record | `L5_BTC5M_STRATEGY.md`, "Freeze and simple-rules overlay" |

The pinned tree carries the #251 safety lane as it stood on Dec 28 (retention controls, commission
evidence, independent accumulation review). It is the base, not merged into anything here.

**Signing.** This environment has no commit-signing key (the configured SSH signing key file is empty
and no key tooling is installed). Commits of this lane are therefore made with signing disabled and are
UNSIGNED. The pinned commit and the recent commits of the base branch also carry no git signature
(`git log --format=%G?` prints `N`), so "signed" in the repository's existing records does not mean a
git signature. This is reported, not hidden; re-signing by the owner is the remedy if a signature is
required.

## 2. What was built (files)

| Subsystem | File | Role |
|---|---|---|
| Pure decision module | `src/l5_btc5m_mo_money.py` | `propose(...)` returns the wanted maker set and a per-side, per-order trace with reason codes. No I/O, no environment, no clock. |
| Pure-module tests | `tests/test_l5_btc5m_mo_money_pure.py` | Config bounds, purity, each side alone, signals, timing, staged adds, covers, reverse gating, downside/gross/guard sizing (brute-force checked), STOP, resting management, unreadable inputs, randomized invariants. |
| Paper adapter + auditor | `src/l5_btc5m_mo_money_paper.py` | One-second decision clock, arrival delay, causal book/history, fill rules, settlement report, independent re-derivation audit, campaign aggregation, variant comparison. |
| Paper tests | `tests/test_l5_btc5m_mo_money_paper.py` | Fill rules, mechanics, cancel race, auditor catches tampering, causality, campaign/compare/presets/loader. |
| Replay CLI | `scripts/l5_btc5m_mo_money_replay.py` | `python -m scripts.l5_btc5m_mo_money_replay --quotes <jsonl> [--won ...] [--variants ...] [--fill-rule ...]` |
| Executor seam | `src/l5_btc5m_execution.py` | Selector `L5_BTC5M_MO_MONEY` (exact `ON`), params `L5_BTC5M_MO_MONEY_PARAMS` (JSON), fault list, inputs, lane guard, pre-send gate. |
| Runner step log | `src/l5_btc5m_runner.py` | The `mo_money` trace is carried in the step log beside the other deciders. |
| Policy tests | `tests/test_l5_btc5m_mo_money_policy.py` | Research-only refusals at every arming surface, fault reasons, read-only inputs, guard, send boundary, fail-closed without the seed mode, OFF parity. |
| Executor tests | `tests/test_l5_btc5m_mo_money_executor.py` | The production Session/executor on a scripted venue with the selector on: entry then lock, quiet book enters nothing, params drive the path, invalid params fail closed, two selectors fail closed. |

## 3. Decision module (what it does, in the issue's vocabulary)

Decisions per side, each step, with a reason code in the trace: `SKIP`, `HOLD`, `ENTRY`,
`SAME_SIDE_ADD`, `REDUCE_GAP`, `LOCK_PAIR`, `REVERSE`, `CANCEL`, `REPRICE`, `STOP`. Order kinds:
`MM_ENTRY`, `MM_ADD`, `MM_REDUCE`, `MM_LOCK`, `MM_REVERSE`. All orders are post-only maker bids.

- **Both sides are judged independently.** There is no opening pair. One side enters when its
  direction signal passes (book momentum over a causal confirmation window, or a reference lead, or
  either), its bid is at or under `entry_max_px`, and the window phase allows new risk.
- **Contingent payoffs per proposal.** Every proposal carries `payoff_after_fill` (the settlement
  payoff vector if it fills), `worst_reserved_after` (worst case with every outstanding order counted
  as filled) and `worst_improves`.
- **Covers.** On the light side, eligible open lots are covered within the pair ceiling
  (`FIXED` 0.73, or `DYNAMIC` with time and inventory relief, capped). A cover that locks a unit cost
  under 1.00 after fees is `LOCK_PAIR`; otherwise it is `REDUCE_GAP`. Lots pair cheapest-first and a
  matched contract is never priced against again.
- **Same-side adds** are staged: minimum gap in seconds since the last fill and a price confirmation
  above the last fill price, capped by `max_side_qty`.
- **REVERSE** is OFF by default. When on, it is allowed only when the gap is closable and the new-risk
  portion is split out in the trace (`cover_qty` vs `new_risk_qty`).
- **Resting management first.** HOLD inside the bound; REPRICE when more than `behind_ticks_max`
  behind after `rest_s`; CANCEL for more than one resting order per side, past the withdraw time,
  above the ceiling, at the downside stop, in the complete-only phase, or on a limit breach. A stale
  or unreadable book sends nothing new. A cancel in flight sends nothing on that side.
- **Risk.** `downside_usd` and `gross_usd` are checked on the worst case with every outstanding
  order filled, by bisection on quantity; a `guard` callback carries the lane's limits
  (`DI.set_ok` on every fill subset, retention, exposure cap). The whole wanted set is re-checked and
  newest legs are dropped first.
- **Fail closed.** Invalid config, unreadable inputs, unreadable own orders or a lot ledger that does
  not match inventory return an empty set (withdraw).

The presets in the paper adapter (`cover_fixed_73`, `cover_fixed_71`, `cover_fixed_73_d150`,
`cover_dynamic_d150`) are cover rules only. **They are not the frozen "joint_71"/"joint_73" models
of the economics lane**, whose sizing and quote rules are not in this repository. No wallet rule has
been invented to fill the gap.

## 4. Integration with the existing executor

Mirrors the simple-rules overlay seam:

- `L5_BTC5M_MO_MONEY=ON` (exact value) hands the Win-Win set step to the module. Legacy deciders
  (cheap ladder, profit keep, open fast pair, patient keep, opening queue, prepair coverage) stand
  aside, exactly as they do for the simple-rules selector. Execution, ledger, exact-id cancel,
  reconciliation, fees, shared reservation, retention, cutoffs and authorization are reused unchanged.
- The selector is in `OPEN_EXPERIMENTS`, so readiness, the runner arm boundary, the runtime arm and
  the arming package refuse it by name. It is also in `INVENTORY_FIRST_NOT_HONOURED`, and the
  inventory-first and simple-rules selectors refuse it, and it refuses them.
- `mo_money_fault` fails the step closed for: `SIMPLE_RULES_ON`, `INVENTORY_FIRST_ON`,
  `POSITION_CYCLE_ON`, `MAKER_HYBRID_ON`, `BASE2_ON`, `TAKER_OPEN_ON`, `OPEN_PAIR_OR_SKIP_ON`,
  `NO_RETENTION_CONFIG`, `PARAMS_INVALID`, `NO_PRESEND_REREAD`. The Win-Win seed and two-sided seed
  modes must be on, as for the simple-rules overlay.
- Pre-send: every MO MONEY order is re-read against the fresh book and refused if above its side's bid
  or crossing (`PRESEND_ABOVE_BID`, `PRESEND_WOULD_CROSS`, unreadable book or price).
- The step log carries the `mo_money` trace.

## 5. Overlap and conflicts with existing work (reported, not resolved silently)

1. **Open-pair-or-skip flag.** The #251 lane profile sets `L5_BTC5M_OPEN_PAIR_OR_SKIP=ON` (flat
   opening: both legs or none). MO MONEY enters one side by design (#260: never a forced opening pair),
   so every entry would be refused `OPEN_PAIR_OR_SKIP:LONE_LEG`. The flag is NOT bypassed: the selector
   fails closed while it is on. A MO MONEY research run needs the flag unset, which is a profile change
   for the owner to weigh, not something this lane decides.
2. **Lane limits vs research sizes.** The lane's reduced limits (unmatched 0.40, window loss 0.50,
   exposure 1.00) bind through the guard and through the module's own caps; the economics lane's $200
   gross / $150 downside research sizes are far outside them and are paper-only. No limit was changed.
3. **S01 "two-sided opening".** The strategy document's S01 and the simple-rules overlay open both
   sides together; MO MONEY does not. This is a deliberate divergence requested by #260 and is recorded
   in the compliance matrix below as a conflict, not as compliance.
4. **Selector exclusivity.** `L5_BTC5M_SIMPLE_RULES` remains last in `OPEN_EXPERIMENTS` (an existing
   test pins it); MO MONEY is inserted before it. Only one of the research selectors can run.
5. **Fees.** The paper adapter defaults to zero maker commission as the frozen models did; the executor
   path uses the real fee model. Paper and executor figures are therefore not directly comparable.

## 6. S01–S10 mapping and R01–R06 (research lane; no promotion claimed)

| Req | MO MONEY (selector ON, research only) | Evidence |
|---|---|---|
| S01 | CONFLICT: single-side entry by design (#260), not a two-sided opening | executor test "entry then lock"; section 5 |
| S02 | From the first confirmed fill the light side is evaluated for a cover every step | executor test; pure tests (covers) |
| S03 | Covers within the ceiling; adds staged by time and price confirmation | pure tests (staged adds, fixed/dynamic covers) |
| S04 | Same-side add only with signal and confirmation; no falling-side rung ladder | pure tests |
| S05 | `LOCK_PAIR` when unit+price+fee < 1 else `REDUCE_GAP`; cheapest-first lots | pure + paper tests |
| S06 | Rules re-applied every step until `no_new_after_s`, covers until `withdraw_after_s` | paper mechanics; executor replay |
| S07 | `REVERSE` exists, default OFF, cover vs new-risk split in trace | pure tests (reverse gating) |
| S08 | Lane retention binds through the guard (`DI.set_ok`) | policy test (guard); executor sized-down evidence |
| S09 | Payoff vector and worst-reserved checked before every order; whole-set recheck | pure randomized invariants; paper auditor |
| S10 | Unchanged executor settlement and continuation | executor replay settles through the production path |
| R01–R03 | Paper auditor and executor cancel/stale/unreadable tests | paper + pure tests |
| R04 | Safety preserved: selector refused at every arming surface, OFF parity, no limit change | policy tests; regression |
| R05 | OFF path unchanged: simple-rules and BTC5m suites pass | regression counts below |
| R06 | Full BTC5m regression on the final commit | counts below |

## 7. Evidence standard for this lane

- Paper figures are **mechanism checks, never results**: no outcomes are present in the repository
  quote tapes, fills are proxies (`ask_through` / `print_through` / `touch`), timing is simulated,
  commissions are modelled. Label: `PAPER`.
- Nothing here is `submitted`, `filled`, `settled` or `realized`.
- The next evidence step is a paper campaign on tapes WITH outcomes and prints (not quotes only),
  audited by the independent auditor, reported per scheduled start with skips counted as zero, loss
  tails and drawdown, against the economics lane's same inputs.

## 8. Commands

```text
python3 -m pytest tests/test_l5_btc5m_mo_money_pure.py tests/test_l5_btc5m_mo_money_paper.py \
    tests/test_l5_btc5m_mo_money_policy.py tests/test_l5_btc5m_mo_money_executor.py -q
python3 -m scripts.l5_btc5m_mo_money_replay --quotes analysis/l5/btc5m_accumulation/pmus_btc5m_quotes_20261112.jsonl --limit 6
```

## 9. Regression on this commit (2026-12-30)

MO MONEY suites (`tests/test_l5_btc5m_mo_money_{pure,paper,policy,executor}.py`): 66 passed.

BTC5m regression, every `tests/test_l5_btc5m_*.py` file plus `tests/test_pmus_fees*.py` (397 files),
run as four shards:

| Result | Count |
|---|---:|
| passed | 12,869 |
| failed | 2 |
| skipped | 112 |
| xfailed | 1 |

Both failures are PRE-EXISTING: `test_l5_btc5m_cycle_admission.py::test_all_six_capabilities_on_exact_package`
and `test_l5_btc5m_first_check.py::test_first_check_admission` fail identically on a clean checkout of the
pinned commit `9bd68df2` (same four capabilities: `c_falling_accumulation`, `d_complement`,
`e_pivot_rebalance`, `f_reaccumulate_after_rebalance`). They do not touch this lane and were not changed.

Notes from the run:

- `test_l5_btc5m_dockerfile_import_closure.py` and `test_l5_btc5m_image_deps.py` failed on the first pass
  because the lane Dockerfile did not copy the new lazily imported module; `deploy/l5_btc5m_live/Dockerfile`
  now copies `src/l5_btc5m_mo_money.py` beside the simple-rules proposer, and both tests pass.
- `test_l5_btc5m_combined_accum_recovery.py::test_no_reversal_never_crosses_and_adds_downside` failed once
  while four shards ran together, then passed in a rerun of the same shard alone, in isolation under six
  hash seeds in this tree and six in the pinned tree, and in the pinned tree's run of the same shard. It is
  treated as a one-off under CPU contention, not as a regression of this change; it is recorded here so
  it is not forgotten.
- Simple-rules suites (5 files, 259 tests) pass unchanged, including the pins on `OPEN_EXPERIMENTS[-1]`
  and on the selector's source count: the OFF/unset path is the pinned one.
