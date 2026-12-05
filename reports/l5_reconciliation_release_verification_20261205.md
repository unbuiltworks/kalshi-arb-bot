# Reconciliation release: deployed disarmed and verified (2026-12-05)

**Authorized by the owner on 2026-12-05.** Both services were deployed disarmed. Nothing was armed, no order was submitted, and recovery and the pair-cap exemption were not touched.

## Deployments

| Service | Release branch | SHA (verified in Railway config and deployment meta) | Deployment | Rollback |
|---|---|---|---|---|
| `l5-btc5m-live` (first) | `release/l5-btc5m-own-ledger-rc4` | `ae03e3c5c99ebce16afe13f9e60c7a987ed07a40` | `7bdf358e-d788-4112-a2b0-9e4af139092d` SUCCESS 01:36:21Z | `1f46df986…` / deployment `81b61bd7…` |
| `l5-pmus-live` | `release/l5-pmus-live-acct-held-feed-rc3` | `a9bd0f14ca285ba92ac04ff321bef875558c3d76` | `7026794a-43a5-43c9-b7d6-3ed9ef8e6f08` SUCCESS 01:38:40Z | `d696a02b6…` / deployment `b69d17b1…` |

**Configuration.** Each service's variable names, Dockerfile, start command, restart policy, region and volume (`/state` for the lane, `/data` for the account service) are identical to before the deploy. Only the source branch and SHA changed. No recovery variable exists on the lane.

## Evidence-based verification (01:36–01:46Z)

| Check | Evidence | Result |
|---|---|---|
| Exact SHAs | `get-service-config` and deployment `commitHash` for both services | pass |
| Account reconciliation, ≥3 consecutive cycles | `L5_LIVE_HB` 01:40:39, 01:41:38, 01:42:49, 01:44:00, 01:45:00 — see below | 5/5 pass |
| Reconcile pass | `L5_LIVE_RECONCILE` 01:44:23 `reconciled: true`; venue net positions `{}` | pass |
| Heartbeats | Account `L5_LIVE_HB` about every 60 s. Lane `L5_BTC5M_RESIDENT_DISARMED` every 15 s since 01:36:22. | pass |
| Watchdog | `L5_WATCHDOG_SWEEP` every 20 s, before and after each deploy: all three registries `OK`, `open_orders 0`, `cancel_enabled true`, no emergency, no `read_error` | pass |
| Outstanding orders | `order_progress.live_orders 0`, `parked 0`, `pending_terminal []`, `quarantined []`; watchdog `open_orders 0` | pass |
| Unexpected positions | `account_exposure` total $0, `markets_counted []`; venue net positions `{}`; lane settlement recovery exposure $0 | pass |
| Risk accounting | Unchanged from the pre-deploy read at 01:13Z (below) | pass |
| Errors / rate limits | No exception or traceback. `http_429 0`, `consecutive_429 0`, `unmet_demand 0`, not in cool-off. Throttled waits are the client pacer, at 1.23 rps against a 1.5 rps budget. | pass |
| Submission locks | Lane: `can_submit false`, envelope expired, `L5_SUBMIT_PAUSE`. Account: `SUBMISSION_PAUSED_FOR_DEPLOY` (`L5_SUBMIT_PAUSE=1`), `L5_SHADOW_ONLY` lock `blocked: [submit]`, `authorization_preflight.ok false` (`shadow_lock`, `absolute_deadline`, `campaign_approval`), and the account authorization `EXPIRED`. | enforced |

### Risk accounting before and after

| Field | Pre-deploy 01:13Z | Each of 5 post-deploy heartbeats |
|---|---|---|
| `lifetime_basis.reconciled` / `complete` | True / True | True / True |
| `lifetime_basis.rows` | 263 | 263 |
| `lifetime_realized_usd` | −79.2029 | −79.2029 |
| `unresolved_cost_basis.count` | 0 | 0 |
| `unresolved_accounting.count` | 0 | 0 |
| `day_realized.would_halt` | False | False |
| account exposure | $0 | $0 |
| available cash | 293.6962 | 293.6962 |

### Pre-existing conditions (not caused by this release)

- **REST book route 404.** The account preflight falls back to the authenticated socket. The same appeared on the old deployment at 00:45, 01:00 and 01:30Z. Non-blocking by design.
- **Reconcile drift on two October BTC15m legs.** The legs are `2026-10-12-0030z DOWN 2` and `2026-10-14-2230z UP 2.9`. Our books hold them; the venue reports 0. They are already known and excluded from exposure, and they appeared in the pre-deploy heartbeat.
- **`cost_basis_audit` deferred job.** It resumes about 5.4 s per tick off the trading path. The pre-deploy heartbeat showed the same job (23 resumes, then done).

## What genuinely needs more than this window

Elapsed time cannot verify any of these while the services are disarmed. Each needs a specific event, not a longer wait.

1. **The lane's `awaiting_own_settlement` path (release B).** It runs only when the lane has fills in a window and the account service books it before the lane's own settlement pass. That happens only in an armed campaign. **Watch:** in the first campaign, there should be no `OWN_LEDGER_MISSING_SETTLED_MARKETS` refusal for a market pending in the lane ledger.
2. **The held-at-bound feed booking (release A).** It runs only when a BTC5m window settles with a row held at the $1 bound, which also requires trading. **Watch:** in the first campaign, zero `UNRESOLVED_COST_BASIS` blocks, with booked figures later confirmed by the venue walk.
3. **The 00:00Z day boundary.** `day_realized` rolls then. The release does not touch it, but the first roll on the new SHAs is the first time it runs on this code. It is not a gate for the recovery deployment.

None of these blocks the recovery deployment with recovery OFF. That deployment changes only the lane, and with recovery unset it is behaviour-identical to `ae03e3c5c`.
