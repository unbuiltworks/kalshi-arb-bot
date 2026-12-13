"""Study 3: audit-calibrated C4 baseline, Arm A (paired adds), Arm B (EV/risk-gated single-side inventory)
with retention variants R-A / R-B / R-C. Same ASSUMED fill model as sim2 (trade-through + queue, latency)."""
import math
from dataclasses import dataclass
from typing import Dict, Optional

import sim, sim2
from sim2 import Engine, risk, other, fl2, r2, MIN_Q, TICK

HARD_FLOOR = -0.50
UNM = 0.40
EXPO = 2.00


def T_c4(t):
    """C4 pair target: margin 0.10 at t=0 -> 0.02 at 210 s (T = 0.90 -> 0.98)."""
    m = 0.10 + (0.02 - 0.10) * min(max(t, 0.0), 210.0) / 210.0
    return 1.0 - m


@dataclass
class Cfg3:
    ctrl: str = "C4"         # C4 | BASE2 | A | B
    seed: float = 0.5
    skip_fast: float = 0.0
    clip: float = 0.10
    capA: float = 0.96       # A: natural pair cap
    add_cutoff: float = 210.0
    # B
    retention: str = "RB"    # RA | RB | RC
    budget: float = 0.20     # RC inventory-risk budget
    spec: bool = True
    rr_cap: float = 1.00     # risk-reducing buy fee-safe: q + fee + avg_other <= rr_cap
    haircut: float = 0.02    # adverse-selection haircut on p (mid) for speculative buys
    margin: float = 0.0
    fee: float = 0.0
    qm: float = 1.0


class C3:
    def __init__(self, c: Cfg3):
        self.c = c
        self.seed_set = None    # {"px":{}, "B":x, "Qb":{}}
        self.seeded = False
        self.set_ = None        # C4 / A add set
        self.hw_locked = None

    # ------------------------------------------------ helpers
    def fast(self, e, t):
        if self.c.skip_fast <= 0:
            return False
        m, m0 = e.mid_up(t), e.mid_up(max(0.0, t - 15))
        return m is not None and m0 is not None and abs(m - m0) > self.c.skip_fast

    def cut(self, e, orders, floor_lim, extra=None):
        """largest common size (step 0.01) for [(side, px)] passing hard limits."""
        x = fl2(orders[0][2])
        while x >= MIN_Q - 1e-9:
            pend = [(s, x, q + self.c.fee) for s, q, _ in orders]
            ok, why = risk(e.Q, e.C, pend + (extra or []), floor_lim)
            if ok:
                return x
            x = round(x - MIN_Q, 6)
        return 0.0

    def on_fill(self, e, o, x, t):
        for st in (self.seed_set, self.set_):
            if st is not None and o.tag in st.get("tags", ()):
                st["Qb"][o.side] += x
                st["started"] = True

    def lock_hw(self, e):
        if e.Q["UP"] > 0 and e.Q["DOWN"] > 0:
            f = min(e.payoff().values())
            self.hw_locked = f if self.hw_locked is None else max(self.hw_locked, f)

    # ------------------------------------------------ seed (all arms)
    def seed_prices(self, e, t, bu, bd):
        c = self.c
        if c.ctrl == "C4":
            ceil = T_c4(t)
        else:
            ceil = 0.96
        return sim.shade(e.mode(bu, 0), e.mode(bd, 0), ceil - 2 * c.fee)

    def decide_seed(self, e, t, bu, bd):
        """returns desired orders or None when seed phase is over."""
        c = self.c
        st = self.seed_set
        gap = round(e.Q["UP"] - e.Q["DOWN"], 6)
        if st is None or not st["started"]:
            if t >= c.add_cutoff or self.fast(e, t):
                self.seed_set = None
                return {}
            su, sd = self.seed_prices(e, t, bu, bd)
            if su is None:
                return {}
            x = self.cut(e, [("UP", su, c.seed), ("DOWN", sd, c.seed)], -UNM)
            if x < MIN_Q:
                return {}
            self.seed_set = {"px": {"UP": su, "DOWN": sd}, "B": x, "Qb": {"UP": 0.0, "DOWN": 0.0},
                             "started": False, "tags": ("seed", "complete")}
            return {"UP": (su, x, "seed"), "DOWN": (sd, x, "seed")}
        if abs(gap) >= MIN_Q:
            heavy = "UP" if gap > 0 else "DOWN"
            light = other(heavy)
            ha = e.C[heavy] / e.Q[heavy]
            d = {}
            if c.ctrl == "B":
                return None             # B: no forced completion, dynamic logic takes over
            if c.ctrl in ("BASE2",):
                remh = round(st["B"] - st["Qb"][heavy], 6)
                if remh >= MIN_Q and t < c.add_cutoff:
                    d[heavy] = (st["px"][heavy], remh, "seed")
                m = e.mid_up(t)
                mid_l = None if m is None else (m if light == "UP" else 1 - m)
                lim = fl2(1 - sim2.discount(t) - ha - c.fee)
                if mid_l is not None:
                    lim = min(lim, fl2(mid_l - c.fee))
            else:                       # C4 / A: heavy not quoted until matched; profitable completion <= T(t)
                lim = fl2(T_c4(t) - ha - c.fee)
            b = e.mode(bu if light == "UP" else bd, 0)
            if b is not None and min(b, lim) >= TICK:
                d[light] = (min(b, lim), abs(gap), "complete")
            return d
        # balanced
        if min(e.Q.values()) >= MIN_Q:
            if c.ctrl == "BASE2":
                rem = {s: round(st["B"] - st["Qb"][s], 6) for s in ("UP", "DOWN")}
                if max(rem.values()) >= MIN_Q and t < c.add_cutoff:
                    return {s: (st["px"][s], rem[s], "seed") for s in rem if rem[s] >= MIN_Q}
            self.seeded = True
            self.seed_set = None
            self.lock_hw(e)
            return None
        return {}

    # ------------------------------------------------ C4 / A add sets
    def decide_set(self, e, t, bu, bd):
        c = self.c
        st = self.set_
        gap = round(e.Q["UP"] - e.Q["DOWN"], 6)
        if st is not None and st["started"] and abs(gap) >= MIN_Q:
            heavy = "UP" if gap > 0 else "DOWN"
            light = other(heavy)
            ha = st["px"][heavy] + c.fee
            cap = T_c4(t) if c.ctrl == "C4" else c.capA
            lim = fl2(cap - ha - c.fee)
            b = e.mode(bu if light == "UP" else bd, 0)
            if b is not None and min(b, lim) >= TICK:
                return {light: (min(b, lim), abs(gap), "complete_add")}
            return {}
        if st is not None and st["started"]:
            rem = {s: round(st["B"] - st["Qb"][s], 6) for s in ("UP", "DOWN")}
            if max(rem.values()) < MIN_Q or t >= c.add_cutoff:
                self.set_ = None
                self.lock_hw(e)
                return self.decide_set(e, t, bu, bd)
            # C4: heavy not quoted until matched -> remaining set legs still both resting (balanced)
            return {s: (st["px"][s], rem[s], st["tag"]) for s in rem if rem[s] >= MIN_Q}
        if t >= c.add_cutoff:
            self.set_ = None
            return {}
        if c.ctrl == "C4":
            su, sd = sim.shade(e.mode(bu, 0), e.mode(bd, 0), T_c4(t) - 2 * c.fee)
            if su is None:
                return {}
            M = min(e.Q.values())
            c0 = e.C["UP"] / e.Q["UP"] + e.C["DOWN"] / e.Q["DOWN"]
            size = fl2(M * max(0.0, 1 - c0) / (2 * max(su, sd)))
            tag = "c4add"
        else:
            su, sd = e.mode(bu, 0), e.mode(bd, 0)
            if su is None or sd is None or su + sd + 2 * c.fee > c.capA + 1e-9:
                self.set_ = None
                return {}
            size = c.clip
            tag = "aadd"
        if size < MIN_Q:
            return {}
        x = self.cut(e, [("UP", su, size), ("DOWN", sd, size)], -UNM)
        if x < MIN_Q:
            return {}
        self.set_ = {"px": {"UP": su, "DOWN": sd}, "B": x, "Qb": {"UP": 0.0, "DOWN": 0.0}, "started": False,
                     "tag": tag, "tags": (tag, "complete_add")}
        return {"UP": (su, x, tag), "DOWN": (sd, x, tag)}

    # ------------------------------------------------ B dynamic inventory
    def floor_req(self, e, rr):
        c = self.c
        hw = max(self.hw_locked or 0.0, 0.0)
        if c.retention == "RA":
            return max(HARD_FLOOR, 0.5 * hw) if hw > 0 else HARD_FLOOR
        if c.retention == "RB":
            if rr:
                return HARD_FLOOR
            return max(HARD_FLOOR, 0.5 * hw) if hw > 0 else HARD_FLOOR
        # RC: protected 50% of locked profit + bounded inventory-risk budget for EV buys; RR judged on hard limits
        if rr:
            return HARD_FLOOR
        return max(HARD_FLOOR, 0.5 * hw - c.budget)

    def decide_B(self, e, t, bu, bd):
        c = self.c
        self.lock_hw(e)
        if t >= c.add_cutoff:
            return {}
        m = e.mid_up(t)
        if m is None:
            return {}
        pay = e.payoff()
        mn = min(pay.values())
        bids = {"UP": e.mode(bu, 0), "DOWN": e.mode(bd, 0)}
        p = {"UP": m, "DOWN": 1 - m}
        d = {}
        for s in sorted(("UP", "DOWN"), key=lambda s: pay[s]):   # worst outcome first
            q = bids[s]
            if q is None:
                continue
            o = other(s)
            x0 = fl2(c.clip)
            # classify on the filled inventory
            new_s = pay[s] + (1 - q - c.fee) * x0
            new_o = pay[o] - (q + c.fee) * x0
            rr = min(new_s, new_o) > mn + 1e-9
            if rr:
                avg_o = e.C[o] / e.Q[o] if e.Q[o] > 0 else None
                if avg_o is None or q + c.fee + avg_o > c.rr_cap + 1e-9:
                    continue
                tag = "rr"
            else:
                if not c.spec:
                    continue
                ev = p[s] - c.haircut - q - c.fee
                if ev < c.margin - 1e-12:
                    continue
                tag = "spec"
            fr = self.floor_req(e, rr)
            pend = e.pend(d)
            x = x0
            while x >= MIN_Q - 1e-9:
                ok, _ = risk(e.Q, e.C, pend + [(s, x, q + c.fee)], fr)
                if ok:
                    break
                x = round(x - MIN_Q, 6)
            if x >= MIN_Q - 1e-9:
                d[s] = (q, x, tag)
        return d

    # ------------------------------------------------ main
    def decide(self, e, t, tick):
        c = self.c
        if t >= 295:
            e.want(t, {})
            return
        bu, bd = e.bids(t)
        if bu is None or bd is None:
            return
        d = None
        if not self.seeded:
            d = self.decide_seed(e, t, bu, bd)
        if d is None:
            if c.ctrl == "B":
                d = self.decide_B(e, t, bu, bd)
            elif c.ctrl in ("C4", "A") and self.seeded:
                d = self.decide_set(e, t, bu, bd)
            else:
                d = {}
        e.want(t, d)


def simulate(w, c: Cfg3):
    e = Engine(w, sim2.Cfg(fee=c.fee, qm=c.qm))
    ctl = C3(c)
    r = e.run(ctl)
    # per-fill settled pnl and classification
    for f in r["fills"]:
        win = (w.up == (f["side"] == "UP"))
        f["pnl"] = ((1.0 if win else 0.0) - f["px"] - c.fee) * f["qty"]
        m = w.mid_up(f["t"])
        f["p_mid"] = None if m is None else (m if f["side"] == "UP" else 1 - m)
        f["win"] = win
    r["seed_pnl"] = sum(f["pnl"] for f in r["fills"] if f["tag"] in ("seed", "complete"))
    r["acc_pnl"] = r["net"] - r["seed_pnl"]
    return r
