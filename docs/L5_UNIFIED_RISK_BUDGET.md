# L5 Unified Forward Risk Budget — design + code map

Status: IMPLEMENTED behind `L5_RISK_BUDGET_MODE` (default off; no production change until set). Branch `dev/l5-unified-risk-budget`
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

## 3. Replacement policy spec (owner correction applied: SUPERSEDE, not stack)

### 3.0 What is superseded, what remains
Once the owner signs a forward budget (record valid, not expired, not disarmed):

| Limit | Status |
|-------|--------|
| Cumulative $85 ceiling (gate 1) — all lanes | **SUPERSEDED**: no longer refuses; still computed and reported |
| `L5_BTC5M_CEILING_ALLOWANCE` (1a) | **RETIRED** (code deleted at Phase 2) |
| Equity-baseline $0.60 (4) | **SUPERSEDED**: reported only |
| Portfolio drawdown $25 / anchor 312.4102 (3) | **SUPERSEDED**: reported only |
| Daily halt $50 (2), BTC5m worst-case daily (10) | **FOLDED** into the shared budget's `daily_loss_limit_usd` |
| Per-campaign stops (5, 9, 12, 13), sports portfolio/crypto stops (6, 7) | **SUPERSEDED** for limit purposes: no per-campaign exceptions inside the budget; campaigns only label usage |
| Exposure caps (11, 15) | **FOLDED**: shared reservation becomes the budget's reservation table |
| Emergency halt / watchdog (16), operator halt latch (`L5_LIVE_HALT`, sports submission lock) | **REMAIN, independent**, checked first, no import of the budget module |
| Order-level sanity (pair-cost ceiling, price bands, maker-only, scope) | remain (not loss gates) |

Without a valid record, every lane falls back to the legacy gates exactly as today (fail-closed: B5 is
currently over $85 so it stays stopped).

### 3.1 Authoritative record and atomic compare-and-set (no new service)
ONE JSON document on the shared volume, the existing **`l5_shared_reservation` file** (`L5_SHARED_RESERVATION`,
flock, `src/l5_shared_reservation.py:180 reserve()`), extended with `budget` + `state` sections. It is the only
writer path. The BTC15m registry (`l5_order_registry_server.py:88`) publishes a read-only copy inside
`account_risk.risk_budget` for heartbeats and for any process not on the volume.

**CAS** (inside one `flock(LOCK_EX)` hold):
1. read file; verify `budget_id`, signature, `seq`;
2. recompute `room` (§3.3) from the file's own `state` + caller's fresh inputs;
3. if `w ≤ room` → append reservation `{key, lane, usd: w, at}`, `seq += 1`, write temp + `fsync` + `rename`,
   re-read and confirm `seq` → admitted; else refuse;
4. any failure → refused, nothing sent.
A caller passes `expect_seq` from its last read only for reporting; the lock hold makes the decision atomic.
Sports must mount the same volume; if it cannot, it calls a POST `/reserve` added to the existing registry
server, which performs exactly this transaction (no new service).

### 3.2 Record fields (owner-signed, HMAC with the existing campaign-auth secret)
```
budget_id, issued_utc, start_utc, expires_utc   # expires - start <= 14 d
total_loss_budget_usd, daily_loss_limit_usd
replenish_from_profit: false                    # explicit policy field, default off
lanes_enabled: [sports, btc5m, btc15m, commodity]
max_single_reservation_usd                      # anti-starvation, see 3.4
unresolved_bound_usd_per_share: 1.00
historical_snapshot_at_start: {...}             # frozen, report-only
```
System state: `consumed_usd`, `day {utc_day, losses_usd}`, `reservations{}`, `seq`, `disarmed`, `reason`,
`by_lane` / `by_campaign` usage (reporting only).

### 3.3 Capital at risk (not capital deployed) and formulas
Per market, using the shared payoff engine (`src/l5_portfolio_payoff.py:148 settlement_payoff`, and
`guaranteed_settlement_floor` in `src/pmus_spring_l5_session.py:1097`):
`floor_m` = minimum over outcomes of (settlement payout − cost − fees) for held inventory.
- `risk_m(held) = max(0, −floor_m)` — a fully paired, fee-adjusted position with floor ≥ 0 reserves **$0**;
  an unmatched leg reserves its full cost.
- Resting orders: `risk_m` is recomputed with each resting order assumed filled (worst combination);
  increment over held is reserved.
- Unresolved/uncertain rows: `qty × $1.00`.
- `pending = Σ_m risk_m` over ALL markets and lanes (+ in-flight reservations not yet visible in positions).
- `consumed`: Σ_m max(0, −pnl_m) of markets settled after `start_utc` (venue-basis); with
  `replenish_from_profit=true`, `max(0, −Σ pnl_m)`.
- `room = min(total − consumed, daily − day_losses) − pending`.
- Admit new order with incremental risk `w` iff `w ≤ min(room, max_single_reservation_usd)`.

### 3.4 Automatic allocation
No fixed lane quotas: first-come within the CAS, bounded by `max_single_reservation_usd` so one lane cannot
starve others. Reservations release on terminal order state or when the fill reduces `risk_m` (paired).

### 3.5 Fail-closed, durability, exhaustion, expiry
- Unreadable/unsigned/stale/expired/disarmed record or any unreadable input → refuse new risk; risk-reducing
  completions/exits still allowed (never under emergency halt).
- Restart: lane `reconcile`s its own reservations only (existing rule); `consumed` re-derived from venue
  settlements and may never go DOWN versus stored (lower → refuse + log).
- UTC rollover: only `day` resets; `consumed` never resets.
- **Exhaustion** (`total − consumed ≤ 0`, or room < smallest order): `disarmed=EXHAUSTED`; all lanes cancel
  resting orders, reconcile, stop opening. Same on **expiry** (`EXPIRED`). New budget = new signed record.
- Permanent reporting (every heartbeat + final): ledger lifetime −79.4351, venue-basis lifetime −90.5407,
  rewards **paid** only ($25.10), realized net since budget start, consumed, pending, room.

### 3.6 Migration (evidence-based gates; no fixed waits)
Implemented: `src/l5_risk_budget.py` (`L5_RISK_BUDGET_MODE` = `off` default | `shadow` | `enforce`).
- **Gate A, offline**: `tests/test_l5_risk_budget.py` green + `python -m scripts.l5_risk_budget_reconcile`
  exits 0 (historical components recompute; still NOT final until venue-verified).
- **Shadow** (`shadow`): every evaluation computes legacy and budget verdicts side by side
  (`risk_budget_shadow` on B5 account verdicts, `L5_RISK_BUDGET` line on each B15 heartbeat). Each is
  classified AGREE / EXPLAINED_SUPERSEDED (legacy refused only on a superseded gate) / STRICTER_BUDGET /
  UNEXPLAINED (incl. any budget fault: missing/stale record, unreadable file, stale lane sync).
  Legacy gates decide.
- **Switch** (`enforce`): enforcement latches (`risk_budget.switched` in the shared file) only once EVERY
  reporting lane has `L5_RISK_BUDGET_SWITCH_AFTER_N` (default 200) consecutive non-UNEXPLAINED
  evaluations with reconciliation passing (lane's account record readable). Any UNEXPLAINED or failed
  reconciliation resets that lane's count to 0. Until the latch, `enforce` behaves exactly as `shadow`.
- **After the switch**: superseded legacy refusals become report-only (`superseded_legacy_reason`); old gates
  keep computing and logging; all non-superseded refusals unchanged. `L5_BTC5M_CEILING_ALLOWANCE` is ignored
  (lifecycle reports `SUPERSEDED_BY_RISK_BUDGET`); its code is deleted in a later PR once enforcing is stable.
- **Rollback**: set `L5_RISK_BUDGET_MODE=shadow` (or `off`) on the service — legacy gates enforce at once.
  The latch is per budget; a new signed record (new `budget_id`) starts a new evidence count.

### 3.6a Implementation notes (deviations to confirm)
- Pending risk is bounded by `min(total−consumed, daily−day_loss, max_account_risk) − pending`. With the
  owner figures ($4 daily < $6 account), the **effective simultaneous risk cap is $4** — the worst case can
  never exceed the day's loss limit. $6 cannot bind while daily ≤ $4.
- Per-campaign: settled loss + open holds of that campaign ≤ $3; the BTC5m campaign loss halt and sports
  campaign stops remain enforced alongside.
- B15 holds are taken at the pair gate for the whole outlay of unplaced legs and shrunk each heartbeat
  to the settlement floor; B5 per order, shrunk each step. Holds only shrink outside the CAS.
- The 3 unresolved rows must be listed in the record with their quantities; the record will not arm while
  any quantity is unknown (only one row, `cpausp-gold-updown-15m-2026-12-03-0145z`, is identified here).

### 3.9 Sports patch (for release d40c7ebc1; do not edit the RC branch here)
Copy `src/l5_risk_budget.py`, `src/l5_shared_reservation.py`, `src/l5_risk_budget_sports_client.py`
into the sports image (+ Dockerfile COPY lines). Mount the shared volume and set `L5_SHARED_RESERVATION`.
Call sites (@d40): (1) wrap the `AR.evaluate` verdict (`pmus_sports_two_sided.py:8808`) with
`SC.account_gate(verdict, now=...)`; (2) in `final_gate` (:10936) before submit, `SC.reserve(key=coid,
worst_case_usd=<order outlay>, market=..., campaign=<pilot campaign id>, now=...)` and refuse on not ok;
(3) once per loop `SC.sync(settled=<pilot settled {market:{at,pnl,campaign}}>, risk_by_market=<RB.market_risk
per open market>, now=...)`. Without the volume the client refuses when enforcing (reports the registry copy).
Tests: `tests/test_l5_risk_budget.py::TestSportsClient`.

### 3.7 Tests
restart mid-reservation; UTC rollover with resting orders; 4-process concurrent CAS on the last dollar
(exactly one admitted); paired floor≥0 position reserves 0, unmatched leg full cost, resting worst-fill;
unresolved rows at $1/share; profit does not refill (default) / refills with flag; halt latched with room →
refused, and halt code has no budget import; exhaustion → disarm + cancel; expiry → disarm, persists across
restart; tampered/stale record refuses; sports/B5 parity on one fixture.

### 3.8 Touch points and size
| Lane | Touch point | Change |
|------|-------------|--------|
| shared | `src/l5_shared_reservation.py` | add `budget` section, `budget_reserve/release/consume/disarm` (~200 LOC) |
| shared | new `src/l5_risk_budget.py` | record verify + `risk_m` via payoff engine + room (~200 LOC) |
| B5/commodity | `l5_btc5m_runner.py:1344-1360` | if budget valid: skip cumulative/equity/allowance refusals, call budget (~40 LOC); `l5_btc5m_execution.py:3690-3712` use budget room instead of daily/campaign halt (~30) |
| B15 | `l5_pmus_live_runner.py:6420-6480` publish `risk_budget`; `l5_live_execution.py:872, 6821` bypass superseded gates when valid; reserve before submit (~80) |
| sports | `pmus_sports_two_sided.py` `account_risk`/`final_gate` (:8808, :10936 @d40) reserve via file/POST, skip superseded stops (~80) |
| registry | `l5_order_registry_server.py:70` include block (+ optional `/reserve`, ~40) |
| tests | ~400 LOC |
Total ≈ 650 LOC + 400 test LOC, 2–3 days.

## 4. Recommended dollar amounts (equity ≈ $293.46)

| Limit | Amount | Rationale |
|-------|--------|-----------|
| Total forward testing budget (all markets, 14 d) | **$10.00** | 3.4% of equity; ≈3× the largest recent campaign stop ($3) and ≈60× the smallest ($0.15); small enough that full loss leaves historical loss at ≈ −$100.54 venue-basis. |
| Shared daily loss (UTC) | **$4.00** | Budget survives ≥ 2.5 worst days; replaces the $50 daily halt, which exceeds the whole budget. |
| Max single reservation (any lane) | **$3.00** | Matches largest recent campaign stop; stops one lane taking all room. |
| Account pending at-risk (Σ risk_m) | **$6.00** | Covers unmatched legs + resting + unresolved; leaves room for realized loss within the day. |
| replenish_from_profit | **false** | Owner default. |
No per-campaign ceilings inside the budget (campaign ids are labels only).
