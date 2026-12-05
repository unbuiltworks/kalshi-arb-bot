"""Intl-lead short-duration study: market preparation and the round-trip simulator.
Implements reports/evidence/intl_lead_20261205/PREREGISTRATION.md.
HYPOTHETICAL tape replay throughout; never realized P&L.
"""
import bisect
import os
import statistics as st
import sys
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
import il_data as L  # noqa: E402
from src import pmus_fees as FEES  # noqa: E402

G = L.G
EPS = 1e-9
OPEN = L.OPEN
MAX_AGE, MAX_SPR = 10.0, 0.05
SIDES = ("YES", "NO")
ENGINE_US = ("nba", "nfl", "nhl", "mlb", "cfb", "cbb", "wnba")
ENGINE_TEN = ("atp", "wta", "itfme", "itfwo")


# ------------------------------------------------------------------ fees
_FEE = {}


def fee(fills, theta):
    """Per-order taker charge: src/pmus_fees.taker_fee_order, banker's-rounded per fill."""
    if not fills:
        return 0.0
    key = (tuple((round(p, 6), round(q, 6)) for p, q in fills), theta)
    v = _FEE.get(key)
    if v is None:
        ch = FEES.taker_fee_order([(D(str(round(p, 6))), D(str(round(q, 6)))) for p, q in fills],
                                  theta=D(str(theta)))
        v = float(sum(ch, D(0)))
        _FEE[key] = v
    return v


# ------------------------------------------------------------------ preparation
def _tick(rows):
    ps = set()
    for r in rows[:: max(1, len(rows) // 400)]:
        for p, _q in r["bids"] + r["asks"]:
            ps.add(round(p, 6))
    for tk in (0.01, 0.005, 0.0025, 0.001):
        if all(abs(p / tk - round(p / tk)) < 1e-6 for p in ps):
            return tk
    return 0.001


def _sane(r):
    return r["state"] == OPEN and bool(r["bids"]) and bool(r["asks"]) and r["bids"][0][0] < r["asks"][0][0]


def prepare(data, settle, latmax=15.0):
    """-> (markets list, dropped dict, boundary time)."""
    mk, dropped = [], {"few_fair": [], "mapping_guard": [], "no_settle": []}
    for tag, mm in data.items():
        for slug, rows in mm.items():
            fr = sorted({(r["fair_t"], r["fair_yes"]) for r in rows
                         if r["fair_yes"] is not None and r["fair_spr"] is not None
                         and r["fair_spr"] <= MAX_SPR + EPS})
            frt = [x[0] for x in fr]
            frv = [x[1] for x in fr]
            frsp = {(r["fair_t"], r["fair_yes"]): r["fair_spr"] for r in rows if r["fair_yes"] is not None}
            frs = [frsp.get(x) for x in fr]
            kr = sorted({r["kal"] for r in rows if r.get("kal")})
            okf = []
            for r in rows:
                if not _sane(r):
                    continue
                j = bisect.bisect_right(frt, r["t"]) - 1
                if j >= 0 and r["t"] - frt[j] <= MAX_AGE:
                    okf.append(abs(frv[j] - (r["bids"][0][0] + r["asks"][0][0]) / 2))
            if len(okf) < 5:
                dropped["few_fair"].append(slug)
                continue
            if st.median(okf) > 0.10:
                dropped["mapping_guard"].append(slug)
                continue
            sp = (settle.get(slug) or {}).get("settlementPx")
            if sp is None:
                dropped["no_settle"].append(slug)
                continue
            m = {"tag": tag, "slug": slug, "fam": G.family(slug), "Y": float(sp),
                 "league": G.norm_slug(slug).split("-")[1] if "-" in slug else "",
                 "tick": _tick(rows), "latmax": latmax,
                 "t": [r["t"] for r in rows], "st": [r["state"] for r in rows],
                 "ok": [_sane(r) for r in rows], "vol": [r["vol"] for r in rows],
                 "yb": [r["bids"] for r in rows], "ya": [r["asks"] for r in rows],
                 "frt": frt, "frv": frv, "frs": frs,
                 "krt": [x[0] for x in kr], "krv": [(x[1], x[2]) for x in kr], "_sv": {}}
            mk.append(m)
    allt = sorted(t for m in mk for t, ok in zip(m["t"], m["ok"]) if ok)
    boundary = allt[len(allt) // 2] if allt else 0.0
    for m in mk:
        h = [0.0, 0.0]
        prev = None
        for t, ok in zip(m["t"], m["ok"]):
            if not ok:
                continue
            if prev is not None and t - prev <= 60:
                h[0 if prev < boundary else 1] += t - prev
            prev = t
        m["sec"] = h
    return mk, dropped, boundary


# ------------------------------------------------------------------ book helpers
def book(m, i, side):
    """(bids, asks) of side at sample i, best first, side view."""
    if side == "YES":
        return m["yb"][i], m["ya"][i]
    c = m["_sv"].get(i)
    if c is None:
        c = ([(round(1 - p, 6), q) for p, q in m["ya"][i]],
             [(round(1 - p, 6), q) for p, q in m["yb"][i]])
        m["_sv"][i] = c
    return c


def other(side):
    return "NO" if side == "YES" else "YES"


def walk(levels, Q, limit=None, buy=True):
    """Walk best-first levels for up to Q shares. -> (shares, cash, fills, worst price)."""
    sh, cash, fills, worst = 0.0, 0.0, [], None
    for p, q in levels:
        if limit is not None and ((buy and p > limit + EPS) or (not buy and p < limit - EPS)):
            break
        take = min(q, Q - sh)
        if take <= EPS:
            break
        fills.append((p, take))
        sh += take
        cash += take * p
        worst = p
        if sh >= Q - EPS:
            break
    return sh, cash, fills, worst


def size_at(levels, p):
    for x, q in levels:
        if abs(x - p) < 1e-6:
            return q
    return 0.0


def dvol(m, a, b):
    va, vb = m["vol"][a], m["vol"][b]
    if va is None or vb is None:
        return 0.0
    return max(0.0, vb - va)


def buy_fill(P, A, rem, b0, b1, dV, front):
    """Fill of a resting BUY at P over one interval (side-view books b0 -> b1).
    -> (filled shares, new queue ahead A, through flag)."""
    bids0, asks0 = b0
    bids1, asks1 = b1
    if asks1 and asks1[0][0] <= P + EPS:
        return rem, 0.0, True
    bb1 = bids1[0][0] if bids1 else 0.0
    q1 = {round(p, 6): q for p, q in bids1}
    rb = above = 0.0
    for p, q in bids0:
        if p >= bb1 - EPS:
            r = max(0.0, q - q1.get(round(p, 6), 0.0))
            rb += r
            if p > P + EPS:
                above += r
    if front:
        s = min(dV, rb)
    else:
        ba1 = asks1[0][0] if asks1 else 1.0
        qa1 = {round(p, 6): q for p, q in asks1}
        ra = sum(max(0.0, q - qa1.get(round(p, 6), 0.0)) for p, q in asks0 if p <= ba1 + EPS)
        s = min(rb, max(0.0, dV - ra))
    sp = max(0.0, s - above)
    a0 = 0.0 if front else A
    fill = min(rem, max(0.0, sp - a0))
    A2 = 0.0 if front else max(0.0, A - sp)
    if size_at(bids0, P) > 0 and size_at(bids1, P) <= 0 and bb1 < P - EPS:
        A2 = 0.0
    return fill, A2, False


# ------------------------------------------------------------------ fair functions
def lookup(m, t):
    j = bisect.bisect_right(m["frt"], t) - 1
    if j < 0 or t - m["frt"][j] > MAX_AGE:
        return None
    return m["frv"][j]


def _gate(m, t, kalshi):
    """The executor's in-play fair gate (descriptive): PMUS_LIVE_FAIR band from intl
    (src/pmus_sports_live_fair.combine) as `_et_fair` accepts it: intl age <= 10 s and spread
    <= 0.06; with Kalshi as the confirming source (age <= 15 s, spread <= 0.06), disagreement
    <= 0.04; band hi - lo = 2 x (spread/2 + 0.005 + 0.001 x age + disagreement) <= 0.05."""
    j = bisect.bisect_right(m["frt"], t) - 1
    if j < 0:
        return None
    age = t - m["frt"][j]
    spr = m["frs"][j]
    if age > MAX_AGE or spr is None or spr > 0.06 + EPS:
        return None
    f = m["frv"][j]
    dis = 0.0
    if kalshi:
        k = bisect.bisect_right(m["krt"], t) - 1
        if k >= 0 and t - m["krt"][k] <= 15.0 and m["krv"][k][1] <= 0.06 + EPS:
            dis = abs(m["krv"][k][0] - f)
            if dis > 0.04 + EPS:
                return None
    if 2 * (spr / 2 + 0.005 + 0.001 * age + dis) > 0.05 + EPS:
        return None
    return f


def fair_gate_intl(m, t):
    return _gate(m, t, False)


def fair_gate_kalshi(m, t):
    return _gate(m, t, True)


def fair_own(m, t):
    return lookup(m, t)


def fair_stale(m, t):
    return lookup(m, t - 120.0)


def fair_cross(perm):
    def f(m, t):
        src = perm.get(id(m))
        return None if src is None else lookup(src, t)
    return f


# ------------------------------------------------------------------ simulator
def first_at(m, k, t):
    """First index >= k with time >= t, or None."""
    T = m["t"]
    j = bisect.bisect_left(T, t - 1e-9, lo=k)
    return j if j < len(T) else None


class Held(Exception):
    pass


def _left_open(m, k):
    s = m["st"][k]
    return s is not None and s != OPEN


def taker_exit(m, d, side, rem, c, touch_only=False):
    """Sell `rem` with IOC orders starting at decision sample d.
    -> (proceeds, fees, remaining held, end index, fills list)."""
    n = len(m["t"])
    proceeds = fees = 0.0
    e = d
    while rem > EPS:
        while d < n and not m["ok"][d]:
            if _left_open(m, d):
                return proceeds, fees, rem, d
            d += 1
        if d >= n:
            return proceeds, fees, rem, n - 1
        bids = book(m, d, side)[0]
        if touch_only:
            limit = bids[0][0]
        else:
            limit = walk(bids, rem, buy=False)[3]
        e = first_at(m, d + 1, m["t"][d] + c["Lp"])
        if e is None:
            return proceeds, fees, rem, n - 1
        if _left_open(m, e):
            return proceeds, fees, rem, e
        if m["ok"][e]:
            sh, cash, fills, _w = walk(book(m, e, side)[0], rem, limit, buy=False)
            if sh > EPS:
                proceeds += cash
                fees += fee(fills, c["fee"])
                rem -= sh
        d = e + 1
    return proceeds, fees, 0.0, e


def maker_rest(m, k0, side_buy, P, rem, c, stop_fn):
    """A resting BUY of side_buy at P, live from sample k0. stop_fn(k) -> None (keep resting)
    or the cancel delay in seconds when the cancel is decided at sample k (fills until the
    first sample at or after that delay count). -> (filled, fill times, end index, left_open)."""
    n = len(m["t"])
    front = c["queue"] == "FRONT"
    while k0 < n and not m["ok"][k0]:
        if _left_open(m, k0):
            return 0.0, [], k0, True
        k0 += 1
    if k0 >= n:
        return 0.0, [], n - 1, False
    b_prev = book(m, k0, side_buy)
    A = 0.0 if front else size_at(b_prev[0], P)
    filled, ftimes, prev = 0.0, [], k0
    eff = None
    dl = stop_fn(k0)
    if dl is not None:
        eff = m["t"][k0] + dl
    k = k0 + 1
    while k < n:
        if _left_open(m, k):
            return filled, ftimes, k, True
        if not m["ok"][k]:
            k += 1
            continue
        b1 = book(m, k, side_buy)
        f, A, _thr = buy_fill(P, A, rem - filled, b_prev, b1, dvol(m, prev, k), front)
        if f > EPS:
            filled += f
            ftimes.append((m["t"][k], f))
        prev, b_prev = k, b1
        if filled >= rem - EPS:
            return rem, ftimes, k, False
        if eff is None:
            dl = stop_fn(k)
            if dl is not None:
                eff = m["t"][k] + dl
        if eff is not None and m["t"][k] >= eff - EPS:
            return filled, ftimes, k, False
        k += 1
    return filled, ftimes, n - 1, False


def entry_signal(m, i, c, f):
    best = None
    for side in SIDES:
        fs = f if side == "YES" else 1 - f
        bids, asks = book(m, i, side)
        if not bids or not asks or bids[0][0] >= asks[0][0]:
            continue
        if c["entry"] == "T":
            sh, cash, fills, worst = walk(asks, c["Q"])
            if sh <= EPS:
                continue
            edge = fs - cash / sh - fee(fills, c["fee"]) / sh
            if edge >= c["theta"] - EPS and (best is None or edge > best[1]):
                best = (side, edge, worst, c["Q"])
        elif c["entry"] == "M":
            P = bids[0][0]
            edge = fs - P
            if edge >= c["theta"] - EPS and (best is None or edge > best[1]):
                best = (side, edge, P, c["Q"])
        else:  # ENGINE (PMUS_EDGE_TAKER defaults)
            thr = c.get("thr_us", 0.03) if m["league"] in ENGINE_US else \
                c.get("thr_ten", 0.02) if m["league"] in ENGINE_TEN else None
            if thr is None:
                return None
            ax, bx = asks[0][0], bids[0][0]
            q0 = int(min(c["Q"], c.get("max_usd", 1.0) / ax) * 100) / 100.0
            if q0 <= 0:
                continue
            fpc = fee([(ax, q0)], c["fee"]) / q0
            e = fs - ax - fpc
            xb = min(0.99, bx + 0.6 * (fs - (ax + bx) / 2) - 0.005)
            xfee = fee([(xb, q0)], c["fee"]) / q0 if xb > 0 else 0.0
            rt = xb - ax - fpc - xfee
            if best is None or rt > best[4]:
                q = int(min(q0, asks[0][1], bids[0][1]) * 100) / 100.0
                best = (side, e, ax, q, rt, thr)
    if best is not None and c["entry"] == "E":
        side, e, ax, q, rt, thr = best
        if not (e >= thr - EPS and rt >= c.get("min_rt", 0.005) - EPS and q > 0):
            return None
        return (side, e, ax, q)
    return best


def simulate(m, c, ff):
    """All round trips of config c in market m with fair function ff."""
    T, n = m["t"], len(m["t"])
    out = []
    stats = {"attempts": 0, "miss": 0, "unfilled": 0, "occ_s": 0.0, "ev": []}
    i = 0
    while i < n:
        if not m["ok"][i]:
            i += 1
            continue
        t = T[i]
        f = ff(m, t)
        if f is None:
            i += 1
            continue
        sig = entry_signal(m, i, c, f)
        if sig is None:
            i += 1
            continue
        side, edge, lim, Q = sig
        fs = f if side == "YES" else 1 - f
        stats["attempts"] += 1
        stats["ev"].append(t)
        Ys = m["Y"] if side == "YES" else 1 - m["Y"]
        cap = None
        if c["entry"] in ("T", "E"):
            j = first_at(m, i + 1, t + c["Lp"])
            if j is None or T[j] > t + m["latmax"] or not m["ok"][j]:
                stats["miss"] += 1
                stats["ev"][-1] = (t, "miss")
                stats["occ_s"] += (T[j] - t) if j is not None else 0.0
                i = (j if j is not None else n - 1) + 1
                continue
            asks_j = book(m, j, side)[1]
            sh, cash, fills, _w = walk(asks_j, Q, lim)
            cap = sum(q for p, q in asks_j if p <= lim + EPS)
            if sh <= EPS:
                stats["miss"] += 1
                stats["ev"][-1] = (t, "miss")
                stats["occ_s"] += T[j] - t
                i = j + 1
                continue
            cost, fee_e, start = cash, fee(fills, c["fee"]), j
            entry_px = cash / sh
        else:
            P = lim
            tick = m["tick"]

            def stop_entry(k, P=P, side=side, t=t):
                if m["t"][k] - t >= 30.0 - EPS:
                    return c["Lc"]
                bb = book(m, k, side)[0]
                if bb and bb[0][0] >= P + 2 * tick - EPS:
                    return c["Lc"]
                g = ff(m, m["t"][k])
                if g is not None and (g if side == "YES" else 1 - g) < P - EPS:
                    return c["Lc"]
                return None
            k0 = first_at(m, i + 1, t + c["Lp"])
            if k0 is None:
                break
            sh, _ft, kend, left = maker_rest(m, k0, side, P, Q, c, stop_entry)
            if sh <= EPS:
                stats["unfilled"] += 1
                stats["ev"][-1] = (t, "unfilled")
                stats["occ_s"] += T[kend] - t
                i = kend + 1
                continue
            cost, fee_e, start, entry_px = sh * P, 0.0, kend, P
            if left:
                # market left OPEN during the entry phase: hold the filled shares to settlement
                out.append(_rt(m, c, side, t, sh, cost, fee_e, 0.0, 0.0, sh, Ys, T[kend], T[kend],
                               edge, entry_px, cap, held_why="left_open"))
                stats["occ_s"] += T[kend] - t
                i = n
                continue
        # ---------------- exit
        t0 = T[start]
        proceeds = fees_x = 0.0
        rem = sh
        fb = None
        held_why = None
        end = start
        x_mode = c["exit"]
        try:
            if x_mode == "S":
                held_why = "hold"
                end = n - 1
            elif x_mode == "T":
                if c["H"] == "dyn":
                    k = start + 1
                    d = None
                    while k < n:
                        if _left_open(m, k):
                            raise Held(k)
                        if m["ok"][k]:
                            age = T[k] - t0
                            g = ff(m, T[k])
                            bb = book(m, k, side)[0][0][0]
                            r = None if g is None else (g if side == "YES" else 1 - g) - bb
                            if (r is not None and r <= 0) or age >= 300 - EPS or \
                                    (age >= 30 - EPS and (r is None or r < 0.01 - EPS)):
                                d = k
                                break
                        k += 1
                    if d is None:
                        raise Held(n - 1)
                else:
                    d = first_at(m, start + 1, t0 + c["H"])
                    if d is None:
                        raise Held(n - 1)
                    for k in range(start + 1, d + 1):
                        if _left_open(m, k):
                            raise Held(k)
                proceeds, fees_x, rem, end = taker_exit(m, d, side, rem, c,
                                                        touch_only=(c["entry"] == "E"))
                if rem > EPS:
                    held_why = "exit_incomplete"
            else:  # maker exit
                p = first_at(m, start + 1, t0 + c["Lp"])
                if p is None:
                    raise Held(n - 1)
                while p < n and not m["ok"][p]:
                    if _left_open(m, p):
                        raise Held(p)
                    p += 1
                if p >= n:
                    raise Held(n - 1)
                X = book(m, p, side)[1][0][0]
                if c["xprice"] == "fair":
                    tk = m["tick"]
                    X = max(X, int((fs + 1e-9) / tk) * tk)
                o = other(side)
                Pb = round(1 - X, 6)
                tH = t0 + c["H"]
                filled, _ft, kend, left = maker_rest(
                    m, p, o, Pb, rem, c, lambda k: c["Lc"] if m["t"][k] >= tH - EPS else None)
                proceeds += filled * X
                rem -= filled
                end = kend
                if left:
                    raise Held(kend)
                if rem > EPS:
                    fb = {"sh": rem, "X": X}
                    if c["fb"] == "S":
                        held_why = "fallback_hold"
                    else:
                        p0, f0, rem, end = taker_exit(m, kend, side, rem, c)
                        fb["proceeds"], fb["fees"] = p0, f0
                        proceeds += p0
                        fees_x += f0
                        if rem > EPS:
                            held_why = "exit_incomplete"
        except Held as h:
            end = h.args[0]
            held_why = held_why or "left_open_or_tape_end"
        out.append(_rt(m, c, side, t, sh, cost, fee_e, proceeds, fees_x, rem, Ys, t0, T[end],
                       edge, entry_px, cap, held_why=held_why, fb=fb))
        stats["occ_s"] += T[end] - t
        i = n if rem > EPS else end + 1
    return out, stats


def _rt(m, c, side, td, sh, cost, fee_e, proceeds, fees_x, held, Ys, t0, tend, edge, entry_px, cap,
        held_why=None, fb=None):
    net = proceeds - cost - fee_e - fees_x + held * Ys
    return {"tag": m["tag"], "slug": m["slug"], "fam": m["fam"], "side": side, "td": td,
            "sh": sh, "cost": cost, "fee_e": fee_e, "proceeds": proceeds, "fee_x": fees_x,
            "held": held, "net": net, "hold_s": tend - t0, "occ_s": tend - td, "edge": edge,
            "px": entry_px, "cap": cap, "held_why": held_why, "fb": fb}
