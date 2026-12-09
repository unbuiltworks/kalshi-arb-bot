"""New-brain counterfactual on the historical live campaigns (OFFLINE,
read-only, SIMULATED where stated). Usage, from the repository root:

    CF_S=<scratch dir> python3 analysis/l5/sports/counterfactual_20261202/counterfactual.py

Inputs (scratch layout, see COUNTERFACTUAL_NEW_BRAIN_20261202.md):
  $CF_S/evid/data/sports_evidence     evidence dataset (c02-c14), data/l5-sports-evidence
  indcle_events_20261202.jsonl.gz     (this dir) IND-CLE 2 Dec Railway get-logs extract,
                                      01:00-01:58Z, slug-filtered, decision kinds only
  $CF_S/asel/indcle.jsonl             IND-CLE FILL / FILL_MARKOUT extract
  $CF_S/minpor/raw.jsonl + scripts/   MIN-POR reconstruction (d02)
  analysis/l5/sports/reward_grouping_20261202/rows_116.csv

No fill is invented. Each historical fill is classified KEPT / AVOIDED /
UNEVALUABLE by the new brain's admission rules evaluated with the actual
functions (pmus_directional_alloc.trend_state; the _bb_avgdown_gate rule;
pmus_reward_adjusted.apply_floor / rank / level_count) on the information
logged at that time. A kept fill fills exactly as observed; an avoided one
never fills; a hedge is capped at the counterfactual unpaired quantity.
"""
import bisect, collections, csv, datetime, glob, gzip, io, contextlib, json, os, random, sys
from decimal import Decimal as D

sys.path.insert(0, os.getcwd())
from src import pmus_directional_alloc as DA          # noqa: E402
from src import pmus_reward_adjusted as RWA          # noqa: E402

S = os.environ.get("CF_S", "/tmp/claude-0/-home-user-kalshi-arb-bot/"
                   "dfd6c478-98b1-5b09-ba6a-de4e42bef2ef/scratchpad")
EV = os.path.join(S, "evid/data/sports_evidence")
OUT = os.path.join(os.getcwd(), "analysis/l5/sports/counterfactual_20261202")
CFG = dict(DA.TREND_DEFAULTS)
AVG_R, AVG_AGE, LAT = 0.01, 5.0, 0.5       # PMUS_BEST_BID_ACQ_AVGDOWN_EDGE / _MAX_AGE_S; cancel latency
FAIR_MAX_AGE = 15.0                          # PMUS_LIVE_FAIR_MAX_AGE_S (sharp odds older -> not a fair)


def ts(x):
    if x in (None, ""):
        return None
    x = x.replace("Z", "+00:00")
    if "." in x:
        a, b = x.split(".", 1)
        dg = "".join(ch for ch in b if ch.isdigit())
        x = a + "." + dg[:6] + b[len(dg):]
    return datetime.datetime.fromisoformat(x).timestamp()


def f(x):
    try:
        return None if x in (None, "") else float(x)
    except Exception:
        return None


# ------------------------------------------------------------ series
FAIR = collections.defaultdict(list)   # slug -> [(t, fair_yes, age_s, src)]
BOOK = collections.defaultdict(list)   # slug -> [(t, mid_yes)]
DISAGREE = collections.Counter()       # campaign -> live_fair_disagree refusals
PROG = {}                              # slug -> (period, pool)
SHARE_RANK = []                        # (camp, t, first[...])
SELECTED = []                          # (camp, t, slug)
REWARD_RANK = {}                       # slug -> period
LF_ALL = collections.defaultdict(list) # slug -> times of every LIVE_FAIR line (ok or not)
LF_OK = collections.defaultdict(list)  # slug -> [(t, ok, why)]
BBQ_MIN = {}                           # slug -> min ladder level (ticks behind) of the last BEST_BID_QUOTE
CANCEL_AGE = collections.defaultdict(list)  # slug -> [(t, intl fair_age_s, fair_mid_yes)] every RN1_CANCEL


def note_event(e, camp):
    k, slug, t = e.get("kind"), e.get("slug"), ts(e.get("t"))
    if t is None:
        return
    if k == "LIVE_FAIR" and slug:
        LF_ALL[slug].append(t)
        LF_OK[slug].append((t, bool(e.get("ok") and e.get("p")), str(e.get("why"))))
        if e.get("ok") and e.get("p"):
            src = (e.get("source") or "").split(":")[-1]
            age = ((e.get("by_source") or {}).get(src) or {}).get("age_s")
            FAIR[slug].append((t, float(e["p"]), float(age or 0), "LIVE_FAIR"))
        elif "disagree" in str(e.get("why")):
            DISAGREE[camp] += 1
    elif k == "BEST_BID_QUOTE" and slug:
        if e.get("levels"):
            BBQ_MIN[slug] = min(e["levels"])
        fp = (e.get("acq") or {}).get("fair_p")
        if fp:
            FAIR[slug].append((t, float(fp), None, "BBQ"))
        if e.get("bid") and e.get("ask"):
            BOOK[slug].append((t, (float(e["bid"]) + float(e["ask"])) / 2))
    elif k == "RN1_CANCEL" and slug and e.get("fair_mid") is not None and \
            e.get("fair_age_s") is not None and str(e.get("fair_source", "")).startswith("intl"):
        CANCEL_AGE[slug].append((t, float(e["fair_age_s"]), float(e["fair_mid"])))
    if k == "RN1_CANCEL" and slug and e.get("fair_mid") is not None and \
            float(e.get("fair_age_s") or 99) <= FAIR_MAX_AGE:
        FAIR[slug].append((t, float(e["fair_mid"]), float(e["fair_age_s"]), "RN1_CANCEL"))
    elif k == "SHARP_SHADOW" and slug:
        if e.get("fair_yes") and float(e.get("odds_age_s") or 1e9) <= FAIR_MAX_AGE:
            FAIR[slug].append((t, float(e["fair_yes"]), float(e["odds_age_s"]), "SHARP"))
        if e.get("bid") and e.get("ask"):
            BOOK[slug].append((t, (float(e["bid"]) + float(e["ask"])) / 2))
    elif k == "jump_pause" and slug and e.get("new"):
        BOOK[slug].append((t, (float(e["new"]["bid"]) + float(e["new"]["ask"])) / 2))
    elif k == "FILL_MARKOUT" and slug:
        bb = e.get("book_before") or {}
        if bb.get("bid") is not None and bb.get("ask") is not None:
            BOOK[slug].append((t - float(bb.get("age_s") or 0), (bb["bid"] + bb["ask"]) / 2))
        if e.get("fair_before") is not None:
            sf = float(e["px"]) + float(e["fair_before"])
            FAIR[slug].append((t, sf if e["side"] == "YES" else 1 - sf, None, "FILL_MARKOUT"))
    elif k == "reward_program" and slug:
        PROG[slug] = (e.get("period"), e.get("pool"))
    elif k == "RN1_REWARD_RANK":
        for r in e.get("first") or ():
            REWARD_RANK[r["slug"]] = r.get("period")
    elif k == "RN1_SHARE_RANK":
        SHARE_RANK.append((camp, t, e.get("first") or []))
    elif k in ("SELECTED", "RESELECTED") and slug:
        SELECTED.append((camp, t, slug))


CAMPS = sorted(glob.glob(EV + "/campaigns/*"))
settle, fills, orders = {}, [], []
for d in CAMPS:
    camp = os.path.basename(d)[:3]
    for r in csv.DictReader(open(d + "/markets.csv")):
        if r["settle_px_yes"] not in ("", None):
            settle[r["slug"]] = float(r["settle_px_yes"])
    for r in csv.DictReader(open(d + "/fills.csv")):
        fills.append(dict(camp=camp, t=ts(r["t"]), slug=r["slug"], side=r["side"],
                          px=float(r["px"]), qty=float(r["qty"]), stage=r["stage"],
                          ot=ts(r["order_t"]), oid=r["order_hash"],
                          tb=f(r["ticks_behind_best_bid"]),
                          mk30=f(r["markout_30s"]), mk300=f(r["markout_300s"]),
                          fair_before=f(r["fair_before"])))
    for r in csv.DictReader(open(d + "/orders.csv")):
        orders.append(dict(camp=camp, t=ts(r["t"]), slug=r["slug"], side=r["side"],
                           px=float(r["px"]), qty=float(r["qty"]), stage=r["stage"],
                           oid=r["order_hash"], tb=f(r["ticks_behind_best_bid"]),
                           end=ts(r["close_t"]) or ts(r["first_fill_t"]),
                           filled=float(r["filled_qty"] or 0),
                           inwin=r["in_campaign_window"] == "True"))
    with gzip.open(d + "/events.jsonl.gz", "rt") as fh:
        for l in fh:
            note_event(json.loads(l), camp)
    bp = d + "/books.jsonl.gz"
    if os.path.exists(bp):
        with gzip.open(bp, "rt") as fh:
            for l in fh:
                b = json.loads(l); t = ts(b["t"])
                if b.get("us_bid") and b.get("us_ask"):
                    BOOK[b["slug"]].append((t, (b["us_bid"] + b["us_ask"]) / 2))
                if b.get("intl_bid") and b.get("intl_ask") and b.get("t_intl"):
                    FAIR[b["slug"]].append((t, (b["intl_bid"] + b["intl_ask"]) / 2,
                                            max(0.0, t - ts(b["t_intl"])), "INTL_BOOK"))

# d01 IND-CLE (2 Dec): Railway extract (events) + FILL / FILL_MARKOUT lines
IC = "aec-nba-ind-cle-2026-12-01"
icp = os.path.join(OUT, "indcle_events_20261202.jsonl.gz")   # Railway get-logs extract, slug-filtered
ic_orders = {}
if os.path.exists(icp):
    for l in gzip.open(icp, "rt"):
        e = json.loads(l)
        note_event(e, "d01")
        if e["kind"] == "ORDER":
            ic_orders[e["order_id"]] = e
mk = {}; icf = []
for l in open(os.path.join(S, "asel/indcle.jsonl")):
    e = json.loads(l)
    if e["kind"] == "FILL_MARKOUT":
        mk[e["order_id"]] = e
    else:
        icf.append(e)
for e in icf:
    m = mk.get(e["order_id"], {}); h = m.get("h") or {}; o = ic_orders.get(e["order_id"])
    fills.append(dict(camp="d01", t=ts(e["t"]), slug=IC, side=e["side"], px=float(e["px"]),
                      qty=float(e["qty"]), stage=(o or {}).get("stage", ""),
                      ot=ts(o["t"]) if o else None, oid=e["order_id"],
                      tb=(o or {}).get("ticks_behind_best_bid"),
                      mk30=(h.get("30") or {}).get("markout"), mk300=(h.get("300") or {}).get("markout"),
                      fair_before=m.get("fair_before")))
    if m.get("fair_before") is not None:
        sf = float(e["px"]) + float(m["fair_before"])
        FAIR[IC].append((ts(e["t"]), 1 - sf if e["side"] == "NO" else sf, None, "FILL_MARKOUT"))
for oid, o in ic_orders.items():
    orders.append(dict(camp="d01", t=ts(o["t"]), slug=IC, side=o["side"], px=float(o["px"]),
                       qty=float(o["qty"]), stage=o["stage"], oid=oid,
                       tb=o.get("ticks_behind_best_bid"), end=None, filled=0.0, inwin=True))
settle[IC] = 1.0
settle["aec-nba-min-por-2026-12-01"] = 1.0   # YES won (SETTLEMENT_RECORDED)
for k in FAIR:
    FAIR[k].sort()
for k in BOOK:
    BOOK[k].sort()
for k in LF_ALL:
    LF_ALL[k].sort()

# de-duplicate fills (campaign fetch windows overlap a little), as build.py
seen, F = set(), []
for r in sorted(fills, key=lambda r: r["t"]):
    key = (r["slug"], r["side"], r["px"], r["qty"], round(r["t"], 0))
    if key in seen:
        continue
    seen.add(key); F.append(r)


# ------------------------------------------------------------ rules
def hist(slug, t):
    """[(t, fair_yes, mid_yes)] known at t (engine history is denser; this is
    the logged subset)."""
    lo = t - max(CFG["window_s"], CFG["stable_s"]) - 30
    fr = [(x[0], str(x[1]), None) for x in FAIR.get(slug, ()) if lo <= x[0] <= t]
    bk = [(x[0], None, str(round(x[1], 6))) for x in BOOK.get(slug, ()) if lo <= x[0] <= t]
    return sorted(fr + bk, key=lambda x: x[0])


def trend(slug, side, t):
    return DA.trend_state(hist(slug, t), side, t, CFG)


def fresh_fair(slug, t):
    """latest fair sample whose age at t is <= AVG_AGE (sample age + time since)."""
    best = None
    for x in FAIR.get(slug, ()):
        if x[0] > t:
            break
        if x[3] == "FILL_MARKOUT":      # logged after the fill; not decision-time information
            continue
        age = (t - x[0]) + (x[2] or 0.0)
        if age <= AVG_AGE:
            best = (x[1], age, x[3])
    return best


def bracket_fair(slug, t, side, px):
    """No sample within 5 s: the logged samples just before and just after
    the decision (each within 40 s) both give the same verdict -> that
    verdict (labelled 'bracketed'); else None."""
    xs = [x for x in FAIR.get(slug, ()) if x[3] != "FILL_MARKOUT"]
    pre = [x for x in xs if t - 40 <= x[0] <= t]
    post = [x for x in xs if t < x[0] <= t + 40]
    if not pre or not post:
        return None
    a = side_fair(pre[-1][1], side) - px >= AVG_R - 1e-9
    b = side_fair(post[0][1], side) - px >= AVG_R - 1e-9
    if a != b:
        return None
    return a, round(side_fair(pre[-1][1], side) - px, 4), round(side_fair(post[0][1], side) - px, 4)


def engine_unknown(slug, t):
    """True when the logged LIVE_FAIR cadence (one line per ~33 s while the
    market is stepped) shows the market had been stepped for < 27 s before
    t, so the engine's own per-pass history could not span 60 s either
    (27 + 33 < 60): trend 'unknown', which never blocks."""
    ls = [x for x in LF_ALL.get(slug, ()) if x <= t]
    if not ls or t - ls[-1] > 40:
        return True if ls or LF_ALL.get(slug) else None
    start = ls[-1]
    for x in reversed(ls[:-1]):
        if start - x > 40:
            break
        start = x
    return t - start < 27


def side_fair(fy, side):
    return fy if side == "YES" else 1 - fy


def gates(r, role, avgdown):
    """-> (decision, reason, detail). decision in KEPT / AVOIDED / UNEVALUABLE."""
    if role == "hedge":
        return "KEPT", "hedge:pairing_exempt", {}
    if r["ot"] is None:
        return "UNEVALUABLE", "no_order_time", {}
    st = trend(r["slug"], r["side"], r["ot"])
    det = {"trend": st["state"], "fair_d": st["fair_d"], "book_d": st["book_d"]}
    if st["block"]:
        return "AVOIDED", "trend_at_placement:" + st["state"], det
    # re-check every logged sample while it rested (engine re-checks every pass / intl event)
    ts_ = sorted({x[0] for x in FAIR.get(r["slug"], ()) if r["ot"] < x[0] <= r["t"] - LAT} |
                 {x[0] for x in BOOK.get(r["slug"], ()) if r["ot"] < x[0] <= r["t"] - LAT})
    for t in ts_:
        s2 = trend(r["slug"], r["side"], t)
        if s2["block"]:
            det["cancel_t"] = round(r["t"] - t, 1)
            return "AVOIDED", "trend_while_resting:" + s2["state"], det
    miss = []
    if avgdown:
        ff = fresh_fair(r["slug"], r["ot"])
        bf = None if ff is not None else bracket_fair(r["slug"], r["ot"], r["side"], r["px"])
        ca = None
        if ff is None:
            # intl top age at the decision, back-dated from the next RN1_CANCEL
            # whose logged intl fair age spans the decision (same intl sample)
            for x in sorted(CANCEL_AGE.get(r["slug"], ())):
                if r["ot"] < x[0] <= r["ot"] + 60 and x[1] >= x[0] - r["ot"]:
                    ca = (x[1] - (x[0] - r["ot"]), x[2]); break
        if ff is None and ca is not None and ca[0] > AVG_AGE:
            det.update(avg_age=round(ca[0], 1), avg_src="RN1_CANCEL_backdated")
            return "AVOIDED", "avgdown_stale_fair", det
        if ff is None and ca is not None:
            ff = (ca[1], ca[0], "RN1_CANCEL_backdated")
        if ff is None and bf is not None:
            det.update(avg_net=bf[1], avg_net_after=bf[2], avg_src="bracketed")
            if not bf[0]:
                return "AVOIDED", "avgdown_edge(bracketed)", det
        elif ff is None:
            miss.append("avgdown:no_fair_logged_within_5s_of_decision")
        else:
            net = side_fair(ff[0], r["side"]) - r["px"]
            det.update(avg_net=round(net, 4), avg_age=round(ff[1], 2), avg_src=ff[2])
            if net < AVG_R - 1e-9:
                return "AVOIDED", "avgdown_edge", det
    # intl re-check of the resting bid on a fresh fair (mid fair, maker fee 0, AS 0, min edge 0)
    for x in FAIR.get(r["slug"], ()):
        if r["ot"] < x[0] <= r["t"] - LAT and x[3] != "FILL_MARKOUT" and (x[2] or 0) <= AVG_AGE:
            if side_fair(x[1], r["side"]) - r["px"] < -1e-9:
                det["recheck_t"] = round(r["t"] - x[0], 1)
                return "AVOIDED", "intl_recheck_net<0", det
    lf = [x for x in LF_OK.get(r["slug"], ()) if r["ot"] - 40 <= x[0] <= r["ot"]]
    if st["state"] == "unknown" and lf and not any(x[1] for x in lf):
        # the live fair was refused/absent at the decision: the favourite-simple
        # admission (bb_no_fair) would not have placed it -- reported apart,
        # not counted as avoided (it is the profile's admission, not a new gate)
        miss.append("no_live_fair_at_decision(%s)" % lf[-1][2][:30])
        det["trend"] = "no_fair"
    elif st["state"] == "unknown":
        eu = engine_unknown(r["slug"], r["ot"])
        if eu is None:
            miss.append("trend:no_fair_series_logged")
        elif eu:
            det["trend"] = "unknown(engine)"
        else:
            miss.append("trend:fair_history<60s_in_logs")
    if miss:
        return "UNEVALUABLE", ";".join(miss), det
    return "KEPT", "trend:" + det["trend"], det


# ------------------------------------------------------------ d02 MIN-POR (existing replay)
def minpor():
    os.environ.setdefault("MINPOR_SCRIPTS", os.path.join(S, "minpor/scripts"))
    sys.path.insert(0, os.path.join(os.getcwd(), "analysis/l5/sports/minpor_trend"))
    with contextlib.redirect_stdout(io.StringIO()):
        import minpor_trend_replay as MT
    cls = MT.classify(MT.CFG)
    act = MT.run(cls, "actual")
    new = MT.run(cls, "trend", avg_R=D("0.01"))
    tr = MT.run(cls, "trend")
    kept = collections.defaultdict(D)
    for oid, s, px, q in new["fl"]:
        kept[oid] += q
    mkd = {}
    DISAGREE["d02"] = 0
    for l in open(os.path.join(S, "minpor/raw.jsonl")):
        m = json.loads(l)["message"]
        if m.startswith("PMUS_TWO_SIDED "):
            e = json.loads(m[15:])
            if e["kind"] == "FILL_MARKOUT":
                mkd[e["order_id"]] = e
            elif e["kind"] == "LIVE_FAIR" and not e.get("ok") and "disagree" in str(e.get("why")):
                DISAGREE["d02"] += 1
    if not any(o["camp"] == "d02" for o in orders):
        for oid, o in MT.OL:
            orders.append(dict(camp="d02", t=o["t"], slug="aec-nba-min-por-2026-12-01", side=o["side"],
                               px=float(o["px"]), qty=float(o["qty"]), stage=o["stage"], oid=oid,
                               tb=None if o.get("tb") is None else float(o["tb"]), end=None,
                               filled=float(o["fill"]["qty"]) if "fill" in o else 0.0, inwin=True))
    out = []
    for oid, s, px, q in act["fl"]:
        o = MT.ORD[oid]; c = cls[oid]; m = mkd.get(oid, {}); h = m.get("h") or {}
        kq = kept.get(oid, D(0))
        why = "hedge:pairing_exempt" if o["hedge"] else "trend:" + c["state"]
        if kq == 0:
            if o["hedge"]:
                why = "hedge_cap:nothing_to_pair"
            elif c["block"]:
                why = "trend_at_placement:" + c["state"]
            elif c["cancel_t"]:
                why = "trend_while_resting"
            else:
                why = "avgdown_gate"
        dec = "KEPT" if kq >= q else ("AVOIDED" if kq == 0 else "PARTIAL")
        if dec == "PARTIAL":
            why = "hedge_cap:counterfactual_unpaired"
        out.append(dict(camp="d02", t=o["fill"]["_t"], slug="aec-nba-min-por-2026-12-01",
                        side=s, px=float(px), qty=float(q), kept_qty=float(min(kq, q)),
                        stage=o["stage"], oid=oid, ot=o["t"], tb=None if o.get("tb") is None else float(o["tb"]),
                        mk30=(h.get("30") or {}).get("markout"),
                        mk300=(h.get("300") or {}).get("markout"),
                        fair_before=m.get("fair_before"), decision=dec, reason=why,
                        role="hedge" if o["hedge"] else None, detail={"trend": c["state"]}))
    return out, dict(actual=float(act["total"]), new=float(new["total"]),
                     trend_only=float(tr["total"]), fills_new=new["fills"])


# ------------------------------------------------------------ classify + simulate
def run_market(rows, alloc_cut=False):
    pos = {"YES": 0.0, "NO": 0.0}; npos = {"YES": 0.0, "NO": 0.0}
    for r in rows:
        s = r["side"]; o = "NO" if s == "YES" else "YES"
        if r["camp"] != "d02":
            mine, oth = pos[s], pos[o]
            avg = r.get("_c", {}).get(s)
            if mine < 1e-9 and oth < 1e-9:
                role = "opening"
            elif mine < oth - 1e-9:
                role = "hedge"
            elif abs(mine - oth) < 1e-9:
                role = "reopen"
            elif r["px"] < pos.get(s + "_cost", 0) / mine - 1e-9:
                role = "avg_down"
            else:
                role = "add_at_or_above_avg"
            r["role"] = role
            dec, why, det = gates(r, role, role == "avg_down")
            if alloc_cut and dec != "AVOIDED" and role != "hedge" and r.get("deeper"):
                dec, why = "AVOIDED", "alloc_depth_cut(level>0)"
            r["decision"], r["reason"], r["detail"] = dec, why, det
            # new-brain quantity: avoided -> 0; hedge capped at counterfactual unpaired
            kq = 0.0 if dec == "AVOIDED" else r["qty"]
            if role == "hedge":
                kq = min(kq, max(0.0, npos[o] - npos[s]))
                if kq < r["qty"] - 1e-9:
                    r["decision"] = "AVOIDED" if kq < 1e-9 else "PARTIAL"
                    r["reason"] = "hedge_cap:counterfactual_unpaired"
            r["kept_qty"] = kq
        else:
            r["role"] = r["role"] or ("opening" if pos[s] + pos[o] < 1e-9 else "add")
        pos[s] += r["qty"]; pos[s + "_cost"] = pos.get(s + "_cost", 0) + r["qty"] * r["px"]
        npos[s] += r["kept_qty"]
        sp = settle.get(r["slug"])
        pay = None if sp is None else (sp if s == "YES" else 1 - sp)
        r["settled_old"] = None if pay is None else r["qty"] * (pay - r["px"])
        r["settled_new"] = None if pay is None else r["kept_qty"] * (pay - r["px"])
    y, n = pos["YES"], pos["NO"]
    res = "YES" if y > n + 1e-9 else "NO" if n > y + 1e-9 else None
    for r in rows:
        r["residual_side"] = r["side"] == res


LADDER_CAMPS = ("c13", "c14", "d01", "d02")   # best-bid ladder (_bb_ladder_plan) campaigns


def has_programme(slug):
    if slug in PROG or slug in REWARD_RANK:
        return True
    # NBA live programme nba_regular_moneyline_live_20261125 (REWARD_LEDGER 1-2 Dec)
    return slug.startswith("aec-nba-") and slug[-10:] >= "2026-11-25"


def deeper_flags(allrows):
    """PMUS_REWARD_ADJ_ALLOC level_count: in a paying-programme market whose
    trading edge is not known >= 0 and whose payout group is below the $1
    floor, the ladder keeps level 0 only. An order is 'deeper' when it sits
    more ticks behind the best bid than the ladder's first level (min of the
    logged BEST_BID_QUOTE levels; MIN-POR offset 1)."""
    for r in allrows:
        lv0 = BBQ_MIN.get(r["slug"], 1 if r["camp"] == "d02" else None)
        r["deeper"] = (r["camp"] in LADDER_CAMPS and lv0 is not None and r.get("tb") is not None
                       and float(r["tb"]) > lv0 + 1e-9 and has_programme(r["slug"]))


def classify_all(alloc_cut=False):
    rows = [dict(r) for r in F]
    deeper_flags(rows)
    bym = collections.defaultdict(list)
    for r in rows:
        bym[r["slug"]].append(r)
    for slug, rs in bym.items():
        run_market(sorted(rs, key=lambda r: r["t"]), alloc_cut)
    mp, mpsum = minpor()
    deeper_flags(mp)
    if alloc_cut:          # level-0-only ladder on MIN-POR; hedges re-capped
        npos = {"YES": 0.0, "NO": 0.0}
        for r in sorted(mp, key=lambda r: r["t"]):
            s_ = r["side"]; o_ = "NO" if s_ == "YES" else "YES"
            if r["role"] != "hedge" and r["deeper"] and r["kept_qty"] > 0:
                r["kept_qty"], r["decision"], r["reason"] = 0.0, "AVOIDED", "alloc_depth_cut(level>0)"
            if r["role"] == "hedge":
                k = min(r["kept_qty"], max(0.0, npos[o_] - npos[s_]))
                if k < r["kept_qty"] - 1e-9:
                    r["kept_qty"] = k
                    r["decision"] = "AVOIDED" if k < 1e-9 else "PARTIAL"
                    r["reason"] = "hedge_cap:counterfactual_unpaired"
            npos[s_] += r["kept_qty"]
    run_market(mp)
    return rows + mp, mpsum


# ------------------------------------------------------------ summaries
def summ(rs, qty_key="qty"):
    q = sum(r[qty_key] for r in rs)
    s = sum(r["settled_old"] / r["qty"] * r[qty_key] for r in rs if r["settled_old"] is not None)
    m30 = [(r["mk30"], r[qty_key]) for r in rs if r["mk30"] is not None]
    m300 = [(r["mk300"], r[qty_key]) for r in rs if r["mk300"] is not None]
    return dict(n=len(rs), contracts=round(q, 3), settled=round(s, 4),
                mk30_usd=round(sum(a * b for a, b in m30), 4), n_mk30=len(m30),
                mk300_usd=round(sum(a * b for a, b in m300), 4), n_mk300=len(m300),
                mk30_pc=round(sum(a * b for a, b in m30) / sum(b for a, b in m30), 4) if m30 and sum(b for a, b in m30) else None,
                mk300_pc=round(sum(a * b for a, b in m300) / sum(b for a, b in m300), 4) if m300 and sum(b for a, b in m300) else None,
                settled_pc=round(s / q, 4) if q else None,
                resid_share=round(sum(1 for r in rs if r["residual_side"]) / len(rs), 3) if rs else None)


def avoided_part(r):
    """the avoided slice of a fill (qty - kept)."""
    a = dict(r); a["aq"] = r["qty"] - r["kept_qty"]
    return a


def bootstrap(rows, nb=10000, seed=7):
    bym = collections.defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        if r["settled_old"] is None:
            continue
        bym[r["slug"]][0] += r["settled_old"]; bym[r["slug"]][1] += r["settled_new"]
    ds = [v[1] - v[0] for v in bym.values()]
    if len(ds) < 3:
        return dict(markets=len(ds), diff=round(sum(ds), 4), ci90=None)
    rnd = random.Random(seed); bs = []
    for _ in range(nb):
        bs.append(sum(rnd.choice(ds) for _ in ds))
    bs.sort()
    return dict(markets=len(ds), diff=round(sum(ds), 4),
                ci90=[round(bs[int(0.05 * nb)], 3), round(bs[int(0.95 * nb)], 3)])


def market_pnl(rows):
    """pair / residual split per market, old and new (settled)."""
    out = {}
    bym = collections.defaultdict(list)
    for r in rows:
        bym[r["slug"]].append(r)
    for slug, rs in bym.items():
        sp = settle.get(slug)
        if sp is None:
            continue
        res = {}
        for key in ("qty", "kept_qty"):
            Y = sum(r[key] for r in rs if r["side"] == "YES"); N = sum(r[key] for r in rs if r["side"] == "NO")
            cY = sum(r[key] * r["px"] for r in rs if r["side"] == "YES"); cN = sum(r[key] * r["px"] for r in rs if r["side"] == "NO")
            m = min(Y, N)
            pair = m * (1 - (cY / Y if Y else 0) - (cN / N if N else 0)) if m > 0 else 0.0
            tot = Y * sp + N * (1 - sp) - cY - cN
            res[key] = dict(total=tot, pair=pair, resid=tot - pair, cost=cY + cN, unpaired=abs(Y - N))
        out[slug] = res
    return out


# ------------------------------------------------------------ selection (ranking) replay
def selection_replay(cal=0.43, uptime=None):
    """Every logged RN1_SHARE_RANK pass: rebuild pmus_reward_adjusted rows from
    the logged per-candidate modelled reward (usd_per_hour of our own quote,
    pre-correction scorer) and capital, apply the verified $1 floor
    (account x UTC day) and RWA.rank. Only the first 4 candidates per pass
    are logged; others keep their order (unranked = not promotable)."""
    up = RWA.UPTIME_ASSUMED if uptime is None else uptime
    res = collections.Counter(); changed = []
    held_now = {}
    sel = sorted(SELECTED, key=lambda x: x[1])
    for camp, t, first in SHARE_RANK:
        held = {s for c, tt, s in sel if c == camp and t - 3 * 3600 <= tt <= t}
        rows = {}
        scored = []
        day = datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%d")
        for i, c in enumerate(first):
            slug = c["slug"]; scored.append((None, None, slug))
            uh = c.get("usd_per_hour"); cap = f(c.get("capital_usd"))
            if uh is None or not cap:
                rows[slug] = {"slug": slug, "status": "no_estimate"}
                continue
            qty = cap / 0.97                        # capital = qty x (yes + no), pair cap 0.97
            model = float(uh) * up * cal
            risk = RWA.FILLS_PER_CONTRACT_H_ASSUMED * 2 * qty * RWA.ADVERSE_TICKS_ASSUMED * 0.01
            rows[slug] = {"slug": slug, "status": "ok", "group": "acct|" + day,
                          "reward_model_usd_h": model, "projected_usd": model * RWA.HORIZON_H,
                          "risk_usd_h": risk, "capital_usd": cap,
                          "trade_edge_usd_per_contract": None}
        RWA.apply_floor(rows, list(held & set(rows)))
        out = RWA.rank(scored, rows)
        res["passes"] += 1
        res["rows_ok"] += sum(1 for r in rows.values() if r.get("status") == "ok")
        res["floor_ok"] += sum(1 for r in rows.values() if r.get("floor_ok"))
        pro = sum(1 for r in rows.values() if RWA.promotable(r))
        res["promotable"] += pro
        if [x[2] for x in out] != [x[2] for x in scored]:
            res["order_changed"] += 1
            changed.append((camp, t, [x[2] for x in scored][:2], [x[2] for x in out][:2]))
    return dict(res), changed[:10]


# ------------------------------------------------------------ rewards (venue rows scaled)
def rewards(rows_new_resting):
    rr = list(csv.DictReader(open(os.path.join(
        os.getcwd(), "analysis/l5/sports/reward_grouping_20261202/rows_116.csv"))))
    by = collections.defaultdict(list)
    for r in rr:
        by[r["utc_period_end_group"]].append(r)
    old_paid = sum(float(r["reward_usd"]) for r in rr if r["status"] == "PAID")
    new_rows = []
    for r in rr:
        sc = rows_new_resting.get(r["marketSlug"], 1.0)
        new_rows.append(dict(r, new_usd=float(r["reward_usd"]) * sc, scale=sc))
    g = collections.defaultdict(float)
    for r in new_rows:
        if r["status"] in ("PAID", "SKIPPED") and r["utc_period_end_group"]:
            g[r["utc_period_end_group"]] += r["new_usd"]
    new_paid = sum(r["new_usd"] for r in new_rows if r["status"] in ("PAID", "SKIPPED")
                   and r["utc_period_end_group"] and g[r["utc_period_end_group"]] + 1e-9 >= 1.0)
    touched = [r for r in new_rows if abs(r["scale"] - 1) > 1e-9]
    scope = {o["slug"] for o in orders}
    ins = [r for r in new_rows if r["marketSlug"] in scope]
    days = {r["utc_period_end_group"] for r in ins}
    return dict(old_paid_all_116=round(old_paid, 2), new_paid_modeled_all_116=round(new_paid, 2),
                in_scope_rows=len(ins),
                in_scope_old_paid=round(sum(float(r["reward_usd"]) for r in ins if r["status"] == "PAID"), 2),
                in_scope_old_skipped=round(sum(float(r["reward_usd"]) for r in ins if r["status"] == "SKIPPED"), 2),
                in_scope_old_pending=round(sum(float(r["reward_usd"]) for r in ins if r["status"] == "PENDING"), 2),
                in_scope_days_paid_old=sorted(d for d in days if d and sum(float(x["reward_usd"]) for x in new_rows if x["utc_period_end_group"] == d and x["status"] in ("PAID", "SKIPPED")) + 1e-9 >= 1.0),
                in_scope_days_paid_new=sorted(d for d in days if d and g[d] + 1e-9 >= 1.0),
                rows_rescaled=len(touched),
                rows_detail=[(r["marketSlug"], r["utc_period_end_group"], r["status"],
                              r["reward_usd"], round(r["scale"], 3)) for r in touched])


def resting_scale(rows_cls, alloc=False):
    """per market: new / old resting contract-seconds of orders with a known
    end (c13, c14). Orders the trend gate refuses at placement rest 0 s; a
    cancel while resting truncates."""
    agg = collections.defaultdict(lambda: [0.0, 0.0])
    for o in orders:
        if o["end"] is None or o["end"] <= o["t"] or o["camp"] not in ("c13", "c14"):
            continue
        dur = o["end"] - o["t"]
        agg[o["slug"]][0] += o["qty"] * dur
        # hedge status unknown for unfilled orders: apply the trend gate to stage rn1_open/extend only
        if o["stage"] in ("two_sided_complete",):
            agg[o["slug"]][1] += o["qty"] * dur; continue
        st = trend(o["slug"], o["side"], o["t"])
        if st["block"]:
            continue
        lv0 = BBQ_MIN.get(o["slug"])
        if alloc and lv0 is not None and o["tb"] is not None and o["tb"] > lv0 and has_programme(o["slug"]):
            continue
        end = o["end"]
        for x in sorted({y[0] for y in FAIR.get(o["slug"], ()) if o["t"] < y[0] < o["end"]}):
            if trend(o["slug"], o["side"], x)["block"]:
                end = x + LAT; break
        agg[o["slug"]][1] += o["qty"] * (end - o["t"])
    return {k: (v[1] / v[0] if v[0] > 0 else 1.0) for k, v in agg.items()}, agg


# ------------------------------------------------------------ MODELED additions
def kalshi_stale_modeled(rows):
    """PMUS_LIVE_FAIR_KALSHI_STALE_S: live_fair_disagree refusals become
    quoting passes. MODELED: each refusal ~ one 5.5 s step of one clip at
    the observed fill rate (filled contracts per order) and the observed
    settled $ per contract of the campaign's non-hedge fills."""
    out = {}
    for camp, n in DISAGREE.items():
        cf = [r for r in rows if r["camp"] == camp and r["role"] != "hedge"]
        os_ = [o for o in orders if o["camp"] == camp]
        if not cf or not os_:
            out[camp] = dict(refusals=n, modeled_fills=None); continue
        fr = sum(r["qty"] for r in cf) / sum(o["qty"] for o in os_)
        pc = sum(r["settled_old"] for r in cf) / sum(r["qty"] for r in cf)
        clip = sum(o["qty"] for o in os_) / len(os_)
        q = n * clip * fr
        out[camp] = dict(refusals=n, modeled_contracts=round(q, 2),
                         modeled_settled=round(q * pc, 3), basis="fills/contract-ordered %.3f x settled/contract %.3f" % (fr, pc))
    return out


def fmt(x):
    return "-" if x is None else ("%+.3f" % x if isinstance(x, float) else str(x))


if __name__ == "__main__":
    rows, mp = classify_all()
    rows_alloc, _ = classify_all(alloc_cut=True)
    camps = sorted({r["camp"] for r in rows})
    out = {"minpor_replay": mp, "per_campaign": {}, "total": {}}
    lines = []
    P = lines.append
    P("## Per campaign (no invention): fills by decision; settled P&L old vs new\n")
    P("| camp | fills | KEPT | AVOIDED (+partial) | UNEVAL | avoided contracts | avoided settled $ | avoided mk30 $ | avoided mk300 $ | avoided good fills (settled>0) | settled old | settled new | delta | delta CI90 (markets) |")
    P("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    tot_rows = []
    for c in camps + ["ALL"]:
        rs = rows if c == "ALL" else [r for r in rows if r["camp"] == c]
        av = [avoided_part(r) for r in rs if r["kept_qty"] < r["qty"] - 1e-9]
        sa = summ([dict(a, q2=a["aq"]) for a in av], "q2") if av else summ([], "qty")
        old = sum(r["settled_old"] for r in rs); new = sum(r["settled_new"] for r in rs)
        bs = bootstrap(rs)
        good = [a for a in av if a["settled_old"] > 0]
        cnt = collections.Counter(r["decision"] for r in rs)
        d = dict(fills=len(rs), kept=cnt["KEPT"], avoided=cnt["AVOIDED"], partial=cnt["PARTIAL"],
                 uneval=cnt["UNEVALUABLE"], avoided_summary=sa, good_avoided=len(good),
                 good_avoided_settled=round(sum(a["settled_old"] / a["qty"] * a["aq"] for a in good), 4),
                 settled_old=round(old, 4), settled_new=round(new, 4), boot=bs)
        out["per_campaign"][c] = d
        P("| %s | %d | %d | %d (+%d) | %d | %.2f | %+.2f | %+.3f | %+.3f | %d (%+.2f) | %+.2f | %+.2f | %+.2f | %s |" % (
            c, len(rs), cnt["KEPT"], cnt["AVOIDED"], cnt["PARTIAL"], cnt["UNEVALUABLE"], sa["contracts"],
            sa["settled"], sa["mk30_usd"], sa["mk300_usd"], len(good), d["good_avoided_settled"],
            old, new, new - old, bs["ci90"]))
    P("")
    P("## Reasons\n")
    rc = collections.Counter((r["camp"], r["decision"], r["reason"].split(":")[0] if r["decision"] != "KEPT" else r["reason"]) for r in rows)
    P("| camp | decision | reason | fills |"); P("|---|---|---|---|")
    for (c, d_, w), n in sorted(rc.items()):
        P("| %s | %s | %s | %d |" % (c, d_, w, n))
    out["reasons"] = {"%s|%s|%s" % k: v for k, v in rc.items()}
    # quality: kept vs avoided vs all, evaluated fills only
    P("\n## Per-fill quality (contract-weighted)\n")
    P("| set | fills | contracts | settled $/contract | mk30 $/contract (n) | mk300 $/contract (n) | residual-side share |")
    P("|---|---|---|---|---|---|---|")
    sets = {
        "all historical": [dict(r, q2=r["qty"]) for r in rows],
        "new brain kept (kept qty)": [dict(r, q2=r["kept_qty"]) for r in rows if r["kept_qty"] > 0],
        "avoided slice": [dict(r, q2=r["qty"] - r["kept_qty"]) for r in rows if r["kept_qty"] < r["qty"] - 1e-9],
        "evaluated only: kept": [dict(r, q2=r["kept_qty"]) for r in rows if r["decision"] in ("KEPT",) and r["role"] != "hedge"],
        "evaluated only: avoided non-hedge": [dict(r, q2=r["qty"] - r["kept_qty"]) for r in rows if r["decision"] == "AVOIDED" and r["role"] != "hedge"],
        "UNEVALUABLE": [dict(r, q2=r["qty"]) for r in rows if r["decision"] == "UNEVALUABLE"],
    }
    out["quality"] = {}
    for k, rs in sets.items():
        sm = summ(rs, "q2"); out["quality"][k] = sm
        P("| %s | %d | %.2f | %s | %s (%d) | %s (%d) | %s |" % (k, sm["n"], sm["contracts"], fmt(sm["settled_pc"]),
          fmt(sm["mk30_pc"]), sm["n_mk30"], fmt(sm["mk300_pc"]), sm["n_mk300"], sm["resid_share"]))
    # same-side accumulation kept during genuine discounts / positive outcomes
    disc = [r for r in rows if r["role"] in ("avg_down", "add_at_or_above_avg") and r["decision"] == "KEPT"]
    out["kept_same_side_adds"] = dict(n=len(disc),
        states=collections.Counter(r["detail"].get("trend") for r in disc),
        settled=round(sum(r["settled_new"] for r in disc), 4),
        positive=sum(1 for r in disc if r["settled_old"] > 0))
    kept_pos = [r for r in rows if r["kept_qty"] > 0 and r["settled_old"] > 0]
    out["kept_positive"] = dict(n=len(kept_pos), settled=round(sum(r["settled_new"] for r in kept_pos), 4),
                                mk30_pos=sum(1 for r in rows if r["kept_qty"] > 0 and (r["mk30"] or 0) > 0))
    # pair / residual, inventory, throughput
    mpnl = market_pnl(rows)
    agg = collections.defaultdict(lambda: collections.defaultdict(float))
    for slug, v in mpnl.items():
        c = next(r["camp"] for r in rows if r["slug"] == slug)
        for k in ("qty", "kept_qty"):
            for kk, vv in v[k].items():
                agg[(c, k)][kk] += vv; agg[("ALL", k)][kk] += vv
    P("\n## Pair / residual / inventory (settled; old -> new)\n")
    P("| camp | pair old | pair new | residual old | residual new | inventory $ old | inventory $ new | settled per $ old | settled per $ new | unpaired contracts old | new |")
    P("|---|---|---|---|---|---|---|---|---|---|---|")
    out["pair_resid"] = {}
    for c in camps + ["ALL"]:
        o_, n_ = agg[(c, "qty")], agg[(c, "kept_qty")]
        out["pair_resid"][c] = dict(old=dict(o_), new=dict(n_))
        P("| %s | %+.3f | %+.3f | %+.3f | %+.3f | %.2f | %.2f | %s | %s | %.2f | %.2f |" % (
            c, o_["pair"], n_["pair"], o_["resid"], n_["resid"], o_["cost"], n_["cost"],
            fmt(o_["total"] / o_["cost"] if o_["cost"] else None), fmt(n_["total"] / n_["cost"] if n_["cost"] else None),
            o_["unpaired"], n_["unpaired"]))
    # campaign hours -> fills / active hour
    hours = {}
    for d in CAMPS:
        nm = os.path.basename(d)[4:]
        a, b = nm.split("-", 1)
        t0 = datetime.datetime.strptime(a, "%Y%m%dT%H%M")
        t1 = datetime.datetime.strptime(b, "%Y%m%dT%H%M") if "T" in b and len(b) > 4 else \
            datetime.datetime.strptime(a[:9] + b, "%Y%m%dT%H%M")
        hours[os.path.basename(d)[:3]] = (t1 - t0).total_seconds() / 3600
    hours["d01"] = 0.75; hours["d02"] = 1.85
    P("\n## Throughput (same windows; new brain re-deploys nothing measurable)\n")
    P("| camp | window h | fills/h old | fills/h new (kept, incl. partial) | contracts/h old | new |"); P("|---|---|---|---|---|---|")
    out["throughput"] = {}
    for c in camps:
        rs = [r for r in rows if r["camp"] == c]; h = hours.get(c)
        fo = len(rs) / h; fn = sum(1 for r in rs if r["kept_qty"] > 0) / h
        co = sum(r["qty"] for r in rs) / h; cn = sum(r["kept_qty"] for r in rs) / h
        out["throughput"][c] = dict(h=h, fills_h_old=fo, fills_h_new=fn, c_h_old=co, c_h_new=cn)
        P("| %s | %.2f | %.2f | %.2f | %.2f | %.2f |" % (c, h, fo, fn, co, cn))
    # resting capital-hours (c13, c14 where order ends are logged)
    sc, ragg = resting_scale(rows)
    rco = sum(v[0] for v in ragg.values()); rcn = sum(v[1] for v in ragg.values())
    out["resting_contract_h"] = dict(old=rco / 3600, new=rcn / 3600)
    # rewards
    out["rewards"] = rewards(sc)
    sca, ragga = resting_scale(rows, alloc=True)
    out["resting_contract_h_alloc"] = dict(old=sum(v[0] for v in ragga.values()) / 3600,
                                           new=sum(v[1] for v in ragga.values()) / 3600)
    out["rewards_alloc"] = rewards(sca)
    # allocation sensitivity
    out["alloc_sensitivity"] = {c: dict(settled_new=round(sum(r["settled_new"] for r in rows_alloc if r["camp"] == c), 4),
                                         avoided=sum(1 for r in rows_alloc if r["camp"] == c and r["decision"] in ("AVOIDED", "PARTIAL")))
                                for c in LADDER_CAMPS}
    out["alloc_sensitivity"]["ALL"] = dict(settled_new=round(sum(r["settled_new"] for r in rows_alloc), 4),
                                           boot=bootstrap(rows_alloc))
    out["quality_alloc"] = {
        "kept (kept qty)": summ([dict(r, q2=r["kept_qty"]) for r in rows_alloc if r["kept_qty"] > 0], "q2"),
        "avoided slice": summ([dict(r, q2=r["qty"] - r["kept_qty"]) for r in rows_alloc if r["kept_qty"] < r["qty"] - 1e-9], "q2"),
        "avoided by alloc depth cut": summ([dict(r, q2=r["qty"] - r["kept_qty"]) for r in rows_alloc if r["reason"].startswith("alloc")], "q2"),
        "ladder camps kept": summ([dict(r, q2=r["kept_qty"]) for r in rows_alloc if r["kept_qty"] > 0 and r["camp"] in LADDER_CAMPS], "q2"),
        "ladder camps all": summ([dict(r, q2=r["qty"]) for r in rows_alloc if r["camp"] in LADDER_CAMPS], "q2")}
    out["alloc_per_campaign"] = {c: dict(old=round(sum(r["settled_old"] for r in rows_alloc if r["camp"] == c), 4),
                                         new=round(sum(r["settled_new"] for r in rows_alloc if r["camp"] == c), 4),
                                         contracts_old=round(sum(r["qty"] for r in rows_alloc if r["camp"] == c), 2),
                                         contracts_new=round(sum(r["kept_qty"] for r in rows_alloc if r["camp"] == c), 2),
                                         boot=bootstrap([r for r in rows_alloc if r["camp"] == c]))
                                 for c in LADDER_CAMPS}
    # bounds: every UNEVALUABLE non-hedge fill avoided (hedge interactions ignored)
    un = [r for r in rows if r["decision"] == "UNEVALUABLE" and r["role"] != "hedge"]
    adds = [r for r in un if r["role"] in ("avg_down", "add_at_or_above_avg")]
    out["bounds"] = dict(uneval_nonhedge=len(un), uneval_nonhedge_settled=round(sum(r["settled_old"] for r in un), 3),
                         uneval_same_side_adds=len(adds), uneval_adds_settled=round(sum(r["settled_old"] for r in adds), 3),
                         by_camp={c: round(sum(r["settled_old"] for r in adds if r["camp"] == c), 3) for c in camps})
    # selection
    out["selection"], out["selection_changed_examples"] = selection_replay()
    out["selection_upper"], _ = selection_replay(cal=1.0, uptime=1.0)
    # modeled additions
    out["kalshi_stale_modeled"] = kalshi_stale_modeled(rows)
    disc_orders = 0; disc_list = collections.Counter()
    for o in orders:
        if o["stage"] in ("rn1_open", "rn1_extend") and o["inwin"]:
            st = trend(o["slug"], o["side"], o["t"])
            disc_list[st["state"]] += 1
    out["order_trend_states"] = dict(disc_list)
    # per-fill table
    with open(os.path.join(OUT, "fills_classified.csv"), "w") as fh:
        w = csv.writer(fh)
        w.writerow(["camp", "t", "slug", "side", "px", "qty", "kept_qty", "role", "stage", "decision", "reason",
                    "trend", "fair_d", "book_d", "avg_net", "mk30", "mk300", "settled_old", "settled_new", "residual_side", "deeper_level"])
        for r in sorted(rows, key=lambda r: r["t"]):
            dt = r.get("detail") or {}
            w.writerow([r["camp"], datetime.datetime.fromtimestamp(r["t"], datetime.timezone.utc).isoformat(), r["slug"], r["side"],
                        r["px"], r["qty"], round(r["kept_qty"], 4), r["role"], r["stage"], r["decision"], r["reason"],
                        dt.get("trend"), dt.get("fair_d"), dt.get("book_d"), dt.get("avg_net"), r["mk30"], r["mk300"],
                        None if r["settled_old"] is None else round(r["settled_old"], 4),
                        None if r["settled_new"] is None else round(r["settled_new"], 4), r["residual_side"], r.get("deeper")])
    json.dump(out, open(os.path.join(OUT, "result.json"), "w"), indent=1, default=str)
    txt = "\n".join(lines)
    txt += "\n\n## Other results (JSON excerpt)\n\n```\n" + json.dumps(
        {k: out[k] for k in ("minpor_replay", "kept_same_side_adds", "kept_positive", "resting_contract_h", "rewards",
                             "resting_contract_h_alloc", "rewards_alloc", "bounds", "quality_alloc", "alloc_per_campaign",
                             "alloc_sensitivity", "selection", "selection_upper", "selection_changed_examples",
                             "kalshi_stale_modeled", "order_trend_states")}, indent=1, default=str) + "\n```\n"
    open(os.path.join(OUT, "output.md"), "w").write(txt)
    print(txt)
