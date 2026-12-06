#!/usr/bin/env python3
"""Keyless, read-only book sampler for the reward-aware esports evaluation (6 Dec 2026).

    python3 -I esports_reward_sampler.py OUT_JSONL [HOURS] [MAX_BOOKS] [ROUND_S]

Why it exists. The recorder's Railway-log tape (PMUS_WS_STATUS, PMUS_TRADE_ROWS) carries the
touch and every trade print, but not the depth walk to Target Size (7,500 shares for the esports
live programme) that the venue reward rule needs. This sampler supplies time-aligned depth:

  every 10 min  GET /v2/leagues/{lg}/events for the recorder's add-on leagues, then
                /v1/incentives for the markets of live events (or events starting within 6 h);
  every round   GET /v1/markets/{slug}/book for each market with a liquidity period paying now
                (live period of a live event; day_of within 6 h of start), esports first, then
                the rest by pool; at most MAX_BOOKS per round, paced at 1.0 s per request.

Lines written: {"kind":"slate"|"incentives"|"book", "t": unix, ...}. Books are stored compactly:
bids/offers as [[px, qty], ...] plus state, sharesTraded, notionalTraded, transactTime.
No credentials, no orders, GET only. Nothing here is P&L.
"""
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://gateway.polymarket.us"
LEAGUES = ["cs2", "valorant", "cod", "dota2", "atp", "wta", "atpdb", "wtadb", "atpcq", "itfme",
           "itfwo", "utr", "setkameua", "setkamecz", "setkamemd", "setkawoua", "wtt"]
ESPORTS = {"cs2", "valorant", "cod", "dota2"}
PAUSE = 1.0


def get(path):
    for k in range(3):
        try:
            d = json.loads(urllib.request.urlopen(BASE + path, timeout=20).read())
            time.sleep(PAUSE)
            return d
        except Exception:  # noqa: BLE001
            time.sleep(3 * (k + 1))
    return None


def ts(s):
    if not s:
        return None
    x = str(s).strip().replace(" ", "T").replace("Z", "+00:00")
    if x.endswith("+00"):
        x += ":00"
    try:
        d = datetime.fromisoformat(x)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def lv(levels):
    out = []
    for r in levels or []:
        px = r.get("px")
        px = px.get("value") if isinstance(px, dict) else px
        try:
            out.append([float(px), float(r.get("qty"))])
        except (TypeError, ValueError):
            pass
    return out


def discover(out):
    now = datetime.now(timezone.utc)
    ev_of, start_of, live_of, lg_of = {}, {}, {}, {}
    for lg in LEAGUES:
        off = 0
        while off < 400:
            d = get("/v2/leagues/%s/events?limit=100&offset=%d" % (lg, off))
            rows = (d or {}).get("events") or []
            for e in rows:
                if e.get("closed") or e.get("ended"):
                    continue
                st = ts(e.get("startTime") or e.get("startDate"))
                if st is None or not (now - timedelta(hours=8) <= st <= now + timedelta(hours=6)):
                    continue
                for m in e.get("markets") or []:
                    s = m.get("slug")
                    if s:
                        ev_of[s], start_of[s], live_of[s], lg_of[s] = \
                            e.get("slug"), st.isoformat(), bool(e.get("live")), lg
            if len(rows) < 100:
                break
            off += 100
    progs = {}
    slugs = sorted(ev_of)
    for i in range(0, len(slugs), 20):
        ch = slugs[i:i + 20]
        d = get("/v1/incentives?" + "&".join("symbols=" + urllib.parse.quote(s, safe="")
                                             for s in ch))
        for p in (d or {}).get("programs") or []:
            if isinstance(p, dict) and p.get("marketSlug"):
                progs[p["marketSlug"]] = p
    out.write(json.dumps({"kind": "slate", "t": time.time(), "event_of": ev_of,
                          "start_of": start_of, "live_of": live_of, "league_of": lg_of}) + "\n")
    out.write(json.dumps({"kind": "incentives", "t": time.time(), "programs": progs}) + "\n")
    out.flush()
    cand = []
    for s, p in progs.items():
        st = ts(start_of.get(s))
        for tp in p.get("timePeriods") or []:
            if tp.get("programType") not in (None, "liquidityProgram") or \
                    tp.get("status", "active") != "active":
                continue
            per = tp.get("period")
            ok = (per == "live" and (live_of.get(s) or (st and st <= now))) or \
                 (per == "day_of" and st and st - timedelta(hours=6) <= now < st)
            if ok:
                cand.append((-float(tp.get("rewardPool") or 0), s))
    cand.sort()
    by = {"E": [], "T": [], "N": []}           # esports, table tennis, tennis
    for _, s in cand:
        lg = lg_of[s]
        k = "E" if lg in ESPORTS else "T" if (lg.startswith("setka") or lg == "wtt") else "N"
        if s not in by[k]:
            by[k].append(s)
    # esports first (the subject), then alternate table tennis / tennis so the comparison
    # families share the same window
    seen = list(by["E"])
    for a, b in zip(by["T"] + [None] * len(by["N"]), by["N"] + [None] * len(by["T"])):
        seen += [x for x in (a, b) if x]
    return seen


def main():
    out_fn = sys.argv[1]
    hours = float(sys.argv[2]) if len(sys.argv) > 2 else 6.0
    max_books = int(sys.argv[3]) if len(sys.argv) > 3 else 40
    round_s = float(sys.argv[4]) if len(sys.argv) > 4 else 60.0
    t_end = time.time() + hours * 3600
    out = open(out_fn, "a")
    targets, t_disc = [], 0.0
    while time.time() < t_end:
        t0 = time.time()
        if t0 - t_disc > 600 or not targets:
            try:
                targets = discover(out)[:max_books]
            except Exception as e:  # noqa: BLE001
                print("discover_error", str(e)[:120], flush=True)
            t_disc = time.time()
            print(datetime.now(timezone.utc).isoformat(), "targets", len(targets),
                  sum(1 for s in targets if s.split("-")[1] in ESPORTS), flush=True)
        for s in targets:
            d = get("/v1/markets/%s/book" % urllib.parse.quote(s))
            md = (d or {}).get("marketData") or {}
            if not md:
                continue
            stt = md.get("stats") or {}
            nt = stt.get("notionalTraded")
            out.write(json.dumps({
                "kind": "book", "t": time.time(), "slug": s, "state": md.get("state"),
                "tt": md.get("transactTime"), "bids": lv(md.get("bids")),
                "offers": lv(md.get("offers")), "shares": stt.get("sharesTraded"),
                "notional": nt.get("value") if isinstance(nt, dict) else nt}) + "\n")
        out.flush()
        dt_ = time.time() - t0
        if dt_ < round_s:
            time.sleep(round_s - dt_)
    out.close()


if __name__ == "__main__":
    main()
