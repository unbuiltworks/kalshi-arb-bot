"""C1-C3 recorder analysis: BTC5m paired-seed / clip / completion / queue study (offline, SIMULATED orders).

MEASURED: full-depth books, public trades (taker side), venue settlement.
SIMULATED: our orders. ASSUMED fill model (stated in REPORT):
  * order live LAT_S after decision; queue ahead = displayed size at our price at placement x qm;
  * a print AT our price whose aggressor hits our side first consumes the queue ahead, the excess fills us;
  * a print strictly THROUGH our price fills our whole remaining size (price priority);
  * cancels ahead never advance us (pessimistic); a re-price to a new price rejoins at the back;
  * never a fill from quotes alone.
Settlement: venue settle (settlement_price >= price_to_beat => UP); last-trade fallback only where missing.
"""
import bisect, json, math, pickle, statistics, sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

TICK = 0.01
LAT_S = 0.2
REPRICE_S = 5.0
OPEN_DELAY_S = 5.0
SEED_CUTOFF_S = 60.0      # no new exposure in the last 60 s
COMPLETE_CUTOFF_S = 5.0
UNMATCHED_CAP = 0.40
SIDE_CAP = 1.20
SEED_CEILING = 0.96       # spring discipline pair target for the seed
CLIP_CEIL = 0.94
MIN_Q = 0.01
EV_PAIR_CAP = 1.10


def r2(x):
    return round(x + 1e-9, 2)


def fl2(x):
    return math.floor(x * 100 + 1e-6) / 100


@dataclass
class Arm:
    seed: float = 0.5
    clip: float = 0.0
    comp: str = "existing"   # existing | breakeven | ev | hold
    mode: str = "below"      # join | below
    qm: float = 1.0
    fee: float = 0.0         # maker fee per share


@dataclass
class Order:
    side: str
    q: float
    size: float
    live_t: float
    ahead: float
    kind: str
    filled: float = 0.0

    @property
    def rem(self):
        return self.size - self.filled

    @property
    def up_px(self):
        return self.q if self.side == "UP" else round(1.0 - self.q, 6)


class W:
    def __init__(self, name, d, up):
        self.name = name
        self.t0 = d["t0"]
        self.books = [(t - self.t0, b, a) for t, b, a in d["books"]]
        pre = [x for x in self.books if x[0] < 0][-1:]
        self.books = [(0.0, x[1], x[2]) for x in pre] + [x for x in self.books if 0 <= x[0] <= 300]
        self.bt = [x[0] for x in self.books]
        self.trades = [(t - self.t0, px, q, agg) for t, px, q, agg in d["trades"] if 0 <= t - self.t0 < 300]
        self.up = up

    def book(self, t):
        i = bisect.bisect_right(self.bt, t) - 1
        return self.books[max(i, 0)] if self.books else None

    def mid_up(self, t):
        bk = self.book(t)
        if not bk or not bk[1] or not bk[2]:
            return None
        return (bk[1][0][0] + bk[2][0][0]) / 2


def other(s):
    return "DOWN" if s == "UP" else "UP"


def best(bk):
    bb = bk[1][0][0] if bk[1] else None
    ba = bk[2][0][0] if bk[2] else None
    return bb, (None if ba is None else round(1 - ba, 6))


def mode_px(b, mode):
    if b is None:
        return None
    p = r2(b if mode == "join" else b - TICK)
    return p if p >= TICK else None


def shade(bu, bd, ceil):
    if bu is None or bd is None:
        return None, None
    while bu + bd > ceil + 1e-9:
        if bu >= bd:
            bu = r2(bu - TICK)
        else:
            bd = r2(bd - TICK)
        if bu < TICK or bd < TICK:
            return None, None
    return bu, bd


def ahead_at(bk, side, q, qm):
    levels = bk[1] if side == "UP" else bk[2]
    u = q if side == "UP" else round(1 - q, 6)
    for p, s in levels:
        if abs(p - u) < 1e-9:
            return s * qm
    return 0.0


def discount(t):
    if t <= 120:
        return 0.20
    if t >= 210:
        return 0.02
    return 0.20 + (0.02 - 0.20) * (t - 120) / 90


def simulate(w: W, a: Arm) -> dict:
    Q = {"UP": 0.0, "DOWN": 0.0}
    C = {"UP": 0.0, "DOWN": 0.0}
    held = {"UP": [], "DOWN": []}      # unmatched lots [px_incl_fee, qty, kind]
    pairs = []                          # (qty, cost, kind)
    fills = []
    orders: Dict[str, Order] = {}
    st = {"phase": "seed", "batch": None, "seed_cost": None, "adds": 0, "seed_eff": None,
          "blocks": {}}

    def blk(k):
        st["blocks"][k] = st["blocks"].get(k, 0) + 1

    def avg_unm(s):
        q = sum(x[1] for x in held[s])
        return (sum(x[0] * x[1] for x in held[s]) / q) if q > 1e-12 else None

    def put(side, q, size, t, kind):
        size = round(size, 6)
        if size < MIN_Q - 1e-9 or q is None or q < TICK:
            orders.pop(side, None)
            return
        o = orders.get(side)
        if o and abs(o.q - q) < 1e-9 and o.kind == kind:
            o.size = o.filled + size     # resize in place keeps queue (simplification)
            return
        bk = w.book(t)
        orders[side] = Order(side, q, size, t + LAT_S, ahead_at(bk, side, q, a.qm), kind)

    def new_batch(t, bk, kind):
        bu, bd = best(bk)
        mu, md = mode_px(bu, a.mode), mode_px(bd, a.mode)
        if kind == "seed":
            ceil, size = SEED_CEILING - 2 * a.fee, a.seed
        else:
            ceil = min(CLIP_CEIL, st["seed_cost"]) - 2 * a.fee
            size = a.clip
        su, sd = shade(mu, md, ceil)
        if su is None:
            orders.clear()
            blk(kind + "_no_price")
            return
        # risk: worst subset = one leg fills alone (unmatched) / both fill (side)
        pu, pd = su + a.fee, sd + a.fee
        cap_unm = fl2(UNMATCHED_CAP / max(pu, pd))
        cap_side = fl2(min((SIDE_CAP - C["UP"]) / pu, (SIDE_CAP - C["DOWN"]) / pd))
        s_eff = fl2(min(size, cap_unm, cap_side))
        if s_eff < MIN_Q:
            orders.clear()
            blk(kind + "_risk")
            return
        if kind == "seed" and s_eff < size - 1e-9:
            blk("seed_cut")
        st["batch"] = {"kind": kind, "B": s_eff, "px": {"UP": su, "DOWN": sd},
                       "Qb": {"UP": 0.0, "DOWN": 0.0}, "started": False}
        put("UP", su, s_eff, t, kind)
        put("DOWN", sd, s_eff, t, kind)

    def comp_price(light, heavy_avg, bk, t, mu, md):
        b = mu if light == "UP" else md
        if b is None:
            return None
        m = w.mid_up(t)
        mid_l = None if m is None else (m if light == "UP" else 1 - m)
        if a.comp == "existing":
            lim = fl2(1 - discount(t) - heavy_avg - a.fee)
            if mid_l is not None:
                lim = min(lim, fl2(mid_l - a.fee))
        elif a.comp == "breakeven":
            lim = fl2(1.0 - heavy_avg - a.fee)
        elif a.comp == "ev":
            lim = fl2(EV_PAIR_CAP - heavy_avg - a.fee)
            if mid_l is not None:
                lim = min(lim, fl2(mid_l - a.fee))
        else:
            return None
        q = min(b, lim)
        return q if q >= TICK else None

    def decide(t):
        bk = w.book(t)
        if not bk:
            return
        bu, bd = best(bk)
        mu, md = mode_px(bu, a.mode), mode_px(bd, a.mode)
        late_new = t > 300 - SEED_CUTOFF_S
        late_all = t > 300 - COMPLETE_CUTOFF_S
        if late_all:
            orders.clear()
            return
        b = st["batch"]
        if b is None:
            if late_new:
                orders.clear()
                return
            if st["phase"] == "seed":
                new_batch(t, bk, "seed")
            elif a.clip > 0:
                new_batch(t, bk, "clip")
            else:
                orders.clear()
            return
        Qb = b["Qb"]
        if not b["started"]:
            # no fill yet: re-peg / re-gate the whole batch (or cancel when late)
            if late_new:
                orders.clear()
                st["batch"] = None
                return
            st["batch"] = None
            new_batch(t, bk, b["kind"])
            return
        gap = round(Q["UP"] - Q["DOWN"], 6)
        if abs(gap) >= MIN_Q - 1e-9:
            heavy = "UP" if gap > 0 else "DOWN"
            light = other(heavy)
            remh = round(b["B"] - Qb[heavy], 6)
            if late_new or remh < MIN_Q:
                orders.pop(heavy, None)
            else:
                put(heavy, b["px"][heavy], remh, t, b["kind"])   # unchanged price: keeps queue
            if a.comp == "hold":
                reml = round(b["B"] - Qb[light], 6)
                if reml >= MIN_Q and light in orders and orders[light].kind == b["kind"]:
                    pass    # original batch leg keeps resting untouched
                elif reml >= MIN_Q and not late_new:
                    put(light, b["px"][light], reml, t, b["kind"])
                else:
                    orders.pop(light, None)
                return
            ha = avg_unm(heavy)
            q = comp_price(light, ha, bk, t, mu, md)
            if q is None:
                orders.pop(light, None)
                blk("complete_no_room")
                return
            size = abs(gap)
            room = (SIDE_CAP - C[light]) / (q + a.fee)
            size = min(size, fl2(room))
            # same price as the resting light leg => keep it (queue kept); else re-price
            o = orders.get(light)
            if o and abs(o.q - q) < 1e-9:
                o.size = o.filled + size
                return
            put(light, q, size, t, "complete")
            return
        # balanced: rest batch remainders at batch prices, or finish the batch
        rem = {s: round(b["B"] - Qb[s], 6) for s in Qb}
        if late_new or max(rem.values()) < MIN_Q:
            orders.clear()
            finish_batch()
            if not late_new:
                decide(t)
            return
        for s in rem:
            if rem[s] >= MIN_Q:
                put(s, b["px"][s], rem[s], t, b["kind"])
            else:
                orders.pop(s, None)

    def finish_batch():
        b = st["batch"]
        st["batch"] = None
        if b is None:
            return
        if b["kind"] == "seed" and st["phase"] == "seed":
            m = min(b["Qb"].values())
            if m >= MIN_Q - 1e-9:
                st["phase"] = "add"
                st["seed_eff"] = m
                st["seed_cost"] = (C["UP"] / Q["UP"]) + (C["DOWN"] / Q["DOWN"])
        elif b["kind"] == "clip":
            st["adds"] += 1

    def on_fill(o: Order, qty, t, how):
        side = o.side
        px = o.q + a.fee
        Q[side] += qty
        C[side] += qty * px
        b = st["batch"]
        if b is not None:
            b["started"] = True
            if o.kind in ("seed", "clip"):
                b["Qb"][side] += qty
            else:   # completion fill counts toward the batch on the light side
                b["Qb"][side] += qty
        m0 = w.mid_up(t)
        m30, m60 = w.mid_up(t + 30), w.mid_up(t + 60)
        val = lambda m: None if m is None else (m if side == "UP" else 1 - m)
        fills.append({"t": t, "side": side, "px": o.q, "qty": qty, "how": how, "kind": o.kind,
                      "d30": None if m0 is None or m30 is None else val(m30) - val(m0),
                      "d60": None if m0 is None or m60 is None else val(m60) - val(m0),
                      "dset": (1.0 if w.up == (side == "UP") else 0.0) - o.q})
        rem = qty
        oth = other(side)
        while rem > 1e-9 and held[oth]:
            p2, q2, k2 = held[oth][0]
            use = min(rem, q2)
            pairs.append((use, px + p2, k2))
            rem -= use
            if q2 - use > 1e-9:
                held[oth][0] = [p2, q2 - use, k2]
            else:
                held[oth].pop(0)
        if rem > 1e-9:
            held[side].append([px, rem, o.kind if o.kind != "complete" else (b["kind"] if b else "seed")])

    nxt = OPEN_DELAY_S
    for (t, px, qty, agg) in w.trades:
        while nxt <= t and nxt < 300:
            decide(nxt)
            nxt += REPRICE_S
        for side in ("UP", "DOWN"):
            o = orders.get(side)
            if o is None or t < o.live_t or o.rem < 1e-9:
                continue
            u = o.up_px
            how = None
            if side == "UP":
                if px < u - 1e-9:
                    how = "through"
                elif abs(px - u) < 1e-9 and agg != "buy":
                    how = "at"
            else:
                if px > u + 1e-9:
                    how = "through"
                elif abs(px - u) < 1e-9 and agg != "sell":
                    how = "at"
            if how is None:
                continue
            if how == "through":
                f = o.rem
            else:
                use = min(o.ahead, qty)
                o.ahead -= use
                f = min(o.rem, qty - use)
            f = round(f, 6)
            if f <= 1e-9:
                continue
            o.filled += f
            on_fill(o, f, t, how)
            if o.rem < 1e-9 and orders.get(side) is o:
                orders.pop(side, None)
            decide(t)
    # settlement
    tot = C["UP"] + C["DOWN"]
    net = (Q["UP"] if w.up else Q["DOWN"]) - tot
    matched = {"seed": 0.0, "clip": 0.0}
    for q, c, k in pairs:
        matched[k if k in matched else "seed"] += (1 - c) * q
    resid = 0.0
    rq = 0.0
    for s in held:
        for p, q, k in held[s]:
            resid += ((1.0 if w.up == (s == "UP") else 0.0) - p) * q
            rq += q
    return {"w": w.name, "up": w.up, "net": net, "matched_seed": matched["seed"],
            "matched_clip": matched["clip"], "resid": resid, "resid_qty": rq,
            "pairs_qty": sum(p[0] for p in pairs), "seed_eff": st["seed_eff"], "seed_cost": st["seed_cost"],
            "adds": st["adds"], "fills": fills, "blocks": st["blocks"], "max_cost": tot,
            "QU": Q["UP"], "QD": Q["DOWN"]}


def load(pkl):
    D = pickle.load(open(pkl, "rb"))
    ws = []
    for m, d in sorted(D["per"].items(), key=lambda kv: kv[1]["t0"]):
        if d["t0"] < 1797102000 or d["t0"] + 300 > 1797138000:
            continue   # window not fully inside the export
        o = D["outc"].get(m)
        if o is not None:
            up = o["up"]
            src = "venue"
        else:
            tail = [x for x in d["trades"] if d["t0"] + 270 <= x[0] <= d["t0"] + 300]
            up = tail[-1][1] > 0.5
            src = "last_trade"
        w = W(m, d, up)
        w.src = src
        ws.append(w)
    return ws
