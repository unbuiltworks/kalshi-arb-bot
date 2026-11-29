"""Rebuilds the three slates from the venue's public event listing
(GET /v1/events?limit=100&offset=N&active=true&closed=false, keyless), so
the recorders never need a hand-built slate:

  slate_sports.json  [[intl_slug, start_iso], ...]  game events of SPORTS
                     that list the moneyline market `aec-<event slug>`
  slate_soccer.json  [[intl_slug, start_iso], ...]  every `atc-<...>` three-
                     way leg (intl slug = US market slug without `atc-`)
  slate_mkts.json    [{"slug", "startTime", "marketCounts": {"numMarkets"}}]
                     game events of MKT_SPORTS with more than one market

Only events starting within [now - L5_REC_SLATE_BACK_H, now +
L5_REC_SLATE_AHEAD_H] are kept. Files are replaced atomically and only when
the whole listing was read; on any failure the previous slates stay.
usage: rec_slates.py            (writes to $L5_REC_DIR/_state)"""
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rec_common as C  # noqa: E402

G = "https://gateway.polymarket.us"
SPORTS = ("cbb", "cfb", "nhl", "nba", "ahl", "nfl")
MKT_SPORTS = ("cbb", "cfb", "nhl", "nba", "nfl")


def ts(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def fold(events, now, back_h, ahead_h, out):
    """Adds one listing page to out = {"sports": {}, "soccer": {}, "mkts": {}}."""
    for e in events:
        s, st = e.get("slug") or "", e.get("startTime")
        if not s or not st:
            continue
        try:
            t = ts(st)
        except ValueError:
            continue
        if not now - back_h * 3600 <= t <= now + ahead_h * 3600:
            continue
        lg = s.split("-")[0]
        slugs = [m.get("slug") or "" for m in e.get("markets") or []]
        if lg in SPORTS and ("aec-" + s) in slugs:
            out["sports"][s] = st
        if lg in MKT_SPORTS and \
                (e.get("marketCounts") or {}).get("numMarkets", 0) > 1:
            out["mkts"][s] = {"slug": s, "startTime": st, "marketCounts": {
                "numMarkets": e["marketCounts"]["numMarkets"]}}
        for m in slugs:
            if m.startswith("atc-"):
                out["soccer"][m[4:]] = st
    return out


def build(get=C.get_json, now=None, max_offset=20000):
    now = now or time.time()
    back, ahead = C.env_f("L5_REC_SLATE_BACK_H", 6), \
        C.env_f("L5_REC_SLATE_AHEAD_H", 36)
    out = {"sports": {}, "soccer": {}, "mkts": {}}
    off = pages = n = 0
    while off <= max_offset:
        d = None
        for i in range(4):
            try:
                d = get("%s/v1/events?limit=100&offset=%d&active=true"
                        "&closed=false" % (G, off), timeout=30)
                break
            except Exception as e:  # noqa: BLE001
                err = e
                time.sleep(1.5 if i < 3 else 0)
        if d is None:
            raise err
        rows = d.get("events") if isinstance(d, dict) else d
        if not rows:
            break
        fold(rows, now, back, ahead, out)
        n += len(rows)
        pages += 1
        off += 100
    if not n:
        raise RuntimeError("empty event listing")
    return out, {"built_at": now, "events": n, "pages": pages}


def write(out, meta, sdir=None):
    sdir = sdir or C.state_dir()
    by = lambda d: sorted(([s, st] for s, st in d.items()),  # noqa: E731
                          key=lambda x: (x[1], x[0]))
    C.atomic_json(os.path.join(sdir, "slate_sports.json"), by(out["sports"]))
    C.atomic_json(os.path.join(sdir, "slate_soccer.json"), by(out["soccer"]))
    C.atomic_json(os.path.join(sdir, "slate_mkts.json"),
                  sorted(out["mkts"].values(),
                         key=lambda e: (e["startTime"], e["slug"])))
    meta = dict(meta, sports=len(out["sports"]), soccer=len(out["soccer"]),
                mkts=len(out["mkts"]))
    C.atomic_json(os.path.join(sdir, "slate_meta.json"), meta)
    return meta


if __name__ == "__main__":
    print("slates", write(*build()), flush=True)
