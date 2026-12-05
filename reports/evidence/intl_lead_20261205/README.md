# Evidence: intl-lead short-duration round trips on PMUS (2026-12-05)

Report: `reports/intl_pmus_lead_short_duration_20261205.md`. Everything here is **HYPOTHETICAL tape
replay** against recorded public quotes (settled at the venue's public `settlementPx` where a
position is held). None of it is realized P&L. No orders, deploys, Railway changes or credentials.

| File | What |
|---|---|
| `PREREGISTRATION.md` | Fixed before any round-trip / maker-fill / filter outcome was computed (commit `a1ab27bc5`) |
| `result.json` | Pre-registered run: full grid (H1/H2 per configuration), the H1-selected configuration per mode, its H1/H2/all summaries with CIs, tag/family cells, variants (fee 0.095/0.11, L5, Q1, Q10, FRONT, FB-S, other maker-exit price), controls C3/C2, verdict checks, $/day, and the maker acquisition filter |
| `result_extra.json` | DESCRIPTIVE, not pre-registered: the existing `PMUS_EDGE_TAKER` executor under env-only changes; the executor's own in-play fair gate (`PMUS_LIVE_FAIR` band ≤ 5c, Kalshi confirmation on the tri tapes); the TT size ladder Q 1–100 |
| `rec_emulation_45s_nov28.json` | Pipeline test of `run_rec.sh`: the nov28 tape subsampled to one sample per market per 45 s and written in the `rec_fetch.py --unpack` layout. Shows what the recorder cadence can and cannot resolve; not a new dataset |

## Inputs

The five paired tapes of RN1 G1 (see `reports/evidence/rn1_g1_taker_20261205/README.md` for git paths):
nov21 and nov28 on this branch; nov29us from `origin/data/l5-sports-evidence`; nov29tn and dec02 from
`origin/dev/l5-rc1`. Settlements: `reports/evidence/rn1_g1_taker_20261205/settlements.json`.

```
IN=<scratch>/in            # copies of the three files from other branches, named as in g1_data.py
git show origin/data/l5-sports-evidence:data/sports_evidence/recordings/cross_venue_20261129_1305-1605.jsonl.gz > $IN/cross_venue_20261129_1305-1605.jsonl.gz
for h in 14 15; do git show origin/dev/l5-rc1:analysis/l5/sports/rc1_completion_20261203/tapes/rec_tennis/frames/tri_20261129T$h.jsonl.gz > $IN/tri_20261129T$h.jsonl.gz; done
git show origin/dev/l5-rc1:analysis/l5/sports/rc1_completion_20261203/tapes/eecap/out/ee_20261202T18_2260.jsonl.gz > $IN/ee_ee_20261202T18_2260.jsonl.gz
```

## Re-run

```
export G1_IN=$IN IL_CACHE=<scratch dir> IL_PROCS=4
# pre-registered study (~4 min on 4 cores)
python3 scripts/intl_lead/il_eval.py tapes reports/evidence/rn1_g1_taker_20261205/settlements.json \
    reports/evidence/intl_lead_20261205/result.json
# descriptive follow-ups (~30 s)
python3 scripts/intl_lead/il_extra.py reports/evidence/rn1_g1_taker_20261205/settlements.json \
    reports/evidence/intl_lead_20261205/result_extra.json
```
Seeds fixed (bootstrap 7, C2 13). The pre-registered run was executed twice and was byte-identical
apart from runtime.

## Recorder data (PENDING owner access) — one command

```
L5_REC_TOKEN=... python3 deploy/l5_recorder/rec_fetch.py https://<service> <data_dir> --legacy <legacy_dir>
#   or, from an existing download:  python3 deploy/l5_recorder/rec_fetch.py --unpack <data_dir> <legacy_dir>
scripts/intl_lead/run_rec.sh <legacy_dir> [out_dir]
```
`run_rec.sh` reads `rec/cross_venue_*.jsonl`, `rec_soccer/cross_venue_*.jsonl` and
`rec_mkts/mkts_*.jsonl` (plain or `.gz`), fetches missing settlements keylessly
(`il_settle_fetch.py`, generic user agent, 0.4 s apart), and re-runs the **frozen** H1-selected
configurations from `result.json` with LAT_MAX 120 s. Slugs: sports `aec-<slug>`, soccer
`atc-<slug>`, mkts the US slug as written.

**What the ~45 s cadence can resolve:** 300 s exits, settlement holds and the maker filter at coarse
resolution. **What it cannot:** any taker entry or 30 s / 60 s / dynamic exit — the next sample is
~45 s after a decision, by which time the lead has converged. The emulation on nov28 shows it: IOC
entries miss ~90% of the time (362 of ~400 attempts in TT) and the surviving fills are not
positive. A confirmatory test of the winning mode needs a ≤ 3 s paired capture (see the report).

## Scripts (`scripts/intl_lead/`)

| File | Role |
|---|---|
| `il_data.py` | Loaders: the five tapes (keeps venue state and cumulative `sharesTraded`; reuses `scripts/rn1_g1/g1_data.py`) and the recorder layout |
| `il_sim.py` | Market preparation (guards, ticks, halves), side-view books, depth walk, fees (`src/pmus_fees.taker_fee_order`), maker fill model (BACK/FRONT), the round-trip simulator for all modes and the ENGINE rule |
| `il_filter.py` | Maker acquisition filter placements (F1/F2/F1+F2/F3) |
| `il_eval.py` | Driver: grid, H1 selection, H2 test, variants, controls, verdict, $/day, filter summary; `rec` mode for the recorder data |
| `il_extra.py` | Descriptive executor-config and size-ladder rows |
| `il_settle_fetch.py`, `run_rec.sh` | Recorder settlements and the one-command re-run |
