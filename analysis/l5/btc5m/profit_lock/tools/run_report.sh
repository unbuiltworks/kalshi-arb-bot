#!/usr/bin/env bash
# One-command post-campaign report (OFFLINE). Raw Railway get-logs exports stay
# in the scratch directory and are never committed; ids are hashed on read.
#   tools/run_report.sh <raw_dir> <out.md>
# <raw_dir>: lane get-logs JSON slices (STEP/CLOSE/SETTLE_RECON, T0-5m .. expiry+15m)
#            plus publisher L5_LIVE_SETTLED / L5_REWARD_CREDITED / L5_REBATE_CREDITED slices.
set -euo pipefail
raw=${1:?raw dir}; out=${2:?output md}
here=$(cd "$(dirname "$0")/.." && pwd)
python3 -I "$here/campaign_report.py" "$raw"/*.json > "$out"
python3 -I "$here/campaign_report.py" --json "$raw"/*.json > "${out%.md}.json"
if grep -Eq '"(client_order_id|venue_order_id)": "[^h]' "${out%.md}.json"; then
  echo "unsanitized id in output" >&2; exit 1; fi
echo "wrote $out and ${out%.md}.json"
