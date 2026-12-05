# Pre-registration: sports reward-adjusted refresh and whole-position quoting (5 Dec 2026)

Written and committed **before** any outcome on the extended tape was computed. Research only: no orders, no deploys, no Railway variable or service changes. Labels: modelled reward ≠ credited; markout ≠ P&L; hypothetical ≠ realized.

## 0. What has been seen already (so it cannot be "found" here)

- `reports/pmus_sports_reward_at_size_20261205.md`: tape 18:00–20:48Z. q=1 best everywhere; no family positive; two-sided q=1 negative (ATP −0.52, doubles −0.45 $/h).
- `reports/rn1_maker_followups_20261205.md`: favourites 0.80–0.98 FAIL overall; post-hoc table-tennis +8 to +9c and TT props +11c (8 fills) settled per fill.
- At pre-registration time I have pulled the new tape (logs only, 20:47–21:52Z) and checked its coverage (row counts, market counts). I have **not** run any simulation, markout or settlement join on it.

## 1. Data (fixed now)

| Input | Source |
|---|---|
| Touch tape | `PMUS_WS_STATUS` deploy logs of `pmus-ws-evidence-recorder` (service `71b6ea99`), extracted with `tape_extract_ws_status.py`. Old segment 18:00–20:48Z (evidence of the reward-at-size study) + new 20:47–21:49Z. Merged, deduplicated by (t, slug): 52,073 rows. |
| Trade prints | `PMUS_TRADE_ROWS` logs, same service. Old 1,914 log lines + new 701 (20:47–21:52Z). Deduplicated by (slug, trade_time, px, qty, dir) inside the scripts. |
| Settlements | Keyless `GET gateway.polymarket.us/v1/markets/{slug}/bbo`. **Primary = the last fetch made after this commit, at analysis time** (`settle_final`). Markets not `MARKET_STATE_EXPIRED` in it are excluded from every settled metric. |
| Reward share | The 148 public books (20:10–20:48Z) of the reward-at-size study, plus any keyless public-book rounds fetched after this commit for tape markets still open. Programme parameters from keyless `/v1/incentives`. |
| κ | **Unchanged** (see §2): central = basis B (22–30 Nov, zeros included) per tennis family, pooled-B ex-TT for TT families; optimistic = basis A upper CI, capped at the whole side's pool. |
| Fees | $0 on maker fills (no maker commission measured; BTC5m venue orders show `makerCommissionsBasisPoints` 0). Stated as an assumption. |

## 2. Reward credit check (data, not an outcome)

Read-only, source-identified: the `PMUS_TWO_SIDED` `REWARD_CHECK` line of `pmus-spring-l5-probe` at 2026-12-05T21:14:18Z (venue `/v1/incentives/earnings`): 220 rows, `credited_usd` 25.10 (PAID 127 rows), SKIPPED 93 rows / $5.05 (accrued, not credited); the latest PAID row is dated 2026-11-26; 116 rows on our markets, the same count as `rows_116.csv`. The `ACCOUNT_AUDIT` line (21:17:07Z) reports `5_rebates_credited_usd` "0". **Nothing has been credited since 26 Nov, and no new venue-computed row on our sports markets exists since 1 Dec**, so κ cannot be refitted; it is carried over unchanged.

## 3. Test R — reward-adjusted net $/h per family on the longer tape

- Code: `scripts/l5_sports_eval/reward_at_size.py`, run **unchanged** (runpy) on the merged tape, by `scripts/l5_sports_eval/reward_refresh.py`.
- Families: tennis ATP/WTA, ITF, UTR, doubles; TT moneyline; TT props: totals; TT props: set winners.
- Primary cell: one side, **q = 1, k = 0, BACK** queue. Secondary: the best (q, k, queue) per family (post-hoc selection; flagged as such).
- Metric: net $/resting-hour = κ × modelled reward − mo60 loss; 90% CI from the script's market-clustered bootstrap (joint with κ's bootstrap). Settled-value net (settled markets only) reported alongside.
- Halves: one global split at the median `t0` of all primary-cell placements; each half recomputed with the same functions.
- **PASS(family)**: central net > 0 **and** 90% CI lower bound > −$0.10/h, in the full tape and in both halves. Otherwise FAIL. A half with < 8 markets is BLOCKED.

## 4. Test TT — does the table-tennis pocket survive?

- Code: `scripts/l5_sports_eval/queue_position_tape.py`, run unchanged (runpy) on the merged tape with the final settlements; the same 1-share FRONT/BACK touch orders as the RN1 follow-ups.
- Cells (4 primary): {TT moneyline = `table tennis`, TT props} × {all prices, favourites 0.80–0.98 (own side)}, **BACK** queue primary, FRONT reported as the optimistic bound.
- Metric: settled value per fill (c/share), market-clustered 90% CI; mo60 per fill alongside.
- Halves: split at the median placement time of the cell.
- **SURVIVES** iff settled per fill > 0 with CI lower bound > 0 (full), point > 0 in both halves, mo60 per fill ≥ 0 (full), and ≥ 30 fills in ≥ 10 markets in each half (else BLOCKED). The reward-adjusted version adds κ × reward per resting hour and is reported, not used to pass.

## 5. Test W — whole-position, inventory-aware two-sided quoting (owner's thesis)

Simulator: `scripts/l5_sports_eval/inventory_policy_sim.py`. Per market, one continuous inventory trajectory on the merged tape. Same fill mechanics as `reward_at_size.sim`: 1-share maker BUYs; YES bid at the YES bid, NO bid at the YES ask; BACK queue = displayed touch size (k = 0) or the family's median public-book depth k ticks behind (k ≥ 1); each taker print at or through our price consumes the queue ahead, then fills us; the order is cancelled when the touch moves ≥ 2 ticks away or after 300 s. Decisions at each touch snapshot ≥ 30 s after the previous one **and immediately after every fill** (event-driven). An order the policy still wants is kept (queue place retained); one it no longer wants is cancelled.

Policies (decision inputs never use future prices or settlement):

| Policy | Rule |
|---|---|
| **BASE2** (comparator) | Both sides quoted at the touch, q = 1, always. Inventory carried. (The reward-at-size two-sided baseline, made continuous.) |
| BASE2-CAP | BASE2, but a side whose fill would push the unmatched cost above $1 is withheld (the lane's static cap). Reported only. |
| **INV-R** (primary) | Each side's quote is the decision of the existing engine `src/pmus_l5_payoff.best_bid` (prices = touch, touch−1, touch−2 ticks; decay 0.5; `config({})` defaults: risk 0.25, open_risk 0, keep 0.5, hedge_max_cost 0.02), with conservative fair = touch mid, edge = fair − price (no adverse haircut; verified reward = 0, as in the engine), max_qty 1. The engine is given the **residual** view (matched pairs are locked and set aside), so a net-flat market is judged as an opening. Plus the stop rule: no add to a side whose mid has fallen ≥ 2 ticks below that side's average held cost. Plus the $1 unmatched-cost cap. |
| INV-E (secondary) | Same, but the engine sees the full position (literal engine: after the first matched pair, further adds must out-earn risk × price). |

Accounting per market (labels kept separate): matched-pair $ = m × (1 − avg YES cost − avg NO cost); residual $ = residual shares × (settled value − average cost of the heavy side); reward $ = κ × modelled $/side-hour × resting side-hours (**modelled, κ-adjusted; not credited**); fees $0. Net = matched + residual + reward. Per market-hour of operation (time the market was on the tape between decisions, gaps > 60 s not counted; identical for every policy). Also a mo60 markout view (not P&L).

- Primary metric: settled net $/market-hour, settled markets only, 90% market-clustered bootstrap CI (1,000 draws).
- Halves: the run is repeated separately on each half of the tape (split at the median primary-cell `t0` of Test R), starting flat at the split; H1 inventory is valued at settlement.
- Units of analysis: each family of §3, and all eligible sports pooled.
- **PASS(family, INV-R)** requires all of:
  1. settled net $/h > 0 **and** CI lower bound > −$0.10/h, in H1 and in H2;
  2. residual settled loss per hour ≤ 0.5 × BASE2's (if BASE2's residual is a gain, criterion 2 is reported as moot and the family cannot pass on residual reduction);
  3. matched shares per hour ≥ 0.80 × BASE2's;
  4. ≥ 10 settled markets in each half (else BLOCKED).

## 6. What follows from the outcomes (fixed now)

- If any family passes Test W (or Test R): specify the smallest default-off implementation and a bounded shadow/probe proposal, document only.
- If none passes: state for each family which measured quantity — κ, adverse selection (c/share), or upset rate / settled loss per fill — would have to change, and by how much, to reach break-even, computed from the same runs.
- Esports: the recorder league addition (cs2, valorant, dota2, cod, lol) stays an owner-approval item; not changed here.
