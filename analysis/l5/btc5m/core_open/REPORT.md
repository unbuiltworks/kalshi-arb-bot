# BTC5m core opening: maker both sides, wait, then a price-protected taker (default OFF)

Branch `dev/l5-btc5m-core-open`, base `a6ab58251585c57347afdc7c2eff9a2406967d6c` (C104 lane release). For a campaign
AFTER C104. Nothing here is deployed, armed or approved. **Every number below is SIMULATED** (offline replay of 91
recorded windows, 2026-12-10 23:25Z to 2026-12-11 06:55Z, through the production runner / controller / executor;
replay has not shown parity with live execution, so these are not profit evidence).

## The change (41 lines in two existing files, no new module)

| env | default | bound | meaning |
|---|---|---|---|
| `L5_BTC5M_MH_OPEN_CORE_TAKER` | unset (OFF) | exact `ON` | needs `L5_BTC5M_MH_OPEN_STATES=ON`, else the config is INVALID (fail closed) |
| `L5_BTC5M_MH_OPEN_CORE_WAIT_S` | 20 | integer 0..120 | seconds after the maker opening is placed before the taker may cross |
| `L5_BTC5M_MH_OPEN_CORE_PAIR_CAP` | 0.98 | 0.80..1.31, cent grid | all-in pair cap of that taker (heavy leg avg + limit + worst taker fee per share) |

- `src/l5_btc5m_maker_hybrid.py`: parse the three values into `cfg["open_core"]`; `fallback_cfg_for` uses the core
  cap for the opening recovery. The per-order loss allowance is NOT touched (still min(fallback, recovery) <= 0.10).
- `src/l5_btc5m_execution.py::_mh_fallback_step`: with the switch on, the recovery trigger is "wait_s since the
  opening placement" instead of "at once on the first fill". Everything after the trigger is the existing recovery:
  exact-id cancel of the resting maker leg first, then one limit order sized by the displayed-depth walk (0.25
  haircut), refused when the cap, the per-order loss, the window room or `risk_ok` is not met. No market orders.
- Unchanged: 1 retry, 120 s deadline, window loss 0.50, unmatched 0.40, per-side 1.20, exposure 2.00, daily and
  campaign limits, stop rules, watchdog, reservation, accounting, cycle taker (1 order/window, $0.03).
- "Neither leg filled": no new code. The existing last resort (`taker_pair_last_resort`, `last_resort_after_s`, H1
  taker pair with its own cap, code bound 1.06, and its own approval package) already does this; replayed below as
  `CORE_LR`.

Switch OFF = base: `tests/test_l5_btc5m_core_open_parity.py` runs one driver on this tree (unset, and with
non-enabling values plus wait/cap present) and on `a6ab5825` via `git archive`; sends, exact-id cancels, open sets,
orders, place traces, steps, plans, cycles and payoffs are identical on 6 sim scenarios and every e2e scenario
(both arms, live switches, with and without the planner, opening-recovery sequences).

## Replay (SIMULATED)

All arms: C104 setting (opening state machine, late guard 150, Win-Win inventory planner `risk_budget_usd` 0.05).
`BASE` = today (recovery crosses at once, cap 0.98). `CORE|cap` = switch on, wait 20 s. Caps fixed before the run
(owner's list). `CORE60` (wait 60 s) was added AFTER seeing the first table: post hoc. `CORE_LR` = CORE + last resort.
Fill models: THROUGH / QUEUE on the 5 s step, `_L1` = 1 s placement latency.

Columns: open = windows with an opening placed; 2sd / 1leg = two-sided / one-legged openings; none = opening
placed, nothing held; cover = BASE one-legged windows now two-sided; tk = filled taker orders (all kinds); fees =
taker fees rounded UP to the cent per order; matched = matched-pair P&L; resid = P&L of unmatched inventory (every
unmatched window lost, so resid = residual losses); net = whole-window settled net, fees rounded up; se = window
bootstrap; diff = paired difference to BASE. USD, sum over 91 windows.

```

== QUEUE  (SIMULATED; net and fees with the taker fee rounded up per order)
arm           open  2sd 1leg none  cover    tk   fees  matched    resid  resLoss    net       se   diff      se
BASE            71   58   13    0   0/13     7   0.07    2.285   -3.861   -3.861 -1.633    0.911  0.000   0.000
CORE|0.98       71   58   13    0   0/13     7   0.07    2.285   -3.861   -3.861 -1.633    0.911  0.000   0.000
CORE|1.00       71   58   13    0   0/13     7   0.07    2.285   -3.861   -3.861 -1.633    0.911  0.000   0.000
CORE|1.02       71   58   13    0   0/13    10   0.13    2.312   -3.763   -3.763 -1.531    0.912  0.102   0.147
CORE|1.05       71   58   13    0   0/13    15   0.23    2.174   -3.843   -3.843 -1.779    0.909 -0.145   0.057
CORE|1.10       71   58   13    0   0/13    25   0.43    1.535   -3.931   -3.931 -2.574    0.904 -0.941   0.230
CORE|1.20       71   65    6    0   7/13    38   0.68    0.520   -2.530   -2.530 -2.286    0.749 -0.652   0.579
CORE|1.31       71   65    6    0   7/13    38   0.68    0.520   -2.530   -2.530 -2.286    0.749 -0.652   0.579

== QUEUE_L1  (SIMULATED; net and fees with the taker fee rounded up per order)
arm           open  2sd 1leg none  cover    tk   fees  matched    resid  resLoss    net       se   diff      se
BASE            71   61   10    0   0/10     0   0.00    3.257   -4.990   -4.990 -1.732    0.825  0.000   0.000
CORE|0.98       71   61   10    0   0/10     0   0.00    3.257   -4.990   -4.990 -1.732    0.825  0.000   0.000
CORE|1.00       71   61   10    0   0/10     0   0.00    3.257   -4.990   -4.990 -1.732    0.825  0.000   0.000
CORE|1.02       71   61   10    0   0/10     5   0.10    3.317   -4.975   -4.975 -1.692    0.838  0.041   0.206
CORE|1.05       71   61   10    0   0/10     8   0.16    3.048   -4.934   -4.934 -1.938    0.824 -0.206   0.146
CORE|1.10       71   61   10    0   0/10    16   0.31    2.553   -4.740   -4.740 -2.292    0.822 -0.559   0.210
CORE|1.20       71   67    4    0   6/10    28   0.54    1.696   -3.682   -3.682 -2.177    0.684 -0.444   0.497
CORE|1.31       71   67    4    0   6/10    28   0.54    1.696   -3.682   -3.682 -2.177    0.684 -0.444   0.497
CORE60|1.02     71   61   10    0   0/10     1   0.02    3.255   -5.001   -5.001 -1.752    0.826 -0.020   0.020
CORE60|1.05     71   61   10    0   0/10     2   0.04    3.206   -4.999   -4.999 -1.805    0.826 -0.073   0.055
CORE60|1.10     71   61   10    0   0/10     4   0.08    3.088   -4.956   -4.956 -1.894    0.826 -0.162   0.078
CORE60|1.20     71   63    8    0   2/10     9   0.18    2.811   -4.586   -4.586 -1.835    0.767 -0.103   0.244
CORE60|1.31     71   63    8    0   2/10     9   0.18    2.811   -4.586   -4.586 -1.835    0.767 -0.103   0.244
CORE_LR|1.00    71   58   10    3   0/10     0   0.00    3.127   -4.905   -4.905 -1.778    0.821 -0.045   0.079
CORE_LR|1.02    71   61   10    0   0/10    11   0.22    3.115   -4.995   -4.995 -1.953    0.837 -0.221   0.243
CORE_LR|1.05    71   61   10    0   0/10    12   0.24    2.832   -4.954   -4.954 -2.201    0.824 -0.469   0.197
CORE_LR|1.10    71   61   10    0   0/10    19   0.37    2.399   -4.785   -4.785 -2.509    0.822 -0.777   0.256
CORE_LR|1.20    71   67    4    0   6/10    31   0.60    1.579   -3.726   -3.726 -2.358    0.687 -0.626   0.519
CORE_LR|1.31    71   67    4    0   6/10    31   0.60    1.579   -3.726   -3.726 -2.358    0.687 -0.626   0.519

== THROUGH  (SIMULATED; net and fees with the taker fee rounded up per order)
arm           open  2sd 1leg none  cover    tk   fees  matched    resid  resLoss    net       se   diff      se
BASE            71   57   14    0   0/14     9   0.09    2.309   -4.100   -4.100 -1.866    0.924  0.000   0.000
CORE|0.98       71   57   14    0   0/14     9   0.09    2.309   -4.100   -4.100 -1.866    0.924  0.000   0.000
CORE|1.00       71   57   14    0   0/14     9   0.09    2.309   -4.100   -4.100 -1.866    0.924  0.000   0.000
CORE|1.02       71   57   14    0   0/14    13   0.18    2.335   -4.206   -4.206 -1.976    0.918 -0.110   0.096
CORE|1.05       71   57   14    0   0/14    18   0.28    2.132   -4.082   -4.082 -2.087    0.920 -0.221   0.065
CORE|1.10       71   57   14    0   0/14    30   0.50    1.516   -4.194   -4.194 -2.890    0.912 -1.025   0.239
CORE|1.20       71   65    6    0   8/14    44   0.78    0.300   -2.596   -2.596 -2.619    0.759 -0.753   0.615
CORE|1.31       71   65    6    0   8/14    44   0.78    0.300   -2.596   -2.596 -2.619    0.759 -0.753   0.615

== THROUGH_L1  (SIMULATED; net and fees with the taker fee rounded up per order)
arm           open  2sd 1leg none  cover    tk   fees  matched    resid  resLoss    net       se   diff      se
BASE            71   60   11    0   0/11     0   0.00    3.162   -4.915   -4.915 -1.753    0.849  0.000   0.000
CORE|0.98       71   60   11    0   0/11     0   0.00    3.162   -4.915   -4.915 -1.753    0.849  0.000   0.000
CORE|1.00       71   60   11    0   0/11     0   0.00    3.162   -4.915   -4.915 -1.753    0.849  0.000   0.000
CORE|1.02       71   60   11    0   0/11     5   0.10    3.232   -4.924   -4.924 -1.725    0.862  0.028   0.198
CORE|1.05       71   60   11    0   0/11     8   0.16    2.956   -4.873   -4.873 -1.969    0.852 -0.216   0.142
CORE|1.10       71   60   11    0   0/11    17   0.32    2.517   -4.901   -4.901 -2.491    0.845 -0.739   0.218
CORE|1.20       71   67    4    0   7/11    29   0.56    1.642   -3.671   -3.671 -2.230    0.698 -0.477   0.498
CORE|1.31       71   67    4    0   7/11    29   0.56    1.642   -3.671   -3.671 -2.230    0.698 -0.477   0.498
CORE60|1.02     71   60   11    0   0/11     1   0.02    3.160   -4.926   -4.926 -1.773    0.850 -0.020   0.020
CORE60|1.05     71   60   11    0   0/11     2   0.04    3.100   -4.914   -4.914 -1.827    0.850 -0.074   0.055
CORE60|1.10     71   60   11    0   0/11     4   0.08    3.003   -4.891   -4.891 -1.913    0.850 -0.160   0.077
CORE60|1.20     71   63    8    0   3/11    10   0.20    2.717   -4.395   -4.395 -1.746    0.776  0.007   0.264
CORE60|1.31     71   63    8    0   3/11    10   0.20    2.717   -4.395   -4.395 -1.746    0.776  0.007   0.264
CORE_LR|1.00    71   57   11    3   0/11     0   0.00    3.053   -4.830   -4.830 -1.777    0.846 -0.024   0.067
CORE_LR|1.02    71   60   11    0   0/11    11   0.22    3.052   -4.943   -4.943 -1.963    0.863 -0.210   0.232
CORE_LR|1.05    71   60   11    0   0/11    12   0.24    2.738   -4.887   -4.887 -2.228    0.852 -0.475   0.189
CORE_LR|1.10    71   60   11    0   0/11    20   0.38    2.367   -4.963   -4.963 -2.722    0.844 -0.969   0.251
CORE_LR|1.20    71   67    4    0   7/11    32   0.62    1.529   -3.733   -3.733 -2.424    0.700 -0.672   0.515
CORE_LR|1.31    71   67    4    0   7/11    32   0.62    1.529   -3.733   -3.733 -2.424    0.700 -0.672   0.515
```

Limits held in every arm: worst window -0.285 (limit 0.50), unmatched at most 0.50 shares, per-side cost at most
1.196 (limit 1.20), exposure at most 1.77 (limit 2.00), 0 reservation violations, dearest taker limit 0.78.

## What it shows

1. **Caps 0.98 and 1.00 change nothing.** 20 s after placement no missing leg was buyable at an all-in pair <= 1.00.
2. **Caps 1.02 to 1.10 fix none of the one-legged openings** (0 of 10-14 covered). The extra taker orders land in
   windows that the maker would have completed anyway a little later, at 0.94-0.96; each one converts a profitable
   maker pair into a pair at up to the cap. Net vs today: 1.02 +0.03/+0.04/+0.10/-0.11 (inside 1 se, i.e. zero);
   1.05 -0.15 to -0.22 (1.4-3.4 se, all four models); 1.10 -0.56 to -1.03 (2.7-4.3 se).
3. **Cap 1.20 covers 6-8 of 10-14 one-legged openings** and cuts residual losses by 1.2-1.5, but matched P&L falls
   by 1.5-2.0 and fees (rounded up) rise by 0.54-0.69: net -0.44 to -0.75 vs today (about 1 se).
4. **Cap 1.31 is identical to 1.20**: at 0.50 shares the unchanged 0.10 per-order loss allowance refuses any pair
   above about 1.20 all-in. Using 1.31 in full would need a per-order loss of about 0.16, above the approved 0.10
   and above the code bound; not implemented.
5. **Last resort (neither filled) makes every cap worse** by 0.02-0.26: it withdraws both maker legs at 20 s in
   windows where they would have filled later.
6. Post hoc: with a 60 s wait the harm at 1.02-1.10 shrinks to -0.02 to -0.16 and 1.20 is +0.01 / -0.10 (se 0.25),
   covering 2-3 one-legged openings. Not distinguishable from today.

## Recommendation (total window economics)

No cap above the approved 0.98 improves whole-window net in this sample; reliability bought with the taker costs
more than the residual losses it removes. If the switch is used at all, **1.02 with the 20 s wait** is the highest
cap that is not net-negative (difference to today inside 1 se in all four models, 5 extra taker orders, fees +0.10).
1.05 and above are net-negative; 1.20 buys the completion rate (92-94% two-sided) at a simulated cost of 0.4-0.8 per
91 windows. This is a replay without live parity: the only way to settle it is a bounded live comparison.

## Authorizations needed (owner, own words, exact SHA)

| item | current approval | current code bound | this branch | needed for |
|---|---|---|---|---|
| taker activation of the core opening (switch ON) | not approved | - | default OFF | any use |
| opening all-in pair cap | 0.98 | recovery 1.12 | core cap bound 1.31 (new) | 1.00 none in effect; 1.02 / 1.05 / 1.10 exceed approval; 1.20 / 1.31 exceed approval and the old 1.12 bound |
| new code bound 1.31 itself | - | - | new | merging this branch |
| wait before crossing | recovery crosses at once | - | 0..120, default 20 | any use |
| per-order max loss | 0.10 | <= 0.10 | unchanged | none; raising it (about 0.16 for a full 1.31) is NOT proposed |
| retries / deadline | 1 / 120 s | - | unchanged | none |
| last resort taker pair (neither filled) | not approved | H1 pair cap 1.06, own package | not enabled | only if wanted; not recommended |
| cycle taker | 1 order/window, $0.03 | - | unchanged | none |
| window / campaign limits | 0.50 / 0.40 / 1.20 / 2.00 | - | unchanged | none |

## Reproduce

```
L5_CO_OUT=<dir> L5_CO_SHARD=i/4 L5_CO_MODELS=THROUGH_L1,QUEUE_L1,THROUGH,QUEUE python -m pytest -q -p tests.conftest \
  -p no:cacheprovider analysis/l5/btc5m/core_open/replay_core.py --basetemp=<private>
python analysis/l5/btc5m/core_open/aggregate_core.py <dir> core_open_results.json
```
Needs the recorded-window cache used by `analysis/l5/btc5m/open_admission_v2/replay_recorded.py`.

Not verified: live parity of the replay; real queue position and cancel latency; fee rounding on the venue (nearest
cent was observed live once, rounded up is used here); behaviour beyond these 91 windows (one night).
