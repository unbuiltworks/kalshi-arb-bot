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

## 2. Tests

* `tests/test_l5_btc5m_profit_lock.py`: **26 passed**. It covers:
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
  * **This branch: 793 passed (767 + 26), 0 failed.**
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

### Per window (settled net $, MODELLED except live)

| set | window | outcome src | live tape | base | lock_0.5 | lock_0.75 | lock_0.9 | lock_1.0 | refused (0.5/0.75/0.9/1.0) |
|---|---|---|---|---|---|---|---|---|---|
| fcvab24 | 2026-12-11-0550z | venue | +0.0162 | -0.0650 | -0.0650 | -0.0650 | -0.0650 | -0.0650 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0555z | venue | -0.0047 | -0.0047 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | 2/2/2/2 |
| fcvab24 | 2026-12-11-0605z | venue | -0.0026 | +0.0051 | +0.0050 | +0.0050 | +0.0050 | +0.0050 | 13/13/13/13 |
| fcvab24 | 2026-12-11-0610z | venue | +0.0144 | +0.0038 | +0.0038 | +0.0038 | +0.0038 | +0.0038 | 1/1/1/1 |
| fcvab24 | 2026-12-11-0615z | venue | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0620z | venue | -0.0050 | -0.0132 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 4/4/4/4 |
| fcvab24 | 2026-12-11-0625z | venue | -0.0072 | -0.0072 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 3/3/3/3 |
| fcvab24 | 2026-12-11-0630z | venue | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | +0.0032 | 1/1/1/1 |
| fcvab24 | 2026-12-11-0635z | venue | +0.0032 | -0.0378 | -0.0378 | -0.0378 | -0.0378 | -0.0378 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0640z | venue | +0.0118 | +0.0990 | +0.0990 | +0.0990 | +0.0990 | +0.0990 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0645z | venue | +0.0238 | +0.0502 | +0.0502 | +0.0502 | +0.0502 | +0.0502 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0650z | venue | +0.0030 | -0.1057 | -0.1057 | -0.1057 | -0.1057 | -0.1057 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0655z | venue | +0.0096 | +0.0086 | +0.0086 | +0.0086 | +0.0086 | +0.0086 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0700z | venue | +0.0162 | +0.0162 | +0.0162 | +0.0162 | +0.0162 | +0.0162 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0705z | venue | +0.0035 | +0.0057 | +0.0035 | +0.0035 | +0.0035 | +0.0035 | 2/2/2/2 |
| fcvab24 | 2026-12-11-0710z | venue | +0.0042 | +0.0042 | +0.0038 | +0.0038 | +0.0038 | +0.0038 | 2/2/2/2 |
| fcvab24 | 2026-12-11-0715z | venue | +0.0227 | +0.0227 | +0.0017 | +0.0017 | +0.0017 | +0.0017 | 1/1/1/1 |
| fcvab24 | 2026-12-11-0720z | venue | +0.0073 | -0.0196 | -0.0224 | -0.0224 | -0.0224 | -0.0224 | 10/10/10/10 |
| fcvab24 | 2026-12-11-0725z | venue | +0.0590 | -0.1790 | -0.1790 | -0.1790 | -0.1790 | -0.1790 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0730z | venue | +0.0008 | -0.0519 | -0.0519 | -0.0519 | -0.0519 | -0.0519 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0735z | venue | +0.0080 | +0.0080 | +0.0048 | +0.0048 | +0.0048 | +0.0048 | 2/2/2/2 |
| fcvab24 | 2026-12-11-0740z | venue | -0.0624 | -0.0624 | -0.0624 | -0.0624 | -0.0624 | -0.0624 | 0/0/0/0 |
| fcvab24 | 2026-12-11-0745z | venue | +0.0056 | +0.0081 | +0.0027 | +0.0049 | +0.0049 | +0.0049 | 4/6/6/6 |
| dsab24 | 2026-12-11-1400z | own | +0.0024 | -0.0150 | -0.0150 | -0.0150 | -0.0150 | -0.0150 | 0/0/0/0 |
| dsab24 | 2026-12-11-1405z | own | +0.0081 | -0.0956 | -0.0956 | -0.0956 | -0.0956 | -0.0956 | 0/0/0/0 |
| dsab24 | 2026-12-11-1410z | own | -0.0068 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | -0.0468 | 0/0/0/0 |
| dsab24 | 2026-12-11-1415z | own | +0.0059 | -0.0627 | -0.0627 | -0.0627 | -0.0627 | -0.0627 | 0/0/0/0 |
| dsab24 | 2026-12-11-1420z | own | -0.0072 | -0.0072 | -0.0072 | -0.0072 | -0.0072 | -0.0072 | 0/0/0/0 |
| dsab24 | 2026-12-11-1425z | own | -0.0110 | -0.1300 | -0.0360 | -0.0360 | -0.0360 | -0.0360 | 5/5/5/5 |
| dsab24 | 2026-12-11-1430z | own | +0.0064 | +0.0030 | +0.0016 | +0.0028 | +0.0028 | +0.0028 | 8/9/9/9 |
| dsab24 | 2026-12-11-1435z | own | -0.0210 | -0.0014 | -0.0014 | -0.0014 | -0.0014 | -0.0014 | 0/0/0/0 |
| dsab24 | 2026-12-11-1440z | own | +0.0032 | -0.0212 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 5/5/5/5 |
| dsab24 | 2026-12-11-1445z | own | +0.0036 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 0/0/0/0 |
| dsab24 | 2026-12-11-1450z | own | +0.0118 | +0.0286 | +0.0286 | +0.0286 | +0.0286 | +0.0286 | 0/0/0/0 |
| dsab24 | 2026-12-11-1455z | own | +0.0036 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 1/1/1/1 |
| dsab24 | 2026-12-11-1500z | own | +0.0036 | -0.0016 | -0.0016 | -0.0016 | -0.0016 | -0.0016 | 0/0/0/0 |
| dsab24 | 2026-12-11-1505z | own | +0.0059 | +0.4594 | +0.0024 | +0.0024 | +0.0024 | +0.0024 | 15/15/15/15 |
| dsab24 | 2026-12-11-1510z | own | +0.0052 | +0.0562 | +0.0562 | +0.0562 | +0.0562 | +0.0562 | 1/1/1/1 |
| dsab24 | 2026-12-11-1515z | own | +0.0887 | -0.0283 | +0.0257 | +0.0257 | +0.0327 | +0.0327 | 2/2/3/3 |
| dsab24 | 2026-12-11-1520z | own | +0.0035 | -0.0294 | -0.0294 | -0.0294 | -0.0294 | -0.0294 | 0/0/0/0 |
| dsab24 | 2026-12-11-1525z | own | +0.0174 | -0.0626 | -0.0626 | -0.0626 | -0.0626 | -0.0626 | 0/0/0/0 |
| dsab24 | 2026-12-11-1535z | own | -0.0090 | -0.0175 | -0.0175 | -0.0175 | -0.0175 | -0.0175 | 0/0/0/0 |
| dsab24 | 2026-12-11-1540z | own | -0.0315 | -0.2437 | -0.2437 | -0.2437 | -0.2437 | -0.2437 | 0/0/0/0 |
| dsab24 | 2026-12-11-1545z | own | -0.0485 | -0.0485 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | 3/3/3/3 |
| dsab24 | 2026-12-11-1550z | own | +0.0054 | +0.0518 | +0.0518 | +0.0518 | +0.0518 | +0.0518 | 0/0/0/0 |
| dsab24 | 2026-12-11-1555z | own | -0.0652 | -0.1327 | -0.1327 | -0.1327 | -0.1327 | -0.1327 | 0/0/0/0 |
| dsob24 | 2026-12-11-1605z | own | +0.0843 | -0.0777 | +0.0663 | +0.0663 | +0.0663 | +0.0663 | 5/5/5/5 |
| dsob24 | 2026-12-11-1610z | own | -0.0045 | -0.0589 | -0.0589 | -0.0589 | -0.0589 | -0.0589 | 0/0/0/0 |
| dsob24 | 2026-12-11-1615z | own | -0.1377 | -0.2727 | -0.2727 | -0.2727 | -0.2727 | -0.2727 | 0/0/0/0 |
| dsob24 | 2026-12-11-1620z | own | -0.0440 | -0.0954 | -0.0954 | -0.0954 | -0.0954 | -0.0954 | 0/0/0/0 |
| dsob24 | 2026-12-11-1625z | own | -0.1098 | -0.3027 | -0.3027 | -0.3027 | -0.3027 | -0.3027 | 0/0/0/0 |
| dsob24 | 2026-12-11-1630z | own | +0.0484 | +0.4127 | +0.4127 | +0.4127 | +0.4127 | +0.4127 | 0/0/0/0 |
| dsob24 | 2026-12-11-1635z | own | -0.1356 | -0.1356 | +0.0084 | +0.0084 | +0.0084 | +0.0084 | 3/3/3/3 |
| dsob24 | 2026-12-11-1640z | own | -0.0027 | -0.0027 | -0.0027 | -0.0027 | -0.0027 | -0.0027 | 0/0/0/0 |
| dsob24 | 2026-12-11-1645z | own | -0.1230 | -0.1230 | -0.1230 | -0.1230 | -0.1230 | -0.1230 | 0/0/0/0 |
| dsob24 | 2026-12-11-1650z | own | +0.0099 | +0.0571 | +0.0571 | +0.0571 | +0.0571 | +0.0571 | 0/0/0/0 |
| dsob24 | 2026-12-11-1655z | own | -0.0075 | -0.0075 | -0.0075 | -0.0075 | -0.0075 | -0.0075 | 0/0/0/0 |
| dsob24 | 2026-12-11-1700z | own | +0.0027 | -0.0071 | +0.0027 | +0.0027 | +0.0027 | +0.0027 | 1/1/1/1 |
| dsob24 | 2026-12-11-1705z | own | +0.0168 | -0.0606 | -0.0606 | -0.0606 | -0.0606 | -0.0606 | 0/0/0/0 |
| dsob24 | 2026-12-11-1710z | own | +0.0030 | +0.0510 | +0.0510 | +0.0510 | +0.0510 | +0.0510 | 0/0/0/0 |
| dsob24 | 2026-12-11-1715z | own | +0.1446 | +0.2502 | +0.2502 | +0.2502 | +0.2502 | +0.2502 | 0/0/0/0 |
| dsob24 | 2026-12-11-1720z | own | +0.0106 | +0.0100 | +0.0100 | +0.0100 | +0.0100 | +0.0100 | 1/1/1/1 |
| dsob24 | 2026-12-11-1725z | own | +0.0096 | +0.0096 | +0.0096 | +0.0096 | +0.0096 | +0.0096 | 0/0/0/0 |
| dsob24 | 2026-12-11-1730z | own | +0.0096 | -0.0872 | -0.0872 | -0.0872 | -0.0872 | -0.0872 | 0/0/0/0 |
| dsob24 | 2026-12-11-1735z | own | +0.1560 | +0.2316 | +0.2316 | +0.2316 | +0.2316 | +0.2316 | 0/0/0/0 |
| dsob24 | 2026-12-11-1740z | own | +0.0054 | -0.0403 | -0.0403 | -0.0403 | -0.0403 | -0.0403 | 0/0/0/0 |
| dsob24 | 2026-12-11-1745z | own | +0.0165 | -0.0432 | +0.0183 | +0.0183 | +0.0183 | +0.0183 | 1/1/1/1 |
| dsob24 | 2026-12-11-1750z | own | +0.0033 | -0.0099 | -0.0099 | -0.0099 | -0.0099 | -0.0099 | 0/0/0/0 |
| dsob24 | 2026-12-11-1755z | own | +0.0096 | -0.0768 | +0.0072 | +0.0072 | +0.0072 | +0.0072 | 1/1/1/1 |
| dsob24 | 2026-12-11-1800z | own | +0.0031 | +0.1112 | +0.1112 | +0.1112 | +0.1112 | +0.1112 | 0/0/0/0 |
| dsob24 | 2026-12-11-1830z | own | +0.0022 | -0.0311 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 6/6/6/6 |
| dsob24 | 2026-12-11-1835z | own | +0.0252 | -0.0330 | -0.0330 | -0.0330 | -0.0330 | -0.0330 | 0/0/0/0 |
| dsob24 | 2026-12-11-1840z | own | +0.0080 | -0.0110 | +0.0080 | +0.0080 | +0.0080 | +0.0080 | 2/2/2/2 |
| dsob24 | 2026-12-11-1845z | own | +0.0050 | +0.0550 | +0.0550 | +0.0550 | +0.0550 | +0.0550 | 0/0/0/0 |
| dsob24 | 2026-12-11-1850z | own | +0.0063 | -0.0414 | -0.0414 | -0.0414 | -0.0414 | -0.0414 | 0/0/0/0 |
| dsob24 | 2026-12-11-1855z | own | +0.0296 | -0.1099 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 9/9/9/9 |
| dsob24 | 2026-12-11-1900z | own | +0.0048 | -0.0342 | +0.0029 | +0.0028 | +0.0028 | +0.0028 | 7/11/11/11 |
| dsob24 | 2026-12-11-1905z | own | +0.0123 | -0.2227 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 5/5/5/5 |
| dsob24 | 2026-12-11-1910z | own | +0.0021 | -0.0264 | -0.0060 | -0.0060 | -0.0060 | -0.0060 | 6/6/6/6 |
| dsob24 | 2026-12-11-1915z | own | -0.0472 | -0.0710 | -0.0710 | -0.0710 | -0.0710 | -0.0710 | 0/0/0/0 |
| dsob24 | 2026-12-11-1920z | own | -0.0096 | -0.0096 | -0.0096 | -0.0096 | -0.0096 | -0.0096 | 0/0/0/0 |
| dsob24 | 2026-12-11-1925z | own | +0.0068 | -0.0408 | -0.0408 | -0.0408 | -0.0408 | -0.0408 | 0/0/0/0 |
| dsob24 | 2026-12-11-1930z | own | -0.0050 | -0.0220 | +0.0036 | +0.0036 | +0.0036 | +0.0036 | 5/5/5/5 |
| dsob24 | 2026-12-11-1935z | own | -0.0323 | -0.1896 | -0.1896 | -0.1896 | -0.1896 | -0.1896 | 0/0/0/0 |
| dsob24 | 2026-12-11-1940z | own | -0.0217 | -0.0394 | -0.0394 | -0.0394 | -0.0394 | -0.0394 | 0/0/0/0 |
| dsob24 | 2026-12-11-1945z | own | +0.0174 | -0.0685 | -0.0685 | -0.0685 | -0.0685 | -0.0685 | 0/0/0/0 |
| dsob24 | 2026-12-11-1950z | own | +0.0028 | -0.0128 | -0.0128 | -0.0128 | -0.0128 | -0.0128 | 0/0/0/0 |
| dsob24 | 2026-12-11-1955z | own | +0.0133 | -0.1452 | -0.0932 | -0.0932 | -0.0932 | -0.0932 | 4/4/4/4 |
| dsob24 | 2026-12-11-2000z | own | +0.0111 | +0.0586 | +0.0586 | +0.0586 | +0.0586 | +0.0586 | 0/0/0/0 |
| dsob24 | 2026-12-11-2005z | own | +0.0040 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | 0/0/0/0 |
| dsob24 | 2026-12-11-2010z | own | -0.0416 | -0.0500 | -0.0500 | -0.0500 | -0.0500 | -0.0500 | 0/0/0/0 |
| dsob24 | 2026-12-11-2015z | own | -0.0848 | -0.1504 | -0.1504 | -0.1504 | -0.1504 | -0.1504 | 0/0/0/0 |
| dsob24 | 2026-12-11-2020z | own | -0.0062 | -0.0062 | +0.0028 | +0.0028 | +0.0028 | +0.0028 | 2/2/2/2 |
| dsob24 | 2026-12-11-2025z | own | +0.0290 | +0.1325 | +0.0040 | +0.0040 | +0.0040 | +0.0040 | 6/6/6/6 |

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
* `scripts/l5_btc5m_arming_package.py` does not emit `L5_BTC5M_PROFIT_LOCK*`. Either the script must gain the flag (with its own tests), or the operator sets two variables by hand, which also needs owner approval.

## Reproduce

```
python3 analysis/l5/btc5m/profit_lock/tools/replay_profit_lock.py analysis/l5/btc5m/profit_lock/venue_settled_61.tsv <scratch>/sanitized
python3 -m pytest -q tests/test_l5_btc5m_profit_lock.py
```
