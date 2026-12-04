# BTC5m campaign `btc5m-campaign-20261204-1800z` — close, reconciliation, loss audit (2026-12-04)

Deployed: BTC5m `1f46df986`, account service `d696a02b6`. 24 windows, 1800z–1955z, unchanged from authorization.
Labels: **realized** = venue cash, confirmed. Everything under "counterfactual" is arithmetic on recorded books — never a fill, never P&L.

## 1. Close and reconciliation

**Close sequence**
- 20:00:00 — the lane self-ended (`L5_BTC5M_CAMPAIGN_ENDED`, transport disarmed, `can_submit=false`).
- 20:02 — disarm variables plus `L5_SUBMIT_PAUSE=1` applied. Redeploy `81b61bd7` came up `L5_BTC5M_RESIDENT_DISARMED` (`can_submit=false`).
- The watchdog showed `open_orders=0` on every sweep from 20:01 onward.
- No extension, no rearm.

**Cash reconciliation**

| Item | USD |
|---|---|
| Cash before (17:59:25) | 293.7337 |
| Cash after (19:56:38 → 20:02:45, flat after the 1955z settlement at 20:00:45) | 293.6962 |
| Cash delta | **−0.0375** |
| Sum of 24 settled windows (23 from the campaign logs, plus 1955z at −0.0162) | **−0.0375** |
| Unexplained | **0.0000** |

**Fees and incentives**
- Fees: 0.0000. Every order's commission came from a terminal order read, including the 7 taker fills.
- Rewards and rebates: none credited and none assumed.

**Realized results**
- This campaign: **−$0.0375**.
- The 1505z campaign: **+$0.0312**, also cash-confirmed with $0 unexplained.
- Both campaigns together: **−$0.0063 over 48 windows**.

## 2. Both campaigns, all 24 windows

| Metric | 1505z | 1800z | Δ |
|---|---|---|---|
| Boundary latency, mean | 15.0 s | 4.9 s | −10.1 s |
| First working order, mean / max | 27.1 s / 224 s | 12.9 s / 42.6 s | −14 s / −181 s |
| Active quoting | 2402 s (33%) | 3489 s (49%) | +1087 s |
| Blocked | 627 s (5 windows) | 525 s (4 windows) | −102 s |
| Capital deployed / utilization | $3.98 / 0.83 | $4.72 / 0.98 | +$0.74 |
| Submitted / post-only rejects | 379 / 120 | 408 / 119 | |
| Fills, maker / taker | 175 / 19 | 212 / 7 | |
| Win-win windows | 11 | 6 | −5 |
| **Matched-pair profit** | **+0.2735** | **+0.2713** | −0.0022 |
| **Residual P&L** | **−0.2423** | **−0.2810** | −0.0387 |
| **Settled = realized** | **+0.0312** | **−0.0375** | −0.0687 |
| Losing windows / worst window | 10 / −0.0468 | 15 / −0.0328 | |
| Per-window mean / sd | +0.0013 / 0.026 | −0.0016 / 0.018 | |

**What changed**
- The latency fixes worked: about 3× faster boundary, 45% more quoting time, and 19% more capital deployed.

**What did not change**
- Matched-pair profit stayed at about $0.27 per 24 windows. More quoting time bought more inventory, not more matched profit.
- Residual losses grew by about the same amount.

**Statistical position over 48 windows**
- Mean −$0.00013 per window, 95% CI **[−0.0064, +0.0061]**.
- At this size, detecting a $0.005-per-window edge at 2σ needs about 79 windows; detecting $0.002 needs about 490.
- **No positive expectancy is demonstrated. Scaling capital is not justified by realized results.**

## 3. Cost-basis blocks — root cause and permanent fix

**Today's blocks.** Three of the four blocked windows had one cause: about 517 of the 525 blocked seconds. The full analysis is in `l5_acct_cost_basis_block_rootcause_20261204.md`.

| Blocked window | Unresolved row | Stale snapshot vs gross fills | Blocked | Restated by venue walk |
|---|---|---|---|---|
| 1810z | 1805z | UP 0.02 vs 0.12 | 162 s | 18:13:51, −0.0137 |
| 1820z | 1815z | DOWN 0.01 vs 0.27 | 177 s | 18:24:14, −0.0120 |
| 1955z | 1950z | UP 0.03 vs 0.46 | 178 s | 19:59:57, +0.0368 |

**Mechanism**
1. A mid-window venue snapshot adopts the market at the $1 bound with a net that later fills change.
2. The venue drops the expired 5-minute row before settlement.
3. The settlement-time attestation compares the final gross fills against that stale net and refuses: `NET_FILLS_NE_NET_POSITION` / `FRESH_POSITION_ABSENT_BUT_GROSS_UNMATCHED`.

**Why the previous correction failed.** It was invoked and refused, not bypassed. Its one position read happens after expiry, so it is structurally unable to resolve any unmatched window.

**The fix**
- Branch `claude/l5-acct-held-feed-settle-1796410324`, at `4911f8b57` plus the 1950z case in `6b9f6a096`.
- Such a market is booked from the same BTC5m feed form that production already uses for markets the snapshot missed.
- Every discovery-form check applies, and the stale snapshot must be one the feed's fills could have produced.
- No new venue reads.
- A refusal leaves today's bound and block in place; the gate itself is unchanged.
- The venue walk still confirms the booking or makes the row unresolved again.

**Tests**
- 26 held-feed tests, including an end-to-end replay of the 1805z sequence and the 1805z, 1815z and 1950z shapes.
- 220 related tests pass.
- The full-suite failure set equals the base commit (pre-existing).

## 4. Every losing window: could later additions have improved the whole position?

**Method** (`scripts/l5_btc5m_opportunity_audit.py`)
- At every STEP, inventory is rebuilt from our own fills.
- The book is the decision book with top-of-book depth.
- Two questions are asked:
  - **lock**: does one taker buy of the short side at its actual ask make the whole position's worst outcome ≥ 0?
  - **best improvement**: the largest rise in the worst outcome that one buy can produce.
- Constraints on that buy: inside 0.75 × depth, the $0.10 taker cap, the step's remaining room, and at most the gap. Fee coefficient 0.11 (the executor floor).
- Windows whose fill reconstruction does not reproduce the settled P&L are excluded from winner-dependent figures: 2 of 24 in 1505z, 4 of 24 in 1800z.

**1505z losing windows**

| Window | Settled | Final inventory | Earliest lock | Best one-buy improvement of the worst outcome |
|---|---|---|---|---|
| 1505z | −0.0098 | UP 0.38 / DN 0.32 | t=18 s, DN 0.77 × 0.07 | −0.009 → +0.008 |
| 1515z | −0.0021 | UP 0.05 / DN 0.31 | none | none |
| **1545z** | **−0.0448** | UP 0.07 / DN 0 | **none** | −0.045 → −0.010 (DN 0.48 × 0.07, t=38 s) |
| **1550z** | **−0.0459** | UP 0 / DN 0.09 | **none** | −0.046 → −0.007 (UP 0.54 × 0.09, t=28 s) |
| 1615z | −0.0104 | UP 0.13 / DN 0.07 | t=29 s, DN 0.62 × 0.07 | −0.020 → +0.004 |
| **1620z** | **−0.0468** | UP 0.09 / DN 0 | **none** | −0.047 → −0.011 (DN 0.58 × 0.09, t=20 s) |
| 1625z | −0.0136 | UP 0.17 / DN 0.23 | t=53 s, UP 0.49 × 0.01 | −0.014 → +0.012 |
| **1630z** | **−0.0252** | UP 0.07 / DN 0 | **none** | −0.025 → −0.006 (DN 0.70 × 0.07, t=42 s) |

**1800z losing windows (16, all small)**
- The worst three: 1915z −0.0328 (a single-leg OPEN, no lock ever existed), 1840z −0.0162 and 1955z −0.0162.
- 13 of the 16 had a whole-position lock at some step: 1805z, 1815z, 1825z, 1835z, 1850z, 1855z, 1910z, 1920z, 1925z, 1935z, 1940z, 1945z and 1955z.
- The three with none were 1800z, 1840z and 1915z.

**Findings**
1. **The large losses are single-leg OPENs that ran away.**
   - Pattern: 1545z, 1550z, 1620z, 1630z and 1915z — one 0.07–0.09 fill, then the other side moved 0.2–0.4 against us within about 30 s.
   - No lock ever existed in any of them.
   - A hedge at the then-current ask would have cut each loss by 60–85% in hindsight. But at the market price that hedge is EV-neutral before the spread and fee: it converts a fair gamble into a sure smaller loss, it does not add value.
2. **By order state at placement, the loss comes from orders placed while flat (OPEN).**

   | Campaign | Placed flat | Placed light | Placed equal | Placed heavy |
   |---|---|---|---|---|
   | 1505z | **−0.132** (2.68 sh) | +0.154 | −0.035 | −0.004 |
   | 1800z | **−0.387** (2.29 sh) | +0.285 | +0.004 | +0.012 |

   - Opening fills are adversely selected; the side that fills first is the side moving down.
   - No price band or timing subgroup of OPEN fills was consistently better across the two campaigns.

**Ex-ante rules, tested on both campaigns' recorded books**

| Rule (counterfactual) | 1505z | 1800z (20 windows) | Verdict |
|---|---|---|---|
| Take the first whole-position lock (worst ≥ +$0.01/contract), then continue | **+0.087** (16 locks) | **−0.021** (15 locks) | Inconsistent |
| Lock, then stop trading the window | −0.015 | +0.046 | Inconsistent |
| Same lock with 1 tick of slippage | +0.080 | −0.027 | Inconsistent |
| Light side quoted at the market bid (not under the 0.96 cap) | **−0.056** | +0.027 | Inconsistent |
| Cancel stale orders when a side turns heavy | 0.000 | 0.000 | No effect (fills land in the flip step) |

**Answer to item 4.** Inside individual losing windows, yes in hindsight: actual prices and depth allowed whole-position improvements, typically −0.045 → −0.010. But no rule using only information available at the time improved both campaigns. Every candidate's realized effect changed sign between campaigns, and their magnitudes (±$0.02–0.09 per 24 windows) are inside the ±$0.15 per-campaign noise band.

## 5. Why accumulation stopped, and whether attractive opportunities remained

Three mechanisms froze inventory.

1. **Heavy side: `HEAVY_SIDE_BELOW_COST`**, the dominant step reason, by design.
   - Settled edge of fills that added to the heavy side was −0.179 over the whole 1505z campaign and −0.222 in the first half of 1800z, but +0.118 over the whole of 1800z (+0.34 in its second half).
   - That is not evidence for relaxing it.
2. **Light-side maker quote priced out by the pair ceiling** (0.96 − heavy average cost).
   - When imbalanced, the light quote sat below the market **84% (1505z) and 87% (1800z) of the time**, with a median 0.27 / 0.23 below the touch.
   - The light ask was within the 0.96 cap only 424 s / 435 s, and within the 0.90 taker cap only 324 s / 256 s.
   - Quoting at the market instead fills only when the light side falls (adverse), and was inconsistent in the counterfactual (−0.056 / +0.027).
3. **Taker completion judged on the marginal pair, not the whole position.**
   - Whole-position locks existed in 16 and 15 windows, but their marginal pair (dearest heavy lot + light ask + fee) was **0.60–1.08, mostly 0.92–1.08**.
   - Those are above the authorized 0.90 taker and 0.96 completed-pair caps, so the executor's `completion_taker_fault` refused them by construction.
   - These locks are risk reductions, funded by already-locked matched profit. Their EV at the market is neutral to slightly negative (half the spread), and their realized effect was +0.087 / −0.021.

**Answer to item 5.** Accumulation stopped because both sides were capped by sunk-cost anchors: heavy average cost and the pair ceiling. The evidence does **not** show economically attractive (positive-EV) opportunities left on the table.
- The available additions were either fills at worse than fair (taker) or fills that arrive only on adverse moves (maker at the touch).
- The one structurally different tool, the whole-position lock, removes variance but has no demonstrated edge.

## 6. Corrections implemented

| Correction | Evidence | Status |
|---|---|---|
| Book held-at-bound BTC5m markets from the BTC5m feed at settlement | 3 blocks today (517 s), 8 in 1505z (627 s), identical mechanism, deterministic | **Implemented** on `claude/l5-acct-held-feed-settle-1796410324` (`6b9f6a096`); 26 new tests; full suite: no new failures |
| Light-side pricing at the market | Inconsistent, −0.056 / +0.027 | Not implemented |
| Whole-position taker lock | Inconsistent, +0.087 / −0.021; changes authorized caps | Not implemented; option below |
| Relax the heavy-side stop | Inconsistent | Not implemented |
| Stale-order cancel on inventory flip | No effect | Not implemented |

**The controller is unchanged.** No controller change met the bar of improving both campaigns using information available at the time.

## 7. What this means for profitability and the next campaign

- The strategy as it stands is **break-even at zero fees**: matched pairs earn about $0.27 per 24 windows and residuals give it back.
- Faster quoting raised volume, not edge.
- The residual is created at the OPEN by adverse selection. No completion, lock or light-side rule fixes it consistently, because the loss is already in the price at the moment of the opening fill.

**Recommendation**
- Do not scale capital.
- The next bounded campaign is justified only as a **reliability and evidence campaign**: the same controller and limits, plus the account-service fix to remove the reconciliation blocks.
- Run it with a stated stop rule (§7.1). Running it does not make it a profitability step.

### 7.1 Next bounded campaign: authorization package (NOT deployed, NOT armed)

| Item | Value |
|---|---|
| BTC5m | `1f46df986` (unchanged) |
| Account service | `claude/l5-acct-held-feed-settle-1796410324` @ `6b9f6a096` (base `d696a02b6` plus the held-at-bound feed settlement); requires its own deploy authorization |
| Switch | `L5_BTC5M_SETTLE_FROM_FEED=1` (already on in production) |
| Limits | Unchanged: $0.55 aggregate; $0.60 campaign/daily loss; $0.20 per window; $0.30 per side; $0.10 unmatched; $0.02 trajectory; completion-only taker ≤ $0.10; 0.01 margin; one-tick slippage; 0.96 completed-pair and 0.90 taker caps |
| Windows | 24 (2 h), the same close procedure, no extension or rearm |

**Acceptance — reliability**
- Zero `UNRESOLVED_COST_BASIS` blocks.
- Every held-at-bound market booked from the feed at settlement, and later confirmed by the venue walk.

**Acceptance — economics**
- Realized cash delta equals the settled sum, $0 unexplained.
- Matched and residual reported per window.
- Lock-availability audit rerun.

**Stop rule**
- If three such campaigns (72 windows of evidence in total) do not put the 95% CI lower bound of the per-window mean above zero, stop BTC5m live work at this size.
- Return to research on the OPEN decision (when and whether to open), which is where the loss originates.

**Option needing a separate explicit decision**
- A whole-position lock taker. When the executor's own ledger shows both outcomes ≥ +$0.01 per contract after the buy, it would admit a taker buy of the short side within the $0.10 cap and depth haircut, replacing the marginal 0.90 taker-pair cap for that one reason only.
- It reduces variance (13 of 16 losing 1800z windows had a lock).
- It has no demonstrated edge, and it changes an authorized cap.
- Not built.

## Provenance

- Logs: `l5-btc5m-live` `L5_BTC5M_*` lines 17:59–20:02 and `l5-pmus-live` `L5_LIVE_CASH`, `L5_OTHER_STRATEGY_COST` and `L5_VENUE_COST_ATTESTATION`.
- Metrics: `scripts/l5_btc5m_campaign_metrics.py`.
- Audit: `scripts/l5_btc5m_opportunity_audit.py`.
- Counterfactuals: `scripts/l5_btc5m_close_audit/` (`byorder`, `markout`, `lockgo`, `lightq`, `pricedout`, `openx`), each taking `LOGS DATE HHMM HHMM`.
