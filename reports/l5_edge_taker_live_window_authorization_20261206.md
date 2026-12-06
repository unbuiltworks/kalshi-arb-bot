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
| Window | **One window, ≤ 2 h**, during a live in-play CBB slate (the paper sample ran 23:00Z–02:00Z). Proposed (superseded by §6, tonight): **2026-12-06 04:35Z → 06:35Z** on `aec-cbb-gnzg-ucla-2026-12-05`; any start ≥ 10 min after the change is set. |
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

## 6. Tonight: live scan 03:16–03:26Z and the proposed window (still NOT AUTHORIZED)

Scan: `scripts/intl_lead/et_prospective_sampler.py` (frozen entry rule, read-only, no credential), 10 min, every live mapped PMUS
moneyline (14 markets: 8 CBB, 3 CFB, 1 NBA, 2 NHL; 2,034 samples, 2,028 usable, 0 errors; intl fair age p90 2.4 s unchanged / 0.45 s changed).
Evidence: `reports/evidence/edge_taker_rc_20261205/live_scan_20261206_0318/`.

| Market | Phase at scan | Rule entries | Max edge after fee | Note |
|---|---|---|---|---|
| aec-cbb-cabap-ucrvs | CBB late H2 | 2 | 6.5c (rt 0.6c) | touch 76/123, exit 17/20: passes touch gate; game ends ≈ 03:45Z |
| aec-cbb-idhst-dxst | CBB late H2 | 1 | 7.5c | **1 contract at touch: fails the 10-contract touch gate** |
| aec-cfb-ind-ucla | CFB Q3 | 2 | 4.7c / 4.2c | CFB is not a validated category; game ends ≈ 04:30Z |
| 11 others | | 0 | ≤ 5.6c | rt or edge below threshold |

Ranking: every market with a qualifying entry ends before an approval + change + 10 min lead could open a window, or is outside the
validated category (CFB). The only CBB game still to start tonight is **Gonzaga–UCLA** (`aec-cbb-gnzg-ucla-2026-12-05`, tip-off 04:30Z):
mapping YES = Gonzaga, unambiguous intl token; PMUS book 0.45 × 41,393 / 0.47 × 8,808 (03:2xZ), intl 0.46/0.47 with ~6.9k/16.8k depth;
both settlement texts settle to the winner including overtime (PMUS tie → 0.50, delay → last fair price). Nothing about its in-play edge
frequency is known yet; the 10-min scan rate was 1.9 rule entries per market-hour across all markets, and 0 trades is an acceptable outcome.

Fresh account read (heartbeat 03:27:04Z): R **0.3891** (unchanged), live orders 0, exposure 0, unresolved 0/0, latch CLEAR, operator halt
false, lifetime −79.4351 → sizing unchanged: N **0.09**, CUM **0.36**, RT **0.05**, MAX_TRADES **10** (persisted trades 0).
Watchdog 03:28:45Z: probe lane `OK:0`, all 3 registries OK, open orders 0. Probe service: still `a64448e5` (d40c7ebc1), only
`XV_PAPER_ENTRY` paper lines since 03:11Z, no order lines.

**Window for approval:** `aec-cbb-gnzg-ucla-2026-12-05`, **2026-12-06T04:35:00Z → 2026-12-06T06:35:00Z** (starts 5 min after the scheduled
tip so no pre-game state is traded; ≤ 2 h). Variable change no later than 04:25Z:
`PMUS_EDGE_TAKER=1`, `PMUS_TWO_SIDED_ALLOW_TAKER=1`, `PMUS_RN1_PIN=aec-cbb-gnzg-ucla-2026-12-05`, `PMUS_EDGE_TAKER_MAX_TRADES=10`,
`PMUS_TWO_SIDED_SUBMISSION_LOCK=window:2026-12-06T04:35:00Z/2026-12-06T06:35:00Z`; everything else unchanged. If the tip is delayed,
or the preflight heartbeat gives R < 0.3891, the §2/§4 rules apply (smaller values or BLOCKED). Close at 06:45Z per §4 step 6.
