"""READ-ONLY live validation of PMUS esports / doubles mapping (2 Dec 2026).

Public GETs only (PMUS gateway, gamma, CLOB /book, Kalshi /markets), at
most one request per second. No credentials, no orders.

  python3 validate_mapping.py <open_markets.json> <out_dir> <league,...>

open_markets.json: {slug: {"event": {...}, "market": {...}}} from the PMUS
gateway /v1/events?active=true&closed=false&categories=sports pages.
Writes <out_dir>/mapping_<league>.json (one row per PMUS market) and
<out_dir>/gamma_cache.json (every gamma response, for the test fixture).
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.error
import urllib.request

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__),
                                                "../../../..")))
os.environ.setdefault("PMUS_ESPORTS_FAIR_MAP", "1")
os.environ.setdefault("PMUS_INTL_PARTICIPANT_MATCH", "1")
os.environ.setdefault("PMUS_KALSHI_DOUBLES", "1")
from src import pmus_sports_xv as XV  # noqa: E402
from src import pmus_sports_kalshi as KS  # noqa: E402
from src import pmus_sports_live_fair as LF  # noqa: E402

_last = [0.0]
UA = {"User-Agent": "research-client", "Accept": "application/json",
      "Accept-Encoding": "identity"}


def get(url, tries=4):
    for i in range(tries):
        w = 1.05 - (time.time() - _last[0])
        if w > 0:
            time.sleep(w)
        _last[0] = time.time()
        req = urllib.request.Request(url, headers=UA)
        try:
            with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
                return json.loads(r.read())
        except urllib.error.HTTPError as exc:
            if exc.code != 429 or i == tries - 1:
                raise
            time.sleep(10 * (i + 1))           # back off, never hammer


def main():
    src, out, leagues = sys.argv[1], sys.argv[2], sys.argv[3].split(",")
    os.makedirs(out, exist_ok=True)
    cache_p = os.path.join(out, "gamma_cache.json")
    cache = json.load(open(cache_p)) if os.path.exists(cache_p) else {}

    def gamma(path):
        if path not in cache:
            try:
                cache[path] = get(XV.GAMMA + path)
            except Exception as exc:                      # noqa: BLE001
                cache[path] = {"_error": type(exc).__name__}
        return cache[path]
    d = json.load(open(src))
    rows = []
    kl_p = os.path.join(out, "kalshi_listing_%s.json" % "_".join(leagues))
    kl = json.load(open(kl_p)) if os.path.exists(kl_p) and \
        os.getenv("REUSE_KALSHI") == "1" else {}
    for slug, v in sorted(d.items()):
        p = slug.split("-")
        if not slug.startswith("aec-") or p[1] not in leagues:
            continue
        m = v["market"]
        if m.get("closed"):
            continue
        r = {"slug": slug, "type": m.get("sportsMarketType"),
             "start": m.get("gameStartTime"), "outcomes": m.get("outcomes"),
             "period": v["event"].get("period"),
             "score": (v["event"].get("eventState") or {}).get("score")}
        XV.ESPORTS_META.pop(slug, None)
        tok = XV.resolve_market(gamma, slug, m)
        r["intl_token"] = tok
        r["intl_meta"] = XV.ESPORTS_META.get(slug)
        ser = KS.series_of(p[1])
        if ser:
            if ser not in kl:
                rows_k, cur = [], ""
                for _ in range(10):
                    q = KS.KALSHI + "/markets?series_ticker=%s&status=open" \
                        "&limit=1000" % ser + ("&cursor=" + cur if cur else "")
                    dk = get(q)
                    rows_k += dk.get("markets") or []
                    cur = dk.get("cursor") or ""
                    if not cur:
                        break
                kl[ser] = rows_k
            kr = LF.kalshi_resolve(slug, m, kl[ser])
            r["kalshi"] = kr
            km = next((x for x in kl[ser]
                       if x.get("ticker") == kr.get("ticker")), None)
            if km:
                r["kalshi_quote"] = {k: km.get(k) for k in (
                    "yes_bid_dollars", "yes_ask_dollars", "yes_sub_title",
                    "event_ticker", "rules_primary")}
        rows.append(r)
        json.dump(cache, open(cache_p, "w"))
    json.dump({"kalshi_listing": {k: len(v) for k, v in kl.items()},
               "rows": rows},
              open(os.path.join(out, "mapping_%s.json" % "_".join(leagues)),
                   "w"), indent=1)
    json.dump(kl, open(os.path.join(out, "kalshi_listing_%s.json" %
                                    "_".join(leagues)), "w"))
    print(len(rows), sum(1 for r in rows if r["intl_token"]),
          sum(1 for r in rows if (r.get("kalshi") or {}).get("ticker")))


if __name__ == "__main__":
    main()
