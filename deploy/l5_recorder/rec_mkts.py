"""Recorder 3: spread / total / team-total / prop pairs (read-only, keyless).

Port of analysis/l5/sports/market_types/mkt_driver.py + mkt_sampler.py into
one process. Every slice (L5_REC_SLICE_S): games of slate_mkts.json starting
within [now-3.5h, now+1h] (in-play majors first, <= 14) -> US event detail +
international event -> STRICT resolution by src/pmus_market_types.py (pure
standard-library module, loaded from $MKT_SRC_ROOT/src) -> matched markets
nearest 50/50 per game under the same quotas, <= L5_REC_MKTS_MAX pairs.

Rows are exactly what analysis/l5/sports/market_types/replay.load_mkts
reads: a {"games": [pair, ...]} header and per pair per cycle the
international book of the US-LONG-equivalent token (ib/ia/ibq/iaq/ib3/ia3 at
ti) and the US book (ub/ua/... at tu) plus kind/period."""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rec_common as C  # noqa: E402
from rec_pairs import intl_side, us_side  # noqa: E402

PER = ("fg", "1h")
QUOTA = {"spread": 2, "total": 2, "team_total": 1, "prop": 2}
RANK = {"nfl": 0, "nba": 1, "nhl": 2, "cfb": 3, "cbb": 4}
MIN_CYCLE = 4.0


def market_types():
    root = os.environ.get("MKT_SRC_ROOT") or os.path.abspath(
        os.path.join(HERE, "..", ".."))
    sys.path.insert(0, os.path.join(root, "src"))
    import pmus_market_types as MT
    return MT


def get3(u):
    for i in range(3):
        try:
            return C.get_json(u, timeout=30)
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(2)
    raise err


def live_games(slate, now, back_h=3.5, ahead_h=1.0):
    live = []
    for e in slate:
        s, st = e["slug"], e.get("startTime")
        if s.split("-")[0] not in RANK or not st:
            continue
        t = datetime.fromisoformat(st.replace("Z", "+00:00")).timestamp()
        if now - back_h * 3600 <= t <= now + ahead_h * 3600:
            live.append((t, s))
    live.sort(key=lambda x: (RANK[x[1].split("-")[0]], x[0]))
    return live[:14]


def resolve_pairs(MT, live, maxp, get=get3, beat=lambda: None):
    pairs, stats = [], {}
    for t, s in live:
        if len(pairs) >= maxp:
            break
        beat()
        try:
            ue = get("https://gateway.polymarket.us/v1/events/slug/" + s)[
                "event"]
            ie = get("https://gamma-api.polymarket.com/events?slug=" + s)
        except Exception as e:  # noqa: BLE001
            stats[s] = "fetch:" + type(e).__name__
            continue
        got = []
        for m in ue.get("markets") or []:
            if m.get("closed") or not m.get("active") or \
                    MT.kind_of(m) in ("moneyline", "other"):
                continue
            try:
                spec = MT.classify(m)
                res = MT.resolve(spec, m, ie, periods=PER, prop_yes_only=True)
            except MT.Refusal as r:
                stats[r.why] = stats.get(r.why, 0) + 1
                continue
            um = MT.us_long_mid(m)
            k = spec["kind"] if spec["period"] == "fg" else \
                "skip1h" if spec["kind"] != "spread" else "spread1h"
            got.append((abs(float(um) - 0.5), k, {
                "us": m["slug"], "tok": res["token"],
                "intl": res["intl_slug"], "idx": res["index"],
                "kind": spec["kind"], "period": spec["period"], "start": t,
                "event": s, "line": res["line"], "gap": res["price_gap"]}))
        got.sort(key=lambda x: x[0])
        used = {}
        for d, k, p in got:
            q = QUOTA.get(k, 1 if k == "spread1h" else 0)
            if used.get(k, 0) < q and d <= 0.3 and len(pairs) < maxp:
                used[k] = used.get(k, 0) + 1
                pairs.append(p)
        stats[s] = "%d matched, %s" % (len(got), used)
    return pairs, stats


def sample(g, get=None):
    get = get or C.get_json
    row = {"slug": g["us"], "kind": g["kind"], "period": g["period"]}
    try:
        t = time.time()
        bids, asks = intl_side(get(
            "https://clob.polymarket.com/book?token_id=" + g["tok"],
            timeout=10))
        row.update(ti=round(t, 2), ib=bids[0][0] if bids else None,
                   ia=asks[0][0] if asks else None,
                   ibq=bids[0][1] if bids else 0,
                   iaq=asks[0][1] if asks else 0, ib3=bids[:3], ia3=asks[:3])
    except Exception as e:  # noqa: BLE001
        row["ie"] = type(e).__name__
    try:
        t = time.time()
        d = get("https://gateway.polymarket.us/v1/markets/%s/book" % g["us"],
                timeout=10)["marketData"]
        row.update(tu=round(t, 2), **us_side(d))
    except Exception as e:  # noqa: BLE001
        row["ue"] = type(e).__name__
    return row


def main():
    MT = market_types()
    maxp = int(C.env_f("L5_REC_MKTS_MAX", 16))
    slice_s = C.env_f("L5_REC_SLICE_S", 1800)
    spath = os.path.join(C.state_dir(), "slate_mkts.json")
    w = C.RotatingWriter(os.path.join(C.data_dir(), "mkts"), "mkts")
    stop = C.Stop()
    pool = ThreadPoolExecutor(4)
    pairs, next_slice = [], 0.0
    while not stop:
        now = time.time()
        C.heartbeat("mkts")
        if now >= next_slice:
            try:
                slate = json.load(open(spath))
            except (OSError, ValueError):
                slate = []
            live = live_games(slate, now,
                              C.env_f("L5_REC_MKTS_BACK_H", 3.5),
                              C.env_f("L5_REC_MKTS_AHEAD_H", 1.0))
            new, stats = resolve_pairs(MT, live, maxp,
                                       beat=lambda: C.heartbeat("mkts"))
            next_slice = now + (slice_s if new else
                                min(300.0 if live else 60.0, slice_s))
            print(time.strftime("%H:%M:%S"), "mkts slice", len(new),
                  json.dumps(stats)[:1500], flush=True)
            pairs = new
            if pairs:
                w.set_header({"games": pairs})
        if not pairs:
            w.close()
            stop.wait(30)
            continue
        t = time.time()
        for r in pool.map(sample, pairs):
            w.write(r)
        w.flush()
        stop.wait(MIN_CYCLE - (time.time() - t))
    w.close()


if __name__ == "__main__":
    main()
