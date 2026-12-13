# C6 ablation tape format (input to tests/test_l5_btc5m_c6_ablation.py)

Use: `L5_C6_ABLATION_WINDOWS=<dir> L5_C6_ABLATION_OUT=<out.json> python -m pytest -q -p no:cacheprovider tests/test_l5_btc5m_c6_ablation.py::test_ablation_full`

- One window per file, `<dir>/*.json` (UTF-8 JSON, any file name ending `.json`). Files are read in sorted name order.
- Top-level object:

| key | type | required | meaning |
|---|---|---|---|
| `window` | string | yes | unique window name, e.g. `c4-1300z`. It is used as the row label; a duplicate name replaces the earlier file |
| `settle_px` | string `"1"` or `"0"` | yes (default `"0"` if absent) | `"1"` = UP won, `"0"` = DOWN won |
| `rows` | array | yes, non-empty | book samples (below) |
| any other key | any | no | ignored (put provenance here, e.g. `source`, `settle_note`) |

- Each element of `rows`:

| key | type | meaning |
|---|---|---|
| `t` | number | seconds from the window start (may be negative for pre-open samples; ~-40 to 330 is used) |
| `bid` | number or decimal string | best **UP** bid, strictly 0 < bid < ask < 1 |
| `ask` | number or decimal string | best **UP** ask |

  The DOWN book is derived as DOWN bid = 1 - UP ask, DOWN ask = 1 - UP bid. Rows are sorted by `t`; the book at
  time t is the last row with `row.t <= t` (the first row before the first sample). Rows with a null or
  unusable book must be omitted (the last valid book is then held).
- Fills are simulated (CENTRAL: a resting bid fills when its side's ask reaches it or its side's bid drops
  below it; PESSIMISTIC: only when its side's bid is two ticks below it). Depth, trades and queue fields are not
  read by this version of the harness; extra row keys are ignored, so they may be included for later models.
- Example: `analysis/l5/btc5m/c6_ablation/c4_1325z_steps.json`.
