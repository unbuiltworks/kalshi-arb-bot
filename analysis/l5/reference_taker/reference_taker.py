"""Selective taker use by reference traders (RN1, Bonereaper, L5): what do their TAKER fills do to inventory, and how does
that compare with an "immediate taker completion" policy on the same histories?

READ-ONLY arithmetic on saved public data. HISTORICAL observation of other traders on Polymarket international.
Nothing here is our P&L. Simulated numbers are labelled SIMULATED.

usage: reference_taker.py <data_dir> <l5_canonical_csv_gz> <out_json>
  data_dir must hold (see REFERENCE_TAKER_20261201.md for provenance):
    rn1_activity_20261022_20261121.jsonl.gz, rn1_taker_trades_20261022_20261121.jsonl.gz, rn1_gamma.json, rn1_hist/
    br_activity_20261117_20261120.jsonl.gz, br_taker_20261117_20261120.jsonl.gz, br_gamma.json (optional)

Definitions (all per condition = one binary market, tokens 0/1)
  taker flag   RN1, Bonereaper: (transaction_hash, token_id) appears in data-api /v2/trades?user=..&takerOnly=true.
               L5: column maker_taker of l5_canonical_sequence.csv.gz (built the same way, Aug 27-31 only).
  inventory    shares of each token bought so far in the condition (all are BUYs; no sells in these windows).
  residual     |q0 - q1|; heavy side = larger.
  function of a BUY of token X with pre-trade (qx, qo):  OBSERVED from inventory
    OPEN          qx = qo = 0
    EXTEND        qo = 0 < qx                     (one-sided add)
    ADD_HEAVY     qo > 0 and qx >= qo - TOL       (adds to/creates an imbalance while both sides are held)
    REDUCE        qx < qo - TOL and after qx' < qo - TOL   (partial residual reduction)
    COMPLETE      qx < qo - TOL and after |qx' - qo| <= TOL (pair completed)
    OVERSHOOT     qx < qo - TOL and after qx' > qo + TOL   (completes, then flips the imbalance)
  favoured_now   reference price of X before the fill > 0.5 (RN1: 1-min public price history; L5/BR: own-fill tape; else the
                 fill price) -- OBSERVED price, label is a definition
  favoured_final X is the token that won -- OBSERVED (gamma outcomePrices / REDEEM rows / canonical settlement_outcome)
  momentum       reference price change of X over the lookback before the fill: >= +1c WITH, <= -1c AGAINST, else FLAT.
                 The price change is OBSERVED; calling it "momentum-following" intent is INFERRED.
  FIFO lots      each residual-increasing quantity is a lot; a later opposite buy completes the oldest lot first.
  immediate completion (SIMULATED): every lot is paired at the moment it is created by a taker buy of the opposite token at
                 1 - p_lot + spread, plus the venue taker fee on that buy. The opposite ask is 1 - best bid of X; for a maker
                 lot at p the best bid is <= p, for a taker lot it is < p, so spread = 0 is a LOWER bound on that cost."""
import bisect, collections, csv, gzip, json, math, os, random, statistics, sys

DATA, L5CSV, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
TOL = 1.0          # shares: |q0-q1| <= TOL counts as balanced
R = {}

def pctl(xs, p):
    xs = sorted(xs)
    return xs[int(p * (len(xs) - 1))] if xs else None

def mean(xs):
    xs = list(xs)
    return sum(xs) / len(xs) if xs else None

def boot_ci(groups, n=400, seed=7):
    """95% CI of sum(num)/sum(den), clustered by group: groups = list of (num, den)."""
    if len(groups) < 5: return None
    rng = random.Random(seed); vals = []
    for _ in range(n):
        s = [groups[rng.randrange(len(groups))] for _ in groups]
        d = sum(x[1] for x in s)
        if d: vals.append(sum(x[0] for x in s) / d)
    vals.sort()
    return [vals[int(0.025 * len(vals))], vals[int(0.975 * len(vals)) - 1]]

# ------------------------------------------------------------------ loaders -> normalized fills
# fill dict: c, ts, x (token 0/1), p, q (shares), usd (cost incl. fee), fee, taker (True/False/None), seq, cat
def load_activity(prefix, taker_file, gamma_file):
    tk = set()
    for l in gzip.open(os.path.join(DATA, taker_file), "rt"):
        r = json.loads(l); tk.add((r["transaction_hash"], r["token_id"]))
    gam = json.load(open(os.path.join(DATA, gamma_file))) if gamma_file and os.path.exists(os.path.join(DATA, gamma_file)) else {}
    fills, redeem_win, tokmap = [], {}, {}
    rows = [json.loads(l) for l in gzip.open(os.path.join(DATA, prefix), "rt")]
    rows.sort(key=lambda r: r["timestamp"])
    for r in rows:
        c = r["condition_id"]
        m = gam.get(c)
        if c not in tokmap and m and m.get("clobTokenIds"):
            try: tokmap[c] = json.loads(m["clobTokenIds"])
            except Exception: pass
        if r["type"] == "REDEEM" and (r.get("usdc_size") or 0) > 0 and r.get("outcome_index") in (0, 1):
            redeem_win[c] = r["outcome_index"]
        if r["type"] != "TRADE": continue
        x = r["outcome_index"]
        if x not in (0, 1):
            x = tokmap.get(c, []).index(r["token_id"]) if r["token_id"] in tokmap.get(c, []) else None
        if x is None: continue
        fee = r["usdc_size"] - r["size"] * r["price"]
        fills.append(dict(c=c, ts=r["timestamp"], x=x, p=r["price"], q=r["size"], usd=r["usdc_size"], fee=fee,
                          taker=(r["transaction_hash"], r["token_id"]) in tk, side=r["side"], slug=r["slug"] or "",
                          tok=r["token_id"]))
    win, meta = {}, {}
    for c in {f["c"] for f in fills}:
        m = gam.get(c) or {}
        w = None
        if m.get("closed") and m.get("outcomePrices"):
            try:
                px = [float(v) for v in json.loads(m["outcomePrices"])]
                if len(px) == 2 and abs(sum(px) - 1) < 1e-6 and max(px) > 0.99: w = px.index(max(px))
            except Exception: pass
        src = "gamma" if w is not None else None
        if w is None and c in redeem_win: w, src = redeem_win[c], "redeem"
        win[c] = w; meta[c] = dict(src=src, mtype=m.get("sportsMarketType") or "", fs=m.get("feeSchedule"), gst=m.get("gameStartTime"))
    return fills, win, meta

def load_l5(fee_coef=0.0):
    fills, win = [], {}
    for r in csv.DictReader(gzip.open(L5CSV, "rt")):
        if r["maker_taker"] == "unknown": continue          # only Aug 27-31 carries labels
        x = 0 if r["outcome"] == "Up" else 1
        p, q = float(r["price"]), float(r["quantity"])
        c = r["window_id"]
        fee = fee_coef * q * p * (1 - p) if r["maker_taker"] == "taker" else 0.0
        fills.append(dict(c=c, ts=int(r["timestamp"]), x=x, p=p, q=q, usd=float(r["dollars"]) + fee, fee=fee,
                          taker=r["maker_taker"] == "taker", side=r["side"], slug=r["market_slug"], seq=int(r["trade_seq"]),
                          cat="%s-%sm" % (r["asset"], r["duration_minutes"])))
        win[c] = 0 if r["settlement_outcome"] == "Up" else 1 if r["settlement_outcome"] == "Down" else None
    fills.sort(key=lambda f: (f["ts"], f["seq"]))
    return fills, win

# ------------------------------------------------------------------ reference prices
class SelfTape:
    """Price of token X implied by the trader's own fills in the same condition (p for X, 1-p for the other token).
    Mixes his bid-side (maker) and ask-side (taker) prints, so it carries bounce; used only where no public series exists."""
    def __init__(self, fills):
        self.t = collections.defaultdict(list)
        for f in fills: self.t[f["c"]].append((f["ts"], f["p"] if f["x"] == 0 else 1 - f["p"]))
    def at(self, c, x, ts, strict=True, max_age=None, after=False):
        L = self.t.get(c, [])
        if after:
            i = bisect.bisect_right(L, (ts, 9e9))
            if i >= len(L): return None
            t, p0 = L[i]
        else:
            i = bisect.bisect_left(L, (ts, -1)) if strict else bisect.bisect_right(L, (ts, 9e9))
            if i == 0: return None
            t, p0 = L[i - 1]
        if max_age is not None and abs(ts - t) > max_age: return None
        return p0 if x == 0 else 1 - p0
    def between(self, c, x, lo, hi):
        """last own print with lo < t <= hi (strictly after the fill), else None"""
        L = self.t.get(c, [])
        i = bisect.bisect_right(L, (hi, 9e9))
        if i == 0: return None
        t, p0 = L[i - 1]
        if t <= lo: return None
        return p0 if x == 0 else 1 - p0

class Hist:
    """Public 1-minute price history per token (clob /prices-history fidelity=1)."""
    def __init__(self, d):
        self.h = {}
        if not os.path.isdir(d): return
        for fn in os.listdir(d):
            if fn.endswith(".json.gz"):
                self.h[fn[:-8]] = sorted(tuple(v) for v in json.load(gzip.open(os.path.join(d, fn), "rt")))
    def at(self, tok, ts, max_age=120):
        L = self.h.get(tok)
        if not L: return None
        i = bisect.bisect_right(L, (ts, 9e9))
        if i == 0: return None
        t, p = L[i - 1]
        return p if ts - t <= max_age else None

# ------------------------------------------------------------------ core analysis
def analyse(name, fills, win, ref_before, ref_after, horizons, mom_lookback, fee_fn, cat_fn, sample_conds=None):
    by_c = collections.defaultdict(list)
    for f in fills: by_c[f["c"]].append(f)
    rows = []          # one per fill (maker and taker) with function labels
    lots_all = []      # FIFO lots
    for c, L in by_c.items():
        q = [0.0, 0.0]
        open_lots = [collections.deque(), collections.deque()]
        first_ts = L[0]["ts"]
        for f in L:
            if f["side"] != "BUY":
                rows.append(dict(c=c, f=f, fn="EXIT", taker=f["taker"])); continue
            x, o = f["x"], 1 - f["x"]
            qx, qo = q[x], q[o]
            qx2 = qx + f["q"]
            if qx == 0 and qo == 0: fn = "OPEN"
            elif qo == 0: fn = "EXTEND"
            elif qx >= qo - TOL: fn = "ADD_HEAVY"
            elif qx2 < qo - TOL: fn = "REDUCE"
            elif qx2 <= qo + TOL: fn = "COMPLETE"
            else: fn = "OVERSHOOT"
            res_b, res_a = abs(qx - qo), abs(qx2 - qo)
            # FIFO lots
            rem = f["q"]; fee_sh = f["fee"] / f["q"] if f["q"] else 0.0
            while rem > 1e-9 and open_lots[o]:
                lot = open_lots[o][0]; m = min(rem, lot["rem"])
                lot["pairs"].append(dict(q=m, p=f["p"], fee_sh=fee_sh, taker=f["taker"], dt=f["ts"] - lot["ts"]))
                lot["rem"] -= m; rem -= m
                if lot["rem"] <= 1e-9: open_lots[o].popleft()
            if rem > 1e-9:
                lot = dict(c=c, x=x, ts=f["ts"], p=f["p"], q=rem, rem=rem, fee_sh=fee_sh, taker=f["taker"], pairs=[], fn=fn)
                open_lots[x].append(lot); lots_all.append(lot)
            q[x] = qx2
            ref = ref_before(f)
            refp = ref if ref is not None else f["p"]
            mom = None
            if ref is not None:
                prev = ref_before(f, lookback=mom_lookback)
                if prev is not None:
                    d = ref - prev
                    mom = "WITH" if d >= 0.01 else "AGAINST" if d <= -0.01 else "FLAT"
            w = win.get(c)
            mk = {}
            for h in horizons:
                v = ref_after(f, h)
                if v is not None: mk[h] = v - f["p"]
            rows.append(dict(c=c, f=f, fn=fn, taker=f["taker"], qx=qx, qo=qo, qx2=qx2, res_b=res_b, res_a=res_a,
                             ref=ref, fav_now=(refp > 0.5) if refp != 0.5 else None, fav_final=(None if w is None else x == w),
                             mom=mom, mk=mk, settle=(None if w is None else (1.0 if x == w else 0.0) - f["p"] - fee_sh),
                             vs_ref=(None if ref is None else f["p"] - ref), elapsed=f["ts"] - first_ts, cat=cat_fn(f)))
    out = dict(trader=name)
    T = [r for r in rows if r["taker"]]; M = [r for r in rows if r["taker"] is False]
    out["n_fills"] = len(rows); out["n_taker"] = len(T); out["n_maker"] = len(M)
    out["usd_taker"] = sum(r["f"]["usd"] for r in T); out["usd_all"] = sum(r["f"]["usd"] for r in rows)
    out["conditions"] = len(by_c); out["conditions_with_taker"] = len({r["c"] for r in T})
    ts = [f["ts"] for f in fills]; out["ts_range"] = [min(ts), max(ts)]
    out["winner_known_share_of_taker_fills"] = sum(1 for r in T if r["fav_final"] is not None) / max(1, len(T))
    FN = ["OPEN", "EXTEND", "ADD_HEAVY", "REDUCE", "COMPLETE", "OVERSHOOT", "EXIT"]
    def fn_table(S):
        tot_n = len(S); tot_u = sum(r["f"]["usd"] for r in S) or 1
        t = {}
        for k in FN:
            Z = [r for r in S if r["fn"] == k]
            if not Z: continue
            t[k] = dict(n=len(Z), share_n=len(Z) / tot_n, usd=sum(r["f"]["usd"] for r in Z), share_usd=sum(r["f"]["usd"] for r in Z) / tot_u)
        return t
    out["function_taker"] = fn_table(T); out["function_maker"] = fn_table(M)
    # taker share of each function (selectivity)
    out["taker_share_within_function"] = {k: dict(
        n=sum(1 for r in rows if r["fn"] == k and r["taker"]) / max(1, sum(1 for r in rows if r["fn"] == k and r["taker"] is not None)),
        usd=sum(r["f"]["usd"] for r in rows if r["fn"] == k and r["taker"]) / max(1e-9, sum(r["f"]["usd"] for r in rows if r["fn"] == k and r["taker"] is not None)))
        for k in FN if any(r["fn"] == k for r in rows)}
    # residual effect
    def eff(S):
        c = collections.Counter()
        for r in S:
            if r["fn"] == "EXIT": c["exit"] += 1
            elif r["res_a"] < r["res_b"] - 1e-9: c["reduces_residual"] += 1
            elif r["res_a"] > r["res_b"] + 1e-9: c["increases_residual"] += 1
            else: c["unchanged"] += 1
        n = sum(c.values()) or 1
        return {k: dict(n=v, share=v / n) for k, v in c.items()}
    out["residual_effect_taker"] = eff(T); out["residual_effect_maker"] = eff(M)
    # favoured / momentum cross-tabs
    def tab(S, key):
        c = collections.Counter(str(r[key]) for r in S); n = sum(c.values()) or 1
        return {k: dict(n=v, share=v / n) for k, v in sorted(c.items())}
    for lab, S in (("taker", T), ("maker", M)):
        out["fav_now_" + lab] = tab(S, "fav_now"); out["fav_final_" + lab] = tab(S, "fav_final"); out["momentum_" + lab] = tab(S, "mom")
    # function x favoured_now / final / momentum for taker
    out["taker_fn_x"] = {}
    for k in FN:
        Z = [r for r in T if r["fn"] == k]
        if not Z: continue
        u = sum(r["f"]["usd"] for r in Z) or 1
        st = [r for r in Z if r["settle"] is not None]
        mkd = {}
        for h in horizons:
            v = [(r["mk"][h] * r["f"]["q"], r["f"]["q"]) for r in Z if h in r["mk"]]
            mkd[str(h)] = dict(n=len(v), c_per_share=(100 * sum(a for a, _ in v) / sum(b for _, b in v)) if v else None)
        vr = [r["vs_ref"] for r in Z if r["vs_ref"] is not None]
        out["taker_fn_x"][k] = dict(
            n=len(Z), usd=sum(r["f"]["usd"] for r in Z),
            fav_now_true=sum(1 for r in Z if r["fav_now"]) / len(Z),
            fav_final_true=(sum(1 for r in st if r["fav_final"]) / len(st)) if st else None,
            fav_final_known=len(st),
            mom_with=sum(1 for r in Z if r["mom"] == "WITH") / len(Z), mom_against=sum(1 for r in Z if r["mom"] == "AGAINST") / len(Z),
            mom_flat=sum(1 for r in Z if r["mom"] == "FLAT") / len(Z), mom_unknown=sum(1 for r in Z if r["mom"] is None) / len(Z),
            avg_price=sum(r["f"]["p"] * r["f"]["q"] for r in Z) / sum(r["f"]["q"] for r in Z),
            paid_vs_ref_c_mean=(100 * mean(vr)) if vr else None, paid_vs_ref_n=len(vr),
            markout=mkd,
            settle_c_per_share_after_fee=(100 * sum(r["settle"] * r["f"]["q"] for r in st) / sum(r["f"]["q"] for r in st)) if st else None,
            settle_pnl_usd=sum(r["settle"] * r["f"]["q"] for r in st),
            settle_ci_per_usd=boot_ci([(sum(r["settle"] * r["f"]["q"] for r in g), sum(r["f"]["usd"] for r in g))
                                       for g in _groups(st)]),
            fee_usd=sum(r["f"]["fee"] for r in Z), pre_res_median=pctl([r["res_b"] for r in Z], .5),
            elapsed_median_s=pctl([r["elapsed"] for r in Z], .5))
    # same summary for maker, compact
    out["maker_fn_summary"] = {}
    for k in FN:
        Z = [r for r in M if r["fn"] == k]
        st = [r for r in Z if r["settle"] is not None]
        if not Z: continue
        out["maker_fn_summary"][k] = dict(n=len(Z), usd=sum(r["f"]["usd"] for r in Z),
            fav_now_true=sum(1 for r in Z if r["fav_now"]) / len(Z),
            fav_final_true=(sum(1 for r in st if r["fav_final"]) / len(st)) if st else None,
            mom_with=sum(1 for r in Z if r["mom"] == "WITH") / len(Z), mom_against=sum(1 for r in Z if r["mom"] == "AGAINST") / len(Z),
            settle_c_per_share=(100 * sum(r["settle"] * r["f"]["q"] for r in st) / sum(r["f"]["q"] for r in st)) if st else None)
    # overall taker economics
    st = [r for r in T if r["settle"] is not None]
    out["taker_settle_pnl_usd"] = sum(r["settle"] * r["f"]["q"] for r in st)
    out["taker_settle_usd_basis"] = sum(r["f"]["usd"] for r in st)
    out["taker_fee_usd"] = sum(r["f"]["fee"] for r in T)
    out["taker_by_category"] = {}
    cats = collections.Counter(r["cat"] for r in T)
    for cat, n in cats.most_common(12):
        Z = [r for r in T if r["cat"] == cat]; st2 = [r for r in Z if r["settle"] is not None]
        out["taker_by_category"][cat] = dict(n=n, usd=sum(r["f"]["usd"] for r in Z),
            fn={k: sum(1 for r in Z if r["fn"] == k) / n for k in FN if any(r["fn"] == k for r in Z)},
            settle_pct_of_usd=(100 * sum(r["settle"] * r["f"]["q"] for r in st2) / sum(r["f"]["usd"] for r in st2)) if st2 else None)
    # momentum outcome: taker fills WITH vs AGAINST
    out["taker_momentum_outcome"] = {}
    for mlab in ("WITH", "FLAT", "AGAINST", "None"):
        Z = [r for r in T if str(r["mom"]) == mlab]; st2 = [r for r in Z if r["settle"] is not None]
        if not Z: continue
        mkd = {}
        for h in horizons:
            v = [(r["mk"][h] * r["f"]["q"], r["f"]["q"]) for r in Z if h in r["mk"]]
            mkd[str(h)] = (100 * sum(a for a, _ in v) / sum(b for _, b in v)) if v else None
        out["taker_momentum_outcome"][mlab] = dict(n=len(Z), markout_c=mkd,
            settle_c_per_share=(100 * sum(r["settle"] * r["f"]["q"] for r in st2) / sum(r["f"]["q"] for r in st2)) if st2 else None)
    # -------------------------------- lots: actual (selective/patient) vs SIMULATED immediate completion
    out["lots"] = lots_eval(lots_all, win, fee_fn, sample_conds)
    return out, rows

def _groups(rs):
    g = collections.defaultdict(list)
    for r in rs: g[r["c"]].append(r)
    return list(g.values())

def lots_eval(lots, win, fee_fn, sample_conds):
    """Per first-leg lot: ACTUAL outcome (paired later by his own fills, FIFO, or held to settlement) vs SIMULATED immediate
    taker completion at 1 - p + spread plus fee. Only lots whose market winner is known."""
    res = {}
    for spread in (0.0, 0.01, 0.02):
        A = collections.defaultdict(lambda: collections.defaultdict(float))
        for lot in lots:
            w = win.get(lot["c"])
            if w is None: continue
            for grp in ("ALL", "lot_taker" if lot["taker"] else "lot_maker"):
                a = A[grp]
                a["lots"] += 1; a["sh"] += lot["q"]; a["leg1_cost"] += lot["q"] * (lot["p"] + lot["fee_sh"])
                paired = sum(pp["q"] for pp in lot["pairs"]); unp = lot["q"] - paired
                a["paired_sh"] += paired; a["unpaired_sh"] += unp
                for pp in lot["pairs"]:
                    cost = lot["p"] + lot["fee_sh"] + pp["p"] + pp["fee_sh"]
                    a["pair_cost_sum"] += pp["q"] * cost; a["actual_pnl"] += pp["q"] * (1 - cost)
                    a["paired_by_taker_sh"] += pp["q"] if pp["taker"] else 0
                    a["pair_dt_sh"] += pp["q"] * pp["dt"]
                    k = "tkc" if pp["taker"] else "mkc"      # completed later by a taker / by a maker fill of his
                    c_imm = min(0.999, 1 - lot["p"] + spread)
                    a[k + "_sh"] += pp["q"]; a[k + "_cost"] += pp["q"] * cost; a[k + "_dt"] += pp["q"] * pp["dt"]
                    a[k + "_imm_cost"] += pp["q"] * (lot["p"] + lot["fee_sh"] + c_imm + fee_fn(c_imm, lot))
                a["actual_pnl"] += unp * ((1.0 if lot["x"] == w else 0.0) - lot["p"] - lot["fee_sh"])
                a["unpaired_won_sh"] += unp if lot["x"] == w else 0
                c_opp = min(0.999, 1 - lot["p"] + spread)
                imm_cost = lot["p"] + lot["fee_sh"] + c_opp + fee_fn(c_opp, lot)
                a["imm_pnl"] += lot["q"] * (1 - imm_cost); a["imm_pair_cost_sum"] += lot["q"] * imm_cost
                a["imm_fee2"] += lot["q"] * fee_fn(c_opp, lot)
        out = {}
        for g, a in A.items():
            sh = a["sh"] or 1
            out[g] = dict(lots=int(a["lots"]), shares=a["sh"], leg1_usd=a["leg1_cost"],
                          ACTUAL_pair_rate=a["paired_sh"] / sh, ACTUAL_unpaired_share=a["unpaired_sh"] / sh,
                          ACTUAL_avg_pair_cost=(a["pair_cost_sum"] / a["paired_sh"]) if a["paired_sh"] else None,
                          ACTUAL_paired_by_taker_share=(a["paired_by_taker_sh"] / a["paired_sh"]) if a["paired_sh"] else None,
                          ACTUAL_mean_wait_to_pair_s=(a["pair_dt_sh"] / a["paired_sh"]) if a["paired_sh"] else None,
                          ACTUAL_unpaired_won_share=(a["unpaired_won_sh"] / a["unpaired_sh"]) if a["unpaired_sh"] else None,
                          ACTUAL_settled_pnl_usd=a["actual_pnl"], ACTUAL_c_per_lot_share=100 * a["actual_pnl"] / sh,
                          SIM_IMMEDIATE_pair_rate=1.0, SIM_IMMEDIATE_residual=0.0,
                          SIM_IMMEDIATE_avg_pair_cost=a["imm_pair_cost_sum"] / sh,
                          SIM_IMMEDIATE_settled_pnl_usd=a["imm_pnl"], SIM_IMMEDIATE_c_per_lot_share=100 * a["imm_pnl"] / sh,
                          SIM_IMMEDIATE_completion_fees_usd=a["imm_fee2"],
                          completed_later_by_TAKER=dict(shares=a["tkc_sh"],
                              ACTUAL_avg_pair_cost=(a["tkc_cost"] / a["tkc_sh"]) if a["tkc_sh"] else None,
                              ACTUAL_mean_wait_s=(a["tkc_dt"] / a["tkc_sh"]) if a["tkc_sh"] else None,
                              SIM_IMMEDIATE_avg_pair_cost_same_shares=(a["tkc_imm_cost"] / a["tkc_sh"]) if a["tkc_sh"] else None),
                          completed_later_by_MAKER=dict(shares=a["mkc_sh"],
                              ACTUAL_avg_pair_cost=(a["mkc_cost"] / a["mkc_sh"]) if a["mkc_sh"] else None,
                              ACTUAL_mean_wait_s=(a["mkc_dt"] / a["mkc_sh"]) if a["mkc_sh"] else None,
                              SIM_IMMEDIATE_avg_pair_cost_same_shares=(a["mkc_imm_cost"] / a["mkc_sh"]) if a["mkc_sh"] else None))
        res["spread_%.2f" % spread] = out
    return res

# ------------------------------------------------------------------ fees
def rn1_fee_rate(fills):
    """Empirical sports taker fee coefficient: fee / (shares * p * (1-p)) on his own taker rows."""
    v = [f["fee"] / (f["q"] * f["p"] * (1 - f["p"])) for f in fills if f["taker"] and f["q"] > 0 and 0.02 < f["p"] < 0.98 and f["fee"] > 0]
    return statistics.median(v) if v else None, len(v)

def main():
    if not os.environ.get("SKIP_RN1"): run_rn1()
    run_br_l5()

def run_rn1():
    f_rn1, w_rn1, meta_rn1 = load_activity("rn1_activity_20261022_20261121.jsonl.gz", "rn1_taker_trades_20261022_20261121.jsonl.gz", "rn1_gamma.json")
    rate, nrate = rn1_fee_rate(f_rn1)
    # completeness filter (same rule as rn1_30d.py): keep conditions whose game starts >= 2026-10-23 12:00 UTC (window start +36h),
    # so the inventory path starts at zero inside the file; and whose winner is known.
    import datetime as _dt
    W0 = _dt.datetime(2026, 10, 22, tzinfo=_dt.timezone.utc).timestamp() + 36 * 3600
    def _iso(s_):
        if not s_: return None
        s_ = s_.strip().replace(" ", "T").replace("Z", "+00:00")
        if s_.endswith("+00"): s_ += ":00"
        try: return _dt.datetime.fromisoformat(s_).timestamp()
        except ValueError:
            try: return _dt.datetime.fromisoformat(s_[:19] + s_[-6:]).timestamp()
            except ValueError: return None
    n0, u0 = len(f_rn1), sum(f["usd"] for f in f_rn1)
    keep = {c for c, m in meta_rn1.items() if (_iso(m.get("gst")) or 0) >= W0 and w_rn1.get(c) is not None}
    f_rn1 = [f for f in f_rn1 if f["c"] in keep]
    R["RN1_filter"] = dict(rule="gamma gameStartTime >= 2026-10-23T12:00Z and winner known", fills_before=n0, fills_after=len(f_rn1),
                           usd_before=u0, usd_after=sum(f["usd"] for f in f_rn1), conditions_after=len(keep))
    H = Hist(os.path.join(DATA, "rn1_hist"))
    sample = set(json.load(open(os.path.join(DATA, "rn1_hist", "_sample_conditions.json")))) if os.path.exists(os.path.join(DATA, "rn1_hist", "_sample_conditions.json")) else set()
    def rb(f, lookback=0):
        return H.at(f["tok"], f["ts"] - 1 - lookback, max_age=120)
    def ra(f, h):
        if h == "settle": return None
        return H.at(f["tok"], f["ts"] + h, max_age=min(h, 120))
    def league(f): return (f["slug"].split("-")[0] or "?")
    fee_rn1 = lambda c, lot: (rate or 0) * c * (1 - c)
    o, rows = analyse("RN1", f_rn1, w_rn1, rb, ra, (60, 600, 3600), 300, fee_rn1, league)
    o["fee_coefficient_empirical"] = dict(median=rate, n=nrate)
    o["winner_source"] = dict(collections.Counter(meta_rn1[c]["src"] for c in meta_rn1))
    o["price_history_sample_conditions"] = len(sample)
    o["price_history_tokens_loaded"] = len(H.h)
    # in-sample (price-history) restricted view of taker functions with momentum known
    S = [r for r in rows if r["taker"] and r["c"] in sample]
    o["sample_taker_fills"] = len(S)
    o["sample_taker_ref_coverage"] = sum(1 for r in S if r["ref"] is not None) / max(1, len(S))
    # market type split
    mt = collections.Counter(); mtu = collections.Counter()
    for r in rows:
        if r["taker"]: mt[meta_rn1.get(r["c"], {}).get("mtype") or "none"] += 1; mtu[meta_rn1.get(r["c"], {}).get("mtype") or "none"] += r["f"]["usd"]
    o["taker_by_market_type"] = {k: dict(n=v, usd=mtu[k]) for k, v in mt.most_common(8)}
    # in-game vs pre-game for taker
    import datetime as dt
    def iso(s):
        if not s: return None
        s = s.strip().replace(" ", "T").replace("Z", "+00:00")
        if s.endswith("+00"): s += ":00"
        try: return dt.datetime.fromisoformat(s).timestamp()
        except ValueError:
            try: return dt.datetime.fromisoformat(s[:19] + s[-6:]).timestamp()
            except ValueError: return None
    ig = collections.Counter()
    for r in rows:
        if not r["taker"]: continue
        g = iso(meta_rn1.get(r["c"], {}).get("gst"))
        ig["unknown" if g is None else "in_game" if r["f"]["ts"] >= g else "pre_game"] += 1
    o["taker_timing"] = dict(ig)
    # top-league share of our PMUS scope
    scope = {"nba", "nhl", "cfb", "cbb", "ncaab", "ncaaf"}
    o["taker_fills_in_pmus_scope_leagues"] = sum(1 for r in rows if r["taker"] and r["cat"] in scope)
    o["taker_fills_in_pmus_scope_by_fn"] = dict(collections.Counter(r["fn"] for r in rows if r["taker"] and r["cat"] in scope))
    R["RN1"] = o
    del rows
    fs = [f for f in f_rn1 if f["c"] in sample]
    o2, _ = analyse("RN1_price_history_sample", fs, w_rn1, rb, ra, (60, 600, 3600), 300, fee_rn1, league)
    o2.pop("lots", None)
    R["RN1_price_history_sample"] = o2
    del f_rn1, fs

def run_br_l5():
    # ---------------- Bonereaper
    if os.path.exists(os.path.join(DATA, "br_taker_20261117_20261120.jsonl.gz")):
        f_br, w_br, meta_br = load_activity("br_activity_20261117_20261120.jsonl.gz", "br_taker_20261117_20261120.jsonl.gz", "br_gamma.json")
        # completeness filter: BTC 5-minute windows that start after the first and end before the last activity row
        t_lo, t_hi = min(f["ts"] for f in f_br), max(f["ts"] for f in f_br)
        n0 = len(f_br)
        def _ok(slug):
            if not slug.startswith("btc-updown-5m-"): return False
            st = int(slug.rsplit("-", 1)[1]); return st >= t_lo and st + 300 <= t_hi
        f_br = [f for f in f_br if _ok(f["slug"]) and w_br.get(f["c"]) is not None]
        R["Bonereaper_filter"] = dict(rule="btc-updown-5m windows fully inside the activity file, winner known", fills_before=n0,
                                      fills_after=len(f_br), conditions_after=len({f["c"] for f in f_br}))
        # check: fee embedded in usdc_size?
        fe_t = [f["fee"] for f in f_br if f["taker"]]; fe_m = [f["fee"] for f in f_br if not f["taker"]]
        tape = SelfTape(f_br)
        rb2 = lambda f, lookback=0: tape.at(f["c"], f["x"], f["ts"] - lookback, strict=True, max_age=30)
        ra2 = lambda f, h: tape.between(f["c"], f["x"], f["ts"], f["ts"] + h)
        # BTC 5m taker fee coefficient: Polymarket crypto fee; use his own taker rows if fee embedded, else unknown
        brate, bn = rn1_fee_rate(f_br)
        fee_br = lambda c, lot: (brate or 0) * c * (1 - c)
        o, rows = analyse("Bonereaper", f_br, w_br, rb2, ra2, (10, 60), 30, fee_br, lambda f: "btc-5m" if "btc-updown-5m" in f["slug"] else f["slug"][:12])
        o["fee_embedded_usdc_minus_size_x_price"] = dict(taker_sum=sum(fe_t), maker_sum=sum(fe_m), taker_n=len(fe_t), maker_n=len(fe_m),
                                                          maker_abs_max=max((abs(v) for v in fe_m), default=0))
        o["fee_coefficient_empirical"] = dict(median=brate, n=bn)
        o["winner_source"] = dict(collections.Counter(meta_br[c]["src"] for c in meta_br))
        R["Bonereaper"] = o
        del rows
    # ---------------- L5 (Aug 27-31 labelled fills)
    f_l5, w_l5 = load_l5()
    tape = SelfTape(f_l5)
    rb3 = lambda f, lookback=0: tape.at(f["c"], f["x"], f["ts"] - lookback, strict=True, max_age=30)
    ra3 = lambda f, h: tape.between(f["c"], f["x"], f["ts"], f["ts"] + h)
    o, rows = analyse("L5", f_l5, w_l5, rb3, ra3, (10, 60), 30, lambda c, lot: 0.0, lambda f: f["cat"])
    o["fees"] = "not in data (dollars = price x quantity); immediate-completion simulation uses fee 0 (lower bound on cost)"
    R["L5"] = o
    # split by window length: L5's 15-minute book is the maker business, 5-minute is almost purely taker
    for lab, keepcat in (("L5_15m_only", ("BTC-15m", "ETH-15m")), ("L5_5m_only", ("BTC-5m", "ETH-5m"))):
        fs = [f for f in f_l5 if f["cat"] in keepcat]
        tp = SelfTape(fs)
        o, _ = analyse(lab, fs, w_l5, lambda f, lookback=0: tp.at(f["c"], f["x"], f["ts"] - lookback, strict=True, max_age=30),
                       lambda f, h: tp.between(f["c"], f["x"], f["ts"], f["ts"] + h), (10, 60), 30, lambda c, lot: 0.0, lambda f: f["cat"])
        R[lab] = o
    # sensitivity: ASSUMED crypto taker fee 0.07 * p * (1-p) per share (Bonereaper's observed Nov coefficient); not in L5 data
    f_l5b, _ = load_l5(0.07)
    tape = SelfTape(f_l5b)
    o, rows = analyse("L5_fee_assumed_0.07", f_l5b, w_l5, rb3, ra3, (10, 60), 30, lambda c, lot: 0.07 * c * (1 - c), lambda f: f["cat"])
    o["fees"] = "ASSUMED 0.07*p*(1-p) per taker share (Bonereaper Nov 2026 crypto coefficient); L5 Aug fees not in data"
    R["L5_fee_assumed_0.07"] = o

if __name__ == "__main__":
    main()
    json.dump(R, open(OUT, "w"), indent=1, default=str)
    print("wrote", OUT)
