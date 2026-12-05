#!/usr/bin/env bash
# One-command re-run on the l5-recorder volume once it is retrieved (read-only):
#   L5_REC_TOKEN=... python3 deploy/l5_recorder/rec_fetch.py https://<service> <data_dir> --legacy <legacy_dir>
#   (or: python3 deploy/l5_recorder/rec_fetch.py --unpack <data_dir> <legacy_dir>)
#   scripts/intl_lead/run_rec.sh <legacy_dir> [out_dir]
# Fetches missing settlements keylessly, then re-runs the FROZEN H1-selected configurations of
# reports/evidence/intl_lead_20261205/result.json at the recorder cadence (LAT_MAX 120 s).
# HYPOTHETICAL tape replay; not realized P&L.
set -euo pipefail
LEG="$1"
OUT="${2:-$LEG/intl_lead_out}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
mkdir -p "$OUT"
python3 "$ROOT/scripts/intl_lead/il_settle_fetch.py" "$LEG" "$OUT/settlements_rec.json" \
    "$ROOT/reports/evidence/rn1_g1_taker_20261205/settlements.json"
python3 "$ROOT/scripts/intl_lead/il_eval.py" rec "$LEG" "$OUT/settlements_rec.json" \
    "$OUT/result_rec.json" --frozen "$ROOT/reports/evidence/intl_lead_20261205/result.json"
echo "wrote $OUT/result_rec.json"
