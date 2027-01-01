#!/bin/bash
# Dec 31 2026, starts 00:00Z (1798675200) .. 14:45Z (1798728300), 178 windows. Per-slug files; day bundle not yet built.
cd /tmp/claude-0/s/105684595738/scratchpad/pm
ok=0; miss=0; err=0
for s in $(seq 1798675200 300 1798728300); do
  slug=btc-updown-5m-$s
  for pair in "l2:l2" "onchain_fills:fills" "trades:trades"; do
    api=${pair%%:*}; dir=${pair##*:}
    f=pmd/20261231/$dir/$slug.parquet
    [ -s "$f" ] && { ok=$((ok+1)); continue; }
    code=$(curl -s -o "$f" -w "%{http_code}" "https://api.pmdata.dev/v1/polymarket/$api/2026/12/31/$slug.parquet")
    if [ "$code" = "200" ]; then ok=$((ok+1)); elif [ "$code" = "404" ]; then miss=$((miss+1)); rm -f "$f"; echo "404 $api $slug"; elif [ "$code" = "429" ]; then echo "429 quota at $api $slug"; rm -f "$f"; exit 2; else err=$((err+1)); rm -f "$f"; echo "$code $api $slug"; fi
  done
done
echo "DONE ok=$ok miss=$miss err=$err"
