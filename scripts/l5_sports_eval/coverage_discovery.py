#!/usr/bin/env python3
"""Keyless public discovery of the sports slate per league (5 Dec 2026). Read-only. No credentials.

    python3 -I coverage_discovery.py OUT_JSON

GET /v2/leagues, paged. Then GET /v2/leagues/{slug}/events, paged, for every league.
Keeps events not closed whose start is within [now - 6 h, now + 30 h]. Writes each league's
sportId, each event's start/live/ended state, and its market slugs.
Requests are paced at 1.2 s, with backoff.
"""
import json, sys, time, urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://gateway.polymarket.us"


def get(path):
    for k in range(4):
        try:
            d = json.loads(urllib.request.urlopen(BASE + path, timeout=20).read())
            time.sleep(1.2)
            return d
        except Exception:  # noqa: BLE001
            time.sleep(4 * (k + 1))
    return None


leagues, off = {}, 0
while off < 1000:
    d = get("/v2/leagues?limit=50&offset=%d" % off)
    rows = d if isinstance(d, list) else (d or {}).get("leagues") or []
    new = [r for r in rows if r.get("slug") not in leagues]
    for r in rows:
        leagues[r["slug"]] = {"sportId": r.get("sportId"), "name": r.get("name")}
    if not rows or not new:
        break
    off += len(rows)
now = datetime.now(timezone.utc)
out = {"fetched_utc": now.isoformat(), "leagues": leagues, "events": {}}
for lg in sorted(leagues):
    evs, off = [], 0
    while off < 600:
        d = get("/v2/leagues/%s/events?limit=100&offset=%d" % (lg, off))
        rows = (d or {}).get("events") or []
        evs += rows
        if len(rows) < 100:
            break
        off += 100
    keep = []
    for e in evs:
        if e.get("closed"):
            continue
        try:
            st = datetime.fromisoformat(str(e.get("startTime") or e.get("startDate")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if not (now - timedelta(hours=6) <= st <= now + timedelta(hours=30)):
            continue
        keep.append({"slug": e.get("slug"), "start": st.isoformat(), "live": e.get("live"), "ended": e.get("ended"),
                     "markets": [m.get("slug") for m in e.get("markets") or [] if m.get("slug")]})
    out["events"][lg] = keep
    print(lg, len(evs), len(keep), flush=True)
json.dump(out, open(sys.argv[1], "w"))
