"""INVENTORY SELECTION evidence (30 Nov 2026). OFFLINE, SIMULATED where
marked: nothing here is a fill, a settlement or realized P&L of the brain.

Question: does the inventory a resting best-bid ladder acquires differ by
PRICE RANGE (lt35 / 35to65 / gt65), by the SIDE STATE at the last decision
before the fill (strengthening / stable / deteriorating, from the path the
engine had already read) and by PHASE, in markout and in SETTLED outcome?

Information safety: the side state of a fill at time t uses readings with
time <= t - DEC_LAG_S only (the last decision pass before the fill); the
classifier is the engine's own pure function
(src.pmus_rn1_adaptive_size.side_state) with its default parameters, which
were fixed from first principles (2 ticks = the engine's jump size, 1.5
noise sizes, 30 s / 2 min / 10 min) BEFORE any of these tables was run.

Sets
  IS_21nov      recorded two-venue tape, D ladder replay (SIMULATED queue
                fills, recorded settlement)                    in-sample
  HIST_28nov    the same on the 28 Nov tape                    independent
  TENNIS_30nov  recorded tennis tape 14:02-14:43Z 30 Nov, modelled
                through-fills of D-admissible levels           independent
  REAL_22_27nov production fills 22-27 Nov (no price path: price range and
                phase only), public settlement                 independent
  OOS_30nov     production fills 16:30Z-> 30 Nov (the counterfactual
                tape; venue-mid path only)                     out-of-sample

    python3 analysis/l5/sports/throughput/inventory_selection.py
    python3 analysis/l5/sports/throughput/inventory_selection.py cf
        (D against the brain's counterfactual variants on 30 Nov; run
         brain_counterfactual.py first)
    INVSEL_WALLETS=<dir of cross_venue_*.jsonl.gz>  (default: the repo's
        analysis/l5/sports_wallets)
    INVSEL_FETCH=1   refresh the public settlement cache (public GETs)
"""
import bisect
import gzip
import json
import math
import os
import random
import sys
from collections import defaultdict
from datetime import datetime

sys.path.insert(0, os.getcwd())
sys.path.insert(0, 'analysis/l5/sports/throughput')
from src import pmus_rn1_adaptive_size as AS               # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
WAL = os.getenv("INVSEL_WALLETS") or "analysis/l5/sports_wallets"
TEN = os.path.join(HERE, "inventory_selection_tennis_20261130.json.gz")
SETTLE = os.path.join(HERE, "inventory_selection_settle.json")
OUT = os.path.join(HERE, "inventory_selection_result.json")
TAPE = os.path.join(HERE, "brain_counterfactual_20261130_tape.jsonl.gz")
DEC_LAG_S = 5.0
STATES = ("strengthening", "stable", "deteriorating", "unknown")
BUCKETS = AS.PRICE_BUCKETS


def ts(s):
    return datetime.fromisoformat(s).timestamp()


def sport(slug):
    p = slug.split("-")
    return p[1] if len(p) > 1 else "?"


# ------------------------------------------------------------ settlement
def settle_cache():
    try:
        return json.load(open(SETTLE))
    except Exception:                                     # noqa: BLE001
        return {}


def fetch_settle(slugs):
    """Public GET of the venue's settlement price (YES) per slug; cached in
    the repo so the tables are reproducible offline."""
    import urllib.request
    c = settle_cache()
    for s in sorted(set(slugs)):
        if c.get(s) is not None:
            continue
        try:
            req = urllib.request.Request(
                "https://gateway.polymarket.us/v1/markets/%s/bbo" % s,
                headers={"User-Agent": "research-client"})
            d = json.load(urllib.request.urlopen(req, timeout=15))
            md = d.get("marketData") or {}
            px = (md.get("settlementPx") or {}).get("value")
            c[s] = px if "EXPIRED" in str(md.get("state")) or \
                "SETTLED" in str(md.get("state")) else None
        except Exception:                                 # noqa: BLE001
            c.setdefault(s, None)
    json.dump(c, open(SETTLE, "w"), indent=0, sort_keys=True)
    return c


# ------------------------------------------------------------ statistics
def cstat(rows, key, wkey="qty", n_boot=2000, seed=7):
    """Contract-weighted mean of `key` with a CLUSTER (market) bootstrap
    90% interval. n = fills, m = markets (the effective sample)."""
    rows = [r for r in rows if r.get(key) is not None]
    if not rows:
        return None
    cl = defaultdict(lambda: [0.0, 0.0])
    for r in rows:
        w = float(r.get(wkey) or 1.0)
        cl[r["slug"]][0] += w * float(r[key])
        cl[r["slug"]][1] += w
    v = list(cl.values())
    mean = sum(a for a, _w in v) / sum(w for _a, w in v)
    rnd = random.Random(seed)
    sims = []
    if len(v) >= 2:
        for _ in range(n_boot):
            s = [rnd.choice(v) for _ in v]
            sims.append(sum(a for a, _w in s) / sum(w for _a, w in s))
        sims.sort()
        ci = [round(sims[n_boot // 20], 4), round(sims[-n_boot // 20], 4)]
    else:
        ci = [None, None]
    return {"mean": round(mean, 4), "ci90": ci, "fills": len(rows),
            "contracts": round(sum(w for _a, w in v), 2), "markets": len(v)}


def cdiff(a_rows, b_rows, key, n_boot=2000, seed=11):
    """mean(a) - mean(b), cluster bootstrap 90% interval (markets resampled
    within each group)."""
    def cl(rows):
        c = defaultdict(lambda: [0.0, 0.0])
        for r in rows:
            if r.get(key) is None:
                continue
            w = float(r.get("qty") or 1.0)
            c[r["slug"]][0] += w * float(r[key])
            c[r["slug"]][1] += w
        return list(c.values())
    a, b = cl(a_rows), cl(b_rows)
    if len(a) < 2 or len(b) < 2:
        return None
    m = lambda v: sum(x for x, _w in v) / sum(w for _x, w in v)  # noqa
    rnd = random.Random(seed)
    sims = sorted(m([rnd.choice(a) for _ in a]) - m([rnd.choice(b)
                                                     for _ in b])
                  for _ in range(n_boot))
    lo, hi = sims[n_boot // 20], sims[-n_boot // 20]
    return {"diff": round(m(a) - m(b), 4), "ci90": [round(lo, 4),
                                                    round(hi, 4)],
            "markets": [len(a), len(b)], "excludes_0": lo > 0 or hi < 0}


# ---------------------------------------------------------------- states
def states_for(fair_path, venue_path, t, side, tick, stale_s=30.0):
    """Side state from each path and merged, using readings <= t only."""
    sf = AS.side_state(fair_path, t, side, tick, stale_s=stale_s)["state"] \
        if fair_path else "unknown"
    sv = AS.side_state(venue_path, t, side, tick, stale_s=stale_s)["state"] \
        if venue_path else "unknown"
    return sf, sv, AS.side_state_merge(sf, sv)


def cut(path, t):
    """The part of an ascending [(t, v)] path at or before t (bounded)."""
    i = bisect.bisect_right(path, (t, 9e9))
    return path[max(0, i - 400):i]


# ------------------------------------------------- two-venue tape replays
def replay_set(name):
    import scale_common as SCM
    from src import pmus_directional_backtest as B
    from levers_scale import _fair_series
    paths, mp = SCM.SETS[name]
    paths = [os.path.join(WAL, os.path.basename(p)) for p in paths]
    fr = B.load_cross_venue(paths)
    fr = {s: f for s, f in fr.items() if sport(s) in ("nba", "nhl", "cbb",
                                                      "cfb")}
    meta = json.loads(open(mp).read())
    st = SCM.starts(paths)
    for s, f in fr.items():
        al = B.align_intl(f)
        meta.setdefault(s, {})['flip'] = None if al is None else (not al)
        if s in st:
            meta[s]['start_t'] = st[s]
    pol = {"best_bid": True, "tf_conservative": True, "bb_as_usd": "0.01",
           "bb_min_edge_usd": "0.01", "bb_qty": 2, "bb_max_qty": 2,
           "bb_per_market_usd": "12", "bb_unpaired_usd": "10",
           "bb_levels": [0, 1, 2, 3]}
    sim = dict(SCM.LIVE_SIM, max_markets=None, ladder_levels=1,
               campaign_usd=None, activity_s=900.0, pauses=True,
               keep_fills=True)
    r = SCM.run((fr, meta), pol, sim, "queue")
    ev, jumps = [], []
    for row in r["rows"]:
        slug = row["slug"]
        m = meta[slug]
        tick = float(m.get("tick") or 0.01)
        fts, fvs = _fair_series(fr[slug], m["flip"])
        fpath = list(zip(fts, fvs))
        vpath = [(f["t"], float(f["yes_bid"] + f["yes_ask"]) / 2)
                 for f in fr[slug]]
        for f in row.get("fill_list") or ():
            t, side, px = f["t"], f["side"], float(f["px"])
            sf, sv, sm = states_for(cut(fpath, t - DEC_LAG_S),
                                    cut(vpath, t - DEC_LAG_S),
                                    t - DEC_LAG_S, side, tick)
            pf, pv, pm = (None, None, None)
            if f.get("placed_t") is not None:
                pf, pv, pm = states_for(cut(fpath, f["placed_t"]),
                                        cut(vpath, f["placed_t"]),
                                        f["placed_t"], side, tick)
            e = {"set": name, "slug": slug, "sport": sport(slug), "t": t,
                 "side": side, "px": px, "qty": float(f["qty"]),
                 "level": f.get("level"), "role": f.get("role"),
                 "bucket": AS.price_bucket(px),
                 "phase": "live" if m.get("start_t") and t >= m["start_t"]
                 else "pregame", "st_fair": sf, "st_venue": sv, "st": sm,
                 "st_placed": pm, "simulated": True,
                 "settled": (1.0 if (m["outcome_yes"] == 1) ==
                             (side == "YES") else 0.0) - px}
            for h in (120, 300):
                i = bisect.bisect_left(fts, t + h)
                if fts and i < len(fts) and fts[i] - (t + h) < 60:
                    fy = fvs[i]
                    e["mo%d" % h] = (fy if side == "YES" else 1 - fy) - px
            ev.append(e)
        # jumps: moves of >= 2 ticks and >= 2c between consecutive frames
        for i, (a, b) in enumerate(zip(vpath, vpath[1:])):
            if b[0] - a[0] > 15:
                continue
            d = (b[1] - a[1]) / tick
            if abs(d) >= 2 and abs(b[1] - a[1]) >= 0.02 - 1e-9:
                # the side's state from the readings up to the frame
                # BEFORE the jump (venue path; nothing of the jump itself)
                sy = AS.side_state(vpath[max(0, i - 399):i + 1], a[0],
                                   "YES", tick)["state"]
                inv = {"strengthening": "deteriorating",
                       "deteriorating": "strengthening"}
                for side, v0, dd, st_ in (
                        ("YES", a[1], d, sy),
                        ("NO", 1 - a[1], -d, inv.get(sy, sy))):
                    jumps.append({"set": name, "slug": slug, "side": side,
                                  "bucket": AS.price_bucket(v0),
                                  "st": st_, "ticks": dd, "usd": dd * tick})
    return ev, jumps, {"markets": len(r["rows"]),
                       "skipped": len(r.get("skipped") or ())}


# ------------------------------------------------------------ tennis tape
def tennis_set(settle):
    if not os.path.exists(TEN):
        return [], {"present": False}
    td = json.load(gzip.open(TEN, "rt"))
    fpath = {k: [tuple(x) for x in v["f"]] for k, v in td["paths"].items()}
    vpath = {k: [tuple(x) for x in v["v"]] for k, v in td["paths"].items()}
    ev = []
    for f in td["fills"]:
        slug, t, side, px = f["sl"], f["t"], f["side"], float(f["px"])
        fp, vp = sorted(fpath[slug]), sorted(vpath[slug])
        # the international first outcome may be the US NO side
        if fp and vp:
            a = sum(abs(_at(fp, x[0]) - x[1]) for x in vp[::10]
                    if _at(fp, x[0]) is not None)
            b = sum(abs(1 - _at(fp, x[0]) - x[1]) for x in vp[::10]
                    if _at(fp, x[0]) is not None)
            if b < a:
                fp = [(t_, 1 - v) for t_, v in fp]
        sf, sv, sm = states_for(cut(fp, t - DEC_LAG_S),
                                cut(vp, t - DEC_LAG_S), t - DEC_LAG_S,
                                side, 0.01)
        spx = settle.get(slug)
        ev.append({"set": "TENNIS_30nov", "slug": slug, "sport": f["lg"],
                   "t": t, "side": side, "px": px, "qty": 2.0,
                   "level": f.get("k"), "bucket": AS.price_bucket(px),
                   "phase": "live" if f.get("ph") == "live" else "pregame",
                   "st_fair": sf, "st_venue": sv, "st": sm,
                   "simulated": True,
                   "mo120": (f.get("m") or {}).get("120"),
                   "mo300": (f.get("m") or {}).get("300"),
                   "settled": None if spx is None else
                   (float(spx) if side == "YES" else 1 - float(spx)) - px})
    return ev, {"present": True, "markets": len({e["slug"] for e in ev})}


def _at(path, t):
    i = bisect.bisect_right(path, (t, 9e9))
    return path[i - 1][1] if i else None


# -------------------------------------------------------- real fills
def real_22_27(settle):
    f = json.load(open("analysis/l5/sports/reward_economics_20261127/"
                       "orders_fills_22_27nov.json"))
    od = {o["order_id"]: o for o in f["orders"]}
    ev = []
    for x in f["fills"]:
        o = od.get(x["order_id"]) or {}
        spx = settle.get(x["slug"])
        px = float(x["px"])
        ev.append({"set": "REAL_22_27nov", "slug": x["slug"],
                   "sport": sport(x["slug"]), "t": ts(x["t"]),
                   "side": x["side"], "px": px, "qty": float(x["qty"]),
                   "bucket": AS.price_bucket(px),
                   "phase": x.get("phase") or o.get("phase") or "unknown",
                   "stage": o.get("stage"), "st": "unknown",
                   "simulated": False,
                   "settled": None if spx is None else
                   (float(spx) if x["side"] == "YES" else 1 - float(spx))
                   - px})
    return ev


def tape_rows():
    rows = [json.loads(ln) for ln in gzip.open(TAPE, "rt")]
    for j in rows:
        j["ts"] = ts(j["t"])
    rows.sort(key=lambda j: j["ts"])
    return rows


def tape_paths(rows):
    """Venue YES-mid path per market from the lines production logged:
    BEST_BID_QUOTE (bid / ask), SELECTED, jump_pause (prev just before,
    new at the line's time). A quote line is logged when the decision
    changes, so between lines the last value stands."""
    vp = defaultdict(list)
    for j in rows:
        k, s = j["kind"], j.get("slug")
        try:
            if k in ("BEST_BID_QUOTE", "SELECTED") and j.get("bid") and \
                    j.get("ask"):
                vp[s].append((j["ts"], (float(j["bid"]) + float(j["ask"]))
                              / 2))
            elif k == "jump_pause" and isinstance(j.get("new"), dict):
                p, n = j["prev"], j["new"]
                vp[s].append((j["ts"] - 0.5, (float(p["bid"]) +
                                              float(p["ask"])) / 2))
                vp[s].append((j["ts"], (float(n["bid"]) + float(n["ask"]))
                              / 2))
        except Exception:                                 # noqa: BLE001
            continue
    return {s: sorted(v) for s, v in vp.items()}


def oos_today(settle, rows=None):
    rows = rows or tape_rows()
    vp = tape_paths(rows)
    mo = {j["order_id"]: j for j in rows if j["kind"] == "FILL_MARKOUT"}
    od = {j["order_id"]: j for j in rows if j["kind"] == "ORDER"}
    for j in rows:
        if j["kind"] == "SETTLEMENT_RECORDED":
            settle.setdefault(j["slug"], str(j["px"]))
    ev = []
    for j in rows:
        if j["kind"] != "FILL":
            continue
        slug, t, side, px = j["slug"], j["ts"], j["side"], float(j["px"])
        o = od.get(j["order_id"]) or {}
        # the fill is seen late: its own time is the venue's; the state is
        # taken DEC_LAG_S before the earlier of the two
        t_dec = t - float(j.get("seen_late_s") or 0.0) - DEC_LAG_S
        sv = AS.side_state(cut(vp.get(slug) or [], t_dec), t_dec, side,
                           0.01, stale_s=300.0)
        tp = o.get("ts")
        sp = AS.side_state(cut(vp.get(slug) or [], tp), tp, side, 0.01,
                           stale_s=300.0)["state"] if tp else None
        m = (mo.get(j["order_id"]) or {}).get("h") or {}
        spx = settle.get(slug)
        ev.append({"set": "OOS_30nov", "slug": slug, "sport": sport(slug),
                   "t": t, "side": side, "px": px, "qty": float(j["qty"]),
                   "level": o.get("ticks_behind_best_bid"),
                   "bucket": AS.price_bucket(px),
                   "phase": j.get("phase") or "unknown",
                   "st_fair": "unknown", "st_venue": sv["state"],
                   "st": sv["state"], "st_placed": sp,
                   "st_detail": {"moves": sv["moves"], "thr": sv["thr"]},
                   "simulated": False, "order_id": j["order_id"],
                   "mo120": (m.get("120") or {}).get("markout"),
                   "mo300": (m.get("300") or {}).get("markout"),
                   "settled": None if spx is None else
                   (float(spx) if side == "YES" else 1 - float(spx)) - px})
    return ev


# ---------------------------------------------------------------- tables
def table(ev, by, keys=("mo120", "mo300", "settled")):
    g = defaultdict(list)
    for e in ev:
        g[tuple(str(e.get(b)) for b in by)].append(e)
    out = []
    for k in sorted(g):
        row = {"cell": dict(zip(by, k))}
        for key in keys:
            row[key] = cstat(g[k], key)
        row["hit_rate"] = cstat([dict(e, win=1.0 if e["settled"] > 0
                                      else 0.0) for e in g[k]
                                 if e.get("settled") is not None], "win")
        out.append(row)
    return out


def selection_metrics(ev, qty_of):
    """Selection quality of the inventory a policy acquires out of the
    fills D got (`qty_of(event)` = the contracts of that fill the policy
    would also have had; 0 = not bought). Settled fills only for the
    settled figures; markets are the unit of the interval."""
    rows = []
    for e in ev:
        q = float(qty_of(e) or 0.0)
        rows.append(dict(e, q=q, d_q=float(e["qty"])))
    sett = [r for r in rows if r.get("settled") is not None]
    kept = [dict(r, qty=r["q"]) for r in sett if r["q"] > 0]
    out = {"fills_all": len(rows),
           "fills_bought": sum(1 for r in rows if r["q"] > 0),
           "contracts_bought": round(sum(r["q"] for r in rows), 2),
           "cost_usd": round(sum(r["q"] * r["px"] for r in rows), 2),
           "settled_contracts": round(sum(r["q"] for r in sett), 2),
           "settled_cost_usd": round(sum(r["q"] * r["px"] for r in sett),
                                     2),
           "settled_pnl_usd": round(sum(r["q"] * r["settled"]
                                        for r in sett), 2)}
    st = cstat(kept, "settled")
    out["settled_per_contract"] = None if not st else st["mean"]
    out["settled_per_contract_ci90"] = None if not st else st["ci90"]
    out["markets_settled"] = 0 if not st else st["markets"]
    out["return_on_cost"] = round(out["settled_pnl_usd"] /
                                  out["settled_cost_usd"], 3) \
        if out["settled_cost_usd"] else None
    hr = cstat([dict(r, win=1.0 if r["settled"] > 0 else 0.0)
                for r in kept], "win")
    out["hit_rate_contracts"] = None if not hr else hr["mean"]
    mk = defaultdict(float)
    for r in kept:
        mk[r["slug"]] += r["q"] * r["settled"]
    out["hit_rate_markets"] = round(sum(1 for v in mk.values() if v > 0)
                                    / len(mk), 3) if mk else None
    cap = defaultdict(float)
    for r in rows:
        cap[r["st"]] += r["q"] * r["px"]
    tot = sum(cap.values())
    out["capital_share_by_state"] = {k: round(v / tot, 3)
                                     for k, v in sorted(cap.items())} \
        if tot else {}
    # against D, by market: winners given up and losers avoided
    dm, pm = defaultdict(float), defaultdict(float)
    for r in sett:
        dm[r["slug"]] += r["d_q"] * r["settled"]
        pm[r["slug"]] += r["q"] * r["settled"]
    fw = [(s, dm[s] - pm[s]) for s in dm if dm[s] > 0 and pm[s] < dm[s]
          - 1e-9]
    al = [(s, pm[s] - dm[s]) for s in dm if dm[s] < 0 and pm[s] > dm[s]
          + 1e-9]
    out["forgone_winner_markets"] = len(fw)
    out["forgone_winner_usd"] = round(sum(x for _s, x in fw), 2)
    out["avoided_loser_markets"] = len(al)
    out["avoided_loser_usd"] = round(sum(x for _s, x in al), 2)
    out["by_bucket"] = {b: cstat([r for r in kept if r["bucket"] == b],
                                 "settled") for b in BUCKETS}
    out["by_state"] = {b: cstat([r for r in kept if r["st"] == b],
                                "settled") for b in STATES}
    return out


def fmt(s, pct=False):
    if not s:
        return "-"
    k = 100.0
    return "%+.1f [%s, %s] n=%d m=%d" % (
        k * s["mean"],
        "." if s["ci90"][0] is None else "%+.1f" % (k * s["ci90"][0]),
        "." if s["ci90"][1] is None else "%+.1f" % (k * s["ci90"][1]),
        s["fills"], s["markets"])


def show(title, rows, by):
    print("\n" + title)
    print("  %-46s | %-30s | %-30s | %-32s | hit" % (
        " x ".join(by), "markout 120s (c/contract)", "markout 300s",
        "SETTLED (c/contract)"))
    for r in rows:
        print("  %-46s | %-30s | %-30s | %-32s | %s" % (
            " ".join("%s" % v for v in r["cell"].values()),
            fmt(r["mo120"]), fmt(r["mo300"]), fmt(r["settled"]),
            "-" if not r["hit_rate"] else "%.0f%%" % (
                100 * r["hit_rate"]["mean"])))


def main():
    settle = settle_cache()
    rows = tape_rows()
    ten_slugs = []
    if os.path.exists(TEN):
        ten_slugs = list(json.load(gzip.open(TEN, "rt"))["paths"])
    f22 = json.load(open("analysis/l5/sports/reward_economics_20261127/"
                         "orders_fills_22_27nov.json"))
    need = set(ten_slugs) | {x["slug"] for x in f22["fills"]} | \
        {j["slug"] for j in rows if j["kind"] == "FILL"}
    if os.getenv("INVSEL_FETCH") == "1":
        settle = fetch_settle(need)
    res = {"label": "SIMULATED fills where `simulated`; markouts are marks,"
                    " not P&L; settled = recorded / public settlement of "
                    "the fills; nothing here is realized by the brain",
           "dec_lag_s": DEC_LAG_S, "sets": {}, "tables": {}, "tests": {}}
    ev, jumps = [], []
    for name in ("IS_21nov", "OOS_28nov"):
        e, j, info = replay_set(name)
        nm = "IS_21nov" if name == "IS_21nov" else "HIST_28nov"
        for x in e + j:
            x["set"] = nm
        ev += e
        jumps += j
        res["sets"][nm] = dict(info, fills=len(e))
    e, info = tennis_set(settle)
    ev += e
    res["sets"]["TENNIS_30nov"] = dict(info, fills=len(e))
    e = real_22_27(settle)
    ev += e
    res["sets"]["REAL_22_27nov"] = {"fills": len(e), "settled": sum(
        1 for x in e if x["settled"] is not None)}
    e = oos_today(settle, rows)
    ev += e
    res["sets"]["OOS_30nov"] = {"fills": len(e), "settled": sum(
        1 for x in e if x["settled"] is not None)}
    print(json.dumps(res["sets"], indent=1))
    for s in ("IS_21nov", "HIST_28nov", "TENNIS_30nov", "REAL_22_27nov",
              "OOS_30nov"):
        se = [x for x in ev if x["set"] == s]
        if not se:
            continue
        for by in (("bucket",), ("st",), ("phase",), ("bucket", "st"),
                   ("bucket", "st", "phase")):
            if by != ("bucket",) and by != ("phase",) and all(
                    x["st"] == "unknown" for x in se):
                continue
            t = table(se, by)
            res["tables"]["%s|%s" % (s, "x".join(by))] = t
            show("%s by %s" % (s, " x ".join(by)), t, by)
    # ---- the pre-registered tests (see INVENTORY_SELECTION_20261130.md)
    print("\nTESTS (difference of contract-weighted means, cluster "
          "bootstrap 90%)")
    for s in ("IS_21nov", "HIST_28nov", "TENNIS_30nov", "OOS_30nov"):
        se = [x for x in ev if x["set"] == s]
        det = [x for x in se if x["st"] == "deteriorating"]
        oth = [x for x in se if x["st"] in ("stable", "strengthening")]
        stg = [x for x in se if x["st"] == "strengthening"]
        stb = [x for x in se if x["st"] == "stable"]
        for key in ("mo120", "mo300", "settled"):
            for nm, a, b in (("deteriorating - (stable+strengthening)",
                              det, oth), ("strengthening - stable", stg,
                                          stb)):
                d = cdiff(a, b, key)
                res["tests"]["%s|%s|%s" % (s, nm, key)] = d
                print("  %-13s %-40s %-8s %s" % (s, nm, key, d))
    for s in ("IS_21nov", "HIST_28nov", "TENNIS_30nov", "REAL_22_27nov",
              "OOS_30nov"):
        se = [x for x in ev if x["set"] == s]
        fav = [x for x in se if x["bucket"] == "gt65"]
        dog = [x for x in se if x["bucket"] == "lt35"]
        mid = [x for x in se if x["bucket"] == "35to65"]
        for key in ("mo120", "mo300", "settled"):
            for nm, a, b in (("gt65 - 35to65", fav, mid),
                             ("lt35 - 35to65", dog, mid),
                             ("gt65 - lt35", fav, dog)):
                d = cdiff(a, b, key)
                res["tests"]["%s|%s|%s" % (s, nm, key)] = d
                print("  %-13s %-40s %-8s %s" % (s, nm, key, d))
        for key in ("mo120", "settled"):
            d = cdiff([x for x in se if x["phase"] == "live"],
                      [x for x in se if x["phase"] == "pregame"], key)
            res["tests"]["%s|live - pregame|%s" % (s, key)] = d
            print("  %-13s %-40s %-8s %s" % (s, "live - pregame", key, d))
    # ---- pooled over every set recorded BEFORE 2026-11-30T16:30Z
    pre = [x for x in ev if x["set"] in ("IS_21nov", "HIST_28nov",
                                         "TENNIS_30nov")]
    pre_s = pre + [x for x in ev if x["set"] == "REAL_22_27nov"]
    print("\nPOOLED, all sets before 2026-11-30T16:30Z")
    for nm, a, b, src in (
            ("deteriorating - (stable+strengthening)",
             [x for x in pre if x["st"] == "deteriorating"],
             [x for x in pre if x["st"] in ("stable", "strengthening")],
             "replays + tennis"),
            ("strengthening - stable",
             [x for x in pre if x["st"] == "strengthening"],
             [x for x in pre if x["st"] == "stable"], "replays + tennis"),
            ("gt65 - 35to65", [x for x in pre_s if x["bucket"] == "gt65"],
             [x for x in pre_s if x["bucket"] == "35to65"], "+ real"),
            ("lt35 - 35to65", [x for x in pre_s if x["bucket"] == "lt35"],
             [x for x in pre_s if x["bucket"] == "35to65"], "+ real"),
            ("gt65 - lt35", [x for x in pre_s if x["bucket"] == "gt65"],
             [x for x in pre_s if x["bucket"] == "lt35"], "+ real")):
        for key in ("mo120", "mo300", "settled"):
            d = cdiff(a, b, key)
            res["tests"]["PRE_POOLED|%s|%s" % (nm, key)] = d
            print("  %-40s %-8s %s (%s)" % (nm, key, d, src))
    t = table(pre_s, ("bucket",))
    res["tables"]["PRE_POOLED|bucket"] = t
    show("PRE_POOLED (replays + tennis + real 22-27 Nov) by bucket", t,
         ("bucket",))
    t = table(pre, ("st",))
    res["tables"]["PRE_POOLED|st"] = t
    show("PRE_POOLED (replays + tennis) by st", t, ("st",))
    # ---- selection quality: D against "D without the fills on a side
    # that was deteriorating at the last decision before the fill"
    res["selection"] = {}
    print("\nSELECTION QUALITY of the side-state filter (keep = the side "
          "was not deteriorating at the last decision before the fill)")
    for s in ("IS_21nov", "HIST_28nov", "TENNIS_30nov", "OOS_30nov"):
        se = [x for x in ev if x["set"] == s]
        m = {"D": selection_metrics(se, lambda x: x["qty"]),
             "state_filter": selection_metrics(
                 se, lambda x: 0.0 if x["st"] == "deteriorating"
                 else x["qty"])}
        res["selection"][s] = m
        for k, v in m.items():
            print("  %-13s %-13s %s" % (s, k, json.dumps(
                {a: b for a, b in v.items() if a not in (
                    "by_bucket", "by_state")})))
    # ---- jumps by the side's price range (sweep-risk scaling)
    print("\nJUMPS (>= 2 ticks and >= 2c between consecutive frames), by "
          "the price range of the side a bid would buy")
    res["jumps"] = {}
    for s in ("IS_21nov", "HIST_28nov"):
        for b in BUCKETS + ("st:strengthening", "st:stable",
                            "st:deteriorating"):
            js = [j for j in jumps if j["set"] == s and (
                j["bucket"] == b or "st:" + str(j.get("st")) == b)]
            if not js:
                continue
            adv = [j for j in js if j["ticks"] < 0]
            fav = [j for j in js if j["ticks"] > 0]
            cl = defaultdict(list)
            for j in js:
                cl[j["slug"]].append(j)
            rnd = random.Random(5)
            sims = []
            keys = list(cl)
            for _ in range(1000):
                smp = [j for k in (rnd.choice(keys) for _ in keys)
                       for j in cl[k]]
                a_ = [j for j in smp if j["ticks"] < 0]
                sims.append((len(a_) / len(smp),
                             -sum(j["usd"] for j in a_) / max(1, len(a_)),
                             sum(j["usd"] for j in smp) / len(smp)))
            q = lambda i, p: sorted(x[i] for x in sims)[int(p * 999)]  # noqa
            row = {"jumps": len(js), "markets": len(cl),
                   "p_adverse": round(len(adv) / len(js), 3),
                   "p_adverse_ci90": [round(q(0, .05), 3),
                                      round(q(0, .95), 3)],
                   "mean_adverse_usd": round(-sum(j["usd"] for j in adv)
                                             / max(1, len(adv)), 4),
                   "mean_adverse_usd_ci90": [round(q(1, .05), 4),
                                             round(q(1, .95), 4)],
                   "mean_favourable_usd": round(sum(j["usd"] for j in fav)
                                                / max(1, len(fav)), 4),
                   "mean_signed_usd": round(sum(j["usd"] for j in js)
                                            / len(js), 4),
                   "mean_signed_usd_ci90": [round(q(2, .05), 4),
                                            round(q(2, .95), 4)],
                   "expected_adverse_per_jump_usd": round(
                       -sum(j["usd"] for j in adv) / len(js), 4)}
            res["jumps"]["%s|%s" % (s, b)] = row
            print("  %-11s %-17s %s" % (s, b, row))
    res["events"] = [{k: v for k, v in e.items()} for e in ev
                     if e["set"] in ("OOS_30nov", "TENNIS_30nov")]
    try:                       # keep the table `cf` wrote, if it is there
        res["selection_today"] = json.load(open(OUT))["selection_today"]
    except Exception:                                     # noqa: BLE001
        pass
    json.dump(res, open(OUT, "w"), indent=1, sort_keys=True, default=str)
    print("\nresult:", OUT)
    return ev, res


def cf_today():
    """Selection quality on 30 Nov (OUT-OF-SAMPLE) of D against each
    variant of the brain counterfactual (the REAL engine code on the
    tape: brain_counterfactual.py, whose result file this reads). Same
    decision points, same fills: a variant holds a fill of D or not."""
    settle = settle_cache()
    ev = oos_today(settle)
    cf = json.load(open(os.path.join(
        HERE, "brain_counterfactual_20261130_result.json")))
    out = {"D": selection_metrics(ev, lambda x: x["qty"])}
    orders = {"D": None}
    for k, r in sorted(cf.items()):
        if not k.endswith(":mid") or "fills" not in r:
            continue
        q = defaultdict(float)
        for f in r["fills"]:
            q[(f["order_id"], round(ts(f["t"]), 2))] += float(f["cf_qty"])
        out[k[:-4]] = selection_metrics(
            ev, lambda x: q.get((x["order_id"], round(x["t"], 2)), 0.0))
        orders[k[:-4]] = r["stats"]["cf_orders"]
        orders["D"] = r["stats"]["d_orders"]
    print("SELECTION QUALITY on 30 Nov (OOS), D against the brain's "
          "variants; SIMULATED for the brain")
    cols = ("contracts_bought", "settled_contracts", "settled_cost_usd",
            "settled_pnl_usd", "settled_per_contract", "return_on_cost",
            "hit_rate_contracts", "hit_rate_markets",
            "forgone_winner_markets", "forgone_winner_usd",
            "avoided_loser_markets", "avoided_loser_usd")
    for k, v in out.items():
        print("  %-24s orders %-4s %s" % (k, orders.get(k), json.dumps(
            {c: v[c] for c in cols})))
        print("  %-24s   ci90 per contract %s | capital by state %s" % (
            "", v["settled_per_contract_ci90"],
            v["capital_share_by_state"]))
        print("  %-24s   by price range %s" % ("", {
            b: None if not x else "%+.3f (n=%d m=%d)" % (
                x["mean"], x["fills"], x["markets"])
            for b, x in v["by_bucket"].items()}))
        print("  %-24s   by side state  %s" % ("", {
            b: None if not x else "%+.3f (n=%d m=%d)" % (
                x["mean"], x["fills"], x["markets"])
            for b, x in v["by_state"].items()}))
    try:
        res = json.load(open(OUT))
    except Exception:                                     # noqa: BLE001
        res = {}
    res["selection_today"] = {"metrics": out, "orders": orders,
                              "label": "SIMULATED for the brain: which of "
                              "D's fills each variant would also have had"}
    json.dump(res, open(OUT, "w"), indent=1, sort_keys=True, default=str)
    return out


if __name__ == "__main__":
    if sys.argv[1:] == ["cf"]:
        cf_today()
    else:
        main()
