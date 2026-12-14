# C7: initial acquisition and continuous replenishment (offline, flags default OFF)

Branch `dev/l5-btc5m-c7-acquisition` from `2d537d1e` (C6 integrated). Offline only: simulated venue, no network, no
credentials, no limit constants changed. Every number below is a **simulated replay on 5 diagnostic windows** (the
4 synthetic suite books plus `c4-1325z`). It is **not evidence** about the 24 Campaign 4 windows. Those recorder
tapes are not in this environment, so the 24-window held-out run has to be done by the research service with the
command at the end.

## 1. Why C6 replenishment produced zero fills (E_D_rep == D)

I instrumented `DI.engine`/`DI.propose` on every step (tests/test_l5_btc5m_c7.py documents both causes). There are
two independent blockers, and either one alone is enough:

1. **The EV gate is a directional-edge test.** Every non-BASE engine candidate must satisfy `EV > ev_margin*q`, where
   `EV = P_fill*q*(mid - 0.02 haircut - 1 tick fill-adverse - bid - fee)`. For a maker bid at the touch, `mid - bid`
   is half a spread (0.005-0.01), so `edge_if_filled` is about -0.02 on every step. The gate can never pass. On
   `oscillating`, 42/42 replenish candidates had EV <= 0. The C6 break-even completion candidate fails the same
   gate (this was intended in C6: `test_engine_does_not_force_break_even_completion`).
2. **Proposer and retention.** With `speculative` OFF, `DI.propose` admits only RISK_REDUCING single-side buys, so
   balanced post-pair inventory gives `SPECULATIVE_OFF,EV`. Even a fee-safe two-sided pair add (pair cost 0.98) is
   refused by **STRICT retention** once a small profitable pair exists. Retention keeps 50% of the high water (e.g.
   hw 0.02 needs a reserved floor >= 0.01), but one replenish leg filling alone takes the reserved floor to about
   -0.08. The hard limits (subset risk) pass. Retention is the binding gate (`c7.refused.breach == ["RETENTION"]`).
   Relaxing it (the existing `retention: SPLIT_BUDGET` mode) loosens the floor policy, so it is an **owner
   decision**. Arms that use it carry the suffix `_owner`.

## 2. What C7 adds (`L5_BTC5M_C7_PARAMS`, JSON; unset = byte-identical C6)

`src/l5_btc5m_c7.py` holds the candidates. The hook is in `DI.engine`/`DI.choose`. C7 candidates are valued by
**locked pair economics** (never a BTC direction forecast), take their side over non-C7 candidates, are not
cancelled by directional rest-scoring, and still pass every any-subset hard limit and retention check. If the C7
set is refused, the engine falls back to the unchanged C6 decision and traces the breach.

- **Initial acquisition** (stage = exactly one side ever filled). `acq_complete: "BE"` puts the light-side
  completion at `min(floor(1 - heavy_avg - fee - acq_margin), ask - 1 tick)`. It is re-evaluated every step, with
  no one-tick ladder, as the evidence in ONE_SIDED_7 (c) asks. `acq_first_leg_max` caps the opening set's
  per-leg size until something fills.
- **Continuous replenishment** (stage = both sides have filled). `replenish: "PAIR"`:
  - Balanced inventory: an **atomic** two-sided add of `rep_qty` at both bids, iff `bid_up + bid_dn + 2 fee <= 1 - rep_margin`. It is never placed as a lone leg.
  - Imbalanced inventory: a light-side top-up at the pair-safe cap.
  - Cutoff `rep_cutoff_s` 270.
- The reporting keeps them apart. `split_report.py` shows acquisition (initial inventory) net and post-pair net
  separately, plus net on the windows where D's own initial pair was one-sided.

Margins (0.00/0.01/0.02/0.04) and leg cap 0.30 are taken from prior evidence or round numbers. **None was tuned on
any window reported here.**

## 3. Diagnostic results (5 windows; not evidence)

### ALL / CENTRAL (ref D)
| arm | windows | net | vs ref | one-sided net (ref one-sided n) | paired-window net | acquisition (initial inventory) net | post-pair (replenish/accum) net | paired | worst window |
|---|---|---|---|---|---|---|---|---|---|
| D | 5 | -0.6250 | 0.0000 | -0.6550 (3) | 0.0300 | -0.6250 | 0.0000 | 2 | -0.3250 |
| F_acq_be00 | 5 | -1.0264 | -0.4014 | -0.8364 (3) | -0.1900 | -0.5500 | -0.4764 | 3 | -0.3550 |
| F_acq_be01 | 5 | -0.5374 | 0.0876 | -0.5474 (3) | 0.0100 | -0.5350 | -0.0024 | 3 | -0.3250 |
| F_acq_be02 | 5 | -0.6350 | -0.0100 | -0.6550 (3) | 0.0200 | -0.6350 | 0.0000 | 2 | -0.3250 |
| F_acq_be01_leg030 | 5 | -0.3210 | 0.3040 | -0.3270 (3) | 0.0060 | -0.3210 | 0.0000 | 3 | -0.1950 |
| G_rep02 | 5 | -0.6250 | 0.0000 | -0.6550 (3) | 0.0300 | -0.6250 | 0.0000 | 2 | -0.3250 |
| G_rep02_SPLIT_owner | 5 | -0.6520 | -0.0270 | -0.6550 (3) | 0.0030 | -0.6250 | -0.0270 | 2 | -0.3250 |
| G_rep04_SPLIT_owner | 5 | -0.6250 | 0.0000 | -0.6550 (3) | 0.0300 | -0.6250 | 0.0000 | 2 | -0.3250 |
| D_SPLIT_owner | 5 | -0.6250 | 0.0000 | -0.6550 (3) | 0.0300 | -0.6250 | 0.0000 | 2 | -0.3250 |
| H_be01_rep02 | 5 | -0.5374 | 0.0876 | -0.5474 (3) | 0.0100 | -0.5350 | -0.0024 | 3 | -0.3250 |
| H_be01_rep02_SPLIT_owner | 5 | -0.5659 | 0.0591 | -0.5474 (3) | -0.0185 | -0.5350 | -0.0309 | 3 | -0.3250 |

### ALL / PESSIMISTIC (ref D)
| arm | windows | net | vs ref | one-sided net (ref one-sided n) | paired-window net | acquisition (initial inventory) net | post-pair (replenish/accum) net | paired | worst window |
|---|---|---|---|---|---|---|---|---|---|
| D | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| F_acq_be00 | 5 | 0.0511 | -0.0639 | -0.2089 (4) | 0.2600 | 0.0000 | 0.0511 | 3 | -0.2833 |
| F_acq_be01 | 5 | -0.0950 | -0.2100 | -0.1000 (4) | 0.0050 | -0.0950 | 0.0000 | 2 | -0.1050 |
| F_acq_be02 | 5 | -0.0850 | -0.2000 | -0.0950 (4) | 0.0100 | -0.0850 | 0.0000 | 2 | -0.1050 |
| F_acq_be01_leg030 | 5 | -0.0570 | -0.1720 | -0.0600 (4) | 0.0030 | -0.0570 | 0.0000 | 2 | -0.0630 |
| G_rep02 | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| G_rep02_SPLIT_owner | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| G_rep04_SPLIT_owner | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| D_SPLIT_owner | 5 | 0.1150 | 0.0000 | 0.0950 (4) | 0.0200 | 0.1150 | 0.0000 | 1 | -0.1050 |
| H_be01_rep02 | 5 | -0.0950 | -0.2100 | -0.1000 (4) | 0.0050 | -0.0950 | 0.0000 | 2 | -0.1050 |
| H_be01_rep02_SPLIT_owner | 5 | -0.0155 | -0.1305 | -0.0940 (4) | 0.0785 | -0.0950 | 0.0795 | 2 | -0.1050 |

Held-out mechanics check on the same 5 windows (even-index = train, odd-index = test):
SELECTED ON TRAIN: F_acq_be01_leg030; TEST vs D: CENTRAL -0.0240, PESSIMISTIC -0.2140 -> DOES NOT BEAT REF ON HELD-OUT

What this shows, mechanically, and nothing more:
- **`acq_margin` 0.00 is harmful.** A pair completed at exactly 1.00 sets high water to 0. Retention is then "not
  protected", and BASE accumulates without a reserve (chop_fast -0.355 vs +0.01). Use a margin of at least 0.01.
- `F_acq_be01` turns `c4-1325z` from -0.105 into +0.003 (the complement filled at the BE cap). Under PESSIMISTIC it
  loses 0.21 on the synthetic books.
- `F_acq_be01_leg030` gains mostly through **size**: a smaller first leg shrinks one-sided losses and pair profit in
  proportion. That is not an economic improvement per unit of risk, and PESSIMISTIC is -0.17.
- `G_rep02` is identical to D (STRICT retention refuses every pair add). With `SPLIT_BUDGET` (owner decision),
  replenishment fills, but the net is -0.03 central and 0.00 pessimistic here.
- **No arm beats D on the held-out windows under both fill models in this diagnostic set.**

## 4. The 24-window run (research service, with the Campaign 4 recorder tapes)

```
python scripts/l5_btc5m_c6_ablation.py <C4_TAPE_DIR> \
  --arms-file analysis/l5/btc5m/c7_acquisition/arms_c7.json --ref D \
  --json c7_24w.json > c7_24w_table.md
python analysis/l5/btc5m/c7_acquisition/split_report.py c7_24w.json --ref D > c7_24w_split.md
```
Selection rule (fixed in advance):
- Choose an arm only on the **even-index (train)** windows, and only if it beats D there under **both** CENTRAL and
  PESSIMISTIC.
- Report the arm's **odd-index (test)** result without changing anything.
- An arm counts as better than D only if its test result is above D under both fill models.
- `_owner` arms loosen the retention floor policy. They are diagnostics and need explicit owner approval before any
  promotion.

Labels: everything here is a historical replay or a simulation. None of it is realized.

---

# C7b: marginal replenishment only (owner direction after Campaign 6 windows 1-6)

Scope: the **initial two-sided acquisition is exactly D**. Every arm in `arms_c7_replenish.json` is D plus
`L5_BTC5M_C7_PARAMS` with `acq_complete` OFF. That is enforced by
`test_replenish_arms_file_keeps_d_and_no_policy_relaxation_outside_owner_arms`. Retention, floor and risk limits
are unchanged in every arm whose name does not end in `_owner`.

## What `replenish: "MARGINAL"` does (src/l5_btc5m_c7.py `marginal`, `_leg`)

It runs only after the initial pair exists and before `rep_cutoff_s` (270 s). Each add is scored by its
**marginal net against holding**, using the maker fill probability P at that offset and time left (training table
`WW.PAIR_DROP`), fees, and an adverse-selection allowance `rep_adverse` (0.02, equal to D's haircut, not fitted)
on any leg that can fill alone.

| inventory | add | marginal value per share |
|---|---|---|
| balanced, both bids fee-safe ≤ 1 − rep_margin | atomic pair add | Pu·Pd·(1 − pair − 2fee) − (Pu + Pd − 2PuPd)·adverse |
| balanced, tight book (a simultaneous pair costs 1 − spread) | one leg of a **sequential pair** | P_leg·(p·(1 − px − C(p) − 2fee) − (1 − p)·adverse), where C(p) = other bid − PAIR_DROP[p] is the complement achievable with probability p (best of 0.75/0.5/0.25), and the pair at C(p) must be ≤ 1 − rep_margin |
| imbalanced | light-side top-up at min(1 − heavy_avg − fee − rep_margin, ask − 1 tick) | P·(1 − heavy_avg − px − fee − adverse) |

- **Sizing.** The size is economic, not forced. Bisection finds the largest q in [max(venue min_qty, rep_min_qty),
  rep_qty] that passes the engine's any-subset hard limits **and** STRICT retention, over every partial fill of:
  every outstanding order, **every own resting order on a side the add would replace** (it may fill before its
  cancel lands: uncertain), and the add itself.
- **Queue.** A resting own order that is still pair-safe is **kept**. It is re-emitted at its own price and size,
  so the executor does not cancel it, unless the replacement's marginal value beats keeping it by
  `rep_min_improve` (0.002). Directional rest-scoring does not cancel C7 orders.
- **Re-evaluation.** The engine already re-scores every step. Event-driven wakes use the existing
  `L5_BTC5M_OWN_FILL_WAKE` + `_REPAY` (no extra reads), tested in arm `R_marg15_wake`. Those wakes are global and
  also move the *acquisition* timing, so that arm is not "acquisition exactly D". In the simulator it lost 0.125
  to 0.22 under PESSIMISTIC (fewer initial pairs). **Do not use it.** A post-pair-only wake would need a runner
  change, which I have not made.
- **Reason codes.** Every replenishment decision is logged with a code from `C7.REP_CODES`:
  - `REP_PLACE`, `REP_KEEP_RESTING`, `REP_CUTOFF`, `REP_BOOK`
  - `REP_PAIR_NOT_FEE_SAFE`, `REP_TOPUP_NOT_PAIR_SAFE`, `REP_NO_FILL_PROB`, `REP_EV_NONPOS`, `REP_BELOW_MIN_QTY`
  - `REP_RISK_{RETENTION,WINDOW_LOSS,UNMATCHED,PER_SIDE,EXPOSURE,SUBSET}`, `REP_SET_REFUSED`

  They appear on the STEP line (`winwin_dyn.c7.rep_why`). The harness counts them per window
  (`c7_rep_reasons`) and `split_report.py` prints a histogram per arm. Selection excludes `_owner` arms.

## Refusal diagnosis

- **D itself.** C6 `replenish` cannot fire: the directional EV gate at the bid is always about −0.02 per share,
  and STRICT retention refuses legging risk (§1). Live late-window reasons `PAYOFF_NO_QUANTITY` /
  `HEAVY_SIDE_BELOW_COST` come from the core straddle step (`l5_btc5m_controller.py`). Under C6_INTEGRATED that
  step is advisory, so they are not what blocks the engine.
- **MARGINAL on the 5 diagnostic windows.** Pairs complete late (t ≥ 220 s), where the achievable complement is
  thin, so every decision is `REP_EV_NONPOS` (18 central). Nothing is forced, and the result equals D exactly.
- **MARGINAL on 3 synthetic oscillating tapes.** These tapes are mine (`synthetic_osc_tapes/`): early pair, 2-tick
  spread, ±0.10 to 0.14 swings. Central decisions: `REP_KEEP_RESTING` 40, `REP_EV_NONPOS` 34, `REP_PLACE` 28.
  - With fixed 0.05 minimum clips (`R_fixed05`), 27 decisions become `REP_RISK_RETENTION`: STRICT retention
    allows only about 0.03 shares of legging when the pair profit is small. That is why economic sizing beats a
    fixed clip.

## Diagnostic numbers (simulated, not evidence; no parameter fitted to these windows)

| set | arm | central vs D | pessimistic vs D |
|---|---|---|---|
| 5 diag windows | R_marg15 / R_marg05 / R_fixed05 | 0.0000 | 0.0000 |
| 5 diag windows | R_marg15_wake | 0.0000 | −0.2200 |
| 3 synthetic osc | R_marg15 | +0.0235 (all post-pair) | +0.0235 |
| 3 synthetic osc | R_marg05 | +0.0231 | +0.0231 |
| 3 synthetic osc | R_fixed05 | +0.0070 | +0.0070 |
| 3 synthetic osc | R_marg15_wake | +0.0140 | −0.1250 |
| 3 synthetic osc | R_marg15_SPLIT_owner (retention loosened; owner decision) | +0.0795 | +0.1032 |

- Acquisition net is identical to D in every non-wake arm. The gain is entirely post-pair.
- Selection on the synthetic train half picks `R_marg15`, with test +0.0091 under both fill models. That test half
  is a single window of my own construction: it shows the mechanism works, not that the strategy makes money.

## 24-window run (research service)

```
python scripts/l5_btc5m_c6_ablation.py <C4_TAPE_DIR> --arms-file analysis/l5/btc5m/c7_acquisition/arms_c7_replenish.json --ref D --json c7b_24w.json > c7b_24w_table.md
python analysis/l5/btc5m/c7_acquisition/split_report.py c7b_24w.json --ref D > c7b_24w_split.md
```
The selection rule is the same as in §4. Campaign 4's own pairs mostly completed late, so replenishment may
rarely fire there: read the reason histogram before reading the net.


# C7c: seed-and-replenish + defensive touch completion (owner #251 22:05Z / 22:32Z; offline only)

All numbers are **MODELED** (simulated replay). Nothing here is realized profit. Flags default OFF; with
`L5_BTC5M_C7_PARAMS` unset arm D is byte-identical (tests `test_c7c_flag_off_*`, incl. a full simulated session
against the 70ad5829 C7b module loaded from git). No limit, retention rule, subset check, maker-only default or
opening behaviour changed; no FV gate on the opening.

## What was added (src/l5_btc5m_c7.py, under the flag)
- `acq_complete: "TOUCH"` (DEFENSIVE COMPLETION, isolated arm): while the first pair is incomplete, peg the light side
  to its own touch bid only when `bid + heavy_avg + fee <= 1 - acq_margin` (arm: 0.04, i.e. <= 0.96). Otherwise
  no candidate: D's adaptive completion stays in charge.
- `replenish: "SEED"` (SEED-AND-REPLENISH): D's 0.50/side opening is the seed (untouched). After the initial pair,
  every step enumerates post-only maker candidates (each side, bid .. bid-`rep_ticks`, sizes {min, gap, `rep_qty`
  clip}) plus HOLD, scored in dollars: `P_fill(offset,t) * queue * (paired part locked profit + one-sided part *
  sequential value with the fill-conditioned adverse allowance rep_adverse)`. Paired parts must be fee-safe.
  Size is capped at the max feasible size under the existing retention / all-subset / venue-minimum rules, and
  that max feasible size is logged for every decision (trace `max_feasible`, harness `c7_rep_maxfeas`), separately
  from the EV verdict. Placements are coded REP_PLACE_PAIRED vs REP_PLACE_ONESIDED.
- Offline-only comparison arms (capped marketable dual seed, maker-first selective taker completion) live ONLY
  in `c7c_tape_study.py`; they are not in src and cannot be enabled live.

## Results
- Harness, 8 local windows (4 suite books + c4-1325z + 3 synthetic osc; the C4 24-window tapes are NOT in this
  environment): `c7c_diag8w_table.md`, `c7c_diag8w_split.md`. Selected on train: DEF_touch_SR_clip10; it does
  NOT beat D on the held-out windows under both fill models.
- Tape study, 1,093 recorder windows Nov 17-20 (`c7c_tape_study.txt`): DEF_touch beats the D proxy on train and test
  under both fill models, but every arm (D proxy included) is net negative; the marketable dual seed never
  triggers (simultaneous pair costs 1 + spread).

## 24-window run (research service)
```
python scripts/l5_btc5m_c6_ablation.py <C4_TAPE_DIR> --arms-file analysis/l5/btc5m/c7_acquisition/arms_c7c.json --ref D --json c7c_24w.json > c7c_24w_table.md
python analysis/l5/btc5m/c7_acquisition/split_report.py c7c_24w.json --ref D > c7c_24w_split.md
```

# C7 PRE-PAIR adds (`prepair: "EV"`, default OFF) -- MODELED, offline

Owner #251 01:23Z: accumulation should not require the initial pair to complete. Pair-first gates before this change:
`src/l5_btc5m_winwin_seed.py` INITIAL_PAIR_FIRST (heavy side never quoted until the pair is established,
lines ~1215-1225; heavy-side price capped below its avg ~1126); `src/l5_btc5m_c7.py candidates` SEED/MARGINAL/PAIR
replenishment only in `len(ever) == 2`; `src/l5_btc5m_dynamic_inventory.py` C6 replenish SPECULATIVE_OFF/EV gate.
Change: while exactly one side has filled, the existing `seed_replenish` scorer runs on either side with adverse
allowance A = max(rep_adverse, pre_adverse) charged on every branch (default 0.035/share, the measured
fill-conditioned edge); DI.engine drops a pre-pair candidate on any side arm D already quotes. Limits unchanged.

Results (MODELED): `prepair_tape_study.txt` (1,093 recorder windows, train Nov 17-18 / test Nov 19-20, trade-through
fills) and `prepair_diag8w_table.md` (8 local harness windows). Every pre-pair arm loses to the D proxy on train and
test under both fill models (after pre_exclude, test A=0.035: -6.37 central, -7.46 pessimistic vs D; train -10.69 /
-9.99). Adds in windows that later pair gain (+9.5..+11.4 test), adds in one-sided windows lose more (-16.9..-17.8
test): the add deepens the losing residual. 8w harness numbers are from the first commit (before pre_exclude). Verdict: rejected; keep the flag OFF. arms_prepair.json holds D + PRE_a035/PRE_a050 for the 24-window run:
```
python scripts/l5_btc5m_c6_ablation.py <C4_TAPE_DIR> --arms-file analysis/l5/btc5m/c7_acquisition/arms_prepair.json --ref D --json prepair_24w.json > prepair_24w_table.md
```

Follow-up: `pre_pairsafe: "ON"` (add kept only if add px + resting complement px <= 1 - rep_margin) does not bind:
PRE_a0.035_ps == PRE_a0.035 within $0.05 on every split. The losing constraint is adverse selection, not price:
heavy-side adds fill when the heavy side is falling, and in the ~33% of windows whose complement never fills each
added share settles at 0. Fill-conditioned, no price gate on the heavy side separates those windows (MODELED).

Campaign 7 fix (direct constraint): the one-sided value now uses train-calibrated FILL-CONDITIONED terms,
`pre_pcomp` 0.45 (completion given an add filled; 0.45-0.51 measured on train vs 0.75 table) and `pre_resid` 0.37
(residual settlement loss/share). With them the scorer admits ZERO pre-pair adds on train and test (= D exactly);
PRE_a0.035_uncond (old model) loses -6.5/-7.5 test. Playbook: analysis/l5/btc5m/c7_playbook/PLAYBOOK.md.
