"""Synthetic PMData-schema tape (l2 + trades) for tests and the offline smoke run. NOT market data.

An event-driven single-book simulation of one BTC5m-like market: a latent fair probability follows a logit
random walk; liquidity providers add near the fair value and cancel stale levels; takers trade against the
touch (direction tilted by fair vs mid). Every book change emits a full-book L2 row (PMUS sends the complete
book on every change); every trade emits a trade row with maker/taker side and intent in long-outcome terms.

Optional faults (inject=True) exercise the adapter's reporting: PREOPEN rows before the window, an EXPIRED row
at the end, one crossed and one locked row, one one-sided row, one off-tick price, one negative receive lag
and one exchange-time reversal.
"""
import math
import numpy as np
import pandas as pd

NS = 1_000_000_000
TICK = 0.01


def _row(slug, ts, lts, bids, asks, state):
    bp = sorted(bids, reverse=True)
    ap = sorted(asks)
    return dict(market_slug=slug, timestamp=pd.Timestamp(ts, unit='ns', tz='UTC'),
                local_timestamp=pd.Timestamp(lts, unit='ns', tz='UTC'), event_type='marketData',
                bid_prices=[round(p, 4) for p in bp], bid_sizes=[round(bids[p], 2) for p in bp],
                offer_prices=[round(p, 4) for p in ap], offer_sizes=[round(asks[p], 2) for p in ap], state=state)


def window(slug='cpc-btc-updown-5m-2026-11-10-1200z', seed=0, p0=0.5, vol=0.09, rate_hz=12.0,
           pre_s=60.0, dur_s=300.0, inject=False, lag_ms=2.0):
    """-> (l2 DataFrame, trades DataFrame, info dict with settle_up, start_ns)."""
    rng = np.random.default_rng(seed)
    hhmm = slug[-5:-1]
    day = slug[-16:-6]
    start_ns = pd.Timestamp('%sT%s:%s:00Z' % (day, hhmm[:2], hhmm[2:])).value
    t = start_ns - int(pre_s * NS)
    end = start_ns + int(dur_s * NS)
    x = math.log(p0 / (1 - p0))
    bids, asks = {}, {}
    L, T = [], []
    tid = 0

    def fair():
        return 1 / (1 + math.exp(-x))

    def tk(p):
        return round(min(0.99, max(0.01, round(p / TICK) * TICK)), 2)

    def lag():
        return int(rng.exponential(lag_ms) * 1e6) + 200_000

    def seed_book():
        fv = fair()
        for k in range(1, 6):
            b, a = tk(fv - k * TICK), tk(fv + k * TICK)
            if b < a and (not asks or b < min(asks)) and (not bids or a > max(bids)):
                bids[b] = bids.get(b, 0) + float(rng.uniform(20, 300))
                asks[a] = asks.get(a, 0) + float(rng.uniform(20, 300))

    if inject:
        for i in range(3):
            L.append(_row(slug, t + i * NS, t + i * NS + lag(), {}, {}, 'MARKET_STATE_PREOPEN'))
        t += 3 * NS
    seed_book()
    L.append(_row(slug, t, t + lag(), bids, asks, 'MARKET_STATE_OPEN'))
    n = 0
    while t < end:
        t += int(rng.exponential(1.0 / rate_hz) * NS) + 1
        x += rng.normal(0, vol * math.sqrt(1.0 / rate_hz))
        fv = fair()
        u = rng.random()
        bb = max(bids) if bids else None
        ba = min(asks) if asks else None
        mid = (bb + ba) / 2 if bb is not None and ba is not None else fv
        if u < 0.28 and bb is not None and ba is not None:
            buy = rng.random() < 1 / (1 + math.exp(-(fv - mid) * 60))
            qty = float(np.round(rng.lognormal(2.0, 1.2), 2)) + 0.01
            book = asks if buy else bids
            while qty > 1e-9 and book:
                p = min(book) if buy else max(book)
                q = min(qty, book[p])
                tid += 1
                T.append(dict(market_slug=slug, timestamp=pd.Timestamp(t, unit='ns', tz='UTC'),
                              local_timestamp=pd.Timestamp(t + lag(), unit='ns', tz='UTC'), event_type='trade',
                              price=p, quantity=round(q, 2), trade_id='t%d' % tid,
                              maker_side='ORDER_SIDE_SELL' if buy else 'ORDER_SIDE_BUY',
                              maker_intent=('ORDER_INTENT_SELL_LONG' if rng.random() < .5 else 'ORDER_INTENT_BUY_SHORT')
                              if buy else ('ORDER_INTENT_BUY_LONG' if rng.random() < .5 else 'ORDER_INTENT_SELL_SHORT'),
                              taker_side='ORDER_SIDE_BUY' if buy else 'ORDER_SIDE_SELL',
                              taker_intent=('ORDER_INTENT_BUY_LONG' if rng.random() < .5 else 'ORDER_INTENT_SELL_SHORT')
                              if buy else ('ORDER_INTENT_SELL_LONG' if rng.random() < .5 else 'ORDER_INTENT_BUY_SHORT'),
                              state='TRADE_STATE_NEW'))
                book[p] -= q
                qty -= q
                if book[p] <= 1e-9:
                    del book[p]
        elif u < 0.70:
            side_bid = rng.random() < 0.5
            k = int(rng.integers(0, 4))
            if side_bid:
                p = tk(fv - TICK * (1 + k) + (0 if rng.random() < .6 else TICK))
                if ba is not None and p >= ba:
                    p = round(ba - TICK, 2)
                if p >= 0.01:
                    bids[p] = bids.get(p, 0) + float(np.round(rng.lognormal(3.0, 1.0), 2))
            else:
                p = tk(fv + TICK * (1 + k) - (0 if rng.random() < .6 else TICK))
                if bb is not None and p <= bb:
                    p = round(bb + TICK, 2)
                if p <= 0.99:
                    asks[p] = asks.get(p, 0) + float(np.round(rng.lognormal(3.0, 1.0), 2))
        else:
            book = bids if rng.random() < 0.5 else asks
            if book:
                # cancel: stale levels (far from fair) more likely
                ps = list(book)
                w = np.array([abs(p - fv) + 0.005 for p in ps])
                p = ps[int(rng.choice(len(ps), p=w / w.sum()))]
                book[p] *= float(rng.uniform(0, 0.8))
                if book[p] < 0.5:
                    del book[p]
        if not bids or not asks:
            seed_book()
        n += 1
        L.append(_row(slug, t, t + lag(), bids, asks, 'MARKET_STATE_OPEN'))
    settle_up = fair() > 0.5
    if inject:
        L.append(_row(slug, end + NS, end + NS + lag(), {}, {}, 'MARKET_STATE_EXPIRED'))
        i = len(L) // 3
        r = dict(L[i])
        r['bid_prices'] = [r['offer_prices'][0] + TICK] + r['bid_prices']   # crossed
        r['bid_sizes'] = [5.0] + r['bid_sizes']
        L[i] = r
        r = dict(L[i + 7])
        r['bid_prices'] = [r['offer_prices'][0]] + [p for p in r['bid_prices'] if p < r['offer_prices'][0]]
        r['bid_sizes'] = [5.0] + r['bid_sizes'][len(r['bid_sizes']) - len(r['bid_prices']) + 1:]
        L[i + 7] = r                                                          # locked
        r = dict(L[i + 13])
        r['offer_prices'], r['offer_sizes'] = [], []
        L[i + 13] = r                                                         # one-sided
        r = dict(L[i + 19])
        r['bid_prices'] = [round(r['bid_prices'][0] - 0.005, 4)] + r['bid_prices'][1:]
        L[i + 19] = r                                                         # off-tick (valid order kept)
        r = dict(L[i + 23])
        r['local_timestamp'] = r['timestamp'] - pd.Timedelta(milliseconds=1)
        L[i + 23] = r                                                         # negative receive lag
        r = dict(L[i + 29])
        r['timestamp'] = L[i + 28]['timestamp'] - pd.Timedelta(microseconds=5)
        L[i + 29] = r                                                         # exchange-time reversal
    l2 = pd.DataFrame(L)
    tr = pd.DataFrame(T) if T else pd.DataFrame(columns=['market_slug', 'timestamp', 'local_timestamp',
                                                          'event_type', 'price', 'quantity', 'trade_id',
                                                          'maker_side', 'maker_intent', 'taker_side',
                                                          'taker_intent', 'state'])
    return l2, tr, dict(settle_up=settle_up, start_ns=start_ns, final_fair=fair(), rows=len(L), trades=len(T))


def day(date='2026-11-10', n=4, seed=0, **kw):
    """n synthetic windows on one UTC date -> list of (slug, l2, trades, info)."""
    out = []
    for i in range(n):
        hh, mm = divmod(12 * 60 + 5 * i, 60)
        slug = 'cpc-btc-updown-5m-%s-%02d%02dz' % (date, hh, mm)
        rng = np.random.default_rng(seed * 1000 + i)
        l2, tr, info = window(slug, seed=seed * 1000 + i, p0=float(rng.uniform(0.3, 0.7)), **kw)
        out.append((slug, l2, tr, info))
    return out
