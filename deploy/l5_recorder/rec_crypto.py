"""Recorder 4: crypto up/down books, programme rows and the public reference
index (read-only, keyless). Port of analysis/l5/crypto_hourly/reward_aware/
poll.py + qpoll.py + index.py into one process with three loops; the row
formats are unchanged, so the an_*.py analyses read the output as before:

  books_*    every 30 s   8 books (hourly + daily, 4 assets)
  incent_*   every 60 s   /v1/incentives?symbols=... batch and single rows
  mkt_*      every 60 s   market status / price-to-beat / settlement
  qinc_*     every 60 s   /v1/incentives?query=updown-1h|1d listing
  index_1s_* every 20 s   /v1/asset-prices/history 1 s candles

BOOK STATE / PROGRAMME ROWS ONLY - never a fill, never P&L."""
import concurrent.futures as cf
import datetime as dt
import os
import sys
import threading
import time
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rec_common as C  # noqa: E402

G = "https://gateway.polymarket.us"
P = {"btc": "cpc-btc", "eth": "cpceth-eth", "sol": "cpcsol-sol",
     "xrp": "cpcxrp-xrp"}


def get(path, timeout=20):
    return C.get_json(G + path, timeout=timeout)


def slugs(now):
    h = now.replace(minute=0, second=0, microsecond=0)
    d = now.replace(hour=22, minute=0, second=0, microsecond=0)
    if now < d:
        d -= dt.timedelta(days=1)
    H, Dd = dt.timedelta(hours=1), dt.timedelta(days=1)
    out = {}
    for a, p in P.items():
        out[a] = {
            "h_prev": f"{p}-updown-1h-{(h - H):%Y-%m-%d-%H%M}z",
            "h_cur": f"{p}-updown-1h-{h:%Y-%m-%d-%H%M}z",
            "h_next": f"{p}-updown-1h-{(h + H):%Y-%m-%d-%H%M}z",
            "d_prev": f"{p}-updown-1d-{(d - Dd):%Y-%m-%d}-2200z",
            "d_cur": f"{p}-updown-1d-{d:%Y-%m-%d}-2200z",
            "d_next": f"{p}-updown-1d-{(d + Dd):%Y-%m-%d}-2200z"}
    return out


def book(slug):
    t0 = time.time()
    try:
        md = get(f"/v1/markets/{slug}/book")["marketData"]
        lv = lambda xs: [[float(x["px"]["value"]), float(x["qty"])]  # noqa: E731
                         for x in (xs or [])]
        return {"t": t0, "t1": time.time(), "slug": slug,
                "bids": lv(md.get("bids")), "offers": lv(md.get("offers")),
                "state": md.get("state"), "tt": md.get("transactTime"),
                "stats": md.get("stats"),
                "extra": {k: v for k, v in md.items() if k not in (
                    "bids", "offers", "marketSlug", "state", "transactTime",
                    "stats")}}
    except Exception as e:  # noqa: BLE001
        return {"t": t0, "slug": slug, "err": str(e)[:200]}


def inc(kind, ss):
    t0 = time.time()
    try:
        d = get("/v1/incentives?" + "&".join(
            "symbols=" + urllib.parse.quote(s) for s in ss))
        return {"t": t0, "t1": time.time(), "kind": kind, "q": ss,
                "programs": d.get("programs"),
                "tok": bool(d.get("nextPageToken"))}
    except Exception as e:  # noqa: BLE001
        return {"t": t0, "kind": kind, "q": ss, "err": str(e)[:200]}


def mkt(slug):
    t0 = time.time()
    try:
        m = get(f"/v1/market/slug/{slug}")["market"]
        a = m.get("assetPriceTerms") or {}
        return {"t": t0, "slug": slug, "status": m.get("status"),
                "ep3": m.get("ep3Status"), "active": m.get("active"),
                "closed": m.get("closed"), "op": m.get("outcomePrices"),
                "ptb": (a.get("priceToBeat") or {}).get("value"),
                "settle": (a.get("settlementPrice") or {}).get("value"),
                "ws": a.get("windowStart"), "we": a.get("windowEnd"),
                "upd": m.get("updatedAt"), "fee": m.get("feeCoefficient"),
                "minq": m.get("minimumTradeQty"), "apt_keys": sorted(a.keys())}
    except Exception as e:  # noqa: BLE001
        return {"t": t0, "slug": slug, "err": str(e)[:200]}


def qinc_row(q):
    try:
        d = get(f"/v1/incentives?query={q}&page_size=200")
        return {"t": time.time(), "q": q, "rows": [
            [p["marketSlug"], p["instrumentState"], p.get("eventStartTime"),
             p["timePeriods"]] for p in d.get("programs") or []]}
    except Exception as e:  # noqa: BLE001
        return {"t": time.time(), "q": q, "err": str(e)[:200]}


def index_rows(last):
    """-> (rows, new last)."""
    t0 = time.time()
    try:
        d = get("/v1/asset-prices/history?assets=crypto:btc&assets=crypto:eth"
                "&assets=crypto:sol&assets=crypto:xrp"
                f"&from={last}&to=0&bucket=ASSET_PRICE_BUCKET_1S")
        mx, rows = last, []
        for s in d.get("series") or []:
            c = [[x["timestamp"], x["close"], x.get("tickCount")]
                 for x in s.get("candles") or [] if x["timestamp"] >= last]
            if c:
                mx = max(mx, c[-1][0])
            rows.append({"t": t0, "a": s["asset"]["symbol"], "c": c})
        return rows, max(last, mx - 2)
    except Exception as e:  # noqa: BLE001
        return [{"t": t0, "err": str(e)[:200]}], last


def main():
    out = os.path.join(C.data_dir(), "crypto")
    W = {k: C.RotatingWriter(out, k)
         for k in ("books", "incent", "mkt", "qinc", "index_1s")}
    stop = C.Stop()
    ex = cf.ThreadPoolExecutor(4)
    beats = {k: time.time() for k in ("poll", "qpoll", "index")}
    threads = []

    def loop(name, period, body):
        def run():
            try:
                while not stop:
                    t0 = time.time()
                    body()
                    beats[name] = time.time()
                    stop.wait(period - (time.time() - t0))
            finally:
                stop.ev.set()            # one loop dying restarts them all
        th = threading.Thread(target=run, name=name, daemon=True)
        th.start()
        threads.append(th)

    n = [0]

    def poll():
        S = slugs(dt.datetime.now(dt.timezone.utc))
        for r in ex.map(book, [S[a][k] for a in P for k in ("h_cur", "d_cur")]):
            W["books"].write(r)
        W["books"].flush()
        if n[0] % 2 == 0:
            allq = [S[a][k] for a in P for k in (
                "h_prev", "h_cur", "h_next", "d_prev", "d_cur", "d_next")]
            jobs = [("batch_all", allq),
                    ("batch_hcur", [S[a]["h_cur"] for a in P]),
                    ("batch_dcur", [S[a]["d_cur"] for a in P])]
            jobs += [("single", [S[a][k]]) for a in P
                     for k in ("h_cur", "d_cur")]
            jobs += [("single_prev", [S[a]["h_prev"]]) for a in ("btc", "eth")]
            for r in ex.map(lambda j: inc(*j), jobs):
                W["incent"].write(r)
            W["incent"].flush()
            for r in ex.map(mkt, [S[a][k] for a in P for k in (
                    "h_prev", "h_cur", "d_cur", "d_prev")]):
                W["mkt"].write(r)
            W["mkt"].flush()
        n[0] += 1

    def qpoll():
        for q in ("updown-1h", "updown-1d"):
            W["qinc"].write(qinc_row(q))
        W["qinc"].flush()

    last = [int(time.time()) - 3500]

    def index():
        rows, last[0] = index_rows(last[0])
        for r in rows:
            W["index_1s"].write(r)
        W["index_1s"].flush()

    loop("poll", 30, poll)
    loop("qpoll", 60, qpoll)
    loop("index", 20, index)
    while not stop:
        if time.time() - min(beats.values()) < 180:
            C.heartbeat("crypto")
        stop.wait(10)
    for th in threads:
        th.join(3)
    for w in W.values():
        w.close()


if __name__ == "__main__":
    main()
