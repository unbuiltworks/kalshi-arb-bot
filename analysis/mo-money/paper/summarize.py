"""Summarize touch_share.jsonl: per-lane achievable share of favorite-side touch flow."""
import json, sys, statistics as st
rows=[json.loads(l) for l in open(sys.argv[1] if len(sys.argv)>1 else "touch_share.jsonl")]
rows=[r for r in rows if r["fav_touch_flow"]>0 and "share_at" in next(iter(r["lanes"].values()))]
if not rows: sys.exit("no rows")
print(f"windows: {len(rows)}  fav touch flow/window median {st.median(r['fav_touch_flow'] for r in rows):.0f}  touch moves/window median {st.median(r['touch_moves'] for r in rows):.0f}  feed lat p50 median {st.median(r['feed_lat_ms_p50'] for r in rows if r['feed_lat_ms_p50'] is not None):.0f} ms")
print(f"{'lane':>7} {'filled/win':>10} {'share pooled':>12} {'share median':>12} {'share p25':>9} {'share p75':>9} {'posted frac':>11} {'places':>7} {'rejects':>7}")
for lane in rows[0]["lanes"]:
    L=[r["lanes"][lane] for r in rows]; fl=sum(r["fav_touch_flow"] for r in rows)
    fa=sum(x["filled_at"] for x in L); sh=sorted(x['share_at'] for x in L); q=lambda p: sh[int(p*(len(sh)-1))]*100
    print(f"{lane+'ms':>7} {fa/len(L):>10.0f} {fa/fl*100:>11.2f}% {q(0.5):>11.2f}% {q(0.25):>8.2f}% {q(0.75):>8.2f}% {st.mean(x['posted_frac'] for x in L):>11.2f} {st.mean(x['placements'] for x in L):>7.0f} {st.mean(x['rejects'] for x in L):>7.0f}")
