# BTC5m maker-hybrid OPENING ADMISSION: fixed band vs wider bands vs pair-economic admission

**Labels.** Everything below is **REPLAY / SIMULATED**. Nothing is a fill, a settlement or realized profit.
No rewards or rebates are counted. Offline only: no deploy, no Railway, no venue call, no credentials.
Branch `dev/l5-btc5m-open-admission`, base `2c69f7655ee24465118d12e65a737390700e9f93`.

## 1. Question

Live on 2026-12-15 (1400z, 1405z), the book left the 0.40-0.60 open band about 10 s after the window opened,
so the maker hybrid (M) never opened. We compare four opening-admission policies on the same recorded windows:

| policy | rule |
|---|---|
| `BAND_40_60` | existing controller: both mids inside [0.40, 0.60] |
| `BAND_30_70`, `BAND_20_80` | the existing `open_band` param widened (no code change) |
| `PAIR_ECON` | new, default OFF (`L5_BTC5M_MH_OPEN_ADMISSION=PAIR_ECON`): any mid, admitted only when (i) the unshaded all-in pair at the intended maker prices (reference - 2 ticks, fees included) is <= `pair_ceiling`, (ii) the touch sellers on both sides cover the size (absent size refuses), (iii) the executor's unchanged `risk_fn` admits every leg filling alone (window loss 0.50, unmatched 0.40, per side, exposure 2.00, retention) |

`open_by_s`, pair pre-validation, pair-or-skip, freshness, reservations, profit protection and every limit are unchanged.

## 2. Code

- `src/l5_btc5m_maker_hybrid.py`: `OPEN_ADMISSION_ENV`, `open_admission_pair_econ()`,
  `opening_prices_pair_econ()`; `config()` adds the key `open_admission` only when the switch is exactly
  `PAIR_ECON` (and M is on); `opening()` routes to the new pricing and applies the depth cap; `mode_label` gets
  `+OPEN_PAIR_ECON`. `opening_prices` is byte-identical to the base (the existing randomized parity test compares its
  bytecode).
- Off-mode parity: `tests/test_l5_btc5m_open_admission_all_off_parity.py` runs the production runner + executor on
  five scenarios (two of them out of band, one that leaves the band after 8 s, the 1400z shape) on this tree with the
  switch unset, with four non-enabling values, and on the base commit extracted by `git archive`. Every send (less the
  client order id), every exact-id cancel and every per-step open-order set is identical.
- Unit/e2e: `tests/test_l5_btc5m_mh_open_admission.py` (switch exactness, refusal reasons, depth cap, unknown depth
  fails closed, single-leg cost bounded by the unchanged limits, e2e off = no opening outside the band / on = bounded
  opening).

What the rule turns out to be in practice: with the default 2 ticks below the reference, the unshaded maker pair costs
0.95-0.96 at every mid, so condition (i) almost never binds (it binds when fees are non-zero). Condition (iii) only
trims size (for example an 0.82 leg is cut to 0.48 shares so that a lone fill costs <= 0.40). Condition (ii) binds on
thin touches (0.1-share asks are logged). In the replay `PAIR_ECON` behaves like a band of about 0.05-0.95: it opened in
222 of 238 windows against 217 for `BAND_20_80` and 169 for `BAND_40_60`.

## 3. Data and harness

`paths.json` holds public top-of-book only (bid, ask, touch sizes, outcome). It has no order ids, fills, balances or
account data. `build_paths.py` builds it.

| set | windows | cadence | outcome |
|---|---|---|---|
| LIVE150 | 141 (lane STEP books, 2026-12-12 19:35Z to 12-14 19:15Z) | ~5.3 s | public settlement recorder |
| DEC0405 | 97 (2026-12-04/05 book series) | 5-8 s | venue settlement for 17; **last-mid proxy for 80** |
| MHLIVE | 5 (maker-hybrid campaign `btc5m-mhfb-20261215-0210z`, lane 455e6e7f) | ~5.5 s | used for parity only |

`replay_harness.py` drives the **production** M stack: the runner, controller, executor, set step and planner, with
the taker opening fallback on. It is the `tests/test_l5_btc5m_maker_hybrid._msim` rig, using the 1400z campaign's M
params (CYCLE, ld_max_adds 1, pair_ceiling 0.96, completion_ceiling 0.98, rungs 0.04/0.06/0.12) and the rig's S0
limits.

Fill models:
- **HAZ**: the econ study's calibrated logistic hazard, fitted on 3,773 live intervals of our own orders. Its
  out-of-sample check was 81.6 fills expected against 75 actual. Brackets are pess / central / opt, applied as odds
  multipliers of 0.6 / 1.0 / 1.6 on passive fills. Random numbers are common across policies, keyed per (window,
  seed, side, price, 5.3 s bucket).
- **THROUGH**: a fill only when the market trades through our price.
- **TOUCH**: identical to THROUGH on these books. With 1-tick spreads the two conditions coincide.

Other settings:
- A post-only bid that crosses the book it rests on is rejected.
- Crossing fallback orders fill at their limit (optimistic).
- **LAT** is decision staleness: the executor prices on the book LAT seconds old, while fills and markouts use the
  current book.
- No book is given before the first recorded sample, so there is no look-ahead.

`run_grid.sh` runs the grid and `analyze.py` summarizes it. The full tables are in `RESULTS_TABLES.md`.

## 4. Replay parity (measured first)

| check | result |
|---|---|
| M decision parity, 5 live M windows | **5/5** on opening admission: the 2 windows live never opened (both out of band) do not open in the sim, and the 3 that opened open in the sim at the live opening prices (e.g. 0.47/0.48 at t~4-10 s) |
| M outcome parity, same 5 windows | **NOT achieved**. Under HAZ central seed 0 at LAT 0, the final inventory shape (balanced / one-sided on the same side / balanced) matches live in all 3 traded windows, though sizes differ. The live one-sided loss window is reproduced only by HAZ central seed 0 (LAT 0 and 2) and by THROUGH; the other seeds, brackets and LAT 5 turn it into a Win-Win. Under THROUGH a live Win-Win window becomes a loss. The campaign total across the 9 configurations ranges from about -0.29 to +0.38 $ against a small negative live total, so the sign of the replay total depends on seed, fill model and latency. n = 5 |
| fill-model parity (econ study, other controller) | the hazard model reproduced 66 live Win-Win-engine windows (per-window net correlation 0.72; live inside the pess/opt brackets; central ~$0.015/window conservative). That is parity of the fill model, not of M |
| known prior failure | Friday replay failed parity and its sign depended on latency (CLAUDE.md). Same finding here: see section 5 |

**Consequence.** Replay counts only where it reproduces live execution. For M it reproduces the opening decision,
which is the part these policies change. It does not reproduce window P&L. The P&L comparisons below are
mechanism evidence, not an estimate of live economics.

## 5. Comparison (paired vs `BAND_40_60`, same windows, $/window, mean ± SE [95% window bootstrap])

LIVE150 + DEC0405, 238 windows (DEC0405 outcomes are partly proxies).

| config | metric | BAND_40_60 | BAND_30_70 | BAND_20_80 | PAIR_ECON |
|---|---|---|---|---|---|
| all | windows opened (of 238) | 169 | 203 | 217 | 222 |
| HAZ central s0 LAT0 | one-sided at end | 66 | 82 | 94 | 94 |
| | completed pairs (shares) | 254.7 | 306.6 | 318.6 | 322.1 |
| | maker fills / unfilled post-only share | 1359 / 0.33 | 1636 / 0.34 | 1720 / 0.35 | 1743 / 0.35 |
| | adverse selection, mid 30 s after fill − mid at fill ($/share) | −0.0022 | −0.0014 | −0.0006 | −0.0002 |
| | residual (unmatched) $ at settlement | −14.99 | −16.33 | −18.33 | −17.91 |
| | matched $ | +15.11 | +18.78 | +19.46 | +20.04 |
| | net/window | +0.0005 | +0.0103 | +0.0047 | +0.0089 |
| HAZ central, mean of 3 seeds | **paired diff/window** | — | +0.0060 ± 0.0043 [−0.0020, +0.0145] | +0.0030 ± 0.0048 [−0.0058, +0.0128] | +0.0058 ± 0.0048 [−0.0033, +0.0154] |
| HAZ pess LAT0 | paired diff | — | −0.0024 ± 0.0070 | −0.0048 ± 0.0073 | −0.0015 ± 0.0074 |
| HAZ opt LAT0 | paired diff | — | +0.0001 ± 0.0062 | −0.0006 ± 0.0066 | +0.0017 ± 0.0069 |
| HAZ central **LAT 2 s** | paired diff | — | **−0.0132 ± 0.0068** [−0.0264, −0.0007] | **−0.0216 ± 0.0070** [−0.0354, −0.0088] | **−0.0220 ± 0.0072** [−0.0361, −0.0093] |
| HAZ central LAT 5 s | paired diff | — | −0.0074 ± 0.0075 | −0.0066 ± 0.0074 | −0.0071 ± 0.0076 |
| THROUGH (strict) | paired diff | — | **−0.0225 ± 0.0075** | **−0.0350 ± 0.0082** | **−0.0335 ± 0.0084** |

By set, HAZ central averaged over 3 seeds at LAT 0:
- LIVE150, PAIR_ECON: +0.0123 ± 0.0064 [−0.0001, +0.0245].
- LIVE150, BAND_30_70: +0.0125 ± 0.0055 [+0.0018, +0.0235].
- DEC0405: every wider policy is −0.003 to −0.005 ± 0.007.

Windows the 0.40-0.60 band never opened: 69 of 238. 47 of them were outside the band and 22 had no recorded book
before `open_by_s`.

What PAIR_ECON did in those 69 windows (HAZ central s0 LAT0):

| measure | value |
|---|---|
| windows opened | 53 |
| one-sided at the end | 25 |
| pairs | 67 shares |
| adverse selection at 30 s | +0.007/share |
| net | +0.0125/window |

The extra residual (−3.5 $) almost cancels the extra matched (+4.3 $).

## 6. Reading

- **Missed openings are real.** Wider admission opens 20-30 % more windows and completes 20-26 % more pairs.
  `PAIR_ECON` admits nearly every window with a readable book.
- **Residual losses rise with them.** One-sided windows go from 66 to 94, and residual $ grows almost as much as
  matched $. This is the CLAUDE.md pattern: pairing changes variance more than expectation.
- **Adverse selection** at 30 s is within ±0.002/share for every policy at LAT 0. Wider admission does not show worse
  post-fill markouts in this model.
- **The sign depends on latency and fill model.**
  - At LAT 0 (calibrated central) the gain is small and positive, and its CI includes 0 on the full set.
  - At 2 s of decision staleness every wider policy is significantly negative (about −2 c/window).
  - Under strict trade-through fills every wider policy is significantly negative (−2 to −3.5 c/window).
  - DEC0405 alone is slightly negative.
- This is the same failure mode as the Friday replay. Combined with the missing M outcome parity (section 4), the net
  effect is **not distinguishable from noise and not robust in sign**.
- `PAIR_ECON` ≈ `BAND_20_80` in every configuration. Its economic condition (unshaded pair <= 0.96) does not bind at
  zero maker fee, so it is effectively a wider band plus a depth gate.

## 7. Recommendation

- **Do not promote** any opening-admission change on this evidence. The result is not distinguishable from noise, and
  its sign flips with latency and fill model.
- Keep `L5_BTC5M_MH_OPEN_ADMISSION` default OFF. Off-mode parity with `2c69f765` is proven.
- Rules out of scope and not re-run here: freeze at first Win-Win, floor guard, opening-selection filters, Kalshi
  ladders.
- The evidence that would decide this is a live M measurement of decision-to-rest latency and of one-sided rate in
  out-of-band windows. If the owner wants it, the cheapest form is a bounded A/B of `open_band` [0.30, 0.70] against
  the default. That A/B needs no code (a params value) and is the variant closest to the live 1400z/1405z failure.
- Any live step requires the owner's explicit approval for an exact SHA.

## 8. Tests

| suite | result |
|---|---|
| targeted (new open-admission tests, all-off parity vs `2c69f765`, maker-hybrid, cycle-taker, init-recovery, f1234 parity) | pass |
| full suite, serial | 30 failed + 14 errors = 44 ids, against the 43-id baseline |

The one extra id, `test_l5_arming_boundary.py::test_durability_is_required_by_default`, is environmental. That run had
to put pytest's temp dir on tmpfs because the shared disk was full, and the test checks that a ledger path is on the
container disk. Its file passes 46/46 on the normal temp dir, and the base `2c69f765` fails the same way on tmpfs.
**No new failures.**
