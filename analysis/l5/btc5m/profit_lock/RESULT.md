# BTC5m profit lock: implementation and offline replay (2026-12-12, OFFLINE)

Nothing here was deployed, armed, or applied. No Railway variable was read or changed, and no GitHub post was made. Every replay number is **MODELLED**. "live tape" means the lane's logged fills, settled against the outcome named in each table. None of these numbers is realized profit.

Branch `dev/l5-btc5m-profit-lock`. Base: `cfc9c68c7` (`dev/l5-btc5m-fcv-safety` = bd3bfbe9, the fcvab24 config, plus the safety-only commits).

## 1. Feature (default OFF)

* `src/l5_btc5m_profit_lock.py` is a pure module (stdlib only, no I/O). The lane Dockerfile copies it.
* The executor (`Btc5mExecutor.step`, places phase) does one env read: `L5_BTC5M_PROFIT_LOCK`. Only the exact value `ON` enables the feature. Unset, `OFF`, or `on`: nothing is imported and nothing is reported, so steps stay byte-identical (tested).
* Params come from `L5_BTC5M_PROFIT_LOCK_PARAMS` as JSON: `retain_frac` (default **1.0**), `min_edge_per_share` (default 0), `maker_fee_per_share` (default 0), `taker_fee_coef` (default 0.11). An unparsable, unknown, or out-of-range value refuses every add.
* **Refuse-only.** The gate runs before `_place` on each PLACE that the unchanged baseline controller decided. It cannot create, reprice, or resize an order. Cancels are never gated. Every existing cap and check in `_place` still runs on whatever passes. Opening and completion logic are unchanged. A two-sided opening arm was **not** built; it would need its own unconfounded arm.
* State is read only from the durable ledger:
  * `payoff_o = qty_o - (cost_UP + cost_DOWN + fees)`.
  * The reservation is the per-outcome worst case of every outstanding order filling. That covers resting orders, cancels in flight (the cancel race), and UNCERTAIN orders, so the same budget is never spent twice.
  * `floor = min_o(payoff_o + reserve_o)`.
  * The high-water is `max(0, max filled floor over fill-ordered prefixes)`. It is rebuilt from the ledger, so a restart gives the same verdict (tested). It is never below the reservation-based high-water, so it is the stricter of the two.
* The rule applies only once `hw > 0`:
  * (1) The floor with the candidate filled, and every other order at its worst case, must be at least `retain_frac × hw`. A partial fill lies between the floor before and after, and once placed the order is reserved at its worst case.
  * (2) The add must raise the floor (a complementary add), **or** it must have `q·(mid_s − px) − fee > q·min_edge`.
  * Before any lock, the gate passes everything. So a window that never locks behaves exactly like the baseline.
* **Fails closed** when the ledger is not OK or is halted, when an order in the market is UNCERTAIN, when ledger inventory does not match the filled rows (stale or unknown inventory), when a row or candidate is unreadable, or when params are invalid. In each case: no add, and cancels still run (tested).

## 1b. Asymmetric openings (owner requirement, #251 03:51Z)

Windows do not always open 50/50. Here is how each rule is met:

* **No fixed midpoint, 50c entry or absolute ladder.**
  * The floor and the high-water use only the actual lot costs, fees and outstanding orders.
  * The EV test (rule 2) uses the executable book mid. No constant price appears anywhere in the module.
  * `complement_target()` derives the complement from the state: `px_max = (p_heavy − need)/gap − fee`, where gap = p_heavy − p_light.
  * It is then capped at the light side's executable bid, so it is a maker order and never crosses, and it is floored to the cent so that it locks strictly.
  * It reports marginal EV at the mid. It is **reporting only**: it is attached to the `profit_lock` trace with the flag ON and creates no order.
* **The exact baseline opening stays the control.** The gate is refuse-only, and before a lock it passes everything. In replay, the 22 one-sided windows (never locked) are identical to base in every arm.
* **Size by dollar downside within existing caps.** The target qty is `min(gap, max_downside_usd/(px+fee))`. In the executor, the downside is the existing `straddle_max_unmatched_usd`. No cap was added or changed, and `_place` still enforces every cap.
* **The floor is outcome-symmetric.** It is the min over UP and DOWN. The light side is the outcome with the lower reserved payoff, not the favourite and not the cheaper side. Tests check that the mirror start gives identical price and floor.
* **New tests** (in `tests/test_l5_btc5m_profit_lock.py`):
  * asymmetric starts at 20/80, 30/70 and 40/60 plus mirrors (12 cases each for the target and for the gate), checking that before a lock the gate behaves like the baseline, that the complement at the derived target locks, and that a floor-breaking re-add is refused;
  * extreme prices 0.01/0.02/0.98/0.99 on both sides;
  * a monotonic run-away, where the target follows the book bid;
  * a reversal, where the price is capped at the lot-derived maximum;
  * partial fill with pending (worst-case reservation);
  * no profitable complement (`NO_PROFITABLE_COMPLEMENT`; the gate stays at baseline behaviour);
  * dollar-downside sizing.
* **Package script.** `scripts/l5_btc5m_arming_package.py --profit-lock-retain {0.5|0.75|0.9|1.0}` emits `L5_BTC5M_PROFIT_LOCK=ON` and `L5_BTC5M_PROFIT_LOCK_PARAMS` in the `also` block. With the flag absent, neither variable is emitted (default OFF). Any other value refuses. Tests: `tests/test_l5_btc5m_profit_lock_package.py`, 9 passed.

## 2. Tests

* `tests/test_l5_btc5m_profit_lock.py`: **59 passed**, of which 33 are the asymmetric-opening tests in section 1b. `tests/test_l5_btc5m_profit_lock_package.py`: **9 passed**. It covers:
  * floor, reservation and fees;
  * high-water;
  * reversal and monotonic markets;
  * partial fills, the cancel race, and a late fill;
  * the four retain fracs (pure and executor);
  * no-lock parity, fuzzed over up to 1,500 random states;
  * byte-identical reports with the flag unset, `OFF` and `on`;
  * identical placements with the flag ON and no lock;
  * locked refusal;
  * restart rebuild;
  * fail-closed paths (UNCERTAIN, inventory mismatch, bad params) with cancels still executing;
  * a Dockerfile COPY check.
* Targeted safety and preflight suites: prearm headroom and watchdog, persistent mode, hard expiry, runner and runner scenarios, winwin (3 files), Dockerfile import closure, dockerignore, fcv, execution, image deps, strategy isolation, undefined names, ac steplog, end-to-end, one-submission claim, latch reset, favorite accumulation.
  * **Base cfc9c68c7: 767 passed.**
  * **This branch: 793 passed (767 + 26), 0 failed** (first commit).
  * After the asymmetric-opening work, the same suites plus five package suites (daily headroom, maker-only, accumulation-all, adaptive completion, larger package; 64 tests) gave **899 passed, 0 failed** (= 767 + 64 + 68 new).
  * The full suite was not run, per instruction (shared disk, another agent running it).

## 3. Offline replay (MODELLED)

Tool: `tools/replay_profit_lock.py`. It uses the replay rules of `dev/l5-btc5m-accum-controller` at **cef0ab41** (the logged-cancel fix):
* logged cancels are applied exactly via `order_token`;
* conservative whole-order fills (one tick through on a later STEP book);
* per step: fills, then cancels, then places.

Inputs are the sanitized replay_baseline files (scratchpad only; sha256 in replay_baseline/MANIFEST.json).

* **base** = every logged placement, which is the exact deployed decision tape.
* **lock_r** = the same tape, with each placement passed through `PL.gate()` at its own step, using replay inventory, all replay-resting orders reserved, and maker fee 0.
* The lock arms are a **filter only**. A refused order never exists, but the logged controller's later decisions are kept as logged. A live controller would have reacted differently, so this is an approximation.

Outcomes:
* fcvab24 uses venue outcomes (`venue_settled_61.tsv`, publisher `VENUE_SETTLEMENT_PX`).
* dsab24 and dsob24 use the lane's own-oracle outcomes. These are the prior post-lock variants, with DYN_SIZE replenishment ALTERNATE: they are **not** the bd3 config.


### fcvab24 (exact bd3bfbe9 tape): 23 windows (outcome source: 23 venue / 0 own-oracle)

| arm | settled net $ (MODELLED) | $/window | matched $ | residual $ | placements refused | paired diff vs base $/window [95% CI] |
|---|---|---|---|---|---|---|
| live tape (logged fills) | +0.1338 | +0.0058 | +0.2673 | -0.1335 | - | - |
| base | -0.3085 | -0.0134 | +0.1824 | -0.4909 | 0 | - |
| lock_0.5 | -0.3089 | -0.0134 | +0.1370 | -0.4459 | 45 | -0.00002 [-0.00266, +0.00263] |
| lock_0.75 | -0.3067 | -0.0133 | +0.1338 | -0.4405 | 47 | +0.00008 [-0.00254, +0.00270] |
| lock_0.9 | -0.3067 | -0.0133 | +0.1338 | -0.4405 | 47 | +0.00008 [-0.00254, +0.00270] |
| lock_1.0 | -0.3067 | -0.0133 | +0.1338 | -0.4405 | 47 | +0.00008 [-0.00254, +0.00270] |

replay-vs-live gap (live tape - replay base): +0.4423 total, +0.0192/window, mean |gap| 0.0302/window

### dsab24 (DYN_SIZE ALTERNATE): 23 windows (outcome source: 0 venue / 23 own-oracle)

| arm | settled net $ (MODELLED) | $/window | matched $ | residual $ | placements refused | paired diff vs base $/window [95% CI] |
|---|---|---|---|---|---|---|
| live tape (logged fills) | -0.0255 | -0.0011 | +0.3358 | -0.3613 | - | - |
| base | -0.3380 | -0.0147 | +0.2153 | -0.5533 | 0 | - |
| lock_0.5 | -0.5719 | -0.0249 | +0.1519 | -0.7238 | 40 | -0.01017 [-0.05110, +0.03076] |
| lock_0.75 | -0.5707 | -0.0248 | +0.1434 | -0.7141 | 41 | -0.01012 [-0.05105, +0.03081] |
| lock_0.9 | -0.5637 | -0.0245 | +0.0966 | -0.6603 | 42 | -0.00981 [-0.05083, +0.03121] |
| lock_1.0 | -0.5637 | -0.0245 | +0.0966 | -0.6603 | 42 | -0.00981 [-0.05083, +0.03121] |

replay-vs-live gap (live tape - replay base): +0.3125 total, +0.0136/window, mean |gap| 0.0647/window

### dsob24 x2 (DYN_SIZE ALTERNATE): 48 windows (outcome source: 0 venue / 48 own-oracle)

| arm | settled net $ (MODELLED) | $/window | matched $ | residual $ | placements refused | paired diff vs base $/window [95% CI] |
|---|---|---|---|---|---|---|
| live tape (logged fills) | -0.0999 | -0.0021 | +0.9829 | -1.0828 | - | - |
| base | -1.3330 | -0.0278 | +0.6422 | -1.9752 | 0 | - |
| lock_0.5 | -0.4814 | -0.0100 | +0.4690 | -0.9504 | 64 | +0.01774 [+0.00305, +0.03243] |
| lock_0.75 | -0.4815 | -0.0100 | +0.4689 | -0.9504 | 68 | +0.01774 [+0.00305, +0.03243] |
| lock_0.9 | -0.4815 | -0.0100 | +0.4689 | -0.9504 | 68 | +0.01774 [+0.00305, +0.03243] |
| lock_1.0 | -0.4815 | -0.0100 | +0.4689 | -0.9504 | 68 | +0.01774 [+0.00305, +0.03243] |

replay-vs-live gap (live tape - replay base): +1.2331 total, +0.0257/window, mean |gap| 0.0653/window

### Breakdown by opening price bucket (side price of the first logged placement), all 94 windows

| bucket | windows | live tape | base | lock_0.5 | lock_0.75 | lock_0.9 | lock_1.0 | base residual | lock_1.0 residual |
|---|---|---|---|---|---|---|---|---|---|
| 0.25-0.35 | 19 | -0.1599 | -0.4949 | -0.3762 | -0.3741 | -0.3741 | -0.3741 | -0.6051 | -0.4451 |
| 0.35-0.45 | 33 | +0.3748 | -0.1178 | +0.5283 | +0.5295 | +0.5365 | +0.5365 | -0.7602 | +0.0646 |
| 0.45-0.55 | 22 | -0.1764 | -0.9735 | -0.9315 | -0.9315 | -0.9315 | -0.9315 | -1.0886 | -0.9919 |
| 0.55-0.65 | 8 | +0.0786 | -0.3552 | -0.1999 | -0.1999 | -0.1999 | -0.1999 | -0.4065 | -0.2382 |
| 0.65-0.75 | 1 | -0.0210 | -0.0014 | -0.0014 | -0.0014 | -0.0014 | -0.0014 | +0.0000 | +0.0000 |
| <0.25 | 11 | -0.0877 | -0.0367 | -0.3815 | -0.3815 | -0.3815 | -0.3815 | -0.1590 | -0.4406 |

### Breakdown by window class (base replay fills; inactive = no placement), all 94 windows

| class | windows | live tape | base | lock_0.5 | lock_0.75 | lock_0.9 | lock_1.0 | base residual | lock_1.0 residual |
|---|---|---|---|---|---|---|---|---|---|
| one-sided | 22 | -0.6097 | -1.3964 | -1.3964 | -1.3964 | -1.3964 | -1.3964 | -1.3964 | -1.3964 |
| two-sided | 72 | +0.6181 | -0.5831 | +0.0342 | +0.0375 | +0.0445 | +0.0445 | -1.6230 | -0.6548 |

### Breakdown by time remaining at placement (settled value of the fills placed in that bucket), all 94 windows

| time remaining | live tape | base | lock_0.5 | lock_0.75 | lock_0.9 | lock_1.0 |
|---|---|---|---|---|---|---|
| rem>200s | +0.0728 | -0.5502 | -1.0825 | -1.0811 | -1.0811 | -1.0811 |
| rem 100-200s | -0.1244 | -0.8764 | -0.4081 | -0.4062 | -0.4062 | -0.4062 |
| rem<=100s | +0.0600 | -0.5529 | +0.1284 | +0.1284 | +0.1354 | +0.1354 |

Windows with STEP lines but no outcome (excluded from P&L): 0

### Per window (settled net $, MODELLED except live)

| set | window | open bucket | class | outcome src | live tape | base | lock_0.5 | lock_0.75 | lock_0.9 | lock_1.0 | refused (0.5/0.75/0.9/1.0) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| fcvab24 | 2026-12-11-0550z | 0.55-0.65 | two-sided | venue | +0.0162 | -0.0650 | -0.0650 | -0.0650 | -0.0650 | -0.0650 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0555z | 0.45-0.55 | two-sided | venue | -0.0047 | -0.0047 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | 2/2/2/2 |
| fcvab24 | 2026-12-11-0605z | 0.45-0.55 | two-sided | venue | -0.0026 | +0.0051 | +0.0050 | +0.0050 | +0.0050 | +0.0050 | 13/13/13/13 |
| fcvab24 | 2026-12-11-0610z | <0.25 | two-sided | venue | +0.0144 | +0.0038 | +0.0038 | +0.0038 | +0.0038 | +0.0038 | 1/1/1/1 |
| fcvab24 | 2026-12-11-0615z | 0.35-0.45 | two-sided | venue | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0620z | 0.25-0.35 | two-sided | venue | -0.0050 | -0.0132 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 4/4/4/4 |
| fcvab24 | 2026-12-11-0625z | 0.25-0.35 | two-sided | venue | -0.0072 | -0.0072 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 3/3/3/3 |
| fcvab24 | 2026-12-11-0630z | 0.35-0.45 | two-sided | venue | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | 1/1/1/1 |
| fcvab24 | 2026-12-11-0635z | 0.35-0.45 | two-sided | venue | +0.0032 | -0.0378 | -0.0378 | -0.0378 | -0.0378 | -0.0378 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0640z | 0.35-0.45 | two-sided | venue | +0.0118 | +0.0990 | +0.0990 | +0.0990 | +0.0990 | +0.0990 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0645z | 0.45-0.55 | two-sided | venue | +0.0238 | +0.0502 | +0.0502 | +0.0502 | +0.0502 | +0.0502 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0650z | 0.55-0.65 | two-sided | venue | +0.0030 | -0.1057 | -0.1057 | -0.1057 | -0.1057 | -0.1057 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0655z | 0.45-0.55 | two-sided | venue | +0.0096 | +0.0086 | +0.0086 | +0.0086 | +0.0086 | +0.0086 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0700z | 0.45-0.55 | two-sided | venue | +0.0162 | +0.0162 | +0.0162 | +0.0162 | +0.0162 | +0.0162 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0705z | <0.25 | two-sided | venue | +0.0035 | +0.0057 | +0.0035 | +0.0035 | +0.0035 | +0.0035 | 2/2/2/2 |
| fcvab24 | 2026-12-11-0710z | 0.35-0.45 | two-sided | venue | +0.0042 | +0.0042 | +0.0038 | +0.0038 | +0.0038 | +0.0038 | 2/2/2/2 |
| fcvab24 | 2026-12-11-0715z | 0.45-0.55 | two-sided | venue | +0.0227 | +0.0227 | +0.0017 | +0.0017 | +0.0017 | +0.0017 | 1/1/1/1 |
| fcvab24 | 2026-12-11-0720z | 0.35-0.45 | two-sided | venue | +0.0073 | -0.0196 | -0.0224 | -0.0224 | -0.0224 | -0.0224 | 10/10/10/10 |
| fcvab24 | 2026-12-11-0725z | 0.35-0.45 | two-sided | venue | +0.0590 | -0.1790 | -0.1790 | -0.1790 | -0.1790 | -0.1790 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0730z | 0.55-0.65 | one-sided | venue | +0.0008 | -0.0519 | -0.0519 | -0.0519 | -0.0519 | -0.0519 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0735z | 0.55-0.65 | two-sided | venue | +0.0080 | +0.0080 | +0.0048 | +0.0048 | +0.0048 | +0.0048 | 2/2/2/2 |
| fcvab24 | 2026-12-11-0740z | 0.25-0.35 | one-sided | venue | -0.0624 | -0.0624 | -0.0624 | -0.0624 | -0.0624 | -0.0624 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0745z | 0.25-0.35 | two-sided | venue | +0.0056 | +0.0081 | +0.0027 | +0.0049 | +0.0049 | +0.0049 | 4/6/6/6 |
| dsab24 | 2026-12-11-1400z | 0.25-0.35 | one-sided | own | +0.0024 | -0.0150 | -0.0150 | -0.0150 | -0.0150 | -0.0150 | 0/0/0/0 |
| dsab24 | 2026-12-11-1405z | 0.45-0.55 | one-sided | own | +0.0081 | -0.0956 | -0.0956 | -0.0956 | -0.0956 | -0.0956 | 0/0/0/0 |
| dsab24 | 2026-12-11-1410z | 0.35-0.45 | one-sided | own | -0.0068 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | 0/0/0/0 |
| dsab24 | 2026-12-11-1415z | 0.45-0.55 | one-sided | own | +0.0059 | -0.0627 | -0.0627 | -0.0627 | -0.0627 | -0.0627 | 0/0/0/0 |
| dsab24 | 2026-12-11-1420z | 0.55-0.65 | two-sided | own | -0.0072 | -0.0072 | -0.0072 | -0.0072 | -0.0072 | -0.0072 | 0/0/0/0 |
| dsab24 | 2026-12-11-1425z | <0.25 | two-sided | own | -0.0110 | -0.1300 | -0.0360 | -0.0360 | -0.0360 | -0.0360 | 5/5/5/5 |
| dsab24 | 2026-12-11-1430z | 0.35-0.45 | two-sided | own | +0.0064 | +0.0030 | +0.0016 | +0.0028 | +0.0028 | +0.0028 | 8/9/9/9 |
| dsab24 | 2026-12-11-1435z | 0.65-0.75 | two-sided | own | -0.0210 | -0.0014 | -0.0014 | -0.0014 | -0.0014 | -0.0014 | 0/0/0/0 |
| dsab24 | 2026-12-11-1440z | 0.35-0.45 | two-sided | own | +0.0032 | -0.0212 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 5/5/5/5 |
| dsab24 | 2026-12-11-1445z | 0.45-0.55 | two-sided | own | +0.0036 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 0/0/0/0 |
| dsab24 | 2026-12-11-1450z | 0.25-0.35 | two-sided | own | +0.0118 | +0.0286 | +0.0286 | +0.0286 | +0.0286 | +0.0286 | 0/0/0/0 |
| dsab24 | 2026-12-11-1455z | 0.35-0.45 | two-sided | own | +0.0036 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 1/1/1/1 |
| dsab24 | 2026-12-11-1500z | 0.45-0.55 | two-sided | own | +0.0036 | -0.0016 | -0.0016 | -0.0016 | -0.0016 | -0.0016 | 0/0/0/0 |
| dsab24 | 2026-12-11-1505z | <0.25 | two-sided | own | +0.0059 | +0.4594 | +0.0024 | +0.0024 | +0.0024 | +0.0024 | 15/15/15/15 |
| dsab24 | 2026-12-11-1510z | 0.35-0.45 | two-sided | own | +0.0052 | +0.0562 | +0.0562 | +0.0562 | +0.0562 | +0.0562 | 1/1/1/1 |
| dsab24 | 2026-12-11-1515z | 0.35-0.45 | two-sided | own | +0.0887 | -0.0283 | +0.0257 | +0.0257 | +0.0327 | +0.0327 | 2/2/3/3 |
| dsab24 | 2026-12-11-1520z | 0.25-0.35 | one-sided | own | +0.0035 | -0.0294 | -0.0294 | -0.0294 | -0.0294 | -0.0294 | 0/0/0/0 |
| dsab24 | 2026-12-11-1525z | <0.25 | two-sided | own | +0.0174 | -0.0626 | -0.0626 | -0.0626 | -0.0626 | -0.0626 | 0/0/0/0 |
| dsab24 | 2026-12-11-1535z | <0.25 | one-sided | own | -0.0090 | -0.0175 | -0.0175 | -0.0175 | -0.0175 | -0.0175 | 0/0/0/0 |
| dsab24 | 2026-12-11-1540z | 0.45-0.55 | two-sided | own | -0.0315 | -0.2437 | -0.2437 | -0.2437 | -0.2437 | -0.2437 | 0/0/0/0 |
| dsab24 | 2026-12-11-1545z | 0.35-0.45 | two-sided | own | -0.0485 | -0.0485 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | 3/3/3/3 |
| dsab24 | 2026-12-11-1550z | 0.35-0.45 | two-sided | own | +0.0054 | +0.0518 | +0.0518 | +0.0518 | +0.0518 | +0.0518 | 0/0/0/0 |
| dsab24 | 2026-12-11-1555z | 0.25-0.35 | two-sided | own | -0.0652 | -0.1327 | -0.1327 | -0.1327 | -0.1327 | -0.1327 | 0/0/0/0 |
| dsob24 | 2026-12-11-1605z | 0.35-0.45 | two-sided | own | +0.0843 | -0.0777 | +0.0663 | +0.0663 | +0.0663 | +0.0663 | 5/5/5/5 |
| dsob24 | 2026-12-11-1610z | 0.25-0.35 | one-sided | own | -0.0045 | -0.0589 | -0.0589 | -0.0589 | -0.0589 | -0.0589 | 0/0/0/0 |
| dsob24 | 2026-12-11-1615z | 0.45-0.55 | one-sided | own | -0.1377 | -0.2727 | -0.2727 | -0.2727 | -0.2727 | -0.2727 | 0/0/0/0 |
| dsob24 | 2026-12-11-1620z | 0.45-0.55 | one-sided | own | -0.0440 | -0.0954 | -0.0954 | -0.0954 | -0.0954 | -0.0954 | 0/0/0/0 |
| dsob24 | 2026-12-11-1625z | <0.25 | one-sided | own | -0.1098 | -0.3027 | -0.3027 | -0.3027 | -0.3027 | -0.3027 | 0/0/0/0 |
| dsob24 | 2026-12-11-1630z | 0.35-0.45 | one-sided | own | +0.0484 | +0.4127 | +0.4127 | +0.4127 | +0.4127 | +0.4127 | 0/0/0/0 |
| dsob24 | 2026-12-11-1635z | 0.35-0.45 | two-sided | own | -0.1356 | -0.1356 | +0.0084 | +0.0084 | +0.0084 | +0.0084 | 3/3/3/3 |
| dsob24 | 2026-12-11-1640z | 0.45-0.55 | two-sided | own | -0.0027 | -0.0027 | -0.0027 | -0.0027 | -0.0027 | -0.0027 | 0/0/0/0 |
| dsob24 | 2026-12-11-1645z | 0.35-0.45 | one-sided | own | -0.1230 | -0.1230 | -0.1230 | -0.1230 | -0.1230 | -0.1230 | 0/0/0/0 |
| dsob24 | 2026-12-11-1650z | 0.35-0.45 | two-sided | own | +0.0099 | +0.0571 | +0.0571 | +0.0571 | +0.0571 | +0.0571 | 0/0/0/0 |
| dsob24 | 2026-12-11-1655z | <0.25 | one-sided | own | -0.0075 | -0.0075 | -0.0075 | -0.0075 | -0.0075 | -0.0075 | 0/0/0/0 |
| dsob24 | 2026-12-11-1700z | 0.45-0.55 | two-sided | own | +0.0027 | -0.0071 | +0.0027 | +0.0027 | +0.0027 | +0.0027 | 1/1/1/1 |
| dsob24 | 2026-12-11-1705z | 0.25-0.35 | two-sided | own | +0.0168 | -0.0606 | -0.0606 | -0.0606 | -0.0606 | -0.0606 | 0/0/0/0 |
| dsob24 | 2026-12-11-1710z | <0.25 | two-sided | own | +0.0030 | +0.0510 | +0.0510 | +0.0510 | +0.0510 | +0.0510 | 0/0/0/0 |
| dsob24 | 2026-12-11-1715z | 0.35-0.45 | two-sided | own | +0.1446 | +0.2502 | +0.2502 | +0.2502 | +0.2502 | +0.2502 | 0/0/0/0 |
| dsob24 | 2026-12-11-1720z | 0.35-0.45 | two-sided | own | +0.0106 | +0.0100 | +0.0100 | +0.0100 | +0.0100 | +0.0100 | 1/1/1/1 |
| dsob24 | 2026-12-11-1725z | 0.35-0.45 | two-sided | own | +0.0096 | +0.0096 | +0.0096 | +0.0096 | +0.0096 | +0.0096 | 0/0/0/0 |
| dsob24 | 2026-12-11-1730z | 0.45-0.55 | one-sided | own | +0.0096 | -0.0872 | -0.0872 | -0.0872 | -0.0872 | -0.0872 | 0/0/0/0 |
| dsob24 | 2026-12-11-1735z | 0.35-0.45 | two-sided | own | +0.1560 | +0.2316 | +0.2316 | +0.2316 | +0.2316 | +0.2316 | 0/0/0/0 |
| dsob24 | 2026-12-11-1740z | 0.45-0.55 | two-sided | own | +0.0054 | -0.0403 | -0.0403 | -0.0403 | -0.0403 | -0.0403 | 0/0/0/0 |
| dsob24 | 2026-12-11-1745z | 0.55-0.65 | two-sided | own | +0.0165 | -0.0432 | +0.0183 | +0.0183 | +0.0183 | +0.0183 | 1/1/1/1 |
| dsob24 | 2026-12-11-1750z | <0.25 | two-sided | own | +0.0033 | -0.0099 | -0.0099 | -0.0099 | -0.0099 | -0.0099 | 0/0/0/0 |
| dsob24 | 2026-12-11-1755z | 0.35-0.45 | two-sided | own | +0.0096 | -0.0768 | +0.0072 | +0.0072 | +0.0072 | +0.0072 | 1/1/1/1 |
| dsob24 | 2026-12-11-1800z | 0.25-0.35 | two-sided | own | +0.0031 | +0.1112 | +0.1112 | +0.1112 | +0.1112 | +0.1112 | 0/0/0/0 |
| dsob24 | 2026-12-11-1830z | 0.35-0.45 | two-sided | own | +0.0022 | -0.0311 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 6/6/6/6 |
| dsob24 | 2026-12-11-1835z | 0.35-0.45 | two-sided | own | +0.0252 | -0.0330 | -0.0330 | -0.0330 | -0.0330 | -0.0330 | 0/0/0/0 |
| dsob24 | 2026-12-11-1840z | 0.45-0.55 | two-sided | own | +0.0080 | -0.0110 | +0.0080 | +0.0080 | +0.0080 | +0.0080 | 2/2/2/2 |
| dsob24 | 2026-12-11-1845z | 0.25-0.35 | two-sided | own | +0.0050 | +0.0550 | +0.0550 | +0.0550 | +0.0550 | +0.0550 | 0/0/0/0 |
| dsob24 | 2026-12-11-1850z | 0.45-0.55 | one-sided | own | +0.0063 | -0.0414 | -0.0414 | -0.0414 | -0.0414 | -0.0414 | 0/0/0/0 |
| dsob24 | 2026-12-11-1855z | 0.35-0.45 | two-sided | own | +0.0296 | -0.1099 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 9/9/9/9 |
| dsob24 | 2026-12-11-1900z | 0.25-0.35 | two-sided | own | +0.0048 | -0.0342 | +0.0029 | +0.0028 | +0.0028 | +0.0028 | 7/11/11/11 |
| dsob24 | 2026-12-11-1905z | 0.55-0.65 | two-sided | own | +0.0123 | -0.2227 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 5/5/5/5 |
| dsob24 | 2026-12-11-1910z | <0.25 | two-sided | own | +0.0021 | -0.0264 | -0.0060 | -0.0060 | -0.0060 | -0.0060 | 6/6/6/6 |
| dsob24 | 2026-12-11-1915z | 0.25-0.35 | two-sided | own | -0.0472 | -0.0710 | -0.0710 | -0.0710 | -0.0710 | -0.0710 | 0/0/0/0 |
| dsob24 | 2026-12-11-1920z | 0.25-0.35 | one-sided | own | -0.0096 | -0.0096 | -0.0096 | -0.0096 | -0.0096 | -0.0096 | 0/0/0/0 |
| dsob24 | 2026-12-11-1925z | 0.35-0.45 | two-sided | own | +0.0068 | -0.0408 | -0.0408 | -0.0408 | -0.0408 | -0.0408 | 0/0/0/0 |
| dsob24 | 2026-12-11-1930z | 0.45-0.55 | two-sided | own | -0.0050 | -0.0220 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 5/5/5/5 |
| dsob24 | 2026-12-11-1935z | 0.35-0.45 | one-sided | own | -0.0323 | -0.1896 | -0.1896 | -0.1896 | -0.1896 | -0.1896 | 0/0/0/0 |
| dsob24 | 2026-12-11-1940z | 0.25-0.35 | one-sided | own | -0.0217 | -0.0394 | -0.0394 | -0.0394 | -0.0394 | -0.0394 | 0/0/0/0 |
| dsob24 | 2026-12-11-1945z | 0.35-0.45 | two-sided | own | +0.0174 | -0.0685 | -0.0685 | -0.0685 | -0.0685 | -0.0685 | 0/0/0/0 |
| dsob24 | 2026-12-11-1950z | 0.25-0.35 | two-sided | own | +0.0028 | -0.0128 | -0.0128 | -0.0128 | -0.0128 | -0.0128 | 0/0/0/0 |
| dsob24 | 2026-12-11-1955z | 0.25-0.35 | two-sided | own | +0.0133 | -0.1452 | -0.0932 | -0.0932 | -0.0932 | -0.0932 | 4/4/4/4 |
| dsob24 | 2026-12-11-2000z | 0.45-0.55 | two-sided | own | +0.0111 | +0.0586 | +0.0586 | +0.0586 | +0.0586 | +0.0586 | 0/0/0/0 |
| dsob24 | 2026-12-11-2005z | 0.35-0.45 | two-sided | own | +0.0040 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | 0/0/0/0 |
| dsob24 | 2026-12-11-2010z | 0.35-0.45 | one-sided | own | -0.0416 | -0.0500 | -0.0500 | -0.0500 | -0.0500 | -0.0500 | 0/0/0/0 |
| dsob24 | 2026-12-11-2015z | 0.45-0.55 | one-sided | own | -0.0848 | -0.1504 | -0.1504 | -0.1504 | -0.1504 | -0.1504 | 0/0/0/0 |
| dsob24 | 2026-12-11-2020z | 0.25-0.35 | two-sided | own | -0.0062 | -0.0062 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 2/2/2/2 |
| dsob24 | 2026-12-11-2025z | 0.55-0.65 | two-sided | own | +0.0290 | +0.1325 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | 6/6/6/6 |

Breakdown notes:
* The tape holds only windows with STEP lines, and every one of them placed at least one order. So there are **0 inactive windows** in the tape.
* Windows that never stepped (for example fcvab24's 24th planned window) are not in the inputs.
* One-sided windows never lock, so they are identical across arms. All of the lock's effect is in two-sided windows: −0.5831 → +0.0445 at lock_1.0. Most of that comes from dsob24.
* By opening bucket:
  * the gain is in 0.35–0.45 (+0.65) and 0.55–0.65 (+0.16);
  * the lock loses in <0.25 (−0.34, 11 windows);
  * 0.45–0.55 is roughly flat.
* By time remaining: the lock loses on early placements (more than 200 s left: −0.53) and gains on later ones (100–200 s left: +0.47; 100 s or less: +0.69).
* All of these groups are small, and every difference is inside the replay gap.

### Reading

* **fcvab24 (exact baseline tape):**
  * The lock arms are statistically indistinguishable from base: +0.00008/window, CI [−0.0025, +0.0027].
  * The lock refuses 45–47 placements in 12 windows. Residual loss falls from −0.4909 to −0.4405, but matched margin falls by about the same amount.
  * The other 11 windows have 0 refusals and give results identical to base, which is the no-lock parity check.
* **dsab24:** about −0.010/window, CI includes 0.
* **dsob24 ×2:** +0.0177/window, CI [+0.003, +0.032]. Residual loss falls from −1.98 to −0.95.
  * This is the only CI that excludes 0, and it is on the DYN_SIZE replenishment variants, not the baseline config.
  * Mechanically, the lock stops replenishment adds after a lock, which is the behaviour those campaigns lost on.
* **retain_frac barely matters (0.5 ≈ 0.75 ≈ 0.9 ≈ 1.0).**
  * Most refusals come from rule (2): no edge at mid and not raising the floor. Or the add would push the floor far below any of the four thresholds.
  * The four arms differ in at most 2–4 placements per set.
  * There is no basis for choosing among them from this data. No automatic live selection is made, and the default stays 1.0.

### Replay uncertainty (not corrected)

Replay-vs-live gap (live tape − replay base, same windows):

| set | total | per window |
|---|---|---|
| fcvab24 | +0.44 | +0.019 |
| dsab24 | +0.31 | +0.014 |
| dsob24 | +1.23 | +0.026 |

* The mean absolute gap is 0.03–0.065 per window.
* This matches the ~0.02/window that remains after the cancel fix, which fcv_safety RESULT §4 attributes to intra-step fills, queue position and the fill rule.
* Every paired lock-vs-base difference on the baseline tape is far inside that gap. The dsob24 effect (+0.018/window) is about the same size as the gap.
* **No blanket correction applied.** The replay has no parity with live, and none of these numbers can be promoted.

## 4. Status and blockers

* No accumulation or lock rule is established. The replay supports at most: "the lock is roughly neutral on the baseline tape, and limits residual loss on replenishment tapes". That is modelled evidence only.
* Live validation needs everything in `PACKAGE_DRAFT.md`:
  * headroom must be positive (currently **−9.18**);
  * the account must be RECONCILED;
  * the owner must approve the exact SHA, windows and limits.
* `scripts/l5_btc5m_arming_package.py` now emits the flag with `--profit-lock-retain`. The variables still need owner approval like any other value.

## Reproduce

```
python3 analysis/l5/btc5m/profit_lock/tools/replay_profit_lock.py analysis/l5/btc5m/profit_lock/venue_settled_61.tsv <scratch>/sanitized
python3 -m pytest -q tests/test_l5_btc5m_profit_lock.py
```

## 5. Profit-funded active accumulation and the A/B/C replay (owner request, 2026-12-12)

### Component (default OFF)

* `src/l5_btc5m_profit_accum.py` (pure). Executor hook: `_profit_accum_step`, which runs only with `L5_BTC5M_PROFIT_ACCUM=ON`. Params come from `L5_BTC5M_PROFIT_ACCUM_PARAMS`. The Dockerfile copies the module.
* Package flags: `--profit-accum [--profit-accum-upside-spend 0|1]`. The package refuses `--profit-accum` without `--profit-lock-retain`, because the veto is mandatory.
* **Budget = reserved floor − retain_frac × hw**, computed only once hw > 0. The reservation covers every outstanding order (resting, cancel in flight, UNCERTAIN). The accumulation order itself is excluded only while it is being kept or replaced, and a replacement is placed only after the old order is terminal. So there is never more than one, and budget is never spent twice.
* **Two candidate types, each classified on every decision** (`class` in the step trace):
  * **FLOOR_RAISING**: the reserved floor rises. It needs no secured budget. It is sized by the light-side gap, `max_downside_usd` (0.20) and the existing unmatched cap. The usual case is a COMPLEMENT at `min(lot-derived px_max, light-side bid)`.
  * **UPSIDE_SPEND**: the floor falls but stays ≥ retain_frac × hw, in exchange for positive EV at the mid. It draws **only** on the secured budget (q·px + fee ≤ budget). The usual case is a SWING, where a side's bid has moved cheap relative to the other side's unmatched lot cost. Setting `{"upside_spend": 0}` disables UPSIDE_SPEND on its own.
* Every candidate is maker-only (price ≤ the side's bid). It passes the profit-lock veto inside `propose`, then again in the executor on the current state, then `_place`, which enforces all caps, the post-only guard and arming. Opening rules are unchanged.
* It fails closed on stale or uncertain state: nothing is added, and our own resting accumulation order is still cancelled by exact id. With the flag OFF, reports are byte-identical.
* **The accepted high-water conditions are now tested explicitly:**
  * every admission decision reserves resting and cancel-in-flight orders before it is made (`n_reserved`; `floor_before` equals the reserved floor);
  * after a restart the high-water equals the high-water before it, including when the current floor is below it (0.0405 < hw 0.068), and the verdict is the same.

### Tests

* `tests/test_l5_btc5m_profit_accum.py`: **27 passed**. It covers:
  * asymmetric starts 20/80, 30/70, 40/60 and mirrors;
  * reversal (swing capture);
  * monotonic moves;
  * partial fills with pending;
  * the cancel race (fill after cancel is booked once);
  * restart (no duplicate order);
  * no opportunity, and too late in the window;
  * budget exhaustion;
  * the UPSIDE_SPEND switch;
  * the veto, fuzzed over 400 states;
  * flag-OFF parity;
  * the two high-water conditions.
* Package: 13 passed.
* All targeted suites: **930 passed, 0 failed**: 767 from the original safety/preflight set, 64 package suites, and 99 profit-lock and accumulation tests.

### A/B/C replay (`tools/replay_abc.py`, cef0ab41 rules, MODELLED)

* A = the exact logged tape. For the PRIMARY set this is fcvab24 at 05:50Z with the bd3bfbe9 config.
* B = A plus the veto, at retain 1.0.
* C = B plus active accumulation, at retain 1.0.
* B0.5 and C0.5 repeat B and C at retain 0.5. At retain 1.0 the secured budget is never positive (floor ≤ hw), so UPSIDE_SPEND cannot occur. The 0.5 rows are the only ones that exercise it.
* **Fill-model assumptions for C's NEW orders** (identical to the logged orders):
  * whole-order fill only when a later 5 s STEP book trades one tick through the price;
  * no queue position, no partial or intra-step fills, maker fee 0;
  * replay caps: exposure ≤ 2.00, ≤ 2 resting orders, unmatched 0.40, max downside 0.20 per order, no add after 270 s.
  * New orders rest at or below the bid, so they fill only on a later move against them. The model includes that adverse selection. It does not include queue position or intra-step fills, which make up about half of the replay gap.
* Every table includes ALL windows, including those that never reach a positive floor. The per-class "settled contribution" is each fill valued on its own (q·(win − px)). A FLOOR_RAISING fill raises the minimum over outcomes but loses on its own when the heavy side wins.


#### PRIMARY fcvab24 (exact bd3bfbe9 tape, venue): 23 windows (all windows, incl. never-locked)

| config | settled net $ | $/window | matched $ | residual $ | capital-time $·s/window | paired diff vs A $/window [95% CI] |
|---|---|---|---|---|---|---|
| live tape | +0.1338 | +0.0058 | +0.2673 | -0.1335 | - | - |
| A | -0.3085 | -0.0134 | +0.1824 | -0.4909 | 22.0 | - |
| B | -0.3067 | -0.0133 | +0.1338 | -0.4405 | 21.0 | +0.00008 [-0.00254, +0.00270] |
| C | -0.2359 | -0.0103 | +0.1199 | -0.3558 | 21.8 | +0.00316 [-0.00145, +0.00776] |
| B0.5 | -0.3089 | -0.0134 | +0.1370 | -0.4459 | 21.0 | -0.00002 [-0.00266, +0.00263] |
| C0.5 | -0.2537 | -0.0110 | +0.1501 | -0.4038 | 21.9 | +0.00238 [-0.00227, +0.00703] |

replay gap (live tape - A): +0.4423 total, +0.0192/window (not corrected)

| config | C class | orders placed | filled $ deployed | settled contribution $ |
|---|---|---|---|---|
| C | FLOOR_RAISING | 4 | 0.2392 | +0.0708 |
| C | UPSIDE_SPEND | 0 | 0.0000 | +0.0000 |
| C0.5 | FLOOR_RAISING | 14 | 0.2498 | +0.0602 |
| C0.5 | UPSIDE_SPEND | 8 | 0.0150 | -0.0050 |

#### HOLDOUT larger24+acab24 (earlier configs, venue): 38 windows (all windows, incl. never-locked)

| config | settled net $ | $/window | matched $ | residual $ | capital-time $·s/window | paired diff vs A $/window [95% CI] |
|---|---|---|---|---|---|---|
| live tape | +0.0434 | +0.0011 | +0.4287 | -0.3853 | - | - |
| A | -0.5931 | -0.0156 | +0.3079 | -0.9010 | 19.1 | - |
| B | -0.5041 | -0.0133 | +0.2005 | -0.7046 | 18.1 | +0.00234 [-0.00090, +0.00559] |
| C | -0.5369 | -0.0141 | +0.1945 | -0.7314 | 18.1 | +0.00148 [-0.00078, +0.00374] |
| B0.5 | -0.4855 | -0.0128 | +0.2141 | -0.6996 | 18.1 | +0.00283 [-0.00021, +0.00587] |
| C0.5 | -0.5397 | -0.0142 | +0.2096 | -0.7493 | 18.2 | +0.00141 [-0.00076, +0.00357] |

replay gap (live tape - A): +0.6365 total, +0.0168/window (not corrected)

| config | C class | orders placed | filled $ deployed | settled contribution $ |
|---|---|---|---|---|
| C | FLOOR_RAISING | 3 | 0.0028 | +0.0072 |
| C | UPSIDE_SPEND | 0 | 0.0000 | +0.0000 |
| C0.5 | FLOOR_RAISING | 18 | 0.0436 | -0.0136 |
| C0.5 | UPSIDE_SPEND | 6 | 0.0106 | -0.0006 |

#### HOLDOUT dsab24/dsob24x2/integ24 (DYN_SIZE configs, own-oracle): 84 windows (all windows, incl. never-locked)

| config | settled net $ | $/window | matched $ | residual $ | capital-time $·s/window | paired diff vs A $/window [95% CI] |
|---|---|---|---|---|---|---|
| live tape | -0.2015 | -0.0024 | +1.4048 | -1.6063 | - | - |
| A | -1.9945 | -0.0237 | +0.9444 | -2.9389 | 30.5 | - |
| B | -1.2907 | -0.0154 | +0.6193 | -1.9100 | 26.6 | +0.00838 [-0.00596, +0.02272] |
| C | -1.5863 | -0.0189 | +0.5844 | -2.1707 | 27.0 | +0.00486 [-0.00993, +0.01965] |
| B0.5 | -1.2988 | -0.0155 | +0.6747 | -1.9735 | 26.6 | +0.00828 [-0.00605, +0.02261] |
| C0.5 | -1.6099 | -0.0192 | +0.6240 | -2.2339 | 27.0 | +0.00458 [-0.01015, +0.01931] |

replay gap (live tape - A): +1.7930 total, +0.0213/window (not corrected)

| config | C class | orders placed | filled $ deployed | settled contribution $ |
|---|---|---|---|---|
| C | FLOOR_RAISING | 17 | 0.4556 | -0.2956 |
| C | UPSIDE_SPEND | 0 | 0.0000 | +0.0000 |
| C0.5 | FLOOR_RAISING | 34 | 0.5877 | -0.2877 |
| C0.5 | UPSIDE_SPEND | 11 | 0.0219 | -0.0219 |

#### PRIMARY by opening price bucket

| bucket | windows | live | A | B | C |
|---|---|---|---|---|---|
| 0.25-0.35 | 4 | -0.0690 | -0.0747 | -0.0519 | -0.0519 |
| 0.35-0.45 | 7 | +0.0919 | -0.1268 | -0.1300 | -0.0648 |
| 0.45-0.55 | 6 | +0.0650 | +0.0981 | +0.0857 | +0.0857 |
| 0.55-0.65 | 4 | +0.0280 | -0.2146 | -0.2178 | -0.2178 |
| <0.25 | 2 | +0.0179 | +0.0095 | +0.0073 | +0.0129 |

#### PRIMARY by time remaining at placement (settled value of fills placed then)

| time remaining | live | A | B | C |
|---|---|---|---|---|
| rem>200s | +0.0829 | -0.1169 | -0.0968 | -0.0716 |
| rem 100-200s | +0.0945 | +0.1485 | +0.0966 | +0.1366 |
| rem<=100s | -0.0436 | -0.3401 | -0.3065 | -0.3009 |

#### PRIMARY per window

| window | bucket | live | A | B | C | C orders (class) |
|---|---|---|---|---|---|---|
| 2026-12-11-0550z | 0.55-0.65 | +0.0162 | -0.0650 | -0.0650 | -0.0650 | - |
| 2026-12-11-0555z | 0.45-0.55 | -0.0047 | -0.0047 | +0.0040 | +0.0040 | - |
| 2026-12-11-0605z | 0.45-0.55 | -0.0026 | +0.0051 | +0.0050 | +0.0050 | - |
| 2026-12-11-0610z | <0.25 | +0.0144 | +0.0038 | +0.0038 | +0.0094 | FLOOR_RAISING |
| 2026-12-11-0615z | 0.35-0.45 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | - |
| 2026-12-11-0620z | 0.25-0.35 | -0.0050 | -0.0132 | +0.0028 | +0.0028 | - |
| 2026-12-11-0625z | 0.25-0.35 | -0.0072 | -0.0072 | +0.0028 | +0.0028 | - |
| 2026-12-11-0630z | 0.35-0.45 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | - |
| 2026-12-11-0635z | 0.35-0.45 | +0.0032 | -0.0378 | -0.0378 | +0.0022 | FLOOR_RAISING |
| 2026-12-11-0640z | 0.35-0.45 | +0.0118 | +0.0990 | +0.0990 | +0.0990 | - |
| 2026-12-11-0645z | 0.45-0.55 | +0.0238 | +0.0502 | +0.0502 | +0.0502 | - |
| 2026-12-11-0650z | 0.55-0.65 | +0.0030 | -0.1057 | -0.1057 | -0.1057 | - |
| 2026-12-11-0655z | 0.45-0.55 | +0.0096 | +0.0086 | +0.0086 | +0.0086 | - |
| 2026-12-11-0700z | 0.45-0.55 | +0.0162 | +0.0162 | +0.0162 | +0.0162 | - |
| 2026-12-11-0705z | <0.25 | +0.0035 | +0.0057 | +0.0035 | +0.0035 | - |
| 2026-12-11-0710z | 0.35-0.45 | +0.0042 | +0.0042 | +0.0038 | +0.0038 | - |
| 2026-12-11-0715z | 0.45-0.55 | +0.0227 | +0.0227 | +0.0017 | +0.0017 | FLOOR_RAISING |
| 2026-12-11-0720z | 0.35-0.45 | +0.0073 | -0.0196 | -0.0224 | +0.0028 | FLOOR_RAISING |
| 2026-12-11-0725z | 0.35-0.45 | +0.0590 | -0.1790 | -0.1790 | -0.1790 | - |
| 2026-12-11-0730z | 0.55-0.65 | +0.0008 | -0.0519 | -0.0519 | -0.0519 | - |
| 2026-12-11-0735z | 0.55-0.65 | +0.0080 | +0.0080 | +0.0048 | +0.0048 | - |
| 2026-12-11-0740z | 0.25-0.35 | -0.0624 | -0.0624 | -0.0624 | -0.0624 | - |
| 2026-12-11-0745z | 0.25-0.35 | +0.0056 | +0.0081 | +0.0049 | +0.0049 | - |


### Reading and recommendation

* **No configuration is distinguishable from A.**
  * On the primary tape: B +0.0001/window and C +0.0032/window, with CIs [−0.003, +0.003] and [−0.001, +0.008].
  * On the holdouts, every CI includes 0.
  * Every difference is inside the uncorrected replay gap: +0.019/window primary, +0.017 for the earlier-config holdout, +0.021 for the DYN_SIZE holdout.
* **C adds new orders the tape never had**, so it depends more on the fill model than B does.
  * Its FLOOR_RAISING fills settled +0.07 on the primary tape but −0.30 on the DYN_SIZE holdout.
  * UPSIDE_SPEND (retain 0.5) was negative on all three sets, on very small amounts (deployed $0.01–0.02).
* **Recommendation:**
  * If the owner wants a live probe, use **B only**: the veto at retain 1.0, with the accumulation flag absent. It is the smallest change, it only refuses orders, and it adds no new fill-model exposure.
  * Hold C until B (or a C shadow) produces settled live evidence. Run C first with `upside_spend: 0` if it is ever tried.
  * None of this is evidence of profitability.
