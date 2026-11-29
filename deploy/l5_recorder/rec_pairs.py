"""Recorders 1 and 2: the same outcome on Polymarket US and Polymarket
international, a moment apart (read-only, keyless public GETs).

  rec_pairs.py sports   moneylines, US market `aec-<intl slug>`
  rec_pairs.py soccer   three-way legs, US market `atc-<intl slug>`

Row format is exactly that of the scratch cross_venue_sampler(.py/_soccer.py)
that src/pmus_directional_backtest.load_cross_venue reads: a {"games": [...]}
header, then one row per game per cycle with ib/ia/ibq/iaq at ti
(international book of the FIRST outcome) and ub/ua/ubq/uaq/ub3/ua3/us/ush
at tu (US book); "ie"/"ue" carry the exception name of a failed read."""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rec_common as C  # noqa: E402

MODES = {
    # name: (US prefix, hours back, hours ahead, default max, min cycle s)
    "sports": ("aec-", 3.5, 4.0, 20, 3.0),
    "soccer": ("atc-", 2.5, 1.0, 12, 3.0),
}


def setup(slug, get=None):
    m = (get or C.get_json)(
        "https://gamma-api.polymarket.com/markets?slug=" + slug)[0]
    return {"slug": slug, "tok": json.loads(m["clobTokenIds"])[0],
            "outcome": json.loads(m["outcomes"])[0],
            "start": m.get("gameStartTime")}


def us_side(d):
    ub = sorted(((float(x["px"]["value"]), float(x["qty"]))
                 for x in d.get("bids") or []), reverse=True)
    ua = sorted((float(x["px"]["value"]), float(x["qty"]))
                for x in d.get("offers") or [])
    return dict(ub=ub[0][0] if ub else None, ua=ua[0][0] if ua else None,
                us=d.get("state"), ubq=ub[0][1] if ub else 0,
                uaq=ua[0][1] if ua else 0, ub3=ub[:3], ua3=ua[:3],
                ush=(d.get("stats") or {}).get("sharesTraded"))


def intl_side(b):
    bids = sorted(((float(x["price"]), float(x["size"]))
                   for x in b.get("bids", [])), reverse=True)
    asks = sorted((float(x["price"]), float(x["size"]))
                  for x in b.get("asks", []))
    return bids, asks


def sample(g, prefix, get=None):
    get = get or C.get_json
    row = {"slug": g["slug"]}
    try:
        t = time.time()
        bids, asks = intl_side(get(
            "https://clob.polymarket.com/book?token_id=" + g["tok"],
            timeout=10))
        row.update(ti=round(t, 2), ib=bids[0][0] if bids else None,
                   ia=asks[0][0] if asks else None,
                   ibq=bids[0][1] if bids else 0,
                   iaq=asks[0][1] if asks else 0)
    except Exception as e:  # noqa: BLE001
        row["ie"] = type(e).__name__
    try:
        t = time.time()
        d = get("https://gateway.polymarket.us/v1/markets/%s%s/book"
                % (prefix, g["slug"]), timeout=10)["marketData"]
        row.update(tu=round(t, 2), **us_side(d))
    except Exception as e:  # noqa: BLE001
        row["ue"] = type(e).__name__
    return row


def pick(slate, now, back_h, ahead_h):
    """Slate slugs in the window, earliest start first (as the scratch
    drivers did)."""
    xs = []
    for s, st in slate:
        try:
            t = datetime.fromisoformat(st.replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if now - back_h * 3600 <= t <= now + ahead_h * 3600:
            xs.append((t, s))
    return [s for _t, s in sorted(xs)]


def dead_books(seen, now, rest_s=3600.0, n_min=3):
    """{slug: until}: a slot is scarce under the request cap, so a market
    whose US book was never two-sided since it was picked (finished,
    suspended or empty) gives its slot up for an hour. seen = {slug:
    [samples, samples with both a US bid and a US ask]}."""
    return {s: now + rest_s for s, (n, ok) in seen.items()
            if n >= n_min and ok == 0}


def main(mode):
    prefix, back, ahead, dmax, min_cycle = MODES[mode]
    nmax = int(C.env_f("L5_REC_%s_MAX" % mode.upper(), dmax))
    back = C.env_f("L5_REC_%s_BACK_H" % mode.upper(), back)
    ahead = C.env_f("L5_REC_%s_AHEAD_H" % mode.upper(), ahead)
    slice_s = C.env_f("L5_REC_SLICE_S", 1800)
    spath = os.path.join(C.state_dir(), "slate_%s.json" % mode)
    w = C.RotatingWriter(os.path.join(C.data_dir(), mode), "cross_venue")
    stop = C.Stop()
    pool = ThreadPoolExecutor(4)
    cache, bad, seen, games, next_slice = {}, {}, {}, [], 0.0
    while not stop:
        now = time.time()
        C.heartbeat(mode)
        if now >= next_slice:
            try:
                slate = json.load(open(spath))
            except (OSError, ValueError):
                slate = []
            bad.update(dead_books(seen, now))
            seen = {}
            new = []
            for s in pick(slate, now, back, ahead):
                if len(new) >= nmax or stop:
                    break
                if now < bad.get(s, 0):
                    continue          # not listed abroad / dead US book
                if s not in cache:
                    try:
                        cache[s] = setup(s)
                    except Exception as e:  # noqa: BLE001
                        print("skip", s, type(e).__name__, flush=True)
                        if isinstance(e, (IndexError, KeyError)):
                            bad[s] = now + 6 * 3600
                        continue
                    C.heartbeat(mode)
                new.append(cache[s])
            cache = {g["slug"]: g for g in new}   # failed ones retry later
            next_slice = now + (slice_s if new else min(60.0, slice_s))
            print(time.strftime("%H:%M:%S"), mode, "slice", len(new),
                  flush=True)
            if [g["slug"] for g in new] != [g["slug"] for g in games]:
                games = new
                if games:
                    w.set_header({"games": games})
        if not games:
            w.close()
            stop.wait(30)
            continue
        t = time.time()
        for r in pool.map(lambda g: sample(g, prefix), games):
            w.write(r)
            n = seen.setdefault(r["slug"], [0, 0])
            n[0] += 1
            n[1] += r.get("ub") is not None and r.get("ua") is not None
        w.flush()
        if dead_books(seen, time.time(), n_min=5):
            next_slice = 0.0              # re-pick now, without the dead
        stop.wait(min_cycle - (time.time() - t))
    w.close()


if __name__ == "__main__":
    main(sys.argv[1])
