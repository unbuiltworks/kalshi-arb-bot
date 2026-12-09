# Sports shadow release candidate 1 (`dev/sports-shadow-rc1`)

Offline-built candidate. **Not deployed, not armed, not approved.** Any
deployment needs the owner's explicit approval, in their own words, for the
exact commit SHA (CLAUDE.md "Authority").

## Composition

| Source branch | SHA | Content |
|---|---|---|
| `dev/sports-preexisting-test-fixes` (base) | `26f76795` | unified Win-Win controller (`697769fe`) + 10 pre-existing test fixes |
| `dev/sports-recorder-coverage` | `7031e298` | candidate publisher/reader, tape storage options, order-evidence queue/event-state fields |
| `dev/sports-candidate-breadth` | `3fb96694` | spread-aware fair band, racket line resolver, funnel `by_kind` |
| `dev/sports-manual-maker-reference` | `3c23d5de` | Win-Win maker configs B..F, log-only shadow, manual-fill ingest (offline) |

Common base `a6d32227`. All three merges were textually clean (incl.
`src/pmus_sports_two_sided.py`, Dockerfile, railway.json); the combined hunks
were reviewed by hand and do not overlap in behaviour.

RC-only changes: `src/pmus_sports_candidates.py` is now copied into the
`pmus_spring_l5` and `pmus_ws_recorder` images (the recorder imports it
unconditionally in `discover_universe()`; without the COPY that image would
fail at discovery). Test-world clock (`tests/l5_alloc_world.py`) now also
freezes `perf_counter`/`thread_time` (flaky-test root cause, see below).

## Every new flag and its default

All defaults reproduce the pre-merge behaviour.

| Flag | Default | Kind | Effect when set |
|---|---|---|---|
| `PMUS_SPORTS_WINWIN_CONTROLLER` | `0` (off) | **log only** | adds `winwin_controller` decision to the `L5_HYBRID_SHADOW` record; requires `PMUS_L5_HYBRID_SHADOW=1`; nothing reads it back |
| `PMUS_SPORTS_WINWIN_<KEY>` (`TAKER_THETA` 0.0695, `MAKER_THETA` 0, `MAX_MARKET_USD` 10, `MAX_LOSS_USD` 2, `MAX_IMBALANCE` 20, `RISK_WEIGHT` 1, `MIN_GAIN` 0, `MIN_EV_PER_CONTRACT` 0, `QTY_STEP` 0.01, `TICK` 0.01) | as listed | shadow model parameters | parameters of the shadow decision only; not order limits. Leave unset. |
| `SPORTS_WINWIN_SHADOW` | unset (off) | **log only** | logs one `WINWIN_SHADOW` line per pass (configs B..F, what each WOULD quote) |
| `SPORTS_WINWIN_MAKER_ENABLED` | unset (off) | none wired | `enabled()` exists; no code path calls it. No effect. |
| `PMUS_FAIR_SPREAD_AWARE` | `0` | **decision-affecting** | book-bounded fair band; lowers/admits bids on wide intl books. NOT shadow. |
| `PMUS_FAIR_SPREAD_AWARE_MAX_WIDTH` | `0.10` | decision-affecting | widest book admitted (raising it is an owner decision) |
| `PMUS_FAIR_MID_MAX_SPREAD` | `0.10` | decision-affecting | with the flag on, refuses mids of wider ws tops |
| `PMUS_RACKET_LINES` | `0` | **decision-affecting** | tennis/TT line markets get an intl token (new fairs). NOT shadow. |
| `PMUS_RACKET_INTL_TYPES` | built-in map | decision-affecting | override of the accepted intl market types |
| `PMUS_SPORTS_CANDIDATES_FILE` | unset | publisher (no order path) | sports engine writes screened slate + held markets to this file |
| `PMUS_SPORTS_CANDIDATES_PORT` | unset | publisher (no order path) | serves the same list read-only over HTTP on the private network |
| `PMUS_WS_CANDIDATES_FILE` / `PMUS_WS_CANDIDATES_URL` | unset | recorder targeting | recorder records exactly the sports candidate set (stale/missing = old discovery) |
| `PMUS_WS_CANDIDATES_MAX_AGE_S` | `600` | recorder | freshness bound |
| `PMUS_WS_CANDIDATES_MAX` | `200` | recorder | cap on recorded candidates |
| `PMUS_WS_CANDIDATES_TIMEOUT_S` | `3` | recorder | HTTP read timeout |
| `PMUS_TWO_SIDED_TAPE_COMPRESS` | `""` | storage | `gzip` compresses tape files |
| `PMUS_TWO_SIDED_TAPE_ENCODING` | `full` | storage | `delta` writes `bd` delta rows |
| `PMUS_TWO_SIDED_TAPE_MAX_TOTAL_BYTES` | `0` (off) | storage | rolling total-size cap (deletes oldest tapes) |

Pre-existing flag whose output grows: `PMUS_EVIDENCE_ORDER` (default `1`,
unchanged) now also logs `queue_pos_est`/depth-ahead and a compact event
state on ORDER lines. Logging only; no decision reads it.

## Order-path audit

- `WWS.shadow_pass` returns `None`, never writes `mk`, wraps all errors.
- `winwin_controller` is computed inside `_hybrid_shadow` (itself log-only)
  into `rec`, which is only passed to `log()`.
- `sports_winwin_maker` / `sports_winwin_manual_ingest` contain no venue,
  submit or cancel calls; the ingest is an offline CLI.
- The candidate publisher only writes a file / serves GET.
- Only `PMUS_FAIR_SPREAD_AWARE` and `PMUS_RACKET_LINES` can change orders;
  both default off and are excluded from the shadow settings below.

## Proposed shadow env (log-only flags only; no limit changes)

```
PMUS_L5_HYBRID_SHADOW=1          # existing log-only hook the controller rides on
PMUS_SPORTS_WINWIN_CONTROLLER=1
SPORTS_WINWIN_SHADOW=1
```

Leave unset: every `PMUS_SPORTS_WINWIN_<KEY>`, `SPORTS_WINWIN_MAKER_ENABLED`,
`PMUS_FAIR_SPREAD_AWARE*`, `PMUS_FAIR_MID_MAX_SPREAD`, `PMUS_RACKET_*`,
the tape storage options, and all candidate publisher/recorder variables
(recorder alignment is a separate, infrastructure-level decision).
No capital, loss, risk, size, cap or arming variable is changed.

## Tests

Flaky `tests/test_l5_brain_allocation.py::test_live_event_counts_one_observation_and_is_inventory_aware`:
root cause was the engine's wall-clock budget `L5_BRAIN_BUDGET_MS` (25 ms,
`perf_counter`) in `_l5_brain_resolve` / the plan reward, which the test
world's fake clock did not control. Under CPU load a pass exceeded the
budget, fewer decisions resolved, and the outcome changed (reproduced
deterministically with `PMUS_L5_BRAIN_BUDGET_MS=0.5`: 3-4 failures). Fix:
the test clock also freezes `perf_counter` and `thread_time`; the
production budget is unchanged. All four `l5_alloc_world` test files pass
with budgets 0.001, 0.5 and 25 ms.

Full `tests/` suite (497 files, 4 shards, run to completion): **9117 passed,
27 skipped, 1 xfailed, 0 failed, 0 errors**. The deploy/image tests were
re-run after the Dockerfile edits: 1891 passed, 25 skipped, 1 xfailed.

## SPORTS_WINWIN_SHADOW: bounded collection plan (added on `dev/l5-sports-shadow-hook`)

Base: deployed Sports SHA `a6d32227b6818306e240a0ccc66da95614711d7c` (Railway
deployment e883475f, SUCCESS) is an ancestor of RC1 `35ce335e`; this branch
adds only tests and this section. Nothing here is approval: arming/deploy
needs the owner's own words for an exact SHA.

Hook: `src/pmus_sports_two_sided.py` calls `WWS.shadow_pass(slug, mk, bbo,
log)` only under `if WWS.on():` (`SPORTS_WINWIN_SHADOW` must equal "1";
default off). Its return value is never bound; it reads `mk` and never
writes it; it swallows its own exceptions; `src/sports_winwin_shadow.py`
and `src/sports_winwin_maker.py` import nothing but stdlib and each other
(AST-tested), so no order, cancel or network path is reachable from them.

Bounds: >= 3 distinct slates (calendar days with >= 10 PMUS sports markets
observed), >= 30 markets SETTLED with >= 1 WINWIN_SHADOW line; stop at 5
slates or 7 days, whichever first. Log-only; no limit changes.

Metrics (all labelled SHADOW, never P&L):
1. Queue fills, two bounds per config B..F: strict (later book ask on that
   side strictly below the shadow bid) and touch (at or below), size capped
   by displayed size; plus REAL engine fills on the same markets for
   comparison (real queue evidence only exists for our own orders).
2. Lone-leg markouts: for each shadow first leg (flat -> one side) and
   extend, mid markout at +10 s, +60 s, +300 s and settlement value
   (payout - px), split stranded vs completed.
3. Pre-submission observables per first leg: 60 s / 300 s drift toward our
   side, book imbalance, spread, displayed depth, trade flow; report the
   stranded-vs-completed separation and the pre-registered filters
   `imbalance < -0.3` and `drift300 < -1c` (avoided stranded value vs
   sacrificed completed value), chosen on 21 Nov replay before collection.
4. Floor vs expectation, separately: settled worst-case floor per market
   vs settled expected/realized-equivalent value per contract, capital and
   unpaired contract-hour.
5. Rewards: 0 unless credited by the venue ledger.
Success criterion for any further step: positive shadow settlement value
per contract under the strict bound on >= 30 settled markets with the
pre-registered filter; otherwise the two-tick line stays closed.

Finalised in `deploy/SPORTS_SHADOW_APPROVAL.md` (2026-12-09): independent
audit of `PMUS_L5_HYBRID_SHADOW` and `PMUS_SPORTS_WINWIN_CONTROLLER`
(`tests/test_sports_shadow_flags_audit.py`), exact definitions of the two
pre-registered filters, opening-price bucket reporting, deploy steps with
locks unchanged, stop conditions and rollback.
