## Per campaign (no invention): fills by decision; settled P&L old vs new

| camp | fills | KEPT | AVOIDED (+partial) | UNEVAL | avoided contracts | avoided settled $ | avoided mk30 $ | avoided mk300 $ | avoided good fills (settled>0) | settled old | settled new | delta | delta CI90 (markets) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| c02 | 4 | 2 | 0 (+0) | 2 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | +0.35 | +0.35 | +0.00 | None |
| c04 | 8 | 4 | 0 (+0) | 4 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | +0.54 | +0.54 | +0.00 | None |
| c05 | 9 | 5 | 0 (+0) | 4 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | +0.33 | +0.33 | +0.00 | [0.0, 0.0] |
| c06 | 2 | 1 | 0 (+0) | 1 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | +0.03 | +0.03 | +0.00 | None |
| c07 | 103 | 44 | 0 (+0) | 59 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | -12.42 | -12.42 | +0.00 | [0.0, 0.0] |
| c08 | 29 | 14 | 0 (+0) | 15 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | -1.52 | -1.52 | +0.00 | [0.0, 0.0] |
| c09 | 8 | 2 | 4 (+0) | 2 | 4.00 | +0.17 | +0.000 | +0.000 | 2 (+1.00) | +0.23 | +0.06 | -0.17 | None |
| c10 | 10 | 6 | 0 (+0) | 4 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | +0.25 | +0.25 | +0.00 | [0.0, 0.0] |
| c11 | 5 | 3 | 0 (+0) | 2 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | +0.12 | +0.12 | +0.00 | None |
| c12 | 6 | 3 | 2 (+0) | 1 | 2.00 | +0.03 | -0.015 | +0.105 | 1 (+0.58) | +0.11 | +0.08 | -0.03 | [-0.06, 0.0] |
| c13 | 5 | 2 | 0 (+0) | 3 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | -0.09 | -0.09 | +0.00 | [0.0, 0.0] |
| c14 | 21 | 12 | 1 (+0) | 8 | 1.90 | -0.85 | +0.009 | +0.009 | 0 (+0.00) | -7.15 | -6.30 | +0.86 | [0.0, 2.565] |
| d01 | 3 | 3 | 0 (+0) | 0 | 0.00 | +0.00 | +0.000 | +0.000 | 0 (+0.00) | -1.42 | -1.42 | +0.00 | None |
| d02 | 20 | 8 | 10 (+2) | 0 | 3.20 | -0.16 | -0.050 | +0.092 | 3 (+0.87) | -0.67 | -0.51 | +0.16 | None |
| ALL | 233 | 109 | 17 (+2) | 105 | 11.10 | -0.81 | -0.056 | +0.206 | 6 (+2.45) | -21.31 | -20.51 | +0.81 | [-0.269, 2.518] |

## Reasons

| camp | decision | reason | fills |
|---|---|---|---|
| c02 | KEPT | hedge:pairing_exempt | 2 |
| c02 | UNEVALUABLE | trend | 2 |
| c04 | KEPT | hedge:pairing_exempt | 4 |
| c04 | UNEVALUABLE | trend | 4 |
| c05 | KEPT | hedge:pairing_exempt | 5 |
| c05 | UNEVALUABLE | trend | 4 |
| c06 | KEPT | hedge:pairing_exempt | 1 |
| c06 | UNEVALUABLE | trend | 1 |
| c07 | KEPT | hedge:pairing_exempt | 44 |
| c07 | UNEVALUABLE | avgdown | 17 |
| c07 | UNEVALUABLE | no_order_time | 8 |
| c07 | UNEVALUABLE | trend | 34 |
| c08 | KEPT | hedge:pairing_exempt | 14 |
| c08 | UNEVALUABLE | avgdown | 5 |
| c08 | UNEVALUABLE | trend | 10 |
| c09 | AVOIDED | hedge_cap | 2 |
| c09 | AVOIDED | trend_while_resting | 2 |
| c09 | KEPT | hedge:pairing_exempt | 2 |
| c09 | UNEVALUABLE | trend | 2 |
| c10 | KEPT | hedge:pairing_exempt | 6 |
| c10 | UNEVALUABLE | trend | 4 |
| c11 | KEPT | hedge:pairing_exempt | 3 |
| c11 | UNEVALUABLE | avgdown | 1 |
| c11 | UNEVALUABLE | trend | 1 |
| c12 | AVOIDED | hedge_cap | 1 |
| c12 | AVOIDED | trend_at_placement | 1 |
| c12 | KEPT | hedge:pairing_exempt | 2 |
| c12 | KEPT | trend:unknown(engine) | 1 |
| c12 | UNEVALUABLE | trend | 1 |
| c13 | KEPT | hedge:pairing_exempt | 2 |
| c13 | UNEVALUABLE | no_order_time | 1 |
| c13 | UNEVALUABLE | trend | 2 |
| c14 | AVOIDED | avgdown_stale_fair | 1 |
| c14 | KEPT | hedge:pairing_exempt | 1 |
| c14 | KEPT | trend:falling_stabilised | 1 |
| c14 | KEPT | trend:flat | 1 |
| c14 | KEPT | trend:unknown(engine) | 9 |
| c14 | UNEVALUABLE | avgdown | 3 |
| c14 | UNEVALUABLE | trend | 5 |
| d01 | KEPT | trend:rising | 2 |
| d01 | KEPT | trend:unknown(engine) | 1 |
| d02 | AVOIDED | avgdown_gate | 4 |
| d02 | AVOIDED | hedge_cap | 1 |
| d02 | AVOIDED | trend_at_placement | 4 |
| d02 | AVOIDED | trend_while_resting | 1 |
| d02 | KEPT | trend:flat | 4 |
| d02 | KEPT | trend:rising | 4 |
| d02 | PARTIAL | hedge_cap | 2 |

## Per-fill quality (contract-weighted)

| set | fills | contracts | settled $/contract | mk30 $/contract (n) | mk300 $/contract (n) | residual-side share |
|---|---|---|---|---|---|---|
| all historical | 233 | 277.68 | -0.077 | -0.003 (98) | -0.019 (97) | 0.361 |
| new brain kept (kept qty) | 216 | 266.58 | -0.077 | -0.002 (86) | -0.022 (85) | 0.343 |
| avoided slice | 19 | 11.10 | -0.073 | -0.009 (14) | +0.034 (14) | 0.526 |
| evaluated only: kept | 23 | 26.52 | -0.115 | +0.019 (23) | -0.029 (22) | 0.913 |
| evaluated only: avoided non-hedge | 13 | 6.70 | -0.487 | -0.008 (11) | +0.026 (11) | 0.769 |
| UNEVALUABLE | 105 | 147.52 | -0.093 | -0.011 (37) | -0.034 (38) | 0.505 |

## Pair / residual / inventory (settled; old -> new)

| camp | pair old | pair new | residual old | residual new | inventory $ old | inventory $ new | settled per $ old | settled per $ new | unpaired contracts old | new |
|---|---|---|---|---|---|---|---|---|---|---|
| c02 | +0.350 | +0.350 | -0.000 | -0.000 | 9.65 | 9.65 | +0.036 | +0.036 | 0.00 | 0.00 |
| c04 | +0.540 | +0.540 | +0.000 | +0.000 | 7.46 | 7.46 | +0.072 | +0.072 | 0.00 | 0.00 |
| c05 | +0.330 | +0.330 | +0.000 | +0.000 | 6.67 | 6.67 | +0.049 | +0.049 | 0.00 | 0.00 |
| c06 | +0.030 | +0.030 | +0.000 | +0.000 | 0.97 | 0.97 | +0.031 | +0.031 | 0.00 | 0.00 |
| c07 | +2.233 | +2.233 | -14.651 | -14.651 | 55.36 | 55.36 | -0.224 | -0.224 | 38.85 | 38.85 |
| c08 | +0.387 | +0.387 | -1.908 | -1.908 | 11.82 | 11.82 | -0.129 | -0.129 | 6.40 | 6.40 |
| c09 | +0.235 | +0.060 | -0.000 | +0.000 | 3.76 | 1.94 | +0.062 | +0.031 | 0.00 | 0.00 |
| c10 | +0.250 | +0.250 | +0.000 | +0.000 | 6.75 | 6.75 | +0.037 | +0.037 | 0.00 | 0.00 |
| c11 | +0.120 | +0.120 | -0.000 | -0.000 | 2.88 | 2.88 | +0.042 | +0.042 | 0.00 | 0.00 |
| c12 | +0.105 | +0.075 | +0.000 | +0.000 | 2.89 | 1.92 | +0.036 | +0.039 | 0.00 | 0.00 |
| c13 | +0.065 | +0.065 | -0.158 | -0.158 | 1.87 | 1.87 | -0.050 | -0.050 | 0.63 | 0.63 |
| c14 | +0.140 | +0.140 | -7.292 | -6.437 | 15.15 | 14.30 | -0.472 | -0.440 | 33.72 | 31.82 |
| d01 | +0.000 | +0.000 | -1.420 | -1.420 | 1.42 | 1.42 | -1.000 | -1.000 | 3.00 | 3.00 |
| d02 | +0.051 | -0.005 | -0.719 | -0.505 | 2.87 | 1.31 | -0.233 | -0.389 | 1.20 | 0.80 |
| ALL | +4.836 | +4.575 | -26.149 | -25.080 | 129.53 | 124.33 | -0.165 | -0.165 | 83.80 | 81.50 |

## Throughput (same windows; new brain re-deploys nothing measurable)

| camp | window h | fills/h old | fills/h new (kept, incl. partial) | contracts/h old | new |
|---|---|---|---|---|---|
| c02 | 0.12 | 34.29 | 34.29 | 171.43 | 171.43 |
| c04 | 1.10 | 7.27 | 7.27 | 14.55 | 14.55 |
| c05 | 1.87 | 4.82 | 4.82 | 7.50 | 7.50 |
| c06 | 1.00 | 2.00 | 2.00 | 2.00 | 2.00 |
| c07 | 78.88 | 1.31 | 1.31 | 1.48 | 1.48 |
| c08 | 4.83 | 6.00 | 6.00 | 5.17 | 5.17 |
| c09 | 3.00 | 2.67 | 1.33 | 2.67 | 1.33 |
| c10 | 5.00 | 2.00 | 2.00 | 2.80 | 2.80 |
| c11 | 2.03 | 2.46 | 2.46 | 2.95 | 2.95 |
| c12 | 7.17 | 0.84 | 0.56 | 0.84 | 0.56 |
| c13 | 14.92 | 0.34 | 0.34 | 0.27 | 0.27 |
| c14 | 3.88 | 5.41 | 5.15 | 9.71 | 9.22 |
| d01 | 0.75 | 4.00 | 4.00 | 4.00 | 4.00 |
| d02 | 1.85 | 10.81 | 5.41 | 3.03 | 1.30 |

## Other results (JSON excerpt)

```
{
 "minpor_replay": {
  "actual": -0.668,
  "new": -0.51,
  "trend_only": -0.468,
  "fills_new": 10
 },
 "kept_same_side_adds": {
  "n": 4,
  "states": {
   "unknown(engine)": 2,
   "rising": 2
  },
  "settled": -0.71,
  "positive": 1
 },
 "kept_positive": {
  "n": 81,
  "settled": 49.0421,
  "mk30_pos": 41
 },
 "resting_contract_h": {
  "old": 84.54323451199996,
  "new": 84.42832756915557
 },
 "rewards": {
  "old_paid_all_116": 18.06,
  "new_paid_modeled_all_116": 18.06,
  "in_scope_rows": 31,
  "in_scope_old_paid": 1.01,
  "in_scope_old_skipped": 1.02,
  "in_scope_old_pending": 0,
  "in_scope_days_paid_old": [
   "2026-11-26"
  ],
  "in_scope_days_paid_new": [
   "2026-11-26"
  ],
  "rows_rescaled": 0,
  "rows_detail": []
 },
 "resting_contract_h_alloc": {
  "old": 84.54323451199996,
  "new": 63.16930690128472
 },
 "rewards_alloc": {
  "old_paid_all_116": 18.06,
  "new_paid_modeled_all_116": 18.06,
  "in_scope_rows": 31,
  "in_scope_old_paid": 1.01,
  "in_scope_old_skipped": 1.02,
  "in_scope_old_pending": 0,
  "in_scope_days_paid_old": [
   "2026-11-26"
  ],
  "in_scope_days_paid_new": [
   "2026-11-26"
  ],
  "rows_rescaled": 0,
  "rows_detail": []
 },
 "bounds": {
  "uneval_nonhedge": 105,
  "uneval_nonhedge_settled": -13.794,
  "uneval_same_side_adds": 39,
  "uneval_adds_settled": -11.204,
  "by_camp": {
   "c02": 0,
   "c04": 0,
   "c05": 0,
   "c06": 0,
   "c07": -6.741,
   "c08": -0.333,
   "c09": 0,
   "c10": 0,
   "c11": 0.415,
   "c12": 0,
   "c13": 0,
   "c14": -4.545,
   "d01": 0,
   "d02": 0
  }
 },
 "quality_alloc": {
  "kept (kept qty)": {
   "n": 195,
   "contracts": 239.98,
   "settled": -17.2831,
   "mk30_usd": -0.1135,
   "n_mk30": 65,
   "mk300_usd": -1.0995,
   "n_mk300": 66,
   "mk30_pc": -0.0014,
   "mk300_pc": -0.0132,
   "settled_pc": -0.072,
   "resid_share": 0.287
  },
  "avoided slice": {
   "n": 39,
   "contracts": 37.7,
   "settled": -4.03,
   "mk30_usd": -0.1835,
   "n_mk30": 34,
   "mk300_usd": -0.9815,
   "n_mk300": 32,
   "mk30_pc": -0.0056,
   "mk300_pc": -0.0342,
   "settled_pc": -0.1069,
   "resid_share": 0.718
  },
  "avoided by alloc depth cut": {
   "n": 19,
   "contracts": 24.2,
   "settled": -2.19,
   "mk30_usd": 0.38,
   "n_mk30": 19,
   "mk300_usd": -1.216,
   "n_mk300": 18,
   "mk30_pc": 0.0157,
   "mk300_pc": -0.0548,
   "settled_pc": -0.0905,
   "resid_share": 0.947
  },
  "ladder camps kept": {
   "n": 17,
   "contracts": 18.61,
   "settled": -5.0989,
   "mk30_usd": 0.0936,
   "n_mk30": 12,
   "mk300_usd": -0.1244,
   "n_mk300": 12,
   "mk30_pc": 0.0064,
   "mk300_pc": -0.0085,
   "settled_pc": -0.274,
   "resid_share": 0.765
  },
  "ladder camps all": {
   "n": 49,
   "contracts": 50.31,
   "settled": -9.3339,
   "mk30_usd": -0.0749,
   "n_mk30": 44,
   "mk300_usd": -1.2109,
   "n_mk300": 42,
   "mk30_pc": -0.0016,
   "mk300_pc": -0.0286,
   "settled_pc": -0.1855,
   "resid_share": 0.837
  }
 },
 "alloc_per_campaign": {
  "c13": {
   "old": -0.0935,
   "new": -0.0935,
   "contracts_old": 3.99,
   "contracts_new": 3.99,
   "boot": {
    "markets": 3,
    "diff": 0.0,
    "ci90": [
     0.0,
     0.0
    ]
   }
  },
  "c14": {
   "old": -7.1524,
   "new": -4.0174,
   "contracts_old": 37.72,
   "contracts_new": 11.82,
   "boot": {
    "markets": 10,
    "diff": 3.135,
    "ci90": [
     -2.98,
     9.61
    ]
   }
  },
  "d01": {
   "old": -1.42,
   "new": -0.99,
   "contracts_old": 3.0,
   "contracts_new": 2.0,
   "boot": {
    "markets": 1,
    "diff": 0.43,
    "ci90": null
   }
  },
  "d02": {
   "old": -0.668,
   "new": 0.002,
   "contracts_old": 5.6,
   "contracts_new": 0.8,
   "boot": {
    "markets": 1,
    "diff": 0.67,
    "ci90": null
   }
  }
 },
 "alloc_sensitivity": {
  "c13": {
   "settled_new": -0.0935,
   "avoided": 0
  },
  "c14": {
   "settled_new": -4.0174,
   "avoided": 14
  },
  "d01": {
   "settled_new": -0.99,
   "avoided": 1
  },
  "d02": {
   "settled_new": 0.002,
   "avoided": 18
  },
  "ALL": {
   "settled_new": -17.2831,
   "boot": {
    "markets": 71,
    "diff": 4.03,
    "ci90": [
     -2.22,
     11.07
    ]
   }
  }
 },
 "selection": {
  "passes": 500,
  "rows_ok": 980,
  "floor_ok": 0,
  "promotable": 0
 },
 "selection_upper": {
  "passes": 500,
  "rows_ok": 980,
  "floor_ok": 28,
  "promotable": 10,
  "order_changed": 4
 },
 "selection_changed_examples": [],
 "kalshi_stale_modeled": {
  "c12": {
   "refusals": 67,
   "modeled_contracts": 0.33,
   "modeled_settled": -0.185,
   "basis": "fills/contract-ordered 0.004 x settled/contract -0.557"
  },
  "d01": {
   "refusals": 11,
   "modeled_contracts": 6.6,
   "modeled_settled": -3.124,
   "basis": "fills/contract-ordered 0.600 x settled/contract -0.473"
  },
  "d02": {
   "refusals": 31,
   "modeled_contracts": 1.2,
   "modeled_settled": -0.717,
   "basis": "fills/contract-ordered 0.160 x settled/contract -0.599"
  }
 },
 "order_trend_states": {
  "unknown": 3011,
  "rising": 180,
  "falling_discount": 53,
  "falling_deteriorating": 32,
  "flat": 358,
  "falling_stabilised": 45,
  "fair_deteriorating": 26
 }
}
```
