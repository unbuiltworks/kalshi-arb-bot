"""L5 payoff optimisation replay (3 Dec 2026, issue #251). SIMULATED.

    PO_EV=<dir holding data/sports_evidence from branch data/l5-sports-evidence> \
        python3 analysis/l5/sports/payoff_20261203/sim_payoff.py

Base: sim_atp_base.py, a verbatim copy of the 3 Dec ATP hybrid replay. It
re-states the deployed favourite-simple controller (ladder at touch - 1
tick, 3 levels, clip 0.2, pairing hedge priced at price + held average <=
0.97 and sized to the unpaired contracts), the edge-accumulation path and
the edge taker, and calls the Engine's own admission, fair band, fee, cap
(RN1.committed: $1 residual, $12 per market) and vol-pause functions. Its
fill model is conservative and queue-aware (no fill without a trade-through,
a cleared level with traded volume beyond the queue ahead, or queue
depletion at an unchanged touch; nothing fills inside a > 30 s data gap).

This file adds ONLY:
  * loaders for the sanitized evidence dataset (28 Nov c09/c10 CFB,
    22 Nov NFL/NBA, 29 Nov CBB/NFL/NHL/AHL pregame) and the venue's public
    settlement prices (settle_tapes.jsonl, fetched read-only);
  * the market's own tick (0.005 / 0.0025 / 0.01) instead of a fixed 0.01;
  * the payoff hook: every ladder addition and every pairing hedge is sized
    by src.pmus_l5_payoff.buy_plan, which may only SHRINK or DROP what the
    controller admitted (exactly the engine integration, PMUS_L5_PAYOFF=1);
    its edge is the engine admission's own conservative net (minus an
    optional extra haircut), so no new fair, fee or reward source enters.
  * counterfactual "PX": the pair-cost ceiling replaced by the payoff rule
    for hedges -- NOT an integration candidate (final_gate keeps the
    ceiling); it measures what that safety limit costs.

No lookahead: every decision reads the current sample and the past only;
the settlement price is read once, at the end, to score.
"""
import collections
import gzip
import json
import math
import os
import sys
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sim_atp_base as B  # noqa: E402
from src import pmus_l5_payoff as PO  # noqa: E402
from src import pmus_fees as FEES  # noqa: E402

EV = os.path.join(os.environ.get("PO_EV", ""), "data", "sports_evidence")


# ------------------------------------------------------------------ data
def _tick_of(prices):
    t = 0.01
    for p in prices:
        c = round(p * 10000)
        if c % 100:
            t = min(t, 0.005 if c % 50 == 0 else 0.0025)
    return t


def _smp(t, bids, asks, sh, ib, ia, iage):
    return B._mk(t, bids, asks, sh, ib, ia, iage, None, None, None)


def _iso(s):
    import datetime
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def load_c(cid):
    """28 Nov cross-venue sampler rows (c09, c10): 3 PMUS levels, intl top
    with its own sample time."""
    out = collections.defaultdict(list)
    import glob
    fn = glob.glob(os.path.join(EV, "campaigns", cid + "*", "books.jsonl.gz"))[0]
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if d.get("us_state") not in (None, "MARKET_STATE_OPEN"):
            continue
        t = _iso(d["t"])
        iage = None if not d.get("t_intl") else max(0.0, t - _iso(d["t_intl"]))
        s = _smp(t, B._lv(d.get("us_bid3")), B._lv(d.get("us_ask3")),
                 d.get("us_shares_cum"), d.get("intl_bid"), d.get("intl_ask"), iage)
        if s is not None:
            out[d["slug"]].append(s)
    return out


def load_x29():
    """29 Nov 13:05-15:46Z cross-venue sampler (pregame)."""
    out = collections.defaultdict(list)
    fn = os.path.join(EV, "recordings", "cross_venue_20261129_1305-1605.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if "tu" not in d or d.get("us") not in (None, "MARKET_STATE_OPEN"):
            continue
        tu = float(d["tu"])
        iage = None if d.get("ti") is None else max(0.0, tu - float(d["ti"]))
        s = _smp(tu, B._lv(d.get("ub3")), B._lv(d.get("ua3")), d.get("ush"),
                 d.get("ib"), d.get("ia"), iage)
        if s is not None:
            out["aec-" + d["slug"]].append(s)
    return out


def load_t22():
    """22 Nov NFL/NBA quotes: touch size and the 3-level SUM only. Levels
    2-3 are placed one tick below the touch (queue ahead of a deeper bid is
    then OVER-stated: conservative). The intl book has no own timestamp
    here: age 0 (fresher than reality: flagged in the report)."""
    raw = collections.defaultdict(list)
    fn = os.path.join(EV, "recordings", "tonight_quotes_20261122.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if d.get("us") not in (None, "MARKET_STATE_OPEN"):
            continue
        raw[d["slug"]].append(d)
    out = {}
    for sl, rows in raw.items():
        tk = _tick_of([r["ub"] for r in rows if r.get("ub")] +
                      [r["ua"] for r in rows if r.get("ua")])
        res = []
        for d in sorted(rows, key=lambda r: r["t"]):
            if not d.get("ub") or not d.get("ua"):
                continue
            ub, ua = float(d["ub"]), float(d["ua"])
            bq, aq = float(d["ubq"] or 0), float(d["uaq"] or 0)
            b3, a3 = float(d.get("ub3") or bq), float(d.get("ua3") or aq)
            bids = [(ub, bq)] + ([(round(ub - tk, 4), b3 - bq)] if b3 > bq else [])
            asks = [(ua, aq)] + ([(round(ua + tk, 4), a3 - aq)] if a3 > aq else [])
            s = _smp(float(d["t"]), B._lv(bids), B._lv(asks), d.get("shares"),
                     d.get("ib"), d.get("ia"), 0.0)
            if s is not None:
                res.append(s)
        out[sl] = res
    return out


def settlements():
    st = {}
    for ln in open(os.path.join(HERE, "settle_tapes.jsonl")):
        d = json.loads(ln)
        if d.get("settlementPx") not in (None, "", "ERR"):
            st[d["slug"]] = float(d["settlementPx"])
    return st


# ---------------------------------------------------------- the hook
class PMkt(B.Mkt):
    """B.Mkt with the payoff hook and the market's own tick."""

    def __init__(self, slug, smp, c, settle, tick):
        # venue mechanics (c["venue"]): request budget + latencies
        self._live, self._dying, self._raw = [], [], False
        self._now = smp[0].t if smp else 0.0
        v = c.get("venue") or {}
        self.v_rps, self.v_burst = v.get("rps"), v.get("burst", 3.0)
        self.v_lat_place = v.get("lat_place", 0.0)
        self.v_lat_cancel = v.get("lat_cancel", 0.0)
        self.tokens = self.v_burst
        self.req = collections.Counter()
        super().__init__(slug, smp, c, settle)
        self.tick = tick
        self.po_cnt = collections.Counter()
        self.locked_t = None
        self.min_worst = 0.0
        self.peak_lock = 0.0
        self.peak_inv = 0.0

    # ---- venue mechanics: every cancel and placement is a signed request
    @property
    def orders(self):
        return self._live

    @orders.setter
    def orders(self, new):
        new = list(new)
        if self._raw:
            self._live = new
            return
        if getattr(self, "_protect", False):
            # engine scope: the payoff reconcile branch runs before the
            # legacy side / admission cancels, so they never touch its bids
            ids0 = {id(o) for o in new}
            new += [o for o in self._live if o["kind"] == "payoff"
                    and id(o) not in ids0]
        ids = {id(o) for o in new}
        for o in self._live:
            if id(o) not in ids and o["qty"] - o["filled"] > 1e-9:
                self.req["cancel"] += 1           # critical: never deferred
                self._spend(1.0)
                if self.v_lat_cancel > 0:
                    o["die_at"] = self._now + self.v_lat_cancel
                    self._dying.append(o)
        self._live = new

    def _refill(self):
        if self.v_rps is None:
            return
        t = self._now
        last = getattr(self, "_tlast", t)
        self.tokens = min(self.v_burst, self.tokens + (t - last) * self.v_rps)
        self._tlast = t

    def _spend(self, n):
        if self.v_rps is not None:
            self._refill()
            self.tokens -= n

    def pauses(self, s):
        self._now = s.t
        return super().pauses(s)

    def place(self, s, side, px, q, kind):
        if self.v_rps is not None:
            self._refill()
            if self.tokens < 1.0:
                self.req["deferred"] += 1
                return False
        ok = super().place(s, side, px, q, kind)
        if ok:
            self.req["place"] += 1
            self._spend(1.0)
            o = self._live[-1]
            o["live_at"] = s.t + self.v_lat_place
            o["kind_payoff"] = kind == "payoff"
        return ok

    def do_fills(self, s0, s1):
        self._do_fills(s0, s1)
        pl = getattr(self, "_tc_pending", None)
        if pl is not None:
            self._tc_pending = None
            self._tc_exec(s1, pl)

    def _do_fills(self, s0, s1):
        """fills with latency: a new order rests only from live_at (queue
        measured then); a cancelled one can still fill until die_at."""
        live = [o for o in self._live if o.get("live_at", 0) <= s0.t + 1e-9]
        for o in live:
            if o.get("live_at", 0) > 0 and not o.get("_act"):
                o["_act"] = True
                if self.v_lat_place > 0:
                    bk, _t, _x = B.side_book(s0, o["side"])
                    o["qa"] = next((qq for pp, qq in bk
                                    if abs(pp - o["px"]) < 1e-9), 0.0)
        dying = [o for o in self._dying if o["die_at"] > s0.t]
        allo = self._live
        self._raw = True
        try:
            self._live = live + dying
            n0 = len(self.fills)
            super().do_fills(s0, s1)
            self.req["fills"] += len(self.fills) - n0
            for o in dying:
                if o["filled"] > o.get("_f0", 0.0) + 1e-9:
                    self.req["fill_after_cancel"] += 1
                    o["_f0"] = o["filled"]
        finally:
            self._raw = False
        self._live = [o for o in allo if o["qty"] - o["filled"] > 1e-9]
        self._dying = [o for o in dying if o["die_at"] > s1.t
                       and o["qty"] - o["filled"] > 1e-9]

    def _pcfg(self):
        """po_cfg with the post-lock policy (c["lock_mode"]):
        None = candidate (keep x current worst); "stop" = no buy once
        locked; ("floor", frac) = ratcheted protected floor
        peak_locked_worst x (1 - frac)."""
        cfg = self.c["po_cfg"]
        m = self.c.get("lock_mode")
        if isinstance(m, tuple) and m[0] == "floor_usd" and self.peak_lock > 0:
            # replay only: a new cycle may risk m[1] USD below the peak
            # locked profit (inside the existing residual / market caps)
            cfg = dict(cfg, floor_abs=D(str(round(self.peak_lock - m[1], 6))))
        if isinstance(m, tuple) and m[0] == "floor" and self.peak_lock > 0:
            cfg = dict(cfg, floor_abs=D(str(round(
                self.peak_lock * (1 - m[1]), 6))))
        return cfg

    def _stopped(self):
        return self.c.get("lock_mode") == "stop" and self.peak_lock > 0

    def _edge(self, prob, side, px):
        if prob is None:
            return None
        a = B.ADMIT(prob, side, D(str(round(px, 4))))
        if a.get("net") is None:
            return None
        return D(a["net"]) - D(str(self.c.get("po_as") or 0))

    def po_qty(self, prob, side, px, q, kind):
        """payoff size for a bid the controller admitted (shrink / drop)."""
        c = self.c
        if not c.get("payoff") or q < 0.01:
            return q
        if self._stopped():
            self.po_cnt["stop_at_lock"] += 1
            return 0.0
        e = self._edge(prob, side, px)
        ahead = [(o["side"], o["px"], o["qty"] - o["filled"]) for o in self.orders
                 if o["side"] == side and o["qty"] - o["filled"] > 1e-9]
        r = PO.buy_plan({k: D(str(round(v, 4))) for k, v in self.pos.items()},
                        {k: D(str(round(v, 6))) for k, v in self.cost.items()},
                        side, D(str(round(px, 4))), D(str(round(q, 2))), e,
                        self._pcfg(), step="0.01", ahead=ahead)
        if r["qty"] is None:                      # no fair: engine decision
            self.po_cnt["passthrough_no_fair_" + kind] += 1
            return q
        self.po_cnt[kind + ":" + r["why"]] += 1
        return float(r["qty"])

    # ---- ladder: B.Mkt.ladder with the tick and the payoff hook
    def ladder(self, s, prob, side, st_px, touch, cross, pause, sig):
        c = self.c
        TK = self.tick
        n = c["ladder"]
        other = "NO" if side == "YES" else "YES"
        partner = None
        if self.pos[other] > self.pos[side]:
            partner = self.avg(other)
        for o in self.orders:
            if o["side"] == other:
                partner = max(partner or 0, o["px"])
        capx = c.get("px_cap") is False
        target = None
        for k in range(0, 11):
            px = round(st_px - k * TK, 4)
            if px < float(B.RN1.PX_MIN):
                break
            if px > float(B.RN1.PX_MAX) or px >= cross[side] - 1e-9 or \
                    (not capx and partner is not None and px + partner > 0.97 + 1e-9) or \
                    not self.admit(prob, side, px):
                continue
            target = px
            break
        if self.anchor is None or self.anchor[0] != side:
            self.anchor = None if target is None else (side, target)
        elif target is not None:
            a = self.anchor[1]
            own_touch = any(o["side"] == side and abs(o["px"] - touch[side]) < 1e-9
                            for o in self.orders)
            if abs(target - a) > (n - 1) * TK + 1e-9 and not (target < a and own_touch):
                self.anchor = (side, target)
        if self.anchor is None:
            return
        a = self.anchor[1]
        nlev = n
        if c["alloc"] and sig is None:
            nlev = 1
        levels = [round(a - k * TK, 4) for k in range(nlev)]
        self.orders = [o for o in self.orders if o["kind"] in ("hedge", "reduce")
                       or o["side"] != side or any(abs(o["px"] - L) < 1e-9 for L in levels)]
        if c.get("payoff") and c.get("po_cancel"):
            # resting new-exposure bids the position no longer wants (each
            # judged with every OTHER resting same-side bid filled ahead)
            for o in [x for x in self.orders if x["kind"] == "open" and x["side"] == side]:
                rem = o["qty"] - o["filled"]
                saved = self.orders
                self.orders = [x for x in saved if x is not o]
                if self.po_qty(prob, side, o["px"], rem, "recheck") < rem - 1e-9:
                    self.po_cnt["cancel_resting"] += 1
                    continue
                self.orders = saved
        if pause:
            return
        for px in levels:
            if px < float(B.RN1.PX_MIN) or px >= cross[side] - 1e-9:
                continue
            if not capx and partner is not None and px + partner > 0.97 + 1e-9:
                continue
            if not self.admit(prob, side, px):
                continue
            have = sum(o["qty"] - o["filled"] for o in self.orders
                       if o["side"] == side and abs(o["px"] - px) < 1e-9)
            cq = c["clip"]
            if sig is not None:
                cq = float(B.DA.edge_qty(D(str(cq)), sig, D("0.01"), c["ecfg"]))
            miss = round(cq - have, 2)
            if miss < 0.01:
                continue
            miss = math.floor(self.po_qty(prob, side, px, miss, "open") * 100) / 100
            if miss < 0.01:
                continue
            if not self.place(s, side, px, miss, "open"):
                break

    def maker_pass(self, s, prob, pause, rate_h):
        self._prob = prob
        self._pause = pause
        self._protect = bool(self.c.get("engine_scope")) and prob is not None
        try:
            return super().maker_pass(s, prob, pause, rate_h)
        finally:
            self._protect = False

    # ---- taker payoff completion (maker accumulation / taker completion)
    def _tc_fee(self, fills):
        if self.c.get("tc_fee") == "ceil":
            # stress: exact theta*C*p(1-p) rounded UP to the cent per order
            th = FEES.taker_theta()
            ex = sum(th * D(str(q)) * D(str(p)) * (1 - D(str(p)))
                     for p, q in fills)
            return (ex * 100).to_integral_value(rounding="ROUND_CEILING") / 100
        return sum(FEES.taker_fee_order([(D(str(p)), D(str(q)))
                                         for p, q in fills]), D(0))

    def _tc_levels(self, s, side):
        if side == "YES":
            return [(round(p, 4), q) for p, q in s.asks]
        return [(round(1 - p, 4), q) for p, q in s.bids]

    def _tc_plan(self, s):
        pos = {k: D(str(round(v, 4))) for k, v in self.pos.items()}
        cost = {k: D(str(round(v, 6))) for k, v in self.cost.items()}
        st = PO.state(pos, cost, D(str(round(self.fees, 6))))
        if st["locked"] or st["short"] is None or st["gap"] <= 0:
            return None
        side = st["short"]
        r = PO.taker_complete(pos, cost, side, self._tc_levels(s, side),
                              self._tc_fee, st["gap"], step="0.01",
                              min_lock=str(self.c.get("tc_min", 0.005)),
                              fees=D(str(round(self.fees, 6))))
        if r["qty"] <= 0:
            return None
        q = float(r["qty"])
        lim = float(r["limit"])
        capped = float(lim) + max([self.avg("NO" if side == "YES" else "YES") or 0]) \
            > 0.97 + 1e-9
        if capped and not self.c.get("tc_nocap"):
            # the 0.97 pair-cost ceiling (final_gate) is kept for takers too
            self.po_cnt["tc_blocked_pair_cap"] += 1
            return None
        if not self.fits([(side, lim, q)]):
            self.po_cnt["tc_blocked_caps"] += 1
            return None
        return {"side": side, "limit": lim, "q": q, "t": s.t, "capped": capped,
                "exp_worst": float(r["after"]["worst"]),
                "worst0": float(st["worst"])}

    def _tc_exec(self, s, plan):
        side, lim, want = plan["side"], plan["limit"], plan["q"]
        fills, left = [], want
        for p, q in self._tc_levels(s, side):
            if p > lim + 1e-9 or left < 0.01:
                break
            t = round(min(left, q), 2)
            if t >= 0.01:
                fills.append((p, t))
                left = round(left - t, 2)
        if not fills:
            self.po_cnt["tc_ioc_nofill"] += 1
            return
        if left >= 0.01:
            self.po_cnt["tc_ioc_partial"] += 1
        f = float(self._tc_fee(fills))
        self.fees += f
        self.po_cnt["tc_fee_x1000"] += int(round(f * 1000))
        for p, t in fills:
            self.pos[side] += t
            self.cost[side] += t * p
            self.cash -= t * p
            self.fills.append((s.t, side, p, t, "taker_complete",
                               B.side_mid(s, side)))
        self.po_cnt["tc_filled"] += 1
        self.cnt["taker_complete_ct_x100"] += int(round(sum(t for _p, t in fills) * 100))
        st = PO.state({k: D(str(round(v, 4))) for k, v in self.pos.items()},
                      {k: D(str(round(v, 6))) for k, v in self.cost.items()},
                      D(str(round(self.fees, 6))))
        self.po_cnt["tc_locked_after" if st["locked"] else "tc_not_locked_after"] += 1
        if plan.get("capped"):
            # D: an opportunity the 0.97 cap would have blocked
            self.po_cnt["capD_filled"] += 1
            self.po_cnt["capD_locked" if st["locked"] else "capD_not_locked"] += 1
            self.po_cnt["capD_worst_after_x1000"] += int(round(float(st["worst"]) * 1000))

    def _tc_take_now(self, s, plan):
        """C: take the executable lock now when it beats the value of
        waiting for a maker completion:
            wait = p_fill * maker_lock - (1 - p_fill) * k * unmatched_usd
        p_fill = 1 - exp(-lam * T_rem): lam = this market's maker fill rate
        so far (fills per resting hour, prior 0.8/h from the FIT set),
        T_rem = time left (scheduled end; tape end as its proxy, capped
        2 h); maker_lock = the guaranteed P&L if the short side completes
        at its resting bid (or touch); k = expected residual give-up per
        unmatched dollar (0.15). Directional settlement value is taken as
        zero (no skill evidence)."""
        side = plan["side"]
        oth = "NO" if side == "YES" else "YES"
        pos = {k: D(str(round(v, 4))) for k, v in self.pos.items()}
        cost = {k: D(str(round(v, 6))) for k, v in self.cost.items()}
        gap = abs(self.pos["YES"] - self.pos["NO"])
        mine = [o["px"] for o in self.orders if o["side"] == side]
        pm = max(mine) if mine else B.side_book(s, side)[1]
        pp, cc = PO.after_buy(pos, cost, side, D(str(pm)), D(str(round(gap, 4))))
        mw = float(PO.state(pp, cc, D(str(round(self.fees, 6))))["worst"])
        t0 = self.smp[0].t
        mfills = sum(1 for f in self.fills if f[4] != "taker_complete")
        hrs = max(0.25, (s.t - t0) / 3600.0)
        lam = (mfills + 0.8 * 1.0) / (hrs + 1.0)
        trem = min(2.0, max(0.0, (self.smp[-1].t - s.t) / 3600.0))
        pf = 1 - math.exp(-lam * trem)
        unm = max(0.0, self.avg(oth) * gap) if self.avg(oth) else 0.0
        wait = pf * mw - (1 - pf) * 0.15 * unm
        return plan["exp_worst"] >= wait

    def _tc_pass(self, s):
        c = self.c
        if not (c.get("taker_complete") or c.get("tc_shadow")):
            return
        if getattr(self, "_tc_pending", None) is not None:
            return
        plan = self._tc_plan(s)
        key = (round(self.pos["YES"], 4), round(self.pos["NO"], 4))
        if plan is None:
            return
        if getattr(self, "_tc_seen", None) != key:
            self._tc_seen = key
            self.po_cnt["tc_opportunity_episodes"] += 1
        if not c.get("taker_complete"):
            return
        if c.get("tc_adaptive") and not self._tc_take_now(s, plan):
            self.po_cnt["tc_adaptive_wait"] += 1
            return
        if self.v_rps is not None:
            self._refill()
            if self.tokens < 1.0:
                self.po_cnt["tc_deferred_budget"] += 1
                return
        self.req["taker"] += 1
        self._spend(1.0)
        if c.get("tc_lat0"):
            self._tc_exec(s, plan)                # optimistic bound
        else:
            self._tc_pending = plan               # executes on next book

    # ---- hedges: B.Mkt.hedges with the tick and the payoff hook
    def hedges(self, s, touch, cross):
        c = self.c
        self._tc_pass(s)
        TK = self.tick
        prob = getattr(self, "_prob", None)
        # counterfactual only with a fair; without one the ceiling rule
        capx = c.get("px_cap") is False and prob is not None
        for side in ("YES", "NO"):
            other = "NO" if side == "YES" else "YES"
            unp = round(self.unpaired(side), 2)
            mine = [o for o in self.orders if o["side"] == side and o["kind"] in ("hedge", "reduce")]
            if unp < 0.01:
                self.orders = [o for o in self.orders if o not in mine]
                continue
            av = self.avg(other)
            px = None
            for k in range(0, 41):
                c_ = round(touch[side] - k * TK, 4)
                if c_ < float(B.RN1.PX_MIN):
                    break
                if (capx or c_ + av <= 0.97 + 1e-9) and c_ < cross[side] - 1e-9 and \
                        c_ <= float(B.RN1.PX_MAX):
                    px = c_
                    break
            want = unp
            if px is not None and (c.get("payoff") or capx):
                self.orders = [x for x in self.orders if x not in mine]
                want = math.floor(self.po_qty(prob, side, px, unp, "hedge") * 100) / 100
                mine = []
            if mine:
                o = mine[0]
                if o["kind"] == "reduce":
                    continue
                if px is not None and abs(o["px"] - px) < 1e-9 and \
                        abs((o["qty"] - o["filled"]) - want) < 0.011:
                    continue
                self.orders = [x for x in self.orders if x not in mine]
            if px is not None and want >= 0.01:
                self.place(s, side, px, want, "hedge")
        if c.get("active"):
            self.active(s, touch, cross)

    # ---- C: ACTIVE payoff-driven order generation (both sides)
    def active(self, s, touch, cross):
        saved, self._protect = getattr(self, "_protect", False), False
        try:
            return self._active(s, touch, cross)
        finally:
            self._protect = saved

    def _active(self, s, touch, cross):
        c = self.c
        if self._stopped():
            self.orders = [o for o in self.orders if o["kind"] != "payoff"]
            return
        TK = self.tick
        prob = getattr(self, "_prob", None)
        if prob is None or getattr(self, "_pause", None):
            # no fair: nothing new; pause: no new exposure (resting stay)
            if prob is None:
                self.orders = [o for o in self.orders if o["kind"] != "payoff"]
            return
        pos = {k: D(str(round(v, 4))) for k, v in self.pos.items()}
        cost = {k: D(str(round(v, 6))) for k, v in self.cost.items()}
        for side in ("YES", "NO"):
            other = "NO" if side == "YES" else "YES"
            if c.get("engine_scope") and c["ladder"] and \
                    self.anchor is not None and self.anchor[0] == side:
                # as the engine: the legacy ladder owns its side
                self.orders = [o for o in self.orders if not (
                    o["side"] == side and o["kind"] == "payoff")]
                continue
            prices = []
            for k in range(0, 5):
                p_ = round(touch[side] - k * TK, 4)
                if float(B.RN1.PX_MIN) <= p_ <= float(B.RN1.PX_MAX) and \
                        p_ < cross[side] - 1e-9:
                    prices.append(D(str(p_)))
            mine = [o for o in self.orders if o["side"] == side and o["kind"] == "payoff"]
            ahead = [(o["side"], o["px"], o["qty"] - o["filled"]) for o in self.orders
                     if o["side"] == side and o["kind"] != "payoff"
                     and o["qty"] - o["filled"] > 1e-9]
            gap = abs(self.pos["YES"] - self.pos["NO"])
            clip = c["clip"]
            if c.get("clip_usd") and prices:
                clip = round(c["clip_usd"] / float(prices[0]), 2)
            if c.get("fav_only") and side != self.fav and \
                    not self.pos[other] > self.pos[side] + 1e-9:
                # ablation: legacy side selection (favourite or pairing)
                self.orders = [o for o in self.orders if o not in mine]
                continue
            mq = D(str(round(max(clip, gap if self.pos[other] > self.pos[side] else 0), 2)))
            if c.get("fixed_qty"):
                mq = D(str(clip))                  # ablation: no adaptive size
            edge = (lambda p_, sd=side: self._edge(prob, sd, float(p_)))
            b = PO.best_bid(pos, cost, side, prices, edge,
                            mq, self._pcfg(), decay="0.5", step="0.01", ahead=ahead)
            live_mine = [o for o in mine if o not in self._dying]
            if c.get("hyst") and live_mine:
                o = live_mine[0]
                k = max(0, int(round((touch[side] - o["px"]) / TK)) - 2)
                rt = PO.retain(pos, cost, side, D(str(o["px"])),
                               D(str(round(o["qty"] - o["filled"], 2))), b,
                               edge, self._pcfg(), k_rest=k, step="0.01",
                               min_dj=str(c.get("min_dj", 0.01)))
                if rt["keep"]:
                    other_mine = [x for x in mine if x is not o]
                    if other_mine:
                        self.orders = [x for x in self.orders if x not in other_mine]
                    # the resting bid is still subject to the pair cap
                    partner = [x["px"] for x in self.orders if x["side"] == other
                               and x["qty"] - x["filled"] > 1e-9]
                    if self.pos[other] > self.pos[side] and self.pos[other] > 0:
                        partner.append(self.avg(other))
                    if not (partner and o["px"] + max(partner) > 0.97 + 1e-9):
                        self.po_cnt["hyst_keep"] += 1
                        continue
                self.po_cnt["reprice:" + rt["why"]] += 1
            if b is None:
                self.orders = [o for o in self.orders if o not in mine]
                continue
            px, q = float(b["px"]), float(b["qty"])
            if c.get("fixed_qty"):
                q = clip
            # legacy restrictions this candidate bypasses (reported)
            fav_ok = side == self.fav
            pair_ok = self.pos[other] > self.pos[side] + 1e-9
            if not fav_ok and not pair_ok:
                self.po_cnt["legacy_favourite_would_refuse"] += 1
            if not self.admit(prob, side, px) and not pair_ok:
                self.po_cnt["legacy_admission_would_refuse"] += 1
            if b["locks"]:
                self.po_cnt["candidate_locks_both"] += 1
            # SAFETY LIMITS KEPT: pair-cost ceiling (final_gate) and caps
            partner = []
            if self.pos[other] > self.pos[side] and self.pos[other] > 0:
                partner.append(self.avg(other))
            partner += [o["px"] for o in self.orders if o["side"] == other
                        and o["qty"] - o["filled"] > 1e-9]
            if partner and px + max(partner) > 0.97 + 1e-9:
                self.po_cnt["blocked_pair_cap"] += 1
                self.po_cnt["blocked_pair_cap_dj_x1000"] += int(float(b["dj"]) * 1000)
                self.orders = [o for o in self.orders if o not in mine]
                continue
            if mine and abs(mine[0]["px"] - px) < 1e-9 and \
                    abs((mine[0]["qty"] - mine[0]["filled"]) - q) < 0.011:
                continue
            self.orders = [o for o in self.orders if o not in mine]
            while q >= 0.01 and not self.fits([(side, px, q)]):
                q = math.floor(q * 50) / 100
            if q < 0.01:
                self.po_cnt["blocked_caps"] += 1
                continue
            self.place(s, side, px, q, "payoff")
            self.po_cnt["active_placed"] += 1

    def run(self):
        # track when both outcomes first become >= 0 (lock) and the worst
        # outcome reached (downside tail), sample by sample
        orig = self.do_fills

        self.cap_h = 0.0
        self.cap_max = 0.0

        def fills(s0, s1):
            dt = max(0.0, s1.t - s0.t)
            held = self.cost["YES"] + self.cost["NO"]
            rest = sum(o["px"] * (o["qty"] - o["filled"]) for o in self.orders)
            self.cap_h += (held + rest) * dt / 3600.0
            self.cap_max = max(self.cap_max, held + rest)
            orig(s0, s1)
            st = PO.state({k: D(str(round(v, 4))) for k, v in self.pos.items()},
                          {k: D(str(round(v, 6))) for k, v in self.cost.items()})
            w = float(st["worst"])
            self.min_worst = min(self.min_worst, w)
            if (self.pos["YES"] > 0 or self.pos["NO"] > 0) and w > 0:
                self.peak_lock = max(self.peak_lock, w)
            lk = bool((self.pos["YES"] > 0 or self.pos["NO"] > 0) and w >= 0)
            if lk and not getattr(self, "_was_lk", False):
                self.po_cnt["lock_cycles"] += 1
            self._was_lk = lk
            self.peak_inv = max(self.peak_inv, self.pos["YES"] + self.pos["NO"])
            if (self.pos["YES"] > 0 or self.pos["NO"] > 0) and w >= 0 and \
                    self.locked_t is None:
                self.locked_t = s1.t
        self.do_fills = fills
        r = super().run()
        st = PO.state({k: D(str(round(v, 4))) for k, v in self.pos.items()},
                      {k: D(str(round(v, 6))) for k, v in self.cost.items()})
        held = min(self.pos["YES"], self.pos["NO"])
        r.update(locked_ever=self.locked_t is not None,
                 locked_end=bool(st["worst"] >= 0 and (self.pos["YES"] or self.pos["NO"])),
                 worst_end=round(float(st["worst"]), 4),
                 min_worst=round(self.min_worst, 4),
                 pairs=round(held, 4),
                 residual_qty=round(abs(self.pos["YES"] - self.pos["NO"]), 4),
                 capital_usd=round(self.cost["YES"] + self.cost["NO"], 4),
                 capital_usd_h=round(self.cap_h, 4), capital_max=round(self.cap_max, 4),
                 po_cnt=dict(self.po_cnt), req=dict(self.req),
                 peak_lock=round(self.peak_lock, 4),
                 peak_inv=round(self.peak_inv, 4),
                 first_kind=self.fills[0][4] if self.fills else None,
                 first_side=self.fills[0][1] if self.fills else None,
                 sides_filled=len({f[1] for f in self.fills}),
                 fees_usd=round(self.fees, 4))
        if self.settle is not None:
            # residual result: the unpaired contracts at settlement against
            # their share of cost (pair cash = trade - residual)
            y = self.settle
            hs = "YES" if self.pos["YES"] > self.pos["NO"] else "NO"
            unp = abs(self.pos["YES"] - self.pos["NO"])
            av = self.avg(hs) or 0.0
            win = y if hs == "YES" else 1 - y
            r["residual_pnl"] = round(unp * (win - av), 4)
        return r


# ---------------------------------------------------------- configs
P0 = dict(vol_pause=0)
PV = dict(vol_pause=0.03)


def pocfg(risk, keep=0.5, hmax=0.02, open_risk=0):
    return {"risk": D(str(risk)), "keep": D(str(keep)),
            "hedge_max_cost": D(str(hmax)), "min_gain": D(0),
            "open_risk": D(str(open_risk))}


def build_configs():
    C = []
    for tag, pz in (("voloff", P0), ("volon", PV)):
        C.append(B.cfg("A_existing_" + tag, **pz))
        for r_, a_ in ((0.02, 0.005), (0.05, 0.01)):
            pc = pocfg(r_, hmax=0.02)
            C.append(B.cfg("B_shrink_r%g_as%g_%s" % (r_, a_, tag), payoff=True,
                           po_as=a_, po_cfg=pc, **pz))
            C.append(B.cfg("C_active_r%g_as%g_%s" % (r_, a_, tag), payoff=True,
                           active=True, po_as=a_, po_cfg=pc, **pz))
        for r_, a_ in ((0.05, 0.02), (0.1, 0.01), (0.02, 0.01)):
            C.append(B.cfg("C_active_r%g_as%g_%s" % (r_, a_, tag), payoff=True,
                           active=True, po_as=a_, po_cfg=pocfg(r_, hmax=0.02), **pz))
        # C without the legacy maker ladder: the payoff brain alone
        C.append(B.cfg("C_only_r0.05_as0.01_" + tag, payoff=True, active=True,
                       ladder=0, po_as=0.01, po_cfg=pocfg(0.05, hmax=0.02), **pz))
    return C


# venue mechanics: production signed budget is 1 req/s for the ACCOUNT
# (shared with reads, cancels and other markets; ~70% used live, 30 Nov);
# V1 gives one market 0.1 req/s (burst 3), V2 half that. Latencies are
# applied on 3 s samples: a new bid rests from the NEXT sample with the
# queue measured then; a cancelled bid can still fill for one more sample.
V1 = {"rps": 0.10, "burst": 3.0, "lat_place": 1.5, "lat_cancel": 1.5}
V2 = {"rps": 0.05, "burst": 2.0, "lat_place": 3.0, "lat_cancel": 3.0}
PICK = dict(payoff=True, active=True, engine_scope=True, po_as=0.01, po_cfg=pocfg(0.02, hmax=0.02))


def build_configs_v2():
    C = []
    for tag, pz in (("voloff", P0), ("volon", PV)):
        C.append(B.cfg("A_existing_ideal_" + tag, **pz))
        C.append(B.cfg("A_existing_V1_" + tag, venue=V1, **pz))
        C.append(B.cfg("C_nohyst_ideal_" + tag, **PICK, **pz))
        C.append(B.cfg("C_nohyst_V1_" + tag, venue=V1, **PICK, **pz))
        C.append(B.cfg("C_hyst_ideal_" + tag, hyst=True, **PICK, **pz))
        C.append(B.cfg("C_hyst_V1_" + tag, hyst=True, venue=V1, **PICK, **pz))
        C.append(B.cfg("C_hyst_V2_" + tag, hyst=True, venue=V2, **PICK, **pz))
        # attribution ablations (V1, hysteresis)
        C.append(B.cfg("C_hyst_V1_fixedqty_" + tag, hyst=True, venue=V1,
                       fixed_qty=True, **PICK, **pz))
        C.append(B.cfg("C_hyst_V1_favonly_" + tag, hyst=True, venue=V1,
                       fav_only=True, **PICK, **pz))
        # order size study (sim-only caps scaled: residual = 1 x order,
        # per market = 12 x order; production limits untouched)
        for usd in (1, 5, 10):
            caps = (12.0 * usd, float(usd))
            C.append(B.cfg("A_size%d_V1_%s" % (usd, tag), venue=V1,
                           clip=round(usd / 0.5, 2), caps=caps, **pz))
            C.append(B.cfg("C_size%d_V1_%s" % (usd, tag), hyst=True, venue=V1,
                           clip=round(usd / 0.5, 2), clip_usd=usd, caps=caps,
                           **PICK, **pz))
    return C


RC = dict(PICK, hyst=True, venue=V1, fav_only=True)


def build_configs_lock():
    C = []
    for tag, pz in (("voloff", P0), ("volon", PV)):
        C.append(B.cfg("RC_candidate_" + tag, **RC, **pz))
        C.append(B.cfg("L_stop_at_lock_" + tag, lock_mode="stop", **RC, **pz))
        C.append(B.cfg("L_continue_full_floor_" + tag,
                       lock_mode=("floor", 0.0), **RC, **pz))
        C.append(B.cfg("L_continue_risk50_" + tag,
                       lock_mode=("floor", 0.5), **RC, **pz))
        # entry study: entries generated by the payoff brain (no legacy
        # fixed-clip ladder opening) -- legacy side selection kept
        C.append(B.cfg("E_payoff_entry_" + tag, ladder=0, **RC, **pz))
        C.append(B.cfg("E_payoff_entry_full_floor_" + tag, ladder=0,
                       lock_mode=("floor", 0.0), **RC, **pz))
        C.append(B.cfg("L_new_cycle_risk10c_" + tag,
                       lock_mode=("floor_usd", 0.10), **RC, **pz))
        C.append(B.cfg("RC_V2_" + tag, **dict(RC, venue=V2), **pz))
        C.append(B.cfg("L_continue_full_floor_V2_" + tag,
                       lock_mode=("floor", 0.0), **dict(RC, venue=V2), **pz))
    return C


def build_configs_abcd():
    C = []
    for tag, pz in (("voloff", P0), ("volon", PV)):
        for fee in ("venue", "ceil"):
            f = dict(tc_fee=fee)
            C.append(B.cfg("A_maker_only_%s_%s" % (fee, tag), tc_shadow=True,
                           **f, **RC, **pz))
            C.append(B.cfg("B_taker_now_%s_%s" % (fee, tag), taker_complete=True,
                           **f, **RC, **pz))
            C.append(B.cfg("C_adaptive_%s_%s" % (fee, tag), taker_complete=True,
                           tc_adaptive=True, **f, **RC, **pz))
            C.append(B.cfg("D_nocap_min1c_%s_%s" % (fee, tag), taker_complete=True,
                           tc_nocap=True, tc_min=0.01, **f, **RC, **pz))
            C.append(B.cfg("D_nocap_min05c_%s_%s" % (fee, tag), taker_complete=True,
                           tc_nocap=True, tc_min=0.005, **f, **RC, **pz))
    return C


def build_configs_taker():
    C = []
    for tag, pz in (("voloff", P0), ("volon", PV)):
        C.append(B.cfg("M_maker_only_RC_" + tag, tc_shadow=True, **RC, **pz))
        C.append(B.cfg("T_taker_complete_" + tag, taker_complete=True, **RC, **pz))
        C.append(B.cfg("T_taker_complete_feeceil_" + tag, taker_complete=True,
                       tc_fee="ceil", **RC, **pz))
        C.append(B.cfg("T_taker_complete_V2_" + tag, taker_complete=True,
                       **dict(RC, venue=V2), **pz))
        C.append(B.cfg("T_taker_complete_lat0_" + tag, taker_complete=True,
                       tc_lat0=True, **RC, **pz))
        # existing controller + taker completion (is completion the fix?)
        C.append(B.cfg("A_maker_only_V1_" + tag, tc_shadow=True, venue=V1, **pz))
        C.append(B.cfg("A_taker_complete_V1_" + tag, taker_complete=True,
                       venue=V1, payoff=False, **pz))
    return C


SETS = (("FIT_28Nov_CFB_live", lambda: {**load_c("c09"), **load_c("c10")}),
        ("TEST_22Nov_NFL_NBA_live", load_t22),
        ("TEST_29Nov_pregame", load_x29))


def main():
    st = settlements()
    data = {nm: f() for nm, f in SETS}
    ticks = {}
    for nm, d in data.items():
        for sl, v in d.items():
            ticks[sl] = _tick_of([x.b for x in v] + [x.a for x in v])
    res_all = {"label": "SIMULATED from recorded public books; nothing filled, "
                        "nothing realized. Settlement = venue public final price.",
               "coverage": {}, "configs": {}}
    for nm, d in data.items():
        sel = {k: B.selectable(v) for k, v in d.items()}
        sel = {k: v for k, v in sel.items() if len(v) >= 10}
        res_all["coverage"][nm] = {
            "markets_in_tape": len(d), "selectable": len(sel),
            "with_settlement": sum(1 for k in sel if k in st),
            "market_hours": round(sum(sum((b.t - a.t) for a, b in zip(v, v[1:])
                                          if b.t - a.t <= 30) for v in sel.values()) / 3600, 3),
            "fair_ok_share": round(sum(1 for v in sel.values() for s in v
                                       if B.band(s) is not None)
                                   / max(1, sum(len(v) for v in sel.values())), 3),
            "ticks": dict(collections.Counter(ticks[k] for k in sel))}
    only = os.environ.get("PO_ONLY")
    confs = (build_configs_abcd() if os.environ.get("PO_ABCD") else
             build_configs_taker() if os.environ.get("PO_TAKER") else
             build_configs_lock() if os.environ.get("PO_LOCK") else
             build_configs_v2() if os.environ.get("PO_V2") else build_configs())
    caps0 = (B.RN1.PER_MARKET_USD, B.RN1.RESIDUAL_CAP_USD)
    for c in confs:
        if only and not any(x in c["name"] for x in only.split(",")):
            continue
        if c.get("caps"):
            B.RN1.PER_MARKET_USD = D(str(c["caps"][0]))
            B.RN1.RESIDUAL_CAP_USD = D(str(c["caps"][1]))
        else:
            B.RN1.PER_MARKET_USD, B.RN1.RESIDUAL_CAP_USD = caps0
        res_all["configs"][c["name"]] = {}
        for nm, d in data.items():
            res = []
            for sl, v in sorted(d.items()):
                sv = B.selectable(v)
                if len(sv) < 10:
                    continue
                B.TICK = ticks[sl]          # the base's hedge / reduce paths
                res.append(PMkt(sl, sv, c, st.get(sl), ticks[sl]).run())
            agg = B.aggregate(res)
            rows = [r for r in res if r["trade_pnl"] is not None]
            agg.update(
                residual_pnl_usd=round(sum(r.get("residual_pnl", 0) for r in rows), 4),
                pair_cash_usd=round(sum(r["trade_pnl"] - r.get("residual_pnl", 0)
                                        for r in rows), 4),
                locked_end_markets=sum(1 for r in rows if r["locked_end"]),
                locked_ever_markets=sum(1 for r in rows if r["locked_ever"]),
                traded_markets=sum(1 for r in rows if r["maker_contracts"] + r["taker_contracts"] > 0),
                worst_market_pnl=min([r["trade_pnl"] for r in rows] or [0]),
                min_worst_outcome=min([r["min_worst"] for r in rows] or [0]),
                capital_usd=round(sum(r["capital_usd"] for r in rows), 4),
                capital_usd_h=round(sum(r["capital_usd_h"] for r in rows), 4),
                capital_max_mkt=round(max([r["capital_max"] for r in rows] or [0]), 4),
                failed_sequences=sum(1 for r in rows if r.get("residual_pnl", 0) < -1e-9),
                residual_loss_usd=round(sum(min(0, r.get("residual_pnl", 0)) for r in rows), 4),
                po_cnt=dict(sum((collections.Counter(r["po_cnt"]) for r in rows),
                                collections.Counter())),
                req=dict(sum((collections.Counter(r.get("req") or {}) for r in res),
                             collections.Counter())))
            mh = agg.get("market_hours") or 0
            agg["requests_per_mh"] = round((agg["req"].get("place", 0) +
                                            agg["req"].get("cancel", 0)) / mh, 1) if mh else None
            agg["per_market"] = [{k: r.get(k) for k in (
                "slug", "hours", "settle", "maker_fills", "maker_contracts", "trade_pnl",
                "residual_pnl", "pairs", "residual_qty", "pos", "worst_end", "min_worst",
                "locked_ever", "locked_end", "worst_unmatched_usd", "peak_lock",
                "peak_inv", "first_kind", "first_side", "sides_filled",
                "fees_usd")} for r in res]
            res_all["configs"][c["name"]][nm] = agg
            print(c["name"], nm, json.dumps({k: agg[k] for k in (
                "markets", "traded_markets", "maker_fills", "contracts",
                "trade_pnl_settled_usd", "pair_cash_usd", "residual_pnl_usd",
                "net_per_ct_trade", "net_per_mh_trade", "worst_market_pnl",
                "locked_end_markets", "failed_sequences", "capital_usd_h")}))
            sys.stdout.flush()
    out = os.environ.get("PO_OUT") or os.path.join(HERE, "result.json")
    json.dump(res_all, open(out, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
