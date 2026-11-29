#!/usr/bin/env python3
"""READ-ONLY three-venue sampler: the same match on Polymarket US, Polymarket
international and Kalshi, every ~3 s, plus the PMUS match state (set / game /
point score) every ~20 s. Public keyless GETs only; places nothing.

Markets come from the newest funnel snapshot (funnel.py): live (or starting
within 30 min) tennis, esports and a few soccer markets that are mapped on at
least one fair venue. The selection is re-read every 5 minutes.

Row fields follow cross_venue_sampler.py (ti/ib/ia intl, tu/ub/ua US) so the
existing replay tooling reads them; tk/kb/ka are Kalshi, per/sc the state.
usage: tri_venue_sampler.py <funnel_snapshot_dir> <out_dir> <until_epoch>
"""
import glob, json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
UA = {"User-Agent": "research-client", "Accept": "application/json"}
US = "https://gateway.polymarket.us"
KAL = "https://api.elections.kalshi.com/trade-api/v2"
MAX_MARKETS = 18


def get(u, timeout=8):
    with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=timeout) as r:
        return json.load(r)


def select(snap_dir):
    fs = sorted(glob.glob(os.path.join(snap_dir, "funnel_*.json")))
    if not fs:
        return []
    d = json.load(open(fs[-1]))
    now = datetime.now(timezone.utc)
    out = []
    for r in d["rows"]:
        if r["family"] not in ("tennis", "esports", "soccer") or not (r.get("intl") or r.get("kalshi")):
            continue
        try:
            st = datetime.fromisoformat(str(r["start"]).replace("Z", "+00:00"))
        except Exception:
            st = None
        soon = st is not None and -600 <= (st - now).total_seconds() <= 1800
        if not (r["live"] or soon):
            continue
        out.append({"slug": r["slug"], "event": r["event"], "family": r["family"], "sub": r["sub"],
                    "tok": (r.get("intl") or {}).get("token"), "kt": (r.get("kalshi") or {}).get("ticker"),
                    "live": r["live"]})
    pri = {"tennis": 0, "esports": 1, "soccer": 2}
    out.sort(key=lambda g: (pri[g["family"]], not g["live"], g["slug"]))
    ten = [g for g in out if g["family"] == "tennis"][:12]
    esp = [g for g in out if g["family"] == "esports"][:3]
    soc = [g for g in out if g["family"] == "soccer" and g["live"]][:MAX_MARKETS - len(ten) - len(esp)]
    return ten + esp + soc


STATE = {}


def sample(g):
    row = {"slug": g["slug"]}
    if g.get("tok"):
        try:
            t = time.time(); b = get("https://clob.polymarket.com/book?token_id=" + g["tok"])
            bids = sorted(((float(x["price"]), float(x["size"])) for x in b.get("bids", [])), reverse=True)
            asks = sorted((float(x["price"]), float(x["size"])) for x in b.get("asks", []))
            row.update(ti=round(t, 2), ib=bids[0][0] if bids else None, ia=asks[0][0] if asks else None,
                       ibq=bids[0][1] if bids else 0, iaq=asks[0][1] if asks else 0,
                       its=b.get("timestamp"))
        except Exception as e:
            row["ie"] = type(e).__name__
    try:
        t = time.time(); d = get("%s/v1/markets/%s/book" % (US, g["slug"]))["marketData"]
        ub = sorted(((float(x["px"]["value"]), float(x["qty"])) for x in d.get("bids") or []), reverse=True)
        ua = sorted((float(x["px"]["value"]), float(x["qty"])) for x in d.get("offers") or [])
        row.update(tu=round(t, 2), ub=ub[0][0] if ub else None, ua=ua[0][0] if ua else None, us=d.get("state"),
                   ubq=ub[0][1] if ub else 0, uaq=ua[0][1] if ua else 0, ub3=ub[:3], ua3=ua[:3],
                   ush=(d.get("stats") or {}).get("sharesTraded"))
    except Exception as e:
        row["ue"] = type(e).__name__
    st = STATE.get(g["slug"])
    if st is None or time.time() - st["t"] > 20:
        try:
            e = get("%s/v1/events/slug/%s" % (US, g["event"]))["event"]
            st = {"t": time.time(), "per": e.get("period"), "sc": e.get("score"), "live": e.get("live"),
                  "ended": e.get("ended")}
            STATE[g["slug"]] = st
        except Exception:
            pass
    if st:
        row.update(per=st["per"], sc=st["sc"], lv=st["live"], en=st["ended"], tst=round(st["t"], 1))
    return row


def kalshi(games):
    tk = [g["kt"] for g in games if g.get("kt")]
    out = {}
    if not tk:
        return out
    try:
        t = time.time(); d = get("%s/markets?limit=1000&tickers=%s" % (KAL, ",".join(tk)))
        for m in d.get("markets") or []:
            def f(k):
                try: return float(m.get(k))
                except Exception: return None
            b, a = f("yes_bid_dollars"), f("yes_ask_dollars")
            out[m["ticker"]] = dict(tk=round(t, 2), kb=b if b and b > 0 else None, ka=a if a and a < 1 else None,
                                    kbq=f("yes_bid_size_fp"), kaq=f("yes_ask_size_fp"), kst=m.get("status"),
                                    kv=f("volume_fp"), klast=f("last_price_dollars"))
    except Exception as e:
        out["_err"] = type(e).__name__
    return out


if __name__ == "__main__":
    snap, out_dir, until = sys.argv[1], sys.argv[2], float(sys.argv[3])
    os.makedirs(out_dir, exist_ok=True)
    pool = ThreadPoolExecutor(MAX_MARKETS)
    games, t_sel = [], 0.0
    while time.time() < until:
        if time.time() - t_sel > 300:
            try:
                games = select(snap)
            except Exception as e:
                print("select", type(e).__name__, flush=True)
            t_sel = time.time()
            path = os.path.join(out_dir, "tri_%s.jsonl" % time.strftime("%Y%m%dT%H", time.gmtime()))
            with open(path, "a") as fh:
                fh.write(json.dumps({"games": games, "t": time.time()}) + "\n")
            print("games", len(games), flush=True)
        if not games:
            time.sleep(30); continue
        t = time.time()
        kq = kalshi(games)
        rows = list(pool.map(sample, games))
        path = os.path.join(out_dir, "tri_%s.jsonl" % time.strftime("%Y%m%dT%H", time.gmtime()))
        with open(path, "a") as fh:
            for g, r in zip(games, rows):
                if g.get("kt"):
                    r.update(kq.get(g["kt"]) or {"ke": kq.get("_err") or "missing"})
                fh.write(json.dumps(r) + "\n")
        time.sleep(max(0.0, 3.0 - (time.time() - t)))
