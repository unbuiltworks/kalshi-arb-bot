# BTC5m: where the residual comes from, and a no-averaging-down guard (2026-12-05)

**Status:** research and a default-off controller change. Nothing is deployed, armed or activated, and no live campaign is proposed here. All P&L figures are subset-replay counterfactuals on venue-confirmed fills, not realized results.

## Answer

1. **The residual is created by buying more of a side after its price has fallen below our last purchase on that side.** Those extending buys are worth **−3.5 c per contract**: −$0.40 over 11.35 contracts in 196 fills across 86 of 130 windows. They are negative in every chronological split:
   - EARLY −0.241;
   - OOS −0.032;
   - FRESH −0.043;
   - A/B −0.084.

   Extending buys at or above the last fill are worth +$0.019, and first buys on a side +$0.055.
2. **The controller paths that do it:**
   - `TRAJECTORY_ADD` orders placed while the side was light or flat, and then sized past the deficit: 5.3 contracts, −$0.148;
   - `STRADDLE_RESTING` repeat rungs on a side that is already heavy: 2.7 contracts, −$0.147;
   - deeper rungs of the opening ladder: a smaller amount.

   The existing `straddle_stop_adding_below_cost` guard cannot see these buys. It acts only when a side is strictly heavier and its bid is below the side's average cost. The damaging buys are anchored to our last fill, and most were placed while the side was light or flat.
3. **Stale orders are not the mechanism.** Orders rest a median of 7 s (p90 15 s). Only 1–2 extending fills came from an order whose side fell ≥ 3–5 c between placement and the last step before the fill. The adverse move happens inside one step: it is the fill itself.
4. **The fix is a marginal-acquisition rule, not a stop-trading filter.** A buy below our last fill on that side may only *complete* (up to the deficit). It may not extend. Everything else is unchanged:
   - first buys;
   - buys at or above the anchor;
   - every completion;
   - lock-and-grow;
   - recovery.
5. **Result on top of R2 lock-and-grow** (current build, 97 windows), compared with a control that removes the *same contracts per window from the same 10 c price buckets* at random:

   | | Guard | Price-matched random control |
   |---|---|---|
   | Settled delta | **+$0.140** | +$0.061 |
   | Share of 200 controls beaten | **100% in OOS, FRESH and A/B** | |

   With all 130 windows: +$0.184 vs +$0.098 (EARLY 77%).
6. **What it costs:**
   - matched pair profit $0.58 → $0.36;
   - residual loss −$0.88 → −$0.41;
   - contracts −41%.

   Windows ending win-win go 47 → 83, positive windows 55 → 89, and unbalanced endings 94 → 40. The heavier side still lost 32 of those 40.
7. **About half of the gain is not specific to the anchor.** Removing equally cheap extending contracts at random already helps: the residual is the cheap side. The anchor adds +$0.06–0.08 on the current build beyond that. That part is the evidence that the controller can tell a deteriorating side from attractive accumulation using information it has when it places the order.
8. **Still not positive overall.** Over 130 windows the replay total moves from −$0.30 to −$0.06; on the 97 current-build windows from −$0.16 to about +$0.03. Mean effects are t ≈ 1.1–1.7 against zero. The test that carries weight is the comparison with matched random controls.

## 1. Data

- **131 live windows** (130 with fills): the earlier 107-window set plus the 24 A/B windows of 2026-12-05 15:00–17:00Z.
- Rebuilt with `scripts/l5_btc5m_opening_dataset.py`. 0 settled mismatches.
- Recomputed settled total −$0.3007 = −$0.1902 (107-window set) − $0.1105 (A/B, cash-confirmed).
- The fill table has 1,129 fills. Leg P&L sums to −$0.3007, and every fill except the 15 venue-final late fills maps to the STEP that placed its order.
- **Splits:**
  - EARLY: before 2026-12-04 1405z (older build).
  - OOS: 1405z … 2026-12-05 0315z.
  - FRESH: R1 0320z–0425z.
  - AB: 1500z–1655z.
  - "Current build" means OOS + FRESH + AB.

## 2. Attribution by path

Each fill is assigned to exactly one path, in this order of precedence: RECOVERY > COMPLETION > LATE_VENUE > STALE_EXTEND > OPEN > TRAJECTORY_ADD > SAME_SIDE_REPEAT.

- **OPEN:** an extending fill of an order placed before the window's first fill.
- **STALE_EXTEND:** the side's mid fell ≥ 5 c between placement and the last step before the fill.
- **Residual:** contracts left unmatched at the end of the window. It is shown under FIFO and under LIFO pair matching because it depends on the convention; the two agree.

| Path | Contracts | Leg P&L | Residual contracts (FIFO / LIFO) | Residual P&L (FIFO / LIFO) | Share of residual loss |
|---|---|---|---|---|---|
| OPEN | 11.91 | +0.073 | 1.20 / 1.26 | −0.235 / −0.202 | 27% |
| STALE_EXTEND | 0.09 | +0.049 | 0 / 0 | 0 / 0 | 0% |
| TRAJECTORY_ADD | 13.91 | +0.377 | 3.77 / 3.79 | −0.602 / −0.599 | **68%** |
| SAME_SIDE_REPEAT | 6.14 | −0.352 | 1.94 / 1.86 | −0.039 / −0.081 | 4–9% |
| RECOVERY | 1.20 | −0.068 | 0 / 0 | 0 / 0 | 0% |
| COMPLETION | 23.78 | −0.421 | 0.08 / 0.10 | −0.001 / −0.009 | 0% |
| LATE_VENUE | 0.38 | +0.002 | 0.38 / 0.36 | +0.002 / −0.010 | 0% |
| **Total** | 57.75 | **−0.301** | | **−0.882 / −0.908** | matched **+0.581 / +0.607** |

**How to read it.**
- Unmatched losses are **152% of matched profit**. In the A/B campaign alone they were 185%.
- Leg P&L alone misleads. A completion leg "loses" whenever the side it bought settles at 0, but the pair it closed is worth 1 minus the pair cost either way.
- The economic question is what each *extending* decision was eventually worth. Section 3 answers it.
- **Outstanding orders filling after the market moved against them:** with deterioration measured from placement to the reporting step, which includes the move that filled us, 30 OPEN, 76 TRAJECTORY_ADD and 26 SAME_SIDE_REPEAT fills saw the side down ≥ 5 c. That is the fill event itself, not an order left resting through a decline.

## 3. Marginal value of each extending purchase

**Method.** Each extending fill is credited, under FIFO matching, with:
- the pair margin (1 − p − p_completer) on the part later completed;
- its settlement P&L (won − p) on the part never completed.

These values sum exactly to the settled total. State is measured **at placement**, from fills strictly before the order was placed.

| Placement-time state of an extending buy | Fills | Contracts | Value | Per contract | EARLY | OOS | FRESH | AB |
|---|---|---|---|---|---|---|---|---|
| No previous fill on this side | 186 | 13.57 | +0.055 | +0.4 c | +0.036 | −0.013 | +0.058 | −0.026 |
| At or above our last fill on this side | 218 | 7.51 | +0.019 | +0.3 c | +0.061 | −0.070 | +0.030 | −0.002 |
| **Below our last fill on this side** | 196 | 11.35 | **−0.400** | **−3.5 c** | −0.241 | −0.032 | −0.043 | −0.084 |

**Below-last buys by path** (heavy or light/flat = this side's position when the order was placed):

| Path | Position at placement | Contracts | Value |
|---|---|---|---|
| TRAJECTORY_ADD | light/flat | 5.34 | −0.148 |
| SAME_SIDE_REPEAT | heavy | 2.70 | −0.148 |
| SAME_SIDE_REPEAT | light/flat | 1.65 | −0.074 |
| TRAJECTORY_ADD | heavy | 1.22 | −0.006 |

**What does not separate them, and is not used:**
- the side's price level;
- the minute of the window;
- averaging down measured against average cost, which is what the existing guard uses (−0.001);
- dose-response by size of the drop. It is not monotone: buys 20 c or more below the last fill are +0.019.

The damage is concentrated in re-buys **within 15 s** of the previous same-side fill (−7 c per contract, −$0.33). That is a one-sided sweep through our bids. No time cutoff is proposed: choosing one from this table would be fitting to the data.

## 4. The rule and its controls

**Replay** (`scripts/l5_btc5m_eval/residual_paths/replay.py`).
- Sequential. The rule sees the *replayed* inventory and our last replayed fill price.
- Fills are only dropped or truncated, never added or repriced.
- An original completion shrinks by exactly as much as the replayed deficit shrank, because the controller sizes completions to the residual.
- The identity replay reproduces −$0.3007, matched +$0.5811, residual −$0.8818.

**Controls.**
- (a) **Equal-volume:** the same extending contracts per window, removed at random from the replayed extending candidates.
- (b) **Price-matched:** the same contracts per window *and per 10 c price bucket*.
- 200 seeds each.

| Variant | Window set | Delta vs actual | Beats equal-volume controls | Bootstrap: rule minus control (90% CI, P≤0) |
|---|---|---|---|---|
| no-avg-down, tol 0 | current (97) | +0.189 | 100% in OOS, FRESH, AB | +0.245 [+0.137, +0.353], P < 0.001 |
| no-avg-down, tol 0 | all (130) | +0.237 | EARLY 60% | +0.249 [+0.073, +0.409], P = 0.011 |
| no-avg-down, tol 0.02 | current (97) | +0.223 | 100% in OOS, FRESH, AB | +0.256 [+0.156, +0.358], P < 0.001 |
| no-avg-down + lock-and-grow | current (97) | +0.194 | 100% in OOS, FRESH, AB | +0.273 [+0.166, +0.381], P < 0.001 |

| Variant (price-matched control, (b)) | EARLY | OOS | FRESH | AB | Current, rule vs control mean |
|---|---|---|---|---|---|
| tol 0, vs actual | 74% | 100% | 72% | 100% | +0.189 vs +0.129 |
| tol 0.02, vs actual | 6% | 100% | **0%** | 100% | +0.223 vs +0.178 |
| **tol 0 on top of lock-and-grow, vs lock-and-grow** | 77% | 100% | 100% | 100% | **+0.140 vs +0.061** |

**Choice.**
- **tol = 0, composed with the existing lock-and-grow (M = $0.01).** It is the only variant that beats the price-matched control in every current-build split.
- tol = 0.02 keeps more accumulation (matched 83% instead of 66%), but its extra gain is not anchor-specific: it beats 0% of price-matched controls in FRESH.

**Outcome shape** (final positions, 130 windows):

| | Actual | Lock-and-grow only | No-avg-down + lock-and-grow |
|---|---|---|---|
| Windows ending win-win | 47 | 58 | **83** |
| Final guarantee (sum) | $0.540 | $0.611 | $0.474 |
| Positive windows | 55 | 64 | **89** |
| Unbalanced endings / heavy side lost | 94 / 83 | 68 / 60 | **40 / 32** |
| Contracts / capital | 57.75 / $26.13 | 51.53 / $23.69 | 34.27 / $16.71 |
| Matched / residual | +0.581 / −0.882 | +0.414 / −0.657 | +0.355 / −0.414 |

**Mechanism.**
- The averaged-down contracts are cheap: about 27 c on average.
- When they are later completed, the completing leg costs about 61 c. The resulting pairs look cheap (about 0.88).
- About 40% of these contracts are never completed, and they settle near 0.
- Blocking them gives up about $0.2 of pair margin to avoid about $0.45 of residual loss.

**Limits.**
- Subset replay cannot model what the controller would have bought instead with the room it no longer spends.
- The rule was found on these 130 windows. Split consistency and the price-matched control are the defences, not an independent sample.
- Mean effects are below conventional significance against zero.
- Nothing here is realized P&L.

## 5. What was not repeated

Previously rejected, and not re-run:
- fair-value (`p_up`) inputs: they lose to the PMUS mid;
- static extension filters (`ext_p<0.20`, `ext_dog_t>=60`, `ext_traj_all`);
- late-lock and zero-floor rules;
- opening width;
- extra taker completion;
- toxicity proxies: no signed tape exists, and 5 s inference is about 59% accurate.

The new hypothesis is the **last-fill anchor at placement**, evaluated against a price-matched control. The earlier "fill-time heavy-trend" signal (AUC 0.74) was measured at fill time. This one is measured at placement.

## 6. Controller change (default off)

The change is on a local branch, `l5-btc5m-no-avg-down`, commit recorded in the patch header, based on the deployed `3e261e46e`. The patch is in `reports/evidence/residual_paths_20261205/no_avg_down_candidate.patch`.

- **`Params.straddle_no_avg_down_tol: Optional[Decimal] = None`.** None = off.
- **Env `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL`.**
  - Unset or empty: off.
  - A value in [0, 0.10]: that tolerance.
  - Set but unreadable or out of range: 0, the strictest reading. A mistyped value never turns the guard off.
- **`_no_avg_down()`, after unified lock protection.** For each side with an anchor:
  - buys priced below anchor − tol may only fill the side's deficit, net of everything on that side that can already fill;
  - new orders are trimmed on the 0.01 grid or withheld;
  - resting orders beyond the budget are cancelled, oldest kept first.
  - Never touched: buys at or above the anchor, the other side, recovery (which runs after), and lock-and-grow.
- **Executor:**
  - records `last_px` on the ledger's inventory leg at each booked fill, **only while the env is set**, so the default ledger is byte-identical. It survives a restart because the ledger validator ignores extra leg keys;
  - passes `last_fill_px` into `decide()` only when the guard is configured;
  - reports `sizing.no_avg_down` in STEP logs only when the guard is on.
- **Tests:** `tests/test_l5_btc5m_no_avg_down.py`, 22 tests covering:
  - OFF identical;
  - withhold, trim, cancel and tolerance;
  - pending cancels counted against the budget;
  - a 400-case property test: only removes, never below the deficit;
  - `decide()` removes UP@0.30, 0.50 and 0.10 against a 0.60 anchor and keeps UP@0.70 and every DOWN order;
  - the env parser;
  - ledger anchor written only when configured and surviving a restart.

  Regression (`pytest -k btc5m`): 2567/2567 pass on base, 2589/2589 on the candidate (the +22 are the new tests), 0 failures. See `regression.txt` in the evidence folder.

**Proposed configuration for any future campaign** (not requested here): the R2 lock-and-grow set plus `L5_BTC5M_STRADDLE_NO_AVG_DOWN_TOL=0`. The out-of-sample test would be a pre-registered alternating A/B (guard ON/OFF, lock-and-grow ON in both) with acceptance on settled P&L against the price-matched control. It needs separate owner authorization.

## 7. Reproduce

```
export L5_OPENING_STUDY_DIR=<dir with windows.csv + steps.csv.gz>   # evidence: windows_131.csv.gz, steps_131.csv.gz
export L5_SIZING_LOGS="<lane log globs, ':'-separated>"
python3 -c "import sys; sys.path.insert(0,'scripts/l5_btc5m_eval/residual_paths'); import load, pickle; pickle.dump(load.build(), open('fills131.pkl','wb'))"
python3 scripts/l5_btc5m_eval/residual_paths/attrib.py fills131.pkl
python3 scripts/l5_btc5m_eval/residual_paths/tables.py fills131.pkl
SEEDS=200 python3 scripts/l5_btc5m_eval/residual_paths/evaluate.py fills131.pkl no_avg_down no_avg_down_2c no_avg_down+lock
SEEDS=200 python3 scripts/l5_btc5m_eval/residual_paths/boot.py fills131.pkl no_avg_down no_avg_down_2c no_avg_down+lock
SEEDS=200 python3 scripts/l5_btc5m_eval/residual_paths/price_matched_control.py fills131.pkl no_avg_down no_avg_down_2c no_avg_down+lock
```

The fill table `fills131.pkl.gz` is in the evidence folder (gunzip it).
