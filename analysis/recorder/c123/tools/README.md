# C1–C3 recorder analysis tools (offline)

These scripts reproduce `analysis/recorder/c123/REPORT*.md`. They are read-only, place no orders and open no sockets.

- **Market data:** MEASURED.
- **Our orders:** SIMULATED.
- **Fill model:** ASSUMED (stated in each report).

The raw data is **private** and is never committed. Download it yourself into a private directory outside git: the bucket credentials and location are deliberately not recorded here. The expected layout is `<data_dir>/MANIFEST.json`, `<data_dir>/calib/*.jsonl` and `<data_dir>/md/*.jsonl.gz`.

Run Python with `-I` on downloaded data. Keep the scripts and the data in separate directories.

## 0. Verify the download

```
python3 -I scripts/verify_calib_download.py <data_dir> \
  --campaign c1=2026-12-12T19:00:00Z/2026-12-12T21:00:00Z \
  --campaign c2=2026-12-13T00:20:00Z/2026-12-13T02:20:00Z \
  --campaign c3=2026-12-13T03:30:00Z/2026-12-13T04:40:00Z
```

## 1. Preprocess (private work dir, outside git)

```
mkdir -m 700 <work>
python3 -I tools/prep.py       <data_dir> <work>/btc5m.pkl    # BTC5m books (top 10) + trades + venue settle outcomes
python3 -I tools/prep_model.py <data_dir> <work>/model.pkl    # calib model rows (index-based p) for study 3
```

The paths in these commands, and in sections 2 and 3, are relative to `analysis/recorder/c123/`.

## 2. Studies

| report | command |
|---|---|
| REPORT.md (study 1: seed / clip / completion / queue grid) | `python3 -I tools/run.py <work>/btc5m.pkl <work>/grid.json` |
| REPORT.md section 5 (latency × fee robustness) | `python3 -I tools/robust.py <work>/btc5m.pkl <work>/robust.json` |
| REPORT2.md (opening quality, defensive completion, Arms A/B) | `python3 -I tools/run2.py <work>/btc5m.pkl <work>/grid2.json`, then `python3 -I tools/ana2.py <work>/btc5m.pkl <work>/ana2.json` |
| REPORT3.md (p calibration, audit-calibrated C4, B × R-A/R-B/R-C, 72/48 split) | `python3 -I tools/ev_calib.py <work>/btc5m.pkl <work>/model.pkl <work>/evcal.json`, then `run3.py <work>/btc5m.pkl <work>/s3.json`, then `run3b.py <work>/btc5m.pkl <work>/s3b.json` (honest-haircut B) |
| REPORT4_FINAL.md (TUNE 60 / SELECT 30 / FINAL 30 protocol) | `python3 -I tools/run4.py <work>/btc5m.pkl <work>/s4.json` |
| REPORT5_SEED_SIZE.md | `python3 -I tools/seed_size.py <work>/btc5m.pkl <work>/s5.json` |

**Selection discipline.** `run4.py` simulates only windows 0–89 during tuning and selection, and runs the chosen configuration on FINAL (90–119) once. The C1–C3 FINAL holdout has already been viewed twice and **must not be used for further selection**. Use a new export as the holdout for any future tuning.

## Modules

- **`sim.py`:** study-1 loader and simulator.
  - `load()` keeps only windows fully inside the export.
  - Outcome: venue `settle` (settlement_price >= price_to_beat ⇒ UP), with a last-trade fallback.
- **`sim2.py`:** generic engine (`Engine`) and the study-2 controllers.
  - Fill rules: the order rests `LAT_S` after the decision; queue ahead = displayed size × qm; at-price prints with the aggressor on our side consume the queue first; strictly-through prints fill the whole remainder; no fills from quotes or cancels.
  - Limits: `risk()` takes the worst case over all subsets of outstanding orders.
- **`sim3.py`:** study-3 controllers `C4` (audit-calibrated: T(t) 0.90 → 0.98, add cap S(1−c0)/(2·p_max)), `BASE2`, `A` and `B` (risk-reducing vs speculative buys; retention RA / RB / RC).
- **`run*.py` / `ana2.py` / `ev_calib.py` / `robust.py`:** grids, diagnostics and report tables. All of them take the paths as arguments.

## Window and export assumptions

- **Windows:** BTC5m slugs `cpc-btc-updown-5m-YYYY-MM-DD-HHMMz`.
- **Export bounds:** `sim.load()` filters on the C1–C3 export bounds (1797102000–1797138000 = 2026-12-12T19:00Z–2026-12-13T05:00Z), and the campaign windows in `run.py` are hard-coded epochs.
- **Other exports:** for a different export, edit those two constants, and the split sizes in `run3.py` / `run4.py` / `seed_size.py`.
