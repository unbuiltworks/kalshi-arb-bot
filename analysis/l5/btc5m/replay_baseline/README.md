# Immutable replay baseline (2026-12-12, OFFLINE)

Sanitized replay inputs for the BTC5m lane campaigns of 2026-12-10/11, rebuilt from scratch with the read-only Railway get-logs tool (lane service, 30-minute slices, filter `"L5_BTC5M_STEP" OR "L5_BTC5M_SETTLE_RECON"`, limit 500). The sanitized files live in the session scratchpad only. **Committed here: the manifest and the scripts. No raw logs, order ids, account blocks or balances.**

* `export_baseline.py RAW_DIR OUT_DIR --empty 2026-12-11T0130Z 2026-12-11T0800Z` builds `<campaign>.txt` (format `LABEL {json}`, readable by `replay_eval.load_lines`) and `MANIFEST.json`. `--verify MANIFEST.json` re-runs and compares every sha256.
* Dedup: exact (timestamp, message). Sort: (timestamp, label, canonical JSON). Sanitize: `capacity_report.sanitize` (drops `account`, order ids -> sha256-8 tokens) plus 0x-address tokens. Campaign: majority `campaign_loss.campaign_id` of the market's STEPs.
* 32 slices with data plus 2 queried-empty slices (01:30Z, 08:00Z). **No slice reached the 500-entry limit** (largest: 315). 8,140 unique entries.
* Re-running the export from the same raw slices gives byte-identical files (`diff` of sha256 lists: identical; `--verify`: OK, run twice in fresh directories).

| campaign | settled windows | STEP | SETTLE_RECON | SETTLE_RECON_UNVERIFIED | sha256 (first 16) |
|---|---|---|---|---|---|
| btc5m-larger24-20261210-2325z | 21 | 1017 | 21 | 20 | 9c2b392d9a2d0680 |
| btc5m-acab24-20261211-0315z | 17 | 822 | 17 | 17 | 757aea5c48ee1779 |
| btc5m-fcvab24-20261211-0550z | 23 | 1094 | 23 | 19 | ef55dfd54b0952ee |
| btc5m-dsab24-20261211-1400z | 23 | 1058 | 23 | 22 | cd07326172ae207c |
| btc5m-dsob24-20261211-1605z | 24 | 1143 | 24 | 24 | e691cdeb81c77a04 |
| btc5m-dsob24-20261211-1830z | 24 | 1131 | 24 | 24 | 5519b6caaec2d38d |
| btc5m-integ24-20261211-2110z | 13 | 619 | 13 | 13 | 30d3eec8d1a10250 |

Full hashes and per-slice counts: `MANIFEST.json`. Not covered: btc5m-hybridcycle20 and btc5m-dom20 (2026-12-10 18:00-22:30Z; part of the earlier "FRESH 77"), and `L5_BTC5M_CLOSE` lines (fills while cancelling are therefore not in this baseline, as in all earlier exports).

## Cross-checks

* **The DEV re-export is reproduced exactly.** `attrib_eval.py` on dsab24 + dsob24 x2 (71 windows, conservative): base -2.2117, full -2.2269, identical to ABLATION.md. The HELDOUT_RESULT.md numbers (first export) remain irreproducible.
* **Logged live fills reproduce the venue totals recorded in APPROVAL_QUEUE** (`campaign_econ.py`): larger24 +0.0107 (queue: +$0.0107), acab24 +0.0327 (queue: A -0.0077 + B +0.0404 = +0.0327; the per-arm split also matches), fcvab24 +0.1338 (queue: +0.1400 incl. one pending window and one fill missing from the tape).
* **The replay has no parity with live on the same windows.** Replaying the *logged placements* (arm `base`, conservative fills) on the three positive campaigns gives **-1.7101 over 61 windows**, while their logged live fills settled **+0.1772** (lane oracle). On DEV 71: replay base -2.2117 vs live -0.1254. The replay's fill model loses about **0.03 $/window** more than live. Absolute replay levels (including "every controller arm loses money") must not be read as economics; only paired differences between arms are informative, and even those are unvalidated.

Scripts: `campaign_econ.py` (live-fill economics per campaign), `config_fingerprint.py` (STEP-logged arms/modes), `live_fill_age.py` (live fills by quote age and arm).
