"""Read-only, keyless: parallel per-market sampler of the frozen edge-taker entry rule
(scripts/intl_lead/et_prospective_sampler.decide) at a fast cadence. No orders, no credentials.
Usage: fast_sampler.py OUT_DIR END_HHMM CYCLE_S MAX_MARKETS"""
import json, os, sys, threading, time
sys.path.insert(0, '/home/user/kalshi-arb-bot/scripts/intl_lead'); sys.path.insert(0, '/home/user/kalshi-arb-bot')
import et_prospective_sampler as P
from decimal import Decimal as D
def pm_top_bbo(slug):
    d, lat = P.gj(f"{P.GW}/v1/markets/{slug}/bbo")
    m = d.get("marketData") or {}
    if not m.get("bestBid") or not m.get("bestAsk"):
        return None, lat
    return {"bid": D(m["bestBid"]["value"]), "bid_qty": D(str(m.get("bidShares") or 0)),
            "ask": D(m["bestAsk"]["value"]), "ask_qty": D(str(m.get("askShares") or 0)),
            "ts": (m.get("lastPriceSample") or {}).get("ts")}, lat
P.pm_top = pm_top_bbo
P.LEAGUES = ("cbb", "cfb", "nba", "nhl", "nfl", "atp", "wta", "itfme", "itfwo")
out, endhm, cyc, mx = sys.argv[1], sys.argv[2], float(sys.argv[3]), int(sys.argv[4])
os.makedirs(out, exist_ok=True)
t_end = time.mktime(time.strptime(time.strftime('%Y-%m-%d ', time.gmtime()) + endhm, '%Y-%m-%d %H%M')) - time.timezone
cands = P.live_markets(40)
mk = []
for lg, s, m in cands:
    tok = P.intl_token(s, m)
    mk.append((lg, s, tok))
json.dump({"started": time.time(), "markets": mk, "cycle": cyc}, open(os.path.join(out, 'meta.json'), 'w'))
mk = [x for x in mk if x[2]][:mx]
lock = threading.Lock(); fh = open(os.path.join(out, 'samples.jsonl'), 'a')
def run(lg, s, tok):
    prev = None
    while time.time() < t_end:
        t0 = time.time()
        try:
            pm, l1 = P.pm_top(s); it, l2 = P.intl_top(tok)
        except Exception as e:
            time.sleep(cyc); continue
        if pm and it:
            if prev and prev['bid'] == it['bid'] and prev['ask'] == it['ask']:
                age = 0.0
            else:
                age = max(0.0, it['observed'] - it['exchange_ts']) if it['exchange_ts'] else 0.0
            prev = it
            dec = P.decide(lg, pm, it, min(age, 30.0))
            row = {"t": round(t0, 2), "lg": lg, "slug": s, "pm": {k: str(v) for k, v in pm.items()},
                   "intl": {k: str(v) for k, v in it.items() if k in ('bid', 'ask', 'exchange_ts')},
                   "age_s": round(age, 2), "lat": [round(l1, 3), round(l2, 3)], "dec": dec}
            with lock:
                fh.write(json.dumps(row) + "\n"); fh.flush()
        time.sleep(max(0.0, cyc - (time.time() - t0)))
th = [threading.Thread(target=run, args=x, daemon=True) for x in mk]
[t.start() for t in th]; [t.join() for t in th]
print("done", len(mk), "markets")
