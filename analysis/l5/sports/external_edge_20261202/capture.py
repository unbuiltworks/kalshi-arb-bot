#!/usr/bin/env python3
"""BOUNDED READ-ONLY capture: PMUS book vs external fair (intl Polymarket CLOB,
Kalshi) for live US sports / tennis singles / doubles / esports markets.

Public keyless GETs (one batch POST to clob /books, which is a read) only.
No credentials, no orders, nothing written anywhere but OUT_DIR.

Request budget: <= 1 request / second in total, enforced by a single
sequential loop. One cycle =
    1 intl CLOB batch (/books, every mapped live token)
    1 Kalshi batch (/markets?tickers=..., every mapped live ticker)
    K PMUS /book requests (the K "slot" markets)
    + 1 discovery request when a discovery round is running
each followed by a >= 1.0 s gap. With K = 4 that is a ~6 s cycle, so a PMUS
market in a slot is sampled every ~6 s and every mapped market's external
quote every ~6 s.

The intl market WS (ws-subscriptions-clob) is refused by this session's
egress proxy (HTTP 403), so everything is REST.

Slots rotate every ROTATE_S among categories (us_sports, tennis_singles,
tennis_doubles, esports) at random among live, mapped, two-sided markets
whose PMUS mid was last seen in [0.08, 0.92] -- selection never looks at
the external edge.

usage: capture.py <out_dir> <until_epoch>
"""
import gzip
import importlib.util
import json
import os
import queue
import random
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("funnel_map", os.path.join(HERE, "funnel_map.py"))
FM = importlib.util.module_from_spec(spec)
spec.loader.exec_module(FM)

UA = {"User-Agent": "research-client", "Accept": "application/json"}
US = "https://gateway.polymarket.us"
CLOB = "https://clob.polymarket.com"
KAL = "https://api.elections.kalshi.com/trade-api/v2"
K = int(os.environ.get("EE_SLOTS", "4"))
ROTATE_S = 900
DISC_S = 1500
GAP = 1.02
CATS = ("us_sports", "tennis_singles", "tennis_doubles", "esports")
US_LG = {"nba", "nhl", "nfl", "cbb", "cfb", "wcbb"}
SINGLES = {"atp", "wta", "itfme", "itfwo", "utr", "atpcq", "wtacq"}
DOUBLES = {"atpdb", "wtadb"}
ESP = {"cs2", "dota2", "valorant", "lol"}

# ---------------------------------------------------------------- rate gate
TOK = queue.Queue(maxsize=1)      # discovery thread takes one token per cycle
N_REQ = [0]


def raw_get(url, data=None, timeout=12):
    N_REQ[0] += 1
    req = urllib.request.Request(url, headers=dict(UA, **({"Content-Type": "application/json"} if data else {})),
                                 data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def disc_get(url, tries=3, timeout=25):
    """Discovery GET: waits for a token the main loop grants once per cycle."""
    for i in range(tries):
        TOK.get()
        try:
            return raw_get(url, timeout=timeout)
        except Exception:                                 # noqa: BLE001
            if i == tries - 1:
                raise


FM.get = disc_get          # every funnel_map helper now goes through the gate


def cat_of(lg):
    if lg in US_LG:
        return "us_sports"
    if lg in SINGLES:
        return "tennis_singles"
    if lg in DOUBLES:
        return "tennis_doubles"
    if lg in ESP:
        return "esports"
    return None


# ---------------------------------------------------------------- discovery
MAP = {}          # slug -> dict(cat, lg, event, tok, yi, kt, ...)
MAP_LOCK = threading.Lock()
TRIED = {}        # slug -> time of last mapping attempt
DISC_STATE = {"running": False, "last": 0.0}
LOG = None


def log(obj):
    obj["t"] = round(time.time(), 2)
    LOG.write(json.dumps(obj) + "\n")
    LOG.flush()


def discovery():
    DISC_STATE["running"] = True
    try:
        evs = []
        for off in range(0, 1000, 100):
            e = (FM.get("%s/v1/events?live=true&active=true&closed=false&limit=100&offset=%d"
                        % (US, off)) or {}).get("events") or []
            evs += e
            if len(e) < 100:
                break
        cands = []
        for e in evs:
            fam, sub = FM.family_of(e)
            lg = sub.split("_")[0]
            c = cat_of(lg)
            if not c or e.get("ended"):
                continue
            for m in e.get("markets") or []:
                if m.get("closed") or m.get("marketType") != "moneyline" or len(m.get("marketSides") or []) != 2:
                    continue
                cands.append((e, m, fam, lg, c))
        need = [x for x in cands if x[1]["slug"] not in MAP and time.time() - TRIED.get(x[1]["slug"], 0) > 3600]
        log({"kind": "disc_start", "live_events": len(evs), "cands": len(cands), "need": len(need)})
        if need:
            codes = {cd for (_, _, fam, lg, _) in need if fam in ("tennis", "esports")
                     for cd in FM.INTL_SPORTS.get(lg, [])}
            cat = FM.intl_catalogue(codes) if codes else {}
            kidx = {"by_series": {}, "soccer": []}
            for s in sorted({s for (_, _, _, lg, _) in need for s in FM.KALSHI_SERIES.get(lg, [])}):
                try:
                    d = FM.get("%s/events?series_ticker=%s&status=open&with_nested_markets=true&limit=200" % (KAL, s))
                    kidx["by_series"][s] = d.get("events") or []
                except Exception:                         # noqa: BLE001
                    kidx["by_series"][s] = []
            for e, m, fam, lg, c in need:
                slug = m["slug"]
                TRIED[slug] = time.time()
                st = FM.iso(e.get("startTime") or e.get("startDate"))
                try:
                    if fam in ("tennis", "esports"):
                        hit, why = FM.map_intl(fam, lg, m, st, cat)
                        if hit is None and fam == "esports":
                            h2, _ = FM.map_intl_same_slug(m)
                            hit = h2 or None
                    else:
                        hit, why = FM.map_intl_same_slug(m)
                except Exception as ex:                   # noqa: BLE001
                    hit, why = None, "err:%s" % type(ex).__name__
                try:
                    kh, kwhy = FM.map_kalshi(fam, lg, m, st, kidx)
                except Exception as ex:                   # noqa: BLE001
                    kh, kwhy = None, "err:%s" % type(ex).__name__
                yes, no = FM.us_names(m)
                rec = {"slug": slug, "event": e.get("slug"), "cat": c, "lg": lg, "yes": yes, "no": no,
                       "start": e.get("startTime"), "tok": (hit or {}).get("token"),
                       "intl_slug": (hit or {}).get("slug"), "intl_why": why,
                       "kt": (kh or {}).get("ticker"), "k_why": kwhy}
                log(dict(kind="map", **rec))
                if rec["tok"] or rec["kt"]:
                    with MAP_LOCK:
                        MAP[slug] = rec
        live = {x[1]["slug"] for x in cands}
        with MAP_LOCK:
            for s in list(MAP):
                MAP[s]["live"] = s in live
        log({"kind": "disc_end", "mapped": len(MAP), "mapped_live": sum(1 for r in MAP.values() if r.get("live"))})
    except Exception as ex:                               # noqa: BLE001
        log({"kind": "disc_error", "err": "%s: %s" % (type(ex).__name__, ex)})
    finally:
        DISC_STATE["running"] = False
        DISC_STATE["last"] = time.time()


# ---------------------------------------------------------------- sampling
def lv(levels, key_px, key_q, rev):
    out = []
    for x in levels or []:
        try:
            p = float(x[key_px]["value"]) if isinstance(x[key_px], dict) else float(x[key_px])
            out.append((p, float(x[key_q])))
        except Exception:                                 # noqa: BLE001
            pass
    out.sort(reverse=rev)
    return [[round(p, 4), round(q, 2)] for p, q in out[:5]]


def intl_batch(toks):
    t0 = time.time()
    d = raw_get(CLOB + "/books", data=json.dumps([{"token_id": t} for t in toks]).encode())
    out = {}
    for b in d or []:
        out[b.get("asset_id")] = {"ib": lv(b.get("bids"), "price", "size", True),
                                  "ia": lv(b.get("asks"), "price", "size", False),
                                  "its": b.get("timestamp"), "ilt": b.get("last_trade_price")}
    return t0, out


def kalshi_batch(tks):
    t0 = time.time()
    d = raw_get("%s/markets?limit=1000&tickers=%s" % (KAL, ",".join(tks)))
    out = {}
    for m in d.get("markets") or []:
        def f(k):
            try:
                return float(m.get(k))
            except (TypeError, ValueError):
                return None
        out[m["ticker"]] = {"kb": f("yes_bid_dollars"), "ka": f("yes_ask_dollars"), "kbq": f("yes_bid_size_fp"),
                            "kaq": f("yes_ask_size_fp"), "kl": f("last_price_dollars"), "kv": f("volume_fp"),
                            "kst": m.get("status")}
    return t0, out


def pmus_book(slug):
    t0 = time.time()
    d = raw_get("%s/v1/markets/%s/book" % (US, slug))["marketData"]
    st = d.get("stats") or {}
    return t0, {"ub": lv(d.get("bids"), "px", "qty", True), "ua": lv(d.get("offers"), "px", "qty", False),
                "us": d.get("state"), "ush": st.get("sharesTraded"), "ulp": (st.get("lastTradePx") or {}).get("value")
                if isinstance(st.get("lastTradePx"), dict) else st.get("lastTradePx"),
                "utt": d.get("transactTime"), "ult": st.get("lastTradeSetTime"), "ulq": st.get("lastTradeQty")}


class Out:
    def __init__(self, d):
        self.d, self.h, self.fh = d, None, None

    def write(self, obj):
        h = time.strftime("%Y%m%dT%H", time.gmtime())
        if h != self.h:
            if self.fh:
                self.fh.close()
            # one gzip file per process and hour: a killed process never
            # leaves a truncated member in front of another process's data
            self.fh = gzip.open(os.path.join(self.d, "ee_%s_%d.jsonl.gz" % (h, os.getpid())), "at")
            self.h = h
        self.fh.write(json.dumps(obj, separators=(",", ":")) + "\n")

    def flush(self):
        if self.fh:
            self.fh.flush()


def main():
    global LOG
    import signal
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(SystemExit(0)))
    out_dir, until = sys.argv[1], float(sys.argv[2])
    os.makedirs(out_dir, exist_ok=True)
    LOG = open(os.path.join(out_dir, "capture_log.jsonl"), "a")
    out = Out(out_dir)
    import atexit
    atexit.register(lambda: out.fh and out.fh.close())
    rng = random.Random(20261202)
    slots, t_rot, last_mid, recent, bad = [], 0.0, {}, {}, {}
    t_sq, settle_q = 0.0, []
    log({"kind": "start", "K": K, "until": until})
    while time.time() < until:
        if not DISC_STATE["running"] and time.time() - DISC_STATE["last"] > DISC_S:
            threading.Thread(target=discovery, daemon=True).start()
            time.sleep(0.2)
        if time.time() - t_sq > 120:
            # optional settlement look-ups (one GET per cycle, inside the budget)
            t_sq = time.time()
            done = set()
            try:
                for line in open(os.path.join(out_dir, "settle.jsonl")):
                    r = json.loads(line)
                    if r.get("state") == "MARKET_STATE_EXPIRED" or r.get("settlementPx") is not None or \
                            time.time() - r["t"] < 1800:
                        done.add(r["slug"])
            except (OSError, ValueError):
                pass
            try:
                want = [x.strip() for x in open(os.path.join(out_dir, "settle_queue.txt")) if x.strip()]
            except OSError:
                want = []
            settle_q = [x for x in want if x not in done][:200]
        with MAP_LOCK:
            live = {s: r for s, r in MAP.items() if r.get("live", True)}
        # rotate slots
        filling = len(slots) < K and len(live) > len(slots) and time.time() - t_rot > 60
        if time.time() - t_rot > ROTATE_S or any(s not in live for s in slots) or filling:
            pool = {c: [s for s, r in live.items() if r["cat"] == c and
                        (s not in last_mid or 0.08 <= last_mid[s] <= 0.92)] for c in CATS}
            keep = filling and not any(s not in live for s in slots)
            new = list(slots) if keep else []
            for c in CATS:
                if keep and any(live[x]["cat"] == c for x in new):
                    continue
                fresh = [s for s in pool[c] if time.time() - recent.get(s, 0) > 1800 or s in slots]
                cand = fresh or pool[c]
                cand = [x for x in cand if x not in new]
                if cand:
                    new.append(rng.choice(sorted(cand)))
            spare = [s for c in CATS for s in pool[c] if s not in new]
            rng.shuffle(spare)
            while len(new) < K and spare:
                new.append(spare.pop())
            slots = new[:K]
            for s in slots:
                recent[s] = time.time()
            t_rot = time.time()
            log({"kind": "slots", "slots": slots, "pool": {c: len(v) for c, v in pool.items()}})
        cyc = {"kind": "cycle", "slots": slots}
        toks = sorted({r["tok"] for r in live.values() if r.get("tok")})
        tks = sorted({r["kt"] for r in live.values() if r.get("kt")})
        steps = []
        if toks:
            steps.append(("intl", None))
        if tks:
            steps.append(("kal", None))
        steps += [("us", s) for s in list(slots)]
        if DISC_STATE["running"]:
            steps.append(("disc", None))
        elif settle_q:
            steps.append(("settle", settle_q.pop()))
        if not steps:
            time.sleep(5)
            continue
        for kind, s in steps:
            t_step = time.time()
            try:
                if kind == "intl":
                    for i in range(0, len(toks), 100):
                        t0, d = intl_batch(toks[i:i + 100])
                        for slug, r in live.items():
                            if r.get("tok") in d:
                                out.write(dict(k="I", s=slug, t=round(t0, 2), **d[r["tok"]]))
                elif kind == "kal":
                    t0, d = kalshi_batch(tks[:100])
                    for slug, r in live.items():
                        if r.get("kt") in d:
                            out.write(dict(k="K", s=slug, t=round(t0, 2), **d[r["kt"]]))
                elif kind == "us":
                    t0, d = pmus_book(s)
                    out.write(dict(k="U", s=s, t=round(t0, 2), **d))
                    if d["ub"] and d["ua"]:
                        last_mid[s] = (d["ub"][0][0] + d["ua"][0][0]) / 2
                    else:
                        last_mid[s] = 0.0 if not d["ub"] else 1.0
                    bad[s] = bad.get(s, 0) + 1 if not (0.05 <= last_mid[s] <= 0.95) else 0
                    if bad[s] >= 3 and s in slots:
                        slots.remove(s)          # resolved / one-sided: refill this slot
                        log({"kind": "drop", "slug": s, "mid": last_mid[s]})
                elif kind == "settle":
                    d = raw_get("%s/v1/markets/%s/bbo" % (US, s))["marketData"]
                    sp = d.get("settlementPx")
                    with open(os.path.join(out_dir, "settle.jsonl"), "a") as fh:
                        fh.write(json.dumps({"slug": s, "t": round(time.time(), 1), "state": d.get("state"),
                                             "settlementPx": (sp or {}).get("value") if isinstance(sp, dict) else sp}) + "\n")
                elif kind == "disc":
                    try:
                        TOK.put_nowait(1)
                    except queue.Full:
                        pass
            except Exception as ex:                       # noqa: BLE001
                out.write({"k": "E", "w": kind, "s": s, "t": round(time.time(), 2),
                           "e": "%s:%s" % (type(ex).__name__, str(ex)[:80])})
            time.sleep(max(0.0, GAP - (time.time() - t_step)))
            if kind == "disc":
                try:
                    TOK.get_nowait()       # revoke an untaken token
                except queue.Empty:
                    pass
        out.flush()
    log({"kind": "stop", "n_req": N_REQ[0]})
    if out.fh:
        out.fh.close()


if __name__ == "__main__":
    main()
