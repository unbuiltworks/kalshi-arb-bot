#!/usr/bin/env python3
"""Sports liquidity-reward economics across quote sizes (5 Dec 2026). MODELLING ONLY.

This script does not propose or authorise any live order size. Rewards are MODELED and are not
P&L until credited. Markouts are not P&L. Fees are taken as $0 (no fee measured on maker fills).

    python3 -I reward_at_size.py OUT_DIR STATUS_JSONL[.gz] BOOKS_JSONL[,BOOKS_JSONL...] \
        BBO_JSON[,BBO_JSON...] ROWS116_CSV MARKET_JOIN_CSV CATALOGUE_JSON TRADE_DUMP[.gz]...

What it computes:

1. REWARD SHARE vs SIZE (venue rule, copied from src/pmus_sports_rewards.walk_side).
   - Each side of the book is walked from best until the cumulative size (ours included) reaches
     targetSize. Every level inside the walk scores DF**ticks_from_best * size.
   - Our order of q shares k ticks behind best scores DF**k * q, if its level is inside the walk.
   - share = ours / (ours + others). The side scores only if it reaches targetSize.
   - maxSpread (UTR) requires both sides to reach targetSize, with size-adjusted prices within
     maxSpread of their midpoint.
   - Model $/h for one side = 0.5 * pool / period_s * 3600 * share. This reads each programme's
     pool per market, which is an upper bound: the venue shares a pool across a programme's
     markets, and the calibration below absorbs that.
   - Competing liquidity comes from full public books (keyless GET /v1/markets/{slug}/book),
     sampled repeatedly. Programme parameters come from keyless GET /v1/incentives.

2. CALIBRATION against what the venue actually computed for our own resting orders.
   (a) rows_116, 14 Nov - 1 Dec: every venue reward row, with our resting contract-minutes,
       mean size and ticks behind. These rows are conditional on a row existing, so they are
       optimistic.
   (b) 22-30 Nov: every market where we rested in an eligible family, including markets where
       the venue computed $0 (no row). This is the central estimate.
   kappa = venue $ / model $, pooled, with a 90% CI bootstrapped over markets.
   The calibration error is reported as kappa's CI and the per-market spread of actual/model.

3. INVENTORY LOSS vs SIZE from the recorder tape (PMUS_WS_STATUS touch + PMUS_TRADE_ROWS).
   - A hypothetical maker buy of q shares is placed k ticks behind the touch, on each side, every
     30 s per market.
   - FRONT: queue ahead = 0. BACK: queue ahead = displayed touch size for k=0, or the median
     displayed size k ticks behind best in the public books of that family for k>=1.
   - Each taker print at or through our price first consumes the queue ahead, then fills us.
     Larger orders therefore take more of each sweep: the tape's own sweep-size distribution is
     used, and per-share adverse selection is not assumed constant.
   - The order rests until full, until the touch moves >= 2 ticks away from our level, or for
     300 s.
   - Edge per filled share = mid(+60 s) - price (YES terms flipped for NO).
   - Loss per resting hour = -sum(edge * filled) / resting hours.

4. NET per resting hour = kappa * model reward(q, k) - loss(q, k), with a 90% CI bootstrapped
   jointly over markets (tape) and over kappa's bootstrap. Also reported:
   - hours to the $1 payout floor;
   - capital (resting collateral + one hour of accumulated inventory);
   - settlement SD per hour of the residual (a binary settles at 0 or 1);
   - minutes until the $1 one-sided imbalance cap binds.

5. TWO-SIDED quoting (YES bid + NO bid, same q and k):
   - expected net is additive across the two sides;
   - what changes is the matched fraction (a matched pair redeems at $1), the residual
     variance, and cap compliance.
"""
import bisect
import collections
import csv
import datetime as dt
import gzip
import json
import math
import os
import random
import sys

E = 1e-9
TICK = 0.01
SIZES = [1, 5, 10, 25, 50, 100]
KS = [0, 1, 2]
HORIZON = 300.0
# the period convention of scripts/l5_sports_eval/reward_maker_sim.PERIOD_S_LIVE (live) and
# src/pmus_sports_rewards.period_pacing (day_of = 6 h). kappa is fitted under the same convention.
PERIOD_S_LIVE = {"atp": 7200, "wta": 7200, "itfwo": 5400, "itfme": 5400}
PERIOD_S_LIVE_DEFAULT = 9000
PERIOD_S_DAYOF = 6 * 3600
B = 1000
rng = random.Random(11)


def op(fn):
    return gzip.open(fn, "rt") if fn.endswith(".gz") else open(fn)


def ts(s):
    s = s.rstrip("Z").replace("+00:00", "").replace(" ", "T")
    if "." in s:
        a, b = s.split(".")
        s = a + "." + b[:6]
    return dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp()


def fam(slug):
    """Reward family. TT props split into totals (tsc) and set winners (astatc)."""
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


def period_s(phase, slug):
    if phase == "day_of":
        return PERIOD_S_DAYOF
    return PERIOD_S_LIVE.get(slug.split("-")[1], PERIOD_S_LIVE_DEFAULT)


def num(v):
    if isinstance(v, dict):
        v = v.get("value")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ venue scoring (one side)
def walk(levels, k, q, df, target):
    """levels best-first [(px, qty)] on one side, px in that side's own terms (higher = better).
    Our q sits k ticks behind best. Returns (share, qualifies, size_adj_px, queue_ahead_at_level)."""
    if not levels:
        return (1.0 if q >= target else 0.0), q >= target, None, 0.0
    best = levels[0][0]
    our_px = round(best - k * TICK, 4)
    merged = []
    placed = False
    ahead_at_level = 0.0
    for px, qty in levels:
        if not placed and px < our_px - E:
            merged.append((our_px, 0.0, True))
            placed = True
        if not placed and abs(px - our_px) < E:
            merged.append((px, qty, True))
            ahead_at_level = qty
            placed = True
            continue
        merged.append((px, qty, False))
    if not placed:
        merged.append((our_px, 0.0, True))
    cum = others = ours = 0.0
    adj = None
    for i, (px, qty, mine) in enumerate(merged):
        if i > 0 and cum >= target:
            break
        kk = int(round((best - px) / TICK))
        others += (df ** kk) * qty
        cum += qty
        if mine:
            ours = (df ** kk) * q
            cum += q
        adj = px
    qual = cum >= target - E
    share = ours / (ours + others) if (qual and ours > 0) else 0.0
    return share, qual, adj, ahead_at_level


def side_levels(book, side):
    """YES side: YES bids. NO side: our NO bid at n == YES offer at 1-n; in NO terms bids are 1-ask."""
    md = (book or {}).get("marketData") or {}
    if side == "YES":
        L = [(num(x.get("px")), num(x.get("qty"))) for x in md.get("bids") or []]
        L = [(p, q) for p, q in L if p is not None and q and 0 < p < 1]
        L.sort(key=lambda x: -x[0])
    else:
        L = [(num(x.get("px")), num(x.get("qty"))) for x in (md.get("offers") or md.get("asks") or [])]
        L = [(round(1 - p, 4), q) for p, q in L if p is not None and q and 0 < p < 1]
        L.sort(key=lambda x: -x[0])
    return L


def quote_share(book, side, k, q, df, target, max_spread):
    mine = side_levels(book, side)
    other = side_levels(book, "NO" if side == "YES" else "YES")
    sh, qual, adj, ahead = walk(mine, k, q, df, target)
    if max_spread is not None:
        _, q2, adj2, _ = walk(other, 0, 0.0, df, target)
        if not (qual and q2 and adj is not None and adj2 is not None):
            return 0.0, ahead
        # both in own-side terms; convert to YES terms for the midpoint test
        a_yes = adj if side == "YES" else 1 - adj
        b_yes = adj2 if side == "NO" else 1 - adj2
        mid = (a_yes + b_yes) / 2
        if abs(a_yes - mid) > max_spread + E or abs(b_yes - mid) > max_spread + E:
            return 0.0, ahead
    return sh, ahead


# ------------------------------------------------------------------ inputs
OUT = sys.argv[1]
status_fn, books_fns, bbo_fns, rows_fn, mj_fn, cat_fn = sys.argv[2:8]
trade_fns = sys.argv[8:]
os.makedirs(OUT, exist_ok=True)

ST = collections.defaultdict(list)
for ln in op(status_fn):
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
for fn in trade_fns:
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
for (s, tt, px, q, d), r in TRK.items():
    b, a = num(r.get("bid_at_trade")), num(r.get("ask_at_trade"))
    T[s].append((ts(tt), float(px), float(q), d, b if b is not None else float("nan"),
                 a if a is not None else float("nan")))
for s in T:
    T[s].sort()
SET = {}
for fn in bbo_fns.split(","):
    for s, v in json.load(open(fn))["markets"].items():
        if v.get("state") == "MARKET_STATE_EXPIRED" and v.get("settlementPx") is not None:
            SET[s] = float(v["settlementPx"])
PROG = {}          # slug -> {"live": (...), "day_of": (...), "start": ts}
BOOKS = []         # (t, slug, book)
for fn in books_fns.split(","):
    for ln in op(fn):
        d = json.loads(ln)
        if d["kind"] == "incentives":
            for p in (d["data"] or {}).get("programs") or []:
                e = {"start": None}
                try:
                    e["start"] = ts(p.get("eventStartTime") or "")
                except ValueError:
                    pass
                for tp in p.get("timePeriods") or []:
                    if tp.get("programType") != "liquidityProgram" or tp.get("status", "active") != "active":
                        continue
                    ms = num(tp.get("maxSpread"))
                    e[tp["period"]] = (float(tp["rewardPool"]), float(tp["targetSize"]),
                                       float(tp["discountFactor"]), ms if ms and ms > 0 else None,
                                       tp["programId"])
                PROG[p["marketSlug"]] = e
        elif d["kind"] == "book" and isinstance(d.get("book"), dict) and "marketData" in d["book"]:
            st = ((d.get("bbo") or {}).get("marketData") or {}).get("state")
            if st in (None, "MARKET_STATE_OPEN"):
                BOOKS.append((d["t"], d["slug"], d["book"]))

# ------------------------------------------------------------------ 1. reward share vs size (books)
# per snapshot x side x (q, k): model $/h for the whole order, by the phase's programme
RW = collections.defaultdict(list)       # (slug, q, k) -> [model $/h per snapshot-side]
RW1 = collections.defaultdict(list)      # same, with share = 1 whenever our quote scores (whole side pool)
SPC = collections.defaultdict(list)      # (family, phase, q, k) -> [share/q * DF..] for calibration
AHEAD = collections.defaultdict(list)    # (family, k) -> displayed size at our level (k ticks behind)
SNAPS = collections.Counter()
for t, slug, book in BOOKS:
    pe = PROG.get(slug)
    if not pe:
        continue
    phase = "live" if (pe.get("start") and t >= pe["start"]) else "day_of"
    prm = pe.get(phase)
    SNAPS[(slug, phase)] += 1
    if prm is None:                          # no programme for this phase: the quote earns nothing
        for k in KS:
            for q in SIZES:
                RW[(slug, q, k)].extend([0.0, 0.0])
                RW1[(slug, q, k)].extend([0.0, 0.0])
        continue
    pool, target, df, ms, pid = prm
    per = period_s(phase, slug)
    for side in ("YES", "NO"):
        for k in KS:
            for q in SIZES:
                sh, ahead = quote_share(book, side, k, q, df, target, ms)
                RW[(slug, q, k)].append(0.5 * pool / per * 3600 * sh)
                RW1[(slug, q, k)].append(0.5 * pool / per * 3600 * (1.0 if sh > 0 else 0.0))
                SPC[(fam(slug), phase, q, k)].append(sh / q if q else 0.0)
                if q == 1:
                    AHEAD[(fam(slug), k)].append(ahead)
MARKET_PHASE = {}
for (slug, phase), n in SNAPS.items():
    MARKET_PHASE.setdefault(slug, collections.Counter())[phase] += n
MED_AHEAD = {key: sorted(v)[len(v) // 2] for key, v in AHEAD.items()}

# ------------------------------------------------------------------ 2. calibration
cat = json.load(open(cat_fn))
PP = cat["programme_params"]


def spc_mean(fm, phase, q, k):
    """mean share-per-contract over today's books for that family/phase, at the nearest size."""
    qq = min(SIZES, key=lambda x: abs(math.log(max(q, 0.1)) - math.log(x)))
    v = SPC.get((fm, phase, qq, min(k, 2)))
    if not v:
        v = SPC.get((fm, "live" if phase == "day_of" else "day_of", qq, min(k, 2)))
    return (sum(v) / len(v)) if v else None


def model_usd(slug, phase, pool, c_hours, q, k):
    fm = fam(slug)
    s = spc_mean(fm, phase, q, k)
    if s is None or pool is None:
        return None
    # share-per-contract (sh/q) x contracts resting = sh for one contract-hour
    return 0.5 * pool / period_s(phase, slug) * 3600 * s * c_hours


CAL_FAMS = {"tennis ATP/WTA", "tennis ITF", "tennis UTR", "tennis doubles", "TT moneyline"}
calA = []        # rows_116 (conditional on a venue row)
for r in csv.DictReader(open(rows_fn)):
    slug = r["marketSlug"]
    if fam(slug) not in CAL_FAMS or r["period"] not in ("live", "day_of"):
        continue
    try:
        pool = float(r["pool_usd"])
    except ValueError:
        continue
    ch = float(r["rest_contract_min_approx"] or 0) / 60
    if ch <= 0:
        continue
    q = float(r["mean_qty"] or 1)
    k = int(round(float(r["median_ticks_behind_best"]))) if r["median_ticks_behind_best"] else 0
    m = model_usd(slug, r["period"], pool, ch, q, k)
    if m is None:
        continue
    calA.append(dict(slug=slug, fam=fam(slug), actual=float(r["reward_usd"]), model=m, ch=ch))
FAM_PROG = {"tennis ATP/WTA": ("atp_wta_moneyline_live", "atp_wta_moneyline_day_of"),
            "tennis ITF": ("itf_ml_live", "itf_moneyline_dayof"),
            "tennis UTR": ("utr_moneyline_live", "utr_moneyline_day_of"),
            "tennis doubles": ("doubles_moneyline_live", "doubles_moneyline_day_of"),
            "TT moneyline": ("table_tennis_moneyline_live", "table_tennis_moneyline_day_of")}
calB = []        # 22-30 Nov, zeros included
for r in csv.DictReader(open(mj_fn)):
    slug = r["slug"]
    fm = fam(slug)
    if fm not in CAL_FAMS or r["bot_orders"] in ("", "0"):
        continue
    if r["eligibility_basis"] in ("NONE", "NOT_LISTED_28NOV"):
        continue
    cl, cp = float(r["rest_ch_live"] or 0), float(r["rest_ch_pregame"] or 0)
    if cl + cp <= 0:
        continue
    q = float(r["mean_qty"] or 1)
    k = int(round(float(r["median_ticks_behind"]))) if r["median_ticks_behind"] else 0
    pl, pd = FAM_PROG[fm]
    pool_l = float(r["live_pool"]) if r["live_pool"] else (PP.get(pl, {}).get("live") or [None])[0]
    pool_d = (PP.get(pd, {}).get("day_of") or [None])[0]
    m = 0.0
    ok = False
    for ph, c, pool in (("live", cl, pool_l), ("day_of", cp, pool_d)):
        if c > 0:
            x = model_usd(slug, ph, pool, c, q, k)
            if x is not None:
                m += x
                ok = True
    if not ok:
        continue
    act = float(r["paid_usd"] or 0) + float(r["skipped_usd"] or 0) + float(r["pending_usd"] or 0)
    calB.append(dict(slug=slug, fam=fm, actual=act, model=m, ch=cl + cp))


def kappa(rows, nb=B):
    if not rows or sum(r["model"] for r in rows) <= 0:
        return None
    est = sum(r["actual"] for r in rows) / sum(r["model"] for r in rows)
    bs = []
    for _ in range(nb):
        smp = [rows[rng.randrange(len(rows))] for _ in rows]
        m = sum(r["model"] for r in smp)
        bs.append(sum(r["actual"] for r in smp) / m if m > 0 else 0.0)
    bs.sort()
    return est, bs[int(0.05 * nb)], bs[int(0.95 * nb)], bs


def ratio_iqr(rows):
    v = sorted(r["actual"] / r["model"] for r in rows if r["model"] > 0)
    if not v:
        return None
    return v[len(v) // 4], v[len(v) // 2], v[3 * len(v) // 4], sum(x == 0 for x in v) / len(v)


KAP = {}
for name, rows in (("A", calA), ("B", calB)):
    KAP[(name, "pooled")] = kappa(rows)
    for fm in CAL_FAMS:
        rr = [r for r in rows if r["fam"] == fm]
        if len(rr) >= 5:
            KAP[(name, fm)] = kappa(rr)


TT_FAMS = {"TT moneyline", "TT props: totals", "TT props: set winners"}
# Table-tennis competition changed between the calibration window and today (2 Dec public books:
# TT moneyline touch ~0.25 shares, competing score 1.8-66; today's books: median touch hundreds to
# thousands). Fitting Nov payments against TODAY's TT books loads that change into kappa, so the
# central TT kappa is the pooled 22-30 Nov kappa EXCLUDING TT; the TT-specific fit is kept only as
# the optimistic bound.
KAP[("B", "pooled ex-TT")] = kappa([r for r in calB if r["fam"] not in TT_FAMS])
KAP[("A", "pooled ex-TT")] = kappa([r for r in calA if r["fam"] not in TT_FAMS])


def kap_for(fm, which="B"):
    if fm in TT_FAMS:
        return KAP.get((which, "pooled ex-TT"))
    return KAP.get((which, fm)) or KAP.get((which, "pooled"))


def kap_opt(fm):
    """optimistic kappa: the family's own rows_116 upper CI (TT props: TT moneyline's), else the
    largest upper CI among the tennis families."""
    k = KAP.get(("A", "TT moneyline" if fm in TT_FAMS else fm))
    if k:
        return k[2]
    return max(v[2] for (w, f), v in KAP.items() if v and w == "A" and f in CAL_FAMS and f not in TT_FAMS)


# ------------------------------------------------------------------ 3. tape: fills/loss vs size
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


T_END = min(max(x[0] for L in ST.values() for x in L), max(x[0] for v in T.values() for x in v))


TTIMES = {}


def sim(s, L, t0, side, px_book, Q0, q, k):
    """One placement: our maker buy of q at YES-book price px_book (YES bid, or YES offer for NO).
    Returns (rest_s, [(t, filled)])."""
    TT = T.get(s, [])
    if s not in TTIMES:
        TTIMES[s] = ([x[0] for x in TT], [x[0] for x in L])
    tts, SS = TTIMES[s]
    ks = bisect.bisect_right(tts, t0)
    ss = bisect.bisect_right(SS, t0)
    Q, r = Q0, float(q)
    fills = []
    i, j = ks, ss
    tend = t0 + HORIZON
    while True:
        tn_t = TT[i][0] if i < len(TT) else 1e18
        tn_s = L[j][0] if j < len(L) else 1e18
        if min(tn_t, tn_s) > tend:
            return HORIZON, fills
        if tn_t <= tn_s:
            tt_, px, qq, d, _, _ = TT[i]
            i += 1
            hit = (side == "YES" and d == "sell" and px <= px_book + E) or \
                  (side == "NO" and d == "buy" and px >= px_book - E)
            if not hit:
                continue
            avail = qq
            if Q > 0:
                u = min(Q, avail)
                Q -= u
                avail -= u
            f = min(r, avail)
            if f > 0:
                fills.append((tt_, f))
                r -= f
                if r <= E:
                    return tt_ - t0, fills
        else:
            _, b2, a2, _, _ = L[j]
            j += 1
            lvl = b2 if side == "YES" else a2
            away = (lvl - px_book) if side == "YES" else (px_book - lvl)
            if away >= (k + 2) * TICK - E:
                return L[j - 1][0] - t0, fills
            if away < -E:
                Q = 0.0


rows = []        # one row per placement x side x (q, k, queue)
for s, L in ST.items():
    fm = fam(s)
    last = {"YES": -1e18, "NO": -1e18}
    for (t0, b, a, bq, aq) in L:
        if t0 > T_END - HORIZON - 60:
            break
        if t0 - last["YES"] < 30:
            continue
        last["YES"] = last["NO"] = t0
        p_mid = (b + a) / 2
        for side in ("YES", "NO"):
            touch = b if side == "YES" else a
            dq = bq if side == "YES" else aq
            for k in KS:
                px_book = round(touch - k * TICK, 4) if side == "YES" else round(touch + k * TICK, 4)
                if not (0 < px_book < 1):
                    continue
                our_px = px_book if side == "YES" else 1 - px_book
                back_q = dq if k == 0 else MED_AHEAD.get((fm, k), 0.0)
                for qc, Q0 in (("BACK", back_q), ("FRONT", 0.0)):
                    for q in SIZES:
                        rest, fl = sim(s, L, t0, side, px_book, Q0, q, k)
                        filled = sum(f for _, f in fl)
                        loss = 0.0
                        ok = True
                        for tf, f in fl:
                            m60 = mid_at(s, tf + 60)
                            if m60 is None:
                                ok = False
                                break
                            val = (m60 if side == "YES" else 1 - m60) - our_px
                            loss += -val * f
                        if not ok:
                            continue
                        st = SET.get(s)
                        sv = None if st is None else sum(((st if side == "YES" else 1 - st) - our_px) * f
                                                         for _, f in fl)
                        rows.append((s, fm, t0, side, k, qc, q, rest, filled, loss, sv, our_px, p_mid))

# ------------------------------------------------------------------ 4. combine
FAMS = sorted({r[1] for r in rows})


def reward_rate(slugs, q, k):
    """mean model $/h per side for the order (book snapshots), over the given slugs; None if no books."""
    v = [x for s in slugs for x in RW.get((s, q, k), [])]
    return (sum(v) / len(v)) if v else None


def fam_reward(fm, q, k):
    sl = [s for s in MARKET_PHASE if fam(s) == fm]
    return reward_rate(sl, q, k), len(sl)


def fam_cap(fm, q, k):
    """whole-side-pool bound: our share = 1 whenever our quote scores at all."""
    v = [x for s in MARKET_PHASE if fam(s) == fm for x in RW1.get((s, q, k), [])]
    return (sum(v) / len(v)) if v else None


def agg(R):
    """cluster sums [loss, filled, rest_h, settled_value, settled_rest_h, px*rest_h].
    Clusters are markets; a family with < 8 markets is clustered by (market, 10-min block)
    instead, so the CI is not a 1-2 point bootstrap (it is then narrower than a market CI)."""
    nm = len({r[0] for r in R})
    M = collections.defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    for (s, fm, t0, side, k, qc, q, rest, filled, loss, sv, px, pm) in R:
        m = M[s if nm >= 8 else (s, int(t0 // 600))]
        m[0] += loss
        m[1] += filled
        m[2] += rest / 3600
        if sv is not None:
            m[3] += sv
            m[4] += rest / 3600
        m[5] += px * rest / 3600
    return M


def boot_net(M, rew, kap_bs):
    ms = list(M.values())
    if not ms:
        return None
    H = sum(m[2] for m in ms)
    loss = sum(m[0] for m in ms) / H
    est = (kap_bs[0] * rew if rew is not None else 0.0) - loss
    out = []
    for i in range(B):
        smp = [ms[rng.randrange(len(ms))] for _ in ms]
        h = sum(m[2] for m in smp)
        kb = kap_bs[3][i % len(kap_bs[3])] if kap_bs else 0.0
        out.append((kb * rew if rew is not None else 0.0) - sum(m[0] for m in smp) / h)
    out.sort()
    lb = []
    for _ in range(B):
        smp = [ms[rng.randrange(len(ms))] for _ in ms]
        lb.append(sum(m[0] for m in smp) / sum(m[2] for m in smp))
    lb.sort()
    return est, out[int(0.05 * B)], out[int(0.95 * B)], loss, lb[int(0.05 * B)], lb[int(0.95 * B)], H


P = []
J = {"params": dict(sizes=SIZES, ks=KS, horizon_s=HORIZON, tick=TICK, period_live=PERIOD_S_LIVE,
                    period_live_default=PERIOD_S_LIVE_DEFAULT, period_dayof=PERIOD_S_DAYOF,
                    tape_end=T_END, book_snapshots=len(BOOKS), book_markets=len(MARKET_PHASE)),
     "kappa": {}, "family": {}, "market": {}, "two_sided": {}}
for key, v in KAP.items():
    if v:
        J["kappa"]["%s|%s" % key] = v[:3]
J["calibration_rows"] = dict(A=calA, B=calB)
P.append("## Calibration (venue-computed $ vs model $ for OUR resting orders)")
P.append("")
P.append("| basis | family | markets/rows | venue $ | model $ | kappa (venue/model) [90% CI] | per-market actual/model p25 / p50 / p75 | share of markets with venue $0 |")
P.append("|---|---|---|---|---|---|---|---|")
for name, rows_c, lab in (("A", calA, "rows_116, 14 Nov-1 Dec (row exists: optimistic)"),
                          ("B", calB, "22-30 Nov, zeros included (central)")):
    for fm in ["pooled", "pooled ex-TT"] + sorted(CAL_FAMS):
        rr = rows_c if fm == "pooled" else ([r for r in rows_c if r["fam"] not in TT_FAMS] if fm == "pooled ex-TT"
                                            else [r for r in rows_c if r["fam"] == fm])
        if not rr:
            continue
        k = kappa(rr)
        iq = ratio_iqr(rr)
        P.append(f"| {lab} | {fm} | {len(rr)} | {sum(r['actual'] for r in rr):.2f} | {sum(r['model'] for r in rr):.2f} | "
                 f"{'n/a' if not k else f'{k[0]:.3f} [{k[1]:.3f}, {k[2]:.3f}]'} | "
                 f"{'n/a' if not iq else f'{iq[0]:.2f} / {iq[1]:.2f} / {iq[2]:.2f}'} | {'n/a' if not iq else f'{iq[3]:.2f}'} |")
P.append("")

# family table: per (family, q, k, queue)
P.append("## Family x size: reward vs inventory loss per resting hour of ONE side's quote (MODELED; not P&L)")
P.append("")
P.append("kappa = central 22-30 Nov fit (B) for the tennis family if >= 5 markets, else pooled B; TT families use pooled B ex-TT (see calibration note). 'opt' = optimistic bound: reward = min(the family's rows_116 kappa upper CI (TT: TT moneyline's) x model, the whole side's pool whenever our quote scores), loss at its lower CI.")
P.append("")
P.append("| family | k ticks behind | queue | q | model $/h (uncal.) | kappa | reward $/h (cal.) | fills sh/h | loss $/h [90% CI] | net $/h [90% CI] | opt net $/h | settled-value loss $/h (settled mkts) | h to $1 | capital $ | net per $ capital per h | settle SD $/h | min to $1 cap | tape mkts |")
P.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
best_by_fam = {}
kopt = KAP.get(("A", "pooled"))
for fm in FAMS:
    eligible = not fm.startswith("BTC15m") and not fm.startswith("other")
    for k in KS:
        for qc in ("BACK", "FRONT"):
            for q in SIZES:
                R = [r for r in rows if r[1] == fm and r[4] == k and r[5] == qc and r[6] == q]
                if not R:
                    continue
                M = agg(R)
                rew, nb = fam_reward(fm, q, k) if eligible else (None, 0)
                kb = kap_for(fm) if (eligible and fm in CAL_FAMS) else (KAP.get(("B", "pooled")) if eligible else None)
                bn = boot_net(M, rew, kb)
                if bn is None:
                    continue
                est, lo, hi, loss, llo, lhi, H = bn
                fills_h = sum(m[1] for m in M.values()) / H
                pbar = sum(m[5] for m in M.values()) / H
                rcal = (kb[0] * rew) if (rew is not None and kb) else 0.0
                ko = kap_opt(fm) if eligible else 0.0
                capr = fam_cap(fm, q, k) if eligible else None
                opt_rew = 0.0 if rew is None else min(ko * rew, capr if capr is not None else float("inf"))
                opt = opt_rew - llo
                sh_ = sum(m[4] for m in M.values())
                nset = len({r[0] for r in R if r[10] is not None})
                sloss = (-sum(m[3] for m in M.values()) / sh_) if sh_ > 0 else None
                cap = q * pbar + fills_h * pbar
                sd = fills_h * math.sqrt(max(pbar * (1 - pbar), 0))
                capmin = (60 * (1 / pbar) / fills_h) if fills_h > 0 and pbar > 0 else float("inf")
                h1 = (1 / rcal) if rcal > 0 else float("inf")
                P.append(f"| {fm} | {k} | {qc} | {q} | {'n/a' if rew is None else f'{rew:.4f}'} | "
                         f"{'n/a' if not kb else f'{kb[0]:.3f}'} | {rcal:.5f} | {fills_h:.2f} | {loss:.3f} [{llo:.3f}, {lhi:.3f}] | "
                         f"{est:+.3f} [{lo:+.3f}, {hi:+.3f}] | {opt:+.3f} | {'n/a' if sloss is None else f'{sloss:.3f} ({nset})'} | {h1:.0f} | {cap:.2f} | {est / cap:+.4f} | {sd:.2f} | {capmin:.1f} | {len({r[0] for r in R})} |")
                J["family"]["%s|%d|%s|%d" % (fm, k, qc, q)] = dict(
                    model_rew=rew, kappa=None if not kb else kb[0], rew_cal=rcal, fills_h=fills_h, loss=loss,
                    loss_ci=[llo, lhi], net=est, net_ci=[lo, hi], opt_net=opt, hours_to_1usd=h1, capital=cap,
                    net_per_capital_h=est / cap, settle_sd_h=sd, minutes_to_cap=capmin, markets=len(M),
                    book_markets=nb, resting_h=H, settled_loss=sloss, settled_markets=nset, kappa_opt=ko,
                    whole_pool_cap=capr, opt_reward=opt_rew)
                if eligible:
                    cur = best_by_fam.get(fm)
                    if cur is None or est > cur[0]:
                        best_by_fam[fm] = (est, lo, hi, q, k, qc, opt)
P.append("")
P.append("## Best (q, k, queue) per family by central net $/h")
P.append("")
P.append("break-even kappa = loss / uncalibrated model reward: the calibration factor the venue would have to pay at "
         "for the quote to break even on +60 s markouts. Compare with the central and optimistic kappa.")
P.append("")
P.append("| family | best q | k | queue | net $/h [90% CI] | optimistic net $/h | any size with CI lower bound > 0? | lowest break-even kappa (q, k, queue) | central kappa [90% CI] | optimistic kappa |")
P.append("|---|---|---|---|---|---|---|---|---|---|")
for fm, (est, lo, hi, q, k, qc, opt) in sorted(best_by_fam.items(), key=lambda x: -x[1][0]):
    E_ = {kk: v for kk, v in J["family"].items() if kk.startswith(fm + "|")}
    anypos = any(v["net_ci"][0] > 0 for v in E_.values())
    anyopt = any(v["opt_net"] > 0 for v in E_.values())
    bes = [(v["loss"] / v["model_rew"], kk) for kk, v in E_.items() if v["model_rew"] and v["loss"] > 0]
    be = min(bes) if bes else None
    kc = kap_for(fm) if fm in CAL_FAMS or fm in TT_FAMS else None
    J.setdefault("break_even_kappa", {})[fm] = None if be is None else dict(kappa=be[0], at=be[1])
    P.append(f"| {fm} | {q} | {k} | {qc} | {est:+.3f} [{lo:+.3f}, {hi:+.3f}] | {opt:+.3f} | "
             f"{'YES' if anypos else 'NO'} (optimistic bound positive somewhere: {'YES' if anyopt else 'NO'}) | "
             f"{'n/a' if be is None else f'{be[0]:.2f} (' + ', '.join(be[1].split('|')[1:][::-1][:1] + be[1].split('|')[1:3]) + ')'} | "
             f"{'n/a' if not kc else f'{kc[0]:.3f} [{kc[1]:.3f}, {kc[2]:.3f}]'} | {kap_opt(fm):.3f} |")
P.append("")

# fill probability and per-share adverse selection vs size (k=0)
P.append("## Fill probability and adverse selection per share vs size (k = 0; tape; markouts are not P&L)")
P.append("")
P.append("| family | queue | q | placements | P(any fill <=300 s) | P(full fill) | mean filled fraction | loss per filled share c [90% CI] |")
P.append("|---|---|---|---|---|---|---|---|")
J["fill_vs_size"] = {}
for fm in FAMS:
    for qc in ("BACK", "FRONT"):
        for q in SIZES:
            R = [r for r in rows if r[1] == fm and r[4] == 0 and r[5] == qc and r[6] == q]
            if not R:
                continue
            pa = sum(r[8] > 0 for r in R) / len(R)
            pf = sum(r[8] >= q - 1e-6 for r in R) / len(R)
            ff = sum(r[8] / q for r in R) / len(R)
            M = agg(R)
            ms = list(M.values())
            tot = sum(m[1] for m in ms)
            lps = 100 * sum(m[0] for m in ms) / tot if tot > 0 else float("nan")
            bs = []
            for _ in range(B):
                smp = [ms[rng.randrange(len(ms))] for _ in ms]
                t_ = sum(m[1] for m in smp)
                if t_ > 0:
                    bs.append(100 * sum(m[0] for m in smp) / t_)
            bs.sort()
            ci = f"[{bs[int(0.05 * len(bs))]:+.2f}, {bs[int(0.95 * len(bs)) - 1]:+.2f}]" if bs else ""
            P.append(f"| {fm} | {qc} | {q} | {len(R)} | {pa:.3f} | {pf:.3f} | {ff:.3f} | {lps:+.2f} {ci} |")
            J["fill_vs_size"]["%s|%s|%d" % (fm, qc, q)] = dict(n=len(R), p_any=pa, p_full=pf, fill_frac=ff,
                                                                 loss_c_per_share=lps)
P.append("")

# market ranking: markets with their own book snapshots, at each size (k=0 BACK and best)
P.append("## Market ranking (markets with their own public-book reward reading AND tape coverage), one side, k=0")
P.append("")
P.append("reward-driven = the loss and its upper CI are >= 0 and the calibrated reward exceeds the upper CI. A positive net with a NEGATIVE loss is a markout "
         "gain on that market's price path (directional luck over < 1 h), not reward income.")
P.append("")
P.append("| market | family | phase | q | queue | reward $/h (cal.) | loss $/h [upper CI] | net $/h [90% CI] | net per $ capital per h | tape placement-hours | reward-driven? |")
P.append("|---|---|---|---|---|---|---|---|---|---|---|")
MR = []
for s in MARKET_PHASE:
    fm = fam(s)
    kb = kap_for(fm) if fm in CAL_FAMS else KAP.get(("B", "pooled"))
    for qc in ("BACK", "FRONT"):
        for q in SIZES:
            R = [r for r in rows if r[0] == s and r[4] == 0 and r[5] == qc and r[6] == q]
            if not R:
                continue
            # block bootstrap by 5-minute placement blocks within the market
            Mb = collections.defaultdict(lambda: [0.0, 0.0, 0.0, 0.0, 0, 0.0])
            for r in R:
                m = Mb[int(r[2] // 300)]
                m[0] += r[9]; m[1] += r[8]; m[2] += r[7] / 3600; m[5] += r[11] * r[7] / 3600
            rew = reward_rate([s], q, 0)
            bn = boot_net(Mb, rew, kb)
            if bn is None:
                continue
            est, lo, hi, loss, llo, lhi, H = bn
            fills_h = sum(m[1] for m in Mb.values()) / H
            pbar = sum(m[5] for m in Mb.values()) / H
            cap = q * pbar + fills_h * pbar
            ph = MARKET_PHASE[s].most_common(1)[0][0]
            MR.append((est, s, fm, ph, q, qc, kb[0] * rew if (rew is not None and kb) else 0.0, loss, lo, hi,
                       est / cap, H, lhi))
MR.sort(key=lambda x: -x[0])
for (est, s, fm, ph, q, qc, rc, loss, lo, hi, npc, H, lhi) in MR[:40]:
    P.append(f"| {s} | {fm} | {ph} | {q} | {qc} | {rc:.4f} | {loss:.3f} [{lhi:.3f}] | {est:+.3f} [{lo:+.3f}, {hi:+.3f}] | {npc:+.4f} | {H:.2f} | "
             f"{'YES' if (loss >= 0 and lhi >= 0 and rc > lhi) else ('no: markout gain' if loss < 0 or lhi < 0 else 'no')} |")
J["market"] = [dict(slug=x[1], fam=x[2], phase=x[3], q=x[4], queue=x[5], rew_cal=x[6], loss=x[7], loss_hi=x[12], net=x[0],
                    net_ci=[x[8], x[9]], net_per_capital_h=x[10], tape_h=x[11], reward_driven=(x[7] >= 0 and x[12] >= 0 and x[6] > x[12]),
                    hours_to_1usd=(1 / x[6]) if x[6] > 0 else None)
               for x in MR]
P.append("")
P.append(f"Markets ranked: {len({x[1] for x in MR})}; with net CI lower bound > 0 at some size: "
         f"{len({x[1] for x in MR if x[8] > 0})}; of those, reward-driven at some size: "
         f"{sorted({x[1] for x in MR if x[8] > 0 and x[7] >= 0 and x[12] >= 0 and x[6] > x[12]})}.")
P.append("")

# two-sided: pair the YES and NO placement at the same t0 / (k, queue, q)
P.append("## Two-sided quoting (YES bid + NO bid, same q, k, queue)")
P.append("")
P.append("Expected net is the sum of the two one-sided nets (markouts are additive). What changes: "
         "matched shares redeem at $1 (locking the spread they were bought at), and only the residual "
         "carries settlement variance and counts against the $1 one-sided imbalance cap.")
P.append("")
P.append("matched share is shown two ways: within one 300 s placement pair, and over each market's whole tape life "
         "(cumulative YES vs NO fills, i.e. inventory carried to settlement).")
P.append("")
P.append("| family | q | queue | fills sh/h (both sides) | matched share (300 s) | matched share (market life) | pair value c/pair (1 - YES px - NO px) | residual sh/h (market life) | settle SD $/h one-sided -> two-sided | net $/h two-sided (= 2 sides) [90% CI] |")
P.append("|---|---|---|---|---|---|---|---|---|---|")
for fm in FAMS:
    if fm.startswith("BTC15m") or fm.startswith("other"):
        continue
    for qc in ("BACK",):
        for q in SIZES:
            Ry = {(r[0], r[2]): r for r in rows if r[1] == fm and r[4] == 0 and r[5] == qc and r[6] == q and r[3] == "YES"}
            Rn = {(r[0], r[2]): r for r in rows if r[1] == fm and r[4] == 0 and r[5] == qc and r[6] == q and r[3] == "NO"}
            keys = [x for x in Ry if x in Rn]
            if not keys:
                continue
            H = sum(max(Ry[x][7], Rn[x][7]) for x in keys) / 3600
            fy = sum(Ry[x][8] for x in keys)
            fn_ = sum(Rn[x][8] for x in keys)
            matched = sum(min(Ry[x][8], Rn[x][8]) for x in keys)
            resid = sum(abs(Ry[x][8] - Rn[x][8]) for x in keys)
            pv = [1 - Ry[x][11] - Rn[x][11] for x in keys if min(Ry[x][8], Rn[x][8]) > 0]
            cy, cn = collections.Counter(), collections.Counter()
            for x in keys:
                cy[x[0]] += Ry[x][8]
                cn[x[0]] += Rn[x][8]
            mlife = sum(min(cy[m], cn[m]) for m in cy)
            rlife = sum(abs(cy[m] - cn[m]) for m in cy)
            pbar = sum(Ry[x][12] for x in keys) / len(keys)
            sd1 = (fy + fn_) / H * math.sqrt(pbar * (1 - pbar))
            sd2 = rlife / H * math.sqrt(pbar * (1 - pbar))
            v = J["family"].get("%s|0|%s|%d" % (fm, qc, q))
            netc = "n/a" if not v else f"{2 * v['net']:+.3f} [{2 * v['net_ci'][0]:+.3f}, {2 * v['net_ci'][1]:+.3f}]"
            P.append(f"| {fm} | {q} | {qc} | {(fy + fn_) / H:.2f} | {2 * matched / max(fy + fn_, E):.2f} | "
                     f"{2 * mlife / max(fy + fn_, E):.2f} | "
                     f"{100 * (sum(pv) / len(pv)) if pv else float('nan'):+.2f} | {rlife / H:.2f} | {sd1:.2f} -> {sd2:.2f} | {netc} |")
            J["two_sided"]["%s|%s|%d" % (fm, qc, q)] = dict(fills_h=(fy + fn_) / H, matched_frac=2 * matched / max(fy + fn_, E),
                                                            pair_value=(sum(pv) / len(pv)) if pv else None,
                                                            matched_frac_life=2 * mlife / max(fy + fn_, E),
                                                            resid_h=rlife / H, sd_one=sd1, sd_two=sd2)
P.append("")
P.append(f"Book snapshots used: {len(BOOKS)} over {len(MARKET_PHASE)} markets; tape placements: {len(rows)} rows; "
         f"tape markets: {len({r[0] for r in rows})}; tape end {dt.datetime.fromtimestamp(T_END, dt.timezone.utc):%H:%M}Z.")
P.append("")
P.append("Median displayed size at our level k ticks behind best (public books, used as BACK queue for k >= 1): " +
         "; ".join(f"{a} k={b}: {v:.0f}" for (a, b), v in sorted(MED_AHEAD.items())))
open(os.path.join(OUT, "reward_at_size_tables.md"), "w").write("\n".join(P) + "\n")
json.dump(J, open(os.path.join(OUT, "reward_at_size.json"), "w"), indent=1, default=str)
print("\n".join(P))
