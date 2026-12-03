"""BTC5m dynamic payoff hybrid -- replay (research only; nothing trades).

    PO_BTC=<dir with aligned.jsonl.gz, q2s.jsonl.gz, late.jsonl.gz> \
        python3 analysis/l5/btc5m_payoff/sim_btc5m_payoff.py [out.json]

Inputs (from release/l5-btc5m-campaign-20261121j @ 82fef206a):
  TRAIN  analysis/l5/btc5m_accumulation/btc5m_aligned_20261112.jsonl.gz
         189 windows 11-11 21:03Z .. 11-12, ~2 s quotes, settled_outcome.
  TEST   analysis/l5/btc5m/evidence/recorder_2s_quotes_rest_20261117_20261120
         (UNSEEN: 11-17 .. 11-20, ~2 s) + recorder_late_quotes_* for the
         final quote. Outcome derived exactly as late_favourite_recorder_
         study.py: next window's to_beat vs this one's, cross-checked with
         the final quote (>= 0.90 / <= 0.10); disagreements excluded.

DATA LIMITS (stated, not modelled away): the public PMUS endpoint carries
top-of-book PRICES ONLY -- no sizes, no depth, no trade tape. Therefore:
  * MAKER fill (queue-conservative): a resting BUY at px on side S fills in
    full only when S's ask later trades THROUGH it (ask <= px - 1 tick).
    Touching (ask == px) is not a fill (unknown queue). Variant
    "touch" counts ask <= px as a fill (optimistic queue bound).
  * TAKER (IOC): decided on sample i, executed on the book `lat` samples
    later (~2 s each) at that ask if <= limit; depth unknown -> filled
    quantity = min(q, depth_mult x clip) (depth_mult 1.0; stress 0.5).
  * Placement live from the next sample; cancel effective after one sample
    (a cancelled bid can still fill during the following interval).
Fees: PMUS BTC5m taker fee 0.095 * C * p * (1-p) per order, venue cent
rounding (pmus_fees.taker_fee_order, theta 0.095); stress: rounded UP to
the cent. Maker fee 0; no rewards/rebates exist for these markets
(PMUS_BTC5M_VERIFIED_ECONOMICS.md) -> none counted.
Request budget: L5_BTC5M_MAX_ORDERS_PER_WINDOW = 50 submissions (places +
IOCs) per window; cancels free of that cap but counted.
Timing: no new exposure after 270 s; resting bids cancelled at 270 s
(CANCEL_LEAD_S 30); taker completion allowed until 290 s.
Caps (campaign 20261121H): clip $0.05, $0.30 per side, $0.10 unmatched,
$0.20 per window spend. Size study scales them (replay only).

Configs: A straddle ladder (archived controller shape: two-sided maker bids
below mid, maker complement at the 0.96 completion pair cost) -- an
approximation of the existing controller, NOT its decide();
B payoff ACTIVE maker accumulation (PO.best_bid / PO.retain, edge = side
mid - px - AS); C = B + taker completion now (PO.taker_complete);
D = B + adaptive maker/taker completion (remaining window time is exact);
E = C/D with the 0.96 pair-cost ceiling replaced (replay only) by a
fee-adjusted minimum guaranteed profit.
"""
from __future__ import annotations

import collections
import datetime as dt
import gzip
import json
import math
import os
import sys
from decimal import Decimal as D

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, ROOT)
from src import pmus_fees as FEES  # noqa: E402
from src import pmus_l5_payoff as PO  # noqa: E402

THETA = D(os.environ.get("PO_THETA", "0.095"))
TICK = 0.01
SIDES = ("UP", "DOWN")


# ------------------------------------------------------------------ data
def _f(x):
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def load_train(path):
    by = collections.defaultdict(list)
    out = {}
    for ln in gzip.open(path, "rt"):
        r = json.loads(ln)
        u = r.get("up") or {}
        if u.get("bid") is None or u.get("ask") is None:
            continue
        by[r["market"]].append((float(r["t_in_window_s"]), float(u["bid"]),
                                float(u["ask"])))
        if r.get("settled_outcome") in SIDES:
            out[r["market"]] = r["settled_outcome"]
    return {k: sorted(set(v)) for k, v in by.items() if k in out}, out


def _next_slug(slug):
    d = dt.datetime.strptime(slug[-16:], "%Y-%m-%d-%H%Mz") + dt.timedelta(minutes=5)
    return slug[:-16] + d.strftime("%Y-%m-%d-%H%Mz")


def load_test(q2s, late):
    by, tb = collections.defaultdict(list), {}
    for path in (q2s, late):
        for ln in gzip.open(path, "rt"):
            try:
                r = json.loads(ln)
            except ValueError:
                continue
            t, b, a = _f(r.get("t")), _f(r.get("bid")), _f(r.get("ask"))
            if r.get("closed") or t is None or b is None or a is None \
                    or not (0 <= t <= 300) or not (0 < b < a < 1):
                continue
            by[r["slug"]].append((t, b, a))
            if _f(r.get("to_beat")) is not None:
                tb.setdefault(r["slug"], _f(r.get("to_beat")))
    q2 = set()
    for ln in gzip.open(q2s, "rt"):
        try:
            q2.add(json.loads(ln)["slug"])
        except (ValueError, KeyError):
            pass
    smp, out, why = {}, {}, collections.Counter()
    for s, v in by.items():
        if s not in q2:
            continue
        v = sorted(set(v))
        a = "UP" if v[-1][1] >= 0.90 else "DOWN" if v[-1][2] <= 0.10 else None
        b = None
        if tb.get(s) is not None and tb.get(_next_slug(s)) is not None \
                and tb[s] != tb[_next_slug(s)]:
            b = "UP" if tb[_next_slug(s)] > tb[s] else "DOWN"
        o = b or a
        if a and b and a != b:
            why["outcome_disagree"] += 1
            continue
        if o is None:
            why["no_outcome"] += 1
            continue
        if len(v) < 30:
            why["sparse"] += 1
            continue
        smp[s], out[s] = v, o
    return smp, out, dict(why)


# ------------------------------------------------------------------ book
def book(row, side):
    """(bid, ask) of `side` in its own price."""
    _t, b, a = row
    return (b, a) if side == "UP" else (round(1 - a, 4), round(1 - b, 4))


def tfee(fills, mode):
    fl = [(D(str(round(p, 4))), D(str(round(q, 2)))) for p, q in fills]
    if mode == "ceil":
        ex = sum(THETA * q * p * (1 - p) for p, q in fl)
        return float((ex * 100).to_integral_value(rounding="ROUND_CEILING") / 100)
    return float(sum(FEES.taker_fee_order(fl, theta=THETA), D(0)))


# ------------------------------------------------------------------ window
class Win:
    def __init__(self, slug, smp, outcome, c):
        self.slug, self.smp, self.y, self.c = slug, smp, outcome, c
        self.pos = {s: 0.0 for s in SIDES}
        self.cost = {s: 0.0 for s in SIDES}
        self.fees = 0.0
        self.orders = []        # side, px, qty, live_at(idx), kind
        self.dying = []         # (order, until idx)
        self.pend = None        # taker plan
        self.subs = 0
        self.cnt = collections.Counter()
        self.cap_s = 0.0
        self.lock_cycles = 0
        self.entered = False
        self.sold_pnl = 0.0
        self.xq = []
        self.log = []
        self._lk = False
        self.peak_inv = 0.0

    # accounting -------------------------------------------------------
    def P(self):
        return ({"YES": D(str(round(self.pos["UP"], 4))),
                 "NO": D(str(round(self.pos["DOWN"], 4)))},
                {"YES": D(str(round(self.cost["UP"], 6))),
                 "NO": D(str(round(self.cost["DOWN"], 6)))})

    def st(self):
        p, c = self.P()
        return PO.state(p, c, D(str(round(self.fees, 6))))

    def sell(self, side, px, q, kind, taker):
        """REDUCE: sell `q` of held `side` at `px`. Realised vs average cost;
        a taker sale pays the venue-rounded fee."""
        q = round(min(q, self.pos[side]), 2)
        if q < 0.01:
            return
        av = self.avg(side)
        f = tfee([(px, q)], self.c["fee"]) if taker else 0.0
        self.pos[side] -= q
        self.cost[side] -= av * q
        if self.pos[side] < 1e-9:
            self.pos[side], self.cost[side] = 0.0, 0.0
        self.fees += f
        self.sold_pnl += q * (px - av)
        self.cnt["sell_" + kind] += 1
        self.cnt["sell_ct_x100"] += int(round(q * 100))
        self.cnt["sell_pnl_x1e4"] += int(round((q * (px - av) - f) * 1e4))

    def buy(self, side, px, q, kind):
        self.pos[side] += q
        self.cost[side] += q * px
        self.cnt["fill_" + kind] += 1
        _r = getattr(self, "_row", None)
        self.log.append((None if _r is None else _r[0], side, px, q, kind))
        self.cnt["ct_" + kind + "_x100"] += int(round(q * 100))
        # acquisition / adverse-selection ledger (x1e4 integers for Counter)
        r = getattr(self, "_row", None)
        if r is not None:
            b_, a_ = book(r, side)
            mid = (b_ + a_) / 2
            self.cnt["acq_cost_" + kind + "_x1e4"] += int(round(q * px * 1e4))
            self.cnt["acq_mid_" + kind + "_x1e4"] += int(round(q * mid * 1e4))
            self.cnt["acq_pay_" + kind + "_x1e4"] += int(round(
                q * (1.0 if side == self.y else 0.0) * 1e4))

    def avg(self, s):
        return self.cost[s] / self.pos[s] if self.pos[s] > 0 else None

    # caps (campaign) ---------------------------------------------------
    def fits(self, side, px, q):
        k = self.c["scale"]
        oth = "DOWN" if side == "UP" else "UP"
        rest = {s: sum(o["px"] * o["qty"] for o in self.orders
                       if o["side"] == s and o["kind"] != "sell")
                for s in SIDES}
        spend = sum(self.cost.values()) + sum(rest.values()) + px * q
        side_usd = self.cost[side] + rest[side] + px * q
        # unmatched: cost of the heavier side's excess after this order
        npos = dict(self.pos)
        npos[side] += q
        ncost = dict(self.cost)
        ncost[side] += px * q
        h = max(SIDES, key=lambda s: npos[s])
        lo = "DOWN" if h == "UP" else "UP"
        ex = npos[h] - npos[lo]
        unm = ex * (ncost[h] / npos[h]) if npos[h] > 0 else 0.0
        reduces = self.pos[oth] > self.pos[side] + 1e-9 and \
            self.pos[side] + q <= self.pos[oth] + 1e-9
        return spend <= 0.20 * k + 1e-9 and side_usd <= 0.30 * k + 1e-9 and \
            (unm <= 0.10 * k + 1e-9 or reduces)

    def pair_ok(self, side, px):
        """the 0.96 completion pair-cost ceiling for orders that pair held
        inventory (E replaces it in replay)."""
        oth = "DOWN" if side == "UP" else "UP"
        if self.pos[oth] <= self.pos[side] + 1e-9:
            return True
        if self.c.get("nocap"):
            return True
        return px + self.avg(oth) <= 0.96 + 1e-9

    # orders -------------------------------------------------------------
    def place(self, i, side, px, q, kind):
        if self.subs >= 50:
            self.cnt["budget_refused"] += 1
            return False
        if q < 0.01 or not self.fits(side, px, q):
            self.cnt["cap_refused"] += 1
            return False
        self.subs += 1
        self.cnt["place"] += 1
        self.orders.append({"side": side, "px": round(px, 2), "qty": round(q, 2),
                            "live": i + 1, "kind": kind})
        return True

    def cancel(self, i, o):
        self.orders.remove(o)
        self.dying.append((o, i + 1))
        self.cnt["cancel"] += 1

    def fills(self, i, row):
        self._row = row
        thr = 0.0 if self.c.get("touch") else TICK - 1e-9
        for o in list(self.orders) + [d for d, until in self.dying if until >= i]:
            if o["live"] > i:
                continue
            _b, a = book(row, o["side"])
            if o["kind"] == "sell":
                if _b >= o["px"] + thr:
                    self.sell(o["side"], o["px"], o["qty"], "maker", False)
                    if o in self.orders:
                        self.orders.remove(o)
                    else:
                        self.dying = [(d, u) for d, u in self.dying if d is not o]
                continue
            if a <= o["px"] - thr:
                self.buy(o["side"], o["px"], o["qty"], o["kind"])
                if o in self.orders:
                    self.orders.remove(o)
                else:
                    self.cnt["fill_after_cancel"] += 1
                    self.dying = [(d, u) for d, u in self.dying if d is not o]
        self.dying = [(d, u) for d, u in self.dying if u >= i]

    # taker completion -------------------------------------------------
    def tc_plan(self, i, row):
        st = self.st()
        if st["locked"] or st["short"] is None or st["gap"] <= 0:
            return None
        side = "UP" if st["short"] == "YES" else "DOWN"
        _b, a = book(row, side)
        dep = self.c.get("depth", 1.0) * self.c["clip_ct"](a)
        p, c = self.P()
        r = PO.taker_complete(p, c, st["short"], [(a, max(0.01, round(min(dep, float(st["gap"])), 2)))],
                              lambda fl: D(str(tfee(fl, self.c["fee"]))),
                              st["gap"], step="0.01",
                              min_lock=str(self.c.get("min_lock", 0.005)),
                              fees=D(str(round(self.fees, 6))))
        if r["qty"] <= 0:
            return None
        if not self.pair_ok(side, float(r["limit"])):
            self.cnt["tc_blocked_pair_cap"] += 1
            return None
        return {"side": side, "limit": float(r["limit"]), "q": float(r["qty"]),
                "worst": float(r["after"]["worst"])}

    def tc_exec(self, row, pl):
        _b, a = book(row, pl["side"])
        if a > pl["limit"] + 1e-9:
            self.cnt["tc_nofill_moved"] += 1
            return
        dep = self.c.get("depth", 1.0) * self.c["clip_ct"](a)
        q = round(min(pl["q"], max(dep, 0.01)), 2)
        if q < pl["q"] - 1e-9:
            self.cnt["tc_partial"] += 1
        f = tfee([(a, q)], self.c["fee"])
        self.fees += f
        self.buy(pl["side"], a, q, "taker")
        self.cnt["tc_filled"] += 1
        if self.st()["locked"]:
            self.cnt["tc_locked_after"] += 1

    def take_now(self, i, row, pl):
        """D: lock now if it beats waiting for the maker complement:
        p_fill * maker_lock - (1-p_fill) * k * unmatched$, p_fill from the
        exact time left in the window (lam = maker trade-through rate)."""
        t = row[0]
        side = pl["side"]
        mine = [o["px"] for o in self.orders if o["side"] == side]
        pm = max(mine) if mine else book(row, side)[0]
        p, c = self.P()
        gap = abs(self.pos["UP"] - self.pos["DOWN"])
        pp, cc = PO.after_buy(p, c, "YES" if side == "UP" else "NO", D(str(pm)),
                              D(str(round(gap, 2))))
        mw = float(PO.state(pp, cc, D(str(round(self.fees, 6))))["worst"])
        trem = max(0.0, 290 - t)
        pf = 1 - math.exp(-self.c.get("lam", 1 / 90.0) * trem)
        oth = "DOWN" if side == "UP" else "UP"
        unm = (self.avg(oth) or 0) * gap
        return pl["worst"] >= pf * mw - (1 - pf) * self.c.get("k_unm", 0.5) * unm

    # policies -----------------------------------------------------------
    def straddle(self, i, row):
        c = self.c
        t = row[0]
        mid = (row[1] + row[2]) / 2
        for side in SIDES:
            oth = "DOWN" if side == "UP" else "UP"
            m = mid if side == "UP" else 1 - mid
            if self.pos[oth] > self.pos[side] + 1e-9:
                px = round(min(0.96 - self.avg(oth), book(row, side)[0]), 2)
                q = round(self.pos[oth] - self.pos[side], 2)
                kind = "complement"
            else:
                if t > 270 or self.pos[side] > 0:
                    continue
                px = round(m - c["deep"], 2)
                q = c["clip_ct"](px)
                kind = "open"
            mine = [o for o in self.orders if o["side"] == side]
            if mine and abs(mine[0]["px"] - px) < 1e-9:
                continue
            for o in mine:
                self.cancel(i, o)
            if 0.01 <= px <= 0.99 and px < book(row, side)[1]:
                self.place(i, side, px, q, kind)

    def entry(self, i, row):
        """FIXED SMALL ENTRY (handoff 2026-12-03): while flat, the first
        $clip leg follows a fixed rule with no edge gate; once anything has
        filled, `active` (payoff logic) governs. Rules: early4060 (t<=60 s,
        side bid in [0.40, 0.60]), underdog (side mid < 0.5), favorite
        (side mid >= 0.5), simul (both sides). Maker joins the best bid
        post-only; taker-only lifts the ask once (IOC, real fee)."""
        c = self.c
        t = row[0]
        if t > 270:
            return
        rule = c["entry"]
        elig = []
        for side in SIDES:
            bid, ask = book(row, side)
            mid = (bid + ask) / 2
            if rule == "early4060":
                ok = t <= 60 and 0.40 <= bid <= 0.60
            elif rule == "underdog":
                ok = mid < 0.5
            elif rule == "favorite":
                ok = mid >= 0.5
            else:
                ok = True
            if ok and 0.01 <= bid and ask <= 0.99:
                elig.append((side, bid, ask))
        for side, bid, ask in elig:
            if c.get("exec") == "taker":
                if self.entered:
                    return
                q = round(c["clip_ct"](ask), 2)
                if q >= 0.01 and self.fits(side, ask, q) and self.subs < 50:
                    self.subs += 1
                    self.fees += tfee([(ask, q)], c["fee"])
                    self.buy(side, ask, q, "entry_taker")
                    self.entered = True
                return
            mine = [o for o in self.orders if o["side"] == side]
            if mine and abs(mine[0]["px"] - bid) < 1e-9:
                continue
            for o in mine:
                self.cancel(i, o)
            q = round(c["clip_ct"](bid), 2)
            if q >= 0.01 and self.fits(side, bid, q):
                self.place(i, side, bid, q, "entry")
        for side in SIDES:
            if side not in [e[0] for e in elig]:
                for o in [o for o in self.orders if o["side"] == side]:
                    self.cancel(i, o)

    def exits(self, i, row):
        """C/D: reduce the UNMATCHED excess of the heavy side. Never sells
        matched (locked) inventory; never acts while an IOC completion is
        pending."""
        c = self.c
        t = row[0]
        hs = max(SIDES, key=lambda s: self.pos[s])
        oth = "DOWN" if hs == "UP" else "UP"
        gap = round(self.pos[hs] - self.pos[oth], 2)
        sells = [o for o in self.orders if o["kind"] == "sell"]
        if gap < 0.01 or t >= 290:
            for o in sells:
                self.cancel(i, o)
            return
        bid, ask = book(row, hs)
        mode = c["exit"]
        if mode == "maker":
            want = round(ask, 2)
            if sells and abs(sells[0]["px"] - want) < 1e-9 \
                    and abs(sells[0]["qty"] - gap) < 1e-9:
                return
            for o in sells:
                self.cancel(i, o)
            if self.subs < 50 and 0.01 <= want <= 0.99:
                self.subs += 1
                self.orders.append({"side": hs, "px": want, "qty": gap,
                                    "live": i + 1, "kind": "sell"})
            return
        if self.xq:
            return
        go = False
        if mode == "ioc_late":
            go = t >= 240
        elif mode == "adaptive":
            # hold vs reduce on the payoff objective: EV at the book mid
            # (no assumed reversal, no assumed continuation) + risk x worst
            # outcome, real venue-rounded fee, executable bid. Completion is
            # the existing IOC path and runs first.
            mid = (bid + ask) / 2
            risk = float(c["po_cfg"]["risk"]) * c.get("exit_risk_mult", 1.0)
            st = self.st()
            worst = float(st["worst"])
            f = tfee([(bid, gap)], c["fee"])
            dev = gap * (bid - mid) - f
            o_y = float(st["pnl_yes"]); o_n = float(st["pnl_no"])
            heavy_yes = hs == "UP"
            ny = o_y - gap * (1 - bid) - f if heavy_yes else o_y + gap * bid - f
            nn = o_n + gap * bid - f if heavy_yes else o_n - gap * (1 - bid) - f
            go = dev + risk * min(ny, nn) > risk * worst
        if go and bid >= 0.01 and self.subs < 50:
            self.subs += 1
            lat = c.get("lat", 1)
            self.xq.append((i + max(lat, 0), hs, gap, round(bid, 2)))

    def exits_exec(self, i, row):
        while self.xq and self.xq[0][0] <= i:
            _j, side, q, lim = self.xq.pop(0)
            b, _a = book(row, side)
            if b + 1e-9 >= lim:           # price-limited IOC: no worse than lim
                self.sell(side, b, q, "ioc", True)
            else:
                self.cnt["sell_ioc_nofill"] += 1

    def active(self, i, row):
        c = self.c
        t = row[0]
        if c.get("entry") and not any(v > 0 for v in self.pos.values()):
            return self.entry(i, row)
        if c.get("exec") == "taker":
            return          # taker-only: no maker orders; IOC completes
        p, cst = self.P()
        st = self.st()
        cfg = c["po_cfg"]
        for side in SIDES:
            sk = "YES" if side == "UP" else "NO"
            bid, ask = book(row, side)
            mid = (bid + ask) / 2
            oth = "DOWN" if side == "UP" else "UP"
            reduces = self.pos[oth] > self.pos[side] + 1e-9
            mine = [o for o in self.orders if o["side"] == side
                    and o["kind"] != "sell"]
            if c.get("stop_add") and self.pos[side] > self.pos[oth] + 1e-9 \
                    and bid < (self.avg(side) or 0):
                # B: never ADD to the heavy side while it is marked below
                # its own average cost (deteriorating inventory)
                for o in mine:
                    self.cancel(i, o)
                self.cnt["stop_add_steps"] += 1
                continue
            if t > 270 or (st["locked"] and c.get("stop_at_lock")):
                for o in mine:
                    self.cancel(i, o)
                continue
            ks = (c["fixk"],) if c.get("fixk") is not None else range(5)
            prices = [round(bid - k * TICK, 2) for k in ks]
            prices = [x for x in prices if 0.01 <= x <= 0.99 and x < ask
                      and self.pair_ok(side, x)]
            gap = abs(self.pos["UP"] - self.pos["DOWN"]) if reduces else 0.0
            clip = c["clip_ct"](bid if bid > 0 else 0.5)
            # ADAPTIVE SIZING from the window's own state, never from past
            # losses: larger clips only once the position is LOCKED (sized
            # by locked profit) or on a side marked ABOVE its own cost.
            # Caps (`fits`) still bind every order.
            if c.get("lock_mult") and st["locked"]:
                clip *= c["lock_mult"]
            elif c.get("win_mult") and self.pos[side] > 0 \
                    and bid > (self.avg(side) or 1):
                clip *= c["win_mult"]
            mq = D(str(round(max(clip, gap), 2)))

            def edge(x, m=mid):
                return D(str(round(m - float(x) - c["as"], 6)))
            b = PO.best_bid(p, cst, sk, [D(str(x)) for x in prices], edge, mq,
                            cfg, step="0.01") if prices else None
            if mine:
                o = mine[0]
                k = max(0, int(round((bid - o["px"]) / TICK)) - 2)
                rt = PO.retain(p, cst, sk, D(str(o["px"])), D(str(o["qty"])), b,
                               edge, cfg, k_rest=k, step="0.01")
                if rt["keep"] and self.pair_ok(side, o["px"]):
                    self.cnt["hyst_keep"] += 1
                    continue
                for o in mine:
                    self.cancel(i, o)
            if b is not None:
                q = float(b["qty"])
                while q >= 0.01 and not self.fits(side, float(b["px"]), q):
                    q = math.floor(q * 50) / 100
                if q >= 0.01:
                    self.place(i, side, float(b["px"]), q, "payoff")

    # run ------------------------------------------------------------------
    def run(self):
        c = self.c
        lat = c.get("lat", 1)
        queue = []
        for i, row in enumerate(self.smp):
            self._row = row
            if i:
                dt_ = row[0] - self.smp[i - 1][0]
                held = sum(self.cost.values()) + sum(
                    o["px"] * o["qty"] for o in self.orders)
                self.cap_s += held * dt_
                self.fills(i, row)
                while queue and queue[0][0] <= i:
                    _j, pl = queue.pop(0)
                    self.tc_exec(row, pl)
            if self.c.get("exit"):
                self.exits_exec(i, row)
            st = self.st()
            lk = bool(st["locked"])
            if lk and not self._lk:
                self.lock_cycles += 1
            self._lk = lk
            self.peak_inv = max(self.peak_inv, sum(self.pos.values()))
            if row[0] >= 270:
                for o in list(self.orders):
                    self.cancel(i, o)
            if c["policy"] == "A":
                if row[0] < 270:
                    self.straddle(i, row)
            elif c["policy"] == "AC" and not any(v > 0 for v in self.pos.values()):
                # C: the original straddle's acquisition, unchanged, until
                # the first fill; the payoff brain manages everything after
                if row[0] < 270:
                    self.straddle(i, row)
            else:
                self.active(i, row)
                if self.c.get("exit") and not queue:
                    self.exits(i, row)
            if c.get("taker") and not queue and row[0] <= 290:
                pl = self.tc_plan(i, row)
                if pl and (not c.get("adaptive") or self.take_now(i, row, pl)):
                    if self.subs < 50:
                        self.subs += 1
                        self.cnt["ioc"] += 1
                        if lat <= 0:
                            self.tc_exec(row, pl)
                        else:
                            queue.append((i + lat, pl))
                    else:
                        self.cnt["budget_refused"] += 1
                elif pl:
                    self.cnt["tc_wait"] += 1
        return self.result()

    def result(self):
        y = self.y
        win = self.pos[y]
        spent = sum(self.cost.values())
        net = win - spent - self.fees + self.sold_pnl
        held = min(self.pos.values())
        hs = max(SIDES, key=lambda s: self.pos[s])
        unp = abs(self.pos["UP"] - self.pos["DOWN"])
        av = self.avg(hs) or 0.0
        # guaranteed (locked) part: matched pairs at their average costs
        pair = held * (1 - (self.avg("UP") or 0) - (self.avg("DOWN") or 0)) \
            if held > 0 else 0.0
        resid = unp * ((1.0 if hs == y else 0.0) - av) if unp > 0 else 0.0
        st = self.st()
        return {"slug": self.slug, "net": round(net, 6), "fees": round(self.fees, 6),
                "pair": round(pair - self.fees, 6), "resid": round(resid, 6),
                "traded": spent > 0, "locked_end": bool(st["locked"]),
                "worst_end": round(float(st["worst"]), 6),
                "contracts": round(sum(self.pos.values()), 4),
                "peak_inv": round(self.peak_inv, 4), "lock_cycles": self.lock_cycles,
                "cap_usd_s": round(self.cap_s, 4), "subs": self.subs,
                "failed": bool(unp > 1e-9 and resid < -1e-9),
                "sold": round(self.sold_pnl, 6),
                "cnt": dict(self.cnt), "log": self.log}


# ------------------------------------------------------------------ configs
def clip_fn(usd):
    return lambda px: round(usd / max(px, 0.05), 2)


def cfg(name, **kw):
    c = {"name": name, "policy": "B", "fee": "venue", "scale": 1.0,
         "clip_ct": clip_fn(0.05), "as": 0.01, "deep": 0.04, "lat": 1,
         "po_cfg": {"risk": D("0.02"), "keep": D("0.5"), "hedge_max_cost": D("0.02"),
                    "min_gain": D(0), "open_risk": D(0)}}
    c.update(kw)
    if "usd" in kw:
        c["clip_ct"] = clip_fn(kw["usd"])
        c["scale"] = kw["usd"] / 0.05
    return c


def configs(as_pick=None):
    C = []
    for a in ((as_pick,) if as_pick is not None else (0.0, 0.01, 0.02, 0.05)):
        C += [cfg("A_straddle", policy="A"),
              cfg("B_payoff_maker_as%g" % a, **{"as": a}),
              cfg("C_taker_now_as%g" % a, taker=True, **{"as": a}),
              cfg("D_adaptive_as%g" % a, taker=True, adaptive=True, **{"as": a}),
              cfg("E_C_nocap_min1c_as%g" % a, taker=True, nocap=True, min_lock=0.01, **{"as": a}),
              cfg("E_D_nocap_min1c_as%g" % a, taker=True, adaptive=True, nocap=True,
                  min_lock=0.01, **{"as": a})]
    return C


def sens(a):
    S = []
    for tag, kw in (("fee_ceil", {"fee": "ceil"}), ("lat0", {"lat": 0}), ("lat2", {"lat": 2}),
                    ("lat5", {"lat": 5}), ("depth_half", {"depth": 0.5}),
                    ("maker_touch", {"touch": True}),
                    ("usd0.25", {"usd": 0.25}), ("usd1", {"usd": 1.0}),
                    ("usd5", {"usd": 5.0})):
        S.append(cfg("A_straddle_" + tag, policy="A", **kw))
        S.append(cfg("D_adaptive_as%g_%s" % (a, tag), taker=True, adaptive=True,
                     **{"as": a}, **kw))
    return S


def agg(rows):
    tr = [r for r in rows if r["traded"]]
    n = len(rows)
    nets = [r["net"] for r in rows]
    m = sum(nets) / n if n else 0.0
    sd = (sum((x - m) ** 2 for x in nets) / (n - 1)) ** 0.5 if n > 1 else 0.0
    cnt = collections.Counter()
    for r in rows:
        cnt.update(r["cnt"])
    return {"windows": n, "traded": len(tr),
            "net_usd": round(sum(nets), 4), "net_per_window": round(m, 5),
            "net_per_window_ci95": [round(m - 1.96 * sd / n ** .5, 5),
                                    round(m + 1.96 * sd / n ** .5, 5)] if n > 1 else None,
            "pct_windows_locked_end": round(100 * sum(r["locked_end"] for r in rows) / n, 2) if n else 0,
            "pct_traded_locked_end": round(100 * sum(r["locked_end"] for r in tr) / len(tr), 1) if tr else 0,
            "locked_pair_usd": round(sum(r["pair"] for r in rows), 4),
            "directional_usd": round(sum(r["resid"] for r in rows), 4),
            "sold_pnl_usd": round(sum(r.get("sold", 0) for r in rows), 4),
            "residual_loss_usd": round(sum(min(0, r["resid"]) for r in rows), 4),
            "failed_sequences": sum(r["failed"] for r in rows),
            "lock_cycles": sum(r["lock_cycles"] for r in rows),
            "windows_2plus_cycles": sum(1 for r in rows if r["lock_cycles"] >= 2),
            "contracts_per_traded_window": round(sum(r["contracts"] for r in tr) / len(tr), 3) if tr else 0,
            "peak_inv_max": max([r["peak_inv"] for r in rows] or [0]),
            "capital_usd_h": round(sum(r["cap_usd_s"] for r in rows) / 3600, 4),
            "worst_window": round(min(nets or [0]), 4),
            "fees_usd": round(sum(r["fees"] for r in rows), 4),
            "submissions": sum(r["subs"] for r in rows),
            "cnt": dict(cnt)}


_DATA = None


def _one(args):
    ci, s = args
    c = _CONFS[ci]
    smp, out = _DATA
    return ci, Win(s, smp[s], out[s], c).run()


_CONFS = []


def run_set(confs, data):
    """windows are independent: run every (config, window) in a pool."""
    global _DATA, _CONFS
    import multiprocessing as mp
    smp, out = data
    _DATA, _CONFS = data, confs
    jobs = [(ci, s) for ci in range(len(confs)) for s in sorted(smp)]
    per = collections.defaultdict(list)
    with mp.get_context("fork").Pool(os.cpu_count()) as pool:
        for ci, r in pool.imap_unordered(_one, jobs, chunksize=16):
            per[ci].append(r)
    res = {}
    for ci, c in enumerate(confs):
        rows = sorted(per[ci], key=lambda r: r["slug"])
        res[c["name"]] = agg(rows)
        a = res[c["name"]]
        print(c["name"], a["windows"], a["traded"], a["net_usd"], a["net_per_window"],
              a["pct_traded_locked_end"], a["failed_sequences"], a["residual_loss_usd"],
              a["worst_window"], flush=True)
    return res


def main():
    ev = os.environ["PO_BTC"]
    train = load_train(os.path.join(ev, "aligned.jsonl.gz"))
    ts, to, why = load_test(os.path.join(ev, "q2s.jsonl.gz"), os.path.join(ev, "late.jsonl.gz"))
    out = {"label": "SIMULATED from top-of-book public quotes (no depth / no trade tape); "
                    "nothing filled, nothing realized.",
           "coverage": {"train_windows": len(train[0]), "test_windows": len(ts),
                        "test_excluded": why,
                        "train_up_share": round(sum(v == "UP" for v in train[1].values()) / len(train[1]), 3),
                        "test_up_share": round(sum(v == "UP" for v in to.values()) / len(to), 3)}}
    print(out["coverage"], flush=True)
    out["train"] = run_set(configs(), train)
    # pre-registered pick: AS by best TRAIN net of D (the adaptive candidate)
    ds = {k: v for k, v in out["train"].items() if k.startswith("D_adaptive")}
    pick = max(ds, key=lambda k: ds[k]["net_usd"])
    a = float(pick.split("as")[1])
    out["pick"] = {"rule": "AS = best TRAIN net of D_adaptive", "as": a}
    print("PICK", out["pick"], flush=True)
    out["test"] = run_set(configs(a), (ts, to))
    out["test_sensitivity"] = run_set(sens(a), (ts, to))
    json.dump(out, open(sys.argv[1] if len(sys.argv) > 1 else "result.json", "w"), indent=1)


if __name__ == "__main__":
    main()
