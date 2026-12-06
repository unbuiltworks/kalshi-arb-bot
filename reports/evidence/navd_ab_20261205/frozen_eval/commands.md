# Frozen evaluation of the BTC5m guard A/B: commands and inputs

This run was read-only. Nothing was set on Railway, nothing was deployed, and no order was placed or cancelled.

The procedure follows the 131-window study (`reports/l5_btc5m_residual_paths_20261205.md` §"reproduce"):
1. rebuild the dataset with `scripts/l5_btc5m_opening_dataset.py`;
2. build `fills.pkl` with `load.build()`;
3. run the frozen `navd_ab_eval.py`.

The code is at repo HEAD `67fd552f3`.

| Frozen file | SHA-256 |
|---|---|
| `scripts/l5_btc5m_eval/residual_paths/navd_ab_eval.py` | `648b5def…4460fff5` (unedited; last touched in `748762af0`) |
| `reports/l5_btc5m_no_avg_down_preregistration_20261205.md` | `fdb561eb…107f10c3`. It matches `L5_STATUS.md`. |

## Inputs

| File | Content | SHA-256 |
|---|---|---|
| `../navd_campaign_merged.jsonl.gz` | STEP, CLOSE and MIDWINDOW_SETTLEMENT lines for all 24 windows. It is identical to the committed version. | `bbc047d7…01d879e` |
| `../pullB_settled_2200_2255_transcribed.json` | Settlement lines for 2200z–2255z | `068f2211…60ab0f07` |
| `../pullB_settled_2300_2355_transcribed.json` | Settlement lines for 2300z–2355z, including SETTLEMENT_RECOVERY | `b902f8c1…ea9e1` |
| `session_reports_2200_2355.jsonl.gz` | The 24 `L5_BTC5M_SESSION_REPORT` lines. Deployment `8ebe8d42-8111-4d32-91f8-c33f7cbe7930`, one line per window. | — |
| `gateway_cache.json.gz` | Public gateway market records. The dataset builder fetched them at build time, 30 GETs with no errors. | — |

The session reports were pulled with Railway MCP `get-logs`, read-only:
- project `50fb7357-…`
- environment `f3642d27-…`
- service `09271601-…`
- types `["deploy"]`
- filter `"L5_BTC5M_SESSION_REPORT"`

| Call | Range | Limit |
|---|---|---|
| 1 | `2026-12-05T22:05:00Z..22:05:30Z` (2200z) | 1 |
| 2 | `22:10:00Z..23:00:30Z` (2205z–2255z) | 20 |
| 3 | `23:04:00Z..2026-12-06T00:01:00Z` (2300z–2355z) | 20 |

The pulled records were merged as `{timestamp,message}` JSONL.

## Commands

```bash
N=<scratch dir>; E=reports/evidence/navd_ab_20261205
gunzip -c $E/navd_campaign_merged.jsonl.gz > $N/raw/navd_campaign_merged.jsonl
gunzip -c $E/frozen_eval/session_reports_2200_2355.jsonl.gz > $N/raw/session_reports_2200_2355.jsonl

# 1. dataset (windows.csv, steps.csv.gz, summary.json)
python3 scripts/l5_btc5m_opening_dataset.py --out $N/dataset \
  --logs $N/raw/navd_campaign_merged.jsonl $N/raw/session_reports_2200_2355.jsonl \
  --railway $E/pullB_settled_2200_2255_transcribed.json $E/pullB_settled_2300_2355_transcribed.json \
  --railway-list /nonexistent --metrics
#   -> 24 live windows, 0 excluded, 0 settled mismatches, settled total -0.0681

# 2. fill table
export L5_OPENING_STUDY_DIR=$N/dataset L5_SIZING_LOGS=$E/navd_campaign_merged.jsonl.gz
python3 -c "import sys; sys.path.insert(0,'scripts/l5_btc5m_eval/residual_paths'); import load, pickle; pickle.dump(load.build(), open('$N/fills.pkl','wb'))"
#   -> 133 fills (every one with a sizing why)

# 3. frozen evaluator
cd scripts/l5_btc5m_eval/residual_paths
python3 navd_ab_eval.py $N/fills.pkl $N/dataset/windows.csv \
  cpc-btc-updown-5m-2026-12-05-2200z cpc-btc-updown-5m-2026-12-05-2355z > navd_ab_eval_out.txt
#   rc 0, empty stderr

# 4. H3 sensitivity: a separately labelled analysis, not the frozen evaluator
python3 $E/frozen_eval/h3_sensitivity.py $N/fills.pkl $E/navd_campaign_merged.jsonl.gz > h3_sensitivity_out.txt
```
