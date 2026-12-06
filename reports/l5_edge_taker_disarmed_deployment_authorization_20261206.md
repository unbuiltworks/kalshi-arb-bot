# PMUS_EDGE_TAKER RC: DISARMED deployment authorization (6 Dec 2026)

> **NOT AUTHORIZED. Owner approval is required.**
>
> **This is NOT a live authorization.** It covers only deploying RC `d40c7ebc1` to `pmus-spring-l5-probe` in a state that cannot submit any order. Opening a live window is a separate step with its own approval: §9 of `reports/l5_edge_taker_live_authorization_package_20261205.md`.
>
> Nothing in this document has been run. No branch was pushed, no Railway variable or service was changed, and no order was sent.

## 1. What gets deployed

| Item | Value |
|---|---|
| RC commit | **`d40c7ebc1b28720445fb4ae139d2ad93843f49f7`** (branch `l5-edge-taker-rc`, 2 commits on the base) |
| Base, currently deployed | `09425965d52868e9c5fe2f5f74f2a9a65cde6d90` (`release/pmus-edge-taker-86601f8a8`), Railway deployment **`4ea51db3`** |
| Release branch to create | `release/pmus-edge-taker-rc-d40c7ebc1` |
| Bundle | `reports/evidence/edge_taker_rc_20261205/l5-edge-taker-rc.bundle`, sha256 `ef403e036abf84eae6145f510677cac2a1fc10881d59a7db93ee8a6a6f1f3909`. Requires `09425965d`. `git bundle verify` reports OK. |
| Patch | `reports/evidence/edge_taker_rc_20261205/l5-edge-taker-rc-d40c7ebc1.patch`, sha256 `c9fb7b8fa892b3c4cf13c158e03a8139915ed3d70f3c34d30b6f050971375241`. `git am` onto `09425965d` gives tree `e03c7f758b3a96414c48e0e69e34059bddbc3b13`, identical to the RC. |
| Diff | `src/pmus_sports_two_sided.py` +187/−3; `tests/test_pmus_edge_taker_rc.py` +706 (new) |
| Tests | 44 new tests pass; the existing taker suites pass (123 together with the new tests). Full suite: RC 12 failed / 8636 passed, base 12 failed / 8592 passed. The 12 failures are identical in both, pre-existing and outside the taker (listed in the live package §3). |
| Service | `pmus-spring-l5-probe` (d84d9a68-2e5b-4f74-9694-5f422417c74f). Start command, Dockerfile, volume `/state/pmus-spring` and restart policy NEVER are **unchanged**. |

## 2. Why this state cannot submit

There are three independent layers. Any one of them alone stops every order.

1. **`PMUS_TWO_SIDED_SUBMISSION_LOCK=1`.** This is the plain lock, and the engine treats it as locked. Every placement is refused at `Engine.place` and in the final gate. A plain lock refuses the taker's grace SELL too (`submission_locked`: "never under a plain lock"), and the lock cancels the engine's own resting orders by exact id.
2. **`PMUS_EDGE_TAKER_ONLY=1`.** In RC `d40c7ebc1` this switch works **independently of `PMUS_EDGE_TAKER`**: `Engine.place` refuses every stage not prefixed `edge_taker_`. Those stages are produced only when `PMUS_EDGE_TAKER=1`. With the taker off, no order path remains at all. Tests:
   - `test_taker_only_refuses_every_other_stage_even_with_taker_off`;
   - `test_taker_off_and_only_on_sends_nothing_over_many_passes`;
   - `test_every_order_leaves_through_engine_place_only` (AST check: orders reach the venue only from `Engine.place`, after the gate; batched intents are queued only there; the micro executor is called only from `Venue`).
3. **`PMUS_EDGE_TAKER=0` and `PMUS_TWO_SIDED_ALLOW_TAKER=0`.** The taker pass never runs, and the final gate refuses any non-post-only order (`taker_not_authorized`).

The process runs the two-sided engine only. With `PMUS_SPORTS_MODE=two_sided`, `src.pmus_l5_continuous_session` hands the process to `pmus_sports_two_sided.main()` before any L5 spring-session rung could run (`test_only_the_two_sided_engine_runs_in_this_service`). The pre-start `src.pmus_r5ft_ledger_repair` has no order path.

## 3. Exact variable set

These are set on `pmus-spring-l5-probe`. Variables not listed keep their current values; none of them can open a path past layers 1–3.

| Variable | Disarmed value | Note |
|---|---|---|
| `PMUS_TWO_SIDED_SUBMISSION_LOCK` | **`1`** | Layer 1 |
| `PMUS_EDGE_TAKER` | **`0`** | Layer 3 |
| `PMUS_TWO_SIDED_ALLOW_TAKER` | **`0`** | Layer 3 |
| `PMUS_EDGE_TAKER_ONLY` | **`1`** | Layer 2 |
| `PMUS_SPORTS_MODE` | `two_sided` | Check that it is already set |
| `PMUS_BEST_BID_MODE` | `1` | Live config, staged now |
| `PMUS_LIVE_FAIR` | `1` | Staged |
| `PMUS_LIVE_FAIR_SOURCES` | `intl` | Staged |
| `PMUS_TWO_SIDED_INTL_GUARD` | `1` | Staged |
| `PMUS_INTL_SNAPSHOT_REFRESH` | `1` | Staged |
| `PMUS_EDGE_TAKER_EXACT_DECISION_FEE` | `1` | Staged |
| `PMUS_EDGE_TAKER_STRICT_RISK` | `1` | Staged |
| `PMUS_EDGE_TAKER_FEE_THETA_CONS` | `0.11` | Staged |
| `PMUS_EDGE_TAKER_DEPTH_MATCH` | `1` | Staged |
| `PMUS_EDGE_TAKER_MAX_USD` | `0.09` | Fitted at R = 0.3891 (00:01:58Z) |
| `PMUS_EDGE_TAKER_CUM_LOSS_STOP` | `0.36` | Fitted |
| `PMUS_EDGE_TAKER_RT_LOSS_STOP` | `0.05` | Fitted |
| `PMUS_EDGE_TAKER_MAX_TRADES` | persisted trades + 10 | Read `persisted.trades` from the first `EDGE_TAKER_CONFIG` line. Until then, leave the current value; the taker is off. |
| `PMUS_TWO_SIDED_MAX_MARKETS` | `1` | |
| `PMUS_RN1_PIN` | *(unchanged or unset)* | Pinned only in the live step |

Frozen entry and exit parameters are **not set**, so their defaults apply. Nothing is loosened.

## 4. Steps (WRITTEN ONLY, NOT RUN)

1. **Push the release branch (owner).** From a checkout with `09425965d`:
   ```
   git fetch reports/evidence/edge_taker_rc_20261205/l5-edge-taker-rc.bundle l5-edge-taker-rc:release/pmus-edge-taker-rc-d40c7ebc1
   git rev-parse release/pmus-edge-taker-rc-d40c7ebc1   # must print d40c7ebc1b28720445fb4ae139d2ad93843f49f7
   git push origin release/pmus-edge-taker-rc-d40c7ebc1
   ```
2. **Stage the change on Railway** for `pmus-spring-l5-probe`:
   - the variables in §3;
   - the source branch switched from `release/pmus-edge-taker-86601f8a8` to `release/pmus-edge-taker-rc-d40c7ebc1`.

   Deploy **once**. If changes cannot be staged together, set the variables first. That redeploys `09425965d` with lock `1`, which is equally inert. Then switch the source branch.
3. **Wait for SUCCESS.** Confirm that the deployment's commit is `d40c7ebc1b28720445fb4ae139d2ad93843f49f7`.
4. **Run the checklist in §5.** If any item fails, roll back (§6).

## 5. Post-deploy verification checklist (all from logs, read-only)

| # | Check | Pass condition |
|---|---|---|
| 1 | Deployment | SUCCESS on `d40c7ebc1…`, a single process, no crash loop (restart policy NEVER) |
| 2 | `EDGE_TAKER_CONFIG` boot line | It is present, with:<br>• `inert` containing exactly `PMUS_EDGE_TAKER_not_1`;<br>• `locked_now.new` = true and `locked_now.all` = true;<br>• `taker_only` true; `exact_decision_fee`, `strict_risk`, `depth_match` true; `best_bid_mode`, `live_fair` true; `allow_taker` false;<br>• `cfg.max_usd` "0.09", `cum_loss_stop` "0.36", `rt_loss_stop` "0.05";<br>• `persisted.halt` null and `open_worst_usd` "0". Record `persisted.trades`. |
| 3 | Inert reason | `inert` ≠ null **and** `locked_now.new` = true. Both layers are visible on one line. |
| 4 | No order activity | Zero `ORDER`, `FILL`, `TAKER_TRADE`, `TAKER_HALT` and `PMUS_MICRO_PREVIEW` lines from boot to the end of a 30-minute observation. `place_refused_*` lines are allowed, but list and count them. |
| 5 | Watchdog registry | `l5-halt-watchdog` (fb038b8c, deployment c3720459) `L5_WATCHDOG_SWEEP` lines within 2 min of boot must show all of:<br>• `managed_lanes` containing `http://pmus-spring-l5-probe.railway.internal:8090:OK:0`;<br>• `registries` with all three lanes `:OK`;<br>• `open_orders` 0, `emergency_cancel` false, `cancel_enabled` true.<br>A short `:ERR` while the service restarts is acceptable only if it returns to `:OK` within 5 min. |
| 6 | Account heartbeat unchanged | Compared with 00:01:58Z: `live_orders` 0, unresolved 0/0, exposure 0 (0 markets), latch CLEAR, `operator_halt` false, equity room ≈ $0.3891 (no new realized change). |
| 7 | Account-risk reader | No `ACCOUNT_RISK_SAYS_UNREADABLE`, `ACCOUNT_DRAWDOWN_UNREADABLE` or Traceback in the 30-min observation |
| 8 | Unrelated services | `l5-btc5m-live` and `l5-pmus-live` are not changed (no new deployment on either) |

Pre-deploy baseline (read-only, 6 Dec 00:12Z): `l5-halt-watchdog` deployment `c3720459` on `release/l5-halt-watchdog-0ffb75bac` sweeps every ~20 s with:
- `cancel_enabled: true`;
- `managed_lanes: ["http://pmus-spring-l5-probe.railway.internal:8090:OK:0"]`;
- registries `pmus-spring-l5-probe:8090:OK`, `l5-btc5m-live:8090:OK`, `l5-pmus-live:8081:OK`;
- `open_orders: 0`, `max_order_age_s: 300`.

## 6. Rollback

On Railway, roll `pmus-spring-l5-probe` back to deployment **`4ea51db3`** (SHA `09425965d`, branch `release/pmus-edge-taker-86601f8a8`). After the rollback, confirm that `PMUS_TWO_SIDED_SUBMISSION_LOCK=1` and `PMUS_EDGE_TAKER=0` are in effect. If the rollback restored older variable values, set these two explicitly. This redeploys locked.

Rollback needs no new approval: it only returns to the currently deployed SHA in a locked state.

## 7. What this does NOT authorize

- No live window: `PMUS_TWO_SIDED_SUBMISSION_LOCK` stays `1`.
- No `PMUS_EDGE_TAKER=1` and no `PMUS_TWO_SIDED_ALLOW_TAKER=1`.
- No `PMUS_RN1_PIN`.
- No change to any other service.
- No capital increase and no risk-baseline reset.

Moving to a live window needs this disarmed deployment verified (§5 all pass) **and** a separate owner approval of the live package §9.

Live tests are sequential only, per the owner on 2026-12-06T01:04:59Z:
- the edge-taker probe goes first and alone on the account;
- it needs a fresh account-room read and a separately approved SHA and window;
- there is no concurrent sizing variant.

The limits stay N 0.09 / CUM 0.36 / RT 0.05, re-derived from R at preflight.
