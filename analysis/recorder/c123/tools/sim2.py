"""C1-C3 study 2: opening quality, defensive completion, accumulation (Arm A pairs / Arm B dynamic).

MEASURED books/prints/settlement; SIMULATED orders; ASSUMED fill model identical to sim.py:
live LAT_S after decision; queue ahead = displayed size at our price at placement x qm; at-price prints
with aggressor on our side consume the queue first; strictly-through prints fill the whole remainder;
cancels never advance us; re-price = back of queue; never a fill on quotes.
Limits (owner): window loss 0.50 (worst-case settlement floor >= -0.50 counting every outstanding order,
any subset), exposure 2.00, unmatched 0.40.
"""
import bisect, math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import sim  # loader / helpers

TICK = 0.01
LAT_S = 0.2
REPRICE_S = 5.0
MIN_Q = 0.01
LOSS_LIM = 0.50
EXPO_LIM = 2.00
UNM_LIM = 0.40


def r2(x):
    return round(x + 1e-9, 2)


def fl2(x):
    return math.floor(x * 100 + 1e-6) / 100


def other(s):
    return "DOWN" if s == "UP" else "UP"


@dataclass
class Cfg:
    ctrl: str = "base"          # base (C4-style pair-first) | A (paired accumulation) | B (dynamic inventory)
    seed: float = 0.75
    seed_ceiling: float = 0.96
    offset: int = 0             # ticks below best bid for OPEN/seed (0 = join)
    skip_fast: float = 0.0      # skip/cancel opens if |d mid| over last 15 s > this (0 = off)
    comp: str = "existing"      # existing | defensive
    def_cap: float = 1.00       # defensive cap (pair <= def_cap) after def_wait s one-sided
    def_wait: float = 30.0
    new_cutoff: float = 210.0   # no new exposure from here (C4 late phase)
    clip: float = 0.10
    pair_cap: float = 0.96      # A: add pairs at natural bids when sum+fees <= cap; B: complement cap
    swing: float = 0.05         # B: same-side add when bid+fee <= own avg - swing
    retain: float = 0.5         # B: floor >= -LOSS_LIM + retain*locked_hw
    fee: float = 0.0
    qm: float = 1.0


@dataclass
class Order:
    side: str
    q: float
    size: float
    live_t: float
    ahead: float
    tag: str
    filled: float = 0.0

    @property
    def rem(self):
        return self.size - self.filled

    @property
    def up_px(self):
        return self.q if self.side == "UP" else round(1 - self.q, 6)


def discount(t):
    if t <= 120:
        return 0.20
    if t >= 210:
        return 0.02
    return 0.20 + (0.02 - 0.20) * (t - 120) / 90


def risk(Q, C, pend, floor_lim):
    """worst over all subsets of pending [(side,size,px_incl_fee)]: floor, unmatched cost, exposure."""
    n = len(pend)
    worst_floor, worst_unm, worst_exp = 9.9, 0.0, 0.0
    for mask in range(1 << n):
        Q2, C2 = dict(Q), dict(C)
        for i, (s, x, p) in enumerate(pend):
            if mask >> i & 1:
                Q2[s] += x
                C2[s] += x * p
        tot = C2["UP"] + C2["DOWN"]
        fl = min(Q2["UP"], Q2["DOWN"]) - tot if False else min(Q2["UP"] - tot, Q2["DOWN"] - tot)
        h = "UP" if Q2["UP"] >= Q2["DOWN"] else "DOWN"
        l = other(h)
        unm = (Q2[h] - Q2[l]) * (C2[h] / Q2[h]) if Q2[h] > 1e-12 else 0.0
        worst_floor = min(worst_floor, fl)
        worst_unm = max(worst_unm, unm)
        worst_exp = max(worst_exp, tot)
    ok = worst_floor >= floor_lim - 1e-9 and worst_unm <= UNM_LIM + 1e-9 and worst_exp <= EXPO_LIM + 1e-9
    why = None if ok else ("floor" if worst_floor < floor_lim - 1e-9 else "unmatched" if worst_unm > UNM_LIM + 1e-9 else "exposure")
    return ok, why


class Engine:
    def __init__(self, w: sim.W, cfg: Cfg):
        self.w, self.c = w, cfg
        self.Q = {"UP": 0.0, "DOWN": 0.0}
        self.C = {"UP": 0.0, "DOWN": 0.0}
        self.orders: Dict[str, Order] = {}
        self.fills = []
        self.hw = None
        self.log = {}           # decision tick -> {side: label}
        self.max_asym = 0.0
        self.max_unm = 0.0
        self.max_exp = 0.0

    # ---- market helpers
    def bids(self, t):
        bk = self.w.book(t)
        if not bk:
            return None, None
        return sim.best(bk)

    def mid_up(self, t):
        return self.w.mid_up(t)

    def mode(self, b, off):
        if b is None:
            return None
        p = r2(b - off * TICK)
        return p if p >= TICK else None

    # ---- order mgmt
    def want(self, t, desired: Dict[str, Tuple[float, float, str]]):
        for s in ("UP", "DOWN"):
            d = desired.get(s)
            o = self.orders.get(s)
            if d is None or d[1] < MIN_Q - 1e-9 or d[0] is None or d[0] < TICK:
                self.orders.pop(s, None)
                continue
            q, size, tag = d
            size = round(size, 6)
            if o and abs(o.q - q) < 1e-9:
                o.size = o.filled + size
                o.tag = tag
                continue
            bk = self.w.book(t)
            levels = bk[1] if s == "UP" else bk[2]
            u = q if s == "UP" else round(1 - q, 6)
            ahead = 0.0
            for p, z in levels:
                if abs(p - u) < 1e-9:
                    ahead = z * self.c.qm
            self.orders[s] = Order(s, q, size, t + LAT_S, ahead, tag)

    def pend(self, desired):
        f = self.c.fee
        return [(s, d[1], d[0] + f) for s, d in desired.items() if d and d[1] >= MIN_Q - 1e-9 and d[0]]

    def payoff(self):
        tot = self.C["UP"] + self.C["DOWN"]
        return {"UP": self.Q["UP"] - tot, "DOWN": self.Q["DOWN"] - tot}

    def on_fill(self, o, x, t, how):
        s = o.side
        p = o.q + self.c.fee
        self.Q[s] += x
        self.C[s] += x * p
        m0 = self.mid_up(t)
        val = lambda m: None if m is None else (m if s == "UP" else 1 - m)
        dr = {}
        for h in (5, 15, 30, 60, 120):
            m = self.mid_up(t + h) if t + h <= 300 else None
            dr[h] = None if m is None or m0 is None else val(m) - val(m0)
        self.fills.append({"t": t, "side": s, "px": o.q, "qty": x, "how": how, "tag": o.tag, "dr": dr,
                           "dset": (1.0 if self.w.up == (s == "UP") else 0.0) - o.q})
        if self.Q["UP"] > 0 and self.Q["DOWN"] > 0:
            f = min(self.payoff().values())
            self.hw = f if self.hw is None else max(self.hw, f)
        self.max_asym = max(self.max_asym, abs(self.Q["UP"] - self.Q["DOWN"]))
        h = "UP" if self.Q["UP"] >= self.Q["DOWN"] else "DOWN"
        if self.Q[h] > 0:
            self.max_unm = max(self.max_unm, (self.Q[h] - self.Q[other(h)]) * self.C[h] / self.Q[h])
        self.max_exp = max(self.max_exp, self.C["UP"] + self.C["DOWN"])

    def run(self, ctrl):
        nxt = 5.0
        for (t, px, qty, agg) in self.w.trades:
            while nxt <= t and nxt < 300:
                ctrl.decide(self, nxt, tick=True)
                nxt += REPRICE_S
            for s in ("UP", "DOWN"):
                o = self.orders.get(s)
                if o is None or t < o.live_t or o.rem < 1e-9:
                    continue
                u = o.up_px
                how = None
                if s == "UP":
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
                self.on_fill(o, f, t, how)
                ctrl.on_fill(self, o, f, t)
                if o.rem < 1e-9 and self.orders.get(s) is o:
                    self.orders.pop(s, None)
                ctrl.decide(self, t, tick=False)
        tot = self.C["UP"] + self.C["DOWN"]
        net = (self.Q["UP"] if self.w.up else self.Q["DOWN"]) - tot
        m = min(self.Q.values())
        avg = {s: self.C[s] / self.Q[s] if self.Q[s] else 0.0 for s in self.Q}
        matched = m * (1 - avg["UP"] - avg["DOWN"]) if m else 0.0
        return {"w": self.w.name, "up": self.w.up, "net": net, "matched": matched, "resid": net - matched,
                "QU": self.Q["UP"], "QD": self.Q["DOWN"], "cost": tot, "fills": self.fills,
                "max_asym": self.max_asym, "max_unm": self.max_unm, "max_exp": self.max_exp,
                "log": self.log, "one_sided": abs(self.Q["UP"] - self.Q["DOWN"]) >= MIN_Q}


class Ctrl:
    """base / A / B controllers sharing the seed + completion logic."""

    def __init__(self, cfg: Cfg):
        self.c = cfg
        self.batch = None          # seed batch for base/A; also clip batches for A
        self.seeded = False        # initial pair established
        self.mids = []             # (t, mid) for fast-move filter
        self.side_tag = {}

    def fast(self, e, t):
        if self.c.skip_fast <= 0:
            return False
        m = e.mid_up(t)
        m0 = e.mid_up(max(0.0, t - 15))
        return m is not None and m0 is not None and abs(m - m0) > self.c.skip_fast

    def shade(self, bu, bd, ceil):
        return sim.shade(bu, bd, ceil)

    def size_cut(self, e, su, sd, size, floor_lim):
        x = fl2(size)
        while x >= MIN_Q - 1e-9:
            ok, why = risk(e.Q, e.C, [("UP", x, su + self.c.fee), ("DOWN", x, sd + self.c.fee)], floor_lim)
            if ok:
                return x, None
            x = round(x - MIN_Q, 6)
        return 0.0, why

    def comp_px(self, e, t, light, heavy_avg, bid_l, since):
        c = self.c
        m = e.mid_up(t)
        mid_l = None if m is None else (m if light == "UP" else 1 - m)
        lim = fl2(1 - discount(t) - heavy_avg - c.fee)
        if mid_l is not None:
            lim = min(lim, fl2(mid_l - c.fee))
        if c.comp == "defensive" and since is not None and t - since >= c.def_wait:
            lim = max(lim, fl2(c.def_cap - heavy_avg - c.fee))
        if bid_l is None:
            return None
        q = min(bid_l, lim)
        return q if q >= TICK else None

    def on_fill(self, e, o, x, t):
        if self.batch is not None:
            self.batch["Qb"][o.side] += x
            self.batch["started"] = True
            if self.batch.get("since") is None:
                self.batch["since"] = t

    def floor_lim(self, e):
        if self.c.ctrl == "B" and e.hw is not None and e.hw > 0:
            return -LOSS_LIM + self.c.retain * e.hw
        return -LOSS_LIM

    def label(self, e, t, d, why=None):
        if not hasattr(e, "_lab"):
            pass
        e.log[round(t, 3)] = {s: (d[s][0] if d.get(s) else why) for s in ("UP", "DOWN")} | {"_state": why}

    # ----- batch (seed / A clip) logic, as in study 1
    def decide_batch(self, e, t, bu, bd):
        c = self.c
        b = self.batch
        late_new = t >= c.new_cutoff
        Qb = b["Qb"]
        if not b["started"]:
            if late_new or (b["kind"] == "seed" and self.fast(e, t)):
                self.batch = None
                return {}, ("late_cutoff" if late_new else "fast_skip")
            return self.new_batch(e, t, bu, bd, b["kind"])
        gap = round(e.Q["UP"] - e.Q["DOWN"], 6)
        d = {}
        if abs(gap) >= MIN_Q - 1e-9:
            heavy = "UP" if gap > 0 else "DOWN"
            light = other(heavy)
            remh = round(b["B"] - Qb[heavy], 6)
            if not late_new and remh >= MIN_Q:
                d[heavy] = (b["px"][heavy], remh, b["kind"])
            # unmatched heavy average over whole inventory beyond matched
            ha = e.C[heavy] / e.Q[heavy] if b["kind"] == "seed" else b["px"][heavy] + c.fee
            bl = e.mode(bu if light == "UP" else bd, 0)
            q = self.comp_px(e, t, light, ha, bl, b.get("since"))
            if q is not None:
                d[light] = (q, abs(gap), "complete")
            return d, "lone_leg_wait"
        rem = {s: round(b["B"] - Qb[s], 6) for s in Qb}
        if late_new or max(rem.values()) < MIN_Q:
            if b["kind"] == "seed" and min(Qb.values()) >= MIN_Q:
                self.seeded = True
                self.seed_cost = e.C["UP"] / e.Q["UP"] + e.C["DOWN"] / e.Q["DOWN"]
            self.batch = None
            return None, "batch_done"
        for s in rem:
            if rem[s] >= MIN_Q:
                d[s] = (b["px"][s], rem[s], b["kind"])
        return d, "set_resting"

    def new_batch(self, e, t, bu, bd, kind):
        c = self.c
        if kind == "seed":
            mu, md = e.mode(bu, c.offset), e.mode(bd, c.offset)
            su, sd = self.shade(mu, md, c.seed_ceiling - 2 * c.fee)
            size = c.seed
        else:   # A: natural bids only, no shading
            su, sd = e.mode(bu, 0), e.mode(bd, 0)
            if su is None or sd is None or su + sd + 2 * c.fee > c.pair_cap + 1e-9:
                self.batch = None
                return {}, "pair_not_profitable"
            size = c.clip
        if su is None:
            self.batch = None
            return {}, "no_price"
        x, why = self.size_cut(e, su, sd, size, self.floor_lim(e))
        if x < MIN_Q:
            self.batch = None
            return {}, "risk_" + str(why)
        self.batch = {"kind": kind, "B": x, "px": {"UP": su, "DOWN": sd}, "Qb": {"UP": 0.0, "DOWN": 0.0},
                      "started": False, "since": None}
        return {"UP": (su, x, kind), "DOWN": (sd, x, kind)}, "set_resting"

    def decide(self, e, t, tick):
        c = self.c
        if t >= 295:
            e.want(t, {})
            if tick:
                self.label(e, t, {}, "closed")
            return
        bu, bd = e.bids(t)
        if bu is None or bd is None:
            return
        if c.ctrl == "B" and self.seeded:
            d, why = self.decide_B(e, t, bu, bd)
        else:
            if self.batch is None:
                empty = e.Q["UP"] < MIN_Q and e.Q["DOWN"] < MIN_Q
                if t >= c.new_cutoff:
                    d, why = {}, "late_cutoff"
                elif empty and not self.seeded:
                    if self.fast(e, t):
                        d, why = {}, "fast_skip"
                    else:
                        d, why = self.new_batch(e, t, bu, bd, "seed")
                elif c.ctrl == "A" and self.seeded:
                    d, why = self.new_batch(e, t, bu, bd, "clip")
                else:
                    d, why = {}, "one_set_done"
            else:
                b = self.batch
                if (c.ctrl == "B" and b["kind"] == "seed" and b["started"]
                        and abs(e.Q["UP"] - e.Q["DOWN"]) < MIN_Q and min(b["Qb"].values()) >= MIN_Q):
                    self.seeded = True          # B: initial pair established -> dynamic mode
                    self.batch = None
                    return self.decide(e, t, tick)
                d, why = self.decide_batch(e, t, bu, bd)
                if d is None:   # batch finished: decide again immediately
                    return self.decide(e, t, tick)
        e.want(t, d)
        if tick:
            self.label(e, t, d, why)

    # ----- Arm B: dynamic inventory after the initial pair
    def decide_B(self, e, t, bu, bd):
        c = self.c
        pay = e.payoff()
        m = e.mid_up(t)
        mids = {"UP": m, "DOWN": None if m is None else 1 - m}
        bids = {"UP": e.mode(bu, 0), "DOWN": e.mode(bd, 0)}
        late_new = t >= c.new_cutoff
        flim = self.floor_lim(e)
        d, why = {}, {}
        gap = round(e.Q["UP"] - e.Q["DOWN"], 6)
        # complement on the light side (reversal): combined avg cost after fees <= pair_cap
        if abs(gap) >= MIN_Q - 1e-9:
            heavy = "UP" if gap > 0 else "DOWN"
            light = other(heavy)
            ha = e.C[heavy] / e.Q[heavy]
            lim = fl2(c.pair_cap - ha - 2 * c.fee + c.fee)   # q + fee + ha <= cap
            q = None if bids[light] is None else min(bids[light], lim)
            if q is not None and q >= TICK:
                x = abs(gap)
                ok, w_ = risk(e.Q, e.C, [(light, x, q + c.fee)], -9.9)   # completion reduces risk; exposure check
                if ok or w_ in ("floor", "unmatched"):
                    d[light] = (q, x, "complement")
                else:
                    why[light] = "risk_exposure"
            else:
                why[light] = "complement_no_room"
        # accumulate (either side without a complement order): follow a falling side down
        if not late_new:
            for s in ("UP", "DOWN"):
                if s in d:
                    continue
                q = bids[s]
                if q is None or mids[s] is None or q + c.fee > mids[s] + 1e-9:
                    why[s] = "no_price"
                    continue
                avg = e.C[s] / e.Q[s] if e.Q[s] > 0 else None
                o = other(s)
                bal_pair = abs(gap) < MIN_Q and bids[o] is not None and q + bids[o] + 2 * c.fee <= c.pair_cap + 1e-9
                cheaper = avg is not None and q + c.fee <= avg - c.swing + 1e-9
                if not (cheaper or bal_pair):
                    why[s] = "not_cheaper"
                    continue
                x = fl2(c.clip)
                while x >= MIN_Q - 1e-9:
                    ok, w_ = risk(e.Q, e.C, e.pend(d) + [(s, x, q + c.fee)], flim)
                    if ok:
                        break
                    x = round(x - MIN_Q, 6)
                if x >= MIN_Q - 1e-9:
                    d[s] = (q, x, "add")
                else:
                    why[s] = ("retention" if e.hw and e.hw > 0 and c.retain > 0 and
                              risk(e.Q, e.C, e.pend(d) + [(s, MIN_Q, q + c.fee)], -LOSS_LIM)[0] else "risk_" + str(w_))
        else:
            for s in ("UP", "DOWN"):
                why.setdefault(s, "late_cutoff")
        return d, ("B:" + ",".join(f"{k}={v}" for k, v in sorted(why.items())))


def simulate(w, cfg: Cfg):
    e = Engine(w, cfg)
    ctrl = Ctrl(cfg)
    res = e.run(ctrl)
    res["seeded"] = ctrl.seeded
    return res
