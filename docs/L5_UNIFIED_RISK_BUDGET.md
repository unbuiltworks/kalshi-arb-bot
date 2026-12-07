# L5 Unified Forward Risk Budget — design + code map

Status: DESIGN ONLY. No code, config, deploy or order changes. Branch `dev/l5-unified-risk-budget`
from `release/l5-btc5m-commodity-rc` @ 71911a8ff. Sports references are to the deployed release
`d40c7ebc1` (`git show d40c7ebc1:<path>`); line numbers there are marked `@d40c`.

Goal: replace repeated, hour-scale lifetime-ceiling exceptions (`L5_BTC5M_CEILING_ALLOWANCE`) with ONE
owner-authorized, finite, forward-looking aggregate loss budget, enforced identically by sports,
BTC5m, BTC15m/account lane and commodities.

---

## 1. Inventory of existing loss gates

Lanes: **SP** = sports (`src/pmus_sports_two_sided.py` @d40c), **B5** = BTC5m + commodities
(`src/l5_btc5m_runner.py` + `src/l5_btc5m_execution.py`), **B15** = BTC15m / account lane
(`l5-pmus-live` service, entry `src/l5_pmus_live_runner.py:main()` line 12552; `L5_LIVE_HB` emitted at
`src/l5_pmus_live_runner.py:6678`; account-risk record built at ~6420-6450 and served by
`src/l5_order_registry_server.py:70 _risk_block / :88 registry` under `account_risk`).

| # | Gate | Location | Reads | Limit (code / prod) | Current value | SP | B5 | B15 |
|---|------|----------|-------|---------------------|---------------|----|----|-----|
| 1 | Cumulative (lifetime) loss ceiling | defined `l5_pmus_live_runner.py:12307` (`L5_MAX_CUMULATIVE_LOSS_USD`, default 20); published `:6424-6447` as `cumulative_loss_ceiling_usd`; enforced B15 via `validation_gates.max_cumulative_loss_usd` (`l5_live_execution.py:6821`); B5 `l5_btc5m_runner.py:1350-1354`; SP `l5_account_risk.py:279` @d40 (`evaluate`) | B15 store `realized_today()` (all-time) | prod $85 | B15 −79.4351; B5 view −90.5407 (over) | **yes, but on the unadjusted −79.44** (see note) | yes, on −90.54 | yes |
| 1a | `L5_BTC5M_CEILING_ALLOWANCE` exception | `l5_btc5m_runner.py:1174-1240` (`ceiling_allowance`), used `:1350-1360` | env JSON {campaign_id, anchor_lifetime_usd, allowance_usd, issued/expires} must match `L5_BTC5M_CAMPAIGN_LOSS_HALT.campaign_id` | allowance ≤ $0.60, life ≤ 3 h, anchor ≤ 0 | per-campaign | no | **only B5** | no |
| 2 | Account daily halt (UTC day) | `l5_pmus_live_runner.py:123 daily_realized_loss_halt()` (env `L5_DAILY_REALIZED_LOSS_HALT_USD`, clamp [5,50], default 5); checked `l5_live_execution.py:872`; published `daily_halt_usd` `:6441/6471`; B5 `l5_btc5m_runner.py:1344`; SP `l5_account_risk.py:277` @d40 | `store.realized_current_utc_day()` | prod $50 | per log | yes | yes | yes |
| 3 | Portfolio drawdown (venue equity) | publisher block `portfolio_drawdown` (producer `src/l5_equity_feed.py`, NOT on this RC — present on `origin/claude/l5-acct-*` branches); readers `l5_account_risk.py:87-168 drawdown()` @d40, `l5_btc5m_runner.py:679, 1371-1388` | venue balance + positions vs anchor | max_drawdown $25, anchor 312.4102 | 312.4102 → 293.4641 = 18.9461 used, $6.05 room | yes (`account_limit_status` @d40 :8874) | yes (required) | publisher |
| 4 | Equity baseline drawdown | block `equity_baseline` (same producer); baseline `baseline-20261203T1638Z` | venue equity vs 293.675 | max_drawdown $0.60 | 293.675 → 293.4641 = 0.2109 used, $0.3891 room | **no** (only `portfolio_drawdown` read @d40) | yes (required) | publisher |
| 5 | Sports campaign stop | `PMUS_RN1_PILOT_LOSS_USD` (`pmus_sports_two_sided.py:142`), `pilot_block` / `campaign_loss_stop_with_resting` :10936-10958 @d40 | sports pilot P&L + resting worst case | $3 (recent stops $0.15–$3) | per campaign | yes | – | – |
| 6 | Sports portfolio (combined) stop | `PMUS_PORTFOLIO_LOSS_STOP_USD` :244-256, `portfolio_worst` :10960 @d40 | sports+crypto lane worst | env, unset=off | – | yes | – | – |
| 7 | Sports crypto-lane stop | `CR.LOSS_STOP_USD` :9497-9516 @d40 | crypto lane est/venue | env | – | yes | – | – |
| 8 | Sports campaign auth caps | runtime campaign file, `campaign_ceilings()` :1141 @d40 | signed file | ≤ deployed ceilings | – | yes | – | – |
| 9 | BTC5m campaign loss halt | `l5_btc5m_execution.py:900-960` (`L5_BTC5M_CAMPAIGN_LOSS_HALT`, `CAMPAIGN_LOSS_MAX_USD` $5, life ≤ 36 h); enforced `:3705`, runner `:1832` | settled_history + venue_results | ≤ $5 per doc | per campaign | – | yes | – |
| 10 | Persistent-envelope worst-case daily room | `l5_btc5m_execution.py:3690-3702` (`WORST_CASE_DAILY_LOSS_EXHAUSTED`) | `day_settled_pnl` vs scope `max_daily_loss_usd` | `l5_campaign_approval.py:56` $5; `SERIES_MAX_DAILY_LOSS_USD` BTC5m $11 (:160) | – | – | yes | – |
| 11 | Shared reservation (exposure) | `l5_shared_reservation.py:56 MAX_AGGREGATE_USD` $10, `reserve()` :180 (flock file `L5_SHARED_RESERVATION`) | worst-case notional of live orders all 5m lanes | $10 | – | no | yes | no |
| 12 | Campaign worst-case budget | `l5_campaign_budget.py` (one file under `L5_LIVE_ROOT`, `open_or_resume` :303) | realized + unsettled cash + resting | per campaign | – | – | – | yes |
| 13 | Defensive completion budget | `l5_defensive_completion.py:85` $2; charged `l5_live_execution.py:7985-7993`, exhausted `:10210` | `store.defensive_charge` | $2 / campaign | – | – | – | yes |
| 14 | Live-safety ceilings | `l5_live_safety.py:44 CEIL_DAILY_LOSS_USD` $5 | config validation | $5 | – | – | – | yes |
| 15 | Crypto/lane exposure caps | `l5_account_risk.py:325-344 account_cap/lane_cap` (`L5_ACCOUNT_MAX_EXPOSURE_USD`) @d40 | own exposure | env | – | yes | yes | – |
| 16 | Emergency halt / watchdog | `l5_watchdog.py`, `l5_halt_gate.py`, `l5_halt_server.py`, `l5_emergency_halt_marker.py`; read as `shared_halt` | halt record | latch | – | yes | yes | yes |
| – | Legacy single-lane stops (not live L5) | `pmus_q1_executor.py:83` −$1, `pmus_micro_executor.py:556`, `pmus_l5_ramp_ladder.py:35`, `l5_daily_stop_forensics.py:205` | – | – | – | – | – | – |

**Correction to the premise ("sports does NOT read the cumulative ceiling or equity baseline").**
At `d40c7ebc1`, sports calls `AR.evaluate` (`pmus_sports_two_sided.py:8808` @d40) which DOES refuse on
`-lifetime_realized_usd >= cumulative_loss_ceiling_usd` (`l5_account_risk.py:279` @d40) — but only on the
publisher's figure (−79.4351) plus sports' own unbooked losses. It does NOT add BTC5m lifetime basis
(−3.04) or venue-basis (−8.0656), so sports sees $5.56 of room while BTC5m sees −$5.54 (over). Sports does
NOT read `equity_baseline` at all. Both readers only enforce when `ACCOUNT_RISK_ON`/`L5_ACCOUNT_RISK_URL`
are set on the sports service (verify in prod variables; not checked here — offline). Net: the lanes
disagree on the lifetime figure by $11.11, which is exactly why per-hour exceptions keep being needed.

## 2. Figures to reconcile

| Figure | Value | Source / meaning |
|--------|-------|------------------|
| Account all_time_realized | **−79.4351** | B15 ledger `store.realized_today()` (all-time), published `lifetime_realized_usd`. Excludes 3 owner-accepted unresolved rows (incl. `cpausp-gold-updown-15m-2026-12-03-0145z`). |
| btc5m_added | −3.04 | `_own_not_in_lifetime` (`l5_btc5m_runner.py:1042-1072`): BTC5m settled losses the account ledger has not booked. |
| venue_basis_added | −8.0656 | `venue_basis.summary.downward_adjustment_usd` (`:1300-1320`): fills worse on venue than booked (snapshot-built ledger missed trades, 2026-11-16). Downward only. |
| BTC5m lifetime basis | **−90.5407** = −79.4351 −3.04 −8.0656 | What B5 compares to $85 → over by 5.5407, hence the allowance exception. |
| Equity baseline | 293.675 → 293.4641, dd 0.2109 | venue equity since `baseline-20261203T1638Z`; limit 0.60. |
| Portfolio anchor | 312.4102 → 293.4641, dd 18.9461 | venue equity since anchor; limit 25. |
| Rewards paid | $25.10 (before baseline) | venue liquidity rewards; cash inflow, not trading P&L. |

**Which is the right historical figure.** For *reporting* keep all three, unchanged and labelled:
(a) ledger −79.4351 (books), (b) venue-true lifetime −90.5407 (books corrected to venue fills — the
most conservative trading loss, and the one I recommend as THE historical trading loss), (c) venue
equity change. Sanity: 312.4102 − 293.4641 = 18.9461 equity drop since the anchor; rewards ($25.10)
were received before the baseline and are NOT netted against trading loss (they would otherwise mask
~$25 of loss: −90.54 + 25.10 ≈ −65.44 economic). Never reset any of these; the new budget does not
modify them — it measures only from its own start.
Open reconciliation item: the 3 unresolved rows are excluded from (a) and (b); in the new budget they
count at $1/share worst case until resolved (§3.4).

## 3. Replacement policy spec

### 3.1 Authoritative record (no new service)
ONE JSON record `l5/risk_budget.json`, held by the **B15 order-registry store** (same store as
`REGISTRY_KEY = "l5/live_orders.json"`, `l5_order_registry_server.py:45`) and **served inside the existing
`account_risk` block** as `account_risk.risk_budget`. Writes (reservations/consumption) use the existing
**`l5_shared_reservation` flock file** on the shared volume, extended with a `budget` section, so the
read-decide-write is one lock hold for every lane on the volume. Sports (separate service) reserves through
the same file if it shares the volume; otherwise via a POST on the registry server (existing process) that
performs the same locked transaction. Rationale: the registry is already the single published account-risk
source all lanes read; the reservation file is already the only cross-lane atomic primitive.

### 3.2 Fields (owner-signed; HMAC with the existing campaign-auth secret)
```
budget_id, issued_utc, start_utc, expires_utc            # finite: expires - start <= 14 d
owner_signature
total_loss_budget_usd                                    # forward, from start_utc
daily_loss_limit_usd                                     # shared, UTC day, all lanes
replenish_from_profit: false                             # explicit; default false
lane_exposure_cap_usd: {sports, btc5m, btc15m, commodity}
account_exposure_cap_usd
campaigns: [{campaign_id, lane, max_loss_usd, start_utc, expires_utc}]
unresolved_bound_usd_per_share: 1.00
historical_snapshot: {ledger_lifetime, venue_basis_lifetime, equity, portfolio_anchor_equity,
                      equity_baseline_equity}               # frozen at start, report-only
```
State (written by the system, never by the owner): `consumed_usd`, `consumed_by_lane`,
`consumed_by_campaign`, `day: {utc_day, realized_usd}`, `reservations: {key: {lane, campaign, usd, at}}`,
`seq`, `last_reconciled_utc`, `disarmed: bool`, `disarm_reason`.

### 3.3 Formulas
- `pnl_m` = venue-confirmed (fill-level, venue-basis) realized P&L of each market settled at/after
  `start_utc`, all lanes.
- `consumed = Σ_m max(0, −pnl_m)` when `replenish_from_profit=false` (default): profits never offset losses.
  With `replenish_from_profit=true`: `consumed = max(0, −Σ_m pnl_m)`.
- `pending_worst` = Σ resting buys (qty×price) + Σ unpaired inventory cost (paired legs count at
  `qty×(pair_cost−1)` if pair_cost>1, else 0, only once both legs filled) + Σ uncertain/unresolved rows
  at `qty × $1.00` + Σ active reservations. Summed over ALL markets and lanes.
- `budget_room = total − consumed − pending_worst`
- `day_room = daily_limit − day_losses(utc_day) − pending_worst`
- `campaign_room = campaign.max_loss − campaign_consumed − campaign_pending`
- `lane_room = lane_exposure_cap − lane_pending`
- A new order of worst case `w` is admitted iff `w ≤ min(budget_room, day_room, campaign_room, lane_room,
  account_cap − pending_worst)` AND every outer guard (§3.6) admits; the reservation of `w` is written in the
  same lock hold.

### 3.4 Precedence / fail-closed
1. Emergency halt / watchdog (unchanged, evaluated first, independent of this record).
2. Record missing, unsigned, unreadable, stale (> 30 s publish age), wrong `budget_id`, `disarmed`, before
   start, at/after expiry → REFUSE new risk.
3. Any input unreadable (positions, resting orders, venue basis, day figure) → REFUSE; unresolved rows count
   at $1/share — never 0.
4. Lock not acquired / write not confirmed → REFUSE.
5. Unified budget checks (§3.3).
6. Outer guards (legacy gates) during migration.
Completions/exits that strictly reduce `pending_worst` remain allowed under 2–5 (as today), never under 1.
Reservations release only on terminal order state; leaks block (existing `l5_shared_reservation` rule).

### 3.5 Durability
- Restart: lane calls `reconcile(lane, live_orders)` (existing pattern) — releases only its own; budget state
  re-derived from venue fills since `start_utc`; derived `consumed` must be ≥ stored (monotone; if lower →
  REFUSE + alert, never lower the stored figure).
- UTC rollover: `day` resets only `day.realized_usd`; `consumed` never resets. Day boundary from venue
  settlement time, not process clock.
- Expiry: at `expires_utc` → `disarmed=true`, each lane cancels its resting orders, reconciles, publishes
  final consumption; record kept read-only for reporting. New budget requires a new signed document.

### 3.6 Migration
- Phase 0 (observe): publish `risk_budget` verdict in `L5_LIVE_HB` / sports heartbeat / B5 report; enforce
  nothing new. Compare with legacy gates ≥ 3 days.
- Phase 1 (enforce, outer guards kept): unified budget enforced by all 4 lanes; gates 2,3,4,5,9,10,11,12,13
  stay as outer guards (they can only add refusals). Gate 1 (cumulative $85) stays, but its exception is
  replaced: the unified record, when valid, plays the allowance role for ALL lanes identically (B5 and SP both
  use the venue-basis lifetime, removing the $11.11 disagreement).
- Phase 2 (after ≥ 1 full budget lived without discrepancy): delete `ceiling_allowance` /
  `L5_BTC5M_CEILING_ALLOWANCE` (`l5_btc5m_runner.py:1174-1240`, `:1350-1360`). Keep all other gates; the
  cumulative ceiling remains a reported number and absolute hard stop raised once by the owner to
  `historical(−90.5407) + total_loss_budget`.

### 3.7 Tests required
- restart mid-reservation (record + reservations survive; derived consumed ≥ stored)
- UTC rollover with resting orders across midnight (day resets, total does not)
- two/four lanes reserving the last room concurrently (multiprocess flock: exactly one admitted)
- unresolved rows count at $1/share; resolution releases correctly; unreadable → refuse
- profit after loss does not refill (default); refills only with `replenish_from_profit=true`
- emergency halt latched while budget has room → refused; budget exhausted while halt clear → refused;
  halt path has no import of the budget module
- expiry → disarm, cancel own orders, reconcile, no new reservations; restart after expiry stays disarmed
- tampered/unsigned/wrong-id record refuses; stale publish refuses
- parity test: sports and B5 compute identical room from the same fixture document

## 4. Recommended limits (equity ≈ $293.46)

| Limit | Value | Rationale |
|-------|-------|-----------|
| Total forward budget | **$15** (≤ 14 days) | ~5% of equity; ~5× the largest recent campaign stop ($3); still inside remaining portfolio-drawdown room ($6.05) only if the anchor is re-set — so owner must either raise/re-anchor the $25 portfolio guard or cap the budget at $6. Without that decision: **$6**. |
| Daily (shared, UTC) | **$5** | Matches code-default daily halt and `MAX_DAILY_LOSS_USD`; the configured $50 is > 3× the total budget and therefore not a meaningful bound. Budget lasts ≥ 3 bad days. |
| Per campaign | **$3** sports, **$2** BTC5m/commodity, **$2** BTC15m | Equal to the largest recent stop; ≤ 1/5 of total. |
| Per-lane pending exposure | **$10** each, account **$20** | Same as `MAX_AGGREGATE_USD`; worst-case unresolved at $1/share fits within. |
| Equity baseline outer guard | keep $0.60 until Phase 1 proven, then re-baseline at budget start with max_drawdown = total budget | Avoids the current situation where $0.39 room blocks any real campaign. |

Owner decisions needed: (1) total budget $6 vs $15 (+ re-anchor portfolio guard); (2) confirm venue-basis
−90.5407 as the reported historical trading loss; (3) disposition of the 3 unresolved rows; (4) daily limit
lowered from $50 to $5.
