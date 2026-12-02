"""READ-ONLY live fair sampler (2 Dec 2026).

The intl public market socket is refused by this research session's
network proxy (HTTP 403 on the WebSocket upgrade), so intl prices come from
public CLOB GET /book snapshots (the read production's snapshot refresher
also uses), at most one request per second. Kalshi: public batched
/markets?tickers= every 6 s (<= 50 tickers per request).

  python3 sample_fair.py <live_minutes> <out.jsonl> <mapping.json> [...]

Phase 1 (pre): one /book snapshot of every mapped market not yet started.
Phase 2 (live): round-robin /book on the markets whose start has passed,
for <live_minutes>. Each record: intl top + top sizes, the reading's age
(since our fetch, and since the top last CHANGED across our fetches),
Kalshi quote, and the module's own verdict (esports_combine / combine).
Nothing is ordered; no credential is used.
"""
import json
import os
import sys
import threading
import time
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__),
                                                "../../../..")))
from src import pmus_sports_kalshi as KS  # noqa: E402
from src import pmus_sports_live_fair as LF  # noqa: E402

ESPORTS = ("cs2", "dota2", "valorant")
_last = [0.0]


def book(tok):
    w = 1.05 - (time.time() - _last[0])
    if w > 0:
        time.sleep(w)
    _last[0] = time.time()
    req = urllib.request.Request(
        "https://clob.polymarket.com/book?token_id=" + tok,
        headers={"User-Agent": "research-client",
                 "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
        return json.loads(r.read())


def ts(x):
    try:
        return datetime.fromisoformat(str(x).replace("Z", "+00:00")
                                      ).timestamp()
    except ValueError:
        return None


def main():
    minutes, out = float(sys.argv[1]), sys.argv[2]
    rows = []
    for p in sys.argv[3:]:
        rows += json.load(open(p))["rows"]
    rows = [r for r in rows if r.get("intl_token")]
    ktk = {r["slug"]: (r.get("kalshi") or {}).get("ticker") for r in rows}
    kf = KS.KalshiFair(clock=time.time, poll_s=6.0)
    kf.set_want(t for t in ktk.values() if t)

    def kloop():
        while True:
            try:
                kf.poll_once()
            except Exception:                             # noqa: BLE001
                pass
            time.sleep(6.0)
    threading.Thread(target=kloop, daemon=True).start()
    time.sleep(8)
    f = open(out, "w")
    chg = {}

    def sample(r, phase):
        sl, tok = r["slug"], r["intl_token"]
        try:
            b = book(tok)
        except Exception as exc:                          # noqa: BLE001
            b = {"_err": type(exc).__name__}
        now = time.time()
        bids = {float(x["price"]): float(x["size"]) for x in b.get("bids")
                or [] if float(x["size"])}
        asks = {float(x["price"]): float(x["size"]) for x in b.get("asks")
                or [] if float(x["size"])}
        bb = max(bids) if bids else None
        ba = min(asks) if asks else None
        key = (bb, ba)
        if chg.get(tok, (None, None))[0] != key:
            chg[tok] = (key, now)
        ir = None if bb is None or ba is None else \
            {"bid": bb, "ask": ba, "age_s": 0.0}
        kq = kf.top.get(ktk[sl] or "")
        kr = None if not kq else {"bid": kq["bid"], "ask": kq["ask"],
                                  "age_s": max(0.0, now - kq["t"])}
        rd = {"intl": ir, "kalshi": kr}
        lg = sl.split("-")[1]
        got = LF.esports_combine(rd, (r.get("intl_meta") or {}).get("bo")) \
            if lg in ESPORTS else LF.combine(rd)
        f.write(json.dumps({
            "t": round(now, 1), "phase": phase, "slug": sl, "lg": lg,
            "err": b.get("_err"), "ibid": bb, "iask": ba,
            "ibq": bids.get(bb) if bb else None,
            "iaq": asks.get(ba) if ba else None,
            "ichg_age": round(now - chg[tok][1], 1),
            "kbid": kq and kq["bid"], "kask": kq and kq["ask"],
            "kage": None if not kq else round(now - kq["t"], 1),
            "kchg": None if not kq or ktk[sl] not in kf.chg else
            round(now - kf.chg[ktk[sl]], 1),
            "ok": bool(got.get("ok")), "why": got.get("why"),
            "source": got.get("source"), "disagree": got.get("disagree"),
            "dropped": got.get("dropped")}) + "\n")
        f.flush()
    now = time.time()
    for r in rows:
        st = ts(r.get("start"))
        if st and st > now:
            sample(r, "pre")
    end = time.time() + minutes * 60
    while time.time() < end:
        live = [r for r in rows if ts(r.get("start")) and
                ts(r.get("start")) <= time.time()]
        if not live:
            break
        for r in live:
            if time.time() >= end:
                break
            sample(r, "live")
    print(json.dumps({"kalshi": kf.stats}))


if __name__ == "__main__":
    main()
