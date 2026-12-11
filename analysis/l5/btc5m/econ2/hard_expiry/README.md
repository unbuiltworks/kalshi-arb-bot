# BTC5m hard campaign expiry (branch `dev/l5-btc5m-hard-expiry`)

Base: owner-approved safety release `077cf208efa4cc349724a91c5f58ee2877bcc4f1`.
Offline only. Nothing here is deployed, armed or approved. Live use needs the owner's approval for an exact SHA.

## Incident (2026-12-11)

The owner authorized the campaign to end at 01:00Z. The lane traded windows 0100z and 0105z.

### Root cause in the code

1. **Which deadlines the code checked at order time (base 077cf208).**
   - `Btc5mExecutor.arming_refusal` (`src/l5_btc5m_execution.py`) runs inside `_place`, the single submit choke point, before `transport.submit`. It checks **only `L5_BTC5M_NOT_AFTER`**, and only `at > NOT_AFTER`. It does not read any document expiry.
   - `AUTH.authorize_arming` (`src/l5_live_authorization.py`) checks campaign-approval `expires_utc` and `L5_LIVE_AUTH_NOT_AFTER`. It does this at the per-window transport arming boundary, not on each order.
   - `PMODE.enter_armed` checks envelope `expires_utc` against `not_after_utc`, once, when the lane arms.
   - The runner's rolling window list (`campaign_markets`) is bounded by approval `window_starts` / `last_open_utc` and `max_windows`.
   - The runner's persistent loop moves to MONITOR when `L5_BTC5M_NOT_AFTER` passes, and only then.
   - Probe `expires_utc`, halt-doc `expires_utc` and `L5_LIVE_AUTH_MAX_WINDOWS` (a count) are checked by their own gates. They are not a campaign deadline.
2. **Why it traded until 01:25Z.** `scripts/l5_btc5m_arming_package.py::build` computes `end = t0 + n·5m` and writes that single `end` into every deadline it prints: `L5_BTC5M_NOT_AFTER`, `L5_LIVE_AUTH_NOT_AFTER`, envelope, approval and probe `expires_utc`, halt `expires_utc`, `last_open_utc` and `window_starts`. The package was regenerated for a later T0, so it printed 01:25Z everywhere. The 01:00Z the owner authorized appeared in no deployed document and no env var. Every gate listed in point 1 therefore agreed on 01:25Z. Each gate was correct for its inputs; the inputs were wrong.
3. The intended stop was an agent-scheduled `L5_SUBMIT_PAUSE` redeploy. It depended on that session staying alive, and it died when the session restarted. No component of the lane or the watchdog knew about 01:00Z on its own.

## Design (minimal, fail-closed)

### New module: `src/l5_btc5m_hard_expiry.py` (stdlib only)

- `effective()` returns the **minimum** of every configured source:
  - `L5_BTC5M_HARD_EXPIRY_UTC` (new owner field)
  - `L5_BTC5M_NOT_AFTER`
  - `L5_LIVE_AUTH_NOT_AFTER`
  - envelope `expires_utc`
  - approval `hard_expiry_utc` (new), `expires_utc`, `last_open_utc`+5m and `max(window_starts)`+5m
  - halt doc `expires_utc`
  - probe doc `expires_utc` and its last market's end
- A source that is set but unreadable (bad JSON, naive time, garbage) makes the whole result unreadable, and every caller refuses. An absent source contributes nothing.
- `refusal(market, now)`:
  - returns `CAMPAIGN_HARD_EXPIRY` when `now > expiry`, the same `>` that NOT_AFTER uses;
  - returns `CAMPAIGN_HARD_EXPIRY_UNREADABLE` when a source is unreadable;
  - returns `CAMPAIGN_HARD_EXPIRY_WINDOW_ENDS_AFTER` when the market's window ends after the expiry. No order may outlive the campaign.

### Executor (`src/l5_btc5m_execution.py`)

- **Submit gate.** `arming_refusal` calls `HX.refusal` right after the NOT_AFTER check. Because `_place` checks `arming_refusal` before any reservation, ledger write or `transport.submit`, every submit path is covered.
- **Every step.** After the venue poll, if `HX.passed(now)`, `_hard_expiry_unwind`:
  - cancels every live order of ours by exact id through the existing `_cancel`, which re-reads each order and books any fill that raced the cancel;
  - writes the durable state ARMED → MONITOR, once per process, through `_hard_expiry_latch`. A HALTED or STOPPED latch is never overwritten;
  - prints `L5_BTC5M_CAMPAIGN_HARD_EXPIRY` and puts `hard_expiry` in the report.

  The step does not short-circuit. Polling and reconciliation continue, and the decision still runs, but every submit is refused at the gate. This keeps the existing NOT_AFTER and halt-doc expiry behaviour and their tests unchanged. In particular, an expired halt doc still does not set the campaign-terminal latch.

### Runner (`src/l5_btc5m_runner.py`)

The persistent loop's "campaign ended → MONITOR" branch now uses the effective hard expiry instead of NOT_AFTER alone, after which `lifecycle_step(expire_only)` runs as before. An unreadable source takes the existing HALTED path.

### Restart and re-arming (`src/l5_persistent_mode.enter_armed`)

`enter_armed` refuses with `CAMPAIGN_HARD_EXPIRY` at or after the expiry, and with `CAMPAIGN_OUTLIVES_HARD_EXPIRY` when the campaign end is later than the expiry.

A restart after the expiry stays disarmed for three reasons:
- the durable state is MONITOR;
- `arming_refusal` still refuses, because the deadline comes from env and documents, not process memory;
- `enter_armed` refuses.

Nothing re-arms automatically.

### Package (`scripts/l5_btc5m_arming_package.py`)

- New option `--hard-expiry <owner-authorized end>`. `build` raises `OWNER_HARD_EXPIRY_DIFFERS_FROM_PACKAGE_END` unless the last window ends exactly then. In the incident (owner 01:00Z, package 01:25Z) this refuses outright. The operator has to get a new owner approval; the package never truncates silently.
- The package always emits approval `hard_expiry_utc` and `L5_BTC5M_HARD_EXPIRY_UTC`.
- `validate` adds `HX.package_failures`. It fails the package when:
  - the owner field is missing;
  - approval and env disagree;
  - any document deadline differs from the hard expiry;
  - any window ends after it.
- The CLI output shows `hard_expiry_source`. Without `--hard-expiry` it reads "DERIVED FROM T0 -- NOT OWNER-CONFIRMED". The option is optional so that existing package tests and CLI callers keep working (see residual risks).

### Watchdog (`src/l5_watchdog.py`, the independent `l5_halt_watchdog` service)

New optional variable `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC`. Optional grace: `L5_WATCHDOG_BTC5M_HARD_EXPIRY_GRACE_S`, default 30.

Past the expiry, each sweep selects every non-terminal `cpc-btc-updown-5m-` order on the book. Selected orders are cancelled through the existing `_cancel_targets`, which requires the ownership registry, venue corroboration (AUTOMATIC, same market) and a re-read. Manual and sports orders are never selected.

The halt (`BTC5M_CAMPAIGN_HARD_EXPIRY`) is asserted when any of these holds:
- an order was created after the expiry (a new submission), or its age is unknown;
- the watchdog has no cancel power (credential-free or no oracle);
- an order is still open after the grace.

A set but unreadable value, including a naive time, is treated as already passed. With the variable unset, nothing changes.

The check runs inside the existing sweep and does not depend on the lane process. In credential-free mode the rows come from the executor's registry report, and a dead lane already halts through `EXECUTOR_REPORT_STALE`.

## Tests

`tests/test_l5_btc5m_hard_expiry.py` has 23 tests:
- the minimum over all sources, and fail-closed on unreadable sources;
- incident replay: NOT_AFTER is still open but the owner expiry has passed, so nothing is submitted;
- no order is placed for a window ending after the expiry;
- nothing changes before the expiry;
- resting order `v1` is cancelled by exact id and the state goes ARMED → MONITOR;
- after a restart past the expiry nothing is sent and `arming_refusal` still refuses;
- the package emits one consistent hard expiry, refuses an owner end earlier than the last window, and refuses inconsistent NOT_AFTER, LIVE_AUTH_NOT_AFTER, env vs approval, and envelope values, plus a missing field; `validate` reports these;
- `enter_armed` refuses past the expiry or when the campaign outlives it;
- watchdog: cancels the BTC5m order by exact id and leaves sports alone; halts on a submission after the expiry; halts without cancel power; does nothing before the expiry; parses its env.

`tests/test_l5_btc5m_execution.py`: the import-isolation pin now admits `l5_btc5m_hard_expiry as HX`.

### Suite comparison

The suite covers BTC5m execution, exec_hygiene, runner, runner_scenarios, persistent arm/mode/latch_reset/rollover, consecutive_loss_stop, larger_package, dynamic_accum, controller, accumulation (and all_windows, selection package, maker_only, daily_headroom, postcampaign), dockerfile_import_closure, campaign lifecycle/preflight, approval generator, and all watchdog suites.

| Commit | Passed | Failed |
|---|---|---|
| 077cf208 | 1236 | 3 |
| this branch | 1259 (1236 + 23 new) | the same 3 |

The 3 failures exist on the base already: package CLI tests that fail `DAY_REALIZED_NOT_SUPPLIED`. There are no new failures.

Python 3.11 import smoke passes for the hard-expiry module, watchdog, persistent_mode, execution, runner and package. `deploy/l5_btc5m_live/Dockerfile` gains `COPY src/l5_btc5m_hard_expiry.py`. The watchdog image needs no new file, because the check is inline in `l5_watchdog.py`.

## Residual risks

- **`--hard-expiry` is optional in the CLI.** An operator can still skip it, and the package then derives the end from T0. The output flags this as not owner-confirmed. Making it required would break existing CLI tests and callers; that is a one-line change once the owner wants it.
- **Halt blast radius.** The watchdog's halt is account-wide, so on a breach it also stops the sports lane, and the next sweep's emergency path cancels every *owned* order. It fires only on a breach: a late submission, no cancel power, or an order still open past the grace.
- **Taker fills.** An order that fills immediately after the expiry never rests, so the watchdog cannot see it. The executor's submit gate is the only barrier for that case.
- **`L5_LIVE_AUTH_MAX_WINDOWS`** is a count, not a time, and is not part of the minimum. It is still enforced by the authorization layer.
- **Halt-doc expiry semantics.** An expired halt doc now also triggers the hard-expiry unwind: orders are cancelled and the state goes to MONITOR. It still does not set the campaign-terminal latch, so existing behaviour is preserved.
- **Order-time clock.** The gate uses the step's `now`. There is no second wall-clock read immediately before `transport.submit`.
- **No runner-level test of the new MONITOR trigger.** The runner change only swaps NOT_AFTER for the minimum, and the existing runner tests pass. A runner-level test where the hard expiry is earlier than NOT_AFTER was not added.

## Deployment notes (not done here; owner approval for an exact SHA required)

- **Lane.** Redeploy `deploy/l5_btc5m_live` from this SHA. Generate the package with `--hard-expiry <owner end>` and set every printed variable, including `L5_BTC5M_HARD_EXPIRY_UTC`. Confirm that `validation.ok` is true and that `hard_expiry_source` reads OWNER.
- **Watchdog.** Redeploy `deploy/l5_halt_watchdog` from this SHA and set `L5_WATCHDOG_BTC5M_HARD_EXPIRY_UTC` to the same value; optionally set `..._GRACE_S`. Cancelling needs the existing `L5_WATCHDOG_CANCEL=YES` together with `L5_ORDER_REGISTRY_URL` and the credentials that are already configured. Without them the watchdog backs the expiry with the halt alone. No new credentials are handled.
- **Combining with adaptive completion.** The change is small and separable: one new module, about 10 lines in `arming_refusal` and `step`, two methods, and two hunks in the runner and persistent_mode. It should combine with `dev/l5-btc5m-adaptive-completion` with at most trivial conflicts.
