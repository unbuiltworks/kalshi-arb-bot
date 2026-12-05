"""Sports executable win-win opportunity study (5 Dec 2026). REPLAY / MODELED ONLY.

Question: on PMUS sports books, how often does a held leg (entered as taker at
the displayed ask + 1 tick with the full fee, or as a maker filled ONLY on a
conservative trade-through) later meet an EXECUTABLE opposite leg that makes the
whole position win-win (pair cost < 1 after fees), how deep, how long the window
stays open, and what the same rule earns once the never-locked residual is
settled.  Horizons: 300 s (the BTC5m window length), 1800 s, and to the end of
the recorded market.

PMUS is ONE binary book per market: NO is bought by selling YES.  So from the
YES book (bid b, ask a):
    buy YES as taker  : a + tick           buy NO as taker  : (1 - b) + tick
    maker YES bid at x fills only when a later ask <= x - tick (traded through)
    maker NO  bid at y (= YES offer at 1 - y) fills only when a later
                       bid >= (1 - y) + tick
Taker fee per contract = 0.0695 * p * (1 - p) (full coefficient, no rebate);
maker fee 0.  Nothing here is a fill, P&L or reward: labels are REPLAY.

Inputs (all read-only):
  repo  analysis/l5/sports_wallets/cross_venue_2026112{1,8}_*.jsonl.gz
  repo  analysis/l5/sports/directional/market_meta_2026112{1,8}.json (settlement)
  repo  analysis/l5/sports/payoff_20261203/settle_tapes.jsonl (settlement)
  repo  analysis/l5/sports/reward_scoring_20261202/book_samples_1505-1638Z.jsonl.gz
  --sev data/sports_evidence from branch origin/data/l5-sports-evidence
        (recordings/tonight_quotes_20261122, recordings/cross_venue_20261129)
  --rc1 analysis/l5/sports/rc1_completion_20261203 from branch
        origin/dev/l5-rc1 (29 Nov tennis tape tri_20261129T14/15; 2 Dec
        ee_20261202T18_2260 tennis/esports tape; settle files)
  --os  analysis/sports/one_sided_20261201 from branch
        origin/analysis/sports-one-sided-20261201 (production-log event series
        and every bot FILL 14-30 Nov; event series, NOT a tape)

Usage:
  python3 -I scripts/l5_sports_eval/winwin_opportunity.py --repo . \
      --sev <dir>/data/sports_evidence --rc1 <dir>/analysis/l5/sports/rc1_completion_20261203 \
      --os <dir>/analysis/sports/one_sided_20261201 \
      --out reports/evidence/sports_winwin_20261205
"""
import argparse
import collections
import datetime as dt
import glob
import gzip
import json
import math
import os

import numpy as np

THETA = 0.0695
Q_DEPTH = 5.0           # contracts that must be displayed at the touch we take
ENTRY_GRID_S = 60.0     # one candidate entry per side per minute
MAKER_FILL_WAIT_S = 600.0
HORIZONS = (300.0, 1800.0, None)   # None = to the end of the recorded market
PAIR_TARGETS = (0.99, 0.96)

SPORT = {
    "nba": "NBA", "acb": "basketball-other", "cbb": "CBB", "nfl": "NFL",
    "cfb": "CFB", "nhl": "NHL", "ahl": "NHL",
    "atp": "tennis", "wta": "tennis", "utr": "tennis", "itfme": "tennis",
    "itfwo": "tennis", "atpdb": "tennis", "wtadb": "tennis",
    "setkameua": "table-tennis", "setkamecz": "table-tennis",
    "setkamemd": "table-tennis",
    "daviscup": "tennis",
    "astatc": "props", "cs2": "esports", "dota2": "esports",
    "valorant": "esports",
    "lal": "soccer", "sea": "soccer", "atc": "soccer",
}


def sport_of(slug):
    p = slug.replace("aec-", "").split("-")[0]
    return SPORT.get(p, "other:" + p)


def fee(p):
    p = np.clip(p, 0.0, 1.0)
    return THETA * p * (1.0 - p)


def iso(s):
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def tick_of(prices):
    t = 0.01
    for p in prices:
        c = round(p * 10000)
        if c % 100:
            t = min(t, 0.005 if c % 50 == 0 else 0.0025)
    return t


# ------------------------------------------------------------------ loaders
def _add(store, slug, t, b, bq, a, aq, src):
    if b is None or a is None:
        return
    b, a = float(b), float(a)
    if not (0.0 < b < a < 1.0):
        return
    if not slug.startswith("aec-") and not slug.startswith("astatc"):
        slug = "aec-" + slug
    store[slug].append((float(t), b, None if bq is None else float(bq),
                        a, None if aq is None else float(aq), src))


def load_wallets(repo, store):
    for fn in sorted(glob.glob(os.path.join(
            repo, "analysis/l5/sports_wallets/cross_venue_2026112*.jsonl.gz"))):
        if fn.endswith("_slim.jsonl.gz"):
            continue        # same rows as _depth, fewer fields
        src = os.path.basename(fn)
        for ln in gzip.open(fn, "rt"):
            d = json.loads(ln)
            if "slug" not in d or d.get("us") != "MARKET_STATE_OPEN":
                continue
            _add(store, d["slug"], d.get("tu") or d.get("ti"), d.get("ub"),
                 d.get("ubq"), d.get("ua"), d.get("uaq"), src)


def load_sev(sev, store):
    fn = os.path.join(sev, "recordings", "cross_venue_20261129_1305-1605.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if "slug" not in d or d.get("us") != "MARKET_STATE_OPEN":
            continue
        _add(store, d["slug"], d["tu"], d.get("ub"), d.get("ubq"), d.get("ua"),
             d.get("uaq"), "x29")
    fn = os.path.join(sev, "recordings", "tonight_quotes_20261122.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if d.get("us") != "MARKET_STATE_OPEN":
            continue
        _add(store, d["slug"], d["t"], d.get("ub"), d.get("ubq"), d.get("ua"),
             d.get("uaq"), "t22")


def load_rc1(rc1, store):
    for fn in sorted(glob.glob(os.path.join(rc1, "tapes/rec_tennis/frames/"
                                            "tri_20261129T*.jsonl.gz"))):
        for ln in gzip.open(fn, "rt"):
            d = json.loads(ln)
            if "slug" not in d or d.get("us") != "MARKET_STATE_OPEN":
                continue
            _add(store, d["slug"], d["tu"], d.get("ub"), d.get("ubq"),
                 d.get("ua"), d.get("uaq"), "tri29")
    fn = os.path.join(rc1, "tapes/eecap/out/ee_20261202T18_2260.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if d.get("k") != "U" or d.get("us") != "MARKET_STATE_OPEN":
            continue
        if not d.get("ub") or not d.get("ua"):
            continue
        b = max(d["ub"], key=lambda x: x[0])
        a = min(d["ua"], key=lambda x: x[0])
        _add(store, d["s"], d["t"], b[0], b[1], a[0], a[1], "ee02")


def load_rs02(repo, store):
    fn = os.path.join(repo, "analysis/l5/sports/reward_scoring_20261202/"
                      "book_samples_1505-1638Z.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        if d.get("kind") != "book" or d.get("state") != "MARKET_STATE_OPEN":
            continue
        if d["slug"].startswith("cpc") or d["slug"].startswith("kpic"):
            continue        # crypto / finance, not sports
        bids, asks = d.get("bids") or [], d.get("asks") or []
        if not bids or not asks:
            continue
        b = max(bids, key=lambda x: x[0])
        a = min(asks, key=lambda x: x[0])
        _add(store, d["slug"], d["t"], b[0], b[1], a[0], a[1], "rs02")


def load_events(osdir, store):
    """Production-log event series (bid/ask only, irregular)."""
    fn = os.path.join(osdir, "events.jsonl.gz")
    for ln in gzip.open(fn, "rt"):
        d = json.loads(ln)
        for e in d["events"]:
            if e.get("bid") is None or e.get("ask") is None:
                continue
            _add(store, d["slug"], iso(e["t"]), e["bid"], None, e["ask"], None,
                 "evlog")


def settlements(repo, osdir, rc1=None):
    st = {}
    if rc1:
        for fn in ("settle_extra.jsonl", "tapes/eecap/out/settle.jsonl"):
            for ln in open(os.path.join(rc1, fn)):
                d = json.loads(ln)
                if d.get("settlementPx") not in (None, "", "ERR"):
                    st[d["slug"]] = float(d["settlementPx"])
    for f in ("market_meta_20261121.json", "market_meta_20261128.json"):
        for k, v in json.load(open(os.path.join(
                repo, "analysis/l5/sports/directional", f))).items():
            if v.get("outcome_yes") in (0, 1):
                st[k] = float(v["outcome_yes"])
    for ln in open(os.path.join(repo, "analysis/l5/sports/payoff_20261203/"
                                "settle_tapes.jsonl")):
        d = json.loads(ln)
        if d.get("settlementPx") not in (None, "", "ERR"):
            st[d["slug"]] = float(d["settlementPx"])
    if osdir:
        for d in json.load(open(os.path.join(osdir, "settlements.json"))):
            try:
                st.setdefault(d["slug"], float(d["px"]))
            except (TypeError, ValueError):
                pass
    return st


def ticks(repo):
    out = {}
    for f in ("market_meta_20261121.json", "market_meta_20261128.json"):
        for k, v in json.load(open(os.path.join(
                repo, "analysis/l5/sports/directional", f))).items():
            if v.get("tick"):
                out[k] = float(v["tick"])
    return out


# ------------------------------------------------------------------ study
def first_true(mask, i0):
    if i0 >= len(mask):
        return None
    j = np.argmax(mask[i0:])
    return None if not mask[i0 + j] else i0 + j


def run_len(t, mask, i):
    """Seconds the condition stays true from index i (until the first
    sample where it is false; to the last sample if it never turns false)."""
    j = first_true(~mask, i)
    end = t[-1] if j is None else t[j]
    return float(end - t[i])


def study_market(slug, rows, tick, settle, src_kind):
    rows.sort(key=lambda r: r[0])
    t = np.array([r[0] for r in rows])
    b = np.array([r[1] for r in rows])
    a = np.array([r[3] for r in rows])
    bq = np.array([np.nan if r[2] is None else r[2] for r in rows])
    aq = np.array([np.nan if r[4] is None else r[4] for r in rows])
    has_q = not np.all(np.isnan(bq))
    mid_last = (b[-1] + a[-1]) / 2.0
    out = []
    if len(t) < 3:
        return out
    grid = np.arange(t[0], t[-1], ENTRY_GRID_S)
    for g in grid:
        i0 = int(np.searchsorted(t, g))
        if i0 >= len(t) - 1:
            break
        for side in ("YES", "NO"):
            for mode in ("taker", "maker"):
                rec = entry(t, b, a, bq, aq, has_q, i0, side, mode, tick,
                            settle, mid_last)
                if rec is not None:
                    rec.update(slug=slug, sport=sport_of(slug), src=src_kind)
                    out.append(rec)
    return out


def entry(t, b, a, bq, aq, has_q, i0, side, mode, tick, settle, mid_last):
    # ---- the first leg
    if mode == "taker":
        if side == "YES":
            px = a[i0] + tick
            if has_q and not (aq[i0] >= Q_DEPTH):
                return None
        else:
            px = (1.0 - b[i0]) + tick
            if has_q and not (bq[i0] >= Q_DEPTH):
                return None
        if px >= 1.0:
            return None
        k1 = px + fee(px)
        i1 = i0
    else:
        if side == "YES":
            x = b[i0]
            hit = a <= x - tick + 1e-9
        else:
            x = 1.0 - a[i0]
            hit = b >= a[i0] + tick - 1e-9
        i1 = first_true(hit, i0 + 1)
        if i1 is None or t[i1] - t[i0] > MAKER_FILL_WAIT_S:
            return None
        k1 = x
    t1 = t[i1]
    # ---- the completing leg, every later sample
    if side == "YES":
        k2 = (1.0 - b) + tick
        depth = bq
    else:
        k2 = a + tick
        depth = aq
    k2f = k2 + fee(k2)      # cheap: vectorised over the market's samples
    pair = k1 + k2f
    ok_px = pair < 1.0 - 1e-9
    ok = ok_px & ((depth >= Q_DEPTH) if has_q else np.ones_like(ok_px))
    res = {"side": side, "mode": mode, "k1": round(float(k1), 5),
           "t_entry": float(t[i0]), "t_fill": float(t1),
           "avail_s": float(t[-1] - t1)}
    if settle is not None:
        res["settle_val"] = settle if side == "YES" else 1.0 - settle
        res["settled"] = True
    else:
        res["settle_val"] = mid_last if side == "YES" else 1.0 - mid_last
        res["settled"] = False
    for H in HORIZONS:
        hk = "full" if H is None else str(int(H))
        if H is not None and t[-1] - t1 < H:
            res["h" + hk] = None            # censored: recording too short
            continue
        lim = len(t) if H is None else int(np.searchsorted(t, t1 + H, "right"))
        sub = ok[:lim]
        j = first_true(sub, i1 + 1)
        r = {}
        if j is not None:
            r["taker_t"] = float(t[j] - t1)
            r["taker_pair"] = float(pair[j])
            r["taker_open_s"] = run_len(t[:lim], sub, j)
        seg = pair[i1 + 1:lim]
        r["best_pair"] = float(seg.min()) if len(seg) else None
        for P in PAIR_TARGETS:
            y = math.floor((P - k1) / tick + 1e-9) * tick
            if y <= 0:
                continue
            if side == "YES":
                hitm = b[:lim] >= (1.0 - y) + tick - 1e-9
            else:
                hitm = a[:lim] <= y - tick + 1e-9
            jm = first_true(hitm, i1 + 1)
            if jm is not None:
                r["maker%.2f_t" % P] = float(t[jm] - t1)
                r["maker%.2f_pair" % P] = float(k1 + y)
        res["h" + hk] = r
    return res


# ------------------------------------------------------------------ summary
def summarize(recs, key_fn):
    groups = collections.defaultdict(list)
    for r in recs:
        groups[key_fn(r)].append(r)
    out = {}
    for g, rs in sorted(groups.items()):
        row = {"entries": len(rs), "markets": len({r["slug"] for r in rs}),
               "settled_frac": round(np.mean([r["settled"] for r in rs]), 3)}
        for H in ("300", "1800", "full"):
            v = [r for r in rs if r.get("h" + H) is not None]
            if not v:
                continue
            hh = [r["h" + H] for r in v]
            tk = [x for x in hh if "taker_t" in x]
            m99 = [x for x in hh if "maker0.99_t" in x]
            m96 = [x for x in hh if "maker0.96_t" in x]
            mk = {r["slug"] for r in v}
            mk_ww = {r["slug"] for r in v if "taker_t" in r["h" + H]}
            # P&L per contract, REPLAY: complete at first executable taker
            # win-win (else hold to settlement / last mid)
            hold = np.array([r["settle_val"] - r["k1"] for r in v])
            pol, pol96, resid = [], [], []
            for r in v:
                x = r["h" + H]
                if "taker_t" in x:
                    pol.append(1.0 - x["taker_pair"])
                else:
                    pol.append(r["settle_val"] - r["k1"])
                    resid.append(r["settle_val"] - r["k1"])
                if "maker0.96_t" in x:
                    pol96.append(1.0 - x["maker0.96_pair"])
                else:
                    pol96.append(r["settle_val"] - r["k1"])
            locks = [1.0 - x["taker_pair"] for x in tk]
            row["h" + H] = {
                "n": len(v), "markets": len(mk),
                "p_taker_ww": round(len(tk) / len(v), 3),
                "markets_with_any_taker_ww": len(mk_ww),
                "p_maker99": round(len(m99) / len(v), 3),
                "p_maker96": round(len(m96) / len(v), 3),
                "med_t_taker_s": _med([x["taker_t"] for x in tk]),
                "med_open_s": _med([x["taker_open_s"] for x in tk]),
                "p90_open_s": _q([x["taker_open_s"] for x in tk], 0.9),
                "med_lock_ct": _med(locks),
                "med_best_pair": _med([x["best_pair"] for x in hh
                                        if x.get("best_pair") is not None]),
                "p_best_pair_le_0.96": round(np.mean(
                    [x["best_pair"] <= 0.96 for x in hh
                     if x.get("best_pair") is not None]), 3),
                "replay_hold_ct": round(float(hold.mean()), 4),
                "replay_take_first_ww_ct": round(float(np.mean(pol)), 4),
                "replay_take_first_ww_t": _tstat_cluster(v, pol),
                "replay_maker96_ct": round(float(np.mean(pol96)), 4),
                "never_locked_resid_ct": round(float(np.mean(resid)), 4)
                if resid else None,
                "never_locked_n": len(resid),
            }
        out[g] = row
    return out


def _med(x):
    x = [v for v in x if v is not None]
    return None if not x else round(float(np.median(x)), 4)


def _q(x, q):
    x = [v for v in x if v is not None]
    return None if not x else round(float(np.quantile(x, q)), 1)


def _tstat_cluster(v, pol):
    """t of the mean with market-clustered SE (entries in one market are
    heavily overlapping, so per-entry SE would overstate precision)."""
    by = collections.defaultdict(list)
    for r, p in zip(v, pol):
        by[r["slug"]].append(p)
    m = np.array([np.mean(x) for x in by.values()])
    if len(m) < 3 or m.std(ddof=1) == 0:
        return None
    return round(float(m.mean() / (m.std(ddof=1) / math.sqrt(len(m)))), 2)


# ------------------------------------------------- the bot's own fills
def actual_fills(osdir, store, st):
    """Every bot FILL 14-30 Nov: after the fill, did the logged quotes ever
    show an executable taker completion (pair < 1 incl. full fee) or a
    conservative maker completion at <= 0.96, per sport?  Event series:
    quotes between log events are unseen (both directions)."""
    fills = json.load(open(os.path.join(osdir, "fills.json")))
    rows = []
    for f in fills:
        s = f["slug"]
        ser = sorted(store.get(s, []), key=lambda r: r[0])
        if not ser:
            continue
        tf = iso(f["t"])
        after = [r for r in ser if r[0] > tf]
        if not after:
            rows.append({"slug": s, "sport": sport_of(s), "quotes_after": 0})
            continue
        px = float(f["px"])
        tick = tick_of([r[1] for r in ser] + [r[3] for r in ser])
        best, first_t, m96 = None, None, None
        for r in after:
            k2 = ((1.0 - r[1]) if f["side"] == "YES" else r[3]) + tick
            pr = px + k2 + THETA * k2 * (1 - k2)
            if best is None or pr < best:
                best = pr
            if pr < 1.0 and first_t is None:
                first_t = r[0] - tf
            y = math.floor((0.96 - px) / tick + 1e-9) * tick
            if m96 is None and y > 0:
                if (f["side"] == "YES" and r[1] >= 1 - y + tick) or \
                        (f["side"] == "NO" and r[3] <= y - tick):
                    m96 = r[0] - tf
        sv = st.get(s)
        rows.append({"slug": s, "sport": sport_of(s), "quotes_after": len(after),
                     "side": f["side"], "px": px, "best_pair": round(best, 4),
                     "taker_ww_t": first_t, "maker96_t": m96,
                     "settle_val": None if sv is None else
                     (sv if f["side"] == "YES" else 1 - sv)})
    agg = collections.defaultdict(list)
    for r in rows:
        agg[r["sport"]].append(r)
    out = {}
    for sp, rs in sorted(agg.items()):
        q = [r for r in rs if r["quotes_after"]]
        out[sp] = {
            "fills": len(rs), "fills_with_later_quotes": len(q),
            "markets": len({r["slug"] for r in rs}),
            "p_taker_ww_ever": round(np.mean([r["taker_ww_t"] is not None
                                              for r in q]), 3) if q else None,
            "p_maker96_ever": round(np.mean([r["maker96_t"] is not None
                                             for r in q]), 3) if q else None,
            "med_best_pair": _med([r["best_pair"] for r in q]),
            "med_t_taker_ww_s": _med([r["taker_ww_t"] for r in q
                                      if r["taker_ww_t"] is not None]),
            "never_ww_settled_n": sum(1 for r in q if r["taker_ww_t"] is None
                                      and r["settle_val"] is not None),
            "never_ww_settle_minus_px": _med([r["settle_val"] - r["px"]
                                              for r in q
                                              if r["taker_ww_t"] is None and
                                              r["settle_val"] is not None]),
        }
    return out, rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=".")
    ap.add_argument("--sev", required=True)
    ap.add_argument("--os", dest="osdir", required=True)
    ap.add_argument("--rc1", required=True)
    ap.add_argument("--out", required=True)
    A = ap.parse_args()
    os.makedirs(A.out, exist_ok=True)
    st = settlements(A.repo, A.osdir, A.rc1)
    tk = ticks(A.repo)

    tape = collections.defaultdict(list)
    load_wallets(A.repo, tape)
    load_sev(A.sev, tape)
    load_rs02(A.repo, tape)
    load_rc1(A.rc1, tape)
    ev = collections.defaultdict(list)
    load_events(A.osdir, ev)

    recs, cover = [], {}
    for kind, store in (("tape", tape), ("evlog", ev)):
        for slug, rows in store.items():
            if len(rows) < 3:
                continue
            tick = tk.get(slug) or tick_of([r[1] for r in rows] +
                                           [r[3] for r in rows])
            rs = study_market(slug, rows, tick, st.get(slug), kind)
            recs.extend(rs)
            ts = [r[0] for r in rows]
            sp = sport_of(slug)
            c = cover.setdefault((kind, sp), {"markets": 0, "hours": 0.0,
                                              "samples": 0, "settled": 0,
                                              "sources": set()})
            c["markets"] += 1
            c["hours"] += (max(ts) - min(ts)) / 3600.0
            c["samples"] += len(rows)
            c["settled"] += slug in st
            c["sources"] |= {r[5] for r in rows}
    cov = {"%s|%s" % k: dict(v, hours=round(v["hours"], 1),
                             sources=sorted(v["sources"]))
           for k, v in sorted(cover.items())}
    res = {
        "label": "REPLAY/MODELED on recorded public books. No fills, no P&L, "
                 "no rewards. Maker legs fill only on a displayed trade-through;"
                 " taker legs at displayed price + 1 tick, full fee 0.0695*p(1-p),"
                 " >= %g contracts displayed where depth is recorded." % Q_DEPTH,
        "coverage": cov,
        "by_source_sport_mode": summarize(
            recs, lambda r: "%s|%s|%s" % (r["src"], r["sport"], r["mode"])),
        "tape_all_mode": summarize(
            [r for r in recs if r["src"] == "tape"],
            lambda r: "tape|ALL|%s" % r["mode"]),
    }
    fa, fr = actual_fills(A.osdir, ev, st)
    res["bot_fills_14_30nov_evlog"] = fa
    json.dump(res, open(os.path.join(A.out, "winwin_opportunity.json"), "w"),
              indent=1, default=str)
    with gzip.open(os.path.join(A.out, "entries.jsonl.gz"), "wt") as f:
        for r in recs:
            f.write(json.dumps(r) + "\n")
    with open(os.path.join(A.out, "bot_fill_rows.jsonl"), "w") as f:
        for r in fr:
            f.write(json.dumps(r) + "\n")
    print_tables(res)


def print_tables(res):
    print(res["label"])
    print("\nCOVERAGE kind|sport: markets, hours, samples, settled, sources")
    for k, v in res["coverage"].items():
        print("  %-28s %4d mk %7.1f h %8d smp settled %3d %s" % (
            k, v["markets"], v["hours"], v["samples"], v["settled"],
            ",".join(v["sources"])))
    for sec in ("tape_all_mode", "by_source_sport_mode"):
        print("\n==", sec)
        for g, row in res[sec].items():
            for H in ("300", "1800", "full"):
                x = row.get("h" + H)
                if not x:
                    continue
                print("  %-34s H=%-4s n=%5d mk=%3d pWW=%.3f mkWW=%3d p99=%.3f "
                      "p96=%.3f t=%s open=%s/%s lock=%s best=%s pBest<=.96=%.3f "
                      "hold=%+.4f takeWW=%+.4f(t=%s) mk96=%+.4f resid=%s(n=%d)" % (
                          g, H, x["n"], x["markets"], x["p_taker_ww"],
                          x["markets_with_any_taker_ww"], x["p_maker99"],
                          x["p_maker96"], x["med_t_taker_s"], x["med_open_s"],
                          x["p90_open_s"], x["med_lock_ct"], x["med_best_pair"],
                          x["p_best_pair_le_0.96"], x["replay_hold_ct"],
                          x["replay_take_first_ww_ct"],
                          x["replay_take_first_ww_t"], x["replay_maker96_ct"],
                          x["never_locked_resid_ct"], x["never_locked_n"]))
    print("\n== bot FILLs 14-30 Nov vs later logged quotes (event series)")
    for sp, v in res["bot_fills_14_30nov_evlog"].items():
        print("  %-18s %s" % (sp, json.dumps(v)))


if __name__ == "__main__":
    main()
