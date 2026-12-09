# MIN–POR 2026-12-02 — selective-taker counterfactual (read-only)

Market `aec-nba-min-por-2026-12-01` (YES = Timberwolves, NO = Trail Blazers), live maker run
2026-12-02 04:13–06:05Z, service `pmus-spring-l5-probe`, deployment `54557d4e`, release `a2290e996`.
Settled YES = 1 (SETTLEMENT_RECORDED 06:37:18Z).

This is a READ-ONLY analysis. No taker order was enabled, nothing was deployed, restarted, or changed,
and no Railway variables were listed. No volume was read and no fork/exec was started. Only Railway
**logs** and repo files were read. It reuses the existing raw-log reconstruction
(`MINPOR_20261202_RECONSTRUCTION.md`, branch `dev/l5-avgdown-gate` @ fee5edd0d; scratchpad `minpor/raw.jsonl`).

## Verdict

**The selective-taker P&L cannot be computed for this window.** No ask-side depth with sizes was
recorded anywhere in the logs for this slug. As a result, **0 of 443** evaluation points are evaluable
under the stated rule (fair age ≤ 5 s AND an ask book with sizes within 2 s). As task step 5 requires,
no counterfactual P&L is reported. Below is a **price-only, size-unevaluable** top-of-book EV
distribution.

The price-only evidence also argues against a selective-taker edge in this game:

- There were 83 fresh-fair points before the cutoff. Of these, only **3** show conservative-fair EV > 0
  (one NO crossing at 05:03:21, two at 05:45:54), using the documented 0.0695 fee and A = 0.
- All 3 are `jump_pause` book-jump rows where the fair is 4.4–4.6 s old.
- In every one of the 3, the next LIVE_FAIR line (2.7–6.4 s later) is `live_fair_disagree`, and the
  intl source has already moved toward the PMUS book. On the immediately following intl mid, the
  crossing is negative.
- The maker run's own 05:45:57 NO fills at 0.68–0.70 are the same adverse-selection event, from the
  other side.

## 1. Ask-depth sources: OBSERVED

| source (service id) | in window? | carries this slug? | ask levels WITH sizes? | cadence / clock | usable |
|---|---|---|---|---|---|
| `pmus-spring-l5-probe` bot log (d84d9a68) | yes | yes | **no**. BEST_BID_QUOTE / jump_pause / XV_PAPER_ENTRY / FILL_MARKOUT give bid/ask **prices only**. REWARD_LEDGER carries `avg_competing_depth_ex_own_both_sides` (a period average over both sides, not a time-stamped per-level ask book). No `ask_qty`/`offers` lines anywhere in 04:10–06:10 (filtered log search). | BEST_BID_QUOTE median gap 11.1 s (p90 49.6 s, max 1244 s). `t` = bot wall clock at decision; Railway ingest lags it by up to ~7 s. | no |
| `pmus-ws-evidence-recorder` (71b6ea99-ea6a-4b20-9602-fa873721ed35) | yes, running | **no**. `subscribed_markets: 2` throughout (checked at 04:23, 05:23, 06:07–06:09); only `cpc-btc-updown-15m-*` windows. A filter for `min-por` and `aec-` over 04:00–06:10 returns 0 lines. | It emits PMUS_LADDER_ROWS (4 bid + 4 ask levels with qty) and PMUS_BOOK_ROWS, but only for its BTC15m subscriptions. | rows carry local receipt epoch `t`, and trades also carry venue `trade_time` | no (not subscribed) |
| `pmus-sports-forward-collector` (3ef72cbf) | yes | **yes, it polled the slug**: PMUS_SPORTS_L5_DECISION `last_observation_age_s` ≈ 2.5, PMUS_STATUS `ask_side_served_pct: 100.0` | **Logs: no.** It logs only PMUS_STATUS / PMUS_SPORTS_L5_DECISION / PMUS_INCENTIVE_STATUS summaries. Per code (`src/pmus_sports_collector.py::bbo_book_row`), its **volume** JSONL (`/state/pmus-sports/raw/pmus_20261202.jsonl`, default root) stores `bid`, `ask`, `bid_touch_qty`, `ask_touch_qty`, **level 1 only**. | ~5 s poll. `t` = collector receipt time after two separate GETs (bbo, book), so BBO and touch qty are not atomic. Not clock-aligned with the bot beyond both being UTC wall clocks. | **NOT READ** (volume; no fork/exec). Even if read, it gives touch size only (no walk), and a ±2 s match is limited by the 5 s cadence. |
| `l5-pmus-observer`, `pmus-shadow-breadth`, `pmus-q1-executor`, `l5-live-habitat` | deployments SKIPPED / no lines | no | no | — | no |
| `l5-recorder` (c23c1d4a) | yes | lists `nba-min-por` as an intl-market matching count only | no | ~30 min slices | no |
| `l5-pmus-live` (87f1834e) | yes | only as `markets_with_exposure` in L5_ARM_SWITCH_READINESS (HB-labelled lines skipped, not printed) | no | — | no |
| `pmus-readonly-recovery`, `l5-book-shadow` | no lines / no deployment | no | no | — | no |

Conclusion: **no log source has time-synchronised ask levels with sizes for this slug in the window.**
The only potential source is the forward collector's volume, which holds level-1 touch qty at about
5 s cadence. It was not read.

## 2. Fair value and evaluability: OBSERVED inputs, rule as specified

- LIVE_FAIR lines: 278 in total, 244 `ok` (all `live:intl`, mostly kalshi-confirmed), 31 `live_fair_disagree`,
  3 `no_fresh_source`. They are logged about every 33 s (median gap 33.0 s, max 84 s), not on every fair update.
- Fair age at an evaluation point = `by_source.intl.age_s` at the latest prior LIVE_FAIR line + the time
  elapsed since that line. BEST_BID_QUOTE `admission.*.fair` has no age field, so it was not used.
- Evaluation points = every logged BBO observation for the slug between 04:13 and 06:05:59Z
  (BEST_BID_QUOTE 266, jump_pause.new 144, XV_PAPER_ENTRY.pm 33) = **443**.

| label | count | breakdown |
|---|---|---|
| EVALUABLE | **0** | — |
| UNEVALUABLE: no depth (fair fresh ≤ 5 s) | 84 | 83 before the 06:01 cutoff |
| UNEVALUABLE: both (no depth + stale/unknown fair) | 359 | fair > 5 s old: 268; prior LIVE_FAIR `disagree`: 90; `no_fresh_source`: 1 |
| UNEVALUABLE: stale fair only | 0 | (depth is missing at every point) |

## 3. Fees: documented vs bot

- **Documented (used as primary):** `docs.polymarket.us/fees`, captured in
  `data/pmus_crypto_rewards_20261128/venue_docs/fees.md`. API takers pay a flat Θ = **0.0695**;
  fee = Θ·C·p·(1−p), banker's-rounded to the cent per fill. The page says "On small trades … the fee can round down to $0.00."
  `src/pmus_fees.py` agrees (THETA_FROM 0.0695).
- **Bot / sensitivity:** `PMUS_TWO_SIDED_TAKER_FEE_RATE` default **0.095** (`src/pmus_sports_two_sided.py:207`,
  the "Tier 1" note from 2026-11-14; `exit.taker_fee_rate` at boot). Per the captured docs this coefficient is stale for API traders.
- **The 70% API taker rebate (through 2026-12-31) is NOT counted.** It is not credited or source-accounted
  for this account, consistent with CLAUDE.md.
- **Rounding effect (ASSUMED applicable):** at a 0.2-contract clip, the cent-rounded charge is **$0.00 at every
  price** for both Θ values (max raw value 0.0695·0.2·0.25 = $0.0035, or $0.00475 at Θ = 0.095). EVs below use the **unrounded**
  per-contract fee, which is conservative. A "fee = 0" column is reported as the venue-rounding sensitivity.

## 4. Price-only top-of-book EV per contract: SIMULATED, **price-only, size unevaluable**

EV = fair_side − ask_side − Θ·a·(1−a) − A, at the 83 fresh-fair points before 06:01Z.
YES: ask = YES ask, conservative fair = `lo`. NO: ask = 1 − YES bid, conservative fair = 1 − `hi`. Mid sensitivity = p / 1−p.
Full grid: `minpor/taker/priceonly_ev_distribution.csv`.

| side | Θ | A | fair | n>0 / 83 | median | max |
|---|---|---|---|---|---|---|
| YES | 0.0695 | 0.00 | cons (lo) | 0 | −0.0416 | −0.0015 |
| YES | 0.0695 | 0.00 | mid | 4 | −0.0220 | +0.0185 |
| YES | 0.0695 | 0.01 | cons | 0 | −0.0516 | −0.0115 |
| YES | 0.0695 | 0.02 | cons | 0 | −0.0616 | −0.0215 |
| NO | 0.0695 | 0.00 | cons (1−hi) | 3 | −0.0410 | +0.0291 |
| NO | 0.0695 | 0.00 | mid | 6 | −0.0217 | +0.0396 |
| NO | 0.0695 | 0.01 | cons | 1 | −0.0510 | +0.0191 |
| NO | 0.0695 | 0.02 | cons | 1 | −0.0610 | +0.0091 |
| YES | 0.095 | 0.00 | cons | 0 | −0.0477 | −0.0076 |
| NO | 0.095 | 0.00 | cons | 3 | −0.0469 | +0.0235 |
| YES / NO | fee 0 (cent-rounded clip) | 0.00 | cons | 4 / 6 | −0.025 / −0.025 | +0.015 / +0.044 |

The typical crossing costs about 4 c/contract against the conservative fair. A taker is paying the spread plus the
fair band's half-width.

### Positive price-only crossings and their ex-post check (OBSERVED follow-up)

These are the crossings with conservative-fair EV > 0 (Θ = 0.0695, A = 0). Size is unevaluable for all of them.

| t (Z) | side @ px | BBO src | fair age | EV cons A0 / A1 / A2 | next LIVE_FAIR | EV vs next intl mid |
|---|---|---|---|---|---|---|
| 05:03:21.078 | NO @ 0.53 | jump_pause.new | 4.40 s | +0.0077 / −0.0023 / −0.0123 | +6.4 s: `disagree`, intl 0.475 vs kalshi 0.425 | NO fair 0.525 → −0.005 before fee |
| 05:45:54.860 | NO @ 0.69 | jump_pause.new | 4.52 s | +0.0096 / −0.0004 / −0.0104 | +2.8 s: `disagree`, intl 0.335 vs kalshi 0.275 | NO fair 0.665 → −0.025 |
| 05:45:54.954 | NO @ 0.67 | jump_pause.new | 4.62 s | +0.0291 / +0.0191 / +0.0091 | +2.7 s: same | −0.005 |

Another 7 points are positive only against the **mid** fair. Of those, 2 are positive on the next fair line
(04:26:26 YES @ 0.28 +0.005; 05:39:48 YES @ 0.39 +0.065, with the next LF 29 s later). The rest are negative
(`minpor/taker/priceonly_positive_followup.csv`).

Interpretation (ASSUMED / inferential): every conservative-positive crossing is a stale-fair artefact. The PMUS
book jumped first, and the logged fair caught up within seconds and then flagged source disagreement. A 5 s fair-age
gate is too loose for taking during book jumps. A rule that admitted these crossings would have bought NO into the
same YES run that adversely filled the maker's NO bids at 05:45:57 (fills at 0.69 / 0.68 / 0.70).

## 5. Counterfactual P&L: NOT COMPUTED

Depth is unavailable, so the following are **not** produced, as task step 5 requires:
- selective-taker settled P&L, pair/residual split, take count, contracts per side, max worst-case exposure;
- the combined maker + taker variant. It also could not be simulated without changing the maker's inventory path,
  because a take would alter later maker admission and pairing decisions, which would mean inventing maker fills.

If the 3 conservative-positive crossings were filled at 0.2 contracts each (pure illustration: size is ASSUMED, not
observed), all would be NO legs. With YES = 1 they settle to 0, a loss of about 0.2·(0.53 + 0.69 + 0.67) ≈ **−$0.38**
before fees. This sketch is **not** a counterfactual result.

Actual maker result for reference (OBSERVED, settled): **−$0.668** (pairs +$0.0506, residual −$0.7186), 20 maker fills.
Rewards paid: $0.

## 6. Data needed to evaluate a selective-taker policy

1. **Per-quote ask and bid ladders with sizes for the traded slug**, time-aligned with the decision clock. The simplest
   route is to log the bot's own WS book (top 3–5 levels with qty, both sides) on every BEST_BID_QUOTE / jump_pause /
   LIVE_FAIR line, or at least at ≥1 Hz. Alternatively, have `pmus-ws-evidence-recorder` subscribe to the live
   execution slug: it already emits PMUS_LADDER_ROWS with qty, but it is pinned to 2 BTC15m windows.
2. **Book timestamps**: venue sequence/time plus local receipt time for each book row. Without them, the bot's `t`
   is only decision time; ws_stale events and FILL_MARKOUT `book_before.age_s` up to ~5 s show the book can lag.
3. **Continuous fair with age**: the LIVE_FAIR value and per-source age on every evaluation, or every fair update.
   The current ~33 s periodic line leaves 268/443 points stale.
4. **Taker fill evidence**: the commission actually charged on tiny clips (to confirm cent rounding to $0) and
   whether the 70% API taker rebate is credited to this account.
5. **Multiple games.** This is one game, so any EV result has wide uncertainty.

Short-term alternative: read `/state/pmus-sports/raw/pmus_20261202.jsonl` from the forward collector, which needs
an explicitly approved read-only volume read. It would give level-1 touch size about every 5 s. That is enough to check
whether ≥ 0.2 contracts were displayed at the touch for the 3 crossings above, but not enough to walk the book.

## Confidence limits

- One game, one market. There were 83 fresh-fair points and only 3 conservative-positive crossings, all clustered in two jump events.
- Depth: absent. Every size, fill, and P&L statement would be ASSUMED.
- BBO staleness: BBO prices are from the bot's log lines, and the book's own age is not logged except in markouts.
- Fair: one source (intl, kalshi-confirmed or not). lo/hi is a ±~0.02 band. Fair between LIVE_FAIR lines is unobserved.
- Fee: Θ 0.0695 (documented) vs 0.095 (bot default), and unrounded vs cent-rounded (= $0 at 0.2 clip). Fee choice moves
  EV by ≤ 0.6 c/contract, which does not change any sign conclusion except at the margin.

## Labels

- **OBSERVED:** log contents, source inventory, LIVE_FAIR and BBO values, maker result.
- **SIMULATED:** price-only EV per contract.
- **ASSUMED:** fee rounding applies per fill to taker clips; adverse-selection allowance A; any size.
- **Not realized:** none of the taker figures are realized; nothing was submitted or filled.

Artifacts (scratchpad `minpor/taker/`): `points.csv` (443 points with labels and EV columns),
`priceonly_ev_distribution.csv`, `priceonly_positive_crossings.csv`, `priceonly_positive_followup.csv`.
Script: `minpor/scripts/taker_priceonly.py`.
