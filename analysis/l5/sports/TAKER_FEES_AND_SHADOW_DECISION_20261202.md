# Taker fees (corrected, verified where possible) and a shadow maker/taker decision — 2 Dec 2026

Branch `dev/l5-maker-taker`, based on `dev/l5-avgdown-gate` @ `e4df6c228`.
This is development only. Nothing was deployed. No Railway setting was changed and no variable was listed.
No order was sent, and no taker path was enabled.
Railway was read for **logs only**, from the bot service (`d84d9a68`), plus one filtered read of the ledger service (`87f1834e`).
- That one read excluded `L5_LIVE_HB` lines, but it returned a fragment of a long status line.
- Only the type and time of one `transfers.rows` entry are used from it.
- The fragment was not saved, and it is not reproduced here.

## Summary

| Question | Answer | Status |
|---|---|---|
| Which taker coefficient applies to our API orders today? | **0.0695** flat, with no volume tiers, from 12:01 AM ET on 2026-11-21 | DOCUMENTED (venue page captured 2026-11-28). No account fill since that date to confirm it. |
| What was the bot configured with? | 0.095, the 2026-11-14 bottom tier, rounded **up** to the cent | Stale for API orders after 2026-11-21. Round-up was never the venue rule. |
| What did the venue charge on our taker fills? | **$4.36**, summed over the 184 taker fills of 14–15 Nov (212.85 contracts, $105.98 notional) | VERIFIED as an aggregate (ACCOUNT_AUDIT `5_fees_charged_usd`). No per-fill commission is in any log. |
| Which coefficient matches that charge? | The aggregate is consistent with Θ ≈ 0.085–0.095 under per-fill banker's rounding. It rules out 0.0695 ($3.89), 0.11 ($5.88) and round-up at 0.095 ($6.08). | PARTIALLY VERIFIED (aggregate only) |
| How are fees rounded? | Banker's rounding to the cent, per fill. An order's fills never total more than the banker's rounding of its cumulative exact fee. Small fills are charged $0.00. | DOCUMENTED. All 99 published 100-lot rows reproduce exactly (`tests/test_pmus_fees.py`). Per-fill $0.00 on our account is NOT observed (no per-fill commission data). |
| What is the 70% API taker rebate? | Program terms only: 70% of API taker fees, paid weekly, 2026-11-21 to 2026-12-31 | DOCUMENTED. **Not counted** anywhere. |
| Has any rebate been credited? | One `activity_type_taker_fee_rebate` row at **2026-11-26T14:18:29Z**. Its amount is not in any log readable here. ACCOUNT_AUDIT `5_rebates_credited_usd` = **0**; that field counts maker credits on fills, not this row. | Timing OBSERVED; amount NOT VERIFIED; source NOT IDENTIFIED (see §1.4) |
| Maker rebate | Audit: $0 credited on our fills. Current page: maker Tier 1 (< $10M) has no rebate. | OBSERVED. `pmus_fees.maker_rebate` (θ 0.0125) is stale versus the current page. Flagged, not changed (§1.5). |

## 1. Fees

### 1.1 Sources

- **Venue page** `docs.polymarket.us/fees`, captured in `data/pmus_crypto_rewards_20261128/venue_docs/fees.md`:
  - From 12:01 AM ET on Saturday 2026-11-21, *all taker trades placed through the API* pay `0.0695 × C × p × (1 − p)` *no matter your recent volume*, and receive a 70% rebate on those fees. The program runs through 2026-12-31 and is paid weekly.
  - App/web takers are tiered: Tier 1 (< $10k) 0.11, Tier 2 0.10, Tier 3 0.09, Tier 4 0.0695.
  - "All fees and rebates are rounded to the nearest $0.01 using banker's rounding". When an aggressive order fills against several resting orders, "each fill is charged its banker's-rounded fee, adjusted so that the total … never exceeds the banker's rounding of the cumulative exact fee. The adjustment can only reduce a fill's charge."
  - Maker rebates are tiered by maker volume. Tier 1 (< $10M) receives no rebate.
- **Bot configuration** before this branch: `PMUS_TWO_SIDED_TAKER_FEE_RATE` default `0.095` (the 2026-11-14 tier note), shown at boot as `exit.taker_fee_rate`. The bot rounded **up** to the cent. The same 0.095 / round-up appeared in `pmus_sports_recovery.py` and `pmus_sports_xv.py`, and 0.095 in `pmus_sports_combo_study.py`.

### 1.2 Every taker fill we can find (OBSERVED from bot logs)

- **Sources**: ORDER lines with `stage=two_sided_exit` (the only stage sent with `post_only=False`), joined to FILL lines by `order_id`.
- **Window searched**: 2026-11-10 → now. Two further searches found no non-post-only preview or send after 2026-11-15T18:23Z and none outside `two_sided_exit`.
- **Result**:
  - 181 taker orders (2026-11-14T18:52Z → 2026-11-15T18:23Z), 180 with fills, 184 fill rows.
  - Total: 212.85 contracts, $105.98 notional, prices 0.255–0.74.
  - Sizes: 134 fills of exactly 1, 42 below 1, 8 above 1.
- **Per-fill table**: `analysis/l5/sports/taker_fills_20261114_15_vs_formula.csv`. It gives fill price/qty, order limit, and the formula value and charge under each candidate coefficient.

Charged versus formula, summed over these fills:

| Hypothesis | Per-fill charge (Σ) | Per-order cap rule (Σ) | Exact (unrounded) |
|---|---|---|---|
| **Venue actually charged** (ACCOUNT_AUDIT `5_fees_charged_usd`, since 2026-11-14T15:30Z, our markets) | **$4.36** | | |
| Θ 0.0695, banker's | $3.89 | $3.90 | $3.566 |
| Θ 0.085, banker's | $4.28 | $4.28 | $4.361 |
| Θ 0.09, banker's | $4.35 | $4.35 | $4.618 |
| Θ 0.095, banker's | $4.45 | $4.45 | $4.875 |
| Θ 0.095, **round up** (the bot's old model) | $6.08 | | |
| Θ 0.10, banker's | $4.52 | | |
| Θ 0.11, banker's | $5.88 | | |

**Reading:**
- The venue's total rules out 0.0695, the 0.11 app tier, and round-up at 0.095.
- The total is consistent with a 0.085–0.095 coefficient under banker's rounding.
- That fits the 2026-11-14 tiered schedule that applied to API orders before the 21 Nov flat program.
- An aggregate cannot pin the coefficient exactly, for three reasons:
  1. A FILL log row may merge several venue fills, and the per-fill rule only lowers the sum.
  2. The audit counts commission on every row in our markets, including any maker-side commission (none observed).
  3. The sum is not monotone in Θ, because 23 of the 184 fills round to $0.00 at every candidate coefficient.

**Not verifiable from logs**: the per-fill `commissionNotionalCollected`.
- The bot logs only the aggregate.
- The PMUS_MICRO_PREVIEW lines for these orders show `commissionsBasisPoints=0; makerCommissionsBasisPoints=0; commissionNotionalTotalCollected=0.0000`. Those are **pre-trade previews**, so they carry no information about the charge.
- The only per-fill evidence of "$0.00 on a small fill" is the venue's own statement and the 99-row table. The account's fills since 2026-11-21 are all maker, so there is no fill at the 0.0695 API rate to check against.

### 1.3 Fills before 2026-11-14

The bot logs searched (from 2026-11-10) hold no taker send before 2026-11-14T18:52Z.

Earlier programme history (September L5 probes) is documented as maker-only (`CAMPAIGN_HALT_2026-09-10T0447Z`: taker_fills 0). Taker activity of the separate L5 live service is not visible without reading its heartbeat, which was not done.

### 1.4 Rebate credits

- **One row of type `activity_type_taker_fee_rebate`** at **2026-11-26T14:18:29Z** (OBSERVED in the ledger service's `transfers.rows`, type and time only).
  - Its amount is not exposed in any log line read.
  - It falls on the program's weekly cadence after 2026-11-21.
  - The bot sent **no** taker order after 2026-11-15, so this credit does not come from the sports bot's API taker fees in the program window.
  - Its source is NOT IDENTIFIED. Candidates: the L5 live service, a different week, or a manual trade. Manual trades are app/web, so they would fall outside the API program.
- **ACCOUNT_AUDIT `5_rebates_credited_usd` = 0.** This field counts only negative commission on our own fills (maker credits). It does not see account-level rebate rows.
- **To verify the amount**, read `/v1/portfolio/activities` (type `ACTIVITY_TYPE_TAKER_FEE_REBATE`) read-only, and log the amount and period. Not done here, because no venue call was made.

### 1.5 Not changed, flagged

- `pmus_fees.maker_rebate` still uses θ 0.0125. The current page gives maker Tier 1 (< $10M) **no rebate** and Tier 4 θ 0.0104. The audit has credited $0. No taker decision nets this value, and `l5_live_execution` reports it on a separate line. It is left unchanged pending a separate decision.
- **Frozen or pre-registered modules keep their own constants**, because changing them would break their pinned evidence:
  - `l5_faithful_translation.py` and `l5_execution_translations.py` are hash-pinned by `l5_session_integrity.FROZEN`; editing them halts sessions with FROZEN_RULE_CHANGED. They call `pmus_fees.taker_fee`, which is now 0.0695 per contract, unrounded.
  - `l5_cross_shadow.py` and `pmus_universe_cross_shadow` (0.06, pre-registered 2026-09-13, pinned by test 22b).
  - Legacy September executors and reports not on the sports bot's path: `pmus_q1_executor.py` (0.06, also behind `l5_venue_adapter`), `pmus_status_report.py` (0.06), `pmus_l5_fidelity_live.py` (0.06).
  - Non-PMUS venues: `l5_native_venue_live.py` (international, 0.07), `fee_calc.py` (Kalshi), `gemini_*`.
- `RN1.fee` and the crypto lane's `fee()` are **maker** fees at rate 0. They compute no taker fee, so they are unchanged.

### 1.6 Code: one documented fee function

`src/pmus_fees.py` is the single source:
- **Effective-dated coefficient** (`thetas` / `taker_theta`):
  - 0.06 before 2026-09-17.
  - 0.0695 from then.
  - **0.095 from 2026-11-14** (the tier; hour ASSUMED midnight ET).
  - **0.0695 again from 2026-11-21T05:01Z**, the API flat rate.
- `taker_fee_charge(p, C)`: the venue charge for one fill, banker's-rounded to the cent. It can be $0.00.
- `taker_fee_order(fills)`: the per-fill charges of one order under the published cap rule. The cap only reduces a charge.
- `taker_fee_order_total(p, C)`: the most one order can be charged.
- `taker_fee(..., cents=False)`: unchanged. It is the unrounded per-contract value used for bounds.
- `api_taker_rebate_pct(when)`: the 70% **terms** only. It is never netted against a fee, and `provenance()` reports `api_taker_rebate_counted: false`.

Call sites switched to it:

| Where | Before | After |
|---|---|---|
| `pmus_sports_two_sided.TAKER_FEE_RATE` (boot `exit.taker_fee_rate`) | 0.095 | `pmus_fees.taker_theta()` at start-up = **0.0695**. The env var still overrides it. |
| `pmus_sports_two_sided.taker_fee` (fee-aware exit, recovery params, `lone_start.taker_px` counterfactual) | Θ·C·p(1−p) rounded **up** | `pmus_fees.taker_fee_order_total` (banker's) |
| `pmus_sports_recovery` DEFAULTS / `taker_fee_pc` | 0.095, round up | schedule; banker's order total ÷ qty |
| `pmus_sports_xv.taker_fee` (paper XV marks) | 0.095, round up per contract | schedule; banker's one-contract charge |
| `pmus_sports_combo_study.combo_taker_fee` default Θ | 0.095 | schedule |
| `l5_live_execution` taker fill fee (L5 runner) | unrounded per contract × qty | `taker_fee_order_total`, labelled an estimate; the venue commission field stays the authority |
| `scripts/l5_pmus_realtime_probe.py` (replay probe) | unrounded | `taker_fee_charge` per fill |

**Behaviour where takers are disabled** (production: `PMUS_TWO_SIDED_RECOVERY_TAKER` unset, recovery on): no order decision changes.
- The changed values reach only the disabled taker paths and these logged or stored estimates:
  - `exit.taker_fee_rate` in the boot line;
  - `lone_start.taker_px`, a stored counterfactual;
  - the paper `XV_PAPER_ENTRY` marks.
- The fee-aware exit check is looser at 0.0695 banker's than at 0.095 round-up. It is only reached when the legacy exit path is active, which it is not with recovery on.

## 2. Shadow maker/taker decision (default OFF, never sends a taker)

### 2.1 Design

- **New module**: `src/pmus_taker_shadow.py`. It has one pure function, `decide()`, plus an adapter.
- **Hook**: three lines in `_rn1_best_bid`, right after the BEST_BID_QUOTE log and before the idle/placement block. It runs only for the favourite simple profile (`_bb_simple()`).
- **Switch**: `PMUS_BEST_BID_TAKER_SHADOW=1`. The default is off.
- **Scope**: the module does not touch `_bb_*` or `best_bid_admit_simple`. It reads their outputs: `join[side]` gives the maker admission at the resting touch price.

For each side on each pass, the module computes:

```
taker EV / contract = conservative fair (lo for YES, 1−hi for NO)
                    − average price of the walk over displayed levels
                    − documented taker fee, per fill, banker's-rounded (pmus_fees.taker_fee_order)
                    − AS allowance                    [ASSUMED param, 0.01]
                    − λ × Δ(worst-case unpaired $)/q  [λ ASSUMED, 0.05; RN1.committed before/after;
                                                       negative when the cross pairs held inventory]
maker EV / contract = admission net at the resting price × fill probability [ASSUMED placeholder, 0.30]
```

**Eligibility of the fair:**
- The band age and every confirming source's age (`by_source[s].age_s`) must be **known**. An unknown age gives UNEVALUABLE, never eligible.
- The oldest of those ages must be ≤ 2 s (MIN-POR: fairs 4.4–4.6 s old produced every false-positive crossing).
- The band width (hi − lo) must be ≤ 0.06.

**Executable size** is the minimum of:
- the clip (`_bb_clip_qty`);
- the largest quantity the existing per-market spend and unpaired caps allow at the touch and again at the walk's worst price (`best_bid_qty_frac`, which also enforces RN1.QTY and BEST_BID_MAX_QTY);
- the displayed depth.

Campaign caps, account limits and final_gate are **not** modelled. The line says so (`caps_not_modelled`).

**Book (in memory only):** these are read in order:
1. An optional engine-provided full ladder, `taker_shadow_levels(slug)`. It is duck-typed, so a book tape can supply one later.
2. The Venue's own `_depth` cache: the touch price and quantity stored by the minimum-liquidity gate. Only the dict is read; `top_depth()` is never called.

The book is UNEVALUABLE in any of these cases:
- the book is missing (`no_depth`);
- its age is unknown or it is older than 2 s;
- the cached touch no longer matches this pass's BBO.

With touch only, the walk stops at the touch and `deeper_walk` = `UNEVALUABLE:touch_only`.

**Verdicts:**

| Verdict | Condition |
|---|---|
| `CROSS_JUSTIFIED` | eligible, executable, EV ≥ min edge 0.01, and EV > maker EV |
| `MAKER_PREFERRED` | an admissible maker's EV ≥ the taker EV |
| `TAKER_EV_BELOW_MIN` | taker EV below the min edge |
| `INELIGIBLE` | stale fair, wide band, inventory cap binding, or size below the minimum |
| `UNEVALUABLE` | no fair, unknown age, no depth, or stale / mismatched / unknown-age book |

**Logging:** one `TAKER_SHADOW` line per side per pass, with `executed: false` and the label `SHADOW ONLY …`.
- An identical line (same verdict, reason, price, size and EV) is repeated at most every 10 s. The suppressed count rides on the next line.
- An exception in the shadow is logged as `UNEVALUABLE shadow_error:<Type>`. It never reaches the pass.

**Guarantees** (tests in `tests/test_pmus_taker_shadow.py`):
- no `place`, `cancel`, `top_depth`, `gget`, `save` or network import anywhere in the module;
- the only environment it reads is `PMUS_BEST_BID_TAKER_SHADOW*`, and it writes none;
- the names `ALLOW_TAKER`, `RECOVERY_TAKER` and `EXIT_S` do not appear;
- every send in the engine runs is `post_only=True`;
- the venue fake records no taker;
- the ORDER stream is identical with the flag on and off.

### 2.2 What a live shadow window would log

Here is an illustrative line. It was generated from `decide()` with a touch-only cached book and a fresh confirmed fair; the slug is a placeholder.

```json
{"kind":"TAKER_SHADOW","side":"YES","executed":false,"verdict":"TAKER_EV_BELOW_MIN","why":"taker_ev_below_min_edge",
 "fair":{"source":"live:intl","lo":"0.58","hi":"0.62","band":"0.04","fair_c":"0.58",
         "source_ages_s":{"band":"1.2","intl":"1.2","kalshi":"1.8"},"status":"OK"},
 "book":{"source":"venue_depth_cache","age_s":"0.8","touch_only":true,"levels":[["0.55","0.3"]]},
 "size":{"clip":"0.2","cap_at_touch":"1.5","displayed":"0.3","executable":"0.20","binding":"clip",
         "deeper_walk":"not_needed","caps_not_modelled":["campaign","account_limits","final_gate"]},
 "taker":{"fills":[["0.55","0.2","0.00"]],"avg_px":"0.550000","fee_total":"0.00","fee_unrounded":"0.003440",
          "fee_rounding_effect":"-0.003440","as_allowance":"0.01","worst_unpaired_before":"0.328",
          "worst_unpaired_after":"0.438","inventory_risk_per_contract":"0.027500",
          "ev_per_contract":"-0.007500","ev_total":"-0.001500"},
 "maker":{"px":"0.54","admission_net":"0.03","fill_p_ASSUMED":"0.30","ev_per_contract":"0.0090"},
 "params":{"fee_theta":"0.0695","api_taker_rebate_counted":false,"maker_fill_p_ASSUMED":"0.30", "...":"..."}}
```

**What to expect in production, from what the engine holds today:**
- **The WS client stores top-of-book prices only, with no sizes.** The only in-memory size is the minimum-liquidity gate's cached touch (`_depth`).
  - The cache comes from a keyless book GET, refreshed at most every `PMUS_TWO_SIDED_DEPTH_TTL_S` (default 10 s).
  - It is filled while `PMUS_TWO_SIDED_MIN_TOUCH_QTY > 0` (default 10).
  - With the 2 s book-age limit, most passes will therefore log `UNEVALUABLE book_stale`.
  - The rest will be touch-only lines (deeper walk UNEVALUABLE), or `book_touch_mismatch` when the live BBO has moved off the cached touch.
  - Raising `PMUS_BEST_BID_TAKER_SHADOW_MAX_BOOK_AGE_S` trades evaluability for staleness. Keep it at or below the fair-age limit.
- **Fair**:
  - The intl settled band (`DA.probability(...)` without `age_s`) carries no age, so it is `UNEVALUABLE fair_age_unknown`.
  - Only `PMUS_LIVE_FAIR` in-play bands (and the pregame Kalshi fair) carry `age_s` and `by_source` ages, so only those can be judged.
- **Fees at our clip sizes**: a 0.2-contract clip is charged $0.00 at every price, because the maximum raw fee is $0.0035. The shadow therefore reports `fee_rounding_effect` beside the rounded fee, so the cent-rounding benefit is visible and never hidden.
- **Prior evidence**: MIN-POR (2 Dec) had only 3 of 83 fresh points with positive conservative EV, and every one was a stale-fair artefact. The expected verdicts are therefore dominated by `TAKER_EV_BELOW_MIN` and `UNEVALUABLE`.
- **What the window can and cannot show**: it is evidence for whether a cross would *ever* be justified under fresh fair data and displayed depth. It produces no P&L. Any fill, size or P&L derived from it is ASSUMED.
- **To make the deeper walk evaluable**, the book-tape workstream can supply `taker_shadow_levels(slug)` returning `{'bids': [(px, qty)], 'asks': [(px, qty)], 'age_s', 'source'}`. No change to this module is needed.

## 3. Tests and parity

| Check | Result |
|---|---|
| `tests/test_pmus_fees.py` (new) | 19 passed. Covers: all 99 published rows; the doc examples; values at several p and C including $0.00 for tiny clips; half-even, never up; the order cap; the coefficient timeline; the rebate never netted. |
| `tests/test_pmus_taker_shadow.py` (new) | 21 passed. Covers: positive-EV cross; fee rounding to $0 flipping the verdict; per-fill walk with the cap rule; stale fair and stale confirming source ⇒ ineligible; unknown age ⇒ unevaluable; wide band; missing/stale/unknown-age depth ⇒ unevaluable; touch-only walk; inventory cap binding; the risk term charging new exposure and crediting a hedge; maker preferred; NO side; default off; no order/network path; flag off emits no line; flag on logs the breakdown and sends no taker; ORDER stream identical on/off; engine band without age; a shadow error never breaks the pass. |
| Updated tests | `test_pmus_sports_two_sided` (fee is banker's; exit tests use an explicit 0.095 so a 1-lot fee is still $0.02), `test_pmus_sports_recovery`, `test_pmus_sports_xv`. |
| Full suite (sequential, `python3 -m pytest -q tests`) | First run: 31 failed / 8,213 passed. 26 failures are the baseline set (`rc_fail_ids.txt`). The other 5 were image-completeness checks: the new imports of `pmus_fees` / `pmus_taker_shadow` were not yet in `deploy/pmus_spring_l5/Dockerfile` and `railway.json` watch patterns. Both files were added to those lists, and the 5 now pass. **The failing set equals the baseline (26).** No deploy was made. |
| `flag_off_equivalence.py`, 4 configurations | **Byte-identical** to `qa1..qa4.txt` (68,805 / 101,625 / 63,238 / 77,634 bytes) |
| Route B harness (`AB_STRESS_ROUTE_B=1 flags_on_runtime.py`) | exit 0. Order/cancel/fill stream **byte-identical** to `rb2_rcwt.stream` (7,870 bytes) |

**Why the harnesses are unchanged despite the fee change:**
- Neither harness reaches a fee-dependent field. A search of the reference outputs for `taker_px`, `lone_start`, `EXIT_LONE` and `taker_fee_rate` finds 0 hits.
- The scenarios run the RN1/best-bid maker path, which uses the maker fee (rate 0).
- They never create a lone-leg counterfactual or a taker exit, and they do not include the boot line.

## Labels

- **OBSERVED:**
  - the bot's ORDER/FILL/preview log lines;
  - ACCOUNT_AUDIT `5_fees_charged_usd` $4.36 and `5_rebates_credited_usd` 0;
  - the type and time of the 2026-11-26 rebate row.
- **DOCUMENTED:** the venue page, as captured 2026-11-28.
- **ASSUMED:**
  - the hour of the 2026-11-14 tier change;
  - the AS allowance, inventory λ, maker fill probability, and the fair/book age and band limits.
- **NOT VERIFIED:**
  - per-fill commission on our account;
  - the amount and source of the taker-fee rebate credit;
  - the 0.0695 API rate on an actual fill of ours.
- **Not realized:** every shadow figure. Nothing here is submitted, filled or realized.
