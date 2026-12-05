"""Sports phase 2: whole-position floor protection and profit-funded
accumulation (5 Dec 2026). REPLAY ONLY: nothing here is a fill or P&L.

A STYLISED replica of the existing sports payoff layer in ACTIVE mode
(PMUS_L5_PAYOFF=1, PMUS_L5_PAYOFF_ACTIVE=1), run on the settled markets of the
236-market recorded-book set. It does not reproduce the favourite ladder,
pauses or intl guard (those are in analysis/l5/sports/payoff_20261203). It
isolates the one question asked: what each floor rule does to the guarantee
that SURVIVES to settlement, and to settled P&L.

Controller (identical for every policy except the floor rule):
  * every STEP_S seconds, one maker bid per side at that side's touch
    (YES at the YES bid; NO at 1 - YES ask), size from a float port of
    src/pmus_l5_payoff.buy_plan (checked against the real function in
    self_check()): J = q*e + risk*min(O), risk 0.05, open_risk 0,
    hedge_max_cost 0.02 (the pre-registered 3 Dec pick), clip 1 contract,
    step 0.01;
  * e = fair_side - px - AS. fair = intl mid when an intl quote <= 10 s old
    with spread <= 0.05 exists in the tape, else the PMUS mid. AS = the
    30 s adverse-selection haircut measured on FIRST-HALF fills only;
  * caps: $12 spend per market incl. resting, |imbalance| x px <= $1
    including resting (the existing $1 joint residual), one order per side;
  * fills: CONSERVATIVE trade-through only (YES bid x fills when a later
    ask <= x - tick; NO bid y when a later YES bid >= 1 - y + tick), full
    size; a placed order is live after PLACE_LAT_S; a cancelled order can
    still fill for CANCEL_LAT_S (pending cancel); a requote = cancel+place.

Policies:
  a  KEEP=0.5  buy_plan floor = 0.5 x locked worst (the current default)
  b  KEEP=1    lock-preserve on new admissions only
  c  KEEP=1 + BTC5m _lock_protect: once locked (held, worst w > 0) every
     order that can still fill (pending cancels must stay in), every resting
     order (oldest first) and every new place (first) is kept only if the
     worst outcome over ALL 2^n fill states is >= w; > 8 orders: fail closed
     (cancel/withhold all), counted
  d  c + profit-funded accumulation: floor P = max(M, w - s) instead of w,
     M = min(w, 0.005) (protected positive floor),
       d_ev : s = sum over kept accumulation orders of q*(fair - px - AS)+
       d_fXX: s = f*w, f in {0.25, 0.5}
  placebo: policy a with each would-be fill dropped (order treated as gone)
     with probability p, p set so contracts match the target policy; 20 seeds

Usage:
  python3 -I scripts/l5_sports_eval/floor_policy_sim.py --repo . \
     --sev <x>/data/sports_evidence --rc1 <x>/analysis/l5/sports/rc1_completion_20261203 \
     --os <x>/analysis/sports/one_sided_20261201 \
     --out reports/evidence/sports_winwin_20261205/phase2
"""
import argparse
import collections
import datetime as dt
import glob
import gzip
import itertools
import json
import math
import os
import random
import sys
from multiprocessing import Pool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import winwin_opportunity as W  # noqa: E402

STEP_S = 15.0
PLACE_LAT_S = 1.0
CANCEL_LAT_S = 5.0
CLIP = 1.0
QSTEP = 0.01
RISK = 0.05
HMAX = 0.02
MKT_CAP = 12.0
RESID_CAP = 1.0
WW_MAX = 8
INTL_MAX_AGE = 10.0
SEEDS = 20

# reward $ per resting contract-hour, venue $ (PAID + SKIPPED) / our resting
# contract-hours, LIVE periods (REWARD_PAYOUT_GROUPING_20261202.md section 4)
REWARD_RATE_LIVE = {"CFB": 0.057, "tennis": 0.041, "NHL": 0.005,
                    "esports": 0.068, "table-tennis": 1.28, "NBA": 1e-6,
                    "NFL": None, "CBB": None, "soccer": None}


# ------------------------------------------------------------------ data
def _utc(x):
    return dt.datetime.fromtimestamp(float(x), dt.timezone.utc).replace(tzinfo=None)


def _iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def load(repo, sev, rc1, osdir):
    """slug -> list of (t, b, a, intl_mid or nan); starts; settlement."""
    st = W.settlements(repo, osdir, rc1)
    ticks = W.ticks(repo)
    rows = collections.defaultdict(list)
    starts, live_src = {}, {}

    def add(slug, t, b, a, ib, ia, ti, src):
        if b is None or a is None:
            return
        b, a = float(b), float(a)
        if not (0 < b < a < 1):
            return
        if not slug.startswith("aec-"):
            slug = "aec-" + slug
        im = float("nan")
        if ib is not None and ia is not None and ti is not None:
            ib, ia = float(ib), float(ia)
            if 0 < ib < ia < 1 and ia - ib <= 0.05 and \
                    abs(float(t) - float(ti)) <= INTL_MAX_AGE:
                im = (ib + ia) / 2
        rows[slug].append((float(t), b, a, im))
        live_src.setdefault(slug, src)

    for fn in sorted(glob.glob(os.path.join(
            repo, "analysis/l5/sports_wallets/cross_venue_2026112*.jsonl.gz"))):
        if fn.endswith("_slim.jsonl.gz"):
            continue
        for ln in gzip.open(fn, "rt"):
            d = json.loads(ln)
            if "games" in d or "starts" in d:
                for g in d.get("games") or []:
                    starts["aec-" + g["slug"]] = _iso(
                        g["start"].replace("+00", "+00:00"))
                for s_, t_ in (d.get("starts") or {}).items():
                    starts["aec-" + s_] = float(t_)
                continue
            if d.get("us") != "MARKET_STATE_OPEN":
                continue
            add(d["slug"], d.get("tu"), d.get("ub"), d.get("ua"), d.get("ib"),
                d.get("ia"), d.get("ti"), "wallets")
    fn = os.path.join(sev, "recordings", "cross_venue_20261129_1305-1605.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if "games" in d:
            for g in d["games"]:
                starts["aec-" + g["slug"]] = _iso(g["start"].replace("+00", "+00:00"))
            continue
        if d.get("us") != "MARKET_STATE_OPEN":
            continue
        add(d["slug"], d["tu"], d.get("ub"), d.get("ua"), d.get("ib"),
            d.get("ia"), d.get("ti"), "x29")
    fn = os.path.join(sev, "recordings", "tonight_quotes_20261122.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if d.get("us") != "MARKET_STATE_OPEN":
            continue
        # intl has no own timestamp here: not used as a fair
        add(d["slug"], d["t"], d.get("ub"), d.get("ua"), None, None, None, "t22")
    for fn in sorted(glob.glob(os.path.join(
            rc1, "tapes/rec_tennis/frames/tri_20261129T*.jsonl.gz"))):
        for ln in gzip.open(fn, "rt"):
            d = json.loads(ln)
            if "slug" not in d or d.get("us") != "MARKET_STATE_OPEN":
                continue
            add(d["slug"], d["tu"], d.get("ub"), d.get("ua"), d.get("ib"),
                d.get("ia"), d.get("ti"), "tri29")
    fn = os.path.join(rc1, "tapes/eecap/out/ee_20261202T18_2260.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if d.get("k") != "U" or d.get("us") != "MARKET_STATE_OPEN" or \
                not d.get("ub") or not d.get("ua"):
            continue
        add(d["s"], d["t"], max(d["ub"])[0], min(d["ua"])[0], None, None, None,
            "ee02")
    mk = {}
    for s, r in rows.items():
        if s not in st or len(r) < 20:
            continue
        r.sort()
        t = np.array([x[0] for x in r])
        tick = ticks.get(s) or W.tick_of([x[1] for x in r] + [x[2] for x in r])
        # phase: live when a known start precedes the sample; t22, tri29 and
        # ee02 are in-play recordings by construction; x29 is pregame
        src = live_src[s]
        if s in starts:
            live = t >= starts[s]
        elif src in ("t22", "tri29", "ee02"):
            live = np.ones(len(t), bool)
        elif src == "x29":
            live = np.zeros(len(t), bool)
        else:
            live = np.full(len(t), False)
        mk[s] = {"t": t, "b": np.array([x[1] for x in r]),
                 "a": np.array([x[2] for x in r]),
                 "im": np.array([x[3] for x in r]), "tick": tick,
                 "settle": st[s], "sport": W.sport_of(s), "live": live,
                 "phase_known": s in starts or src in ("t22", "tri29", "ee02",
                                                       "x29")}
    return mk


# --------------------------------------------- float port of PO.buy_plan
def outcomes(py, pn, c):
    return py - c, pn - c


def buy_plan_f(py, pn, cy, cn, side, px, max_q, e, risk, keep, floor_abs=None,
               ahead=(), step=QSTEP, open_risk=0.0, hmax=HMAX):
    """Float re-statement of src/pmus_l5_payoff.buy_plan (fees 0, maker)."""
    for s_, p_, q_ in ahead:
        if s_ == "YES":
            py += q_
            cy += p_ * q_
        else:
            pn += q_
            cn += p_ * q_
    c = cy + cn
    oy, on = py - c, pn - c
    worst = min(oy, on)
    held = py > 0 or pn > 0
    locked = held and worst >= 0
    short = None if oy == on else ("YES" if oy < on else "NO")
    gap = abs(oy - on)
    top = math.floor(max_q / step + 1e-9) * step
    if not (0 < px < 1) or top <= 0:
        return 0.0, "nothing_to_size"
    flat = not held
    r = open_risk if flat else risk
    is_short = short == side
    g = gap if is_short else 0.0
    if e < 0:
        if not is_short:
            return 0.0, "negative_edge_not_a_hedge"
        if -e > hmax:
            return 0.0, "hedge_too_expensive"
        top = min(top, math.floor(g / step + 1e-9) * step)
        if top <= 0:
            return 0.0, "nothing_to_hedge"
    floor = keep * worst if locked and worst > 0 else None
    if floor_abs is not None and locked:
        floor = floor_abs

    def outc(q):
        if side == "YES":
            return py + q - c - px * q, pn - c - px * q
        return py - c - px * q, pn + q - c - px * q

    def j(o, q):
        return q * e + r * min(o)

    o_side, o_oth = (oy, on) if side == "YES" else (on, oy)
    fq = lambda x: math.floor(x / step + 1e-9) * step if x > 0 else 0.0  # noqa
    cands = {0.0, top}
    if is_short and g > 0:
        cands.add(fq(g))
    if o_side < 0:
        cands.add(fq(-o_side / (1 - px)))
    if o_oth > 0:
        cands.add(fq(o_oth / px))
    if floor is not None and o_oth > floor:
        cands.add(fq((o_oth - floor) / px))
    cands |= {round(x + step, 10) for x in cands}
    j0 = j((oy, on), 0.0)
    bq, bj = 0.0, j0
    for q in sorted(x for x in cands if 0 < x <= top + 1e-12):
        o = outc(q)
        if floor is not None and min(o) < floor - 1e-12:
            continue
        jj = j(o, q)
        if jj > bj + 1e-12:
            bq, bj = q, jj
    return bq, ("ok" if bq > 0 else "no_value")


def self_check():
    """The float port agrees with src.pmus_l5_payoff.buy_plan."""
    sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
    from decimal import Decimal as D
    from src import pmus_l5_payoff as PO
    rnd = random.Random(7)
    bad = 0
    for _ in range(3000):
        py, pn = rnd.choice([0, 0, 1, 2, 3.5]), rnd.choice([0, 1, 2, 3])
        cy, cn = py * rnd.uniform(0.2, 0.8), pn * rnd.uniform(0.2, 0.8)
        side = rnd.choice(["YES", "NO"])
        px = round(rnd.uniform(0.05, 0.95), 2)
        e = round(rnd.uniform(-0.04, 0.05), 3)
        keep = rnd.choice([0.5, 1.0])
        q1, _ = buy_plan_f(py, pn, cy, cn, side, px, 1.0, e, RISK, keep)
        r = PO.buy_plan({"YES": D(str(py)), "NO": D(str(pn))},
                        {"YES": D(repr(cy)), "NO": D(repr(cn))}, side,
                        D(str(px)), D("1"), D(str(e)),
                        {"risk": D(str(RISK)), "open_risk": D(0),
                         "keep": D(str(keep)), "hedge_max_cost": D(str(HMAX)),
                         "min_gain": D(0)}, step="0.01")
        if abs(float(r["qty"] or 0) - q1) > 0.011:
            bad += 1
    return bad


# ------------------------------------------------------- vertex machinery
def worst_vertices(py, pn, c, orders):
    """min over every fill subset of `orders` [(side, px, q)] of the worse
    settlement outcome (BTC5m _ww_outcomes over 2^n states)."""
    w = min(py - c, pn - c)
    n = len(orders)
    for m in range(1, 1 << n):
        y, no, cc = py, pn, c
        for j in range(n):
            if m >> j & 1:
                s, p, q = orders[j]
                cc += p * q
                if s == "YES":
                    y += q
                else:
                    no += q
        w = min(w, y - cc, no - cc)
    return w


# ------------------------------------------------------------ simulator
class Sim:
    def __init__(self, m, policy, AS, seed=None, drop_p=0.0, AS_s=None):
        self.m, self.pol, self.AS = m, policy, AS
        # haircut inside the surplus s of policy d_ev (default: same as AS)
        self.AS_s = AS if AS_s is None else AS_s
        self.rng = random.Random(seed)
        self.drop_p = drop_p
        self.py = self.pn = self.cy = self.cn = 0.0
        self.orders = []          # dict(side, px, q, live_at, dead_at, placed_locked, id)
        self.oid = 0
        self.log = collections.Counter()
        self.peak_w = 0.0
        self.first_lock_t = None
        self.acc_after_lock = 0.0
        self.rest_ch = 0.0        # resting contract-hours (both sides)
        self.rest_ch_live = 0.0
        self.fills = []           # (t, side, px, q, markout30 info)
        self.floor_lower = {"placed_locked": 0, "placed_before": 0,
                            "usd_locked": 0.0, "usd_before": 0.0}

    # -- state helpers
    def c(self):
        return self.cy + self.cn

    def worst(self):
        return min(self.py - self.c(), self.pn - self.c())

    def held(self):
        return self.py > 0 or self.pn > 0

    def locked_w(self):
        w = self.worst()
        return w if self.held() and w > 0 else None

    # -- fills over raw samples in (t0, t1]
    def fill_pass(self, i0, i1):
        m = self.m
        tick = m["tick"]
        t, b, a = m["t"], m["b"], m["a"]
        events = []
        for o in self.orders:
            lo = max(i0, int(np.searchsorted(t, o["live_at"], "left")))
            hi = i1 if o["dead_at"] is None else \
                min(i1, int(np.searchsorted(t, o["dead_at"], "right")))
            if hi <= lo:
                continue
            if o["side"] == "YES":
                hit = a[lo:hi] <= o["px"] - tick + 1e-9
            else:
                hit = b[lo:hi] >= 1 - o["px"] + tick - 1e-9
            if hit.any():
                events.append((lo + int(np.argmax(hit)), o))
        for idx, o in sorted(events, key=lambda x: (x[0], x[1]["id"])):
            self.orders.remove(o)
            if self.drop_p and self.rng.random() < self.drop_p:
                self.log["placebo_dropped"] += 1
                continue
            wb = self.worst() if self.held() else None
            lockb = self.locked_w()
            if o["side"] == "YES":
                self.py += o["q"]
                self.cy += o["px"] * o["q"]
            else:
                self.pn += o["q"]
                self.cn += o["px"] * o["q"]
            wa = self.worst()
            if lockb is not None and wa < wb - 1e-12:
                k = "placed_locked" if o["placed_locked"] else "placed_before"
                self.floor_lower[k] += 1
                self.floor_lower["usd_" + k.split("_")[1]] += wb - wa
            if lockb is not None:
                self.acc_after_lock += o["q"]
            self.fills.append((float(t[idx]), o["side"], o["px"], o["q"], idx,
                               o.get("e", 0.0) + self.AS))
            self.log["fills"] += 1
            lw = self.locked_w()
            if lw is not None:
                if self.first_lock_t is None:
                    self.first_lock_t = float(t[idx])
                self.peak_w = max(self.peak_w, lw)

    # -- decision
    def fair(self, i):
        m = self.m
        mid = (m["b"][i] + m["a"][i]) / 2
        im = m["im"][i]
        return im if not math.isnan(im) else mid

    def want(self, i, T):
        m = self.m
        f = self.fair(i)
        w = self.locked_w()
        pol = self.pol
        keep = 0.5 if pol == "a" else 1.0
        out = {}
        for side in ("YES", "NO"):
            px = m["b"][i] if side == "YES" else 1 - m["a"][i]
            px = round(px, 6)
            fs = f if side == "YES" else 1 - f
            e = fs - px - self.AS
            e_s = fs - px - self.AS_s
            # caps
            rest_cost = sum(o["px"] * o["q"] for o in self.orders
                            if o["dead_at"] is None)
            room = (MKT_CAP - self.c() - rest_cost) / px
            ps = self.py if side == "YES" else self.pn
            po = self.pn if side == "YES" else self.py
            rs = sum(o["q"] for o in self.orders if o["side"] == side
                     and o["dead_at"] is None)
            imb_room = RESID_CAP / px - (ps + rs - po)
            mq = max(0.0, min(CLIP, room, imb_room))
            if mq < QSTEP:
                continue
            ahead = [(o["side"], o["px"], o["q"]) for o in self.orders
                     if o["side"] == side and o["dead_at"] is None]
            floor_abs = None
            if pol == "d_ev" and w is not None:
                floor_abs = min(w, 0.005)      # shrunk to max(M, w - q*e) below
            elif pol.startswith("d") and w is not None:
                floor_abs = self.acc_floor(w, [])
            q, _ = buy_plan_f(self.py, self.pn, self.cy, self.cn, side, px, mq,
                              e, RISK, keep, floor_abs=floor_abs, ahead=ahead)
            if pol == "d_ev" and w is not None and q > 0:
                # s depends on q: shrink until worst >= max(M, w - q*e+)
                while q >= QSTEP:
                    fl = max(min(w, 0.005), w - q * max(e_s, 0.0))
                    oy, on = outcomes(self.py + (q if side == "YES" else 0),
                                      self.pn + (q if side == "NO" else 0),
                                      self.c() + px * q)
                    if min(oy, on) >= fl - 1e-12 or \
                            min(oy, on) >= self.worst() - 1e-12:
                        break
                    q = round(q - QSTEP, 10)
            if q >= QSTEP:
                out[side] = (px, round(q, 2), e, e_s)
        return out

    def acc_floor(self, w, kept, extra=None):
        """policy d floor P = max(M, w - s)."""
        M = min(w, 0.005)
        if self.pol == "d_ev":
            s = sum(q * max(e, 0.0) for (_s, _p, q, e) in kept)
            if extra is not None and extra[2] is not None:
                s += extra[2] * max(extra[3], 0.0)
            return max(M, w - s)
        f = float(self.pol.split("_f")[1]) / 100.0
        return max(M, w - f * w)

    def step(self, i, T):
        w = self.locked_w()
        want = self.want(i, T)
        live = [o for o in self.orders if o["dead_at"] is None]
        pend = [o for o in self.orders if o["dead_at"] is not None]
        cancels, places = [], []
        for side in ("YES", "NO"):
            cur = [o for o in live if o["side"] == side]
            wv = want.get(side)
            keep_cur = None
            for o in cur:
                if wv is not None and abs(o["px"] - wv[0]) < 1e-9 and \
                        o["q"] <= wv[1] + 1e-9 and keep_cur is None:
                    keep_cur = o
                else:
                    cancels.append(o)
            if wv is not None and keep_cur is None:
                places.append({"side": side, "px": wv[0], "q": wv[1], "e": wv[2],
                               "e_s": wv[3]})
        # ---- lock protection (c, d)
        if self.pol in ("c",) or self.pol.startswith("d"):
            if w is not None:
                must = [(o["side"], o["px"], o["q"]) for o in pend + cancels]
                kept = list(must)
                kept_acc = []
                floor0 = w if self.pol == "c" else self.acc_floor(w, [])
                if len(must) > WW_MAX:
                    self.log["fail_closed"] += 1
                    places = []
                    cancels = live
                else:
                    if worst_vertices(self.py, self.pn, self.c(), must) < floor0 - 1e-12:
                        self.log["pending_risk"] += 1
                    newp = []
                    for p in places:
                        t_ = (p["side"], p["px"], p["q"])
                        if len(kept) + 1 > WW_MAX:
                            self.log["withheld_fail_closed"] += 1
                            continue
                        fl = w if self.pol == "c" else self.acc_floor(
                            w, kept_acc, extra=(p["side"], p["px"], p["q"], p["e_s"]))
                        if worst_vertices(self.py, self.pn, self.c(), kept + [t_]) >= fl - 1e-12:
                            kept.append(t_)
                            kept_acc.append((p["side"], p["px"], p["q"], p["e_s"]))
                            newp.append(p)
                        else:
                            self.log["withheld"] += 1
                    places = newp
                    f_now = self.fair(i)
                    for o in sorted([o for o in live if o not in cancels],
                                    key=lambda o: o["live_at"]):
                        t_ = (o["side"], o["px"], o["q"])
                        e_o = (f_now if o["side"] == "YES" else 1 - f_now) - o["px"] - self.AS_s
                        fl = w if self.pol == "c" else self.acc_floor(
                            w, kept_acc, extra=(o["side"], o["px"], o["q"], e_o))
                        if len(kept) + 1 <= WW_MAX and worst_vertices(
                                self.py, self.pn, self.c(), kept + [t_]) >= fl - 1e-12:
                            kept.append(t_)
                            kept_acc.append((o["side"], o["px"], o["q"], e_o))
                        else:
                            cancels.append(o)
                            self.log["protect_cancel"] += 1
        for o in cancels:
            if o["dead_at"] is None:
                o["dead_at"] = T + CANCEL_LAT_S
                self.log["cancels"] += 1
        for p in places:
            self.oid += 1
            self.orders.append({"side": p["side"], "px": p["px"], "q": p["q"],
                                "e": p["e"],
                                "live_at": T + PLACE_LAT_S, "dead_at": None,
                                "placed_locked": w is not None, "id": self.oid})
            self.log["places"] += 1

    def run(self):
        m = self.m
        t = m["t"]
        grid = np.arange(t[0], t[-1], STEP_S)
        idx = np.searchsorted(t, grid, "right") - 1
        prev_i = 0
        prev_T = t[0]
        for T, i in zip(grid, idx):
            i = max(int(i), 0)
            self.fill_pass(prev_i, i + 1)
            # drop dead orders
            self.orders = [o for o in self.orders
                           if o["dead_at"] is None or o["dead_at"] > T]
            dtw = (T - prev_T) / 3600.0
            q_rest = sum(o["q"] for o in self.orders if o["dead_at"] is None)
            self.rest_ch += q_rest * dtw
            if m["live"][i]:
                self.rest_ch_live += q_rest * dtw
            prev_T = T
            self.step(i, T)
            prev_i = i + 1
        self.fill_pass(prev_i, len(t))
        return self.result()

    def result(self):
        s = self.m["settle"]
        pnl = self.py * s + self.pn * (1 - s) - self.c()
        mq = min(self.py, self.pn)
        avg_y = self.cy / self.py if self.py else 0.0
        avg_n = self.cn / self.pn if self.pn else 0.0
        pair = mq * (1 - avg_y - avg_n)
        fw = self.worst() if self.held() else 0.0
        return {"pnl": pnl, "pair": pair, "resid": pnl - pair,
                "contracts": self.py + self.pn, "py": self.py, "pn": self.pn,
                "cost": self.c(), "ever_locked": self.first_lock_t is not None,
                "peak_w": self.peak_w, "final_w": fw,
                "survived": self.held() and fw > 0,
                "lost_lock": self.first_lock_t is not None and fw <= 0,
                "acc_after_lock": self.acc_after_lock,
                "floor_lower": dict(self.floor_lower),
                "rest_ch": self.rest_ch, "rest_ch_live": self.rest_ch_live,
                "log": dict(self.log), "fills": self.fills}


# ------------------------------------------------------------- drivers
def markout_AS(mk, slugs):
    """30 s adverse selection of conservative maker fills (policy a, AS 0):
    mean over filled contracts of (edge at the placing decision, fair - px)
    minus (the side's PMUS mid 30 s after the fill - px). It charges both
    the trade-through selection and the 30 s drift."""
    xs = []
    for s in slugs:
        m = mk[s]
        r = Sim(m, "a", 0.0).run()
        t = m["t"]
        for (tf, side, px, q, i, e_dec) in r["fills"]:
            j = int(np.searchsorted(t, tf + 30.0))
            if j >= len(t):
                continue
            f1 = (m["b"][j] + m["a"][j]) / 2
            mo = (f1 if side == "YES" else 1 - f1) - px
            xs.extend([e_dec - mo] * max(1, int(round(q))))
    return (float(np.mean(xs)) if xs else 0.0), len(xs)


_MK = None


def _init(mk):
    global _MK
    _MK = mk


def _job(args):
    slug, pol, AS, seed, p, AS_s = args
    r = Sim(_MK[slug], pol, AS, seed=seed, drop_p=p, AS_s=AS_s).run()
    r.pop("fills")
    return slug, pol, seed, p, r


def agg(rows, mk):
    n = len(rows)
    if not n:
        return None
    pn = np.array([r["pnl"] for r in rows])
    out = {
        "markets": n,
        "contracts": round(sum(r["contracts"] for r in rows), 2),
        "settled_replay_usd": round(float(pn.sum()), 3),
        "pair_usd": round(sum(r["pair"] for r in rows), 3),
        "resid_usd": round(sum(r["resid"] for r in rows), 3),
        "ever_locked": sum(r["ever_locked"] for r in rows),
        "survived_locked": sum(r["survived"] for r in rows),
        "lost_locks": sum(r["lost_lock"] for r in rows),
        "peak_lock_usd": round(sum(r["peak_w"] for r in rows), 3),
        "survived_guarantee_usd": round(sum(r["final_w"] for r in rows
                                            if r["survived"]), 4),
        "acc_contracts_while_locked": round(sum(r["acc_after_lock"] for r in rows), 2),
        "floor_lower_fills_placed_locked": sum(r["floor_lower"]["placed_locked"] for r in rows),
        "floor_lower_fills_placed_before": sum(r["floor_lower"]["placed_before"] for r in rows),
        "floor_lower_usd": round(sum(r["floor_lower"]["usd_locked"] +
                                     r["floor_lower"]["usd_before"] for r in rows), 4),
        "pending_risk_steps": sum(r["log"].get("pending_risk", 0) for r in rows),
        "fail_closed": sum(r["log"].get("fail_closed", 0) for r in rows),
        "protect_cancels": sum(r["log"].get("protect_cancel", 0) for r in rows),
        "withheld": sum(r["log"].get("withheld", 0) for r in rows),
        "max_cost_usd": round(max(r["cost"] for r in rows), 2),
        "rest_ch": round(sum(r["rest_ch"] for r in rows), 1),
        "rest_ch_live": round(sum(r["rest_ch_live"] for r in rows), 1),
    }
    if n >= 3:
        out["t_mkt"] = round(float(pn.mean() / (pn.std(ddof=1) / math.sqrt(n))), 2) \
            if pn.std(ddof=1) > 0 else None
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--sev", required=True)
    ap.add_argument("--rc1", required=True)
    ap.add_argument("--os", dest="osdir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--as-admit", default="measured",
                    help="admission haircut: 'measured' (H1 30 s markout) or USD")
    ap.add_argument("--as-surplus", default="measured",
                    help="d_ev surplus haircut: 'measured' (H1 replay markout) "
                         "or USD (sensitivity, e.g. the live 30 s markout "
                         "0.0036 from 197 real fills; never fitted on H2)")
    ap.add_argument("--tag", default="measured")
    A = ap.parse_args()
    os.makedirs(A.out, exist_ok=True)
    bad = self_check()
    print("self_check float buy_plan vs src.pmus_l5_payoff.buy_plan: "
          "%d / 3000 disagree" % bad)
    mk = load(A.repo, A.sev, A.rc1, A.osdir)
    slugs = sorted(mk, key=lambda s: mk[s]["t"][0])
    t_first = [mk[s]["t"][0] for s in slugs]
    cut = float(np.median(t_first))
    half = {s: ("H1" if mk[s]["t"][0] < cut else "H2") for s in slugs}
    h1 = [s for s in slugs if half[s] == "H1"]
    print("markets %d (H1 %d, H2 %d), split at %s" % (
        len(slugs), len(h1), len(slugs) - len(h1),
        _utc(cut).isoformat()))
    AS, nAS = markout_AS(mk, h1)
    AS = max(AS, 0.0)
    AS_s = AS
    print("AS haircut (H1 30 s markout of conservative maker fills): "
          "%.4f over %d contracts" % (AS, nAS))
    if A.as_admit != "measured":
        AS = float(A.as_admit)
        print("admission haircut overridden to %.4f; d_ev surplus keeps %.4f"
              % (AS, AS_s))
    if A.as_surplus != "measured":
        AS_s = float(A.as_surplus)
        print("d_ev surplus haircut overridden to %.4f" % AS_s)
    pols = ["a", "b", "c", "d_ev", "d_f25", "d_f50"]
    jobs = [(s, p, AS, None, 0.0, AS_s) for s in slugs for p in pols]
    with Pool(4, initializer=_init, initargs=(mk,)) as pool:
        res = pool.map(_job, jobs, chunksize=8)
    by = collections.defaultdict(dict)
    for slug, pol, _seed, _p, r in res:
        by[pol][slug] = r
    # placebo: random-drop on policy a to the target contract count, per half
    ca = {h: sum(by["a"][s]["contracts"] for s in slugs if half[s] == h)
          for h in ("H1", "H2")}
    placebo = {}
    pjobs = []
    plan = {}
    for pol in pols[1:]:
        for h in ("H1", "H2"):
            cx = sum(by[pol][s]["contracts"] for s in slugs if half[s] == h)
            p = max(0.0, min(0.99, 1 - cx / ca[h])) if ca[h] else 0.0
            plan[(pol, h)] = p
    ps = sorted({round(p, 3) for p in plan.values() if p > 0.005})
    for p in ps:
        for seed in range(SEEDS):
            for s in slugs:
                pjobs.append((s, "a", AS, seed, p, AS_s))
    with Pool(4, initializer=_init, initargs=(mk,)) as pool:
        pres = pool.map(_job, pjobs, chunksize=16)
    pby = collections.defaultdict(lambda: collections.defaultdict(dict))
    for slug, _pol, seed, p, r in pres:
        pby[round(p, 3)][seed][slug] = r

    groups = {"ALL": slugs, "H1": h1, "H2": [s for s in slugs if half[s] == "H2"]}
    for sp in sorted({mk[s]["sport"] for s in slugs}):
        groups[sp] = [s for s in slugs if mk[s]["sport"] == sp]
        for h in ("H1", "H2"):
            groups[sp + "|" + h] = [s for s in groups[sp] if half[s] == h]
    table = {}
    for g, ss in groups.items():
        if not ss:
            continue
        table[g] = {}
        for pol in pols:
            table[g][pol] = agg([by[pol][s] for s in ss], mk)
        # placebo per policy, matched on the half-level drop probability
        for pol in pols[1:]:
            hs = {half[s] for s in ss}
            vals, cts = [], []
            for seed in range(SEEDS):
                tot, ct = 0.0, 0.0
                for s in ss:
                    p = round(plan[(pol, half[s])], 3)
                    r = by["a"][s] if p <= 0.005 else pby[p][seed][s]
                    tot += r["pnl"]
                    ct += r["contracts"]
                vals.append(tot)
                cts.append(ct)
            x = table[g][pol]["settled_replay_usd"]
            if all(plan[(pol, h)] <= 0.005 for h in hs):
                table[g][pol]["placebo"] = "n/a: same contract count as a"
                continue
            table[g][pol]["placebo"] = {
                "drop_p": {h: round(plan[(pol, h)], 3) for h in sorted(hs)},
                "contracts_mean": round(float(np.mean(cts)), 2),
                "settled_mean": round(float(np.mean(vals)), 3),
                "settled_p10_p90": [round(float(np.quantile(vals, 0.1)), 3),
                                    round(float(np.quantile(vals, 0.9)), 3)],
                "share_placebo_ge_policy": round(float(np.mean(
                    [v >= x for v in vals])), 2)}
    # MODELED reward: observed live $/resting contract-hour x live resting
    rw = {}
    for pol in pols:
        days = collections.defaultdict(lambda: {"modeled_usd": 0.0, "rest_ch_live": 0.0,
                                                "settled_replay_usd": 0.0,
                                                "markets": 0, "no_rate_ch": 0.0})
        for s in slugs:
            r = by[pol][s]
            day = _utc(mk[s]["t"][-1]).date().isoformat()
            rate = REWARD_RATE_LIVE.get(mk[s]["sport"])
            d = days[day]
            d["markets"] += 1
            d["rest_ch_live"] += r["rest_ch_live"]
            d["settled_replay_usd"] += r["pnl"]
            if rate is None:
                d["no_rate_ch"] += r["rest_ch_live"]
            else:
                d["modeled_usd"] += rate * r["rest_ch_live"]
        rw[pol] = {k: {kk: round(vv, 4) if isinstance(vv, float) else vv
                       for kk, vv in v.items()} for k, v in sorted(days.items())}
        for k, v in rw[pol].items():
            v["payable_after_1usd_floor"] = v["modeled_usd"] if v["modeled_usd"] >= 1 else 0.0
    out = {"label": "REPLAY (settled outcomes on recorded public books, "
                    "conservative trade-through fills); rewards MODELED from "
                    "observed venue $ per resting contract-hour; nothing realized",
           "params": {"STEP_S": STEP_S, "PLACE_LAT_S": PLACE_LAT_S,
                      "CANCEL_LAT_S": CANCEL_LAT_S, "CLIP": CLIP, "RISK": RISK,
                      "HMAX": HMAX, "MKT_CAP": MKT_CAP, "RESID_CAP": RESID_CAP,
                      "AS_admit": AS, "AS_surplus_d_ev": AS_s,
                      "AS_n_contracts_H1": nAS, "SEEDS": SEEDS, "tag": A.tag,
                      "split_utc": _utc(cut).isoformat(),
                      "self_check_disagree_of_3000": bad},
           "table": table, "reward_modeled_by_utc_day": rw}
    json.dump(out, open(os.path.join(A.out, "floor_policy_%s.json" % A.tag), "w"), indent=1,
              default=lambda o: o.item() if hasattr(o, "item") else str(o))
    with gzip.open(os.path.join(A.out, "floor_policy_markets_%s.jsonl.gz" % A.tag), "wt") as f:
        for pol in pols:
            for s in slugs:
                r = dict(by[pol][s])
                r.update(slug=s, policy=pol, sport=mk[s]["sport"], half=half[s])
                f.write(json.dumps(r, default=lambda o: o.item() if hasattr(o, "item") else str(o)) + "\n")
    show(out)


def show(out):
    print(out["label"])
    print(json.dumps(out["params"]))
    cols = ("markets contracts settled_replay_usd pair_usd resid_usd ever_locked "
            "survived_locked lost_locks peak_lock_usd survived_guarantee_usd "
            "acc_contracts_while_locked floor_lower_fills_placed_locked "
            "floor_lower_fills_placed_before floor_lower_usd pending_risk_steps "
            "protect_cancels").split()
    for g, row in out["table"].items():
        print("\n== %s" % g)
        for pol, x in row.items():
            if x is None:
                continue
            pl = x.get("placebo")
            if isinstance(pl, str):
                pl = None
            print("  %-6s %s%s" % (pol, " ".join("%s=%s" % (c, x[c]) for c in cols),
                                   "" if not pl else " | placebo ct=%s settled=%s [%s] P(pl>=pol)=%s" % (
                                       pl["contracts_mean"], pl["settled_mean"],
                                       pl["settled_p10_p90"], pl["share_placebo_ge_policy"])))
    print("\n== MODELED reward by UTC day (policy: day modeled / payable / live rch / settled replay)")
    for pol, days in out["reward_modeled_by_utc_day"].items():
        print("  %s: %s" % (pol, "; ".join(
            "%s %.3f/%.2f/%.1f/%+.2f (%d mk, norate %.1f)" % (
                d, v["modeled_usd"], v["payable_after_1usd_floor"], v["rest_ch_live"],
                v["settled_replay_usd"], v["markets"], v["no_rate_ch"])
            for d, v in days.items())))


if __name__ == "__main__":
    main()
