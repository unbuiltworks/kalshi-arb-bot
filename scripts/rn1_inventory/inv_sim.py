"""RN1 sports inventory x intl fair value: loaders and the sequential maker simulator.

HYPOTHETICAL / SIMULATED tape replay on recorded public books. Never realized P&L.
Reuses scripts/intl_lead/il_sim.py (market preparation, side-view books, the BACK/FRONT
maker fill model `buy_fill`, intl-fair lookup) unchanged.

One resting 1-share BUY per side per market at a time (the RN1 lane rests at most one
bid per side). Each policy decides, at every sample, whether to place (when nothing rests
and the post-fill replenish cooldown has passed) and whether to pull a resting bid. A bid
whose side's touch moves above it is repriced (cancelled, then re-placed if the rule still
passes). Placement is live from the first sample >= decision + LP; a cancel is effective
from the first sample >= decision + LC; fills before that still count.

Fill class at the fill sample (side view):
  PT  "price-through": the ask reached our price, or the best bid is now BELOW our price
      (the level we rested at was consumed);
  Q   "queue": our level survived (best bid still >= our price).
Inputs used for a decision at sample i are only those received at or before T[i].
"""
import bisect
import json
import math
import os
import pickle
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "scripts", "intl_lead"))
import il_data as L  # noqa: E402
import il_sim as S  # noqa: E402

EPS = S.EPS
SIDES = ("YES", "NO")
HZ = (5, 30, 120, 300)
LP, LC = 1.0, 2.0
PX_MIN, PX_MAX = 0.20, 0.92          # RN1 price band (src/pmus_rn1_replica.py defaults)
COOLDOWN = 60.0                       # PMUS_RN1_REFILL_COOLDOWN_S default
STABLE_S, STABLE_RANGE = 10.0, 0.01   # RN1_FAIR_STABLE_S / RN1_FAIR_MAX_RANGE_USD defaults


# ------------------------------------------------------------------ loaders
def load_design(cache_dir):
    fn = os.path.join(cache_dir, "il_tapes.pkl")
    if os.path.exists(fn):
        return pickle.load(open(fn, "rb"))
    d = L.load_tapes()
    pickle.dump(d, open(fn, "wb"))
    return d


def _lv(rows):
    return [(float(p), float(q)) for p, q in rows if float(q) > 0]


def load_fwd(tape_fn, t_cut=None):
    """scripts/rn1_inventory/fwd_recorder.py tape -> {"fwd": {slug: [rows]}}. Decision clock =
    the intl receive time (both reads complete); PMUS book read just before it."""
    out = {}
    for line in open(tape_fn):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if "pm" not in d:
            continue
        it, pm = d["intl"], d["pm"]
        t = float(it.get("obs") or d["t"])
        if t_cut is not None and t >= t_cut:
            continue
        fair = fair_t = spr = None
        if it["b"] and it["a"]:
            ib, ia = it["b"][0][0], it["a"][0][0]
            if 0 < ib < ia < 1:
                fair, fair_t, spr = (ib + ia) / 2, t, ia - ib
        try:
            vol = float(pm.get("vol")) if pm.get("vol") is not None else None
        except (TypeError, ValueError):
            vol = None
        out.setdefault(d["slug"], []).append(
            {"t": t, "state": pm.get("state"), "fair_yes": fair, "fair_t": fair_t, "fair_spr": spr,
             "bids": _lv(pm["b"]), "asks": _lv(pm["a"]), "vol": vol})
    return {"fwd": L._finish(out)}


def load_prosp(seg_dirs):
    """edge_taker_rc prospective samples (top of book only, no volume) -> {"prosp": {...}}."""
    out = {}
    for sd in seg_dirs:
        for line in open(os.path.join(sd, "samples.jsonl")):
            d = json.loads(line)
            pm, it = d["pm"], d["intl"]
            t = float(d["t"])
            fair = fair_t = spr = None
            ib, ia = float(it["bid"]), float(it["ask"])
            if 0 < ib < ia < 1:
                fair, fair_t, spr = (ib + ia) / 2, min(t, float(it["observed"])), ia - ib
            out.setdefault(d["slug"], []).append(
                {"t": t, "state": L.OPEN, "fair_yes": fair, "fair_t": fair_t, "fair_spr": spr,
                 "bids": [(float(pm["bid"]), float(pm["bid_qty"]))],
                 "asks": [(float(pm["ask"]), float(pm["ask_qty"]))], "vol": None})
    return {"prosp": L._finish(out)}


# ------------------------------------------------------------------ features
def band(m, t, side):
    """Engine intl_fair_band analogue on the side: (fs_now, fs_lo, settled)."""
    f = S.lookup(m, t)
    if f is None:
        return None, None, False
    frt, frv = m["frt"], m["frv"]
    j = bisect.bisect_right(frt, t) - 1
    k = bisect.bisect_left(frt, t - STABLE_S, 0, j + 1)
    k0 = max(0, k - 1)                      # keep one reading older than the period
    vals = frv[k0:j + 1]
    span = t - frt[k0]
    # an unbroken history: no gap longer than MAX_AGE inside the window
    for a, b in zip(frt[k0:j], frt[k0 + 1:j + 1]):
        if b - a > S.MAX_AGE:
            span = min(span, t - b)
    lo, hi = min(vals), max(vals)
    settled = span >= STABLE_S - EPS and hi - lo <= STABLE_RANGE + EPS
    if side == "YES":
        return f, lo, settled
    return 1 - f, 1 - hi, settled


def side_fair(m, t, side):
    f = S.lookup(m, t)
    if f is None:
        return None
    return f if side == "YES" else 1 - f


def side_mid(m, k, side):
    b, a = S.book(m, k, side)
    return (b[0][0] + a[0][0]) / 2


def mark(m, t, side, h):
    T = m["t"]
    k = bisect.bisect_left(T, t + h)
    while k < len(T) and not m["ok"][k]:
        k += 1
    if k >= len(T) or T[k] > t + h + max(10.0, 0.5 * h):
        return None
    return side_mid(m, k, side)


# ------------------------------------------------------------------ policies
# A policy is a dict: {"name", "depth": ticks behind touch, "place": fn(ctx)->bool,
# "pull": fn(ctx)->bool}. ctx: m, t, side, P, fs (fresh side fair or None), lo, settled,
# mid (side mid), drift(w) -> fs(t) - fs(t - w) or None, rng.
def P_NOINTL(depth=0):
    return {"name": "NOINTL_D%d" % depth, "depth": depth,
            "place": lambda c: True, "pull": lambda c: False}


def P_CUR(depth=1, adv=0.01, extra=None, name=None):
    """d40c7ebc1 RN1 path with the intl guard: new bid only on a settled fair band with
    P <= fair_lo - adverse (edge gate, 1 step) and P <= fair - 1 tick (guard); pulled when the
    re-judged gate fails (no fresh/settled fair, or P above the bound) or the guard fails."""
    def ok(c):
        if c["fs"] is None or not c["settled"]:
            return False
        if c["P"] > c["lo"] - adv + EPS or c["P"] > c["fs"] - c["tick"] + EPS:
            return False
        return extra(c) if extra else True
    return {"name": name or "CUR_D%d" % depth, "depth": depth, "place": ok,
            "pull": lambda c: not ok(c)}


def P_MARGIN(m_place, m_pull, depth=0, name=None):
    """Fresh intl fair only (no stability requirement): place iff P <= fs - m_place; pull when
    no fresh fair or P > fs - m_pull."""
    def place(c):
        return c["fs"] is not None and c["P"] <= c["fs"] - m_place + EPS

    def pull(c):
        return c["fs"] is None or c["P"] > c["fs"] - m_pull + EPS
    return {"name": name or "M%g_%g_D%d" % (100 * m_place, 100 * m_pull, depth), "depth": depth,
            "place": place, "pull": pull}


def P_DRIFT(base, x, w):
    """base policy plus: skip / pull while the side's intl fair fell by >= x over the last w s."""
    def falling(c):
        d = c["drift"](w)
        return d is not None and d <= -x + EPS
    return {"name": "%s+DR%g_%d" % (base["name"], 100 * x, w), "depth": base["depth"],
            "place": lambda c: base["place"](c) and not falling(c),
            "pull": lambda c: base["pull"](c) or falling(c)}


def P_IMPROVE(m_place=None, m_pull=None, name=None):
    """Form a NEW level one tick inside the spread (we are first at it by construction);
    with m_place set, only when the side's fresh intl fair is >= P + m_place, pulled when it
    falls below P + m_pull (or goes stale)."""
    if m_place is None:
        return {"name": name or "IMP_NOINTL", "depth": -1, "place": lambda c: True,
                "pull": lambda c: False}
    p = P_MARGIN(m_place, m_pull, -1)
    p["name"] = name or "IMP_M%g_%g" % (100 * m_place, 100 * m_pull)
    return p


def P_RANDOM(p_place, h_pull, depth, seed):
    """Same-volume random control: no intl input; places with probability p_place at each
    eligible decision and pulls a resting bid with hazard h_pull per decision."""
    rng = random.Random(seed)
    return {"name": "RND", "depth": depth,
            "place": lambda c: rng.random() < p_place, "pull": lambda c: rng.random() < h_pull}


# ------------------------------------------------------------------ simulator
def run(m, pol, queue="BACK", cooldown=COOLDOWN, band_px=(PX_MIN, PX_MAX)):
    """-> (fills, stats). fills: dicts with side, P, t, q, cls, mo{h}, settled."""
    T, n, tick = m["t"], len(m["t"]), m["tick"]
    front = queue == "FRONT"
    fills = []
    st = {"decisions": 0, "eligible": 0, "placed": 0, "pulled": 0, "repriced": 0,
          "rest_s": 0.0, "pull_decisions": 0}
    for side in SIDES:
        rest = None             # dict P, A, live_t, cancel_t, filled, prev
        last_fill = -1e18
        prev_ok = None
        for i in range(n):
            if S._left_open(m, i):
                rest = None
                prev_ok = None
                continue
            if not m["ok"][i]:
                continue
            t = T[i]
            if rest is not None and prev_ok is not None and t >= rest["live_t"] - EPS:
                if rest["started"]:
                    st["rest_s"] += t - T[prev_ok]
                    b0, b1 = S.book(m, prev_ok, side), S.book(m, i, side)
                    f, rest["A"], thr = S.buy_fill(rest["P"], rest["A"], 1.0 - rest["filled"], b0, b1,
                                                  S.dvol(m, prev_ok, i), front)
                    if f > EPS:
                        rest["filled"] += f
                        bb = b1[0][0][0] if b1[0] else 0.0
                        cls = "PT" if (thr or bb < rest["ref"] - EPS) else "Q"
                        fills.append(_fill(m, side, rest["P"], t, f, cls, rest["t0"]))
                        if rest["filled"] >= 1.0 - 1e-6:
                            rest = None
                            last_fill = t
                else:
                    # order becomes live at this sample: queue ahead = displayed size at P now
                    rest["started"] = True
                    rest["A"] = 0.0 if front else S.size_at(S.book(m, i, side)[0], rest["P"])
            if rest is not None and rest["cancel_t"] is not None and t >= rest["cancel_t"] - EPS:
                if rest["filled"] > EPS:
                    last_fill = t
                rest = None
            prev_ok = i
            bids, asks = S.book(m, i, side)
            if not bids or not asks:
                continue
            touch = bids[0][0]
            st["decisions"] += 1
            fs, lo, settled = band(m, t, side)
            mid = (bids[0][0] + asks[0][0]) / 2

            def drift(w, t=t, fs=fs):
                if fs is None:
                    return None
                g = side_fair(m, t - w, side)
                return None if g is None else fs - g
            if rest is not None:
                if rest["cancel_t"] is not None:
                    continue
                c = {"m": m, "t": t, "side": side, "P": rest["P"], "fs": fs, "lo": lo,
                     "settled": settled, "mid": mid, "drift": drift, "tick": tick}
                st["pull_decisions"] += 1
                if touch > rest["P"] + EPS:
                    rest["cancel_t"] = t + LC
                    st["repriced"] += 1
                elif pol["pull"](c):
                    rest["cancel_t"] = t + LC
                    st["pulled"] += 1
                continue
            if t - last_fill < cooldown - EPS:
                continue
            P = round(touch - pol["depth"] * tick, 6)
            if P < band_px[0] - EPS or P > band_px[1] + EPS or P >= asks[0][0] - EPS:
                continue
            st["eligible"] += 1
            c = {"m": m, "t": t, "side": side, "P": P, "fs": fs, "lo": lo, "settled": settled,
                 "mid": mid, "drift": drift, "tick": tick}
            if pol["place"](c):
                st["placed"] += 1
                rest = {"P": P, "A": 0.0, "live_t": t + LP, "cancel_t": None, "filled": 0.0,
                        "started": False, "t0": t, "ref": min(P, touch)}
    return fills, st


def _fill(m, side, P, t, q, cls, t0):
    Ys = m["Y"] if side == "YES" else 1 - m["Y"]
    mo = {}
    for h in HZ:
        x = mark(m, t, side, h)
        mo[h] = None if x is None else x - P
    return {"slug": m["slug"], "fam": m["fam"], "tag": m["tag"], "side": side, "P": P, "t": t,
            "q": q, "cls": cls, "mo": mo, "settled": Ys - P, "t0": t0}


# ------------------------------------------------------------------ statistics
def boot_ci(groups, stat, B=1000, seed=3, alpha=0.10):
    """Cluster bootstrap over the keys of `groups` (dict key -> rows); stat(rows) -> float|None."""
    rng = random.Random(seed)
    keys = list(groups)
    if not keys:
        return None, None, None
    full = stat([r for k in keys for r in groups[k]])
    vals = []
    for _ in range(B):
        rows = []
        for _k in keys:
            rows.extend(groups[keys[rng.randrange(len(keys))]])
        v = stat(rows)
        if v is not None:
            vals.append(v)
    if not vals:
        return full, None, None
    vals.sort()
    lo = vals[int(alpha / 2 * len(vals))]
    hi = vals[min(len(vals) - 1, int((1 - alpha / 2) * len(vals)))]
    return full, lo, hi


def wmean(rows, key):
    num = den = 0.0
    for r in rows:
        v = key(r)
        if v is None:
            continue
        num += r["q"] * v
        den += r["q"]
    return None if den <= 0 else num / den


def cluster_key(r):
    """Game cluster: the market slug (one moneyline per game on these tapes)."""
    return r["slug"]


def hours(m, t_lo=None, t_hi=None):
    h, prev = 0.0, None
    for t, ok in zip(m["t"], m["ok"]):
        if not ok:
            continue
        if prev is not None and t - prev <= 60 and (t_lo is None or prev >= t_lo) and \
                (t_hi is None or prev < t_hi):
            h += t - prev
        prev = t
    return h / 3600.0
