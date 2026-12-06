# PMUS_EDGE_TAKER: bounded LIVE window authorization (Step B), 6 Dec 2026

> **NOT AUTHORIZED. Separate explicit owner approval is required.** Nothing in this document has been run.
> Step A (disarmed deployment) is complete and verified (§1). This document is the separate Step B of
> `reports/l5_edge_taker_live_authorization_package_20261205.md` §9; the stop criteria (§10) and the
> reconciliation procedure (§11) of that package apply unchanged.

## 1. Step A: deployed and verified (all 8 checklist items PASS)

| # | Check | Evidence | Result |
|---|---|---|---|
| 1 | Deployment | `pmus-spring-l5-probe` deployment **`a64448e5-dfd4-405b-ba9b-857f34e273f9`**, SUCCESS, commit **`d40c7ebc1b28720445fb4ae139d2ad93843f49f7`**, branch `release/pmus-edge-taker-rc-d40c7ebc1` (pushed from the verified bundle), single replica, restart policy NEVER. The first build (`0a285063`) was SKIPPED by the service's watch pattern; its snapshot was redeployed. | PASS |
| 2 | `EDGE_TAKER_CONFIG` (02:41:07Z) | `inert` = [`PMUS_EDGE_TAKER_not_1`]; `locked_now` new/all true; `taker` false; `allow_taker` false; `taker_only` true; `exact_decision_fee`, `strict_risk`, `depth_match`, `best_bid_mode`, `live_fair` true; `fee_theta_cons` 0.11; `max_usd` 0.09, `cum_loss_stop` 0.36, `rt_loss_stop` 0.05; `persisted.trades` 0, `halt` null; `open_worst_usd` 0; `max_trades` 20. | PASS |
| 3 | Inert reason | `inert` ≠ null and `locked_now.new` = true on the same line. | PASS |
| 4 | No order activity, 02:41:07–03:11:30Z | 0 `ORDER`/`FILL`/`TAKER_TRADE`/`TAKER_HALT`/`PMUS_MICRO_PREVIEW` events and 0 `place_refused_*` lines (filter verified against a known line). The 03:10:48Z heartbeat shows `submission_lock` new_exposure_locked and completions_locked true, `resting_orders_usd` 0, and only GET routes on the signed budget. Activity seen: paper-only `XV_PAPER_ENTRY` and `COMBO_MAKER_SKIP` lines, as in the base. | PASS |
| 5 | Watchdog | `l5-halt-watchdog` `c3720459`, sweep 02:41:14Z (7 s after boot): `managed_lanes` `pmus-spring-l5-probe:8090:OK:0`; registries all 3 `:OK`; `open_orders` 0; `emergency_cancel` false; `cancel_enabled` true. | PASS |
| 6 | Account heartbeat 03:09:34Z vs 00:01:58Z | `live_orders` 0, exposure 0, unresolved 0/0, latch CLEAR, `operator_halt` false, equity room **0.3891** (unchanged), lifetime −79.4351 (unchanged). | PASS |
| 7 | Account-risk reader | 0 `UNREADABLE` / Traceback lines in the observation. | PASS |
| 8 | Unrelated services | `l5-btc5m-live` still `8ebe8d42` (8f2cbe6f6, disarmed); `l5-pmus-live` still `7026794a`. | PASS |

Evidence: `reports/evidence/edge_taker_rc_20261205/disarmed_deploy_20261206/`.

## 2. Sizing at the current room (re-derived; must be re-read at preflight)

R = 0.3891 (03:09:34Z) → CUM = floor_cent(0.3891 − 0.02) = **0.36**; N = **0.09** (W = 0.11; 3·W = 0.33 < 0.36); RT stop **0.05**.
These are the ceilings. If the preflight heartbeat gives a smaller R, use the smaller §6 values; if R < 0.05, BLOCKED. Never higher.

## 3. What the owner would approve

| Item | Value |
|---|---|
| Service / SHA | `pmus-spring-l5-probe`, already running `d40c7ebc1b28720445fb4ae139d2ad93843f49f7` (no new code) |
| Window | **One window, ≤ 2 h**, during a live in-play CBB slate (the paper sample ran 23:00Z–02:00Z). Proposed: **2026-12-06 23:30Z → 2026-12-07 01:30Z**; any start ≥ 10 min after the change is set. |
| Market | One pinned in-play market, chosen at preflight under the package's slug rule (live, mapped intl fair, ≥ 10 contracts at touch, settlement text recorded). `PMUS_TWO_SIDED_MAX_MARKETS=1`. |
| Variables set in one change | `PMUS_EDGE_TAKER=1`, `PMUS_TWO_SIDED_ALLOW_TAKER=1`, `PMUS_RN1_PIN=<slug>`, `PMUS_EDGE_TAKER_MAX_TRADES=<persisted.trades + 10>` (= 10 now), `PMUS_TWO_SIDED_SUBMISSION_LOCK=window:<start>/<end>`. Everything else stays as deployed: `PMUS_EDGE_TAKER_ONLY=1`, MAX_USD 0.09, CUM 0.36, RT 0.05, exact decision fee, strict risk, depth match, θ 0.11. |
| Worst case | ≤ CUM $0.36 realized (strict-risk latch admits ≤ 3 worst-case trips); expected paper result ≈ 6–7 trips, ≈ +$0.15–0.18 (paper, unproven live). |
| Sequencing | Alone on the account: BTC5m stays disarmed, no other lane trading, no concurrent sizing variant. |

## 4. Procedure (from package §9 Step B)
1. Fresh account heartbeat → recompute §2. Preflight within 30 min: flat account, risk reader readable, watchdog lane `:OK`, BTC5m disarmed, no other lane with open orders.
2. Choose the pin; record PMUS + intl books and settlement text.
3. Set the variables in §3 in one change (this redeploys).
4. Before the window opens: new `EDGE_TAKER_CONFIG` shows `inert` null, `locked_now.new` true, values as computed; pinned `CANDIDATE_EVAL` fair-age p90 < 2 s; zero `ORDER` lines.
5. During the window: monitor `TAKER_TRADE`, `TAKER_HALT`, `TAKER_DEPTH_MISMATCH`, `place_refused_*`, `ORDER`, `FILL`, watchdog sweeps. Stop on any package §10 criterion (lock `1`, then reconcile).
6. At end + 600 s: `PMUS_TWO_SIDED_SUBMISSION_LOCK=1`, `PMUS_EDGE_TAKER=0`, `PMUS_TWO_SIDED_ALLOW_TAKER=0`, remove `PMUS_RN1_PIN`. **No automatic re-open**; a new window needs a new approval.
7. Reconcile per package §11 (venue order ids, cash rows, fees; settled ≠ realized until cash-confirmed; rebates/rewards separate).

**Rollback at any time:** lock `1`, taker `0`, allow_taker `0` (no order path with taker-only on); if the RC is suspect, roll back to `4ea51db3` (`09425965d`) and confirm the lock.

## 5. Not authorized by this document
Any second window, automatic rearm, size above N 0.09 / CUM 0.36 / RT 0.05, capital increase, baseline reset, maker (non-taker) orders, any change to `l5-btc5m-live`, `l5-pmus-live`, the watchdog or the recorder.
