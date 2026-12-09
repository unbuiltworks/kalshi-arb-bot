"""Read-only PMUS cross-market arbitrage scanner (public, keyless GETs only).

    python3 scan.py OUT_DIR HOURS [RPS]

Every sweep: list active events (hourly), then for every basketball /
football / hockey game starting within [-6 h, +60 h] read the event detail
(one GET; it carries each market's best bid/ask), build the exact
score-predicate legs (xarb.event_legs) and solve the touch LP. When the
touch LP is positive, read the books of the legs it uses (one GET each)
and solve the depth LP on displayed quantity. A positive depth result is
re-read every RECHECK_S up to RECHECKS times to measure its life.

Rows go to OUT_DIR/sweeps.jsonl (one per event per sweep) and
OUT_DIR/opps.jsonl (each positive book-verified opportunity). Labels:
public displayed books, taker execution modelled, NOTHING submitted.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xarb  # noqa: E402

GW = "https://gateway.polymarket.us"
RECHECK_S, RECHECKS = 20.0, 6
SPORTS = ("basketball", "football", "hockey")


class Http:
    def __init__(self, rps: float):
        self.gap, self.last, self.n = 1.0 / rps, 0.0, 0

    def get(self, path: str):
        for i in range(3):
            w = self.last + self.gap - time.time()
            if w > 0:
                time.sleep(w)
            self.last = time.time()
            self.n += 1
            try:
                req = urllib.request.Request(
                    GW + path, headers={"User-Agent": "research-client"})
                with urllib.request.urlopen(req, timeout=20) as r:
                    return json.load(r)
            except Exception as e:  # noqa: BLE001
                err = e
                time.sleep(2 + 3 * i)
        raise err


def list_games(http: Http):
    evs, off = [], 0
    while off <= 20000:
        d = http.get("/v1/events?limit=100&offset=%d&active=true&closed=false"
                     % off)
        rows = d.get("events") if isinstance(d, dict) else d
        if not rows:
            break
        evs += rows
        off += 100
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for x in evs:
        ms = x.get("markets") or []
        if not any(str(m.get("slug", "")).startswith("aec-") and
                   str(m.get("sportsMarketType", "")).split("_")[0] in SPORTS
                   for m in ms):
            continue
        try:
            st = dt.datetime.fromisoformat(x["startTime"].replace("Z",
                                                                  "+00:00"))
        except Exception:  # noqa: BLE001
            continue
        if -6 * 3600 < (st - now).total_seconds() < 60 * 3600:
            out.append((x["slug"], x.get("seriesSlug"), x["startTime"]))
    return out


def book(http: Http, slug: str):
    b = http.get("/v1/markets/%s/book" % slug).get("marketData") or {}
    f = lambda k: [(float(x["px"]["value"]), float(x["qty"]))  # noqa: E731
                   for x in b.get(k) or []]
    return {"bids": f("bids"), "offers": f("offers"),
            "state": b.get("state")}


def _book_raw(slug: str):
    req = urllib.request.Request(GW + "/v1/markets/%s/book" % slug,
                                 headers={"User-Agent": "research-client"})
    with urllib.request.urlopen(req, timeout=20) as r:
        b = json.load(r).get("marketData") or {}
    f = lambda k: [(float(x["px"]["value"]), float(x["qty"]))  # noqa: E731
                   for x in b.get(k) or []]
    return {"bids": f("bids"), "offers": f("offers"),
            "state": b.get("state"), "rx": time.time(),
            "tx": b.get("transactTime")}


def depth_check(http, legs, ties, slugs):
    """SYNCHRONISED read: every leg's book is requested at once (one
    burst of <= len(slugs) GETs, then the rate gap), and the spread of
    receive times is returned as `skew_s` -- the books are a joint
    snapshot only to within that skew."""
    from concurrent.futures import ThreadPoolExecutor
    w = http.last + http.gap * len(slugs) - time.time()
    if w > 0:
        time.sleep(w)
    with ThreadPoolExecutor(max_workers=len(slugs)) as ex:
        res = list(ex.map(_book_raw, slugs))
    http.last, http.n = time.time(), http.n + len(slugs)
    books = dict(zip(slugs, res))
    rx = [b["rx"] for b in res]
    sub = [lg for lg in legs if lg.slug in slugs]
    r = xarb.depth_arb(sub, books, ties)
    if r is not None:
        r.skew_s = max(rx) - min(rx)
        r.open_all = all(b["state"] == "MARKET_STATE_OPEN" for b in res)
    return r, sub


def main(out: str, hours: float, rps: float = 1.2) -> None:
    od = Path(out)
    od.mkdir(parents=True, exist_ok=True)
    http = Http(rps)
    end = time.time() + hours * 3600
    games, listed = [], 0.0
    sweep = 0
    while time.time() < end:
        if time.time() - listed > 3600:
            games, listed = list_games(http), time.time()
        sweep += 1
        for slug, series, start in games:
            if time.time() >= end:
                break
            t0 = time.time()
            try:
                d = http.get("/v1/events/slug/%s" % slug)
                ev = d.get("event", d)
                legs, ref, ties = xarb.event_legs(ev)
            except Exception as e:  # noqa: BLE001
                row = {"t": t0, "sweep": sweep, "event": slug, "err": str(e)}
                with open(od / "sweeps.jsonl", "a") as f:
                    f.write(json.dumps(row) + "\n")
                continue
            kinds = {}
            for lg in legs:
                kinds[lg.kind] = kinds.get(lg.kind, 0) + 1
            quoted = [lg for lg in legs if lg.bid or lg.ask]
            row = {"t": t0, "sweep": sweep, "event": slug, "series": series,
                   "start": start, "live": ev.get("live"),
                   "ended": ev.get("ended"), "n_markets": len(
                       ev.get("markets") or []), "n_legs": len(legs),
                   "n_quoted": len(quoted), "kinds": kinds,
                   "refused": ref, "ties": ties,
                   "crossed": xarb.crossed_books(quoted)}
            if len(quoted) >= 2:
                try:
                    r = xarb.touch_arb(quoted, ties)
                except Exception as e:  # noqa: BLE001
                    r, row["lp_err"] = None, str(e)
                if r is not None:
                    row.update(touch=round(r.value, 6), n_states=r.n_states,
                               touch_legs=len(r.positions))
                    if r.value > 1e-6:
                        slugs = sorted({p[0] for p in r.positions})
                        try:
                            dr, sub = depth_check(http, quoted, ties, slugs)
                        except Exception as e:  # noqa: BLE001
                            dr, row["book_err"] = None, str(e)
                        opp = {"t": t0, "event": slug, "series": series,
                               "live": ev.get("live"), "touch": r.value,
                               "touch_positions": r.positions}
                        if dr is not None:
                            opp.update(skew_s=getattr(dr, "skew_s", None),
                                       all_open=getattr(dr, "open_all",
                                                        None),
                                       depth_profit=dr.value,
                                       depth_cost=dr.cost,
                                       depth_positions=dr.positions)
                            row["depth_profit"] = dr.value
                            if dr.value > 1e-4:
                                opp["leg_risk"] = xarb.leg_risk(
                                    sub, dr.positions, ties)
                                life = []
                                for _ in range(RECHECKS):
                                    time.sleep(RECHECK_S)
                                    try:
                                        d2, _s = depth_check(http, quoted,
                                                             ties, slugs)
                                        life.append([round(time.time() - t0,
                                                           1), d2.value,
                                                     round(d2.skew_s, 3)])
                                        if d2.value <= 1e-4:
                                            break
                                    except Exception:  # noqa: BLE001
                                        break
                                opp["life"] = life
                        with open(od / "opps.jsonl", "a") as f:
                            f.write(json.dumps(opp) + "\n")
            with open(od / "sweeps.jsonl", "a") as f:
                f.write(json.dumps(row) + "\n")
        print("sweep %d done %s games=%d gets=%d" % (
            sweep, time.strftime("%H:%M:%SZ", time.gmtime()), len(games),
            http.n), flush=True)


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]),
         float(sys.argv[3]) if len(sys.argv) > 3 else 1.2)
