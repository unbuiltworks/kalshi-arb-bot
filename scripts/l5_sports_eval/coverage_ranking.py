#!/usr/bin/env python3
"""Sports coverage ranking (5 Dec 2026): do soccer, basketball and esports deserve more observation
coverage than tennis and table tennis? MODELLING ONLY.

    python3 -I coverage_ranking.py OUT_DIR SLATE_JSON COV_FETCH_JSONL REWARD_AT_SIZE_JSON \
        ROWS116_CSV LIVE_ATTRIBUTION_JSON TAPE_STATUS_JSONL[.gz] TAPE_TRADES_JSON[.gz]

Labels:
- Rewards are MODELED; they are not P&L until the venue credits them.
- Markouts are not P&L.
- "Settled c/ct" is the settled value of OUR Nov live fills: realized trading P&L per contract,
  excluding rewards.
- RN1's results are context only and are never an input here.

Per sport:
- Eligible markets/day: the public slate (/v2/leagues/*/events) x /v1/incentives eligibility.
- Liquidity: public books + bbo sampled in two rounds. Touch depth, spread, the competing
  walk-to-target score, and trade flow/h from the sharesTraded delta.
- Reward at size: the venue scoring rule (reward_at_size.walk) x central kappa (22-30 Nov pooled
  ex-TT) and optimistic kappa (rows_116 upper CI).
- Fill rate: for tennis/TT, the recorder-tape simulation (reward_at_size.json). For the other
  sports there is no tape, so the proxy = taker flow on one side x q / (touch + q), scaled by the
  sim/proxy ratio measured on tennis/TT. This is labelled a PROXY.
- Adverse selection per share: tennis/TT from the tape markouts (+60 s). Soccer/basketball/esports
  from the settled value of our Nov live fills (realized, small n), with a 90% CI bootstrapped
  over markets.
"""
import bisect, collections, csv, gzip, json, math, os, random, sys
from datetime import datetime, timezone

E = 1e-9
TICK = 0.01
SIZES = [1, 5, 10, 25]
rng = random.Random(5)
OUT, slate_fn, cov_fn, ras_fn, rows_fn, la_fn, st_fn, tr_fn = sys.argv[1:9]
os.makedirs(OUT, exist_ok=True)
SPORT = {1: "basketball", 10: "esports", 2: "soccer", 8: "tennis", 16: "table tennis"}
# typical in-play duration (h); an ASSUMPTION used only to turn per-hour into per-day
LIVE_H = {"basketball": 2.25, "esports": 2.0, "soccer": 2.0, "tennis": 1.75, "table tennis": 0.6}
# same period convention as reward_at_size.py (kappa was fitted under it)
PERIOD_S_LIVE = {"atp": 7200, "wta": 7200, "itfwo": 5400, "itfme": 5400}
DAYOF_S = 6 * 3600


def period_s(live, slug):
    return PERIOD_S_LIVE.get(slug.split("-")[1], 9000) if live else DAYOF_S


def op(fn):
    return gzip.open(fn, "rt") if fn.endswith(".gz") else open(fn)


def num(v):
    if isinstance(v, dict):
        v = v.get("value")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def walk(levels, k, q, df, target):
    if not levels:
        return (1.0 if q >= target else 0.0), q >= target, None
    best = levels[0][0]
    our_px = round(best - k * TICK, 4)
    merged, placed = [], False
    for px, qty in levels:
        if not placed and px < our_px - E:
            merged.append((our_px, 0.0, True)); placed = True
        if not placed and abs(px - our_px) < E:
            merged.append((px, qty, True)); placed = True; continue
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
    return (ours / (ours + others) if (qual and ours > 0) else 0.0), qual, adj


def sides(book):
    md = (book or {}).get("marketData") or {}
    b = sorted([(num(x.get("px")), num(x.get("qty"))) for x in md.get("bids") or []], key=lambda x: -x[0])
    a = sorted([(num(x.get("px")), num(x.get("qty"))) for x in md.get("offers") or []], key=lambda x: x[0])
    b = [(p, q) for p, q in b if p and q and 0 < p < 1]
    a = [(p, q) for p, q in a if p and q and 0 < p < 1]
    return b, [(round(1 - p, 4), q) for p, q in a]       # NO side in NO terms


def share(book, side, k, q, df, target, ms):
    yb, nb = sides(book)
    mine, other = (yb, nb) if side == "YES" else (nb, yb)
    sh, qual, adj = walk(mine, k, q, df, target)
    if ms is not None:
        _, q2, adj2 = walk(other, 0, 0.0, df, target)
        if not (qual and q2 and adj is not None and adj2 is not None):
            return 0.0
        ay = adj if side == "YES" else 1 - adj
        by = adj2 if side == "NO" else 1 - adj2
        mid = (ay + by) / 2
        if abs(ay - mid) > ms + E or abs(by - mid) > ms + E:
            return 0.0
    return sh


# ------------------------------------------------------------------ inputs
slate = json.load(open(slate_fn))
fetched = datetime.fromisoformat(slate["fetched_utc"])
PROG, BOOKS, MK = {}, [], []
for ln in (l for fn in cov_fn.split(",") for l in open(fn)):
    d = json.loads(ln)
    if d["kind"] == "incentives":
        for p in (d["data"] or {}).get("programs") or []:
            e = {}
            for tp in p.get("timePeriods") or []:
                if tp.get("programType") != "liquidityProgram" or tp.get("status", "active") != "active":
                    continue
                ms = num(tp.get("maxSpread"))
                e[tp["period"]] = (float(tp["rewardPool"]), float(tp["targetSize"]), float(tp["discountFactor"]),
                                   ms if ms and ms > 0 else None, tp["programId"])
            PROG[p["marketSlug"]] = e
    elif d["kind"] == "slate_markets":
        MK = d["rows"]
    elif d["kind"] == "book":
        BOOKS.append(d)
ras = json.load(open(ras_fn))
KC = ras["kappa"]["B|pooled ex-TT"]           # central
KA = ras["kappa"]["A|pooled ex-TT"]           # rows-only

# our Nov live fills: settled value per contract by sport (realized, ex-rewards)
LG2SP = {lg: SPORT[v["sportId"]] for lg, v in slate["leagues"].items() if SPORT.get(v["sportId"])}
FAM2SP = {"tennis": "tennis", "table-tennis": "table tennis", "esports": "esports", "soccer": "soccer"}
LA = collections.defaultdict(lambda: collections.defaultdict(list))
for r in json.load(open(la_fn))["rows"]:
    sp = FAM2SP.get(r["fam"]) or ("basketball" if r["sport"] in ("nba", "cbb", "acb") else None)
    if sp:
        LA[sp][r["slug"]].append(r)


def settled_cpc(M):
    ms = list(M.values())
    if not ms:
        return None

    def st(x):
        q = sum(r["q"] for m in x for r in m)
        return 100 * sum(r["val"] for m in x for r in m) / q
    bs = sorted(st([ms[rng.randrange(len(ms))] for _ in ms]) for _ in range(2000))
    return st(ms), bs[100], bs[1900], len(ms), sum(r["q"] for m in ms for r in m)


# venue reward rows (what was actually computed/paid for us), by sport
RLG = {"atp": "tennis", "wta": "tennis", "utr": "tennis", "itfme": "tennis", "itfwo": "tennis", "atpdb": "tennis",
       "wtadb": "tennis", "setkameua": "table tennis", "setkamemd": "table tennis", "setkamecz": "table tennis",
       "wtt": "table tennis", "cs2": "esports", "dota2": "esports", "valorant": "esports", "nba": "basketball",
       "cbb": "basketball", "sea": "soccer", "lal": "soccer", "engnl": "soccer"}
PAID = collections.defaultdict(lambda: [0.0, 0.0, 0, 0.0])   # $, contract-h, rows, PAID $
for r in csv.DictReader(open(rows_fn)):
    lg = r["marketSlug"].split("-")[1]
    sp = RLG.get(lg)
    if sp is None:
        continue
    x = PAID[sp]
    x[0] += float(r["reward_usd"]); x[1] += float(r["rest_contract_min_approx"] or 0) / 60; x[2] += 1
    x[3] += float(r["reward_usd"]) if r["status"] == "PAID" else 0.0

# ------------------------------------------------------------------ tape: flow/h and touch for tennis/TT (proxy calibration)
def tfam(slug):
    p = slug.split("-")
    if p[0] == "cpc":
        return None
    if p[0] in ("tsc", "astatc"):
        return None
    if p[1].startswith("setka") or p[1] == "wtt":
        return "table tennis"
    return "tennis"


touch = collections.defaultdict(list)
span = collections.defaultdict(lambda: [1e18, -1e18])
for ln in op(st_fn):
    d = json.loads(ln)
    f = tfam(d["slug"])
    if not f:
        continue
    try:
        touch[f].append((float(d["bq"]) + float(d["aq"])) / 2)
    except (TypeError, ValueError):
        continue
    t = datetime.fromisoformat(d["t"]).timestamp()
    s = span[d["slug"]]
    s[0] = min(s[0], t); s[1] = max(s[1], t)
vol = collections.Counter()
seen = set()
for x in json.load(op(tr_fn))["deploy"]:
    m = x["message"]
    if not m.startswith("PMUS_TRADE_ROWS"):
        continue
    try:
        j = json.loads(m.split(" ", 1)[1])
    except Exception:
        continue
    for s, rr in j["markets"].items():
        for r in rr:
            key = (s, r["trade_time"], r["px"], r["qty"], r["dir"])
            if key in seen:
                continue
            seen.add(key)
            if tfam(s) and s in span:
                tt = datetime.fromisoformat(r["trade_time"][:26].rstrip("Z") + "+00:00").timestamp()
                if span[s][0] <= tt <= span[s][1]:
                    vol[tfam(s)] += float(r["qty"])
hours = collections.Counter()
for s, (a, b) in span.items():
    if b > a:
        hours[tfam(s)] += (b - a) / 3600
TAPE = {}
for f in ("tennis", "table tennis"):
    tq = sorted(touch[f])[len(touch[f]) // 2]
    flow_side = vol[f] / hours[f] / 2
    TAPE[f] = dict(touch_med=tq, flow_side_h=flow_side)
# sim fills/h at q=1, k=0 BACK (tape) per family, contract-weighted by family group
SIMF = {"tennis": [v for k, v in ras["family"].items() if k.split("|")[0].startswith("tennis") and k.endswith("|0|BACK|1")],
        "table tennis": [v for k, v in ras["family"].items() if k.startswith("TT") and k.endswith("|0|BACK|1")]}
RATIO = {}
for f in TAPE:
    sim = sum(v["fills_h"] * v["resting_h"] for v in SIMF[f]) / sum(v["resting_h"] for v in SIMF[f])
    proxy = TAPE[f]["flow_side_h"] * 1 / (TAPE[f]["touch_med"] + 1)
    RATIO[f] = sim / proxy if proxy > 0 else None
PROXY_SCALE = math.exp(sum(math.log(v) for v in RATIO.values() if v) / len([v for v in RATIO.values() if v]))

# ------------------------------------------------------------------ per sport aggregation
now = fetched.timestamp()
J = {"fetched_utc": slate["fetched_utc"], "proxy_scale": PROXY_SCALE, "proxy_ratio_by_family": RATIO, "tape": TAPE,
     "kappa_central": KC[:3], "kappa_rows_only": KA[:3], "live_hours_assumed": LIVE_H, "sport": {}}
slate_by = collections.defaultdict(list)
for sp, lg, live, st, slug in MK:
    slate_by[sp].append((lg, live, datetime.fromisoformat(st).timestamp(), slug))
bk = collections.defaultdict(list)
for d in BOOKS:
    if not (d["book"] or {}).get("_err"):
        bk[(d["sport"], d["slug"])].append(d)
med = lambda v: sorted(v)[len(v) // 2] if v else None


def union_hours(iv):
    tot, cur = 0.0, None
    for a, b in sorted(iv):
        if cur is None or a > cur[1]:
            if cur:
                tot += cur[1] - cur[0]
            cur = [a, b]
        else:
            cur[1] = max(cur[1], b)
    return (tot + (cur[1] - cur[0] if cur else 0.0)) / 3600


def tape_fams(sp):
    return [k for k in ras["family"] if (k.startswith("tennis") if sp == "tennis" else k.startswith("TT"))]


rows_out = []
for sp in ("soccer", "basketball", "esports", "tennis", "table tennis"):
    S = slate_by[sp]
    eligL = [x for x in S if "live" in (PROG.get(x[3]) or {})]
    eligD = [x for x in S if "day_of" in (PROG.get(x[3]) or {})]
    e24 = [x for x in eligL if now <= x[2] <= now + 86400]
    ev24 = {x[3].rsplit("-", 1)[0] if sp == "soccer" else x[3] for x in e24}
    live_now = [x for x in S if x[1]]
    # concurrent eligible live markets: windows [start, start+LIVE_H]
    iv = [(x[2], x[2] + LIVE_H[sp] * 3600) for x in e24]
    cover_h = union_hours(iv)                                   # one-market-at-a-time coverable h/day
    market_h = LIVE_H[sp] * len(e24)                             # all eligible live market-hours/day
    progs = collections.Counter()
    for x in eligL:
        p = PROG[x[3]]["live"]
        progs[(p[4].rsplit("_", 1)[0], p[0], p[1], p[2], p[3])] += 1
    touches, spreads, flows = [], [], []
    rew = {True: collections.defaultdict(list), False: collections.defaultdict(list)}
    cap = {True: collections.defaultdict(list), False: collections.defaultdict(list)}
    qual = {True: [], False: []}
    nb_live, nb_elig = set(), set()
    for (s2, slug), L in bk.items():
        if s2 != sp:
            continue
        L.sort(key=lambda d: d["t"])
        b0 = L[0]
        lv = bool(b0["live"])
        yb, nb = sides(b0["book"])
        el = "live" in (PROG.get(slug) or {})
        if not (yb and nb):
            continue
        mid0 = (yb[0][0] + 1 - nb[0][0]) / 2
        if not 0.05 < mid0 < 0.95:
            continue                     # decided / near-decided markets carry no maker flow
        touches.append(((yb[0][1] + nb[0][1]) / 2, el))
        spreads.append(round(1 - nb[0][0] - yb[0][0], 4))
        if len(L) >= 2:
            v0 = num(((L[0]["bbo"] or {}).get("marketData") or {}).get("sharesTraded"))
            v1 = num(((L[-1]["bbo"] or {}).get("marketData") or {}).get("sharesTraded"))
            dt_h = (L[-1]["t"] - L[0]["t"]) / 3600
            if v0 is not None and v1 is not None and dt_h > 0.05 and v1 >= v0:
                flows.append(((v1 - v0) / dt_h, lv, el))
        pe = PROG.get(slug) or {}
        # the coverage question is about in-play (live programme) coverage. A pre-match book of a market with a live
        # programme is scored under the live programme as a PROXY for its in-play book (used only when fewer than
        # 3 eligible live books were sampled for the sport)
        prm = pe.get("live")
        if not prm:
            continue                     # reward is measured on eligible markets only (we would only cover those)
        if lv:
            nb_live.add(slug)
        nb_elig.add(slug)
        pool, target, df, ms, pid = prm
        per = period_s(True, slug)
        for d in L:
            for side in ("YES", "NO"):
                ok = 0
                for q in SIZES:
                    sh = share(d["book"], side, 0, q, df, target, ms)
                    rew[lv][q].append(0.5 * pool / per * 3600 * sh)
                    cap[lv][q].append(0.5 * pool / per * 3600 * (1.0 if sh > 0 else 0.0))
                    ok = ok or sh > 0
                qual[lv].append(1 if ok else 0)
    use_live = len(nb_live) >= 3
    R = rew[True] if use_live else {q: rew[True][q] + rew[False][q] for q in SIZES}
    C = cap[True] if use_live else {q: cap[True][q] + cap[False][q] for q in SIZES}
    Qv = qual[True] if use_live else qual[True] + qual[False]
    # liquidity basis: eligible markets when >= 3 of them have a flow reading (live preferred), else all sampled
    fe = [x for x in flows if x[2] and x[1]]          # eligible AND live
    fe = fe if len(fe) >= 3 else [x for x in flows if x[2]]
    if len(fe) < 3 or not any(x[1] for x in fe) and not med([x[0] for x in fe]):
        fe = []                                        # no in-play reading on eligible markets: fall back to all live
    liq_basis = "eligible" if len(fe) >= 3 else "all sampled"
    fb = fe if len(fe) >= 3 else flows
    fl = [x[0] for x in fb if x[1]]
    liq_basis += " live" if len(fl) >= 3 else " (incl. pre-match)"
    flow_h = med(fl if len(fl) >= 3 else [x[0] for x in fb])
    tmed = med([t for t, e in touches if e] if liq_basis.startswith("eligible") else [t for t, _ in touches])
    sc = settled_cpc(LA[sp])
    tape = sp in ("tennis", "table tennis")
    ph = PAID[sp]
    out = dict(sport=sp, slate_markets=len(S), eligible_live=len(eligL), eligible_dayof=len(eligD),
               eligible_live_next24h=len(e24), events_next24h=len(ev24), live_now=len(live_now),
               cover_h_day=cover_h, market_h_day=market_h,
               programmes=[dict(prog=k[0], pool=k[1], target=k[2], df=k[3], max_spread=k[4], markets=n)
                           for k, n in progs.most_common()],
               paid_rows=ph[2], computed_usd=ph[0], paid_usd=ph[3], rest_ch=ph[1],
               paid_per_ch=(ph[0] / ph[1] if ph[1] > 0 else None),
               book_markets=len({s for (s2, s) in bk if s2 == sp}), book_live=len(nb_live), book_elig=len(nb_elig), reward_basis="live" if use_live else "live+pre",
               side_qualify_frac=(sum(Qv) / len(Qv) if Qv else None),
               touch_med=tmed, spread_med=med(spreads), flow_h_med=flow_h, flow_markets=len(fb), liq_basis=liq_basis,
               as_src=("tape +60 s markout, k=0 BACK (recorder 18:00-20:48Z)" if tape
                       else "settled value of our Nov live fills (realized, ex-rewards); fill rate is a PROXY"),
               settled_nov=sc, size={})
    for q in SIZES:
        if not R[q]:
            out["size"][q] = dict(model=None, rew_cal=None)
            continue
        mr = sum(R[q]) / len(R[q])
        cp = sum(C[q]) / len(C[q]) if C[q] else 0.0
        rc, rlo, rhi = KC[0] * mr, KC[1] * mr, KC[2] * mr
        ro = min(KA[2] * mr, cp)
        if tape:
            vs = [ras["family"][k] for k in tape_fams(sp) if k.endswith("|0|BACK|%d" % q)]
            H = sum(v["resting_h"] for v in vs)
            fills = sum(v["fills_h"] * v["resting_h"] for v in vs) / H
            loss = sum(v["loss"] * v["resting_h"] for v in vs) / H
            llo = sum(v["loss_ci"][0] * v["resting_h"] for v in vs) / H
            lhi = sum(v["loss_ci"][1] * v["resting_h"] for v in vs) / H
            fv = [ras["fill_vs_size"][k.replace("|0|BACK|", "|BACK|")] for k in tape_fams(sp) if k.endswith("|0|BACK|%d" % q)]
            as_c = sum(v["loss_c_per_share"] * v["n"] for v in fv) / sum(v["n"] for v in fv)
        else:
            if flow_h is None or tmed is None or sc is None:
                out["size"][q] = dict(model=mr, rew_cal=rc)
                continue
            base = (flow_h / 2) * q / (tmed + q)
            fills = PROXY_SCALE * base
            flo, fhi = min(RATIO.values()) * base, max(RATIO.values()) * base     # proxy-scale band
            as_c = -sc[0]
            combos = [fx * ax / 100 for fx in (flo, fhi) for ax in (-sc[2], -sc[1])]
            loss, llo, lhi = fills * as_c / 100, min(combos), max(combos)
        net, nlo, nhi = rc - loss, rlo - lhi, rhi - llo
        opt = ro - min(llo, lhi)
        # capital: two resting bids (YES at p, NO at 1-p) lock q x $1; filled shares are held to settlement and
        # accumulate linearly over the live window, so the average holding is fills x LIVE_H / 2 at ~$0.50/share
        capital = q * 1.0 + fills * LIVE_H[sp] / 2 * 0.5
        out["size"][q] = dict(model=mr, rew_cal=rc, rew_ci=[rlo, rhi], rew_opt=ro, fills_h=fills, as_c=as_c, loss=loss,
                              loss_ci=[llo, lhi], net_h=net, net_h_ci=[nlo, nhi], opt_h=opt,
                              net_day=net * cover_h, net_day_ci=[nlo * cover_h, nhi * cover_h], opt_day=opt * cover_h,
                              rew_day=rc * cover_h, capital=capital, net_per_capital_h=net / capital,
                              hours_to_1usd=(1 / rc if rc > 0 else None),
                              breakeven_as_c=100 * rc / fills if fills else None,
                              breakeven_as_c_opt=100 * ro / fills if fills else None)
    J["sport"][sp] = out
    rows_out.append(out)


def f(x, fmt):
    return "n/a" if x is None else format(x, fmt)


P = ["## Per-sport inputs (public slate and books fetched %s)" % slate["fetched_utc"], "",
     "| sport | slate markets (36 h) | live-programme markets | eligible live markets starting next 24 h (events) | live now | "
     "coverable h/day one-at-a-time | top live programmes: pool $ / target / DF / maxSpread [markets] | "
     "venue-computed $ for us Nov (rows) / PAID $ / our resting contract-h / $ per contract-h | books sampled (eligible, eligible live) | "
     "sides reaching target | median touch sh | median spread | flow sh/h (median, n, basis) | our Nov fills settled c/ct [90% CI] (markets, contracts) |",
     "|" + "---|" * 14]
for o in rows_out:
    pr = "; ".join(f"{p['prog']} {p['pool']:.0f}/{p['target']:.0f}/{p['df']}/{p['max_spread'] or '-'} [{p['markets']}]"
                   for p in o["programmes"][:3]) or "none"
    sc = o["settled_nov"]
    P.append(f"| {o['sport']} | {o['slate_markets']} | {o['eligible_live']} | {o['eligible_live_next24h']} ({o['events_next24h']}) | "
             f"{o['live_now']} | {o['cover_h_day']:.1f} | {pr} | {o['computed_usd']:.2f} ({o['paid_rows']}) / {o['paid_usd']:.2f} / "
             f"{o['rest_ch']:.1f} / {f(o['paid_per_ch'], '.3f')} | {o['book_markets']} ({o['book_elig']}, {o['book_live']}) | "
             f"{f(o['side_qualify_frac'], '.0%')} | {f(o['touch_med'], '.0f')} | {f(o['spread_med'], '.2f')} | "
             f"{f(o['flow_h_med'], '.0f')} ({o['flow_markets']}, {o['liq_basis']}) | "
             + ("n/a" if not sc else f"{sc[0]:+.2f} [{sc[1]:+.2f}, {sc[2]:+.2f}] ({sc[3]}, {sc[4]:.0f})") + " |")
P += ["", f"Fill-rate proxy scale (tape sim fills / [flow per side x q/(touch+q)], geometric mean): {PROXY_SCALE:.3f} "
      f"(by group: {', '.join(f'{k} {v:.3f}' for k, v in RATIO.items())}).", "",
      "## Per-sport economics by quote size (one side at the touch, per covered market-hour; rewards MODELED and calibrated; not P&L)", "",
      "| sport | q | model $/h | calibrated reward $/h [kappa CI] | optimistic reward $/h | fills sh/h | AS c/share | loss $/h | "
      "net $/h [90% CI] | optimistic net $/h | net $/day one-at-a-time [90% CI] | capital $ | net per $ capital per h | "
      "break-even AS c/share (central / optimistic) |",
      "|" + "---|" * 14]
for o in rows_out:
    for q in SIZES:
        v = o["size"].get(q) or {}
        if "net_h" not in v:
            P.append(f"| {o['sport']} | {q} | {f(v.get('model'), '.4f')} | {f(v.get('rew_cal'), '.4f')} |" + " n/a |" * 10)
            continue
        P.append(f"| {o['sport']} | {q} | {v['model']:.4f} | {v['rew_cal']:.4f} [{v['rew_ci'][0]:.4f}, {v['rew_ci'][1]:.4f}] | "
                 f"{v['rew_opt']:.4f} | {v['fills_h']:.2f} | {v['as_c']:.2f} | {v['loss']:.3f} | "
                 f"{v['net_h']:+.3f} [{v['net_h_ci'][0]:+.3f}, {v['net_h_ci'][1]:+.3f}] | {v['opt_h']:+.3f} | "
                 f"{v['net_day']:+.2f} [{v['net_day_ci'][0]:+.2f}, {v['net_day_ci'][1]:+.2f}] | {v['capital']:.2f} | {v['net_per_capital_h']:+.4f} | "
                 f"{f(v['breakeven_as_c'], '.2f')} / {f(v['breakeven_as_c_opt'], '.2f')} |")
P.append("")
open(os.path.join(OUT, "coverage_ranking_tables.md"), "w").write("\n".join(P) + "\n")
json.dump(J, open(os.path.join(OUT, "coverage_ranking.json"), "w"), indent=1, default=str)
print("\n".join(P))
