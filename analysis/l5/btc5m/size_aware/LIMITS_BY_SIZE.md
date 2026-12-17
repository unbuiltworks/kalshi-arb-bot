# BTC5m size-aware opening: limits required by size (1 / 5 / 10 / 20 contracts per side)

Status: OFFLINE ENGINEERING NOTE. Nothing here is approved, armed, deployed or applied. No limit, code
ceiling, taker permission, allowance or loss budget was changed to produce it. No account data. Every number
is arithmetic on the controller's own functions (`WW.subset_risk`, `TO.leg_fee`) for the stated prices; it
is not a forecast, not a fill model and not venue evidence.

Proposed stages this table serves (each needs its own owner approval, in the owner's words, for an exact
SHA): 1 contract x 6 windows, 5 x 6, 10 x 6, 20 x 2.

## 1. Switches (all default unset = unchanged behaviour)

| Env key | Meaning |
|---|---|
| `L5_BTC5M_OPEN_QTY` | Opening quantity per side, every window. Range now 0.01..20 (cent grid). A REQUEST: sets no limit. |
| `L5_BTC5M_OPEN_QTY_STRICT` | `ON`: the flat opening is exactly the request on both sides or nothing (`OPEN_QTY_LIMITS_NOT_CONFIGURED`). Forced for any request above 10. Without it, requests up to 10 keep the existing 1 / 0.5 / 0.25 clip ladder. |
| `L5_BTC5M_SIZE_ALL_LIMITS` | Existing all-window override of `unmatched_usd` / `window_loss_usd`. Code ceiling 0.80 / 0.80. |
| `L5_BTC5M_SIZE_AWARE_LOTS` | Existing: accumulation lot and ladder rungs as fractions of the established opening. |
| `L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT` | Existing: additional per-contract bound on the recovery; can only refuse. |
| `L5_BTC5M_OPEN_KEEP_PARTIAL` | `ON`: both opening orders keep their queue position through a partial fill (needs the pre-validated, `open_pair`-tagged opening). |

For the staged probes the strict switch should be ON at every size, so a window whose limits were not
configured opens nothing instead of a smaller size.

## 2. What the opening pair needs (formulas)

q = contracts per side, P_hi = price of the dearer opening leg, P_lo = the other leg, fees for maker legs 0.

| Quantity | Formula | Why |
|---|---|---|
| unmatched / window loss / per side | q x P_hi | worst fill subset: the dearer leg fills ALONE and settles at 0 |
| gross exposure | q x (P_hi + P_lo) | both legs outstanding |
| in-flight (cancel-race) | q x (P_old + P_new) on one side | a replacement sent before the old order's cancel is confirmed: both may fill. The set step places a replacement only after the cancel is confirmed terminal, and an order whose cancel is requested stays counted and reserved until then |

`max_imbalance_shares` (params JSON `L5_BTC5M_WINWIN_SEED_PARAMS`) must be >= q; default 2; code bound 10,
accepted up to the request only while a valid request above 10 is set.

## 3. Minimum limit values by size (USD)

Two reference openings: A = 0.60 / 0.30 (the simulated flat lane of the tests; illustrative) and
B = 0.80 / 0.16 (a dear favourite leg). Use the actual opening band of the approved configuration; the
formulas above give any other price.

| q | ref | unmatched = window loss = per side | gross exposure | cancel-race one-sided (2c re-price) | cancel-race gross |
|---|---|---|---|---|---|
| 1 | A | 0.60 | 0.90 | 1.22 | 1.52 |
| 1 | B | 0.80 | 0.96 | 1.62 | 1.78 |
| 5 | A | 3.00 | 4.50 | 6.10 | 7.60 |
| 5 | B | 4.00 | 4.80 | 8.10 | 8.90 |
| 10 | A | 6.00 | 9.00 | 12.20 | 15.20 |
| 10 | B | 8.00 | 9.60 | 16.20 | 17.80 |
| 20 | A | 12.00 | 18.00 | 24.40 | 30.40 |
| 20 | B | 16.00 | 19.20 | 32.40 | 35.60 |

Worst-case one-sided loss per window = the "unmatched" column (the whole dearer leg, settled at 0).
In-flight loss per window = the cancel-race column: what both orders filling would cost. The whole-set risk
check counts both, so with limits equal to the "unmatched" column such a pair is refused and the bound stays
q x P_hi.

Accumulation after the opening (replenishment lots, ladder rungs, complements) is NOT in these minimums; it
is admitted only inside whatever limits are configured.

## 4. Where each limit is configured, and the code ceiling that blocks it today

| Limit | Key | Value today | Code ceiling | Blocks |
|---|---|---|---|---|
| unmatched | `WW.TWO_SIDED_LIMITS["unmatched_usd"]` (module constant; env can only tighten) | 0.40 | 0.40; 0.80 via `L5_BTC5M_SIZE_ALL_LIMITS` (`SIZE_S1_LIMITS_MAX`) | 5, 10, 20 (and 1 above a 0.80 leg) |
| unmatched (lane) | `L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD` | package `--unmatched-usd` | lane 2.25 (`STRADDLE_MAX_UNMATCHED_USD_CEILING`); package 0.40 (`MAX_UNMATCHED_CEILING_USD`) | 5, 10, 20 |
| window loss | `WW.TWO_SIDED_LIMITS["window_loss_usd"]` | 0.50 | 0.50; 0.80 via `L5_BTC5M_SIZE_ALL_LIMITS` | 5, 10, 20 |
| window loss (lane / document) | `L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD`; campaign document | 0.50 | lane 2.25; document 0.50 (`PROBE.CAMPAIGN_MAX_WINDOW_LOSS_USD`), 0.80 all-window (`CAMPAIGN_MAX_WINDOW_LOSS_USD_S1`); package 0.50 | 5, 10, 20 |
| per side | `WW.TWO_SIDED_LIMITS["side_usd"]`; `L5_BTC5M_STRADDLE_MAX_SIDE_USD` | 1.20 | module 1.20 (no override); lane 4.50 | 5, 10, 20 |
| gross exposure | `WW.TWO_SIDED_LIMITS["exposure_usd"]`; executor `max_exposure_usd` from the approval / envelope (`--exposure-usd`) | 2.00 | module 2.00 (no override); package 2.00 (`CAMPAIGN_EXPOSURE_CEILING_USD`); approval series 5 (`SERIES_MAX_TOTAL_EXPOSURE_USD`); envelope per market 5.00 / aggregate 10.00 (`PMODE`) | 5, 10, 20 |
| account | `L5_ACCOUNT_MAX_EXPOSURE_USD` | deployment value | none in code | must be >= gross exposure of all lanes |
| campaign loss | `L5_BTC5M_CAMPAIGN_LOSS_HALT` `max_loss_usd` | package `--loss-usd` | executor 5.00 (`CAMPAIGN_LOSS_MAX_USD`); document / package 2.00 | see section 6 |
| daily loss | envelope + approval `max_daily_loss_usd` (`--daily-loss-usd`) | package value | envelope 5.00 (`PMODE.MAX_DAILY_LOSS_USD`); approval 5, BTC5m series 11; package rule: daily >= campaign loss + exposure | 5, 10, 20 |
| imbalance | params `max_imbalance_shares` | 2 | 10 (request-bounded above 10) | any q above the configured value |
| taker allowance | `L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD` | 0.08 | 0.10 (`WW_OPEN_TAKER_LOSS_MAX`) | see section 5 |

Reading: with today's constants the largest opening the code admits is about 1 contract per side (window
loss 0.80 all-window profile; per side 1.20). 5, 10 and 20 cannot be configured without changing code
ceilings in several modules (module `TWO_SIDED_LIMITS`, `SIZE_S1_LIMITS_MAX`, lane ceilings, behaviour-probe
document, arming package, campaign approval, persistent envelope). That is a limit change and needs explicit
owner approval; this branch does not make it. With the strict switch such a request opens nothing.

## 5. Taker recovery economics (stated, NOT applied)

Fee = 0.11 x q x p x (1 - p), rounded UP to the cent (`TO.leg_fee`, the cost check's conservative
coefficient). Loss of the completed opening = q x (pair cost - 1) + fee. Recovery of the WHOLE light leg,
heavy leg at 0.60 (ref A) / 0.80 (ref B):

| q | ref | fee at pair 1.00 | allowance needed, pair 1.00 | pair 1.02 | pair 1.08 |
|---|---|---|---|---|---|
| 1 | A | 0.03 | 0.03 | 0.05 | 0.11 |
| 1 | B | 0.02 | 0.02 | 0.04 | 0.11 |
| 5 | A | 0.14 | 0.14 | 0.24 | 0.54 |
| 5 | B | 0.09 | 0.09 | 0.20 | 0.52 |
| 10 | A | 0.27 | 0.27 | 0.47 | 1.08 |
| 10 | B | 0.18 | 0.18 | 0.39 | 1.03 |
| 20 | A | 0.53 | 0.53 | 0.94 | 2.15 |
| 20 | B | 0.36 | 0.36 | 0.78 | 2.05 |

(The cost check uses the worst fee between the walked price and its limit, which can be a cent or two
higher.) The configured allowance is $0.08 and its code ceiling is $0.10. It is NOT scaled by the request:
at 1 contract it still covers a recovery up to roughly pair 1.05; at 5 contracts it covers only a pair at
about 0.98 or better; at 10 and 20 the fee alone exceeds it, so with today's terms the recovery refuses
(`LOSS_ABOVE_MAX`) and the one-sided inventory is left to maker completion. A partial gap needs
proportionally less. Any larger allowance is a separate owner decision and a code-ceiling change.

Profit retention is also in absolute dollars (`downside_usd` 0.10, `retain_frac` 0.5): at 5 contracts and
above, once part of the opening is matched at a profit the unchanged reserve refuses a remainder whose
one-sided fill could give back more than that, and the held balanced quantity becomes the opening.

## 6. Campaign, daily and funding

Worst case if EVERY window fills the dearer leg alone and it settles at 0 (ref A / ref B):

| Stage | per window | whole stage | gross exposure held per window |
|---|---|---|---|
| 1 x 6 windows | 0.60 / 0.80 | 3.60 / 4.80 | 0.90 / 0.96 |
| 5 x 6 | 3.00 / 4.00 | 18.00 / 24.00 | 4.50 / 4.80 |
| 10 x 6 | 6.00 / 8.00 | 36.00 / 48.00 | 9.00 / 9.60 |
| 20 x 2 | 12.00 / 16.00 | 24.00 / 32.00 | 18.00 / 19.20 |

- The campaign loss halt and the consecutive-loss stop are in dollars and independent of the request; a
  campaign loss set below the "whole stage" figure stops the stage early (by design) once reached.
- Daily loss: the package rule is daily >= campaign loss + exposure.
- Funding / headroom: free cash >= gross exposure of one window, times (1 + the number of unsettled earlier
  windows allowed to overlap), plus the campaign loss still to be absorbed, plus taker fees; and
  `L5_ACCOUNT_MAX_EXPOSURE_USD` and the shared reservation must cover the same gross figure across all
  lanes sharing the account.

## 7. Book depth and price impact: NOT evidenced here

Nothing in this work measures whether 5, 10 or 20 contracts can be filled at the quoted prices. The only
recorded-depth material found in the repository is the replay note
`analysis/l5/btc5m/winwin_inventory/SCALING.md` ("Book-depth realism", cores 0.5 / 1 / 2 / 5 only, MODELED):
at core 5, 8.8% of the replayed resting orders were larger than the smaller top-of-book size and none
exceeded 10% of the smaller 5-level depth; it states that its fill model (full fill on a trade-through) is
more optimistic the larger the core. There is no recorded evidence at 10 or 20, none for taker (crossing)
depth at these sizes, and replay has not shown parity with live execution. Depth, queue position, partial
fills and price impact at 5-20 contracts are open questions for the bounded live stages themselves.

## 8. What was and was not exercised offline

- Pure controller rules at 0.5 / 1 / 5 / 10 / 20 under TEST-ONLY scaled limits: opening quantity, strict
  refusal, complement = exact gap, lots, whole-set risk incl. a cancel in flight, partial-fill queue
  retention, fee rounding, recovery bound (`tests/test_l5_btc5m_size_aware_20.py`).
- Production runner + executor on the simulated venue: 0.5 and 1 open and run; 5 / 10 / 20 send nothing
  (refused by the production limits). The executor path (reservations, cancel races, restart
  reconciliation, loss stops) has therefore NOT been run at 5 / 10 / 20: it cannot be without lifting the
  code ceilings in section 4.

## 9. Stage limit tables and the configurable ceilings (2026-12-16, engineering only)

Status: OFFLINE ENGINEERING. Nothing below is approved, armed or applied; no live limit changed. The owner's
direction was to prepare the accelerated scaling packages through 20 contracts "including the necessary code
ceiling changes and size-aware recovery economics"; this section records what the code now makes
CONFIGURABLE and the exact tables the four generated packages carry. Each stage still needs the owner's
approval in their own words for an exact SHA.

### 9.1 The mechanism: `L5_BTC5M_STAGE_LIMITS` + `size_stage_limits` in every document

`src/l5_btc5m_stage_limits.py`. A code ceiling moves ONLY when BOTH hold:

1. the deployment carries `L5_BTC5M_STAGE_LIMITS` = the stage table (JSON, all values decimal STRINGS:
   `stage, contracts, windows, unmatched_usd, window_loss_usd, side_usd, exposure_usd, campaign_loss_usd,
   daily_loss_usd` and, together or not at all, `taker_allowance_usd, taker_allowance_per_contract_usd`);
2. the owner document the ceiling guards carries the SAME table under `size_stage_limits` (the behaviour-probe
   campaign document for the module / lane ceilings and the reservation; the campaign approval for its own
   exposure / daily ceilings; the persistent envelope for its own; the loss-halt document for its own).

Unset = every constant exactly as before (byte-identical). Malformed, incomplete, an unknown key, a number
instead of a string, off the cent grid, inconsistent (window loss < unmatched, side < unmatched,
exposure < side, campaign loss < window loss, daily < campaign loss + exposure, dollar allowance > per-contract
allowance x contracts), or stated on only one side: fails CLOSED to today's constants. An opening quantity
never implies a limit: the campaign preflight (`stage_rows`, part of `self_closing_rows`) refuses a variable
set whose `L5_BTC5M_OPEN_QTY` is above 1 without a stage, differs from the stage's `contracts`, lacks
`L5_BTC5M_OPEN_QTY_STRICT=ON`, or whose documents lack or differ from the stage.

### 9.2 Ceilings made configurable (default = today's constant; override = the stated stage value)

| Module / constant (file:line at 19736f389) | Old constant | Default now | Override key (stage table field) |
|---|---|---|---|
| `l5_btc5m_winwin_seed.TWO_SIDED_LIMITS` side_usd / exposure_usd (`bound_limits`, :1416) | 1.20 / 2.00 | unchanged | `side_usd`, `exposure_usd` (also `unmatched_usd`, `window_loss_usd` replace 0.40 / 0.50) |
| `l5_btc5m_winwin_seed.SIZE_S1_LIMITS_MAX` clamp on `L5_BTC5M_SIZE_ALL_LIMITS` / `_S1_LIMITS` (:185, :205) | 0.80 / 0.80 | unchanged | `unmatched_usd`, `window_loss_usd` |
| `l5_btc5m_execution.STRADDLE_MAX_SIDE_USD_CEILING` (:712 reader, :2536) | 4.50 | unchanged | `side_usd` |
| `l5_btc5m_execution.STRADDLE_MAX_UNMATCHED_USD_CEILING` (:886, :2537) | 2.25 | unchanged | `unmatched_usd` |
| `l5_btc5m_execution.STRADDLE_MAX_WINDOW_LOSS_USD_CEILING` (:2074, :2541) | 2.25 | unchanged | `window_loss_usd` |
| `l5_btc5m_execution.CAMPAIGN_LOSS_MAX_USD` in `campaign_loss_verdict` / `consecutive_stop_params` (:938, :980, :1018) | 5.00 | unchanged | `campaign_loss_usd` (halt document must carry the table) |
| `l5_btc5m_execution.WW_OPEN_TAKER_LOSS_MAX` (:2246, :2265) | 0.10 | unchanged | `taker_allowance_usd` (dollar cap; still binds) |
| `l5_btc5m_taker_open.per_contract_loss` default when `L5_BTC5M_OPEN_TAKER_MAX_LOSS_PER_CONTRACT` unset (:271) | None | unchanged | `taker_allowance_per_contract_usd` |
| `l5_shared_reservation.MAX_AGGREGATE_USD` (`reserve` cap check :199; executor `_reservation_cap` :10850, :10944) | 10.00 | unchanged | `exposure_usd` |
| `l5_persistent_mode.MAX_AGGREGATE_USD` / `MAX_PER_MARKET_USD` / `MAX_DAILY_LOSS_USD` (:72-74, :191) | 10.00 / 5.00 / 5.00 | unchanged | `exposure_usd` / `exposure_usd` / `daily_loss_usd` (envelope carries the table) |
| `l5_campaign_approval.SERIES_MAX_TOTAL_EXPOSURE_USD` (BTC5m 5), `MAX_TOTAL_EXPOSURE_USD` 20, `SERIES_MAX_DAILY_LOSS_USD` (BTC5m 11) (:385-388) | 5 / 20 / 11 | unchanged | `exposure_usd` / `daily_loss_usd` (approval carries the table) |
| `l5_behaviour_probe.CAMPAIGN_MAX_WINDOW_LOSS_USD` (:254, :403) | 0.50 | unchanged | `window_loss_usd` |
| `l5_behaviour_probe.CAMPAIGN_MAX_WINDOW_LOSS_USD_S1` (S1 / all-window fields, `_approved_window_loss`) (:286, :411, :419, :485) | 0.80 | unchanged | `window_loss_usd` |
| `l5_behaviour_probe.MAX_CAMPAIGN_LOSS_USD` (:250, :426) | 2.00 | unchanged | `campaign_loss_usd` |
| `scripts/l5_btc5m_arming_package.py` `CAMPAIGN_LOSS_CEILING_USD` / `CAMPAIGN_EXPOSURE_CEILING_USD` / `MAX_WINDOW_LOSS_CEILING_USD` / `DAILY_LOSS_CEILING_USD` / `MAX_UNMATCHED_CEILING_USD` / `SIDE_CAP_VARS` / ww allowance (:61-76, :432) | 2.00 / 2.00 / 0.50 / 5.00 / 0.40 / 1.20 / 0.10 | unchanged | `--stage {1,5,10,20}` selects `STAGES[...]`; flags must EQUAL the table |

NOT changed: `l5_btc5m_maker_hybrid._DECS["fallback_max_loss_usd"]` (0, 0.10] for M's own params JSON (the seed
recovery path does not pass through it); `max_imbalance_shares` bound 10 (already request-bounded above
10); `L5_ACCOUNT_MAX_EXPOSURE_USD` (deployment value, no code ceiling).

### 9.3 The stage tables (`l5_btc5m_stage_limits.STAGES`; reference opening B, dearer leg 0.80 / other 0.16)

unmatched = window loss = q x 0.80; side = max(q x 0.80, 1.20); exposure = max(q x 0.96, 2.00); campaign loss
= windows x q x 0.80 (the whole stage's worst one-sided case); daily = campaign loss + exposure; taker
allowance = 0.08 per contract stated in dollars.

| Stage | contracts x windows | unmatched = window loss | side | exposure | campaign loss | daily | taker allowance (per contract) |
|---|---|---|---|---|---|---|---|
| 1x6 | 1 x 6 | 0.80 | 1.20 | 2.00 | 2.00 (owner cap, 2026-12-17; uncapped 4.80) | 4.00 | 0.08 (0.08) |
| 5x6 | 5 x 6 | 4.00 | 4.00 | 4.80 | 24.00 | 28.80 | 0.40 (0.08) |
| 10x6 | 10 x 6 | 8.00 | 8.00 | 9.60 | 48.00 | 57.60 | 0.80 (0.08) |
| 20x2 | 20 x 2 | 16.00 | 16.00 | 19.20 | 32.00 | 51.20 | 1.60 (0.08) |

Generated packages (synthetic campaign ids, placeholder deployment id, no account data, maker-only, no taker
grant, `--release-sha` all zeros): `packages/<stage>/package.json` + `SUMMARY.md`. The generator asserts
every document's limits EQUAL the table (`stage_failures`) and prints the approval summary (gross / side /
unmatched / window / campaign / daily, worst-case one-sided and in-flight loss, taker allowance and the
allowance a whole-leg recovery needs at pair 1.00 / 1.02 / 1.08, funding headroom).

### 9.4 Size-aware recovery economics

Fee rounding is per SIZE: `TO.recovery_fee(q, px)` = `leg_fee` rounded once on the whole quantity (never per
contract and summed). `TO.allowance_for(cfg, matched)` reports the effective allowance: the DOLLAR cap
(`max_open_loss_usd`) always binds; a per-contract allowance only lowers it (binding `PER_CONTRACT` or
`DOLLAR`). With today's $0.08: a whole-leg recovery at pair 1.02 is admitted at 0.5 / 1 and refused
(`LOSS_ABOVE_MAX`) at 5 / 10 / 20; at 10 and 20 the fee alone exceeds it. The stage's dollar allowance (0.08 x
q) is admitted by `ww_open_taker_cfg` ONLY when the env and the campaign document both state the stage; a
dearer recovery (pair 1.08) still refuses at every size. The allowance is never scaled by the opening
quantity: it is the explicit figure in the stage table.

### 9.5 Still not evidenced

Book depth, queue position, partial fills and price impact at 5 / 10 / 20 contracts (section 7 stands). The
executor path at 5 / 10 / 20 has now been exercised only through the package validators and the pure
controller rules, not on the simulated venue under stage limits.
