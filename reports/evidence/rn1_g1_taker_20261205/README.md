# Evidence: RN1 G1 selective taker test (2026-12-05)

Report: `reports/rn1_g1_selective_taker_20261205.md`. Verdict: **FAIL**. Everything is HYPOTHETICAL
(tape replay settled at public settlementPx); nothing is realized P&L.

| File | What |
|---|---|
| `PREREGISTRATION.md` | Fixed before any settlement was fetched (commit `088ffaa2b`) |
| `settlements.json` | Keyless `gateway.polymarket.us/v1/markets/{slug}/bbo` state + settlementPx, 211 markets |
| `result.json` | Primary cell, splits, secondary k, fee sensitivity, size ladder, controls C1/C2, verdict checks, per-take detail |

## Inputs

| Tag | Source |
|---|---|
| nov21, nov28 | this branch: `analysis/l5/sports_wallets/cross_venue_20261121_2218_0015_sizes.jsonl.gz`, `cross_venue_20261128_1328_2255_depth.jsonl.gz` |
| nov29us | `git show origin/data/l5-sports-evidence:data/sports_evidence/recordings/cross_venue_20261129_1305-1605.jsonl.gz` |
| nov29tn | `git show origin/dev/l5-rc1:analysis/l5/sports/rc1_completion_20261203/tapes/rec_tennis/frames/tri_20261129T1{4,5}.jsonl.gz` |
| dec02 | `git show origin/dev/l5-rc1:analysis/l5/sports/rc1_completion_20261203/tapes/eecap/out/ee_20261202T18_2260.jsonl.gz` (saved as `ee_ee_20261202T18_2260.jsonl.gz`) |

## Re-run

```
IN=<dir with the four copied files>
G1_IN=$IN python3 scripts/rn1_g1/g1_settle_fetch.py reports/evidence/rn1_g1_taker_20261205/settlements.json  # only if missing
G1_IN=$IN G1_CACHE=<scratch dir> python3 scripts/rn1_g1/g1_eval.py \
    reports/evidence/rn1_g1_taker_20261205/settlements.json reports/evidence/rn1_g1_taker_20261205/result.json
```
Seeds fixed (bootstrap 7, C1 11, C2 13). About 10 minutes.
