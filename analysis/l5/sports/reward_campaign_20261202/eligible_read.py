"""READ-ONLY public read (<= 1 request/s): every sports market on the
discovery slate for the next ~48 h (the same /v1/events reads the engine's
live and pregame discovery make) and its liquidity programme
(/v1/incentives?symbols=..., the engine's reward_discovery read). No key,
no order. Writes eligible_markets.json.gz next to this file.

    python3 analysis/l5/sports/reward_campaign_20261202/eligible_read.py
"""
import gzip
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

GW = "https://gateway.polymarket.us"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "eligible_markets.json.gz")
PREFIXES = ("aec-", "asc-", "tsc-", "atc-", "astatc-")
_last = [0.0]
NREQ = [0]


def get(path):
    wait = 1.05 - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.time()
    NREQ[0] += 1
    req = urllib.request.Request(GW + path, headers={
        "User-Agent": "public-read", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
        return json.loads(r.read())


def events(base, cap=8):
    out = []
    for page in range(cap):
        d = get("%s&limit=500&offset=%d" % (base, page * 500))
        evs = d.get("events") if isinstance(d, dict) else d
        evs = evs if isinstance(evs, list) else []
        out += evs
        if len(evs) < 500:
            break
    return out


def main():
    now = datetime.now(timezone.utc)
    lo = (now - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
    hi = (now + timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    live = events("/v1/events?live=true&active=true&closed=false")
    pre = events("/v1/events?active=true&closed=false&categories=sports"
                 "&startDateMin=%s&startDateMax=%s" % (lo, hi))
    mk = {}
    for live_flag, evs in ((True, live), (False, pre)):
        for ev in evs:
            if not isinstance(ev, dict):
                continue
            for m in ev.get("markets") or []:
                s = str(m.get("slug") or "")
                if not s.startswith(PREFIXES) or s in mk:
                    continue
                mk[s] = {"live_now": live_flag,
                         "type": m.get("sportsMarketType"),
                         "event_start": ev.get("startDate") or
                         m.get("gameStartTime"),
                         "end": m.get("endDate"),
                         "state_type": (ev.get("eventState") or {}).get(
                             "type") if isinstance(ev.get("eventState"),
                                                   dict) else None}
    slugs = sorted(mk)
    progs = {}
    for i in range(0, len(slugs), 20):
        chunk = slugs[i:i + 20]
        try:
            d = get("/v1/incentives?" + "&".join(
                "symbols=" + urllib.parse.quote(s, safe="") for s in chunk))
        except Exception as exc:                          # noqa: BLE001
            print("incentives error", type(exc).__name__, file=sys.stderr)
            continue
        for p in (d or {}).get("programs") or []:
            if isinstance(p, dict) and p.get("marketSlug"):
                progs[p["marketSlug"]] = p
    rows = []
    for s in slugs:
        p = progs.get(s)
        if not p:
            continue
        per = []
        for tp in p.get("timePeriods") or []:
            if tp.get("programType") not in (None, "liquidityProgram"):
                continue
            per.append({k: tp.get(k) for k in (
                "programId", "period", "rewardPool", "targetSize",
                "discountFactor", "maxSpread", "start", "end", "status")})
        if per:
            rows.append(dict(slug=s, league=s.split("-")[1], **mk[s],
                             eventStartTime=p.get("eventStartTime"),
                             periods=per))
    json.dump({"read_at": now.isoformat(), "requests": NREQ[0],
               "markets_on_slate": len(slugs),
               "with_liquidity_programme": len(rows), "rows": rows},
              gzip.open(OUT, "wt"), indent=1)
    print(json.dumps({"requests": NREQ[0], "slate": len(slugs),
                      "programmes": len(rows)}))


if __name__ == "__main__":
    main()
