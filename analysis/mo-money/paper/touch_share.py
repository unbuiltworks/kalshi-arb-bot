"""Paper test: achievable touch share for a mo-money-style favorite-side resting order.

READ-ONLY. Subscribes to Polymarket's public CLOB market websocket for the live BTC 5-minute
Up/Down window, keeps the Up-token book, and simulates one resting 500-token order per latency
lane joining the favorite-side touch. No credentials, no orders, nothing is sent except the
websocket subscription message.

Fill model (FIFO price-time priority):
  * A lane's order is placed `lat_ms` after the touch it targets is observed; queue_ahead = visible
    size at that price at placement.
  * Prints on our side at our price consume queue_ahead first, then fill us. A print through our
    price (level swept) fills the remainder.
  * Visible size at our price shrinking below queue_ahead (cancels ahead) lowers queue_ahead.
  * Touch move -> replace lands lat_ms later (replace-in-flight queue). A placement that would cross
    the far touch when it lands is rejected (post-only). Clip 500, stop at 270 s, uncapped by default.
  * Only prints at our exact price fill us. Volume printing through our price is recorded as a
    diagnostic (`filled_through`) and is NOT counted: Up and Down are separate books whose converted
    prints are not exact mirrors, so it cannot be told from a real sweep.

Per window it records favorite-side touch flow (denominator), paper fills per lane (numerator),
touch-move count, and feed latency (local receive time minus event timestamp).

Usage: python3 touch_share.py --windows 12 --out touch_share.jsonl --lanes 0,100,250,500,1000
"""
import argparse, asyncio, collections, json, ssl, sys, time, urllib.request, statistics, os
import websockets

WS_URL = "wss://ws-subscriptions-clob.polymarket.com/ws/market"
GAMMA = "https://gamma-api.polymarket.com/markets?slug="
CA = "/root/.ccr/ca-bundle.crt"
WSEC = 300

def now_ms(): return time.time() * 1000.0

def fetch_tokens(slug):
    m = json.load(urllib.request.urlopen(GAMMA + slug, timeout=20))
    if not m: return None
    tok = json.loads(m[0]["clobTokenIds"])
    return {"up": tok[0], "down": tok[1], "question": m[0].get("question")}

class Book:
    """Up-token book in Up terms. bids[px]=size, asks[px]=size."""
    def __init__(s): s.bids = {}; s.asks = {}
    def snapshot(s, msg):
        s.bids = {float(x["price"]): float(x["size"]) for x in msg.get("bids", [])}
        s.asks = {float(x["price"]): float(x["size"]) for x in msg.get("asks", [])}
    def change(s, px, size, side):
        d = s.bids if side == "BUY" else s.asks
        if size > 0: d[px] = size
        else: d.pop(px, None)
    def bb(s): return max(s.bids) if s.bids else None
    def ba(s): return min(s.asks) if s.asks else None

class Lane:
    """One paper order under a fixed one-way latency. Decisions made on the book as seen now land
    `lat_ms` later (replace-in-flight: every touch change queues a replace). Post-only semantics:
    a placement whose price would cross the far touch at landing time is rejected, not filled."""
    def __init__(s, lat_ms, clip=500, max_inv=1e12, queue_mode="optimistic"):
        s.lat = lat_ms; s.clip = clip; s.max_inv = max_inv; s.queue_mode = queue_mode
        s.order = None                      # dict(side, px, qty, filled, queue)
        s.pending = collections.deque()     # (land_ms, side, px) or (land_ms, None, None) = cancel
        s.filled_at = 0.0; s.filled_through = 0.0; s.fills = 0; s.flow_while_posted = 0.0
        s.placements = 0; s.rejects = 0; s.stale_ms = 0.0; s.posted_ms = 0.0; s.last_tick = None
    def want(s, side, px, t_ms):
        if s.pending:
            _, ps, pp = s.pending[-1]
            if ps == side and pp is not None and abs(pp - px) < 1e-9: return
        elif s.order and s.order["side"] == side and abs(s.order["px"] - px) < 1e-9: return
        s.pending.append((t_ms + s.lat, side, px))
    def cancel(s, t_ms):
        if s.order is None and not s.pending: return
        if s.pending and s.pending[-1][1] is None: return
        s.pending.append((t_ms + s.lat, None, None))
    def tick(s, t_ms, book):
        if s.last_tick is not None and s.order is not None: s.posted_ms += t_ms - s.last_tick
        s.last_tick = t_ms
        while s.pending and t_ms >= s.pending[0][0]:
            _, side, px = s.pending.popleft()
            if side is None: s.order = None; continue
            if s.filled_at + s.filled_through >= s.max_inv: s.order = None; continue
            bb, ba = book.bb(), book.ba()
            crosses = (ba is not None and px >= ba - 1e-9) if side == "bid" else (bb is not None and px <= bb + 1e-9)
            if crosses: s.rejects += 1; s.order = None; continue
            d = book.bids if side == "bid" else book.asks
            s.order = {"side": side, "px": px, "qty": s.clip, "filled": 0.0, "queue": d.get(px, 0.0)}
            s.placements += 1
    def on_level(s, side, px, size):
        # optimistic: a shrinking level means cancels ahead of us (queue shortens).
        # pessimistic: cancels are assumed behind us; only prints shorten the queue.
        if s.queue_mode == "optimistic" and s.order and s.order["side"] == side and abs(s.order["px"] - px) < 1e-9:
            s.order["queue"] = min(s.order["queue"], size)
    def on_print(s, hit_side, px, qty):
        o = s.order
        if not o or o["side"] != hit_side: return
        at = abs(px - o["px"]) < 1e-9
        through = (px < o["px"] - 1e-9) if hit_side == "bid" else (px > o["px"] + 1e-9)
        if not (at or through): return
        rem = o["qty"] - o["filled"]
        if at:
            s.flow_while_posted += qty
            take = min(qty, o["queue"]); o["queue"] -= take
            f = min(qty - take, rem)
            if f > 0: s.filled_at += f
        else:
            # Diagnostic only: prints through our price are not treated as fills. The Up and Down
            # books are separate and their prints are not exact mirrors, so a converted Down print can
            # legitimately show below the Up bid without having swept it.
            s.filled_through += qty; return
        if f > 0:
            o["filled"] += f; s.fills += 1
            if o["filled"] >= o["qty"] - 1e-9: s.order = None

class WindowRun:
    def __init__(s, slug, toks, lanes, t_stop=270, max_inv=1e12, queue_mode="optimistic"):
        s.slug = slug; s.toks = toks; s.start_ms = int(slug.rsplit("-", 1)[1]) * 1000
        s.book = Book(); s.lanes = {l: Lane(l, max_inv=max_inv, queue_mode=queue_mode) for l in lanes}; s.t_stop = t_stop
        s.fav_flow = 0.0; s.dog_flow = 0.0; s.prints = 0; s.touch_moves = 0; s.last_touch = None
        s.lat_samples = []; s.first_book = None; s.fav_side_hist = []
    def t(s, t_ms): return (t_ms - s.start_ms) / 1000.0
    def fav(s):
        bb, ba = s.book.bb(), s.book.ba()
        if bb is None or ba is None: return None, bb, ba
        mid = (bb + ba) / 2
        return ("bid" if mid > 0.5 else "ask" if mid < 0.5 else None), bb, ba
    def steer(s, t_ms):
        fav, bb, ba = s.fav()
        for l in s.lanes.values(): l.tick(t_ms, s.book)
        if s.t(t_ms) >= s.t_stop or fav is None:
            for l in s.lanes.values(): l.cancel(t_ms)
            return
        px = bb if fav == "bid" else ba
        touch = (fav, px)
        if touch != s.last_touch:
            if s.last_touch is not None: s.touch_moves += 1
            s.last_touch = touch
        for l in s.lanes.values(): l.want(fav, px, t_ms)
    def on_msg(s, d, recv_ms):
        et = d.get("event_type"); aid = d.get("asset_id")
        ts = d.get("timestamp")
        if ts: 
            try: s.lat_samples.append(recv_ms - float(ts))
            except ValueError: pass
        if et == "book" and aid == s.toks["up"]:
            s.book.snapshot(d); s.first_book = s.first_book or recv_ms; s.steer(recv_ms)
        elif et == "price_change":
            for pc in d.get("price_changes", []):
                if pc.get("asset_id") != s.toks["up"]: continue
                px, size, side = float(pc["price"]), float(pc["size"]), pc["side"]
                s.book.change(px, size, side)
                for l in s.lanes.values(): l.on_level("bid" if side == "BUY" else "ask", px, size)
            s.steer(recv_ms)
        elif et == "last_trade_price" and aid in (s.toks["up"], s.toks["down"]):
            px, qty, side = float(d["price"]), float(d["size"]), d["side"]
            # Convert to Up terms. Taker BUY Up at p / taker SELL Down at 1-p hit the Up ASK side.
            if aid == s.toks["up"]: upx = px; hit = "ask" if side == "BUY" else "bid"
            else: upx = round(1 - px, 4); hit = "bid" if side == "BUY" else "ask"
            s.prints += 1
            fav, bb, ba = s.fav()
            if fav is not None and s.t(recv_ms) < s.t_stop:
                touch_px = bb if fav == "bid" else ba
                if hit == fav and abs(upx - touch_px) < 1e-9: s.fav_flow += qty
                elif hit != fav and abs(upx - (ba if fav == "bid" else bb)) < 1e-9: s.dog_flow += qty
            for l in s.lanes.values(): l.on_print(hit, upx, qty)
    def summary(s):
        lat = sorted(s.lat_samples)
        pct = lambda p: round(lat[int(p * (len(lat) - 1))], 1) if lat else None
        return {
            "slug": s.slug, "question": s.toks.get("question"), "fav_touch_flow": round(s.fav_flow, 1),
            "dog_touch_flow": round(s.dog_flow, 1), "prints": s.prints, "touch_moves": s.touch_moves,
            "feed_lat_ms_p50": pct(0.5), "feed_lat_ms_p90": pct(0.9), "lat_samples": len(lat),
            "lanes": {str(l): {"filled_at": round(x.filled_at, 1), "filled_through": round(x.filled_through, 1), "fills": x.fills,
                               "placements": x.placements, "rejects": x.rejects, "posted_frac": round(x.posted_ms / (s.t_stop * 1000.0), 3),
                               "flow_while_posted": round(x.flow_while_posted, 1),
                               "share_at": round(x.filled_at / s.fav_flow, 4) if s.fav_flow else None,
                               "through_diag": round(x.filled_through, 1),
                               "share_while_posted": round(x.filled_at / x.flow_while_posted, 4) if x.flow_while_posted else None}
                      for l, x in s.lanes.items()},
        }

async def run(args):
    lanes = [int(x) for x in args.lanes.split(",")]
    ssl_ctx = ssl.create_default_context(cafile=CA) if os.path.exists(CA) else None
    done = 0
    out = open(args.out, "a")
    while done < args.windows:
        now = time.time(); start = int(now - now % WSEC)
        # If less than 20 s into the window, run it; otherwise wait for the next one.
        if now - start > 20: start += WSEC
        slug = f"btc-updown-5m-{start}"
        toks = None
        while toks is None:
            try: toks = fetch_tokens(slug)
            except Exception as e: print("gamma error", e, file=sys.stderr)
            if toks is None: await asyncio.sleep(3)
        wait = start - time.time()
        if wait > 0: print(f"waiting {wait:.0f}s for {slug}", flush=True); await asyncio.sleep(wait)
        w = WindowRun(slug, toks, lanes, t_stop=args.t_stop, max_inv=args.max_inv, queue_mode=args.queue_mode)
        print(f"running {slug}: {toks['question']}", flush=True)
        try:
            async with websockets.connect(WS_URL, open_timeout=20, ssl=ssl_ctx, max_size=2**23) as ws:
                await ws.send(json.dumps({"assets_ids": [toks["up"], toks["down"]], "type": "market"}))
                end_ms = (start + WSEC) * 1000
                while now_ms() < end_ms:
                    try: msg = await asyncio.wait_for(ws.recv(), timeout=5)
                    except asyncio.TimeoutError:
                        w.steer(now_ms()); continue
                    recv = now_ms()
                    data = json.loads(msg); data = data if isinstance(data, list) else [data]
                    for d in data: w.on_msg(d, recv)
        except Exception as e:
            print("ws error", repr(e), file=sys.stderr)
        rec = w.summary(); rec["queue_mode"] = args.queue_mode; rec["ended_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        out.write(json.dumps(rec) + "\n"); out.flush()
        lanes_s = " ".join(f"{k}ms={v['filled_at']:.0f}({(v['share_at'] or 0)*100:.1f}%)" for k, v in rec["lanes"].items())
        print(f"done {slug} fav_flow={rec['fav_touch_flow']:.0f} moves={rec['touch_moves']} lat_p50={rec['feed_lat_ms_p50']} | {lanes_s}", flush=True)
        done += 1

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", type=int, default=12)
    ap.add_argument("--out", default="touch_share.jsonl")
    ap.add_argument("--lanes", default="0,100,250,500,1000")
    ap.add_argument("--t_stop", type=int, default=270)
    ap.add_argument("--queue_mode", choices=["optimistic", "pessimistic"], default="optimistic", help="optimistic: cancels at our level are ahead of us; pessimistic: behind us")
    ap.add_argument("--max_inv", type=float, default=1e12, help="inventory cap per lane per window; default uncapped to measure capacity")
    asyncio.run(run(ap.parse_args()))
