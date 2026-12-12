# BTC5m divergence accumulation and two-sided Win-Win seed: result (2026-12-12, OFFLINE)

**Labels.** Every P&L figure below is **SIMULATED** on public Polymarket-international BTC5m trade prints,
settled with the official gamma outcome. None of it is a fill, a venue-confirmed settlement on our account,
realized P&L, a rebate or a reward. Our venue is Polymarket US (PMUS). Nothing was deployed, armed, posted or
changed in any live configuration, and no credential or variable value was read.

**Instructions.** The work follows CLAUDE.md at 531a4aad, the PR #257 mission (b5460b98), and the owner's
#251 comments up to 14:14Z (scope frozen). In brief: BTC5m only, maker only, taker only as an offline
comparison, never assume a touched quote filled, include every losing window and failed fill, and keep
simulated results apart from venue-confirmed ones.

## 0. Bottom line

1. **Under a realistic, touch-through maker fill model, no tested policy has positive expected net per
   window.** This covers single-sided patient completion, staggered ladders, two-sided seeding at any price
   split, and accumulation under each of the three budgets. Every held-out 95% CI is below zero (10-share legs).
2. **Cheap pair costs are achievable, and they are paid for by unmatched losses.** A complement below 0.70
   fills in about half of the windows where an opening lot fills. In about a third of those windows it never
   fills, and in **556 of 556** such windows (open at 5 s) the opening side lost. That is the adverse
   selection the owner asked us to measure: the complement gets cheap only when the opening side is winning,
   so the unfilled windows are the opening side's losers.
3. **Relative to a proxy of arm A's immediate ≤0.96 completion, patient completion was better on held-out by
   +0.22 $/window [+0.03, +0.40] (lat 2 s).** With 5 s latency the gain was +0.26 [+0.08, +0.42]. Two-sided
   seeding with PCT high-water retention was +0.17 $/window better than single-sided patient completion, but
   that CI includes zero ([-0.11, +0.47]). Unrestricted two-sided accumulation (B) was clearly worse:
   -0.68 [-1.14, -0.23].
4. **Replay parity is not established.** On these tapes the A-proxy loses -0.73 $/window at 10 shares,
   about -0.07 per share. Live arm-A-type campaigns were about flat: the 61 venue-settled positive-campaign
   windows came to +0.003 $/window at roughly 0.17 shares. So the simulator is far more pessimistic than live
   on our venue. That is a gap of about 0.09 per share, on top of the earlier STEP-replay gap of 0.017 per
   window. **Absolute levels here cannot be read as expected live P&L.** Only paired differences on identical
   windows carry information, and only these two exclude zero: patient beats immediate completion, and
   unrestricted accumulation is worse.
5. **Implementation:** `L5_BTC5M_WINWIN_SEED` is a two-sided seed with protected accumulation. It is a
   default-OFF mode inside the existing executor, implemented and tested at **5619fd818d20c3a7f22180fb9ac29f39fe0ef196**.
   Its default budget is PCT (retain 0.5, seed 6 ticks below the bid, swing 0.20), which was the
   best-supported variant on held-out, though not significantly.
6. **Recommendation.** No rule here is proven, and the absolute simulated EV is negative. It merits at most
   **one bounded maker-only live A/B probe**, and only to measure, on our own account, what this simulator
   cannot: seed fill rates, adverse selection and the floor behaviour on PMUS. It has to meet the
   preconditions in `LIVE_TEST_PACKAGE.md`, and it needs separate owner approval for the exact SHA. It is not
   a profitability claim.

## 1. Data and the fill model (pre-declared; `tools/sim.py`, `tools/sim2.py`)

* 2,022 BTC5m windows, 2026-12-04 22:55Z to 2026-12-12 02:35Z. All are resolved, and no tape is truncated
  (`has_more` is false on every last page). The raw pages are the session's `ext_raw/aux`, with sha256 in
  `../bosona/RAW_MANIFEST_EXTENDED.json`; the cache is built by `tools/build_cache.py`.
* **There are no order books.** The price used for a decision is the last print of the token.
* **Fill rule:** a resting maker bid at px fills only from prints on its own token at **px − 0.01 or lower**
  (one tick through, as in cef0ab41). A touch never fills.
* **Queue and partial fills:** each through-print fills at most qshare × its size, with qshare 0.5 as the
  base case and 0.25 / 1.0 as sensitivities. Fills accumulate as partials.
* **Latency:** an order activates 2 s after the decision (1 s and 5 s as sensitivities). A cancel takes effect
  2 s after it is decided, so fills can race it.
* **Fees and incentives:** maker fee 0. No rebate or reward is ever added. The offline taker comparison uses a
  fee of 0.07·q·p(1−p) and only the size printed in that second.
* **Split:** chronological. The first 60% of windows (1,213) are TRAIN and the last 40% (809) are HELD-OUT.
  Bootstrap CIs are 95% over hour blocks of 12 windows (B = 1000, seed 7).
* **Scale:** opening legs are 10 shares and adds 5 (cap $20). Live scale is about 0.17 shares. Partial-fill
  capacity at live scale is higher than in the simulation.

## 2. Opportunity frequency (deliverable 1; `FREQUENCY_lat2.md`)

One leg is opened on the side chosen by window-index parity, so no directional skill is assumed. A full
10-share complement then has to fill at combined cost below X. The fractions below are of windows where the
opening leg filled, with partial fills in brackets.

| open at | opened / tried | < 0.90 | < 0.80 | < 0.70 | < 0.60 | complement never < 0.90: opening side lost | net of those windows, $/window |
|---|---|---|---|---|---|---|---|
| 5 s | 1717 / 2015 | 0.676 (0.686) | 0.581 (0.589) | 0.491 (0.498) | 0.348 (0.351) | **556 / 556** | -4.84 |
| 30 s | 1743 / 2022 | 0.648 | 0.535 | 0.422 | 0.285 | 605 / 613 | -4.36 |
| 60 s | 1687 / 2022 | 0.612 | 0.475 | 0.344 | 0.238 | 617 / 655 | -3.71 |
| 120 s | 1641 / 2022 | 0.496 | 0.343 | 0.246 | 0.172 | 676 / 827 | -2.48 |

* **By opening price (open at 5 s), the share of windows reaching < 0.70:**
  * 0.00–0.30: 0.33
  * 0.30–0.45: 0.42
  * 0.45–0.55: 0.54
  * 0.55–0.70: 0.57
  * 0.70+: not reachable
* **Time remaining at the first full complement:** median 227 s (< 0.90), 176 s (< 0.80), 140 s (< 0.70) and
  102 s (< 0.60). The deeper the discount, the later it fills.
* **Train vs held-out** at 5 s, for < 0.70: 0.501 vs 0.475.
* **The cost of opening is adverse selection.** A maker open that needs a trade-through fills mostly when its
  side is falling. Opening lots on their own lost **-0.079 per $ of cost**, against **-0.013 per share** for an
  unconditional buy at the last print.

## 3. Pre-registered grids and selection (`PREREGISTERED_GRID.md`, `tools/grid.py`, `tools/grid2.py`, `selected.json`)

Each grid was committed before its held-out run: v1 at 7c5c8ba56, v2 and v3 in the following two commits.
Selection is the highest TRAIN mean.

* **v1 (single-sided).** open_t {5, 30} × side {alt, cheap} × ladder {L90, L80, L70, STAG 0.80/0.70/0.60} ×
  adapt {hold, 240 s cap 0.96, 240 s cap 1.00}, plus two asymmetric payoff-vector sizings.
  * Selected: **t30_alt_L70_hold** = "A".
  * Comparators:
    * the A_proxy, a maker complement capped at 0.96 right after the open;
    * offline taker arms.
* **v2 (two-sided).** B unrestricted / C floor never below high water / D adaptive retention × open_t
  {5, 30} × swing {0.10, 0.20} × open_off {0, 3}.
  * Selected: B_t5_sw20_o3, C_t5_sw20_o3, D_t5_sw20_o3.
  * open_off was added after TRAIN v1 and before any held-out run.
* **v3 (three budgets, seeding at any price split).** F0 (floor ≥ 0) / PCT (≥ 0.5·high water) / DOWN
  (≥ −$1 or −$2.5) × open_off {0, 3, 6} × swing {0.10, 0.20}.
  * Selected: F0_o3_sw10, PCT_o6_sw20, DOWN1_o6_sw20.
* **On TRAIN, every one of the 52 + 12 + 24 configurations was negative.**

## 4. Held-out results (809 windows, lat 2 s, qshare 0.5; all windows, all failed fills included)

| policy | mean $/window [95% CI] | minus A [95% CI] | both seed legs filled | median opening pair cost | median combined acquisition cost | adds per window | windows unbalanced at expiry / their losses $ | losing windows |
|---|---|---|---|---|---|---|---|---|
| A_proxy (immediate ≤ 0.96, the existing discipline) | -0.733 [-0.878, -0.580] | -0.22 (A − proxy: +0.222 [+0.032, +0.395]) | n/a | n/a | 0.960 | — | 180 / -835 | 180 |
| **A** single-sided patient L70 | -0.511 [-0.746, -0.292] | 0 | n/a | n/a | 0.700 | — | 435 / -1504 | 341 |
| B two-sided, unrestricted | -1.187 [-1.692, -0.730] | **-0.676 [-1.143, -0.230]** | 460 | 0.970 | 0.708 | 4.72 | 777 / -2620 | 569 |
| C two-sided, floor ≥ high water | -0.539 [-0.724, -0.344] | -0.029 [-0.262, +0.230] | 460 | 0.970 | 0.960 | 0.26 | 331 / -1004 | 306 |
| D two-sided, adaptive retention | -0.526 [-0.719, -0.315] | -0.015 [-0.259, +0.254] | 460 | 0.970 | 0.934 | 0.92 | 704 / -1046 | 310 |
| budget 1: floor ≥ 0 (F0_o3_sw10) | -0.490 [-0.695, -0.266] | +0.020 [-0.222, +0.293] | 460 | 0.970 | 0.950 | 0.53 | 711 / -1086 | 460 |
| **budget 2: ≥ 50% of high water (PCT_o6_sw20)** | **-0.336 [-0.550, -0.104]** | +0.174 [-0.106, +0.473] | 312 | 0.910 | 0.874 | 0.38 | 790 / -1408 | 353 |
| budget 3: bounded downside $1 (DOWN1_o6_sw20) | -0.414 [-0.635, -0.183] | +0.097 [-0.191, +0.405] | 312 | 0.910 | 0.804 | 0.78 | 795 / -1551 | 511 |
| offline taker completion, STAG, cap 1.00 | -0.678 [-0.902, -0.463] | — | n/a | n/a | 0.715 | — | 364 / -1470 | 336 |
| offline taker completion, L80, cap 0.96 | -0.743 [-0.957, -0.527] | — | n/a | n/a | 0.800 | — | 303 / -1398 | 298 |

Three of the measures need definitions:

* **Unbalanced at expiry** counts any window where Q_UP ≠ Q_DOWN, partial fills included.
* **Fees:** maker fees are 0. The offline taker arms paid $9.4 and $3.0 in fees.
* **Floor breaches:** B is the only family whose floor is unbounded. In the two-sided runs the median of the
  per-window minimum floor is about -4.4 to -5.4, and it is set during seeding, before a pair exists.

Further measures from the held-out run:

* **Reversals:** the price leader changes about 4.0 times per window after the open.
* **Price excursion:** the median maximum range of either token is 0.63.
* **Seed pairing success:** 460 of 809 windows (57%) with seed bids at 3 ticks below the last print, and 312 of
  809 (39%) at 6 ticks. The median opening pair cost was 0.97 and 0.91 respectively. In 43–61% of windows
  **one seed leg did not fill**, and those windows carry most of the unmatched losses.
* **Accumulation cycles:** 0.19 to 0.65 side-changes per window under the protected budgets, against 1.22
  under B.

**By opening price split** (PCT_o6_sw20, held-out mean $/window): 50/50–55/45: -0.50 (258 windows);
55/45–60/40: -0.39 (230); 60/40–70/30: -0.12 (267); 70/30–80/20: -0.26 (50); above 80/20: -1.95 (4). There is no
50/50 requirement, and asymmetric splits were no worse. This breakdown is descriptive and was not used for
selection.

**Sensitivity** (`HELDOUT*_*.md`): the ordering is unchanged at lat 5 s and at qshare 1.0 (and 0.25 for v1).
PCT minus A is +0.165 at lat 5 s and +0.194 at qshare 1.0, and both CIs include zero. Higher latency lowers
every policy by 0.05 to 0.16 $/window.

**Reference wallets.** Bosona and almach are OBSERVED, from `../bosona/EXTENDED.md`. They open at a median
of 0.44, take their first complement after a median of 95–97 s, and end with a matched cost p50 of 0.92–0.94.
They are positive over 4.1 days, but the CI includes zero, and their one-sided windows lose $8.8k–10.5k. How
they fill orders is INFERRED (mostly maker). This study cannot reproduce their opening execution. Their
opening lots carry no edge, which matches section 2.

## 5. Implementation (`src/l5_btc5m_winwin_seed.py`, executor hook `_winwin_step`; SHA 5619fd818)

* **Flag:** `L5_BTC5M_WINWIN_SEED=ON`, with parameters in `L5_BTC5M_WINWIN_SEED_PARAMS` (JSON, bounded).
  Unset or any other value leaves the executor exactly as it was; this is tested as flag-OFF parity.
* **States:** SEEDING, SEED_PARTIAL, SEED_FAILED, WIN_WIN_ESTABLISHED, PROTECTED_ACCUMULATION and LATE.
* **Logged every step** (`report["winwin"].full_snapshot`):
  * venue-confirmed UP and DOWN quantities from the durable ledger;
  * all-in cost including fees;
  * the payoff under each outcome;
  * floor = min(Q_UP, Q_DOWN) − C;
  * the reserved payoff and reserved floor;
  * the high water;
  * the threshold and the budget;
  * the maximum next size on each side;
  * the number of outstanding orders reserved.
* **Any-subset reserved floor:** for each outcome separately, it reserves the **full remaining cost of every
  outstanding order on the side that does not pay in that outcome**. Orders on the side that does pay are
  reserved at min(0, q(1 − px) − fee). Contributions are linear in filled quantity, so this is the exact
  minimum over every subset of orders and every partial quantity. It covers resting, partially filled,
  cancel-pending and just-submitted orders.
* **Protected invariant:** in a protected state, no proposal may take the reserved floor below the threshold.
  If the threshold rises (PCT high water) and outstanding orders would breach it, the mode's own order is
  cancelled by exact id (`RESERVE_BREACH_CANCEL`).
* **Execution:**
  * Orders are post-only maker buys only; there is no taker path.
  * At most one order of the mode rests, and none is placed while any other order of ours is open in the
    market.
  * Every order goes through `_place`, so all existing caps, the reservation, the post-only guard, the arming
    chain and every stop still apply.
  * The profit-lock veto also applies when that flag is on.
  * The core's PLACEs are refused while the mode is ON (`WINWIN_MODE_OWNS_PLACEMENT`); the core's cancels
    still run.
  * State read fails closed: an UNCERTAIN order, an inventory mismatch or a halted ledger means no new
    order, while the mode's own cancel still runs.

**Tests** (`tests/test_l5_btc5m_winwin_seed.py`, 90 tests) cover:

* **The #251 regressions:**
  * 100/100 at 53/43 gives a $4 floor;
  * adding 40 DOWN at 10c gives $0;
  * adding 40 UP at 20c gives $32;
  * the same adds under each budget mode;
  * no reversal;
  * a missing seed leg;
  * unequal quantities;
  * fees;
  * concurrent reservations;
  * stale inventory;
  * restart, duplicate and late fills;
  * cap enforcement.
* **Owner-requested cases:**
  * repeated accumulation through reversals;
  * a one-directional window;
  * partial and insufficient liquidity;
  * failed pairing;
  * an asymmetric 80/20 seed.
* **Property tests:**
  * 40 random order sets × 200 random subsets with partial quantities against the bound, plus a tightness
    check;
  * 25 random adverse, interleaved, partial and late-after-cancel sequences under the protected invariant.

Regression suite against the 43-id baseline: see `REGRESSION.md`.

## 6. Failure cases (all in the tables above)

* **The opening side loses and the complement never reaches the target.** This is the dominant loss, at
  -$4.4 to -$4.8 per such window at 10 shares. Patient ladders create it, and immediate completion limits it.
* **A two-sided seed with one leg missing.** This happens in 43–61% of windows, and the position is then a
  plain directional lot bought into a falling price.
* **Unrestricted accumulation (B)** buys the falling side repeatedly: about 4.7 adds per window, the worst
  window at about -$19, and the worst mean.
* **Floor-protected modes** rarely add (0.26 to 0.9 adds per window) because a positive floor is rarely
  established. They therefore behave mostly like their seed.

## 7. Caveats

* The tapes are from a different venue (Polymarket international, not PMUS). There are no books, so queue
  position is approximated by qshare. The simulation lets both seed bids rest at once, whereas the controller
  places them one at a time.
* Results are at 10-share scale.
* The simulator does not reproduce live results (section 0, point 4).
* The recorder calibration export is deferred until after the campaign and was not attempted.
