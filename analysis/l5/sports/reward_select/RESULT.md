# Sports: reward-aware selection, ledger reconciliation, recovery vs hold (11 Dec 2026)

Offline only. No Railway change, no deploy, no variable read, no order. Sports service stays locked.

| Label | Meaning |
|---|---|
| **settled / credited** | venue rows: `ACCOUNT_AUDIT` 11 Dec 11:30Z–13:31Z (identical), `REWARD_CHECK` 11 Dec 11:27Z, public `/v1/market/slug` resolutions |
| **historical (fills)** | `FILL` log rows 14–30 Nov (1,234 fills, 244 markets, branch `analysis/sports-one-sided-20261201`) joined to the venue resolution of every one of the 244 markets (`mkt_meta.json`, 124 YES / 120 NO; agrees with all 63 logged `SETTLEMENT_RECORDED`) |
| **MODELLED** | any arithmetic with an assumed price, depth, fee or reward. Never money. |

## 1. Ledger reconciliation (venue audit, since 14 Nov 15:30Z)

| line | USD | source |
|---|---|---|
| Gross pair margin, 1,016.54 completed pairs | **+0.67** | audit 4 (book) — avg pair cost ≈ 0.9993 |
| Residual (unmatched legs) settled | **−66.24** | audit 6 (book); lifetime unmatched cost 76.36, so stranded legs returned only $10.12 |
| = Book trading, pre-fee | −65.57 | 0.67 − 66.24 |
| + unsettled trade realized | +1.15 | audit (inferred to bridge: −65.57 + 1.15 = −64.42 vs book settled −64.41) |
| = **Book settled, 247 markets** | **−64.41** | audit 7b |
| Venue settled realized, 80 markets | **−58.09** | audit 7 |
| of which winning markets (9) | +14.41 | sum of positive `realized_by_market` |
| of which losing markets | −72.50 | −58.09 − 14.41 |
| Venue − book gap | +6.32 | 8 listed discrepancies net +2.61 (utr gaskan +3.45, itfwo vikmor +1.65, cs2 all-nvo −1.14, five 14 Nov rows −1.35); remaining +3.71 sits in markets with no venue realized row (`trades_missing_realized` 1,369) — **not reconciled** |
| Fees charged | **−4.36** | audit 5, reported separately; whether venue `realizedPnl` already nets them is **not established** |
| Rebates | 0 | audit 5 |
| Rewards credited (PAID), lifetime | **+25.10** (127 rows) | REWARD_CHECK; of which **18.06** bot-era (83 rows) and 7.04 pre-bot September (44 rows, not this lane) |
| Rewards SKIPPED | 5.05 (93 rows) | not money |
| **Net, venue basis, bot era** | **−58.09 − 4.36 + 18.06 = −44.39** (fees possibly double-counted → −40.03) | |
| Net, book basis, bot era | −64.41 − 4.36 + 18.06 = −50.71 | |

Residual split (historical, fills × settlement, 14–30 Nov; ties to the audit within $3.2 because the audit adds 1–2 Dec markets):

| bucket | lots | contracts | settled USD |
|---|---|---|---|
| matched pairs | 534 lots | 1,013.9 | −1.01 (pair cost 1.001) |
| winning residuals | 8 | 11.3 | **+4.59** |
| losing residuals | 101 | 146.9 | **−65.92** |
| total | | | −62.34 (audit: −65.57) |

**Finding:** 101 of 109 stranded lead lots lost (7% won) while completed lots' lead won 49% (262/534). A leg stays unmatched precisely when the price runs against it (the completing bid never fills). The loss is adverse selection on the stranded leg, not pairing.

## 2. Minimum reward payout and the $5.05 SKIPPED

- **Confirmed (venue doc, `data/pmus/sports_incentives_2026-09-10/doc_incentives_liquidity.md`):** "Rewards under $1.00 are not paid out." The doc does not state the aggregation scope. There is no skip-reason field in `/v1/incentives/earnings` rows; REWARD_CHECK rows carry only reward, programType, marketSlug, date, status.
- **Inferred, fits every row (`analysis/l5/sports/REWARD_PAYOUT_GROUPING_20261202.md`):** the $1 is applied once per **account per UTC calendar day on which the paid time period ends** (day_of ends at event start, live at settlement), across all programmes, no carry-over. 116/116 bot-era rows explained, 0 exceptions; every other grouping misexplains 6–80 rows; boundary only fits 00:00Z ± 15 min.
- **$5.05 tie-out:** 58 pre-bot September rows $3.47 + 33 bot-era rows $1.55 (UTC days 17, 21, 25, 27, 28, 29, 30 Nov totalling $0.49/0.04/0.15/0.44/0.30/0.01/0.12) = 91 rows $5.02 at 2 Dec; the two 1 Dec rows (cs2 nti-dnt $0.02, NBA points prop $0.01) were **predicted SKIPPED** by the rule on 2 Dec and are now SKIPPED → 93 rows **$5.05**. The prediction held out of sample (2 rows only).
- Why skipped, in one line: after 25 Nov the bot quoted 1–9 live markets per UTC day at 1–2 contracts, so no UTC day's total reached $1.

## 3. Pregame vs live, by market type (historical fills, settled, pre-fee)

| | contracts | markets | trading USD | per contract | credited (bot era) | qualifying share of resting contract-s |
|---|---|---|---|---|---|---|
| **live** | 2,124 | 234 | −53.09 | −2.5c | ≈ **$17.95** (every PAID day was live rows) | 17% (34,408 / 207,559) |
| **pregame** | 62 | 19 | −9.24 | −15.0c (small n) | ≈ **$0.11** (26 Nov day_of rows) | 71% (623,789 / 877,852) |
| reward-adjusted | live −35.14; pregame −9.13 | | | | | |

Qualifying share is the wrong metric: pregame qualifies 4× more of the time, but its pool per resting contract-hour is tiny (table-tennis pregame $0.028/h vs live $1.28/h, 46×), and pregame day-of totals alone never cleared a UTC-day $1 group. Live pays; pregame mostly does not.

By market type (all moneyline / match winner; the bot never traded spreads, totals or props, so there is **no evidence** for those):

| type | contracts | trading USD | per contract |
|---|---|---|---|
| tennis | 823.9 | −24.15 | −2.9c |
| football (CFB/NFL) | 448.8 | −5.76 | −1.3c |
| esports | 422.8 | −6.18 | −1.5c |
| table tennis | 361.8 | −19.72 | −5.5c (pregame −15.3c) |
| basketball | 85.0 | −1.35 | −1.6c |
| soccer | 26.0 | −4.69 | −18.0c |
| hockey | 16.8 | −0.12 | −0.7c |

Rewards by type: paid live rows were table tennis ($7.98 on 18 Nov alone), esports, ATP, CFB, Serie A (see grouping doc §2). The only prop row is $0.01 SKIPPED. No market type is net positive after rewards on our own history.

## 4. Recovery: complete-now vs hold-to-settle vs immediate taker

Method (`recovery_vs_hold.py`): every lead fill opens a lot; opposite fills complete the oldest lots FIFO. 638 lots, 534 with completion, 104 held to settlement. Settled with venue resolutions. The bot's own 167-episode record (95.2% paired, 102 better / 57 worse than immediate taker, 8 held) cannot be re-joined to settlement offline because `RECOVERY_RESOLVED` lacks the side; this fills-level rebuild covers the same period.

| policy, same lots | all lots (1,172 contracts) | live | pregame |
|---|---|---|---|
| **actual (complete when filled)** | **−62.34** | −52.30 | −10.03 |
| **hold every lead leg to settlement** | **−53.94** | −44.58 | −9.35 |
| difference = settled P&L of the completion legs | −8.40 on 1,014 contracts (−0.8c) | −7.72 | −0.68 |

- Complete-now vs hold: completion legs **lost $8.40 settled**, at an average pair cost of 1.001 (live 1.002, pregame 0.942). With ~534 lots of ±$0.5 outcomes the standard error is ~$10–20, so **hold and complete are not distinguishable**; completing at ~$1 buys variance reduction at ≈ zero margin, nothing more.
- Immediate taker (MODELLED: touch price + 0.095·p(1−p) fee, depth assumed): sign depends on quote timing.
  - Quote just **before** the lead fill (686 contracts): taker −16.02 vs actual −38.77 vs hold −32.08 — optimistic, because that quote predates the adverse move that filled us.
  - First quote **≤30 s after** the fill (368 contracts): taker −21.85 vs actual −28.05 vs hold −19.40.
  - Conclusion: no policy is shown better than holding; immediate taker is **not** supported (CLAUDE.md: no automatic taker). Not promotable; replay has no live parity.

## 5. Candidate: reward-aware selection (default off)

Base: **a6d32227b6818306e240a0ccc66da95614711d7c** (what sports runs now), not d1e4e5e8c (last owner-approved).
- d1e4 is an ancestor of a6d3 by 525 commits; the reward-adjusted row, the verified $1 grouping (`pmus_reward_adjusted`), the paid-fraction reader and the venue-authoritative audit the candidate depends on do not exist at d1e4.
- On a6d3 the candidate is one reviewable, default-off commit on top of the exact running image, so "unset" = what is running. A d1e4-based candidate would bundle 525 unreviewed commits or need a re-port.
- The owner must still approve an exact SHA; a6d3 itself has no recorded owner approval in its own words (see prior review).

Code: `src/pmus_reward_select.py` (pure) + `Engine.reward_select_rank` and one guarded call after `rwadj_rank` in `src/pmus_sports_two_sided.py`.

Per candidate (MODELLED), from the engine's existing reward-adjusted row after the verified UTC-day $1 floor:

`net_usd_h = reward_payable × paid_fraction − fills_h × residual_loss[phase] − fills_h × (fee + max(0, yes+no−1)/2)`, ranked by net per capital-hour.

| flag | default | meaning |
|---|---|---|
| `PMUS_REWARD_SELECT` | 0 | rank candidates by the net above (ordering only) |
| `PMUS_REWARD_SELECT_VETO` | 0 | also drop non-held candidates with net ≤ hurdle (needs SELECT=1) |
| `PMUS_REWARD_SELECT_RESID_LIVE_USD` | 0.025 | settled residual loss per filled contract, live (§3) |
| `PMUS_REWARD_SELECT_RESID_PREGAME_USD` | 0.150 | same, pregame (n = 62 contracts) |
| `PMUS_REWARD_SELECT_FEE_PER_FILL_USD` | 0.002 | $4.36 / 2,195 contracts |
| `PMUS_REWARD_SELECT_HURDLE_USD_H` | 0 | veto hurdle |

Paid fraction = PAID/(PAID+SKIPPED) from the latest REWARD_CHECK (today 25.10/30.15 = 0.83); unknown or stale → 0 credit (fail closed). It never raises caps, size, concurrency or taker use. Unset path: the module is not imported and no code path changes (test asserts this).

Tests: `tests/test_pmus_reward_select.py` 10 passed; `tests/test_pmus_reward_adjusted.py` + `tests/test_pmus_sports_two_sided.py` 236 passed.

### Evidence needed before any probe
1. Shadow with `PMUS_REWARD_SELECT=1` logging `REWARD_SELECT_RANK` (disarmed) for ≥ 3 UTC days: modelled credited reward per day ≥ $1 group threshold on the top-ranked live set, and ranking stability.
2. Out-of-sample calibration: modelled `reward_payable` vs later venue PAID by UTC day, ratio and sign.
3. Residual parameter refreshed on post-30-Nov settlements (n ≥ 200 live contracts) with a confidence interval; the veto is meaningless if the live residual band includes the reward rate.
4. Expected outcome to beat, per day: live residual ≈ 2.5c × fills vs credited reward. At today's evidence (live −53.09 trading vs +17.95 credited) the lane is **net negative** and selection alone is not shown to fix it; the residual (adverse selection on stranded legs) is the thing to price.
5. Owner approval in their own words for the exact SHA below, unchanged limits.

## 6. Follow-up (11 Dec, ~14:30Z): ledger gap, $1 rule, other market kinds, BTC5m mechanisms

Offline and read-only. Sources: `ACCOUNT_AUDIT` 13:31Z and `REWARD_CHECK` 13:27Z (read-only Railway log reads), FILL / SETTLEMENT_RECORDED rows, public gateway GETs (11 Dec ~14:05Z). Sports stays locked; nothing deployed or changed.

### 6.1 The $6.32 venue-vs-book gap, fully decomposed (`ledger_rec/`)

The book was rebuilt from FILL rows (14 Nov–2 Dec) × venue final prices: **247 markets, −$64.4105, identical to the audit's 7b to the cent**. The venue's 83 non-zero `realized_by_market` rows sum to −$56.9447 = −58.0947 settled + 1.15 trade-only. Cause of the earlier "+$3.71 unreconciled": `discrepancies()` lists only the top 8 (`limit=8`), and the venue figure is not a full-ledger number.

| bucket | markets | venue | book | venue − book |
|---|---|---|---|---|
| A. flat-paired markets, no venue P&L row (net position 0 → no `POSITION_RESOLUTION`; 1,369 of 1,375 trade rows carry no `realizedPnl`) | 165 | 0 (not reported) | −7.5646 | **+7.5646** |
| B. trade-only: realizedPnl on trade rows, no resolution row (nba det-mia +1.64 vs −0.39, testcr afg-zim −0.21 vs −0.36, ligaf mad-cde −0.28 vs −0.39) | 3 | excluded from settled (+1.15 shown separately) | −1.1400 | **+1.1400** |
| C. `itfwo-carlee-varpan-2026-11-17`: venue settled −4.00 (5 contracts), **no FILL row, not in book** | 1 | −4.0000 | — | **−4.0000** |
| D. settled in both, the 8 listed | 8 | | | +2.6055 |
| E. settled in both, 28 further diffs > $0.005, not listed | 28 | | | **−0.9943** |
| settled in both, agree | 43 | | | 0 |
| **total** | | −58.0947 | −64.4105 | **+6.3158** |

So the "$3.71" = A + B + C + E = 7.5646 + 1.14 − 4.00 − 0.9943 = **3.7103**.

- **A is a reporting gap, not missing money:** the book loss on paired-flat markets (−$7.56, the ~zero/negative pair margin) is real cash; the venue's activity rows simply do not state it. Book basis is the complete one. **Unresolvable from the activity rows**; only a cash-balance walk could confirm it market by market.
- **B:** the venue has not posted a resolution row for three markets with residual legs (two from 13–15 Nov, before or at the audit's `since`). Book figure is from the venue's public final price. Why the venue has no resolution row: **unresolvable offline**.
- **C is a book defect (real money):** the bot logged `released_flat_market` (pos 0/0) at 23:23:56Z 17 Nov, then a resting order filled; `INVENTORY_RECONCILE` 02:29Z 18 Nov shows venue net 5 vs book 0, `mismatch`, and a foreign/untracked order in that market. The fill never became a FILL row, so the book misses −$4.00 (5 × ~0.80, lost). The venue is right; the bot's book is $4.00 too high. The exact fill price and time need an authenticated row: **not resolvable with public reads**.
- **D + E (36 markets, net +$1.61):** venue realized minus book per market (both from venue fills). 24 of 36 are 14–15 Nov (legacy two-sided, many fills per market). The pattern (venue lower by $0.02–0.29 on most) is consistent with the venue netting buy-YES/buy-NO into position closes at average cost and with fees inside `realizedPnl`, but the large positives (utr gaskan +3.45, vikmor +1.65) are not explained by fees. **Per-trade venue rows are needed to split these; not resolvable here.** None changes the sign or the conclusions in §1.

Corrected bot-era net, book basis (most complete): −64.41 − 4.00 (C) − 4.36 fees + 18.06 credited = **−54.71** (settled + credited, fees counted once; whether venue realizedPnl already nets fees is still not established, so the venue basis is not used).

### 6.2 The $1 minimum: **consistent, not confirmed**

- **Venue docs** (re-read live 11 Dec, `docs.polymarket.us/incentives/liquidity.md`, unchanged from the 10 Sep copy): "Rewards under $1.00 are not paid out." Scope (account / programme / market / day) and carry-over are **not stated**. So the rule cannot be **confirmed** from the venue.
- **Day-level test, bot era (116 + 2 rows), grouping = UTC date the paid period ends:** 14 groups, **0 violations**: every group ≥ $1 is all-PAID (14 Nov 2.76, 15 Nov 3.20, 16 Nov 1.13, 18 Nov 8.66, 22 Nov 1.30, 26 Nov 1.01), every group < $1 is all-SKIPPED (17 Nov 0.49, 21 Nov 0.04, 25 Nov 0.15, 27 Nov 0.44, 28 Nov 0.30, 29 Nov 0.01, 30 Nov 0.12, 1 Dec 0.03). **No day has total ≥ $1 with a SKIPPED row, and no day < $1 has a PAID row.** Grouped by ET date instead: 4 violations.
- **Across programmes (strongest single datum):** 26 Nov = 1.01 from three programmes and two periods (doubles live 0.89, table-tennis day_of 0.11, ATP live 0.01), each below $1 on its own; all five rows PAID. A per-programme or per-market minimum would have skipped all of them. 22 Nov: two markets 0.52 + 0.78, both PAID.
- **No carry-over:** 17 Nov's SKIPPED $0.49 was never added to 18 Nov; the SKIPPED amounts are final (the two 1 Dec rows were predicted SKIPPED on 2 Dec and are now SKIPPED).
- **Pre-bot September:** only 50 of the 102 rows survive in our files (`crypto_hourly/reward_aware/reward_row_dates_20261129.json`; the full 220 are not in the log line, which carries the newest 50). Grouped by period-end UTC date they fit (10 Sep 2.51 all PAID; 9, 11–15 Sep all SKIPPED, each < $1), and two rows ending 00:04Z and 02:35Z on 10 Sep fall in the PAID 10 Sep group while the ET grouping would have paid the 9 Sep SKIPPED rows. One exception in the sample: **8 Sep, a single $0.02 row PAID** with no other 8 Sep row in our copy; 36 of the 44 September PAID rows are missing, so this is unresolved, not a contradiction.
- "Per account" is untestable from one account; it is the simplest reading.

**Verdict: consistent** (0 exceptions in 118 bot-era rows, a direct cross-programme datum, ET boundary rejected); **not confirmed** by venue text; one unresolved September row.

### 6.3 Reward-eligible sports markets by kind (public GETs, 11 Dec ~14:05Z; `discover_kinds/`)

Slate: 1,069 sports events starting −4 h…+30 h; per-event reads → 8,222 open markets; `/v1/incentives?symbols=` → 4,236 with an active liquidity programme. (The plain `/v1/events` listing returns only the main market per event; spreads/totals/props appear only in per-event reads. `/v1/incentives` without symbols pages in a loop and returns politics only.)

| kind | open | eligible | live pool median | live target median | maxSpread | book sample (n≈13) live: spread median, both sides qualify | **MODELLED $/contract-hour** live, median (day_of) |
|---|---|---|---|---|---|---|---|
| moneyline | 1,490 | 605 | $20 | 4,800 | 0.06 (set) | 0.03, 11/14 | **0.006** (0.001) |
| spread | 1,128 | 564 | $130 | 5,000 | none | 0.15, 6/13 | **0.006** (0.001) |
| total (incl. race-to) | 2,918 | 1,466 | $130 | 5,000 | none | 0.17, 10/14 | **0.005** (0.001) |
| prop (player) | 965 | 781 | $26 (NHL) / $500 (NBA) | 1,600 / 400 | none | 0.01, 10/13 | **0.086** (0.026) |
| other (set/period/map winners) | 1,708 | 807 | $3 | 1,500 | none | 0.01, 11/12 | **0.124** (0.034) |
| futures | 13 | 13 | $4 daily | 3,800 | none | 9 of 13 books empty | — |

MODELLED = pool ÷ period hours (live 3 h, day_of 6 h) × our mean side share with 1 contract at each touch under the venue walk rule (`pmus_sports_rewards.quote_shares`) ÷ 2 contracts; one snapshot, mostly pre-game books; pool treated as per market per period (as the engine does; not venue-confirmed); ignores the UTC-day $1 floor, fills and adverse selection. Max values are outliers where nobody else rests at the touch (e.g. one NBA points prop $28.65/ct-h): that is exactly where an informed taker fills us.

What this shows and does not show:
- Spreads and totals have **large pools but wide books (15–17c) and deep competing size**: the modelled per-contract rate is no better than moneylines. Qualification often fails on one side.
- NBA player props (pool $500, target 400) and set/period winners show the **highest modelled rate per resting contract (10–20× moneyline)**, because targets are small relative to the pool or few makers rest at the touch.
- **No settled evidence for any non-moneyline kind on our account.** In Sept one MLB line market (`…-pos-2pt5`) paid $1.39, the only non-moneyline credit we have. Props carry news-driven, informed flow (injury, line-ups, minutes); moneyline residual estimates (−2.5c/ct live) must **not** be reused for them.
- Discovery support: `src/pmus_sports_reward_kinds.py` (pure `kind_of` + `inventory`; **not imported by the engine**, test asserts it) + `discover_kinds/{slate,lines,inv}.py`. The existing `PMUS_RN1_MKT_SHADOW` (spread/total shadow, NBA/NHL/NFL/CBB/CFB) already prices line markets read-only; it has no reward/prop coverage. No engine change was needed for discovery.

### 6.4 BTC5m mechanisms on sports: feasibility (design; `fcv_sports/`)

Historical fills × settlement, fill-conditioned (14–30 Nov, 1,234 fills): **E[win − price] for ADD fills (opening/extending)** = **−4.0c/ct live** (n 591, se ~2.0c) and **−18.2c/ct pregame** (n 45, se ~6.4c); for COMPLETE fills −0.8c live. The mid 0–120 s before the fill equals the fill price on average (event series, not a tape), so FCV's `k` (distance-below-mid giveback) is **not identifiable** from these logs; the whole adverse selection shows up as a constant reservation r0 ≈ 0.04 live.

| BTC5m mechanism | maps directly | needs sports-specific input |
|---|---|---|
| FCV `fair = w·mid + (1−w)·p − (r0 + k·max(0, mid−px) + kt·late)` (`l5_btc5m_fcv.py`, on BTC branches, not on this one) | formula, fail-closed config, per-window A/B (`arm`) → per-market A/B by slug hash | `p`: no strike / p_up; use the engine's existing independent fair band (intl book / Kalshi / sharp de-vig), refuse when absent. r0 live ≈ 0.04, pregame ≥ 0.15 (from above). `late` → time since last score / period end, not window end. |
| Selective accumulation (`l5_btc5m_dynamic_accum.py`: marginal EV vs payoff vector of fills + resting + queued, hard caps never overridden) | the payoff-vector EV gate and cap stack are venue-agnostic; sports already has per-market spend, unpaired, loss-stop caps | value(side) from the sports fair above; **event jumps**: refuse OPEN/EXTEND within N s of a jump_pause / score change (the engine already detects `jump_pause`); no EXTEND while a stranded leg exists (stranded legs lose 93%). |
| Adaptive completion | completion is never valued by FCV (locked payoff), same as BTC5m | completion price cap from fee-inclusive pair cost (§5: completions lost −0.8c at pair cost 1.001); holding is not shown worse (§4). |
| opp_sizing / dynamic sizing | size ∝ EV, min with existing caps | EV is negative on every measured kind, so sizing would size to zero; nothing to scale yet. |

**Assessment:** the valuation would refuse essentially all live moneyline adds (−4c fill-conditioned vs +0.6c/ct-h modelled reward), which matches the BTC5m finding (no positive conditional-on-fill edge). The mechanism is usable as a **veto**, not a profit source.

**Smallest default-off step (not written; design only):** in `reward_select` (§5), replace the constant `RESID_LIVE_USD` with a fill-conditioned reservation per kind and phase, `PMUS_REWARD_SELECT_FCV_R0_<KIND>_<PHASE>`, unset = current behaviour, and log `REWARD_SELECT_RANK.fcv` in shadow. It needs no new controller and no p_up. Porting the FCV module itself onto the a6d3 sports base would add a second copy of a BTC module; it should wait until a shared module exists on one base.

Evidence needed before any of this matters: settled fills on a non-moneyline kind (none exist), and a live tape around fills (not the event series) to estimate `k`.
