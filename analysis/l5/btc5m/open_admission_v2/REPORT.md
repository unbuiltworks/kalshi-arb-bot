# BTC5m opening admission v2 + opening state machine (OFFLINE; SIMULATED/REPLAY)

Branch `dev/l5-btc5m-open-admission-v2`, based on `dev/l5-btc5m-late-cycle-guard` @ 50541b67 (c557ccb5 + the
default-OFF late-cycle guard). The late-cycle-guard head 5d4fafc5 is merged in; its switches stay OFF.

**Everything below is SIMULATED/REPLAY.** It is not a fill, not realized P&L and not evidence of an edge.

- Data: recorded public BTC5m book depth and trade tape, 2026-12-10 23:25Z to 2026-12-11 07:00Z. That is 91
  complete windows, every outcome derivable from the last book (47 DOWN, 44 UP).
- Offline replay has previously failed parity with live execution (CLAUDE.md). The numbers rank arms on the same
  data; they do not predict live P&L.

## 1. Verification: can the band or deadline block recovery of a partial opening? (c557ccb5 / 50541b67)

- **Band and `open_by_s`: no.** Both are checked only in the FLAT branch of `Btc5mExecutor._mh_propose`
  (`src/l5_btc5m_execution.py`, `elif t is None or t < 0 or t > D(mcfg["open_by_s"])` and `MH.opening`).
  - Once any order of ours rests or any share is held, `flat` is False. The CYCLE planner then runs (completion
    rungs, fallback, cycle taker), and neither the band nor open_by_s is evaluated.
  - The pre-send refresh does not re-check the band.
  - Tested: `test_partial_opening_recovers_after_the_market_leaves_the_band`.
- **What did block recovery** (live 16:25Z, C102):
  - `_mh_fallback_step` returns `HANDED_OVER:LADDER_ACTIVE` as soon as ANY non-opening order of the window has a
    fill (execution.py ~7643-7646 at 50541b67).
  - CYCLE `cycle_plan` places a same-side LADDER_DOWN 5 s after a one-legged opening fill
    (maker_hybrid.py ~921: `ld_time` is not gated on opening state).
  - Result: the ladder fill handed the opening over permanently, and the fallback was never evaluated again.
- **Window-absolute fallback deadline:** `t > fallback_deadline_s` (120 s from the window start), so an opening
  placed after ~100 s had no fallback.

## 2. What was built (every switch default OFF; unset = byte-identical decisions)

| switch | values | default | effect |
|---|---|---|---|
| `L5_BTC5M_MH_OPEN_STATES` | exact `ON` | OFF | OPENING -> OPENING_RECOVERY -> ACCUMULATION state machine (below) |
| `L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP` | cent grid 0.80..1.12 | 0.98 | all-in cap (taker fee at coef >= 0.11 included) for the OPENING recovery only; NOT clamped by completion_ceiling |
| `L5_BTC5M_MH_OPEN_RECOVERY_MAX_LOSS_USD` | (0, 0.10] | 0.10 | per-order recovery loss; never above `fallback_max_loss_usd` |
| `L5_BTC5M_MH_OPEN_ADMISSION` | `BAND` \| `PAIR_COST` | BAND | PAIR_COST: no fixed band; fitted maker pair <= pair_ceiling, risk_fn, and EV(complete) - P(one-leg) x one-leg loss > 0 from an embedded recorded-data table (`MH.OPEN_EV_TABLE`) |
| `L5_BTC5M_MH_OPEN_BAND_LO` / `_HI` | cent grid, 0.05 <= lo < hi <= 0.95 | 0.40 / 0.60 | band override |
| `L5_BTC5M_MH_OPEN_BY_S` | integer 1..239 | 60 | open_by_s override inside the existing (0, 240) bound |

An unreadable value makes the whole MH cfg INVALID, so nothing new is placed (fail closed). There is no new
module, so the Dockerfile is unchanged and the closure and image-deps tests pass.

**State machine (`L5_BTC5M_MH_OPEN_STATES=ON`):**

- **OPENING:** the opening legs are placed and nothing has filled. Both legs are kept; nothing else is placed.
- **OPENING_RECOVERY:** some fill, but the window's inventory has never been balanced.
  - No same-side purchase: `cycle_plan(no_same_side=...)` refuses LADDER_DOWN (`why OPENING_RECOVERY`), and every
    non-completion or heavy-side leg is dropped (traced in `open_state_dropped`).
  - The heavy-side opening remainder is withdrawn by exact id.
  - The light opening leg is kept for the fallback (or re-priced by completion rungs when the fallback is off).
- **ACCUMULATION:** latched on the opening rows (`mh_open_complete`, durable in the ledger) once the inventory is
  balanced with both sides > 0. A gap below the venue's carried `min_trade_qty` (`minimumTradeQty`, 0.01) counts
  as balanced.
- **Fallback while recovering:**
  - It is never handed over for LADDER_ACTIVE.
  - It is evaluated on the first step that sees the opening fill (no move/wait dwell).
  - It is a bounded marketable LIMIT: limit <= min(ask + existing slippage ticks, cap - heavy avg).
  - It withdraws the light resting orders first and sends only on CONFIRMED terminal. A remainder is cancelled by
    exact id.
  - It is charged at submission at its worst case (limit + worst fee) against max loss, window and unmatched room,
    and the shared reservation.
  - Deadline = min(opening placed_t + fallback_deadline_s, ladder_until_s).
  - If it cannot cross inside the allowance, the window stays in OPENING_RECOVERY: maker completion keeps resting
    and no exposure is added.
- **After ACCUMULATION:** the accumulation pair ceilings (0.96, completion 0.98) and every other limit are unchanged.

Tests (`tests/test_l5_btc5m_open_admission_v2.py`, 27):

- config parity and fail-closed values;
- `opening` / `cycle_plan` parity on randomized states;
- the existing base-commit parity test (`opening_prices`, `fallback_cfg` bytecode unchanged);
- **16:25Z regression:** without the switch, the UP ladder and `HANDED_OVER:LADDER_ACTIVE` are reproduced; with
  it, no same-side order, the fallback is evaluated at the fill step, final UP <= 0.5, and the DOWN leg keeps
  resting;
- **16:50Z positive reference:** exact sequence 0.52/0.43 -> 0.56/0.39 -> 0.72/0.23, 1.5 pairs at 0.95,
  +0.075 either way;
- a skewed opening that completes; a skewed opening left one-legged with the loss bounded (<= the cheap leg);
- a partial opening that recovers after the market leaves the band;
- the heavy remainder withdrawn;
- a gap-sized recovery (UP 0.5 / DOWN 0.3 -> taker 0.20);
- the opening-relative deadline;
- study cap 1.12 completing immediately on a slower path.

On the harness 16:25Z path, even 1.12 is refused. After the one-wake withdraw-first delay, the pair is
0.44 + 0.66 + 0.02 (fee rounded up per order on 0.5 shares) = 1.14.

## 3. Adverse selection of instant opening fills (recorded tape; opening-only model, `study.py`)

Openings simulated from every 10 s of every window (one per start, independent). "Instant" means the first leg
filled <= 3 s after placement. "Ran away" means that 40 s later the light side's best bid is >= 5 ticks above our
light price and the light leg never filled.

| fill model | opening skew abs(UP mid - 0.5) | filled openings | P(complete) | instant first fills | instant then ran away | adverse rate | mean settled one-leg P&L |
|---|---|---|---|---|---|---|---|
| THROUGH | 0.00-0.10 | 514 | 0.854 | 419 | 63 | 0.150 | -0.232 |
| THROUGH | 0.10-0.20 | 388 | 0.822 | 318 | 51 | 0.160 | -0.219 |
| THROUGH | 0.20-0.30 | 338 | 0.772 | 277 | 58 | 0.209 | -0.156 |
| THROUGH | 0.30-0.50 | 582 | 0.672 | 307 | 39 | 0.127 | -0.051 |
| QUEUE | 0.00-0.10 | 514 | 0.858 | 421 | 61 | 0.145 | -0.233 |
| QUEUE | 0.10-0.20 | 388 | 0.838 | 320 | 48 | 0.150 | -0.216 |
| QUEUE | 0.20-0.30 | 338 | 0.784 | 278 | 56 | 0.201 | -0.155 |
| QUEUE | 0.30-0.50 | 591 | 0.716 | 312 | 35 | 0.112 | -0.051 |

Reading:

- **Break-even completion rate.** A 0.5-share opening at a ~0.94 pair locks ~$0.03 when it completes and loses
  ~$0.23 near 50/50 when left one-legged. The opening therefore needs P(complete) of about 0.89 to break even.
  Every bucket is below that, so the opening alone is about break-even to negative everywhere.
- **Skewed openings:**
  - The one-leg loss is smaller, because the leg that fills is the cheap one.
  - But completion is less likely: 0.67-0.78.
  - The adverse rate is highest at skew 0.20-0.30 (~20%).
- Full per-cell tables (by time remaining too) are in `study_results.json`, rendered by `render.py`.

## 4. Full-controller replay: admission x recovery cap (`replay_recorded.py`, `aggregate.py`)

Method:

- The production runner, controller and executor run through the e2e harness on each recorded window: the live
  lane switches, release arm ON, one-read cancel lag, ~5 s wakes.
- Maker fills come from the recorded public tape under two fill models:
  - **THROUGH:** a trade strictly through our price, or the book crossing it;
  - **QUEUE:** THROUGH, or the volume traded at our price after we were first seen exceeds the size resting there
    when we arrived plus our own size.
- Taker orders fill on submit at their limit, fee 0.11 x q x p x (1 - p).
- Settlement uses the recorded outcome.
- Arms: BASE = c557ccb5 as live (state machine OFF, 40/60, open_by_s 60, approved fallback). MM = state machine ON,
  opening taker fallback OFF. MTx = state machine ON + fallback with recovery cap x. All arms use open_by_s 120
  except BASE. 91 windows each.
- "Initial acquisition" = every order placed before the inventory first balanced. A window that never balanced
  books all of its orders there.
- "Missed" = windows the arm did not open, valued at the same execution arm's 20/80 result for that window.
- A first pass of open_by_s 60/180 runs (THROUGH) moved the totals by < 0.3 in either direction; those runs were
  superseded by a metric fix and are not tabulated.

#### THROUGH


| arm | fill | opened | opening complete (taker) | one-leg | opening P&L | of which one-leg windows | subsequent P&L | taker fees | unmatched at end | completed cycles | **net total** | net / window | worst window | missed (cf. net @20/80) |
| BASE_c557 / a40_60 / 60 | THROUGH | 71/91 | 57 | 14 | -2.255 | -4.025 | -1.701 | 0.055 | 36 | 138 | **-3.956** | -0.0435 | -0.395 | - |
| MM / a40_60 / 120 | THROUGH | 73/91 | 58 | 15 | -1.425 | -3.627 | -2.077 | 0.107 | 41 | 110 | **-3.502** | -0.0385 | -0.358 | 18 (-0.242) |
| MM / b30_70 / 120 | THROUGH | 88/91 | 67 | 21 | -2.134 | -4.675 | -2.905 | 0.082 | 48 | 139 | **-5.039** | -0.0554 | -0.360 | 3 (-0.077) |
| MM / c20_80 / 120 | THROUGH | 91/91 | 68 | 23 | -2.537 | -5.100 | -2.162 | 0.080 | 51 | 135 | **-4.699** | -0.0516 | -0.360 | 0 (0.000) |
| MM / d_paircost / 120 | THROUGH | 29/91 | 15 | 14 | -1.212 | -1.591 | 0.053 | 0.007 | 18 | 18 | **-1.158** | -0.0127 | -0.400 | 62 (-2.287) |
| MT0.98 / a40_60 / 120 | THROUGH | 73/91 | 59 | 14 | -1.930 | -3.490 | -2.305 | 0.043 | 40 | 135 | **-4.235** | -0.0465 | -0.332 | 18 (-0.893) |
| MT0.98 / b30_70 / 120 | THROUGH | 88/91 | 70 | 18 | -2.260 | -4.105 | -2.628 | 0.053 | 47 | 162 | **-4.888** | -0.0537 | -0.360 | 3 (-0.195) |
| MT0.98 / c20_80 / 120 | THROUGH | 91/91 | 71 | 20 | -2.720 | -4.580 | -2.295 | 0.069 | 48 | 162 | **-5.015** | -0.0551 | -0.360 | 0 (0.000) |
| MT0.98 / d_paircost / 120 | THROUGH | 29/91 | 18 | 11 | -1.153 | -1.706 | 0.080 | 0.000 | 15 | 26 | **-1.073** | -0.0118 | -0.400 | 62 (-2.557) |
| MT1.02 / a40_60 / 120 | THROUGH | 73/91 | 59 | 14 | -0.770 | -3.490 | -3.335 | 0.162 | 40 | 133 | **-4.104** | -0.0451 | -0.332 | 18 (-0.816) |
| MT1.02 / b30_70 / 120 | THROUGH | 88/91 | 70 | 18 | -1.550 | -4.105 | -3.311 | 0.195 | 48 | 160 | **-4.861** | -0.0534 | -0.360 | 3 (-0.113) |
| MT1.02 / c20_80 / 120 | THROUGH | 91/91 | 72 | 19 | -2.345 | -4.495 | -2.554 | 0.206 | 48 | 161 | **-4.899** | -0.0538 | -0.360 | 0 (0.000) |
| MT1.02 / d_paircost / 120 | THROUGH | 29/91 | 18 | 11 | -1.279 | -1.646 | 0.405 | 0.087 | 15 | 26 | **-0.874** | -0.0096 | -0.400 | 62 (-2.484) |
| MT1.06 / a40_60 / 120 | THROUGH | 73/91 | 59 | 14 | -0.088 | -3.490 | -4.530 | 0.423 | 36 | 133 | **-4.618** | -0.0507 | -0.358 | 18 (-0.926) |
| MT1.06 / b30_70 / 120 | THROUGH | 88/91 | 70 | 18 | -0.800 | -4.105 | -4.830 | 0.506 | 47 | 158 | **-5.630** | -0.0619 | -0.360 | 3 (-0.118) |
| MT1.06 / c20_80 / 120 | THROUGH | 91/91 | 72 | 19 | -1.195 | -4.495 | -4.518 | 0.518 | 48 | 158 | **-5.713** | -0.0628 | -0.360 | 0 (0.000) |
| MT1.06 / d_paircost / 120 | THROUGH | 29/91 | 24 | 5 | -1.741 | -0.929 | 0.824 | 0.150 | 11 | 33 | **-0.918** | -0.0101 | -0.400 | 62 (-2.922) |
| MT1.10 / a40_60 / 120 | THROUGH | 73/91 | 61 | 12 | 1.120 | -2.955 | -6.873 | 0.604 | 34 | 134 | **-5.753** | -0.0632 | -0.410 | 18 (-0.787) |
| MT1.10 / b30_70 / 120 | THROUGH | 88/91 | 72 | 16 | -1.045 | -3.670 | -5.817 | 0.724 | 42 | 160 | **-6.863** | -0.0754 | -0.410 | 3 (-0.037) |
| MT1.10 / c20_80 / 120 | THROUGH | 91/91 | 74 | 17 | -1.670 | -4.090 | -5.410 | 0.767 | 42 | 159 | **-7.081** | -0.0778 | -0.410 | 0 (0.000) |
| MT1.10 / d_paircost / 120 | THROUGH | 29/91 | 26 | 3 | -1.881 | -0.795 | 0.926 | 0.192 | 10 | 36 | **-0.955** | -0.0105 | -0.400 | 62 (-4.127) |
| MT1.12 / a40_60 / 120 | THROUGH | 73/91 | 62 | 11 | 1.347 | -2.695 | -7.259 | 0.682 | 34 | 135 | **-5.912** | -0.0650 | -0.410 | 18 (-0.796) |
| MT1.12 / b30_70 / 120 | THROUGH | 88/91 | 73 | 15 | -0.825 | -3.510 | -6.049 | 0.774 | 43 | 161 | **-6.875** | -0.0755 | -0.410 | 3 (-0.037) |
| MT1.12 / c20_80 / 120 | THROUGH | 91/91 | 75 | 16 | -1.450 | -3.930 | -6.113 | 0.819 | 43 | 159 | **-7.564** | -0.0831 | -0.410 | 0 (0.000) |
| MT1.12 / d_paircost / 120 | THROUGH | 29/91 | 26 | 3 | -1.881 | -0.795 | 0.926 | 0.192 | 10 | 36 | **-0.955** | -0.0105 | -0.400 | 62 (-4.540) |

#### QUEUE


| arm | fill | opened | opening complete (taker) | one-leg | opening P&L | of which one-leg windows | subsequent P&L | taker fees | unmatched at end | completed cycles | **net total** | net / window | worst window | missed (cf. net @20/80) |
| BASE_c557 / a40_60 / 60 | QUEUE | 71/91 | 58 | 13 | -2.138 | -3.810 | -1.547 | 0.044 | 36 | 139 | **-3.685** | -0.0405 | -0.395 | - |
| MM / a40_60 / 120 | QUEUE | 73/91 | 59 | 14 | -1.331 | -3.413 | -1.668 | 0.074 | 39 | 117 | **-3.000** | -0.0330 | -0.332 | 18 (-0.279) |
| MM / b30_70 / 120 | QUEUE | 88/91 | 66 | 22 | -2.435 | -4.589 | -2.326 | 0.059 | 46 | 142 | **-4.760** | -0.0523 | -0.360 | 3 (-0.145) |
| MM / c20_80 / 120 | QUEUE | 91/91 | 68 | 23 | -2.715 | -5.022 | -1.734 | 0.063 | 49 | 141 | **-4.449** | -0.0489 | -0.360 | 0 (0.000) |
| MM / d_paircost / 120 | QUEUE | 29/91 | 17 | 12 | -1.230 | -1.619 | 0.264 | 0.009 | 17 | 23 | **-0.966** | -0.0106 | -0.400 | 62 (-2.127) |
| MT0.98 / a40_60 / 120 | QUEUE | 73/91 | 60 | 13 | -1.690 | -3.275 | -2.109 | 0.066 | 38 | 137 | **-3.799** | -0.0417 | -0.332 | 18 (-0.698) |
| MT0.98 / b30_70 / 120 | QUEUE | 88/91 | 70 | 18 | -2.260 | -4.105 | -2.084 | 0.064 | 45 | 165 | **-4.344** | -0.0477 | -0.360 | 3 (-0.195) |
| MT0.98 / c20_80 / 120 | QUEUE | 91/91 | 71 | 20 | -2.720 | -4.580 | -1.750 | 0.080 | 46 | 165 | **-4.470** | -0.0491 | -0.360 | 0 (0.000) |
| MT0.98 / d_paircost / 120 | QUEUE | 29/91 | 19 | 10 | -0.913 | -1.501 | 0.182 | 0.003 | 14 | 30 | **-0.731** | -0.0080 | -0.400 | 62 (-1.993) |
| MT1.02 / a40_60 / 120 | QUEUE | 73/91 | 60 | 13 | -1.215 | -3.275 | -2.522 | 0.120 | 38 | 136 | **-3.737** | -0.0411 | -0.332 | 18 (-0.616) |
| MT1.02 / b30_70 / 120 | QUEUE | 88/91 | 70 | 18 | -2.795 | -4.105 | -1.548 | 0.142 | 45 | 164 | **-4.343** | -0.0477 | -0.360 | 3 (-0.113) |
| MT1.02 / c20_80 / 120 | QUEUE | 91/91 | 72 | 19 | -3.255 | -4.495 | -1.133 | 0.165 | 45 | 165 | **-4.388** | -0.0482 | -0.360 | 0 (0.000) |
| MT1.02 / d_paircost / 120 | QUEUE | 29/91 | 19 | 10 | -1.456 | -1.441 | 0.716 | 0.074 | 14 | 27 | **-0.740** | -0.0081 | -0.400 | 62 (-1.910) |
| MT1.06 / a40_60 / 120 | QUEUE | 73/91 | 60 | 13 | -0.782 | -3.275 | -3.461 | 0.394 | 35 | 137 | **-4.244** | -0.0466 | -0.332 | 18 (-0.760) |
| MT1.06 / b30_70 / 120 | QUEUE | 88/91 | 70 | 18 | -2.285 | -4.105 | -2.874 | 0.401 | 44 | 161 | **-5.160** | -0.0567 | -0.360 | 3 (-0.118) |
| MT1.06 / c20_80 / 120 | QUEUE | 91/91 | 72 | 19 | -2.345 | -4.495 | -2.980 | 0.413 | 45 | 160 | **-5.325** | -0.0585 | -0.360 | 0 (0.000) |
| MT1.06 / d_paircost / 120 | QUEUE | 29/91 | 25 | 4 | -1.501 | -0.724 | 0.920 | 0.153 | 10 | 36 | **-0.582** | -0.0064 | -0.400 | 62 (-2.591) |
| MT1.10 / a40_60 / 120 | QUEUE | 73/91 | 62 | 11 | 0.772 | -2.740 | -6.301 | 0.594 | 35 | 138 | **-5.530** | -0.0608 | -0.410 | 18 (-0.717) |
| MT1.10 / b30_70 / 120 | QUEUE | 88/91 | 72 | 16 | -1.875 | -3.670 | -4.743 | 0.681 | 42 | 164 | **-6.619** | -0.0727 | -0.410 | 3 (-0.022) |
| MT1.10 / c20_80 / 120 | QUEUE | 91/91 | 74 | 17 | -2.200 | -4.090 | -4.618 | 0.703 | 43 | 163 | **-6.819** | -0.0749 | -0.410 | 0 (0.000) |
| MT1.10 / d_paircost / 120 | QUEUE | 29/91 | 26 | 3 | -1.881 | -0.795 | 0.930 | 0.192 | 10 | 36 | **-0.952** | -0.0105 | -0.400 | 62 (-3.845) |
| MT1.12 / a40_60 / 120 | QUEUE | 73/91 | 63 | 10 | 1.393 | -2.480 | -6.953 | 0.665 | 34 | 140 | **-5.561** | -0.0611 | -0.410 | 18 (-0.736) |
| MT1.12 / b30_70 / 120 | QUEUE | 88/91 | 73 | 15 | -1.655 | -3.510 | -5.022 | 0.731 | 43 | 162 | **-6.678** | -0.0734 | -0.410 | 3 (-0.022) |
| MT1.12 / c20_80 / 120 | QUEUE | 91/91 | 75 | 16 | -1.980 | -3.930 | -5.332 | 0.755 | 44 | 162 | **-7.312** | -0.0804 | -0.410 | 0 (0.000) |
| MT1.12 / d_paircost / 120 | QUEUE | 29/91 | 26 | 3 | -1.881 | -0.795 | 0.930 | 0.192 | 10 | 36 | **-0.952** | -0.0105 | -0.400 | 62 (-4.267) |


Reading (SIMULATED; the arms are not separable by much):

- **Every arm loses on these 91 windows**, BASE included (-3.7 to -4.0, about -0.04 per window). The losses come
  from both the openings that never completed and the later accumulation (36-51 windows end unmatched).
- **Wider admission adds one-sided losses; it does not improve net.**
  - 30/70 and 20/80 open 15-18 more windows than 40/60, and net falls by 0.5-1.5 under both fill models.
  - The skewed windows that 40/60 sits out are net negative in the wider arms ("missed" column: -0.08 to -0.9).
  - **Sitting those windows out was the better outcome on this data.**
- **A higher recovery cap does not pay.**
  - From 0.98 to 1.12 (40/60), more openings complete and the initial-acquisition P&L rises (from -1.7/-1.9 to
    about +1.4). Taker fees rise from ~0.05 to ~0.68.
  - The balanced windows then accumulate, and the subsequent P&L falls by ~5. Net is worse at every cap above
    1.02: 0.98 -3.80 / -4.24; 1.06 -4.24 / -4.62; 1.12 -5.56 / -5.91 (QUEUE / THROUGH).
  - **The initial-acquisition loss recovered by the taker is not recovered by the later pairs.**
- **PAIR_COST admission** opens only 29 windows (the EV test refuses most ~0.94 pairs) and loses least in total
  (-0.6 to -1.2). Per opened window it is roughly equal to BASE.
  - Its table is in-sample (fitted on these same windows), so this is not an out-of-sample result.
  - It also does not address the owner's sit-out complaint; it sits out more.
- **The state machine itself** (40/60):
  - MM (no taker) -3.00 / -3.50, against BASE -3.69 / -3.96.
  - MT0.98 -3.80 / -4.24, roughly BASE.
  - Differences of ~0.5 over 91 windows are inside the run-to-run noise of a 5 s-wake replay.
  - Its value is the removed failure mode (16:25Z: 0.22 -> 0.37 loss from a same-side add), not a measured P&L gain.

## 5. Recommendation (ONE configuration) and exact proposed live terms

The evidence cannot separate the arms on net P&L. Widening the band and raising the recovery cap both look worse
under both fill models. Following the owner's rule, I therefore recommend **the most conservative arm**: fix the
16:25Z failure, keep today's admission and today's approved taker terms.

```
L5_BTC5M_MH_OPEN_STATES=ON
L5_BTC5M_MH_OPEN_RECOVERY_PAIR_CAP=0.98          # = today's approved all-in fallback cap (default)
L5_BTC5M_MH_OPEN_RECOVERY_MAX_LOSS_USD=0.10      # = today's fallback_max_loss_usd (default)
# admission unchanged: L5_BTC5M_MH_OPEN_ADMISSION unset (BAND), band 0.40/0.60, open_by_s 60 (no overrides)
# everything else exactly as c557ccb5 / C102 (OPEN_REF_BID=ON, INIT_PARTIAL_RECOVERY=ON,
#   INIT_PAIR_PREVALIDATE=ON, CYCLE, L5_BTC5M_MAKER_OPEN_TAKER_FALLBACK=YES, cycle taker YES);
# late-cycle guard (L5_BTC5M_CYCLE_PROFIT_GUARD*) OFF
```

**Exact proposed live taker terms (opening recovery), for verbatim owner approval.** These are today's approved
terms, unchanged; only the timing and priority rules are new.

| term | value |
|---|---|
| order type | bounded marketable LIMIT BUY of the light side, IOC-style: any remainder cancelled by exact id at once; never a market order |
| size | the heavy-minus-light gap of the opening only (<= the opening's open_qty, 0.50); never adds exposure |
| limit price | <= min(light best ask + the existing taker slippage ticks, 0.98 - heavy side's ACTUAL all-in avg), <= 0.99 |
| all-in pair cap | heavy avg + limit + worst taker fee per share <= **0.98** |
| fee check | coefficient max(venue feeCoefficient, **0.11**), fee rounded UP to the cent per order |
| loss per order | qty x (heavy avg + limit) + worst fee - qty <= **$0.10**, and <= the window's loss / unmatched room and the caller's loss room |
| executable depth | 0.25 haircut walk of the light ask side must clear inside the limit |
| trigger | immediately on the step that sees the opening fill (state OPENING_RECOVERY); before any same-side consideration |
| sequencing | every resting light-side order of ours withdrawn and CONFIRMED terminal before the send |
| deadline | min(opening placed_t + **120 s**, ladder_until_s 285 s) |
| retries | **1** retry (2 attempts in total) |
| charged | at submission at the worst case (limit, worst fee), filled or not; shared reservation and every existing exposure, window, daily and campaign limit unchanged |
| otherwise | stay in OPENING_RECOVERY: maker completion keeps resting, no same-side add, no new initiation |

Unchanged: the accumulation pair ceilings (0.96 / completion 0.98), the cycle taker's own terms, every risk and
dollar limit, the watchdog, durable reconciliation, exact-id cancel.

**Uncertainty:**

- One 8-hour night of recorded data (91 windows).
- Offline replay has not shown parity with live execution: 5 s wakes, a simulated venue, and taker fills at the limit.
- Fill models from public prints, with no own-queue truth.
- Totals across arms differ by about 0.5-1.5 per 91 windows, on a per-window standard deviation of ~0.15. Only the
  direction "wider band / higher cap is not better" is consistent across both fill models.
- The PAIR_COST table is in-sample.
- The recommendation removes a demonstrated failure mode. **It does not establish profitability.**

## Files

- `recorded.py`: recorded depth/tape loader.
- `study.py`: opening-only study and adverse-selection tables (`study_results.json`).
- `render.py`: markdown for the opening-only study.
- `replay_recorded.py`: full-controller replay (one pytest item per config x model x window).
- `aggregate.py`: per-arm tables (`replay_results.json`).

### Appendix: opening-only study tables (all 91 windows)


#### THROUGH fill model, MM execution (all 91 windows)

| arm | deadline | opened | completed (taker) | one-leg | mean all-in pair | median t-complete s | completed P&L | one-leg P&L | net total | net / window | worst window |
|---|---|---|---|---|---|---|---|---|---|---|---|
| a_band_40_60 | 60 | 75/91 | 68 (0) | 7 | 0.9387 | 9 | 2.085 | -1.515 | **0.570** | 0.0063 | -0.270 |
| a_band_40_60 | 120 | 78/91 | 71 (0) | 7 | 0.9385 | 9 | 2.185 | -1.515 | **0.670** | 0.0074 | -0.270 |
| a_band_40_60 | 180 | 80/91 | 72 (0) | 8 | 0.9388 | 9 | 2.205 | -1.780 | **0.425** | 0.0047 | -0.270 |
| b_band_30_70 | 60 | 90/91 | 79 (0) | 11 | 0.9397 | 8 | 2.380 | -2.170 | **0.210** | 0.0023 | -0.265 |
| b_band_30_70 | 120 | 90/91 | 79 (0) | 11 | 0.9397 | 8 | 2.380 | -2.170 | **0.210** | 0.0023 | -0.265 |
| b_band_30_70 | 180 | 90/91 | 79 (0) | 11 | 0.9397 | 8 | 2.380 | -2.170 | **0.210** | 0.0023 | -0.265 |
| c_band_20_80 | 60 | 91/91 | 80 (0) | 11 | 0.9397 | 8 | 2.410 | -2.120 | **0.290** | 0.0032 | -0.265 |
| c_band_20_80 | 120 | 91/91 | 80 (0) | 11 | 0.9397 | 8 | 2.410 | -2.120 | **0.290** | 0.0032 | -0.265 |
| c_band_20_80 | 180 | 91/91 | 80 (0) | 11 | 0.9397 | 8 | 2.410 | -2.120 | **0.290** | 0.0032 | -0.265 |
| d_pair_cost | 60 | 52/91 | 48 (0) | 4 | 0.9446 | 8 | 1.330 | -0.875 | **0.455** | 0.0050 | -0.275 |
| d_pair_cost | 120 | 80/91 | 70 (0) | 10 | 0.943 | 8 | 1.995 | -1.220 | **0.775** | 0.0085 | -0.275 |
| d_pair_cost | 180 | 83/91 | 71 (0) | 12 | 0.9413 | 8 | 2.085 | -1.390 | **0.695** | 0.0076 | -0.275 |

#### THROUGH fill model, MT execution (all 91 windows)

| arm | deadline | opened | completed (taker) | one-leg | mean all-in pair | median t-complete s | completed P&L | one-leg P&L | net total | net / window | worst window |
|---|---|---|---|---|---|---|---|---|---|---|---|
| a_band_40_60 | 60 | 75/91 | 66 (6) | 9 | 0.9388 | 15 | 2.020 | -2.005 | **0.015** | 0.0002 | -0.270 |
| a_band_40_60 | 120 | 78/91 | 69 (6) | 9 | 0.9393 | 16 | 2.095 | -2.005 | **0.090** | 0.0010 | -0.270 |
| a_band_40_60 | 180 | 80/91 | 70 (6) | 10 | 0.9394 | 16 | 2.120 | -2.270 | **-0.150** | -0.0016 | -0.270 |
| b_band_30_70 | 60 | 90/91 | 76 (10) | 14 | 0.9392 | 13 | 2.310 | -2.820 | **-0.510** | -0.0056 | -0.265 |
| b_band_30_70 | 120 | 90/91 | 76 (10) | 14 | 0.9392 | 13 | 2.310 | -2.820 | **-0.510** | -0.0056 | -0.265 |
| b_band_30_70 | 180 | 90/91 | 76 (10) | 14 | 0.9392 | 13 | 2.310 | -2.820 | **-0.510** | -0.0056 | -0.265 |
| c_band_20_80 | 60 | 91/91 | 77 (11) | 14 | 0.9384 | 13 | 2.370 | -2.770 | **-0.400** | -0.0044 | -0.265 |
| c_band_20_80 | 120 | 91/91 | 77 (11) | 14 | 0.9384 | 13 | 2.370 | -2.770 | **-0.400** | -0.0044 | -0.265 |
| c_band_20_80 | 180 | 91/91 | 77 (11) | 14 | 0.9384 | 13 | 2.370 | -2.770 | **-0.400** | -0.0044 | -0.265 |
| d_pair_cost | 60 | 26/91 | 21 (9) | 5 | 0.9338 | 21 | 0.695 | -0.975 | **-0.280** | -0.0031 | -0.265 |
| d_pair_cost | 120 | 62/91 | 48 (13) | 14 | 0.9388 | 20 | 1.470 | -2.495 | **-1.025** | -0.0113 | -0.400 |
| d_pair_cost | 180 | 80/91 | 61 (13) | 19 | 0.9407 | 19 | 1.810 | -2.890 | **-1.080** | -0.0119 | -0.400 |

#### QUEUE fill model, MM execution (all 91 windows)

| arm | deadline | opened | completed (taker) | one-leg | mean all-in pair | median t-complete s | completed P&L | one-leg P&L | net total | net / window | worst window |
|---|---|---|---|---|---|---|---|---|---|---|---|
| a_band_40_60 | 60 | 75/91 | 68 (0) | 7 | 0.9396 | 8 | 2.055 | -1.515 | **0.540** | 0.0059 | -0.270 |
| a_band_40_60 | 120 | 78/91 | 71 (0) | 7 | 0.9393 | 8 | 2.155 | -1.515 | **0.640** | 0.0070 | -0.270 |
| a_band_40_60 | 180 | 80/91 | 72 (0) | 8 | 0.9396 | 8 | 2.175 | -1.780 | **0.395** | 0.0043 | -0.270 |
| b_band_30_70 | 60 | 90/91 | 80 (0) | 10 | 0.9407 | 8 | 2.370 | -1.905 | **0.465** | 0.0051 | -0.260 |
| b_band_30_70 | 120 | 90/91 | 80 (0) | 10 | 0.9407 | 8 | 2.370 | -1.905 | **0.465** | 0.0051 | -0.260 |
| b_band_30_70 | 180 | 90/91 | 80 (0) | 10 | 0.9407 | 8 | 2.370 | -1.905 | **0.465** | 0.0051 | -0.260 |
| c_band_20_80 | 60 | 91/91 | 81 (0) | 10 | 0.9407 | 8 | 2.400 | -1.855 | **0.545** | 0.0060 | -0.260 |
| c_band_20_80 | 120 | 91/91 | 81 (0) | 10 | 0.9407 | 8 | 2.400 | -1.855 | **0.545** | 0.0060 | -0.260 |
| c_band_20_80 | 180 | 91/91 | 81 (0) | 10 | 0.9407 | 8 | 2.400 | -1.855 | **0.545** | 0.0060 | -0.260 |
| d_pair_cost | 60 | 60/91 | 57 (0) | 3 | 0.9439 | 7 | 1.600 | -0.610 | **0.990** | 0.0109 | -0.275 |
| d_pair_cost | 120 | 83/91 | 77 (0) | 6 | 0.9425 | 8 | 2.215 | -0.715 | **1.500** | 0.0165 | -0.275 |
| d_pair_cost | 180 | 84/91 | 77 (0) | 7 | 0.9425 | 8 | 2.215 | -0.800 | **1.415** | 0.0155 | -0.275 |

#### QUEUE fill model, MT execution (all 91 windows)

| arm | deadline | opened | completed (taker) | one-leg | mean all-in pair | median t-complete s | completed P&L | one-leg P&L | net total | net / window | worst window |
|---|---|---|---|---|---|---|---|---|---|---|---|
| a_band_40_60 | 60 | 75/91 | 66 (6) | 9 | 0.9388 | 14 | 2.020 | -2.005 | **0.015** | 0.0002 | -0.270 |
| a_band_40_60 | 120 | 78/91 | 69 (6) | 9 | 0.9393 | 14 | 2.095 | -2.005 | **0.090** | 0.0010 | -0.270 |
| a_band_40_60 | 180 | 80/91 | 70 (6) | 10 | 0.9394 | 14 | 2.120 | -2.270 | **-0.150** | -0.0016 | -0.270 |
| b_band_30_70 | 60 | 90/91 | 76 (9) | 14 | 0.938 | 11 | 2.355 | -2.820 | **-0.465** | -0.0051 | -0.265 |
| b_band_30_70 | 120 | 90/91 | 76 (9) | 14 | 0.938 | 11 | 2.355 | -2.820 | **-0.465** | -0.0051 | -0.265 |
| b_band_30_70 | 180 | 90/91 | 76 (9) | 14 | 0.938 | 11 | 2.355 | -2.820 | **-0.465** | -0.0051 | -0.265 |
| c_band_20_80 | 60 | 91/91 | 77 (10) | 14 | 0.9373 | 11 | 2.415 | -2.770 | **-0.355** | -0.0039 | -0.265 |
| c_band_20_80 | 120 | 91/91 | 77 (10) | 14 | 0.9373 | 11 | 2.415 | -2.770 | **-0.355** | -0.0039 | -0.265 |
| c_band_20_80 | 180 | 91/91 | 77 (10) | 14 | 0.9373 | 11 | 2.415 | -2.770 | **-0.355** | -0.0039 | -0.265 |
| d_pair_cost | 60 | 26/91 | 21 (8) | 5 | 0.9295 | 20 | 0.740 | -0.975 | **-0.235** | -0.0026 | -0.265 |
| d_pair_cost | 120 | 62/91 | 49 (12) | 13 | 0.9369 | 20 | 1.545 | -2.110 | **-0.565** | -0.0062 | -0.400 |
| d_pair_cost | 180 | 80/91 | 62 (12) | 18 | 0.9392 | 19 | 1.885 | -2.505 | **-0.620** | -0.0068 | -0.400 |


