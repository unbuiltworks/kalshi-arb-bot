"""External-edge signal study: loaders, panel statistics, taker and maker
simulators. Read-only; pure functions over recorded tapes.

Paths: EE_S = scratch root holding rec/, rec_nfl/, rec_tennis/, eecap/out/.
"""
import bisect
import collections
import glob
import gzip
import json
import math
import os
import random
import sys
from decimal import Decimal as D, ROUND_HALF_EVEN

S = os.environ.get("EE_S", "")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))

US_LG = {"nba", "nhl", "nfl", "cbb", "cfb", "wcbb", "ahl"}
SINGLES = {"atp", "wta", "itfme", "itfwo", "utr", "atpcq", "wtacq", "daviscup"}
DOUBLES = {"atpdb", "wtadb"}
ESP = {"cs2", "dota2", "valorant", "lol"}
CATS = ("us_sports", "tennis_singles", "tennis_doubles", "esports")
HORIZONS = (5, 30, 60, 300)
DECAY = (5, 10, 15, 20, 30, 45, 60, 90, 120, 180, 300, 600)
EXT_MAX_AGE = 10.0
EXT_MAX_SPREAD = 0.05
US_MAX_SPREAD = 0.10
THETA = D("0.0695")


def league(slug):
    s = slug[4:] if slug.startswith("aec-") else slug
    return s.split("-")[0]


def cat_of(slug):
    lg = league(slug)
    if lg in US_LG:
        return "us_sports"
    if lg in SINGLES:
        return "tennis_singles"
    if lg in DOUBLES:
        return "tennis_doubles"
    if lg in ESP:
        return "esports"
    return None


def event_of(slug):
    return slug[4:] if slug.startswith("aec-") else slug


def _f(x):
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


# ----------------------------------------------------------------- fees
def fee_charge(price, contracts, theta=THETA):
    raw = theta * D(str(round(contracts, 4))) * D(str(round(price, 4))) * (1 - D(str(round(price, 4))))
    return float(raw.quantize(D("0.01"), rounding=ROUND_HALF_EVEN))


def clip_for(price, mode):
    if mode == "small":
        return 0.2
    return round(min(2.0, 1.0 / max(price, 0.01)), 2)


# ----------------------------------------------------------------- samples
class Sample:
    __slots__ = ("t", "b", "a", "bq", "aq", "bl", "al", "sh", "F", "Fi", "Fk")

    @property
    def m(self):
        return (self.a + self.b) / 2


def _ext(bid, ask):
    bid, ask = _f(bid), _f(ask)
    if bid is None or ask is None or not (0 < bid < ask < 1) or ask - bid > EXT_MAX_SPREAD + 1e-9:
        return None
    return (bid + ask) / 2


def _finish(sm, fi, fk):
    sm.Fi, sm.Fk = fi, fk
    xs = [x for x in (fi, fk) if x is not None]
    sm.F = sum(xs) / len(xs) if xs else None
    return sm


def _mk(t, bl, al, sh):
    if not bl or not al:
        return None
    b, a = bl[0][0], al[0][0]
    if not (0 < b < a < 1) or a - b > US_MAX_SPREAD + 1e-9:
        return None
    sm = Sample()
    sm.t, sm.b, sm.a, sm.bq, sm.aq, sm.bl, sm.al, sm.sh = t, b, a, bl[0][1], al[0][1], bl, al, _f(sh)
    return sm


def _lv(x):
    out = []
    for p, q in x or []:
        p, q = _f(p), _f(q)
        if p is not None and q is not None:
            out.append((round(p, 4), q))
    return out


def load_fit():
    """{slug: [Sample]} from the 28-29 Nov tapes (FIT)."""
    out = collections.defaultdict(list)
    files = sorted(glob.glob(os.path.join(S, "rec", "cross_venue_*.jsonl"))) + \
        sorted(glob.glob(os.path.join(S, "rec_nfl", "nfl_*.jsonl"))) + \
        sorted(glob.glob(os.path.join(S, "rec_tennis", "frames", "tri_20261129T1*.jsonl")))
    seen = set()
    for fn in files:
        for line in open(fn):
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or "slug" not in d or d.get("tu") is None:
                continue
            if d.get("us") not in (None, "MARKET_STATE_OPEN"):
                continue
            slug = d["slug"]
            if not slug.startswith("aec-"):
                slug = "aec-" + slug
            if cat_of(slug) is None:
                continue
            key = (slug, d["tu"])
            if key in seen:
                continue
            seen.add(key)
            bl = _lv(d.get("ub3")) or ([(d["ub"], d.get("ubq") or 0)] if d.get("ub") else [])
            al = _lv(d.get("ua3")) or ([(d["ua"], d.get("uaq") or 0)] if d.get("ua") else [])
            sm = _mk(float(d["tu"]), bl, al, d.get("ush"))
            if sm is None:
                out[slug].append(None)   # keeps the time structure: an unusable sample
                continue
            fi = fk = None
            if d.get("ti") is not None and abs(float(d["tu"]) - float(d["ti"])) <= EXT_MAX_AGE:
                fi = _ext(d.get("ib"), d.get("ia"))
            if d.get("tk") is not None and abs(float(d["tu"]) - float(d["tk"])) <= EXT_MAX_AGE:
                fk = _ext(d.get("kb"), d.get("ka"))
            out[slug].append(_finish(sm, fi, fk))
    return {s: sorted([x for x in v if x is not None], key=lambda z: z.t) for s, v in out.items()}


def gz_lines(fn):
    """Lines of a gzip file, tolerant of truncated members (a killed writer)
    and of several members concatenated."""
    import zlib
    raw = open(fn, "rb").read()
    offs = []
    i = raw.find(b"\x1f\x8b\x08")
    while i >= 0:
        offs.append(i)
        i = raw.find(b"\x1f\x8b\x08", i + 3)
    buf = b""
    done_to = 0
    for k, o in enumerate(offs):
        if o < done_to:
            continue
        dec = zlib.decompressobj(31)
        try:
            buf += dec.decompress(raw[o:])
            done_to = len(raw) - len(dec.unused_data) if dec.eof else len(raw)
        except zlib.error:
            # truncated / corrupt member: keep what decoded before the error
            dec2 = zlib.decompressobj(31)
            end = offs[k + 1] if k + 1 < len(offs) else len(raw)
            try:
                buf += dec2.decompress(raw[o:end])
            except zlib.error:
                pass
            done_to = end
        buf += b"\n"
    for line in buf.decode("utf-8", "replace").split("\n"):
        if line:
            yield line


def load_test(cap_dir=None):
    """{slug: [Sample]} from the 2 Dec capture (TEST): PMUS slot samples
    joined to the latest intl/Kalshi quote at or before each (<= 10 s)."""
    cap_dir = cap_dir or os.path.join(S, "eecap", "out")
    U = collections.defaultdict(list)
    I = collections.defaultdict(list)
    K = collections.defaultdict(list)
    for fn in sorted(glob.glob(os.path.join(cap_dir, "ee_*.jsonl.gz"))):
        if True:
            for line in gz_lines(fn):
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                k = d.get("k")
                if k == "U":
                    U[d["s"]].append(d)
                elif k == "I":
                    bid = d["ib"][0][0] if d.get("ib") else None
                    ask = d["ia"][0][0] if d.get("ia") else None
                    I[d["s"]].append((d["t"], _ext(bid, ask)))
                elif k == "K":
                    K[d["s"]].append((d["t"], _ext(d.get("kb"), d.get("ka"))))
    out = {}
    for slug, rows in U.items():
        if cat_of(slug) is None:
            continue
        it = sorted(I.get(slug, []))
        kt = sorted(K.get(slug, []))
        its = [x[0] for x in it]
        kts = [x[0] for x in kt]
        res = []
        for d in sorted(rows, key=lambda r: r["t"]):
            if d.get("us") not in (None, "MARKET_STATE_OPEN"):
                continue
            sm = _mk(d["t"], _lv(d.get("ub")), _lv(d.get("ua")), d.get("ush"))
            if sm is None:
                continue
            fi = fk = None
            j = bisect.bisect_right(its, d["t"]) - 1
            if j >= 0 and d["t"] - its[j] <= EXT_MAX_AGE:
                fi = it[j][1]
            j = bisect.bisect_right(kts, d["t"]) - 1
            if j >= 0 and d["t"] - kts[j] <= EXT_MAX_AGE:
                fk = kt[j][1]
            res.append(_finish(sm, fi, fk))
        if res:
            out[slug] = res
    return out


def segments(samples, max_gap=30.0):
    """Split a market's samples into contiguous runs (gap <= max_gap)."""
    segs, cur = [], []
    for s in samples:
        if cur and s.t - cur[-1].t > max_gap:
            segs.append(cur)
            cur = []
        cur.append(s)
    if cur:
        segs.append(cur)
    return segs


def at_or_after(seg, ts, t, h):
    """Index of the first sample at or after t+h, within max(10, 0.5h)."""
    j = bisect.bisect_left(ts, t + h)
    if j >= len(seg) or seg[j].t - (t + h) > max(10.0, 0.5 * h):
        return None
    return j


def market_hours(data):
    tot = collections.Counter()
    for slug, v in data.items():
        for seg in segments(v):
            tot[slug] += (seg[-1].t - seg[0].t) / 3600.0
    return tot


def resolved_in_tape(samples):
    if not samples:
        return None
    m = samples[-1].m
    return 1.0 if m >= 0.97 else 0.0 if m <= 0.03 else None


# ----------------------------------------------------------------- bootstrap
import numpy as np

NBOOT = 2000


def _weights(n_groups, seed=7):
    rng = np.random.default_rng(seed)
    return rng.multinomial(n_groups, [1.0 / n_groups] * n_groups, size=NBOOT).astype(float)


def boot_sums(rows, fn, seed=7, q=(0.05, 0.95)):
    """rows: per-event vectors of additive sums (n_events x k). fn maps a
    (B x k) array of resampled totals to a (B,) statistic. Event-cluster
    percentile bootstrap, vectorised."""
    rows = np.asarray(rows, dtype=float)
    if rows.ndim != 2 or rows.shape[0] < 3:
        return None
    W = _weights(rows.shape[0], seed)
    with np.errstate(all="ignore"):
        v = fn(W @ rows)
    v = v[np.isfinite(v)]
    if len(v) < NBOOT * 0.5:
        return None
    return (float(np.quantile(v, q[0])), float(np.quantile(v, q[1])))


def _slope_from(T):
    n, sx, sy, sxx, sxy = T[:, 0], T[:, 1], T[:, 2], T[:, 3], T[:, 4]
    return (sxy - sx * sy / n) / (sxx - sx * sx / n)


def _ols_rows(groups):
    out = []
    for g in groups.values():
        if not g:
            continue
        a = np.asarray(g, dtype=float)
        x, y = a[:, 0], a[:, 1]
        out.append([len(a), x.sum(), y.sum(), (x * x).sum(), (x * y).sum()])
    return out


def ols(pts):
    if len(pts) < 5:
        return None
    a = np.asarray(pts, dtype=float)
    x, y = a[:, 0], a[:, 1]
    vx = ((x - x.mean()) ** 2).sum()
    if vx < 1e-12:
        return None
    return float(((x - x.mean()) * (y - y.mean())).sum() / vx)


def corr(pts):
    if len(pts) < 5:
        return None
    a = np.asarray(pts, dtype=float)
    if a[:, 0].std() == 0 or a[:, 1].std() == 0:
        return None
    return float(np.corrcoef(a[:, 0], a[:, 1])[0, 1])


def boot(groups, stat, n=None, seed=7, q=(0.05, 0.95)):
    """Generic (slow) group bootstrap, kept for small sets."""
    keys = sorted(groups)
    if len(keys) < 3:
        return None
    rng = random.Random(seed)
    vals = []
    for _ in range(500):
        smp = [groups[keys[rng.randrange(len(keys))]] for _ in keys]
        v = stat(smp)
        if v is not None:
            vals.append(v)
    if len(vals) < 250:
        return None
    vals.sort()
    return (vals[int(q[0] * len(vals))], vals[min(len(vals) - 1, int(q[1] * len(vals)))])


def flat(groups):
    return [x for g in groups for x in g]


def mean(xs):
    return sum(xs) / len(xs) if xs else None


# ----------------------------------------------------------------- panel
def panel_points(data, h, src="F", settle=None):
    """{event: [(E, dm)]} for the unconditional panel at horizon h
    (h='settle' uses settle[slug] - m)."""
    g = collections.defaultdict(list)
    for slug, v in data.items():
        ev = event_of(slug)
        for seg in segments(v):
            ts = [s.t for s in seg]
            for i, s in enumerate(seg):
                F = getattr(s, src)
                if F is None:
                    continue
                if h == "settle":
                    y = (settle or {}).get(slug)
                    if y is None:
                        continue
                    g[ev].append((F - s.m, y - s.m))
                    continue
                j = at_or_after(seg, ts, s.t, h)
                if j is None:
                    continue
                g[ev].append((F - s.m, seg[j].m - s.m))
    return g


def panel_summary(g):
    pts = flat(g.values())
    if len(pts) < 5:
        return None
    sl = ols(pts)
    c = corr(pts)
    big = [(x, y) for x, y in pts if abs(x) >= 0.01 and y != 0]
    hit = mean([1.0 if (x > 0) == (y > 0) else 0.0 for x, y in big]) if big else None
    ci = boot_sums(_ols_rows(g), _slope_from)
    return {"n": len(pts), "events": len(g), "slope": sl, "ci": ci, "corr": c, "hit": hit, "n_hit": len(big)}


def bins(g, edges=(-1, -0.05, -0.03, -0.02, -0.01, -0.005, 0.005, 0.01, 0.02, 0.03, 0.05, 1)):
    pts = flat(g.values())
    out = []
    for lo, hi in zip(edges, edges[1:]):
        sel = [(x, y) for x, y in pts if lo <= x < hi]
        if not sel:
            out.append((lo, hi, 0, None, None))
            continue
        mx = mean([x for x, _ in sel])
        my = mean([y for _, y in sel])
        out.append((lo, hi, len(sel), mx, my))
    return out


# ----------------------------------------------------------------- taker
def _exec_index(seg, ts, i, lat):
    if lat == 0:
        return i
    if lat == "next":
        return i + 1 if i + 1 < len(seg) and seg[i + 1].t - seg[i].t <= 15 else None
    j = bisect.bisect_left(ts, seg[i].t + lat)
    if j >= len(seg) or seg[j].t - seg[i].t > lat + 10:
        return None
    return j


def taker_sim(data, theta, H, lat=0, clipmode="cap", src="F", settle=None, fee_theta=THETA,
              rebate=0.0, exit_mode="mid"):
    """One position at a time per market. Returns {event: [trade dict]}.
    Entry when the fee-adjusted side edge >= theta; IOC limit at the signal
    touch, executed at latency lat (0, 'next', or seconds); exit at H
    (seconds or 'settle'): exit_mode 'mid' (mark), 'touch' (cross back,
    paying the taker fee) or settlement."""
    trades = collections.defaultdict(list)
    for slug, v in data.items():
        ev = event_of(slug)
        y = (settle or {}).get(slug)
        for seg in segments(v):
            ts = [s.t for s in seg]
            busy_until = -1.0
            for i, s in enumerate(seg):
                if s.t < busy_until:
                    continue
                F = getattr(s, src)
                if F is None:
                    continue
                cy = clip_for(s.a, clipmode)
                cn = clip_for(1 - s.b, clipmode)
                ey = F - s.a - fee_charge(s.a, cy, fee_theta) / cy
                en = s.b - F - fee_charge(1 - s.b, cn, fee_theta) / cn
                side = "Y" if ey >= en else "N"
                e = max(ey, en)
                if e < theta:
                    continue
                j = _exec_index(seg, ts, i, lat)
                if j is None:
                    continue
                x = seg[j]
                if side == "Y":
                    if x.a > s.a + 1e-9:
                        continue               # moved away: IOC limit misses
                    px, avail = x.a, x.aq
                else:
                    if x.b < s.b - 1e-9:
                        continue
                    px, avail = 1 - x.b, x.bq
                c = min(clip_for(px, clipmode), avail if avail else 0)
                if c <= 0:
                    continue
                fee_in = fee_charge(px, c, fee_theta)
                if H == "settle":
                    if y is None:
                        continue
                    val = y if side == "Y" else 1 - y
                    fee_out = 0.0
                    t_exit = seg[-1].t
                else:
                    k = at_or_after(seg, ts, x.t, H)
                    if k is None:
                        continue
                    z = seg[k]
                    t_exit = z.t
                    if exit_mode == "mid":
                        val = z.m if side == "Y" else 1 - z.m
                        fee_out = 0.0
                    else:
                        val = z.b if side == "Y" else 1 - z.a
                        fee_out = fee_charge(val, c, fee_theta)
                fees = fee_in + fee_out
                net = (val - px) * c - fees * (1 - rebate)
                trades[ev].append({"slug": slug, "t": x.t, "side": side, "px": px, "c": c, "edge": e,
                                   "gross": (val - px) * c, "fees": fees, "net": net})
                busy_until = t_exit
    return trades


def trade_summary(tr, hours):
    allt = flat(tr.values())
    if not allt:
        return {"n": 0}
    net = sum(t["net"] for t in allt)
    ct = sum(t["c"] for t in allt)
    pc = net / ct
    rows = [[sum(t["net"] for t in v), sum(t["c"] for t in v)] for v in tr.values() if v]
    ci = boot_sums(rows, lambda T: T[:, 0] / T[:, 1])
    win = mean([1.0 if t["net"] > 0 else 0.0 for t in allt])
    return {"n": len(allt), "events": len(tr), "contracts": ct, "net": net, "per_ct": pc, "ci_per_ct": ci,
            "gross_per_ct": sum(t["gross"] for t in allt) / ct, "fees_per_ct": sum(t["fees"] for t in allt) / ct,
            "per_hour": net / hours if hours else None, "trades_per_hour": len(allt) / hours if hours else None,
            "win": win}


# ----------------------------------------------------------------- maker
def maker_sim(data, theta, H, behind=0, model="P", timeout=60.0, clipmode="cap", src="F", settle=None):
    """Rest one order at a time per market on the side the external fair
    favours. Returns ({event: [fill dict]}, {event: [signal dict]}).
    signal dicts carry the unconditional markout of the same price (as if
    filled at the signal) so conditional and unconditional can be compared."""
    fills = collections.defaultdict(list)
    sigs = collections.defaultdict(list)
    for slug, v in data.items():
        ev = event_of(slug)
        y = (settle or {}).get(slug)
        for seg in segments(v):
            ts = [s.t for s in seg]
            i = 0
            n = len(seg)
            while i < n:
                s = seg[i]
                F = getattr(s, src)
                if F is None:
                    i += 1
                    continue
                ey = F - (s.b - behind * 0.01)
                en = (s.a + behind * 0.01) - F
                if max(ey, en) < theta:
                    i += 1
                    continue
                side = "Y" if ey >= en else "N"
                if side == "Y":
                    pxy = round(s.b - behind * 0.01, 2)
                    q = dict(s.bl).get(pxy, 0.0) if behind else s.bq
                else:
                    pxy = round(s.a + behind * 0.01, 2)
                    q = dict(s.al).get(pxy, 0.0) if behind else s.aq
                if not (0 < pxy < 1):
                    i += 1
                    continue
                c = clip_for(pxy if side == "Y" else 1 - pxy, clipmode)
                # unconditional markout of this price from the signal time
                um = {}
                for h in HORIZONS:
                    j = at_or_after(seg, ts, s.t, h)
                    if j is not None:
                        mm = seg[j].m
                        um[h] = (mm - pxy) if side == "Y" else (pxy - mm)
                sigs[ev].append({"side": side, "edge": max(ey, en), "um": um})
                # walk forward
                dep = 0.0
                prev = s
                filled_at = None
                j = i + 1
                while j < n and seg[j].t - s.t <= timeout:
                    z = seg[j]
                    if side == "Y":
                        through = z.a <= pxy + 1e-9 or z.b < pxy - 1e-9
                        lvl_now = dict(z.bl).get(pxy)
                        lvl_prev = dict(prev.bl).get(pxy)
                    else:
                        through = z.b >= pxy - 1e-9 or z.a > pxy + 1e-9
                        lvl_now = dict(z.al).get(pxy)
                        lvl_prev = dict(prev.al).get(pxy)
                    if through:
                        filled_at = j
                        break
                    if model == "O" and lvl_now is not None and lvl_prev is not None and \
                            z.sh is not None and prev.sh is not None:
                        dsh = max(0.0, z.sh - prev.sh)
                        dq = max(0.0, lvl_prev - lvl_now)
                        dep += min(dq, dsh)
                        if dep >= q + c:
                            filled_at = j
                            break
                    Fz = getattr(z, src)
                    if Fz is not None:
                        e_now = (Fz - pxy) if side == "Y" else (pxy - Fz)
                        if e_now < 0:
                            break                 # cancel: edge gone
                    prev = z
                    j += 1
                if filled_at is None:
                    i = j if j > i else i + 1
                    continue
                z = seg[filled_at]
                mk = {}
                for h in HORIZONS:
                    k = at_or_after(seg, ts, z.t, h)
                    if k is not None:
                        mm = seg[k].m
                        mk[h] = (mm - pxy) if side == "Y" else (pxy - mm)
                st = None
                if y is not None:
                    st = (y - pxy) if side == "Y" else (pxy - y)
                # exit economics at H
                if H == "settle":
                    val = st
                    t_exit = seg[-1].t
                else:
                    k = at_or_after(seg, ts, z.t, H)
                    val = None
                    t_exit = z.t + H
                    if k is not None:
                        w = seg[k]
                        if side == "Y":
                            val = (w.b - pxy) - fee_charge(w.b, c) / c   # cross back at bid
                        else:
                            val = (pxy - w.a) - fee_charge(1 - w.a, c) / c
                fills[ev].append({"slug": slug, "t": z.t, "side": side, "px": pxy, "c": c, "edge": max(ey, en),
                                  "mk": mk, "st": st, "net_pc": val, "wait": z.t - s.t})
                k2 = bisect.bisect_left(ts, t_exit)
                i = max(k2, filled_at + 1)
    return fills, sigs


# ----------------------------------------------------------------- reward-led cost
def maker_uncond(data, behind=0, model="P", timeout=60.0, settle=None, horizons=(30, 300)):
    """Quote WITHOUT any edge signal: one resting buy on EACH side (YES bid at
    b - behind tick; NO bid = YES ask at a + behind tick), re-placed after a
    fill or a timeout. Returns {event: [fill]} with markouts per contract
    (side mid h s after the fill minus the fill price) and settlement."""
    fills = collections.defaultdict(list)
    for slug, v in data.items():
        ev = event_of(slug)
        y = (settle or {}).get(slug)
        for seg in segments(v):
            ts = [s.t for s in seg]
            n = len(seg)
            for side in ("Y", "N"):
                i = 0
                while i < n:
                    s = seg[i]
                    if side == "Y":
                        pxy = round(s.b - behind * 0.01, 2)
                        q = dict(s.bl).get(pxy, 0.0) if behind else s.bq
                    else:
                        pxy = round(s.a + behind * 0.01, 2)
                        q = dict(s.al).get(pxy, 0.0) if behind else s.aq
                    if not (0 < pxy < 1):
                        i += 1
                        continue
                    c = clip_for(pxy if side == "Y" else 1 - pxy, "cap")
                    dep, prev, got = 0.0, s, None
                    j = i + 1
                    while j < n and seg[j].t - s.t <= timeout:
                        z = seg[j]
                        if side == "Y":
                            through = z.a <= pxy + 1e-9 or z.b < pxy - 1e-9
                            ln, lp = dict(z.bl).get(pxy), dict(prev.bl).get(pxy)
                        else:
                            through = z.b >= pxy - 1e-9 or z.a > pxy + 1e-9
                            ln, lp = dict(z.al).get(pxy), dict(prev.al).get(pxy)
                        if through:
                            got = j
                            break
                        if model == "O" and ln is not None and lp is not None and \
                                z.sh is not None and prev.sh is not None:
                            dep += min(max(0.0, lp - ln), max(0.0, z.sh - prev.sh))
                            if dep >= q + c:
                                got = j
                                break
                        prev = z
                        j += 1
                    if got is None:
                        i = max(j, i + 1)
                        continue
                    z = seg[got]
                    mk = {}
                    for h in horizons:
                        k = at_or_after(seg, ts, z.t, h)
                        if k is not None:
                            mm = seg[k].m
                            mk[h] = (mm - pxy) if side == "Y" else (pxy - mm)
                    st = None if y is None else ((y - pxy) if side == "Y" else (pxy - y))
                    F = s.F
                    fills[ev].append({"slug": slug, "t": z.t, "side": side, "px": pxy, "c": c, "mk": mk,
                                      "st": st, "edge_at_post": None if F is None else
                                      ((F - pxy) if side == "Y" else (pxy - F))})
                    i = got + 1
    return fills


def fill_markout_summary(fills, key, hours):
    """Contract-weighted mean of a markout key (30/300/'st') per contract
    with an event-cluster CI; fills per hour."""
    rows = []
    for v in fills.values():
        vv = [f for f in v if (f["st"] if key == "st" else f["mk"].get(key)) is not None]
        if vv:
            rows.append([sum((f["st"] if key == "st" else f["mk"][key]) * f["c"] for f in vv),
                         sum(f["c"] for f in vv), len(vv)])
    if not rows:
        return {"n": 0}
    T = np.asarray(rows)
    return {"n": int(T[:, 2].sum()), "events": len(rows), "per_ct": float(T[:, 0].sum() / T[:, 1].sum()),
            "ci": boot_sums(rows, lambda X: X[:, 0] / X[:, 1]),
            "fills_per_hour": float(T[:, 2].sum() / hours) if hours else None}


# ----------------------------------------------------------------- exit choice
def _flip(s):
    z = Sample()
    z.t, z.b, z.a, z.bq, z.aq = s.t, round(1 - s.a, 4), round(1 - s.b, 4), s.aq, s.bq
    z.bl = [(round(1 - p, 4), q) for p, q in s.al]
    z.al = [(round(1 - p, 4), q) for p, q in s.bl]
    z.sh = s.sh
    z.F = None if s.F is None else 1 - s.F
    z.Fi = z.Fk = None
    return z


def exit_ev(data, settle=None, lat=0, H=300, timeout=60.0, rebate=0.0, fee_theta=THETA):
    """For a hypothetical LONG position of one side held at each sample
    (both YES and NO, via flipping), the value per contract of
      TAKER  : sell now at the bid (after latency lat), pay the taker fee
      MAKER  : post at the ask; filled if the level clears within timeout,
               else taker exit at timeout
      HOLD_H : taker exit after H s
      HOLD_S : hold to settlement (no fee)
    keyed by remaining edge r = F - mid of the held side.
    Returns {event: [(r, taker, maker, hold_h, hold_s)]}."""
    out = collections.defaultdict(list)
    for slug, v in data.items():
        ev = event_of(slug)
        y0 = (settle or {}).get(slug)
        for flip in (False, True):
            vv = [_flip(s) for s in v] if flip else v
            y = None if y0 is None else (1 - y0 if flip else y0)
            for seg in segments(vv):
                ts = [s.t for s in seg]
                n = len(seg)
                for i in range(0, n, 2):           # every other sample: halves the work
                    s = seg[i]
                    if s.F is None:
                        continue
                    r = s.F - s.m
                    c = clip_for(s.b, "cap")

                    def tk(z):
                        return z.b - fee_charge(z.b, c, fee_theta) * (1 - rebate) / c
                    j = _exec_index(seg, ts, i, lat)
                    if j is None:
                        continue
                    taker = tk(seg[j])
                    # maker exit at the touch ask
                    px = s.a
                    maker = None
                    k = i + 1
                    while k < n and seg[k].t - s.t <= timeout:
                        z = seg[k]
                        if z.b >= px - 1e-9 or z.a > px + 1e-9:
                            maker = px
                            break
                        k += 1
                    if maker is None:
                        if k >= n:
                            continue
                        maker = tk(seg[k])
                    kh = at_or_after(seg, ts, s.t, H)
                    hold_h = tk(seg[kh]) if kh is not None else None
                    out[ev].append((r, taker, maker, hold_h, y))
    return out


def exit_table(g, edges=(-1, -0.03, -0.02, -0.01, -0.005, 0.005, 0.01, 0.02, 0.03, 1)):
    """Per remaining-edge bin: mean (maker - taker), (hold_H - taker),
    (hold_settle - taker) with event-cluster CIs."""
    res = []
    for lo, hi in zip(edges, edges[1:]):
        row = {"lo": lo, "hi": hi}
        for name, idx in (("maker", 2), ("hold_h", 3), ("hold_s", 4)):
            rows = []
            for v in g.values():
                d = [x[idx] - x[1] for x in v if lo <= x[0] < hi and x[idx] is not None]
                if d:
                    rows.append([sum(d), len(d)])
            if not rows:
                row[name] = None
                continue
            T = np.asarray(rows)
            row[name] = {"n": int(T[:, 1].sum()), "ev": len(rows), "mean": float(T[:, 0].sum() / T[:, 1].sum()),
                         "ci": boot_sums(rows, lambda X: X[:, 0] / X[:, 1])}
        res.append(row)
    return res
