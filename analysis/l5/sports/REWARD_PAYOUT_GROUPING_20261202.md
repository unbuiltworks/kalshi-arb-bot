# PMUS liquidity rewards: how the $1 minimum groups, and what we did on paid days (2 Dec 2026)

Read-only research plus a default-off allocator change. No order, no credential, no Railway change.

| Label | Meaning |
|---|---|
| **PAID / credited** | venue `/v1/incentives/earnings` row with status PAID. The only reward money. Total **$25.10** (127 rows). |
| SKIPPED / PENDING | venue rows that are not money |
| MODELED | arithmetic in this document. Never money. |

Data: `analysis/l5/sports/reward_grouping_20261202/` (rows, tests, scenarios, fresh competition). Re-run the grouping test with `python3 analysis/l5/sports/reward_grouping_20261202/test_groupings.py`.

## 0. Answers

1. **Verified grouping.** The $1 minimum is applied **once per account per UTC calendar day, to the total of every time period that ENDS on that UTC day**, across all programmes and periods. A day_of period ends at event start. A live period ends at settlement (the market's `endDate`). If that day's total is at least $1.00, every row in it is PAID, including $0.01 rows. If it is under $1.00, every row in it is SKIPPED. There is **no carry-over**: a SKIPPED day's amount is never added to a later day.
   - The rule explains **116 of 116** bot-era rows (83 PAID $18.06, 33 SKIPPED $1.55), with no exceptions.
   - The day boundary is fixed at 00:00Z ± 15 min. An Eastern-midnight boundary fails.
   - Every other grouping tested misexplains between 12 and 80 rows (§2).
2. **29 vs 31.** Your figures were right, and only the explanation needs a correction.
   - At baseline, 29 rows were PENDING.
   - Two more rows arrived after baseline, already PENDING: skyant $0.10 at 1 Dec 11:09Z and lec-ata $0.01 at 1 Dec 12:09Z. That made 31 PENDING.
   - All 31 resolved together between 1 Dec 16:10Z and 2 Dec 01:47Z: **5 PAID ($1.01) and 26 SKIPPED ($1.02)**. The 26 are the 24 baseline rows plus the 2 new ones.
   - Two further new rows, both dated 1 Dec, are still PENDING ($0.03). That gives 4 new rows in all (216 → 220).
   - Every row is listed in §3.
3. **What we did differently on paid days.** Each paid UTC day had enough rewarded **live** periods ending that day for the account total to reach $1. Three things put the paid days there:
   - We quoted **live table-tennis** (pool $17 over a period of about 20 minutes): **$1.28 per resting contract-hour**, against $0.028 for the pregame table-tennis we quoted after 25 Nov (46×).
   - We quoted **many live markets per UTC day**: 14 to 31 on 14, 15 and 18 Nov, against 1 to 9 after 25 Nov.
   - Our orders were **5 to 10 contracts** on 14 to 18 Nov, against 1 to 2 later.

   Order size was not the deciding factor. 26 Nov was paid at 1.2 to 1.7 contracts per order, because two live doubles periods ($0.59 and $0.30) ended that UTC day.
4. **Allocator.** `src/pmus_reward_adjusted.py` now groups by account and UTC period-end day, with no carry-over and an optional `accrued` base per group. The engine hook in `src/pmus_sports_two_sided.py` passes the period-end UTC day instead of the Eastern date. Both flags still default off; allocation is still reduce-only and every cap is unchanged. 14 tests are new or updated (§6).
5. **Scenarios (MODELED, §7).** Under the current caps only the **$1** size is admissible: the one-sided cap is $1, and $10 or $25 orders also break the $12 per-market cap. At $1 per order across about 26 live markets per UTC day:
   - Modeled reward: **$0.46 / $6.17 / $87** per day (low / mid / high).
   - Payable after the verified floor: **$0 / $6.17 / $87**.
   - Inventory cost: **$2.2 to $11.6 per day**.
   - Net at the mid case: **−$5.5 to +$4.0 per day**.

   Bigger sizes raise the modeled reward less than linearly (a larger share of the pool), and they raise inventory cost linearly. History is a warning: 14 to 18 Nov earned $15.75 of rewards against −$45.07 of trading, a net of −$29.32.

## 1. Data

- **Venue rows.** Every bot-era row is itemised: 116 rows dated 14 Nov to 30 Nov ET, plus 2 PENDING rows dated 1 Dec. They come from four sources:
  - the union of `REWARD_CHECK.rows_brief`;
  - `sports_reward_rows_paid_20261114_20261118.json` (branch `claude/runner-executor-verification-utzgrh`);
  - `account/reward_rows.csv` (`data/l5-sports-evidence`);
  - Railway `REWARD_CHECK` lines at 30 Nov 18:05Z, 2 Dec 01:47Z, 02:47Z and 14:56Z.

  These reconcile exactly with `by_status`. The 102 rows not itemised are the pre-bot September rows: 44 PAID ($7.04) and 58 SKIPPED ($3.47). 83 + 44 = 127 PAID and $18.06 + $7.04 = $25.10; 33 + 58 = 91 SKIPPED and $1.55 + $3.47 = $5.02.
- **Cash cross-check.** The credits match the PAID rows exactly:
  - the 14 to 16 Nov rows were credited $7.09 on 17 Nov, equal to the PAID rows of those ET days;
  - the 17 to 18 Nov rows were credited $8.66 on 19 Nov, equal to the PAID rows. The $0.49 SKIPPED on 17 Nov was **not** included.
- **Period times.** Each market's `gameStartTime` and `endDate` come from the public `GET /v1/market/slug/<slug>`; all 116 resolved.
- **Our activity.** ORDER/FILL logs for 14 to 18 Nov (9,279 orders), and campaign `orders.csv` for c07 to c14.
- **Programmes.** The venue catalogue of 21 Nov (`pmus_liquidity_programs_20261121.json`), the 27 Nov symbol reads, and the 1 to 2 Dec `REWARD_LEDGER` (`table_tennis_moneyline_{day_of,live}_20261018`, `atp_wta_moneyline_*`, `doubles_moneyline_*`, `nba_regular_moneyline_live_20261125`). Expired markets no longer resolve on `/v1/incentives`. For UTR, ITF, WTT, esports and CFB, the programme is inferred from the market family and the 21 Nov catalogue, and `rows_116.csv` marks those rows `programId_basis=inferred`.
- **Venue docs, read today.** `incentives/liquidity.md` says "Is there a minimum payout? Yes. Rewards under $1.00 are not paid out." It does not say what the $1 is aggregated over.

  The institutional earnings page adds: "A single market on a single date may return multiple rows — one per payout `status` (PAID, PENDING, SKIPPED)." That is consistent with payouts being decided below the row level: one row can contain periods that end on different UTC days.

  The FAQ and terms say nothing more about the minimum.

## 2. Grouping tests (all 116 rows with a final status)

A grouping predicts PAID for a row when its group sums to at least $1.00.

| Grouping | Groups | Rows misexplained |
|---|---|---|
| per row (market × ET date) | 116 | 80 (every PAID row under $1) |
| per market, lifetime | 116 | 80 |
| account × ET date | 12 | 12 (on 16, 17, 25 and 26 Nov) |
| programme × ET date | 34 | 46 |
| programme × period × ET date | 36 | 46 |
| programme × UTC period-end date | 33 | 46 |
| account × payout batch (the four resolution batches) | 4 | 33 (the 1 to 2 Dec batch summed $2.03 and was split) |
| programme × payout batch | 21 | 51 |
| account × UTC date of our orders (accrual) | 13 | 6 (the 17 Nov tennis rows) |
| carry-over, account: sub-$1 accumulates until the total reaches $1 | – | 15 |
| carry-over, programme | – | 46 |
| **account × UTC period-end date** | **13** | **0** |

Boundary sensitivity: the day boundary was moved from −12 h to +12 h around 00:00Z in 15-minute steps. Only −15, 0 and +15 minutes give 0 errors. The same holds whether a day_of period's end is taken as event start or as settlement; our data cannot tell those two apart.

Day totals under the verified rule. "Live/rows" is how many of that day's rows were live periods.

| UTC day (period end) | Total | Venue status | Rows | Live/rows | Largest row | What was in it |
|---|---|---|---|---|---|---|
| 14 Nov | 2.76 | PAID | 14 | 14/14 | 1.72 (Dota 2 live) | CFB ×8, esports ×3, tennis |
| 15 Nov | 3.20 | PAID | 25 | 25/25 | 0.77 (table tennis live) | esports ×12, ATP ×6, table tennis ×3, CFB late games from 14 Nov ET |
| 16 Nov | 1.13 | PAID | 6 | 6/6 | 0.91 (CS2 live) | esports ×6 |
| 17 Nov | 0.49 | **SKIPPED** | 5 | 5/5 | 0.40 (Dota 2, ended 23:28Z) | esports ×3, NHL (16 Nov ET, ended 03:29Z 17 Nov), doubles |
| 18 Nov | 8.66 | PAID | 31 | 31/31 | 3.40 (table tennis live) | table tennis live ×14 ($7.98), plus the 17 Nov ET tennis that ended 00:25 to 03:48Z 18 Nov |
| 21 Nov | 0.04 | SKIPPED | 2 | 2/2 | 0.02 | Valorant |
| 22 Nov | 1.30 | PAID | 2 | 2/2 | 0.78 | Serie A live ×2 |
| 25 Nov | 0.15 | SKIPPED | 6 | 2/6 | 0.05 | UTR pregame ×4, UTR live, table tennis live (shyole $0.01) |
| 26 Nov | **1.01** | PAID | 5 | 3/5 | 0.59 (doubles live) | doubles live ×2 ($0.89), ATP live $0.01, table tennis day_of ×2 ($0.11) |
| 27 Nov | 0.44 | SKIPPED | 9 | 6/9 | 0.15 | doubles live ×6, table tennis day_of ×3 |
| 28 Nov | 0.30 | SKIPPED | 7 | 1/7 | 0.11 | table tennis day_of ×6, doubles live |
| 29 Nov | 0.01 | SKIPPED | 1 | 1/1 | 0.01 | NHL |
| 30 Nov | 0.12 | SKIPPED | 3 | 1/3 | 0.10 | table tennis day_of ×2, Serie A |

The rows that decide it:

- **17 Nov ET.** These rows were placed in the same minutes (23:09 to 23:40Z), yet they split:
  - SKIPPED: Dota 2 xe-ch (ended 23:28Z) and doubles barryingild (ended 23:31Z) joined the 17 Nov UTC group, which totalled $0.49.
  - PAID: ATP aidmch, edwwin, maxgur and zacvii, ITF vikmor and UTR gaskan ended 00:25 to 03:48Z on 18 Nov and joined the 18 Nov UTC group, which totalled $8.66.

  This also rules out accrual-day grouping.
- **25 to 26 Nov ET.**
  - PAID: jaskub (ended 02:02Z), delanedelane (03:21Z), slomyk (day_of to 03:45Z), tebyar (01:00Z) and alvesperez (21:48Z) all ended on 26 Nov UTC. Together they total exactly $1.01, across three programmes (ATP/WTA, doubles, table tennis). So the group is account-wide, not per programme.
  - SKIPPED: shyole and the UTR rows ended on 25 Nov UTC ($0.15). hnorom, kolval and paryur ended on 27 Nov UTC.
- **No carry-over.** 25 Nov ($0.15) was SKIPPED even though 26 Nov was paid the next day. 27 to 30 Nov sum to $0.87 across four days, and every day was SKIPPED. The 19 Nov credit of $8.66 excludes the $0.49 skipped on 17 Nov.

**Prediction for the 2 PENDING rows.** Both are on markets the owner traded by hand:

- `aec-cs2-nti-dnt-2026-12-01` ($0.02) ended 1 Dec 20:08Z, so it falls in the 1 Dec UTC group.
- `astatc-nba-atl-mia-…-pts-jaljoh-gte20` ($0.01) ended 2 Dec 02:59Z, so it falls in the 2 Dec UTC group.

Each group will be SKIPPED unless other rows ending that UTC day bring it to at least $1. The bot's ind-cle and min-por rows are modeled at about $1e-6, so both are expected SKIPPED.

## 3. 29 vs 31: rows that changed status

Baseline readings (`REWARD_CHECK.by_status`): 216 rows at 30 Nov 15:02Z, with `rows_brief` at 18:05Z. The 217th row was seen at 1 Dec 11:09Z and the 218th at 1 Dec 12:09Z. The status was still unchanged at 1 Dec 16:10Z; the batch had resolved by 2 Dec 01:47Z. The 219th and 220th rows were first seen between 2 Dec 05:56Z and 14:56Z.

**PENDING at baseline → PAID (5 rows, $1.01):**

- aec-atp-jaskub-carove-2026-11-25 ($0.01)
- aec-atpdb-delanedelane-falcksuarez-2026-11-25 ($0.59)
- aec-setkameua-slomyk-fasiva-2026-11-26 ($0.10)
- aec-setkameua-tebyar-paryur-2026-11-26 ($0.01)
- aec-atpdb-alvvalflores-alvesperez-2026-11-26 ($0.30)

**PENDING at baseline → SKIPPED (24 rows, $0.91):**

- 25 Nov ET:
  - shyole-tymole $0.01
  - utr boymel $0.02, dolhey $0.02, feragu $0.05, kawgab $0.01, measof $0.04
- 26 Nov ET: hnorom $0.01, kolval $0.04, paryur-stoole $0.02
- 27 Nov ET:
  - atpdb covatovoelzk $0.15, aregonreyvar $0.11, barcamforapa $0.08, fominkrutyk $0.05, kalendpereir $0.04, sakamosarsan $0.04
  - setkameua bokrom $0.02, hairus $0.04, kanden $0.04, lobval $0.06, makyar $0.01, masyev $0.02
  - wtadb brancaoz $0.01
- 29 Nov ET: nhl min-chi $0.01, setkamecz vanmir $0.01

**New after baseline, PENDING → SKIPPED (2 rows, $0.11):** aec-setkamecz-skyant-akoart-2026-11-30 ($0.10) and atc-sea-lec-ata-2026-11-30-ata ($0.01).

**New and still PENDING at 2 Dec 14:56Z (2 rows, $0.03):** aec-cs2-nti-dnt-2026-12-01 ($0.02) and astatc-nba-atl-mia-2026-12-01-pts-jaljoh-gte20 ($0.01).

Check: 122 + 5 = 127 PAID ($25.10); 65 + 26 = 91 SKIPPED ($5.02); 216 + 4 = 220 rows. Per-row coverage is complete for every row that changed; nothing is inferred.

## 4. Paid periods reconstructed (best days)

Per-row detail is in `rows_116.csv`. Some notes on the columns:

- Resting contract-minutes are approximate: each order is counted until its close if known, otherwise until our next order, capped at 10 minutes.
- Ticks from best are logged only from c13 onward, so they are unavailable for these days.
- Competing liquidity per period is not recorded before the `REWARD_LEDGER` (30 Nov onward), so the fresh read in §7 stands in for it.

| ET day | Market | Programme / period (pool, target) | Our orders, average size | Resting c-min (approx.) | Reward | $/100 c-min |
|---|---|---|---|---|---|---|
| 18 Nov | setkameua khevse-helval | table tennis live ($17, 4,800), 21 min | 4 orders, 5.0 | 25 | 3.40 PAID | 13.6 |
| 18 Nov | setkamemd ciumir-melvla | table tennis live, 11.5 min | 3, 5.0 | 18 | 1.88 PAID | 10.2 |
| 18 Nov | setkameua zhavit-sukiho | table tennis live, 15 min | 3, 4.8 | 12 | 0.74 PAID | 6.4 |
| 18 Nov | setkameua kotand-lipole | table tennis live | 3, 5.0 | 6 | 0.47 PAID | 7.4 |
| 18 Nov | wtt ricwal-joesey | table tennis live (inferred), 65 min | 13, 4.7 | 77 | 0.43 PAID | 0.56 |
| 15 Nov | setkameua skhser-konvas | table tennis live, 33 min | 22, 1.0 | 20 | 0.77 PAID | 3.8 |
| 16 Nov | cs2 ep-ytigeres | esports live ($80, 7,500, inferred) | 68, 1.0 | 46 | 0.91 PAID | 2.0 |
| 14 Nov | dota2 tsea-all | esports live (inferred) | 12, 10.0 | 141 | 1.72 PAID | 1.2 |
| 26 Nov UTC | atpdb delanedelane | doubles live ($70, 4,000) plus pregame | 55, 1.2 | 110 | 0.59 PAID | 0.54 |
| 26 Nov UTC | atpdb alvesperez | doubles live | 34, 1.65 | 38 | 0.30 PAID | 0.80 |
| 30 Nov | setkamecz skyant-akoart | table tennis **day_of** ($5, 3,200), ticks from best median 0 | 45, 3.6 | 386 | 0.10 SKIPPED | 0.026 |
| 30 Nov | setkamecz vanmir-dvoada | table tennis **day_of**, ticks from best median 1 | 89, 1.8 | 276 | 0.01 SKIPPED | 0.004 |
| 29 Nov | nhl min-chi | NHL live ($350, 8,000) | 90, 1.4 | 192 | 0.01 SKIPPED | 0.005 |

History of reward per resting contract-hour by programme (venue $, PAID and SKIPPED, divided by our approximate resting contract-hours):

| Programme / period | $ per resting contract-hour |
|---|---|
| table tennis live | **1.28** (18 markets) |
| doubles live | 0.24 |
| esports live | 0.068 |
| CFB live | 0.057 |
| ATP/WTA live | 0.041 |
| UTR day_of | 0.035 |
| table tennis day_of | **0.028** |
| ITF live | 0.007 |
| NHL live | 0.005 |
| NBA moneyline live (`REWARD_LEDGER`, MODELED) | about 1e-6 |

## 5. PAID vs SKIPPED, and what we did differently

| Dimension | PAID rows (79 with orders) | SKIPPED rows (31 with orders) |
|---|---|---|
| Live periods | 97% | 52% (table-tennis and UTR pregame dominate) |
| Median pool rate of the period | $0.65/min | $0.40/min (day_of only: $0.014 to $0.028/min) |
| Median order size | 1.75 | 1.33 |
| Median resting c-min per row | 39 | 35 |
| Median $ per 100 c-min | 0.090 | 0.075 |
| Mean $ per row | 0.21 | 0.05 |
| Rewarded live periods ending that UTC day | 2 to 31 (14, 15, 18 Nov: 14 to 31; 22 Nov: two Serie A live rows, $1.30) | 1 to 6 |
| Largest row of the day | ≥ $0.59 on every paid day | ≤ $0.40 on every skipped day |

What we were doing differently when rewards were paid:

1. **We quoted live periods with rich pools, live table tennis above all.** Its pool is $17 for a period of about 20 minutes, so $0.5 to $1.5 a minute against a thin book. Five-contract orders at the touch for 2 to 4 minutes earned $0.37 to $3.40 per market.

   From 25 Nov the bot quoted table tennis almost only pregame (`phase=pregame`, the day_of programme: $5 over 6 hours, $0.014 a minute). That earns 46× less per resting contract-hour. The one live table-tennis market after 25 Nov was shyole: 1-contract orders for about 23 contract-minutes, $0.01.
2. **We quoted breadth inside one UTC day.** 14 to 31 rewarded live markets ended on each of 14, 15 and 18 Nov. After 25 Nov it was 1 to 9 per day, and mostly pregame.
3. **We used larger clips.** Orders were 5 to 10 contracts on 14 to 18 Nov, against 1 to 2 from 25 Nov. Size helps (the score is linear in size), but it was not necessary. 26 Nov cleared $1 at 1.2 to 1.7 contracts per order, because two live doubles periods (pool $70, target 4,000) ended that UTC day.
4. **Not a factor:** cancelled games, a new rule, the programme's target, or carry-over. The skipped bot markets settled normally. The rule did not change: 25 to 30 Nov follow it exactly, as do 14 to 18 Nov.

So **2-contract orders can earn payable rewards**. On the verified rule, payment depends on the **account's UTC-day total** reaching $1, not on any one order or market. What gets there is quoting rich live periods, above all live table tennis and live doubles, near the touch, across enough markets that end on the same UTC day.

## 6. Allocator change (default off)

`src/pmus_reward_adjusted.py`:

- `GROUP_SCOPE` takes its value from `PMUS_REWARD_ADJ_GROUP_SCOPE`:
  - `account_utc_period_end` is the default and the verified rule.
  - `programme_period_et` is the old advisory default, kept only for comparison.
  - Any unknown value falls back to the verified rule.
- `period_end_ts(period, now, event_start)` gives the end of each period type:
  - day_of ends at event start;
  - live ends at event start (or now) plus the paced length, and never earlier than now;
  - early ends at event start minus 6 h;
  - daily ends at the next Eastern midnight.
- `payout_day(...)` returns the UTC date of that end time. `group_key()` returns `account|<UTC date>`, so every programme pools.
- `apply_floor(..., accrued=None)` takes an optional MODELED amount per group, already accrued by periods outside `rows`. It counts toward the group total only, never toward a row. Each group stands alone: there is no carry-over.

`src/pmus_sports_two_sided.py` `rwadj_row`:

- It passes `day=RWA.payout_day(per, now_t, programme eventStartTime, eastern_date)` instead of the Eastern date.
- Nothing else changed. `RANK` and `ALLOC` still default to off, allocation stays reduce-only, and every cap is unchanged.

Tests (`tests/test_pmus_reward_adjusted.py`, 38 pass):

- updated: same-day pooling across programmes and periods; a different UTC day does not pool;
- new: the default scope is the verified one; period end by period type; the 17 Nov split (Dota 23:28Z vs tennis after 00:00Z); every historical UTC-day group reproduces PAID or SKIPPED; no carry-over (25 to 30 Nov); the `accrued` base counts toward the group only; the legacy scope; the engine row groups by UTC period-end (and by programme | period | ET date under the legacy scope).

## 7. Scenarios: $1 / $2 / $5 / $10 / $25 per resting order (MODELED)

### Method

- **Reward per market-period** = pool × presence × ½ × Σ over sides of q / (q + S_side) × calibration.
  - q is contracts per side, assuming price ≈ 0.50.
  - S_side is the competing score per side from a **fresh public-book read** (2 Dec 15:43Z, pregame), taken as p25 / median / p75 across 3 live-slate markets per family. For NBA it is the `REWARD_LEDGER` competing score.
  - Calibration is the venue amount divided by the same formula, over every historical row of that programme:

    | Programme / period | Calibration p25 / median / p75 |
    |---|---|
    | table tennis live | 0.03 / 0.25 / 1.04 |
    | table tennis day_of | 0.61 / 0.86 / 1.04 |
    | doubles live | 0.23 / 1.50 / 3.06 |
    | ATP/WTA live | 1.29 / 1.94 / 5.05 |
    | esports live | 0.19 / 0.74 / 2.47 |

- **Low, mid and high** are (S p75, calibration p25), (median, median) and (S p25, calibration p75).
- **Presence** is 0.25 of the period at the touch on both sides. This is historical-like: 18 Nov table tennis was 5 to 45%.
- **Markets per UTC day** are what we historically quoted: table tennis 8, doubles 6, ATP/WTA 6, esports 6.
- **The payout floor is the verified rule.** The account's UTC-day total must reach $1, and programmes pool.
- **Inventory cost** = fills × 0.5c (low, the 30 s markout) to 1.7c (high, the 300 s markout), plus 27% (the historical share of markets left one-sided) × q × 29c (settled residual).
  - Fills = historical filled contracts per resting contract-hour × 2q × hours: table tennis live 21, ATP 17, doubles 6.1, esports 4.7, NBA 6.2.
  - Our resting hours are undercounted, so these fill rates lean high.

### Admissibility under the current caps

- **$1:** fits every cap.
- **$2 and $5:** one fill breaks the $1 one-sided residual cap.
- **$10 and $25:** both legs also exceed the $12 per-market cap.

Raising any cap is the owner's decision. It is not assumed.

### Portfolio: table tennis live, doubles live, esports live and ATP/WTA live

About 26 markets per UTC day, presence 0.25.

| $ per order | Contracts per side | Cap-compliant | Modeled reward $/day (low / mid / high) | Payable after floor | Inventory cost $/day | Net at mid reward |
|---|---|---|---|---|---|---|
| 1 | 2 | yes | 0.46 / 6.17 / 86.8 | 0 / 6.17 / 86.8 | 2.2 to 11.6 | −5.5 to +4.0 |
| 2 | 4 | no (one-sided cap) | 0.90 / 11.4 / 148 | 0 / 11.4 / 148 | 4.4 to 23.3 | −11.9 to +6.9 |
| 5 | 10 | no (one-sided cap) | 2.18 / 24.4 / 270 | 2.18 / 24.4 / 270 | 11.1 to 58.1 | −33.7 to +13.3 |
| 10 | 20 | no (one-sided and per-market) | 4.16 / 42.3 / 384 | same | 22.2 to 116 | −74 to +20 |
| 25 | 50 | no (one-sided and per-market) | 9.6 / 83.3 / 532 | same | 56 to 291 | −207 to +28 |

### Per programme, mid case, $1 per order

| Programme | Reward $/day (low / mid / high) | Inventory $/day | Notes |
|---|---|---|---|
| table tennis live | 0.08 / 2.13 / 18.5 | 0.3 to 2.3 | the richest pool per minute; fills 21/c-h |
| doubles live | 0.13 / 2.76 / 38 | 0.3 to 2.0 | the fresh book is thin pregame; the high case is not credible live |
| esports live | 0.11 / 0.94 / 28.8 | 0.3 to 2.1 | |
| ATP/WTA live | 0.14 / 0.34 / 1.4 | 1.3 to 5.3 | deep book (S ≈ 3,100 per side); not worth it at this size |
| table tennis day_of | 0.43 / 2.17 / 5.5 | 0.5 to 2.8 | assumes 0.25 × 6 h at the touch; history at about 9% presence was $0.03 per market |
| NBA moneyline live | about 0.0001 | 0.4 to 2.1 | about 178,000 competing per side; unpayable at any size here |

### History-anchored check (linear in size, an upper bound for larger sizes)

Historical $ per resting contract-hour × 2q × 0.25 × period × markets gives **$7.5 per day at $1** (table tennis live $3.6, doubles $2.4, esports $0.95, ATP $0.6), $15 at $2, $38 at $5, $75 at $10 and $188 at $25. This uses rates measured against the competition of 14 to 30 Nov, and it ignores share saturation. It is consistent with the mid case at $1 and too high for the larger sizes.

### Uncertainty and caveats

- The competition read is a **pregame snapshot**. Live books are what pay, and they differ. The calibration spread, roughly 10×, is the honest error bar.
- Presence of 0.25 is an assumption. 1.0 (resting at the touch for the whole period) scales the reward about 4× and the fills 4×.
- Fills are assumed linear in size and are an upper bound. A larger order that fills consumes the $1 residual cap at once.
- Trading P&L in these markets has been negative: settled table-tennis (setkameua) −$15.37; 14 to 18 Nov trading −$45.07 against +$15.75 of rewards. Rewards never make a negative-edge trade acceptable, and they are reported separately from it.

## 8. What would raise confidence further

- Re-check the prediction for the 2 PENDING 1 Dec rows (§2) when they resolve.
- On the next day with rewarded live periods, project the UTC-day total live (the allocator now groups this way). Confirm PAID if it is ≥ $1 and SKIPPED if it is < $1, especially on a day where the ET-date and UTC-date totals fall on opposite sides of $1.
- Record competing score per live period (the `REWARD_LEDGER` does this for programmes the bot quotes) for live table tennis and live doubles, to replace the pregame snapshot in §7.
