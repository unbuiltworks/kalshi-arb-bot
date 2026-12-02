#!/bin/bash
# Supervisor for the read-only capture: restart if it dies, until the stop epoch.
# usage: run_capture.sh <out_dir> <until_epoch>
HERE=$(cd "$(dirname "$0")" && pwd)
while [ "$(date +%s)" -lt "$2" ]; do
  pgrep -f "external_edge_20261202/capture.py $1" >/dev/null || \
    setsid nohup python3 "$HERE/capture.py" "$1" "$2" >> "$1/stdout.log" 2>&1 < /dev/null &
  sleep 60
done
