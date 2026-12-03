# VENDORED VERBATIM from analysis/l5-atp-hybrid-20261203 @ 1beac17
# (analysis/l5/sports/atp_hybrid_20261203/sim.py). Do not edit: sim_payoff.py
# subclasses it. Its HERE/REPO resolve to this directory, which has the
# same depth, so the repository import path is unchanged.
"""ATP / tennis-singles hybrid-brain economics replay (3 Dec 2026).
SIMULATED from recorded books; nothing here is a fill, nothing is realized.

    ATP_S=<scratch root with rec_tennis/ and eecap/out/> \
        python3 analysis/l5/sports/atp_hybrid_20261203/sim.py

The EXISTING Engine's decision functions are imported and called:
  src.pmus_sports_live_fair.combine          live fair band (intl primary,
                                             Kalshi confirmer)
  src.pmus_directional_alloc.probability / favorite_side / trend_state /
      edge_cfg / edge_signal / edge_qty / edge_price / reduce_signal /
      exit_decision
  Engine.best_bid_admit_simple               favourite-simple admission
                                             (AS 0, MIN_EDGE 0: prod env)
  src.pmus_rn1_replica.committed             $1 residual / $12 caps
  src.pmus_sports_phase.pause_until/price_range   volatility pause
  src.pmus_fees.taker_fee_order              0.0695 p(1-p), banker's/fill
  src.pmus_sports_rewards.ladder_quote_estimate   reward scorer
  src.pmus_reward_campaign.cons_rate / day_dist / sigma_for, CAL 0.43
  src.pmus_reward_adjusted.edge_joint_row    reward-led admission
The orchestration (_rn1_best_bid -> _et_pass / _bb_acquisition /
_ea_pass / _bb_ladder_plan / reconcile) is re-stated below in reduced form;
every simplification is listed in ATP_HYBRID_ECONOMICS_20261203.md s.1.

Fill model (conservative, queue-aware, no invention):
  maker BUY at p (YES; NO mirrored on the YES ask) placed at sample i can
  fill only from i -> i+1 on:
   (a) trade-through: the opposite touch reaches p (ask <= p)  -> full;
   (b) level cleared: best bid < p and the market's sharesTraded rose by
       more than (displayed size above p + queue ahead at p): the excess,
       capped at our remaining size;
   (c) queue depletion at an unchanged touch p: displayed size at p fell
       WITH matching traded volume; our queue position (displayed size at
       p when placed) is worked down by min(drop, volume); the excess fills.
  taker BUY: limit at the decision touch; fills at the NEXT sample's ask
  if it is <= the limit, size <= displayed (both touches at decision).
  taker SELL exit: at the decision bid; fills at the next sample's bid if
  >= it; otherwise retried on the next pass.
"""
import bisect
import collections
import glob
import gzip
import json
import math
import os
import sys
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, REPO)
os.environ.update({
    # production favourite-simple profile (deployed_env_atp / _hybrid)
    "PMUS_BEST_BID_AS_USD": "0", "PMUS_BEST_BID_ACQ_MIN_EDGE": "0",
    "PMUS_BEST_BID_MIN_EDGE_USD": "-1", "PMUS_RN1_PAIR_CAP": "0.97",
    "PMUS_RN1_RESIDUAL_CAP_USD": "1.00", "PMUS_RN1_PER_MARKET_USD": "12",
    "PMUS_LIVE_FAIR_SOURCES": "intl,kalshi"})
from decimal import Decimal as D  # noqa: E402
import numpy as np  # noqa: E402
from src import pmus_directional_alloc as DA  # noqa: E402
from src import pmus_sports_live_fair as LF  # noqa: E402
from src import pmus_rn1_replica as RN1  # noqa: E402
from src import pmus_sports_phase as PH  # noqa: E402
from src import pmus_fees as FEES  # noqa: E402
from src import pmus_sports_rewards as SR  # noqa: E402
from src import pmus_reward_campaign as RC  # noqa: E402
from src import pmus_reward_adjusted as RWA  # noqa: E402
from src import pmus_sports_two_sided as ENG  # noqa: E402

S = os.environ.get("ATP_S", "")
TEN = ("atp", "wta", "itfme", "itfwo")       # EDGE_TAKER_TENNIS = singles
TICK = 0.01
ADMIT = ENG.Engine.best_bid_admit_simple
TREND_CFG = ENG.BEST_BID_ACQ_TREND_CFG
ET = ENG.EDGE_TAKER_CFG
STEP_S = 5.5                                 # engine step cadence
# ATP/WTA live programme (REWARD_SCORING_VALIDATION / RELEASE_PACKET):
# pool $184 per live period, target 19,000, DF 0.3; the engine's default
# live period of 3 h sets the per-second pool rate.
PERIOD = {"df": 0.3, "targetSize": 19000.0, "maxSpread": None,
          "pool_rate_usd_s": 184.0 / (3 * 3600.0)}
CAL = RC.CAL                                  # 0.43, applied once


def league(slug):
    p = slug.split("-")
    return p[1] if p[0] == "aec" and len(p) > 2 else p[0]


def gz_lines(fn):
    raw = open(fn, "rb").read()
    offs, i = [], raw.find(b"\x1f\x8b\x08")
    while i >= 0:
        offs.append(i)
        i = raw.find(b"\x1f\x8b\x08", i + 3)
    buf, done = b"", 0
    for k, o in enumerate(offs):
        if o < done:
            continue
        dec = zlib.decompressobj(31)
        try:
            buf += dec.decompress(raw[o:])
            done = len(raw) - len(dec.unused_data) if dec.eof else len(raw)
        except zlib.error:
            end = offs[k + 1] if k + 1 < len(offs) else len(raw)
            try:
                buf += zlib.decompressobj(31).decompress(raw[o:end])
            except zlib.error:
                pass
            done = end
        buf += b"\n"
    for ln in buf.decode("utf-8", "replace").split("\n"):
        if ln:
            yield ln


def _lv(x):
    out = []
    for p, q in x or []:
        try:
            p, q = float(p), float(q)
        except (TypeError, ValueError):
            continue
        if 0 < p < 1 and q > 0:
            out.append((round(p, 4), q))
    return out


class Smp:
    __slots__ = ("t", "bids", "asks", "sh", "ib", "ia", "iage", "kb", "ka",
                 "kage", "b", "a", "bq", "aq")


def _mk(t, bids, asks, sh, ib, ia, iage, kb, ka, kage):
    bids = sorted(bids, key=lambda x: -x[0])
    asks = sorted(asks, key=lambda x: x[0])
    if not bids or not asks or not (0 < bids[0][0] < asks[0][0] < 1):
        return None
    s = Smp()
    s.t, s.bids, s.asks = t, bids, asks
    try:
        s.sh = float(sh)
    except (TypeError, ValueError):
        s.sh = None
    s.ib, s.ia, s.iage, s.kb, s.ka, s.kage = ib, ia, iage, kb, ka, kage
    s.b, s.a, s.bq, s.aq = bids[0][0], asks[0][0], bids[0][1], asks[0][1]
    return s


def load_fit():
    """29 Nov 14:00-15:45Z tri-venue frames (~3 s): PMUS top 3, intl top
    (with its book timestamp), Kalshi top. In-play samples only."""
    out = collections.defaultdict(list)
    for fn in sorted(glob.glob(os.path.join(S, "rec_tennis", "frames",
                                            "tri_20261129T1*.jsonl"))):
        for ln in open(fn):
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            sl = d.get("slug") or ""
            if not sl.startswith("aec-") or league(sl) not in TEN:
                continue
            if d.get("us") not in (None, "MARKET_STATE_OPEN") or \
                    not d.get("lv") or d.get("en"):
                continue
            tu = float(d["tu"])
            iage = None
            if d.get("its") and d.get("ti") is not None:
                iage = max(0.0, tu - int(d["its"]) / 1000.0)
            kage = None if d.get("tk") is None else max(0.0, tu - d["tk"])
            s = _mk(tu, _lv(d.get("ub3")), _lv(d.get("ua3")), d.get("ush"),
                    d.get("ib"), d.get("ia"), iage, d.get("kb"), d.get("ka"),
                    kage)
            if s is not None:
                out[sl].append(s)
    return {k: sorted(v, key=lambda z: z.t) for k, v in out.items()}


def load_test():
    """2 Dec 18:12-18:46Z capture (~7 s PMUS, 5 levels; intl /books batch
    with its book timestamp; Kalshi batch)."""
    cap = os.path.join(S, "eecap", "out")
    U, I, K = (collections.defaultdict(list) for _ in range(3))
    for fn in sorted(glob.glob(os.path.join(cap, "ee_*.jsonl.gz"))):
        for ln in gz_lines(fn):
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            k, sl = d.get("k"), d.get("s") or ""
            if not sl.startswith("aec-") or league(sl) not in TEN:
                continue
            if k == "U":
                U[sl].append(d)
            elif k == "I":
                b = d["ib"][0][0] if d.get("ib") else None
                a = d["ia"][0][0] if d.get("ia") else None
                ts = int(d["its"]) / 1000.0 if d.get("its") else None
                I[sl].append((d["t"], b, a, ts))
            elif k == "K":
                K[sl].append((d["t"], d.get("kb"), d.get("ka")))
    out = {}
    for sl, rows in U.items():
        it = sorted(I.get(sl, []))
        kt = sorted(K.get(sl, []))
        its, kts = [x[0] for x in it], [x[0] for x in kt]
        res = []
        for d in sorted(rows, key=lambda r: r["t"]):
            if d.get("us") not in (None, "MARKET_STATE_OPEN"):
                continue
            t = d["t"]
            ib = ia = iage = kb = ka = kage = None
            j = bisect.bisect_right(its, t) - 1
            if j >= 0 and t - its[j] <= 15:
                _t, ib, ia, ts = it[j]
                iage = max(0.0, t - (ts if ts else _t))
            j = bisect.bisect_right(kts, t) - 1
            if j >= 0 and t - kts[j] <= 15:
                _t, kb, ka = kt[j]
                kage = t - _t
            s = _mk(t, _lv(d.get("ub")), _lv(d.get("ua")), d.get("ush"),
                    ib, ia, iage, kb, ka, kage)
            if s is not None:
                res.append(s)
        if len(res) >= 10:
            out[sl] = res
    return out


def settlements():
    st = {}
    for fn in (os.path.join(S, "eecap", "out", "settle.jsonl"),
               os.path.join(HERE, "settle_extra.jsonl")):
        if not os.path.exists(fn):
            continue
        for ln in open(fn):
            d = json.loads(ln)
            if d.get("settlementPx") not in (None, "", "ERR"):
                st[d["slug"]] = float(d["settlementPx"])
    return st


# --------------------------------------------------------------- fair band
def band(s, intl_only=False):
    rd = {}
    if s.ib is not None and s.ia is not None and s.iage is not None:
        rd["intl"] = {"bid": s.ib, "ask": s.ia, "age_s": s.iage}
    if not intl_only and s.kb is not None and s.ka is not None and \
            s.kage is not None:
        rd["kalshi"] = {"bid": s.kb, "ask": s.ka, "age_s": s.kage}
    got = LF.combine(rd)
    if not got.get("ok"):
        return None
    return DA.probability(got["p"], got["lo"], got["hi"],
                          source=got["source"], age_s=got["age_s"])


def side_book(s, side):
    """(bids best-first, touch, cross) of `side` in its own price."""
    if side == "YES":
        return s.bids, s.b, s.a
    return [(round(1 - p, 4), q) for p, q in s.asks], round(1 - s.a, 4), \
        round(1 - s.b, 4)


def side_mid(s, side):
    m = (s.a + s.b) / 2
    return m if side == "YES" else 1 - m


def tfee(px, q):
    if q <= 0:
        return 0.0
    return float(sum(FEES.taker_fee_order([(D(str(round(px, 4))),
                                             D(str(round(q, 2))))]), D(0)))


# ---------------------------------------------------------------- config
def cfg(name, **kw):
    c = {"name": name, "maker": True, "accum": False, "thr": None,
         "trend": False, "avgdown": None, "recheck": False,
         "reward_led": False, "alloc": False, "taker": False,
         "taker_only": False, "vol_pause": 0.03, "jump": True,
         "taker_ignore_pause": False, "intl_only": False, "ladder": 3, "offset": 1,
         "clip": 0.2}
    c["jump"] = False        # PMUS_TWO_SIDED_WS is unset in both env files
    c.update(kw)
    if c["accum"]:
        env = {"PMUS_EDGE_THRESHOLD": str(c["thr"])}
        c["ecfg"] = DA.edge_cfg(env, json.loads)
    return c


# ------------------------------------------------------------- simulator
def selectable(smp):
    """PMUS_TWO_SIDED_BAND_LO/HI (0.20/0.80 in both env files): a market is
    selected only while its best bid is inside the band; the replay starts
    at the first such sample (then the market is worked to the tape end)."""
    for i, s in enumerate(smp):
        if 0.20 <= s.b <= 0.80:
            return smp[i:]
    return []


class Mkt:
    def __init__(self, slug, smp, c, settle):
        self.slug, self.smp, self.c, self.settle = slug, smp, c, settle
        self.pos = {"YES": 0.0, "NO": 0.0}
        self.cost = {"YES": 0.0, "NO": 0.0}
        self.orders = []          # dict(side, px, qty, filled, qa, kind)
        self.fav = None
        self.anchor = None
        self.hist = []            # (t, fair p, mid) for trend_state
        self.volh = []            # (t, mid) for the vol pause
        self.vp_until = 0.0
        self.jp_until = 0.0
        self.prev_touch = None
        self.fills = []           # (t, side, px, q, kind)
        self.fees = 0.0
        self.cash = 0.0
        self.taker = None
        self.taker_rt = []        # per round trip net
        self.taker_nofill_sig = None
        self.reward_raw = 0.0     # USD, raw scorer
        self.rest_ch = 0.0        # resting contract-hours
        self.worst_unm = 0.0
        self.worst_spend = 0.0
        self.last_pass = -1e9
        self.last_fair = None
        self.cnt = collections.Counter()

    # ---------------- caps
    def fits(self, extra):
        legs = [(o["side"], D(str(o["px"])), D(str(round(o["qty"] - o["filled"], 4))), False)
                for o in self.orders if o["qty"] - o["filled"] > 1e-9]
        legs += [(s, D(str(p)), D(str(q)), False) for s, p, q in extra]
        pos = {k: D(str(round(v, 4))) for k, v in self.pos.items()}
        cost = {k: D(str(round(v, 6))) for k, v in self.cost.items()}
        c = RN1.committed(pos, cost, legs)
        return c["spend"] <= RN1.PER_MARKET_USD and \
            c["unmatched"] <= RN1.RESIDUAL_CAP_USD

    def unpaired(self, side):
        """contracts of `side` that would pair held inventory (other heavier)."""
        o = "NO" if side == "YES" else "YES"
        return max(0.0, self.pos[o] - self.pos[side])

    def avg(self, side):
        return self.cost[side] / self.pos[side] if self.pos[side] > 0 else None

    def admit(self, prob, side, px):
        a = ADMIT(prob, side, D(str(round(px, 4))))
        if a["ok"] and self.c["avgdown"] is not None and self.pos[side] > 0:
            av = self.avg(side)
            if px < av - 1e-9:
                age = prob.get("age_s")
                if age is None or float(age) > 5.0:
                    return False
                if float(a["net"]) < float(self.c["avgdown"]):
                    return False
        return a["ok"]

    # ---------------- fills between two samples
    def do_fills(self, s0, s1):
        dv = None if (s0.sh is None or s1.sh is None) else max(0.0, s1.sh - s0.sh)
        for o in self.orders:
            rem = o["qty"] - o["filled"]
            if rem <= 1e-9:
                continue
            side, p = o["side"], o["px"]
            bk0, t0, _ = side_book(s0, side)
            bk1, t1, x1 = side_book(s1, side)
            fq = 0.0
            if x1 <= p + 1e-9:                         # (a) trade-through
                fq = rem
            elif t1 < p - 1e-9:                        # (b) level cleared
                above = sum(q for pp, q in bk0 if pp > p + 1e-9)
                need = above + o["qa"]
                if dv is not None and dv > need:
                    fq = min(rem, dv - need)
                    o["qa"] = 0.0
                elif dv is not None:
                    o["qa"] = max(0.0, o["qa"] - max(0.0, dv - above))
            elif abs(t1 - p) < 1e-9 and abs(t0 - p) < 1e-9:   # (c) queue
                q0 = next((q for pp, q in bk0 if abs(pp - p) < 1e-9), 0.0)
                q1 = next((q for pp, q in bk1 if abs(pp - p) < 1e-9), 0.0)
                drop = max(0.0, q0 - q1)
                used = min(drop, dv or 0.0)
                if used > o["qa"]:
                    fq = min(rem, used - o["qa"])
                    o["qa"] = 0.0
                else:
                    o["qa"] -= used
            if fq > 1e-9:
                fq = round(fq, 4)
                o["filled"] += fq
                self.pos[side] += fq
                self.cost[side] += fq * p
                self.cash -= fq * p
                self.fills.append((s1.t, side, p, fq, o["kind"],
                                   side_mid(s0, side)))
                self.cnt["maker_fill_" + o["kind"]] += 1
        self.orders = [o for o in self.orders if o["qty"] - o["filled"] > 1e-9]

    def cancel(self, pred):
        self.orders = [o for o in self.orders if not pred(o)]

    def place(self, s, side, px, q, kind):
        px = round(px, 4)
        q = round(q, 2)
        if q < 0.01:
            return False
        if not self.fits([(side, px, q)]):
            self.cnt["cap_refused"] += 1
            return False
        bk, _t, _x = side_book(s, side)
        qa = next((qq for pp, qq in bk if abs(pp - px) < 1e-9), 0.0)
        self.orders.append({"side": side, "px": px, "qty": q, "filled": 0.0,
                            "qa": qa, "kind": kind, "t": s.t})
        self.cnt["placed_" + kind] += 1
        return True

    # ---------------- pauses
    def pauses(self, s):
        mid = D(str((s.a + s.b) / 2))
        self.volh.append((s.t, mid))
        PH.prune(self.volh, s.t, 31.0)
        c = self.c
        if c["vol_pause"]:
            self.vp_until = PH.pause_until(self.volh, s.t, window_s=30.0,
                                           move_usd=D(str(c["vol_pause"])),
                                           calm_s=60.0, prev_until=self.vp_until)
        if c["jump"] and self.prev_touch is not None:
            # WS react(): a touch move of >= 2 ticks and >= 2c in ONE update
            # (only with PMUS_TWO_SIDED_WS; 3-7 s samples merge updates, so
            # this over-counts jumps: sensitivity only)
            if max(abs(s.b - self.prev_touch[0]), abs(s.a - self.prev_touch[1])) >= 0.02 - 1e-9:
                self.jp_until = s.t + 15.0
        self.prev_touch = (s.b, s.a)
        if s.t < self.vp_until:
            return "vol_pause"
        if s.t < self.jp_until:
            return "jump_pause"
        return None

    # ---------------- taker (Engine._et_pass, reduced)
    def taker_pass(self, i, s, prob, pause):
        smp, c = self.smp, self.c
        lat = int(c.get("lat") or 1)          # samples until the fill
        nxt = smp[i + lat] if i + lat < len(smp) else None
        fr = None
        msp = D(str(c.get("taker_max_spread") or ET["max_spread"]))
        if prob is None:
            self.cnt["taker_no_fair"] += 1
        elif "intl" not in str(prob.get("source")):
            self.cnt["taker_fair_not_intl"] += 1
        elif float(prob["age_s"]) > float(ET["max_age_s"]):
            self.cnt["taker_fair_old"] += 1
        elif prob["hi"] - prob["lo"] > msp:
            self.cnt["taker_fair_band_wide"] += 1
        else:
            fr = float(prob["p"])
        st = self.taker
        if st is not None and st["state"] == "open":
            h = st["side"]
            sell = s.b if h == "YES" else 1 - s.a
            rem = None if fr is None else (fr if h == "YES" else 1 - fr) - sell
            age = s.t - st["fill_t"]
            why = None
            if rem is not None and rem <= 0:
                why = "edge_gone"
            elif age >= ET["max_hold_s"]:
                why = "max_hold"
            elif age >= ET["exit_s"] and (rem is None or rem < float(ET["hold_edge"])):
                why = "exit_timer"
            if why is None:
                return True
            if nxt is None:
                return True
            nb = nxt.b if h == "YES" else 1 - nxt.a
            nbq = nxt.bq if h == "YES" else nxt.aq
            if nb >= sell - 1e-9:
                q = min(st["qty"], nbq)
                if q >= 0.01:
                    q = round(q, 2)
                    f = tfee(nb, q)
                    self.fees += f
                    self.pos[h] -= q
                    self.cost[h] -= q * st["px"]
                    self.cash += q * nb
                    st["net"] += q * (nb - st["px"]) - f
                    st["qty"] = round(st["qty"] - q, 4)
                    self.fills.append((nxt.t, h, nb, -q, "taker_exit",
                                       side_mid(s, h)))
                    if st["qty"] <= 0.005:
                        self.taker_rt.append(st["net"])
                        self.cnt["taker_rt"] += 1
                        self.taker = None
                        return False
            else:
                self.cnt["taker_exit_nofill"] += 1
            return True
        # entry
        if fr is None:
            return False
        if pause and not c["taker_ignore_pause"]:
            self.cnt["taker_pause_block"] += 1
            return False
        if self.pos["YES"] > 1e-9 or self.pos["NO"] > 1e-9:
            return False
        if len(self.taker_rt) + self.cnt["taker_nofill"] >= 20:
            return False                  # EDGE_TAKER_MAX_TRADES = 20
        best = None
        for side in ("YES", "NO"):
            ax = s.a if side == "YES" else 1 - s.b
            bx = s.b if side == "YES" else 1 - s.a
            f = fr if side == "YES" else 1 - fr
            q0 = math.floor(min(2.0, 1.0 / ax) * 100) / 100
            fee = tfee(ax, q0) / q0
            e = f - ax - fee
            mid = (ax + bx) / 2
            xb = min(0.99, bx + float(ET["catchup"]) * (f - mid) - float(ET["slip"]))
            xfee = tfee(xb, q0) / q0 if xb > 0 else 0.0
            rt = xb - ax - fee - xfee
            if best is None or rt > best[2]:
                best = (side, e, rt, ax, q0)
        side, e, rt, ax, q0 = best
        sig = (side, s.b, s.a, round(fr, 2))
        if sig == self.taker_nofill_sig:
            return False
        if e >= float(ET["thr_tennis"]) - 1e-12 and rt < float(ET["min_rt"]) - 1e-12:
            self.cnt["taker_rt_below_min"] += 1
        if not (e >= float(ET["thr_tennis"]) - 1e-12 and rt >= float(ET["min_rt"]) - 1e-12):
            return False
        self.cnt["taker_signal"] += 1
        dep = min(s.aq, s.bq)
        q = math.floor(min(q0, dep) * 100) / 100
        if q < 0.01 or nxt is None:
            return False
        self.orders = []                  # clear resting maker bids first
        na = nxt.a if side == "YES" else 1 - nxt.b
        naq = nxt.aq if side == "YES" else nxt.bq
        if na <= ax + 1e-9 and naq > 0:
            q = round(min(q, naq), 2)
            f = tfee(na, q)
            self.fees += f
            self.pos[side] += q
            self.cost[side] += q * na
            self.cash -= q * na
            self.taker = {"state": "open", "side": side, "px": na, "qty": q,
                          "fill_t": nxt.t, "net": -f, "entry_edge": e}
            self.fills.append((nxt.t, side, na, q, "taker_entry",
                               side_mid(s, side)))
            self.cnt["taker_entry"] += 1
            return True
        self.taker_nofill_sig = sig
        self.cnt["taker_nofill"] += 1
        return False

    # ---------------- reward row (for REWARD_LED / ALLOC)
    def reward_row(self, s, rate_h):
        cons_h = rate_h * CAL
        proj = rate_h * 1.5                   # rest of a live period (ASSUMED)
        return {"status": "ok", "reward_payable_usd_h": cons_h,
                "qty": 0.6, "capital_usd": 0.6 * s.b, "calibration": 1.0,
                "reward_model_event_usd_h": rate_h,
                "projected_event_usd": proj, "group": "acct|utcday",
                "period": "live"}

    # ---------------- maker (best-bid pass, reduced)
    def maker_pass(self, s, prob, pause, rate_h):
        c = self.c
        touch = {"YES": s.b, "NO": round(1 - s.a, 4)}
        cross = {"YES": s.a, "NO": round(1 - s.b, 4)}
        if prob is None:
            # bb_no_fair: new-exposure bids cancelled; pairing bids kept
            self.cancel(lambda o: o["kind"] != "hedge")
            self.hedges(s, touch, cross)
            return
        fav = DA.favorite_side(prob, self.fav, D("0.02"))
        if fav is not None:
            self.fav = fav
        if c["trend"]:
            self.hist.append((s.t, str(prob["p"]), str((s.a + s.b) / 2)))
            while self.hist and s.t - self.hist[0][0] > 270:
                self.hist.pop(0)
        eligible, start, sizing = {}, {}, {}
        reducing = set()
        if c["accum"]:
            ecfg = c["ecfg"]
            # EDGE_REDUCE: held one-sided inventory whose edge has gone
            for h in ("YES", "NO"):
                o_ = "NO" if h == "YES" else "YES"
                unp = self.unpaired(o_)
                if unp < 0.01:
                    continue
                av = self.avg(h)
                rs = DA.reduce_signal(prob, h, D(str(av)), D(str(touch[h])), ecfg)
                if not rs["trigger"]:
                    continue
                lim = min(float(rs["other_limit"]), 0.97 - av)
                px = None
                k = 0
                while k <= 60:
                    c_ = round(touch[o_] - k * TICK, 4)
                    if c_ < float(RN1.PX_MIN):
                        break
                    if c_ <= lim + 1e-9 and c_ <= float(RN1.PX_MAX) and c_ < cross[o_]:
                        px = c_
                        break
                    k += 1
                dec = DA.exit_decision(prob, h, D(str(unp)), D(str(av)),
                                       None if px is None else D(str(px)),
                                       D(str(touch[h])), 0, ecfg)
                self.cnt["reduce_" + str(dec.get("act"))] += 1
                if dec.get("act") == "maker_exit" and px is not None:
                    reducing.add(h)
                    if not any(o["side"] == o_ and o["kind"] in ("hedge", "reduce")
                               for o in self.orders):
                        self.place(s, o_, px, unp, "reduce")
            for side in ("YES", "NO"):
                sig = DA.edge_signal(prob, side, D(str(touch[side])), ecfg)
                if not sig["ok"] or side in reducing:
                    continue
                if sig["active"]:
                    eligible[side] = float(sig["edge"])
                    start[side] = float(DA.edge_price(D(str(touch[side])), D("0.01"), sig,
                                                      any(o["side"] == side and abs(o["px"] - touch[side]) < 1e-9
                                                          for o in self.orders)))
                    sizing[side] = sig
                elif c["reward_led"] and side == self.fav:
                    row = self.reward_row(s, rate_h)
                    rw = {"cons_usd_h": RC.cons_rate(row),
                          "p_clear": RC.day_dist([(RC.cons_projection(row),
                                                   RC.sigma_for(self.slug, "live")[0])])["p_clear"]}
                    r2 = RWA.edge_joint_row(dict(row), {"side": side, "edge": sig["edge"],
                                                        "basis": "external_fresh"},
                                            ecfg, rw, ("trading", "reward"))
                    self.cnt["rl_" + str(r2.get("edge_mode") or r2.get("edge_reject"))] += 1
                    if r2.get("edge_mode") == "reward_led":
                        eligible[side] = float(sig["edge"])
                        start[side] = touch[side] - c["offset"] * TICK
        else:
            if self.fav is not None:
                eligible[self.fav] = 0.0
                start[self.fav] = touch[self.fav] - c["offset"] * TICK
        # trend gate (new exposure only)
        if c["trend"]:
            for side in list(eligible):
                ts = DA.trend_state(self.hist, side, s.t, TREND_CFG)
                if ts["block"]:
                    self.cnt["trend_block"] += 1
                    eligible.pop(side)
        lad_side = max(eligible, key=lambda k: eligible[k]) if eligible else None
        # cancel new-exposure orders of non-ladder sides / failing admission
        keep = []
        for o in self.orders:
            if o["kind"] in ("hedge", "reduce"):
                keep.append(o)
                continue
            if o["side"] != lad_side:
                self.cnt["cancel_side"] += 1
                continue
            if not self.admit(prob, o["side"], o["px"]):
                self.cnt["cancel_admission"] += 1
                continue
            keep.append(o)
        self.orders = keep
        if lad_side is not None:
            self.ladder(s, prob, lad_side, start[lad_side], touch, cross,
                        pause, sizing.get(lad_side))
        self.hedges(s, touch, cross)

    def ladder(self, s, prob, side, st_px, touch, cross, pause, sig):
        c = self.c
        n = c["ladder"]
        other = "NO" if side == "YES" else "YES"
        partner = None
        if self.pos[other] > self.pos[side]:
            partner = self.avg(other)
        for o in self.orders:
            if o["side"] == other:
                partner = max(partner or 0, o["px"])
        target = None
        for k in range(0, 11):
            px = round(st_px - k * TICK, 4)
            if px < float(RN1.PX_MIN):
                break
            if px > float(RN1.PX_MAX) or px >= cross[side] - 1e-9 or \
                    (partner is not None and px + partner > 0.97 + 1e-9) or \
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
            if abs(target - a) > (n - 1) * TICK + 1e-9 and not (target < a and own_touch):
                self.anchor = (side, target)
        if self.anchor is None:
            return
        a = self.anchor[1]
        nlev = n
        if c["alloc"] and sig is None:
            nlev = 1      # REWARD_ADJ_ALLOC: below the $1 floor, edge unknown
        levels = [round(a - k * TICK, 4) for k in range(nlev)]
        # off-ladder orders of this side are cancelled
        self.orders = [o for o in self.orders if o["kind"] in ("hedge", "reduce")
                       or o["side"] != side or any(abs(o["px"] - L) < 1e-9 for L in levels)]
        if pause:
            return        # vol / jump pause: no NEW opening / extension bids
        for px in levels:
            if px < float(RN1.PX_MIN) or px >= cross[side] - 1e-9:
                continue
            if partner is not None and px + partner > 0.97 + 1e-9:
                continue
            if not self.admit(prob, side, px):
                continue
            have = sum(o["qty"] - o["filled"] for o in self.orders
                       if o["side"] == side and abs(o["px"] - px) < 1e-9)
            cq = c["clip"]
            if sig is not None:
                cq = float(DA.edge_qty(D(str(cq)), sig, D("0.01"), c["ecfg"]))
            miss = round(cq - have, 2)
            if miss < 0.01:
                continue
            if not self.place(s, side, px, miss, "open"):
                break

    def hedges(self, s, touch, cross):
        """PMUS_BEST_BID_PAIR_ADMIT + HEDGE_DEPTH (implied by simple):
        lighter side bid sized to the unpaired contracts, price + held
        average <= 0.97, at or below its touch, never crossing."""
        for side in ("YES", "NO"):
            other = "NO" if side == "YES" else "YES"
            unp = round(self.unpaired(side), 2)
            mine = [o for o in self.orders if o["side"] == side and o["kind"] in ("hedge", "reduce")]
            if unp < 0.01:
                self.orders = [o for o in self.orders if o not in mine]
                continue
            av = self.avg(other)
            px = None
            for k in range(0, 11):
                c_ = round(touch[side] - k * TICK, 4)
                if c_ < float(RN1.PX_MIN):
                    break
                if c_ + av <= 0.97 + 1e-9 and c_ < cross[side] - 1e-9 and c_ <= float(RN1.PX_MAX):
                    px = c_
                    break
            if mine:
                o = mine[0]
                if o["kind"] == "reduce":
                    continue
                if px is not None and abs(o["px"] - px) < 1e-9 and \
                        abs((o["qty"] - o["filled"]) - unp) < 0.011:
                    continue
                self.orders = [x for x in self.orders if x not in mine]
            if px is not None:
                self.place(s, side, px, unp, "hedge")

    # ---------------- reward accrual (scorer on the recorded book)
    def accrue(self, s, dt):
        if not self.orders or dt <= 0 or dt > 30:
            return 0.0
        y = [(o["px"], o["qty"] - o["filled"]) for o in self.orders if o["side"] == "YES"]
        n = [(o["px"], o["qty"] - o["filled"]) for o in self.orders if o["side"] == "NO"]
        bids = list(s.bids)
        asks = list(s.asks)
        # pad the 3-5 visible levels to the target one tick beyond the last
        # visible level (competition nearer = our share SMALLER: conservative)
        for lv_, isb in ((bids, True), (asks, False)):
            tot = sum(q for _p, q in lv_)
            if tot < PERIOD["targetSize"] and lv_:
                last = lv_[-1][0]
                lv_.append((round(last - TICK, 4) if isb else round(last + TICK, 4),
                            PERIOD["targetSize"] - tot))
        md = {"bids": [{"px": p, "qty": q} for p, q in bids if 0 < p < 1],
              "offers": [{"px": p, "qty": q} for p, q in asks if 0 < p < 1]}
        est = SR.ladder_quote_estimate(md, PERIOD, y, n, TICK, [], [])
        self.rest_ch += sum(q for _p, q in y + n) * dt / 3600.0
        r = est["rate_usd_s"] * dt
        self.reward_raw += r
        return est["rate_usd_s"] * 3600.0

    # ---------------- run
    def run(self):
        c = self.c
        rate_h = 0.0
        smp = self.smp
        for i, s in enumerate(smp):
            if i > 0:
                p0 = smp[i - 1]
                gap = s.t - p0.t
                if gap > 30:
                    self.orders = []           # unobserved: nothing rests
                else:
                    rate_h = self.accrue(p0, gap) or rate_h
                    self.do_fills(p0, s)
            prob = band(s, c["intl_only"])
            pause = self.pauses(s)
            if pause:
                self.cnt["sample_" + pause] += 1
            self.cnt["samples"] += 1
            unm = float(RN1.unmatched_usd({k: D(str(round(v, 4))) for k, v in self.pos.items()},
                                          {k: D(str(round(v, 6))) for k, v in self.cost.items()}))
            self.worst_unm = max(self.worst_unm, unm)
            is_pass = s.t - self.last_pass >= STEP_S - 0.6
            if not is_pass:
                if c["recheck"] and prob is not None and self.last_fair is not None and \
                        abs(float(prob["p"]) - self.last_fair) >= 0.001:
                    before = len(self.orders)
                    self.orders = [o for o in self.orders if o["kind"] in ("hedge", "reduce")
                                   or self.admit(prob, o["side"], o["px"])]
                    self.cnt["recheck_cancel"] += before - len(self.orders)
                if prob is not None:
                    self.last_fair = float(prob["p"])
                continue
            self.last_pass = s.t
            if prob is not None:
                self.last_fair = float(prob["p"])
            if c["taker"] or c["taker_only"]:
                if self.taker_pass(i, s, prob, pause):
                    continue
                if c["taker_only"]:
                    self.orders = []
                    continue
            if c["maker"]:
                self.maker_pass(s, prob, pause, rate_h)
        return self.summary()

    def summary(self):
        smp = self.smp
        hours = 0.0
        for a, b in zip(smp, smp[1:]):
            if b.t - a.t <= 30:
                hours += (b.t - a.t) / 3600.0
        y = self.settle
        ts = [x.t for x in smp]
        mk30 = []
        maker_ct = taker_ct = 0.0
        spread_cap = 0.0
        for (t, side, px, q, kind, mid0) in self.fills:
            if kind.startswith("taker"):
                taker_ct += abs(q)
                continue
            maker_ct += q
            spread_cap += q * (mid0 - px)
            j = bisect.bisect_left(ts, t + 30)
            if j < len(smp) and smp[j].t - (t + 30) <= 15:
                mk30.append(q * (side_mid(smp[j], side) - px))
        taker_closed = sum(self.taker_rt)
        # trading P&L, SETTLED: cash of every simulated fill + held
        # contracts at the venue settlement price - every taker fee
        trade = None
        if y is not None:
            trade = self.cash + self.pos["YES"] * y + \
                self.pos["NO"] * (1 - y) - self.fees
        return {"slug": self.slug, "hours": hours, "settle": y,
                "maker_fills": sum(1 for f in self.fills if not f[4].startswith("taker")),
                "maker_contracts": round(maker_ct, 4),
                "taker_rt": len(self.taker_rt), "taker_contracts": round(taker_ct, 4),
                "taker_net_rt": round(taker_closed, 4),
                "fees": round(self.fees, 4),
                "spread_capture": round(spread_cap, 4),
                "mk30_usd": round(sum(mk30), 4), "mk30_n_ct": round(sum(
                    f[3] for f in self.fills if not f[4].startswith("taker")), 4),
                "pos": {k: round(v, 4) for k, v in self.pos.items()},
                "trade_pnl": None if trade is None else round(trade, 4),
                "reward_raw": round(self.reward_raw, 6),
                "rest_contract_h": round(self.rest_ch, 4),
                "worst_unmatched_usd": round(self.worst_unm, 4),
                "cnt": dict(self.cnt)}


PV = dict(vol_pause=0.03)                 # deployed_env_atp
P0 = dict(vol_pause=0)                    # deployed_env_hybrid
CONFIGS = [cfg("A_fav_simple_volon", **PV), cfg("A_fav_simple_voloff", **P0),
           cfg("A_fav_simple_volon_jump", jump=True, **PV)]
for thr in (0.005, 0.001, 0.01, 0.02):
    base = dict(accum=True, thr=thr, trend=True, avgdown=0.01, recheck=True)
    rl = dict(base, reward_led=True, alloc=True)
    for tag, pz in (("voloff", P0), ("volon", PV)):
        CONFIGS.append(cfg("B_accum_thr%g_%s" % (thr, tag), **dict(base, **pz)))
        CONFIGS.append(cfg("C_rewardled_thr%g_%s" % (thr, tag), **dict(rl, **pz)))
        CONFIGS.append(cfg("E_hybrid_thr%g_%s" % (thr, tag), taker=True, **dict(rl, **pz)))
    CONFIGS.append(cfg("E_hybrid_thr%g_volon_ignorepause" % thr, taker=True,
                       taker_ignore_pause=True, **dict(rl, **PV)))
CONFIGS += [
    cfg("D_taker_only_volon", maker=False, taker_only=True, **PV),
    cfg("D_taker_only_voloff", maker=False, taker_only=True, **P0),
    cfg("D_taker_only_volon_ignorepause", maker=False, taker_only=True,
        taker_ignore_pause=True, **PV),
    cfg("D_taker_only_volon_jump_ignorepause", maker=False, taker_only=True,
        taker_ignore_pause=True, jump=True, **PV),
    # env sensitivities (not in the A-E set; FIT is in-sample for them)
    cfg("Dsens_intl_only_voloff", maker=False, taker_only=True, intl_only=True, **P0),
    cfg("Dsens_latency2_volon_ignorepause", maker=False, taker_only=True,
        taker_ignore_pause=True, lat=2, **PV),
    cfg("Dsens_band0.08_voloff", maker=False, taker_only=True,
        taker_max_spread=0.08, **P0),
    cfg("Esens_thr0.001_intl_only_voloff", taker=True, intl_only=True,
        accum=True, thr=0.001, trend=True, avgdown=0.01, recheck=True,
        reward_led=True, alloc=True, **P0),
]


def boot(rows, num, den, n=2000, seed=11):
    rows = [r for r in rows if r[den] > 0]
    if len(rows) < 3:
        return None
    a = np.array([[r[num], r[den]] for r in rows], dtype=float)
    rng = np.random.default_rng(seed)
    W = rng.multinomial(len(a), [1.0 / len(a)] * len(a), size=n).astype(float)
    T = W @ a
    v = T[:, 0] / np.where(T[:, 1] > 0, T[:, 1], np.nan)
    v = v[np.isfinite(v)]
    return [round(float(np.quantile(v, 0.05)), 5), round(float(np.quantile(v, 0.95)), 5)]


def aggregate(res):
    rows = [r for r in res if r["trade_pnl"] is not None]
    for r in rows:
        r["ct"] = r["maker_contracts"] + r["taker_contracts"]
        r["fills_n"] = r["maker_fills"] + 2 * r["taker_rt"]
        r["reward_cons"] = r["reward_raw"] * CAL
    H = sum(r["hours"] for r in rows)
    ct = sum(r["ct"] for r in rows)
    tp = sum(r["trade_pnl"] for r in rows)
    out = {"markets": len(rows), "market_hours": round(H, 3),
           "maker_fills": sum(r["maker_fills"] for r in rows),
           "taker_round_trips": sum(r["taker_rt"] for r in rows),
           "fills_per_mh": round(sum(r["fills_n"] for r in rows) / H, 3) if H else None,
           "contracts": round(ct, 3),
           "trade_pnl_settled_usd": round(tp, 4),
           "fees_usd": round(sum(r["fees"] for r in rows), 4),
           "spread_capture_usd": round(sum(r["spread_capture"] for r in rows), 4),
           "mk30_usd": round(sum(r["mk30_usd"] for r in rows), 4),
           "reward_raw_usd": round(sum(r["reward_raw"] for r in rows), 6),
           "reward_cons_usd": round(sum(r["reward_cons"] for r in rows), 6),
           "rest_contract_h": round(sum(r["rest_contract_h"] for r in rows), 3),
           "maker_ct_per_rest_ch": round(sum(r["maker_contracts"] for r in rows) /
                                         max(1e-9, sum(r["rest_contract_h"] for r in rows)), 3),
           "pnl_by_market": sorted(round(r["trade_pnl"], 3) for r in rows),
           "net_per_mh_trade": round(tp / H, 5) if H else None,
           "net_per_mh_trade_ci90": boot(rows, "trade_pnl", "hours"),
           "net_per_ct_trade": round(tp / ct, 5) if ct else None,
           "net_per_ct_trade_ci90": boot(rows, "trade_pnl", "ct"),
           "reward_cons_per_mh": round(sum(r["reward_cons"] for r in rows) / H, 6) if H else None,
           "worst_unmatched_usd": max([r["worst_unmatched_usd"] for r in rows] or [0]),
           "held_at_end_markets": sum(1 for r in rows if abs(r["pos"]["YES"] - r["pos"]["NO"]) > 0.005)}
    return out


def main():
    st = settlements()
    sets = {"FIT_29Nov": load_fit(), "TEST_2Dec": load_test()}
    result = {"label": "SIMULATED from recorded books; modelled rewards are "
                       "MODELLED (never realized); nothing filled",
              "period": PERIOD, "cal": CAL, "coverage": {}, "configs": {}}
    for nm, data in sets.items():
        sel = {k: selectable(v) for k, v in data.items()}
        sel = {k: v for k, v in sel.items() if len(v) >= 10}
        result["coverage"][nm + "_selectable_band"] = {
            "markets": len(sel), "market_hours": round(sum(sum(
                (b.t - a.t) for a, b in zip(v, v[1:]) if b.t - a.t <= 30)
                for v in sel.values()) / 3600, 3), "slugs": sorted(sel)}
        result["coverage"][nm] = {
            "markets": len(data),
            "with_settlement": sum(1 for s in data if s in st),
            "market_hours": round(sum(sum((b.t - a.t) for a, b in zip(v, v[1:])
                                          if b.t - a.t <= 30) for v in data.values()) / 3600, 3),
            "fair_ok_share": round(sum(1 for v in data.values() for s in v if band(s) is not None)
                                   / max(1, sum(len(v) for v in data.values())), 3),
            "slugs": sorted(data)}
    only = os.environ.get("ATP_ONLY")
    for c in CONFIGS:
        if only and not any(x in c["name"] for x in only.split(",")):
            continue
        result["configs"][c["name"]] = {}
        for nm, data in sets.items():
            res = [Mkt(sl, selectable(v), c, st.get(sl)).run()
                   for sl, v in sorted(data.items()) if len(selectable(v)) >= 10]
            agg = aggregate(res)
            agg["per_market"] = [{k: r[k] for k in ("slug", "hours", "maker_fills", "maker_contracts",
                                                    "taker_rt", "trade_pnl", "fees", "reward_raw",
                                                    "worst_unmatched_usd", "pos", "cnt")} for r in res]
            result["configs"][c["name"]][nm] = agg
            print(c["name"], nm, json.dumps({k: v for k, v in agg.items() if k != "per_market"}))
            sys.stdout.flush()
    out = os.environ.get("ATP_OUT") or os.path.join(HERE, "result.json")
    json.dump(result, open(out, "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
