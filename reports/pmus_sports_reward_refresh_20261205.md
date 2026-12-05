# Sports reward-adjusted refresh and whole-position quoting (5 Dec 2026)

**Status, in the order the operating model requires:**
- **L5 fidelity:** not applicable. This is venue-economics research for the sports transfer.
- **Execution:** none. Research only: no orders, deploys or Railway changes. Railway logs were read read-only; public data came from keyless GETs.
- **Accounting:** every $ figure is HYPOTHETICAL.
- **Labels:** modelled reward × κ is **not** credited reward. Markouts are **not** P&L. Settled values are public settlement prices applied to simulated 1-share fills.

Pre-registration: `reports/pmus_sports_reward_refresh_preregistration_20261205.md`, commit `a7282b545`, written before any outcome on the extended tape. Evidence and reproduction: `reports/evidence/sports_reward_refresh_20261205/README.md`.

## Verdict

**Nothing passes.** No family is reward-adjusted positive on the longer tape. The inventory-aware two-sided policy fails its pre-registered rule in every family where it can be tested.

1. **No liquidity reward and no rebate has been credited since 26 Nov.** The venue's earnings feed, read at 21:14Z, shows:
   - $25.10 credited lifetime, with the last PAID row dated 26 Nov;
   - 93 rows / $5.05 SKIPPED (computed, not paid);
   - no new row on our markets since 1 Dec;
   - the account audit shows $0 in rebates credited.

   κ therefore cannot be refitted from payments. It is carried over (central basis B).
2. **Test R, one-side q=1 per family:** every family is negative in the full tape and in both halves. ATP/WTA and doubles are BLOCKED by market count, but all their estimates are also negative. The numbers barely moved from the 18:00–20:48Z study.
3. **Test TT, the table-tennis pocket:** **BLOCKED by sample, and it would fail anyway.**
   - TT-moneyline favourites 0.80–0.98 still settle positive: +9.2c/fill [+4.0, +13.2] BACK, positive in both halves.
   - That rests on 40 fills in 17 markets, and on **1 upset in 26 favourite market-sides**. The break-even upset rate at the mean price is 15.7%, and the 95% upper bound on the observed rate is 17%.
   - Its **mo60 is −7.2c/fill**, which fails the pre-registered mo60 ≥ 0 condition.
   - TT props favourites: 11 fills.
   - All-price TT moneyline (−5.7c) and TT props (−10.4c) fail outright.
4. **Test W, whole-position two-sided quoting:**

   | | BASE2 | INV-R (payoff engine) |
   |---|---|---|
   | Residual loss, $/h | 1.72 | 0.40 (−77%) |
   | Net per fill, c | −6.3 | −4.5 |
   | Matched volume, sh/h | 10.4 | 2.8 (27% of BASE2) |
   | Net, $/settled market-hour | −1.88 | −0.35 [−0.51, −0.21] |
   | H1 / H2 | | −0.44 / −0.42 |

   - INV-R fails criterion 1 (net) and criterion 3 (matched ≥ 80%) in every testable group.
   - The literal engine INV-E is the least negative policy (−0.26 [−0.42, −0.12]) because it trades least.
   - The modelled reward is **$0.009/h**.
5. **What would have to change** (§5):
   - **κ** would need to be about 3× higher (doubles: 2.05, above its own κ upper bounds of 1.35 (B) and 1.13 (A)) up to 40× or more (UTR, TT totals, pooled). Every other family needs over 50×.
   - Or **adverse selection** would need to fall from 2–7 c/share to below the reward per fill: about −66% in doubles, −95% or more elsewhere.
   - Or the **residual leg** of a whole position would need to lose ≤ 2.3c per share instead of about 18c.
6. **Esports** is still the only family whose answer more data could plausibly flip without a κ we have never observed. It has no tape at all. The recorder change stays an owner-approval item and was not touched. Doubles is the only taped family still open, because of thin market count. Its reward break-even κ (2.05) is above both of its own κ upper bounds (1.35 and 1.13).

## 1. Data refresh and the reward credit check

| Item | Value |
|---|---|
| Recorder tape | `pmus-ws-evidence-recorder` deploy logs, the same access path as the reward-at-size study.<br>• Touch rows: 18:00–21:49Z, 52,073 rows. The old segment ran to 20:48Z (40,171 rows); 12,301 rows are new.<br>• Trade-print log lines: 1,914 old + 701 new.<br>• 367 non-BTC markets, 303 eligible markets simulated in Test W.<br>• Placement rows in `reward_at_size.py`: 483,827 (was 371,636). |
| Settlements | Keyless `/bbo` at 21:49–22:01Z: **349 EXPIRED**, 17 OPEN, 1 CLOSED. On the old tape, 7 of 35 favourite markets were still open at the first fetch. |
| Books | 26 open tape markets × 3 rounds of public books at about 21:58Z, plus the 148 books of 20:10–20:48Z. |
| Credits | `pmus-spring-l5-probe` `REWARD_CHECK` (21:14:18Z, venue `/v1/incentives/earnings`):<br>• 220 rows; `credited_usd` 25.10 (127 PAID);<br>• 93 SKIPPED / $5.05;<br>• last PAID row `aec-atpdb-alvvalflores-alvesperez-2026-11-26` ($0.30, 26 Nov); last row of any status is 1 Dec;<br>• 116 rows on our markets, unchanged from `rows_116.csv`.<br>`ACCOUNT_AUDIT` (21:17Z): `5_rebates_credited_usd` "0"; fees charged $4.36.<br>The BTC5m lane shows `makerCommissionsBasisPoints` 0 and `rebates_credited_usd` null. |
| κ | **Not refitted from new payments, because there are none.** κ basis B is re-evaluated only because the model denominator uses the larger book sample:<br>• ATP/WTA 0.004;<br>• UTR 0.135;<br>• doubles 0.69 [0.32, 1.35] (was 0.78);<br>• pooled 0.37 (ITF, TT props);<br>• pooled ex-TT 0.28 (TT moneyline). |

## 2. Test R: reward-adjusted net $/h per family

One-side quote, q=1, k=0, BACK queue. Net = κ × modelled reward − mo60 loss, per resting hour. CIs are 90%. Halves split at 19:44:22Z. The settled column uses settled markets only (clusters are markets, or 10-minute blocks when a family has fewer than 8 markets).

| Family | Calibrated reward $/h | Full net $/h [90% CI] (markets) | H1 | H2 | Settled-value net $/h | Verdict |
|---|---|---|---|---|---|---|
| Tennis ATP/WTA | 0.0003 | −0.210 [−0.324, −0.133] (5) | −0.306 | −0.134 | −0.411 [−2.78, +1.85] | BLOCKED (< 8 markets; all negative) |
| Tennis ITF | 0.0097 | −0.654 [−0.777, −0.458] (10) | −0.515 | −0.831 | −2.038 [−2.50, −0.99] | FAIL |
| Tennis UTR | 0.0093 | −0.397 [−0.585, −0.266] (18) | −0.347 | −0.435 | −0.723 [−1.37, −0.33] | FAIL |
| Tennis doubles | 0.171 | −0.336 [−0.672, −0.034] (2) | +0.044 (1) | −0.550 (1) | +0.739 [−0.32, +1.94] | BLOCKED |
| TT moneyline | 0.0001 | −1.774 [−2.112, −1.463] (44) | −1.551 | −2.020 | −1.850 [−2.50, −1.09] | FAIL |
| TT props: totals | 0.039 | −0.586 [−0.737, −0.443] (94) | −0.572 | −0.602 | −0.401 [−0.99, +0.23] | FAIL |
| TT props: set winners | 0.0002 | −0.160 [−0.275, −0.055] (122) | −0.066 | −0.291 | −0.309 [−0.63, +0.01] | FAIL |

**Best cell per family** (post-hoc selection; the full grid is in `reward_at_size_tables_extended.md`):
- q=1, k=2 is still best everywhere.
- The least negative cells are ATP/WTA FRONT at −0.050 [−0.095, −0.008] and TT set winners at −0.081 [−0.198, +0.045].
- No cell's CI lower bound is above 0.

**Two-sided q=1** (sum of the two one-sided nets):
- ATP −0.42, UTR −0.80, doubles −0.67, ITF −1.31, TT moneyline −3.55, TT totals −1.17, TT set winners −0.32 $/h.
- The tennis families match 78–90% of fills over a market's life; the TT props families match 34–51%.

## 3. Test TT: does the table-tennis pocket survive?

1-share touch orders (`queue_position_tape.py`, unchanged). Settled = settlementPx − price. Figures are c/fill.

| Sub-family | Band | Queue | Fills (markets) | Settled full [90% CI] | H1 | H2 | mo60 full | Verdict |
|---|---|---|---|---|---|---|---|---|
| TT moneyline | all | BACK | 733 (44) | −5.70 [−8.43, −3.08] | −3.13 | −8.16 | −5.46 | FAILS |
| TT moneyline | 0.80–0.98 | BACK | 40 (17) | **+9.18 [+4.02, +13.23]** | +10.63 (16 fills, 7 markets) | +8.21 (24 fills, 10 markets) | **−7.16** [−12.43, −2.49] | **BLOCKED** (< 30 fills per half); would FAIL on mo60 < 0 |
| TT moneyline | 0.80–0.98 | FRONT | 53 (20) | +9.64 [+6.14, +12.81] | +11.12 | +8.41 | −4.08 | BLOCKED; mo60 < 0 |
| TT props | all | BACK | 1,968 (210) | −10.40 [−13.30, −7.40] | −9.45 | −11.36 | −6.51 | FAILS |
| TT props | 0.80–0.98 | BACK | 11 (7) | +2.36 [−15.4, +11.8] | +11.71 | −14.00 | +5.88 | BLOCKED |
| Tennis (reference) | 0.80–0.98 | BACK | 372 | −32.6 [−52.6, −6.6] | −34.7 | −28.3 | −1.78 | (reference) |

**Reading.** The TT moneyline favourite pocket is a **settlement-outcome effect in a small sample, not maker edge.**
- Its 60-s markouts are strongly negative (−7.2c): the fills are adversely selected, exactly like the tennis favourites.
- It settles positive because only **1 of 26** TT favourite market-sides was an upset (3.8%; 95% upper bound 17%).
- The break-even upset rate at the mean first favourite bid of 0.843 is 15.7% (`fav_upset_rate.md`).
- Tennis on the same tape: 6/27 upsets (22%, 90% CI 10–39%) against a break-even of 16%. Hence −33c.
- The pocket is indistinguishable from the break-even rate, and adding the RN1 follow-up's +8 to +9c is not independent evidence: it was the same favourites on the earlier part of this tape.

## 4. Test W: whole-position, inventory-aware two-sided quoting

**Policies.** One continuous inventory trajectory per market. Mechanics and policies are as pre-registered.
- **INV-R:** `pmus_l5_payoff.best_bid` and `retain` decide each side, on the residual position, with the default configuration (risk 0.25, open_risk 0, keep 0.5, hedge_max_cost 0.02). Fair = touch mid. Edge = fair − price. The engine sees only verified reward, which is 0. It also applies the 2-tick adverse-move stop and the $1 unmatched cap.
- **INV-E:** the literal engine on the full position.
- **INV-R0:** a **post-hoc** sensitivity, offering the engine only the touch price. It was added because `best_bid`'s decay-0.5 score places opening bids one tick behind the touch, where the queue is deep.

**Accounting.** Matched-pair $, residual $ (settled), reward $ (modelled × κ, **not credited**) and fees ($0, assumed) are separate. The unit is $ per settled market-hour of operation, the same denominator for every policy.

### All eligible sports pooled (286 settled markets, 47.9 market-hours)

| Policy | Matched sh/h | Pair cost | Matched $/h | Residual sh/h | Residual $/h | Reward $/h | Net $/h [90% CI] | H1 | H2 | Net c/fill | Break-even κ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| BASE2 | 10.36 | 1.018 | −0.187 | 9.15 | −1.718 | 0.030 | −1.875 [−2.69, −1.09] | −1.76 | −2.02 | −6.28 | 19 |
| BASE2-CAP | 8.13 | 1.014 | −0.117 | 4.92 | −1.177 | 0.024 | −1.271 [−1.59, −0.98] | −1.30 | −1.32 | −6.00 | 16 |
| **INV-R** | 2.78 | 0.985 | +0.042 | 2.25 | −0.402 | 0.009 | **−0.350 [−0.51, −0.21]** | −0.44 [lb −0.67] | −0.42 [lb −0.68] | −4.49 | 12 |
| INV-E | 1.71 | 0.942 | +0.099 | 2.00 | −0.366 | 0.008 | −0.259 [−0.42, −0.12] | −0.27 | −0.30 | −4.78 | 12 |
| INV-R0 (post hoc) | 2.49 | 0.986 | +0.035 | 1.99 | −0.371 | 0.009 | −0.326 [−0.50, −0.18] | −0.38 | −0.45 | −4.68 | 11 |

### Per family (full window; settled markets)

| Family | Settled markets (H1/H2) | BASE2 net | INV-R net [90% CI] | INV-R matched / BASE2 | Residual loss INV-R vs BASE2, $/h | Verdict (INV-R) |
|---|---|---|---|---|---|---|
| TT moneyline | 44 (28/19) | −4.17 | −0.23 [−0.67, +0.22]; H1 −0.14, H2 −0.65 | 4.40 / 19.73 (22%) | 0.46 vs 4.24 | **FAIL** (criteria 1 and 3) |
| TT props: totals | 93 (57/41) | −2.26 | −0.60 [−1.02, −0.18] | 2.71 / 5.29 (51%) | 0.70 vs 2.36 | **FAIL** (1, 3) |
| TT props: set winners | 126 (71/59) | −1.44 | −0.64 [−1.15, −0.15] | 1.79 / 2.43 (74%) | 0.69 vs 1.50 | **FAIL** (1, 3) |
| Tennis UTR | 13 (10/9) | −1.44 | −0.18 [−0.28, −0.08] | 3.45 / 8.75 | 0.13 vs 1.22 | BLOCKED (9 < 10 in H2); 1 and 3 fail |
| Tennis ITF | 6 (6/2) | −3.10 | −0.20 [−0.47, −0.06] | 3.82 / 10.53 | 0.10 vs 2.62 | BLOCKED; 1 and 3 fail |
| Tennis ATP/WTA | 3 (3/1) | −0.12 | +0.02 [−0.01, +0.07] | 0.89 / 32.30 | 0.07 vs a BASE2 residual *gain* | BLOCKED; 3 fails |
| Tennis doubles | 1 (0/1) | +2.02 | +0.08 | 1.52 / 9.68 | — | Not testable (1 market) |
| **All pooled** | 286 (175/132) | −1.88 | **−0.35 [−0.51, −0.21]** | 2.78 / 10.36 (27%) | 0.40 vs 1.72 (−77%) | **FAIL** (1, 3) |

INV-E and INV-R0 give the same verdicts in every group (`inventory_policy_tables.md`).

### What the whole-position lens shows

1. **Inventory awareness does what it is meant to do on risk.**
   - It keeps the residual at 1–2 shares (BASE2 reaches 24).
   - It cuts residual loss by 54–96% per family.
   - It brings the average matched-pair cost from 1.018 down to 0.985 (INV-R) and 0.942 (INV-E). That is closer to the spring-discipline ≤ 0.96 target, but only INV-E reaches it.
   - Per fill, the loss improves from −6.3c to −4.5c. That is not only trading less.
2. **But the residual is where the money goes, and it is adversely selected.**
   - Pooled, 29% of INV-R fills end unmatched, and each unmatched share loses about **18c** at settlement.
   - The unmatched leg is the one the market moved through. The completing bid at the touch does not fill because the price moved away.
   - Withholding the heavy side cannot change which leg gets picked off.
   - Matched pairs earn only +0.04 $/h (pairs lock about 1.5c, minus pairs completed above $1).
3. **The engine's withholding costs most of the matched volume**: 27% of BASE2 pooled, and 22% in TT moneyline.
   - Fewer opens are admitted: INV-R opens one tick behind the touch, and INV-E stops after the first pair.
   - Completion waits for the touch to come back.
   - Criterion 3 (≥ 80%) fails everywhere. Even if it were relaxed, net stays negative in both halves.
4. **Reward is irrelevant at q=1**: $0.009/h modelled × κ pooled. Break-even κ for INV-R is about 12, against a central κ of 0.28–0.37 (about 35–45×).

## 5. What would have to change (nothing passes)

Each line is one quantity changing on its own, the others held at their measured values. Central κ is basis B. Reward per fill is calibrated. Test R's primary cell is one side, q=1, k=0, BACK.

| Family | κ needed (best cell) vs central | Adverse selection: mo60 loss c/share → must fall to ≤ reward per fill | Settled / upset |
|---|---|---|---|
| Tennis doubles | **2.05 vs 0.69 [0.32, 1.35] (×3)**; optimistic (A upper) 1.13 | 3.94 → ≤ 1.33 (−66%) | Settled per fill +3.2c on 2 markets; needs more doubles tape (§6) |
| Tennis ATP/WTA | 1.02 vs 0.004 (×255) | 2.09 → ≤ 0.003 (−100%) | — |
| Tennis UTR | 5.27 vs 0.135 (×39) | 3.91 → ≤ 0.09 (−98%) | Settled −7.1c/fill → ≥ −0.09 |
| Tennis ITF | 22.2 vs 0.37 (×60) | 3.64 → ≤ 0.05 (−99%) | Settled −12.3c/fill |
| TT props: totals | 5.90 vs 0.37 (×16) | 6.68 → ≤ 0.42 (−94%) | Settled −4.7c/fill |
| TT props: set winners | 152 vs 0.37 | 3.67 → ≤ 0.004 | Settled −7.1c/fill |
| TT moneyline | 2,214 vs 0.28 | 7.28 → ≤ 0.0005 | Favourites: true upset rate must stay < 15.7% **and** the −7c mo60 must not grow. Observed 3.8%, with a 95% upper bound of 17%, so it is not established. |
| **Whole position (INV-R, pooled)** | **12.3 vs about 0.3 (×40)** | — | Residual loss per unmatched share must fall from **−17.9c to ≥ −2.3c (−87%)**; equivalently, the unmatched share of fills from 29% to about 4% at the same per-share loss |

**The only measurement that can move κ** is our own credited payments at our own size. None exist after 26 Nov. Only an owner-approved, bounded resting probe that reads `/v1/incentives/earnings` would produce them. It is not proposed here, because no family is within the κ CI of break-even. Doubles is closest, and even the upper end of its κ CI (1.35) is 34% short of 2.05.

Task 4's implementation and probe specification is **not triggered**, because nothing passed.

## 6. Esports and data that could still flip the answer

- **Esports is still the only family where more data could plausibly flip the answer** without assuming a κ we have never observed.
  - It has no tape at all, and its proxy (423 settled Nov contracts, −1.46c/ct, CI reaching +0.98) is the least-bad settled value.
  - The coverage ranking showed it flips only if tape adverse selection at the touch is ≤ 0.27 c/share (central κ) or ≤ 0.93 c/share (optimistic κ).
  - The recorder league addition (`cs2, valorant, dota2, cod, lol`) remains an **owner-approval item. The recorder was not changed.**
- **Tennis doubles** is the one taped family still open, for lack of markets: only 1–2 doubles markets reached the logged touch rows.
  - It needs time, not a recorder change. Doubles are already subscribed, but the `PMUS_WS_STATUS` touch rows log only the top / eligible markets.
  - Its reward-driven route needs κ ≥ 2.05, above every doubles κ bound (B upper 1.35, A upper 1.13). It could only flip on settled value, the same kind of flip as esports.
- **Tennis and table tennis are settled.**
  - With 4 h of tape, 303 markets and 349 settlements, every TT and singles-tennis family has a full-tape CI entirely below zero, or is negative in every estimate.
  - The extra hour moved no central estimate by more than 0.12 $/h.

## Limits

- **Tape length.** One evening, 18:00–21:49Z, 5 Dec. Doubles, ATP and ITF have few markets on the touch rows.
- **Queue model.** Same as the earlier studies: BACK = displayed touch, and a print at or through our price fills us after the queue ahead. Cancels ahead are not credited.
- **Fair value.** Test W's fair is the touch mid, so the engine sees the half-spread as edge and no adverse haircut. A measured haircut of 2–7c would make it open nothing ($0/h), which is the honest engine answer.
- **Book visibility.** Orders are cancelled when the market leaves the logged touch rows for more than 60 s.
- **Fees.** Assumed $0 on maker fills.
- **Settlements.** 17 markets were still open and are excluded from settled metrics.
- **Post-hoc rows.** INV-R0 and the "best cell" rows are post hoc and do not change any verdict.

## Files

- **Pre-registration:** `reports/pmus_sports_reward_refresh_preregistration_20261205.md` (commit `a7282b545`).
- **Scripts:** `scripts/l5_sports_eval/`
  - `reward_refresh.py`: Tests R and TT; runs `reward_at_size.py` and `queue_position_tape.py` unchanged.
  - `inventory_policy_sim.py`: Test W.
  - `refresh_settlements.py`: keyless `/bbo`.
  - `fav_upset_rate.py`.
- **Evidence:** `reports/evidence/sports_reward_refresh_20261205/`, with a README covering the access path, files and reproduction.
