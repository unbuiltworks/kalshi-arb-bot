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
