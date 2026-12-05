#!/usr/bin/env python3
"""Test W of reports/pmus_sports_reward_refresh_preregistration_20261205.md: whole-position,
inventory-aware two-sided quoting on the PMUS sports recorder tape. HYPOTHETICAL.

Labels: matched-pair $, residual $ (settled), reward $ (MODELLED x kappa; NOT credited) and fees
($0, assumed) are kept separate. Markouts (mo60) are not P&L. Nothing here is realized.

    python3 -I inventory_policy_sim.py OUT_DIR TOUCH_JSONL_GZ SETTLE_UNION_JSON REWARD_PARAMS_JSON \
        REWARD_REFRESH_JSON TRADE_DUMP...

One continuous inventory trajectory per market and policy. Fill mechanics are those of
scripts/l5_sports_eval/reward_at_size.sim: 1-share maker BUYs (YES bid at the YES bid; NO bid =
YES offer at the ask); BACK queue = displayed touch size (k=0) or the family's median public-book
depth k ticks behind (k>=1); a taker print at or through our price consumes the queue ahead, then
fills us; cancel when the touch moves >= (k+2) ticks away or after 300 s; when the touch crosses
our level the queue ahead is 0. Decisions at each touch snapshot >= 30 s after the last one and
at the first snapshot after every fill. A gap > 60 s with no snapshot cancels every order (the
tape no longer shows the book) and is not counted as operating time.

Policies:
  BASE2      both sides at the touch, always.
  BASE2-CAP  BASE2, withholding a side whose fill would take the unmatched cost above $1.
  INV-R      src/pmus_l5_payoff.best_bid / retain decide each side (prices touch, -1, -2 ticks;
             config({}) defaults), fair = touch mid, edge = fair - price, max_qty 1, on the
             RESIDUAL position (matched pairs set aside); + stop rule (no add to a held side whose
             mid is >= 2 ticks below its average cost); + $1 unmatched-cost cap.
  INV-E      as INV-R on the FULL position (literal engine).
"""
import bisect
import collections
import datetime as dt
import gzip
import json
import math
import os
import random
import sys
from decimal import Decimal as D

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.insert(0, REPO)
from src import pmus_l5_payoff as PO  # noqa: E402

E = 1e-9
TICK = 0.01
HORIZON = 300.0
DECIDE_S = 30.0
GAP_S = 60.0
CAP_USD = 1.0
TOL = -0.10
NB = 1000
OUT, TOUCH, SETTLE, PARAMS, RREF = sys.argv[1:6]
TRADES = sys.argv[6:]
os.makedirs(OUT, exist_ok=True)
CFG = PO.config({})
POL = ("BASE2", "BASE2-CAP", "INV-R", "INV-E", "INV-R0")
# INV-R0 is a POST-HOC sensitivity (not pre-registered): INV-R with the engine offered the touch only
# (prices = [touch]), because best_bid's decay-0.5 score parks opening bids 1 tick behind the touch.


def op(fn):
    return gzip.open(fn, "rt") if fn.endswith(".gz") else open(fn)


def ts(s):
    s = s.rstrip("Z").replace("+00:00", "").replace(" ", "T")
    if "." in s:
        a, b = s.split(".")
        s = a + "." + b[:6]
    return dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp()


def fam(slug):  # identical to reward_at_size.fam
    p = slug.split("-")
    pre, lg = p[0], p[1]
    if pre == "cpc":
        return "BTC15m (not eligible)"
    if pre == "tsc":
        return "TT props: totals"
    if pre == "astatc":
        return "TT props: set winners"
    if lg in ("atp", "wta"):
        return "tennis ATP/WTA"
    if lg.startswith("itf"):
        return "tennis ITF"
    if lg == "utr":
        return "tennis UTR"
    if lg in ("atpdb", "wtadb"):
        return "tennis doubles"
    if lg.startswith("setka") or lg == "wtt":
        return "TT moneyline"
    return "other:" + pre + "-" + lg


# ------------------------------------------------------------------ inputs
ST = collections.defaultdict(list)
for ln in op(TOUCH):
    d = json.loads(ln)
    try:
        b, a, bq, aq = float(d["bid"]), float(d["ask"]), float(d["bq"]), float(d["aq"])
    except (TypeError, ValueError):
        continue
    if 0 < b < a < 1:
        ST[d["slug"]].append((ts(d["t"]), b, a, bq, aq))
for s in ST:
    ST[s].sort()
TRK = {}
for fn in TRADES:
    for x in json.load(op(fn))["deploy"]:
        m = x["message"]
        if not m.startswith("PMUS_TRADE_ROWS"):
            continue
        try:
            j = json.loads(m.split(" ", 1)[1])
        except Exception:
            continue
        for s, rr in j["markets"].items():
            for r in rr:
                TRK[(s, r["trade_time"], r["px"], r["qty"], r["dir"])] = r
T = collections.defaultdict(list)
for (s, tt, px, q, d_), r in TRK.items():
    try:
        b, a = float(r.get("bid_at_trade")), float(r.get("ask_at_trade"))
    except (TypeError, ValueError):
        b = a = float("nan")
    T[s].append((ts(tt), float(px), float(q), d_, b, a))
for s in T:
    T[s].sort()
SET = {k: float(v["settlementPx"]) for k, v in json.load(open(SETTLE))["markets"].items()
       if v.get("state") == "MARKET_STATE_EXPIRED" and v.get("settlementPx") is not None}
PR = json.load(open(PARAMS))
RR = json.load(open(RREF))
T_SPLIT = float(RR["t_split"])
T_END = min(max(x[0] for L in ST.values() for x in L), max(x[0] for v in T.values() for x in v))
MED_AHEAD = {tuple(k.split("|")[:1]) + (int(k.split("|")[1]),): v for k, v in PR["med_ahead"].items()}
QP = {}
for s in set(ST) | set(T):
    qv = [(t, b, a) for t, b, a, _, _ in ST.get(s, [])] + \
         [(t, b, a) for t, _, _, _, b, a in T.get(s, []) if b == b and a == a and 0 < b < a < 1]
    qv.sort()
    QP[s] = ([x[0] for x in qv], qv)


def mid_at(s, t):
    tt, qv = QP[s]
    k = bisect.bisect_right(tt, t) - 1
    if k < 0 or tt[-1] < t:
        return None
    return (qv[k][1] + qv[k][2]) / 2


# ------------------------------------------------------------------ policy decisions
def unmatched_cost_after(pos, cost, side, px):
    y, n = pos["YES"] + (1 if side == "YES" else 0), pos["NO"] + (1 if side == "NO" else 0)
    cy, cn = cost["YES"] + (px if side == "YES" else 0), cost["NO"] + (px if side == "NO" else 0)
    if y > n:
        return (y - n) * cy / y
    if n > y:
        return (n - y) * cn / n
    return 0.0


def residual_view(pos, cost):
    m = min(pos["YES"], pos["NO"])
    p = {s: pos[s] - m for s in ("YES", "NO")}
    c = {s: (cost[s] * (pos[s] - m) / pos[s]) if pos[s] > 0 else 0.0 for s in ("YES", "NO")}
    return p, c


def decide(pol, pos, cost, side, touch_own, mid_own, resting):
    """-> (our_px, k) to quote on `side`, or None. resting: (our_px, k, rem) or None."""
    if pol == "BASE2":
        return (touch_own, 0)
    if pol == "BASE2-CAP":
        return None if unmatched_cost_after(pos, cost, side, touch_own) > CAP_USD + E else (touch_own, 0)
    p, c = residual_view(pos, cost) if pol in ("INV-R", "INV-R0") else (pos, cost)
    # stop rule: no add to a held (residual-heavy) side whose mid fell >= 2 ticks below its avg cost
    if p[side] > p["NO" if side == "YES" else "YES"] and p[side] > 0:
        if mid_own < c[side] / p[side] - 2 * TICK + E:
            return None
    pp = {k: D(str(round(v, 6))) for k, v in p.items()}
    cc = {k: D(str(round(v, 6))) for k, v in c.items()}
    prices = [D(str(round(touch_own - i * TICK, 4))) for i in range(1 if pol == "INV-R0" else 3)
              if touch_own - i * TICK > E]
    fair = D(str(round(mid_own, 6)))

    def edge(px):
        return fair - px

    best = PO.best_bid(pp, cc, side, prices, edge, D(1), CFG, step="1")
    if resting is not None:
        r = PO.retain(pp, cc, side, D(str(round(resting[0], 4))), D(str(resting[2])), best, edge, CFG,
                      k_rest=resting[1], step="1")
        if r["keep"]:
            if unmatched_cost_after(pos, cost, side, resting[0]) > CAP_USD + E:
                return None
            return (resting[0], resting[1])
    if best is None:
        return None
    px = float(best["px"])
    if unmatched_cost_after(pos, cost, side, px) > CAP_USD + E:
        return None
    return (px, int(best["k"]))


# ------------------------------------------------------------------ simulation of one market x policy
def run(s, pol, t_lo, t_hi):
    fm = fam(s)
    L = [x for x in ST[s] if t_lo <= x[0] < t_hi and x[0] <= T_END]
    TT = [x for x in T.get(s, []) if t_lo <= x[0] < t_hi and x[0] <= T_END]
    if len(L) < 2:
        return None
    pos = {"YES": 0, "NO": 0}
    cost = {"YES": 0.0, "NO": 0.0}
    orders = {"YES": None, "NO": None}   # dict(px_book, our_px, k, Q, rem, t0)
    fills = []
    rest_h = collections.Counter()       # k -> resting side-hours
    op_h = 0.0
    last_dec = -1e18
    need_dec = False
    last_t = None
    cur = None                           # latest snapshot
    i = j = 0
    max_res = 0
    while i < len(TT) or j < len(L):
        tn_t = TT[i][0] if i < len(TT) else 1e18
        tn_s = L[j][0] if j < len(L) else 1e18
        t = min(tn_t, tn_s)
        # accrue resting time since the last event (only while the book is visible)
        if last_t is not None and cur is not None and t - cur[0] <= GAP_S:
            for sd in ("YES", "NO"):
                o = orders[sd]
                if o is not None:
                    rest_h[o["k"]] += (t - last_t) / 3600
        last_t = t
        if tn_t <= tn_s:
            tt_, px, qq, d_, _, _ = TT[i]
            i += 1
            if cur is None or tt_ - cur[0] > GAP_S:
                continue
            for sd in ("YES", "NO"):
                o = orders[sd]
                if o is None:
                    continue
                hit = (sd == "YES" and d_ == "sell" and px <= o["px_book"] + E) or \
                      (sd == "NO" and d_ == "buy" and px >= o["px_book"] - E)
                if not hit:
                    continue
                avail = qq
                if o["Q"] > 0:
                    u = min(o["Q"], avail)
                    o["Q"] -= u
                    avail -= u
                f = min(o["rem"], avail)
                if f > 0:
                    fills.append((tt_, sd, o["our_px"], f))
                    pos[sd] += f
                    cost[sd] += f * o["our_px"]
                    o["rem"] -= f
                    need_dec = True
                    if o["rem"] <= E:
                        orders[sd] = None
            max_res = max(max_res, abs(pos["YES"] - pos["NO"]))
            continue
        snap = L[j]
        j += 1
        t, b, a, bq, aq = snap
        if cur is not None and t - cur[0] > GAP_S:
            orders = {"YES": None, "NO": None}           # book not visible: nothing rests
        elif cur is not None:
            op_h += (t - cur[0]) / 3600
        cur = snap
        for sd in ("YES", "NO"):
            o = orders[sd]
            if o is None:
                continue
            lvl = b if sd == "YES" else a
            away = (lvl - o["px_book"]) if sd == "YES" else (o["px_book"] - lvl)
            if away >= (o["k"] + 2) * TICK - E or t - o["t0"] >= HORIZON:
                orders[sd] = None
            elif away < -E:
                o["Q"] = 0.0
        if not (need_dec or t - last_dec >= DECIDE_S):
            continue
        last_dec, need_dec = t, False
        mid = (b + a) / 2
        for sd in ("YES", "NO"):
            touch_own = b if sd == "YES" else 1 - a
            mid_own = mid if sd == "YES" else 1 - mid
            o = orders[sd]
            rs = None if o is None else (o["our_px"], o["k"], o["rem"])
            want = decide(pol, pos, cost, sd, touch_own, mid_own, rs)
            if want is None:
                orders[sd] = None
                continue
            if o is not None and abs(o["our_px"] - want[0]) < E:
                continue
            our_px, k = want
            if not (0 < our_px < 1):
                orders[sd] = None
                continue
            px_book = our_px if sd == "YES" else round(1 - our_px, 4)
            Q0 = (bq if sd == "YES" else aq) if k == 0 else MED_AHEAD.get((fm, k), 0.0)
            orders[sd] = dict(px_book=px_book, our_px=our_px, k=k, Q=Q0, rem=1.0, t0=t)
    # ---- accounting
    y, n = pos["YES"], pos["NO"]
    m = min(y, n)
    ay = cost["YES"] / y if y > 0 else 0.0
    an = cost["NO"] / n if n > 0 else 0.0
    matched_usd = m * (1 - ay - an)
    r = abs(y - n)
    heavy = "YES" if y > n else "NO"
    avg_h = ay if heavy == "YES" else an
    st = SET.get(s)
    res_settled = None if st is None else (r * ((st if heavy == "YES" else 1 - st) - avg_h) if r > 0 else 0.0)
    lm = mid_at(s, L[-1][0])
    res_mark = 0.0 if r == 0 else (None if lm is None else r * ((lm if heavy == "YES" else 1 - lm) - avg_h))
    mr = PR["model_rew"].get(fm) or {}
    reward_model = sum((mr.get(str(k)) or 0.0) * h for k, h in rest_h.items())
    mo60 = 0.0
    mo_ok = True
    for tf, sd, px, f in fills:
        m60 = mid_at(s, tf + 60)
        if m60 is None:
            mo_ok = False
            continue
        mo60 += ((m60 if sd == "YES" else 1 - m60) - px) * f
    return dict(slug=s, fam=fm, op_h=op_h, fills=sum(f for *_, f in fills), matched=m, matched_usd=matched_usd,
                resid=r, resid_settled=res_settled, resid_mark=res_mark, reward_model=reward_model,
                rest_side_h=sum(rest_h.values()), mo60=mo60, mo_ok=mo_ok, max_resid=max_res,
                settled=st is not None, pair_cost=(ay + an) if m > 0 else None)


# ------------------------------------------------------------------ run everything
ELIG = [f for f in PR["model_rew"]]
MK = sorted(s for s in ST if fam(s) in ELIG)
RES = {}   # (window, pol) -> list of market dicts
for win, lo, hi in (("full", -1e18, 1e18), ("H1", -1e18, T_SPLIT), ("H2", T_SPLIT, 1e18)):
    for pol in POL:
        RES[(win, pol)] = [x for x in (run(s, pol, lo, hi) for s in MK) if x is not None]
rng = random.Random(23)


def kap(fm):
    k = PR["kappa"].get(fm)
    return (k[0] if k else 0.0), (PR["kappa_bs"].get(fm) or [0.0])


def summarize(R, fm_filter):
    """settled markets only. Returns per-hour components and the 90% CI of net."""
    R = [x for x in R if fm_filter(x["fam"]) and x["settled"] and x["op_h"] > 0]
    if not R:
        return None
    H = sum(x["op_h"] for x in R)

    def net_of(smp, i=None):
        h = sum(x["op_h"] for x in smp)
        tot = 0.0
        for x in smp:
            k0, kb = kap(x["fam"])
            kk = k0 if i is None else kb[i % len(kb)]
            tot += x["matched_usd"] + x["resid_settled"] + kk * x["reward_model"]
        return tot / h
    est = net_of(R)
    bs = sorted(net_of([R[rng.randrange(len(R))] for _ in R], i) for i in range(NB))
    rew = sum(kap(x["fam"])[0] * x["reward_model"] for x in R) / H
    rmod = sum(x["reward_model"] for x in R) / H
    trade = sum(x["matched_usd"] + x["resid_settled"] for x in R) / H
    return dict(markets=len(R), op_h=H, net=est, ci=[bs[int(0.05 * NB)], bs[int(0.95 * NB)]],
                matched_usd_h=sum(x["matched_usd"] for x in R) / H, resid_usd_h=sum(x["resid_settled"] for x in R) / H,
                reward_usd_h=rew, fees_usd_h=0.0, matched_sh_h=sum(x["matched"] for x in R) / H,
                resid_sh_h=sum(x["resid"] for x in R) / H, fills_h=sum(x["fills"] for x in R) / H,
                mo60_h=sum(x["mo60"] for x in R) / H, rest_side_h=sum(x["rest_side_h"] for x in R) / H,
                max_resid=max(x["max_resid"] for x in R), reward_model_h=rmod,
                kappa_break_even=(-trade / rmod) if rmod > 0 else None,
                pair_cost=(sum(x["pair_cost"] * x["matched"] for x in R if x["pair_cost"] is not None) /
                           max(sum(x["matched"] for x in R if x["pair_cost"] is not None), E)))


GROUPS = [(f, (lambda g: (lambda z: z == g))(f)) for f in ELIG] + [("ALL eligible sports", lambda z: True)]
OUTJ = {"t_split": T_SPLIT, "tape_end": T_END, "cfg": {k: str(v) for k, v in CFG.items()}, "groups": {}}
P = ["# Test W: whole-position two-sided quoting, per settled market-hour (HYPOTHETICAL; reward MODELLED x kappa, "
     "NOT credited; fees $0 assumed; mo60 is a markout, not P&L)", "",
     f"tape end {dt.datetime.fromtimestamp(T_END, dt.timezone.utc):%H:%M:%S}Z; half split "
     f"{dt.datetime.fromtimestamp(T_SPLIT, dt.timezone.utc):%H:%M:%S}Z; markets simulated {len(MK)}; settled {sum(s in SET for s in MK)}; "
     f"payoff cfg {OUTJ['cfg']}", "",
     "| group | policy | window | settled mkts | op h | matched sh/h | pair cost | matched $/h | residual sh/h | residual $/h | "
     "reward $/h (model x kappa) | fees | NET $/h [90% CI] | mo60 $/h | max residual sh | break-even kappa |",
     "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
for g, ff in GROUPS:
    OUTJ["groups"][g] = {}
    for pol in POL:
        for win in ("full", "H1", "H2"):
            S_ = summarize(RES[(win, pol)], ff)
            OUTJ["groups"][g][f"{pol}|{win}"] = S_
            if S_ is None:
                continue
            P.append(f"| {g} | {pol} | {win} | {S_['markets']} | {S_['op_h']:.2f} | {S_['matched_sh_h']:.2f} | "
                     f"{S_['pair_cost']:.4f} | {S_['matched_usd_h']:+.3f} | {S_['resid_sh_h']:.2f} | {S_['resid_usd_h']:+.3f} | "
                     f"{S_['reward_usd_h']:.4f} | 0 | {S_['net']:+.3f} [{S_['ci'][0]:+.3f}, {S_['ci'][1]:+.3f}] | "
                     f"{S_['mo60_h']:+.3f} | {S_['max_resid']:.0f} | "
                     f"{'n/a' if S_['kappa_break_even'] is None else format(S_['kappa_break_even'], '.1f')} |")
# ---- pre-registered verdicts
P += ["", "## Pre-registered verdicts (INV-R primary; INV-E secondary)", "",
      "| group | policy | 1. net>0 & CI lb > -0.10 in H1 and H2 | 2. residual loss <= 0.5 x BASE2 | "
      "3. matched >= 0.80 x BASE2 | 4. >= 10 settled mkts per half | VERDICT |", "|---|---|---|---|---|---|---|"]
for g, ff in GROUPS:
    G_ = OUTJ["groups"][g]
    for pol in ("INV-R", "INV-E", "INV-R0"):
        h1, h2 = G_.get(f"{pol}|H1"), G_.get(f"{pol}|H2")
        bf, pf = G_.get("BASE2|full"), G_.get(f"{pol}|full")
        if not (h1 and h2 and bf and pf):
            continue
        c4 = h1["markets"] >= 10 and h2["markets"] >= 10
        c1 = all(h["net"] > 0 and h["ci"][0] > TOL for h in (h1, h2))
        bl = -bf["resid_usd_h"]
        il = -pf["resid_usd_h"]
        if bl <= 0:
            c2, c2s = False, f"moot (BASE2 residual {bf['resid_usd_h']:+.3f} $/h is a gain)"
        else:
            c2 = il <= 0.5 * bl
            c2s = f"{'YES' if c2 else 'NO'} ({il:+.3f} vs {bl:+.3f} $/h loss)"
        c3 = pf["matched_sh_h"] >= 0.8 * bf["matched_sh_h"]
        v = "BLOCKED" if not c4 else ("PASS" if (c1 and c2 and c3) else "FAIL")
        OUTJ["groups"][g][f"{pol}|verdict"] = dict(c1=c1, c2=c2, c3=c3, c4=c4, verdict=v)
        P.append(f"| {g} | {pol} | {'YES' if c1 else 'NO'} ({h1['net']:+.3f} [{h1['ci'][0]:+.3f}]; {h2['net']:+.3f} "
                 f"[{h2['ci'][0]:+.3f}]) | {c2s} | {'YES' if c3 else 'NO'} ({pf['matched_sh_h']:.2f} vs "
                 f"{bf['matched_sh_h']:.2f}) | {'YES' if c4 else 'NO'} ({h1['markets']}/{h2['markets']}) | **{v}** |")
# per-market trajectories (full window) for the evidence file
traj = [dict(x, policy=pol) for pol in POL for x in RES[("full", pol)]]
with gzip.open(os.path.join(OUT, "trajectories_full.jsonl.gz"), "wt") as fh:
    for x in traj:
        fh.write(json.dumps(x) + "\n")
open(os.path.join(OUT, "inventory_policy_tables.md"), "w").write("\n".join(P) + "\n")
json.dump(OUTJ, open(os.path.join(OUT, "inventory_policy.json"), "w"), indent=1, default=str)
print("\n".join(P))
