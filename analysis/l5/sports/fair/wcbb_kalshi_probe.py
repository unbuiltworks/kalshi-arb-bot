"""PUBLIC READ-ONLY probe: PMUS_KALSHI_WCBB mapping coverage on a WCBB
slate snapshot (events.jsonl from the public PMUS gateway) against the open
KXNCAAWBGAME listing, through the engine's own resolver
(live_fair.kalshi_resolve: unique match + full-game-winner rule).
    python3 -I wcbb_kalshi_probe.py <events.jsonl> [hours_ahead]
No auth, no orders."""
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "..", "..", ".."))
os.environ["PMUS_KALSHI_WCBB"] = "1"
from src import pmus_sports_kalshi as K  # noqa: E402
from src import pmus_sports_live_fair as LF  # noqa: E402


def main():
    hours = float(sys.argv[2]) if len(sys.argv) > 2 else 48
    rows, cur = [], ""
    for _ in range(10):
        d = K.kalshi_get("/markets?series_ticker=KXNCAAWBGAME&status=open"
                         "&limit=1000" + (f"&cursor={cur}" if cur else ""))
        rows += d.get("markets") or []
        cur = d.get("cursor") or ""
        if not cur:
            break
    now = time.time()
    c, why, spreads, ex = Counter(), Counter(), [], []
    for line in open(sys.argv[1]):
        e = json.loads(line)
        for m in e.get("markets") or []:
            s = m.get("slug", "")
            if not s.startswith("aec-wcbb-") or m.get("closed") or \
                    m.get("sportsMarketTypeV2") != \
                    "SPORTS_MARKET_TYPE_MONEYLINE":
                continue
            try:
                t0 = datetime.fromisoformat(m["gameStartTime"].replace(
                    "Z", "+00:00")).timestamp()
            except Exception:  # noqa: BLE001
                continue
            if not now - 3 * 3600 <= t0 <= now + hours * 3600:
                continue
            c["n"] += 1
            r = LF.kalshi_resolve(s, m, rows)
            if "ticker" not in r:
                why[r["why"]] += 1
                if len(ex) < 8:
                    ex.append(s)
                continue
            c["mapped"] += 1
            km = next(x for x in rows if x["ticker"] == r["ticker"])
            b = float(km.get("yes_bid_dollars") or 0)
            a = float(km.get("yes_ask_dollars") or 0)
            if 0 < b < a < 1:
                c["two_sided"] += 1
                spreads.append(round(a - b, 4))
                if a - b <= 0.06:
                    c["spread_le_0.06"] += 1
    spreads.sort()
    print(json.dumps(dict(kalshi_open=len(rows), window_h=hours, **c,
                          unmapped=dict(why), unmapped_examples=ex,
                          spread_median=spreads[len(spreads) // 2]
                          if spreads else None), indent=1))


main()
