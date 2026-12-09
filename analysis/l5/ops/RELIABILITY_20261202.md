# Operational reliability review — 2 Dec 2026

Scope: the sports bot (`pmus-spring-l5-probe`, release candidate 3bedcf3ed,
engine b18e54838, `src/pmus_sports_two_sided.py`), the account-risk publisher
(`l5-pmus-live`, 9b5f4995a), and the Railway project as a whole. Read-only on
Railway (logs, metrics, deployments, service config). No deploys, no variable
reads, no restarts. Code fixes are on `dev/l5-reliability` (from
`dev/l5-favorite-simple`), not deployed.

Evidence windows: bot logs 28 Nov 00:00Z – 2 Dec 03:25Z (service-level
filtered queries: 49 `boot` lines, 199 `ACCOUNT_RISK`/`boot` lines, 501
audit-timing lines); previous bot deployment 07cb1d9f heartbeats 01:45–03:04Z;
current deployment dab719b6 03:04–03:25Z; publisher heartbeats 02:22–03:24Z
(fields extracted with jq only); 24 h metrics for all 51 services.

## 1. Market feed "silently disconnected"

### What happened (deployment 07cb1d9f, 2 Dec)

| time (Z) | ws.connected | reconnects | subscribed_want | last_frame_age_s | gateway_fallbacks (by cause) |
|---|---|---|---|---|---|
| 01:45:25 | `ws_connected` conn 1, want 1 | 0 | 1 | 0.6 | 69 no_book |
| 02:19:41 | true | 0 | 1 | 0.1 | 2000 (1923 no_book, 77 not_two_sided) |
| 02:22:52 | true | 0 | **0** | 14.9 | 2272 |
| 02:45:52 | `ws_reconnect` err `ConnectionClosedOK: received 1001 (going away) max connection age` | 1 | 0 | – | – |
| 02:48 → 03:03 | false | 1 | 0 | 147 → 1089 | 3746 → 4548 (all no_book / not_two_sided) |

Root cause, with evidence:

* The venue closes the market socket at a **maximum connection age of about
  60 minutes** (01:45:25 to 02:45:52, 60.5 min). The client does reconnect
  after a 1001 close: the `except Exception` in `TwoSidedWs._run` catches
  `ConnectionClosedOK`, counts a reconnect, and backs off 1 s.
  `test_reconnects_after_max_age_close_when_markets_are_wanted` pins this
  (second connection, every wanted slug subscribed again).
* `subscribed_want = 0` **does** stop reconnection, by design: `_run` sleeps
  while `wanted()` is empty, and `want` is `sports_active()` (markets with
  orders or inventory). The last active sports market had been released at
  about 02:22, so from 02:45 nothing needed a socket. When a market becomes
  active again, `drain_ws_events` calls `set_slugs` on the next pass and the
  socket reconnects within about 1 s. The intl guard socket behaves the same
  way (`tokens` empty → no socket), which is why `intl_guard.ws.connected`
  was false too. Nothing was broken. The heartbeat just could not show the
  difference between "idle" and "dead". It now reports
  `ws.idle_no_markets`.
* **No stale-book decisions.** `fresh_bbo` returns a WS top only when it is
  two-sided and either changed within `fresh_s` (3 s) or the open socket
  delivered a frame within 3 s and the top came on that connection.
  Otherwise the caller polls the gateway BBO. The rising
  `gateway_fallbacks` were all `no_book`/`not_two_sided`: these are reads for
  candidate markets that the socket never subscribes to. None were `stale`.
  This is the expected cost of subscribing only active markets.
* **Latent hole (fixed):** error frames counted as data frames. `ingest()`
  set `last_frame_t` for every frame, `{"error": ...}` included. So:
  (a) a cached top that had gone stale passed `fresh_bbo` as "live" for 3 s
  after each error frame (`test_error_frame_does_not_make_a_stale_top_fresh`
  failed before the fix); and (b) a socket that answered only errors never
  reached the 60 s silent-stream reconnect, because errors arrived every
  ~20 s.

### `ws_error_frame {"error":"invalid_message"}` every ~20 s

The invalid message is the client's own **`{"heartbeat": {}}`**. The client
sent it whenever the socket had been idle for `IDLE_HEARTBEAT_S = 20` s, and
it also echoed any server heartbeat. Evidence:

* Deployment dab719b6, 03:05:09–03:23:11: 32 error frames, spaced 20–23 s
  apart. Longer gaps fall in busy periods, where `recv()` never timed out
  and so the idle heartbeat was never sent.
* The private stream established the same on 29 Nov
  (`src/pmus_private_ws.py`: 13 frames in 70 s, all `invalid_message`). The
  venue SDK sends only `subscribe`/`unsubscribe` and relies on the
  websocket protocol ping.

Fix (477186f0f): only `subscribe` is ever sent (`guard_outbound` now rejects
`heartbeat`). Idle liveness uses a protocol `ping()`/pong. A pong or a data
frame keeps the silent-stream reconnect away. Only a data frame can make a
top fresh. Error frames are counted (`status.error_frames`) and logged, but
they never refresh `last_frame_t`. The WS view can only be trusted less
than before, so this can produce more gateway fallbacks, never fewer.

Not changed (deferred): reconnecting ahead of the 60-minute age limit. The
current gap at the limit is about 1 s of backoff plus the handshake, and
the gateway fallback covers it. The intl socket (`_IntlSocket._ws_run`,
`ping_interval=None`, an application "PING" every 10 s) has no
receive-deadline. A half-open link would leave `connected=true` with no
data. The guard would then fail closed (prices older than `max_age_s`
block openings) but would not recover before a restart. There is no
production evidence that this has happened, so it is reported, not
changed.

## 2. Account-risk readings unavailable

### Producer reasons (publisher 9b5f4995a)

`account_risk_line()` → `readable=false` with `reason`:

| reason | when |
|---|---|
| `RISK_READ_FAILED:<Exc>` | store/limits read raised (also from the registry's `_risk_block` wrapper) |
| `RISK_NOT_A_MAPPING` | registry wrapper: risk callable returned a non-mapping |
| `DAY_READ_FAILED:<Exc>` | `realized_current_utc_day()` raised |
| `UNRESOLVED_COST_BASIS_UNREADABLE` | `unresolved_bound()` missing/raised |
| `UNRESOLVED_COST_BASIS:<n>` | n settled markets booked at the $1/share bound awaiting a measured cost |
| `CUMULATIVE_CEILING_UNREADABLE` | `max_cumulative_loss_usd` absent — **and also the fallback label when the day figure is None because of a nonzero unattributed residual or an undated settlement** (mislabel; see deferred) |

Plus the `portfolio_drawdown` block: `state` ON/OFF/UNREADABLE; a null
`drawdown_usd` (consumer: `ACCOUNT_DRAWDOWN_UNREADABLE`); equity reasons
`BUYING_POWER_NOT_READ`, `BUYING_POWER_STALE`, `ORDER_STATE_UNCERTAIN`,
`POSITIONS_UNREADABLE`, `EQUITY_LINES_FAILED:<Exc>`. The registry document
itself can be `readable:false` when the ledger cannot be read.

### Consumer reasons (bot + `src/l5_account_risk.py`)

Snapshot/transport: `ACCOUNT_RISK_URL_NOT_SET`, `ACCOUNT_RISK_NOT_READ_YET`
(no snapshot since boot), `ACCOUNT_RISK_SNAPSHOT_STALE` (reader snapshot
older than 30 s), `ACCOUNT_RISK_UNREADABLE:<Exc>` (fetch error, 3 s
timeout), `ACCOUNT_RISK_ERROR:<Exc>`. Document: `ACCOUNT_RISK_NOT_PUBLISHED`,
`ACCOUNT_RISK_UNDATED`, `ACCOUNT_RISK_STALE` (`as_of_utc` > max age),
`ACCOUNT_RISK_SAYS_UNREADABLE` (producer `readable=false`; producer reason in
`why`), `ACCOUNT_RISK_FIGURES_UNREADABLE`, `ACCOUNT_RISK_FOR_ANOTHER_DAY`,
`OWN_LOSSES_UNREADABLE`. Limits: `ACCOUNT_DAILY_LOSS_HALT`,
`ACCOUNT_CUMULATIVE_LOSS_CEILING`, `ACCOUNT_DRAWDOWN_{NOT_PUBLISHED,
OFF_AT_PUBLISHER, <state>, UNREADABLE, OWN_UNREADABLE, LIMIT,
PUBLISHER_REFUSES}`, `ACCOUNT_CAP_UNSET_OR_UNREADABLE`,
`ACCOUNT_EXPOSURE_CAP`.

### Occurrences, 28 Nov 00:00Z – 2 Dec 03:25Z (bot `ACCOUNT_RISK` transitions)

| state | episodes | total time | median | max |
|---|---|---|---|---|
| OK | 97 | 97.6 h | 18.5 min | 11.7 h |
| `ACCOUNT_DRAWDOWN_UNREADABLE` | 44 | 0.24 h | 21 s | 64 s |
| `ACCOUNT_RISK_SAYS_UNREADABLE` | 6 (5 closed) | 1.03 h closed + current (since 03:00:18, still open at 03:25) | 19 min | 19 min (closed) |
| `ACCOUNT_RISK_FOR_ANOTHER_DAY` | 2 | 28 s | 14 s | 14 s (at 00:00Z rollover) |
| `ACCOUNT_RISK_SNAPSHOT_STALE` | 1 | 11 s | – | publisher redeploy 30 Nov 16:00 |

The SAYS_UNREADABLE episodes started at 28 Nov 05:55, 30 Nov 16:00 (after
the publisher redeploy), 1 Dec 20:08 and 21:10, 2 Dec 03:00 (the bot was
redeployed into it at 03:04). The cause of the current episode comes from
the publisher heartbeat (`day_realized.unresolved_cost_basis`): the count
went 0 → 1 at 03:00:25 (`astatc-nba-atl-mia-2026-12-01-pts-jaljoh-gte20`),
→ 2 at about 03:09 (`aec-nba-atl-mia-2026-12-01`), → 1 at about 03:22. The
producer reason is therefore `UNRESOLVED_COST_BASIS:<n>`. Owner-manual
markets settle and are booked at the $1 bound until the venue cost is
attested, which takes about 20 min per market. Faster recovery here is the
incremental venue cost attestation that another workstream is building
(`src/l5_venue_cost_attestation.py`, untouched here). The drawdown flaps (44
× ~20 s) are the publisher withholding its value during reconciliation
uncertainty. Both stay fail-closed. The reader refreshes every 5 s, so
recovery on the bot side is already within one read of the publisher.

Fix (91a58d05e): the bot could not see the producer reason. `evaluate()`
puts it in `why`, but the `ACCOUNT_RISK` log did not include it, and the
line was written only when the bot's own reason code changed. The heartbeat
`account_limit` had no `why` either. `ACCOUNT_RISK` now logs `why` and
`last_error`, and logs again when either changes. `account_limit_status`
shows both. This changes reporting only: the verdicts are the same.

## 3. Startup and market rediscovery

Deployment dab719b6: created 03:02:57. Build and image took about 77 s;
`Starting Container` at 03:04:14; `boot`/`WRITER_LEASE_ACQUIRED` at 03:04:21
(+7 s); first `SELECTED` market at 03:04:47 (+26 s); `ws_connected` at
03:04:48; `REWARD_CHECK` at 03:06:29 (+128 s); `INVENTORY_RECONCILE` and
`ACCOUNT_AUDIT ok` at 03:08:17 (**+236 s**). This pattern holds across the
last 16 boots: first `REWARD_CHECK` 123–148 s after boot and first complete
`ACCOUNT_AUDIT` 227–248 s after boot. Over 99 audit rounds, the steady-state
gap from `REWARD_CHECK` to `ACCOUNT_AUDIT` was median 105 s, p90 134 s,
max 245 s.

With `PMUS_TWO_SIDED_AUDIT_MAX_AGE_S` set (4500 in production; the heartbeat
shows `max_age_s` 4500), new exposure is blocked until the first complete
audit (`audit_stale`, and `pilot_meter_unavailable` until the pilot meter
runs inside the audit). Every restart therefore costs about 4 min of no new
exposure. The two parts:

1. **120 s fixed wait.** `Engine.__init__` set `_last_reward` so that the
   first audit round is due about 2 min after boot. This was a hard-coded
   leftover from the reward-check-only era.
2. **About 105 s for the activity walk.** `/v1/portfolio/activities` from
   `PMUS_TWO_SIDED_AUDIT_SINCE` (14 Nov) is about 99 pages (heartbeat
   `venue_requests.by_route`: 99), at a signed request budget of 1 rps
   (`rps_budget: 1.0`). It is the same walk every hour.

Fix (921b2f1d9): `PMUS_TWO_SIDED_FIRST_AUDIT_DELAY_S` (default 120, today's
behaviour; negative values clamp to 0). Setting it to 0 makes the first
audit due on the first loop pass and saves about 2 min per restart. The
audit still has to complete before any new exposure.

Proposed, not implemented: an incremental activity cache on `/state`. Keep
the rows from the last complete walk with their newest time. On the next
audit, walk only until the pages overlap a cached row, by identity, older
than an overlap margin. Fall back to the full walk if there is no overlap
or the cache is missing or corrupt. This would cut both the startup walk
and the hourly walk from about 100 pages to a few. It is not implemented
because the audit is the venue-truth source for the pilot loss stop.
Activity rows would have to be proven immutable (for example, that
`realizedPnl` on a trade row is never filled in later;
`trades_missing_realized` suggests it can be absent at first) before a
cache can stand in for a fresh read. That needs a replay check against
recorded walks first.

## 4. Settings that need a restart

`src/pmus_sports_two_sided.py` reads about 294 `PMUS_*` settings once, as
module constants at import. About 38 more are read inside functions, but
Railway variables only reach a container on redeploy, so in practice every
setting needs a restart. Submission-lock state is already re-evaluated on
every call (`lock_state()`), and the existing `runtime` lock value
(`PMUS_TWO_SIDED_SUBMISSION_LOCK=runtime`) polls the campaign-authorisation
service (`PMUS_CAMPAIGN_AUTH_URL`, every 20 s, fail-closed when stale). That
is the minimal safe mechanism that already exists for open/close-window
decisions without a restart. Making other settings mutable at runtime would
mean a hot-reload layer over hundreds of constants that are captured at
import across several modules. That is not small and would weaken the
"config at boot is the config" audit property, so it is reported only. The
practical lever is item 3: make restarts cheaper (≈4 min → ≈2 min, or
≈0.5 min with the cache).

## 5. Container restarts

* Bot (restart policy NEVER by design): 23 boots between 30 Nov 00:14 and
  2 Dec 03:04, with 23 deployments in the same window. Each boot matches a
  deployment, so there were **no crash restarts**. One build FAILED
  (b20593eb, 30 Nov 17:51) and two were SKIPPED; all other old deployments
  are REMOVED (superseded). From 28 Nov to 2 Dec there were 49 boots in
  total, at the same one-per-deployment rate. Development interruption
  comes from deploy churn (8 bot deploys on 1–2 Dec). Each one costs about
  77 s of build plus about 4 min of blocked new exposure (item 3).
* Publisher (restart policy ALWAYS): every `Stopping/Starting Container`
  pair since 25 Nov matches a deployment. There have been no crash restarts
  since the 30 Nov 16:00 redeploy, and no Traceback, `Killed` or
  `MemoryError` lines. The 30 Nov 16:00 redeploy caused the bot's only
  `ACCOUNT_RISK_SNAPSHOT_STALE` (11 s), followed by a 19-min
  SAYS_UNREADABLE.
* Watchdog: last deployed 29 Nov 17:44 and SUCCESS since then. Two earlier
  deploys were SKIPPED.

## 6. Infrastructure cost (24 h averages; report only)

51 services. **21 use 0 CPU and 0 memory** (not running): l5-e1-safety-monitor,
l5-book-shadow, l5-latent-quote-shadow, skillful-nature, btc-ref-collector,
giving-comfort, l5-window-collector, pmus-readonly-recovery,
gemini-econ-shadow, l5-live-habitat, l5-v1-shadow, l5-exec-shadow,
l5-5m-recorder, pmus-q1-executor, l5-transfer-supervisor-shadow,
l5-ops-research-live, l5-ops-research, polymarket-l5-replay-once,
polymarket-maker-ws-shadow, polymarket-temporal-shadow-run,
polymarket-temporal-shadow. They cost little or nothing to run but clutter
the project.

The 30 running services use about 1.19 vCPU and 29.4 GB RAM on average. At
a list price of about $20 per vCPU-month and $10 per GB-month (an estimate;
check the plan), that is roughly **$300–320 a month, more than 90% of it
memory**.

| service | vCPU avg | RAM GB avg | ≈ $/month | note |
|---|---|---|---|---|
| l5-pmus-live (publisher) | 0.204 | 5.31 | ~57 | needed; 5.3 GB is large for a ledger service; worth a memory profile |
| l5-btc5m-live | 0.034 | 3.86 | ~39 | **memory rising 3.67 → 4.05 GB in 24 h (leak?)** |
| l5-fidelity-runner | 0.072 | 3.87 | ~40 | research |
| l5-native-shadow | 0.027 | 3.60 | ~37 | research shadow |
| gemini-l5-shadow | 0.038 | 2.70 | ~28 | Gemini experiment — candidate to stop (CLAUDE.md: no re-runs without new hypothesis) |
| pmus-ws-evidence-recorder | 0.079 | 2.39 | ~25 | read-only recorder |
| pmus-sports-forward-collector | 0.088 | 1.81 | ~20 | collector |
| pmus-shadow-breadth | 0.127 | 1.62 | ~19 | shadow |
| pmus-spring-l5-probe (bot) | 0.187 | 0.50 | ~9 | the bot |
| l5-shadow-loop | 0.001 | 0.78 | ~8 | **idle CPU, 0.78 GB held** |
| polymarket-maker-econ-shadow | 0.121 | 0.43 | ~7 | generic maker shadow (not L5 policy) |
| gemini-l5-faithful | 0.074 | 0.35 | ~5 | Gemini — candidate |
| l5-v1-1-shadow | 0.002 | 0.41 | ~4 | **near idle** |
| polymarket-wallet-shadow | 0.001 | 0.29 | ~3 | **near idle** |
| l5-pmus-observer | 0.018 | 0.23 | ~3 | memory spiked to 0.92 GB in the last hour |
| kalshi-l5-shadow, gemini-maker-shadow, l5-recorder, pmus-btc15m-tape, gemini-5m-collector, polymarket-l5-econ-ledger | ≤0.03 each | 0.12–0.19 each | ~1–2 each | Gemini ones are candidates; econ-ledger CPU ≈ 0 |
| l5-r1-probe, l5-r7-shadow-nopost | ≈0 | 0.09 / 0.02 | ~1 | near idle |
| l5-halt-watchdog | 0.004 | 0.06 | ~1 | needed |
| 5 × l5-*-straddle-shadow, l5-btc5m-public-recorder | ≈0.002 each | ≈0.02–0.03 each | <1 | cheap |

Candidates for the owner to review (nothing was stopped): the four Gemini
services (about $37/month together); the idle holders l5-shadow-loop,
l5-v1-1-shadow, polymarket-wallet-shadow, l5-r1-probe and l5-r7-shadow-nopost
(about $16/month); the overlapping research shadows (fidelity-runner and
native-shadow, about $77/month, if their evidence is no longer being read).
Also look at the l5-btc5m-live memory growth and the publisher's 5.3 GB.

## Fixes on `dev/l5-reliability`

| commit | change | trading effect |
|---|---|---|
| 477186f0f | market WS: no application heartbeat (protocol ping instead); error frames never liveness; `error_frames`, `idle_no_markets`, `last_alive_age_s` in status | WS book trusted only on real data frames (can only add gateway fallbacks) |
| 91a58d05e | `ACCOUNT_RISK` log + heartbeat carry the publisher's `why` and `last_error`; new line on a change of either | none (reporting) |
| 921b2f1d9 | `PMUS_TWO_SIDED_FIRST_AUDIT_DELAY_S` (default 120 = unchanged) | none at default |

Full suite (sequential, `python -m pytest -q -p no:cacheprovider tests`): 26 failed, 8162 passed, 28 skipped, 1 xfailed — the 26 failures are exactly the release-candidate baseline set; no new failures.

Tests: `tests/test_pmus_two_sided_ws_reliability.py` (6, five failed before the
fix), `tests/test_pmus_account_risk_reason.py` (3, two failed before),
`tests/test_pmus_first_audit_delay.py` (3, all failed before).

## Deferred

* Publisher reason label: when `utc_day_realized_usd` is None because of
  unattributed or undated rows, `account_risk_line` reports
  `CUMULATIVE_CEILING_UNREADABLE`. It should report a day-specific reason,
  for example `DAY_UNATTRIBUTED_RESIDUAL`/`DAY_UNDATED_SETTLEMENT`. This
  belongs to the publisher branch, alongside the attestation work.
* Faster `UNRESOLVED_COST_BASIS` recovery: the incremental venue cost
  attestation (other workstream).
* Incremental activity cache for the audit walk (item 3). It needs an
  immutability check on recorded walks first.
* Intl guard socket receive-deadline (item 1).
* Optional proactive WS rotation before the venue's ~60-min age limit.
