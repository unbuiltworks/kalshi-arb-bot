# BTC5m live campaign monitor

`campaign_monitor.py` gives per-window and per-arm fill economics for a running or finished BTC5m campaign. It is read-only and offline: it reads log dumps and never touches Railway, orders or variables.

## 1. Pull the logs (Railway get-logs, read-only)

Always pass:
- project `50fb7357-e2bc-4d04-a49e-71eb5d73b0d1`
- environment `f3642d27-26dc-4e21-9170-bc76290c076f`
- service `09271601-9e58-4add-8343-fdabede5679d` (`l5-btc5m-live`)
- `types: ["deploy"]`

Large results are saved to a tool-results file. Pass that file to the monitor; never print it.

| Pull | `filter` (exact) | Time range | `limit` |
|---|---|---|---|
| A. STEPs + window close (per window) | `"L5_BTC5M_STEP" OR "L5_BTC5M_CLOSE"` | `HH:MM:00Z` to `HH:MM+5:30Z` for one window (about 55 STEPs, ~2–3 KB each; ~1.5 KB more with `L5_BTC5M_STEP_LOG_EVAL=YES` and the evaluator on) | 80 |
| B. Settlement + capital (whole campaign so far) | `"L5_BTC5M_MIDWINDOW_SETTLEMENT" OR "L5_BTC5M_PERSISTENT_WINDOW" OR "L5_BTC5M_SETTLEMENT_RECOVERY"` | campaign start to now | 100 |
| C. Safety events (whole campaign so far) | `"L5_BTC5M_BLOCKED" OR "L5_BTC5M_PERSISTENT_HALTED" OR "L5_BTC5M_CAMPAIGN_ENDED"` | campaign start to now | 50 |
| D. Optional, per window: post-only rejections and taker count | `"L5_BTC5M_SESSION_REPORT"` | `HH:MM+5:00Z` to `HH:MM+5:30Z` | 1 |

D lines are about 25 KB each, so pull them one window at a time only if you want the rejection rate. Everything else works without D.

Labels in the source:
- `L5_BTC5M_STEP`, `L5_BTC5M_CLOSE`, `L5_BTC5M_SESSION_REPORT`, `L5_BTC5M_MIDWINDOW_SETTLEMENT`, `L5_BTC5M_START`, `L5_BTC5M_BLOCKED`: `src/l5_btc5m_runner.py` (`self._log`).
- `L5_BTC5M_PERSISTENT_WINDOW`, `L5_BTC5M_SETTLEMENT_RECOVERY`, `L5_BTC5M_PERSISTENT_HALTED`, `L5_BTC5M_CAMPAIGN_ENDED`: `emit(...)` in the same file.

## 2. Run it

Re-run it after every pull. Overlapping pulls are deduplicated by (timestamp, message head). `--save-merged` keeps a growing local copy, so earlier tool-results files can be dropped from the command line.

```bash
cd /home/user/kalshi-arb-bot
python3 -I scripts/l5_btc5m_eval/live/campaign_monitor.py \
  --arms navd --lock-grow YES --date 2026-12-05 --first 2200z --last 2355z \
  --worktree /home/user/wt-navd \
  --save-merged /path/to/navd_campaign_merged.jsonl.gz \
  [/path/to/navd_campaign_merged.jsonl.gz] <tool-results files...>
```

For the fallback block, use `--first 2230z --last 0025z`. The last window is on 2026-12-06. Either drop `--date`, or run once per date.

Options:
- `--detail` lists every H3 row and any arm-integrity failure.
- `--json out.json` writes the per-window table.
- `--cash-confirmed` switches the P&L label from SETTLED to REALIZED. Pass it **only** after the close reconciliation confirms cash.

The monitor imports `src/l5_action_value.py` from `--worktree` with bytecode writing disabled, so it writes nothing into the release worktree. `--no-eval` skips the replay; evaluator verdicts logged on the STEP lines are still used (section 4).

Validation run on the completed 1500z–1655z lock-and-grow A/B:

```bash
python3 -I scripts/l5_btc5m_eval/live/campaign_monitor.py --arms lockgrow --lock-grow ALTERNATE \
  --date 2026-12-05 --first 1500z --last 1655z --cash-confirmed \
  reports/evidence/lockgrow_20261205/ab_campaign_lane_logs_1459z-1714z.jsonl.gz
```

It reproduces `reports/l5_btc5m_lockgrow_ab_campaign_close_20261205.md` to the cent on these figures:

| | A | B | Total |
|---|---|---|---|
| Realized | −0.0421 | −0.0684 | −0.1105 |
| Capital | 2.3608 | 1.7684 | |
| Matched-pair | +0.1034 | +0.0252 | |
| Residual | −0.1442 | −0.0936 | |

The close report's A residual of −0.1455 includes one 0.13-share 1600z fill that its STEP mirror missed. This monitor matches that mirror.

Feeding the same data split into a `{"deploy": [...]}` file plus a tool-results wrapper gives byte-identical output.

Run in `--arms navd` mode on that guard-less data, the monitor flags `GUARD_BLOCK_MISSING` in every odd window and reports H3 FAIL. That is the negative control.

## 3. What each column means

| Column | Meaning | Label |
|---|---|---|
| `acqF`, `acqQ` | fills that raised the guaranteed min(UP,DOWN) payoff, or completed a pair at locked pair cost ≤ 0.96 | fill-time |
| `lockQ`, `lockVal` | quantity completed at pair cost ≤ 0.96, and the value locked (`q × (1 − pair cost)`) | fill-time |
| `ovcapQ` | completion quantity above the 0.96 cap; the cost of completions above $1 is printed per arm | fill-time |
| `mvThru`, `mvProf` | missed: the side's ask at STEP k+1 ≤ its bid at STEP k, with no working buy on that side after STEP k. `mvProf` counts those where a clip at that bid would have raised the guarantee or completed at ≤ 0.96. The forgone guarantee assumes a fill at that bid, ignoring queue position. | MODELED |
| `rej` | post-only placements the venue REJECTED (book crossed in flight). Needs pull D. | venue |
| `evAgr` | steps where the evaluator's best-EV action agrees with the controller (buy on the same side, or hold and nothing placed) / steps evaluated | LOGGED when the STEP carries `action_eval`, else REPLAYED |
| `missG` | steps where the evaluator's best guarantee-raising buy (EV ≥ 0) was on a side where nothing was placed | LOGGED, else REPLAYED |
| `guard` | withheld/trimmed/cancelled counts from `sizing.no_avg_down`. That block is logged only while the guard is on, i.e. in G windows. | logged |
| `H3q` | averaging-down extending contracts, mirroring the frozen `navd_ab_eval.py` H3. Anchor = our last same-side fill before the order was placed; price < anchor − 0.005; non-completing part only; orders placed by a `RECOVERY_MAKER` step excluded. Pass ≤ 0.01 in G. **The frozen script is authoritative at close.** | fill-time |
| `pairPnL`, `resPnL` | matched-pair P&L `min(qU,qD) × (1 − avgU − avgD)`; residual `excess × (won − avg heavy)`. Only after settlement. The winner comes from `SETTLEMENT_RECOVERY.up_won`, or is inferred from settled P&L against the two payoffs (balanced windows need none). | SETTLED |
| `wwGrow` | new highs of the guarantee above $0 (each raises the payoff in both outcomes past every earlier level; a dip and re-gain is not counted twice) | fill-time |
| `pnl`, `label` | lane-settled net from the settlement records. OPEN → PENDING_SETTLEMENT → SETTLED → REALIZED (only with `--cash-confirmed`) | |

Capital line:
- **deployed:** filled cost.
- **freed:** `reservation.freed_usd` at settlement.
- **redeployed:** cost filled in windows that started after capital was freed (FIFO).

Safety lines:
- `CONTROLLER_ERROR`, halts, BLOCKED reasons, and unreadable settlements are reported under EVENTS.
- Lock-breach mirror: a non-recovery fill that lowered a guarantee already ≥ $0.01. The frozen O6 checker is authoritative.

## 4. The evaluator: LOGGED when the STEP carries it, else REPLAYED

### LOGGED (contemporaneous)

On a release containing `l5-btc5m-next` (`68d9da418` + `6cb21dc63`), `L5_BTC5M_STEP_LOG_EVAL=YES` puts three keys on every STEP line:
- `action_eval`: the evaluator's verdict for that step, compact (schema `"v": 1`). It is non-null only with `L5_BTC5M_ACTION_EVAL=SHADOW` and in the straddle path. Null means the executor did not evaluate that step, e.g. because the evaluator is off. `{"error": ...}` means the evaluator or the log block failed; orders are never affected.
- `no_avg_down_arm`: `{mode, arm, on, tol, window_index}`, or null when the guard is off.
- `lock_grow`: `{mode, arm, on, window_index, min_usd, dip_usd}`, or null when lock-and-grow is off.

When `action_eval` is present and not an error, the monitor uses it and counts the step as `logged`. It replays the same step as well (unless `--no-eval`) and prints:

```
logged vs replayed evaluator (same STEP): agree n/N = x%; differing fields {...}
```

The comparison covers `why`, the best action and the best guarantee (kind, side, price, qty, EV within 1e-6, expected guarantee change), and the hard-blocked guarantee counts. On live data, a difference measures the replay's approximations (table below): inventory, working orders, the floor and the anchors as rebuilt from the log. It does not mean the evaluator was wrong. `--detail` prints the differing fields per window.

The arm also comes from the logged block: `no_avg_down_arm.arm` for `--arms navd`, `lock_grow.arm` for `--arms lockgrow`. `lock_grow.on` and `no_avg_down_arm.on` set the replay's lock-preserve floor and guard anchors. Without the blocks, the arm comes from the slug and the lock mode from `--lock-grow`. A logged arm that differs from the slug's is printed (`arm source: ...; logged arm differs from slug in [...]`).

Both the compact form and the executor's full form (`68d9da418` alone) are read. Compact candidate keys: `px`, `qty`, `ev`, `pf` (fill probability), `worst_after`, `src` = value by source `{trade, reward, rebate, cont, naive}`, `risk` = risk if filled `{d_guar, guar_after, exp_d_guar, d_es, d_var, capital, d_unm}`, `hard` / `static` blocks, and `chosen_for` (risk tie-break). Rows in `top` carry only `ev` and `d_guar`. The report is `reports/l5_btc5m_step_log_eval_20261205.md`.

Check on a synthetic fixture (two scripted windows, logged verdicts computed from the true state):

```bash
python3 -I scripts/l5_btc5m_eval/live/test_campaign_monitor_logged_eval.py --worktree /home/user/wt-next   # compact form
python3 -I scripts/l5_btc5m_eval/live/test_campaign_monitor_logged_eval.py --worktree /home/user/wt-navd   # full form
```

Each prints ALL PASS. It checks that:
- logged steps are used as LOGGED, and logged vs replayed agree 19/19;
- stripping the blocks gives the same agreement figures when REPLAYED;
- null and error blocks fall back to REPLAYED;
- a perturbed verdict is reported by field;
- the logged arm is used, and a contradicting arm is reported;
- `--no-eval` still uses LOGGED.

It also runs under pytest with `L5_BTC5M_EVAL_WORKTREE=<worktree>`.

### REPLAYED (release 8f2cbe6f6, or the switch off)

Release 8f2cbe6f6 computes `action_eval` (when `L5_BTC5M_ACTION_EVAL=SHADOW`) but the runner's STEP log does not include it (`src/l5_btc5m_runner.py`, the `L5_BTC5M_STEP` dict). Neither does it log `no_avg_down_arm` or `lock_grow`. The monitor therefore recomputes `AV.evaluate` per STEP with the live defaults:
- the default value model;
- hard limits side $0.30, unmatched $0.10, window loss $0.20;
- static pair cap 0.96, no cutoff.

| Input to `evaluate` (and to `decide`) | In the STEP log? | Approximation |
|---|---|---|
| inventory at decision | no, only this step's fills | Cumulative STEP fills, including this step's fills. The executor polls fills before deciding, but a fill found while cancelling is reported in the same STEP after the decision. Cost excludes taker fees (venue fees were $0 in the 1500z A/B). |
| book | yes: `bid`, `ask`, `depth_at_decision` | Exact for the decision snapshot. |
| working orders (`rest` + new PLACEs) | no | Rebuilt from `placed`, `cancelled`, `fills` and `CLOSE`. In a closed window, an order never seen again is treated as venue-rejected. With pull D, `REJECTED` is exact. Cancels in flight (`cancel_pending`), order ages and recovery tags on resting orders are not known. At most the 8 newest working orders are kept (the evaluator's vertex limit). |
| lock-and-grow floor (`trajectory_floor`) | no | Recomputed from the rebuilt inventory with lock min $0.01 and dip $0.02. Lock-preserve per `--lock-grow`. |
| guard anchors (`last_fill_px`) | no | Last same-side fill price before this STEP, in G windows only. This matches the guard being on only in G. |
| clip (`qty`) | partly: `entry.qty` | `entry.qty`. Null when the entry path did not size, in which case FIXED_CLIP is not reported. |
| `p_up` | yes | Not used by the default model (fair = MID). |
| recovery history, `p_age_s`, loss room, params from the environment | no | Not needed by `evaluate`. Their absence means the monitor cannot replay `decide()` itself. |

**Consequence:**
- The agreement rate compares a reconstructed evaluator against what the controller actually placed. It is an approximation, labelled REPLAYED, and should not be read as a measured live agreement.
- Under the default no-edge model a maker buy has EV 0 and a taker buy has negative EV, so the best-EV action is almost always HOLD. "Agreement" then mostly measures how often the controller placed nothing, and the EV gap is about 0 by construction.
- The informative comparison is the best-guarantee line: how often the evaluator's guarantee-raising buy was offered, and how often the controller placed that side.

`L5_BTC5M_STEP_LOG_EVAL=YES` (above) removes this approximation for every step it logs.

## 5. Related tools

- `postonly_rejections.py` gives the cause of each venue post-only rejection, the latency source, and the one-tick-back / own-price counterfactuals (MODELED). It needs STEP and SESSION_REPORT lines. Report: `reports/l5_btc5m_postonly_rejections_20261205.md`.
- `reject_holdoff_test.py` is the pre-registered post-reject hold-off test. It FAILS.
- `test_campaign_monitor_logged_eval.py` is the LOGGED-vs-REPLAYED fixture check (section 4).
