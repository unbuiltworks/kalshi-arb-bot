"""Per-series economics for the crypto opportunity screen (RESEARCH ONLY).

Inputs (POLL_DIR): books.jsonl, meta.jsonl, outcomes.json (fetch_outcomes.py)
plus OUT/programmes.json (enumerate_series.py); .gz copies are accepted, so
  python3 analyze.py reports/evidence/crypto_opportunities_20261205
reproduces series_metrics.json from the committed evidence.
Output: OUT/series_metrics.json and a console table.

Every number is BOOK STATE or a MODELLED replay on public snapshots. Nothing
is a fill of ours, nothing is P&L, nothing is a paid reward.

Fill tests (both are reported):
  through  a resting maker bid at price p fills only when the opposite best
           price later reaches p (ask <= p for an UP bid). Pessimistic: every
           fill is an adverse move.
  volume   the venue's traded count rose and the last trade printed at or
           through p. Optimistic: ignores queue position.

Controller replay (sequential, one market at a time, 1 contract):
  FLAT        rest 1 UP bid at the UP best bid and 1 DOWN bid at the DOWN
              best bid (= 1 - UP best ask), repriced every snapshot
  HOLD X @p   rest one completion bid on the other side at
              min(0.96 - p, that side's best bid); no extend
  completion  +(1 - p - q); repeat from FLAT
  window end  residual leg settles at the venue outcome (SETTLED) or, for
              markets that do not resolve inside the sample, at the last
              mid (MARKED)
  no new first leg in the last max(30 s, 10% of the window).
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import math
import os
import statistics as st
import sys

sys.path.insert(0, os.path.dirname(__file__))
import gw  # noqa: E402,F401  (puts the repo on sys.path)
from src import pmus_crypto_rewards as CR  # noqa: E402

D = sys.argv[1] if len(sys.argv) > 1 else ""
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    gw.REPO, "reports/evidence/crypto_opportunities_20261205")
PAIR_CAP = 0.96
TICK = 0.01
CAL_SPORTS_POOLED = 0.365   # venue-computed / modelled, sports late Nov
WINDOW_S = {"5m": 300, "15m": 900, "1h": 3600, "1d": 86400}

PROG_OF = {
    "btc-updown-1h": "crypto_btc_updown_1h_20261110",
    "btc-updown-1d": "crypto_btc_updown_1d_20261110",
    "alt-updown-1h": "crypto_alt_updown_1h_20261110",
    "alt-updown-1d": "crypto_alt_updown_1d_20261110",
    "btc-strike-hourly": "crypto_btc_above_hr_20261110",
    "alt-strike-hourly": "crypto_alt_above_hr_20261110",
    "btc-range-hourly": "crypto_btc_range_hr_20261110",
    "alt-range-hourly": "crypto_alt_range_hr_20261110",
    "btc-strike-daily": "crypto_btc_above_day_20261110",
    "alt-strike-daily": "crypto_alt_above_day_20261110",
    "btc-range-daily": "crypto_btc_range_day_20261110",
    "alt-range-daily": "crypto_alt_range_day_20261110",
    "btc-strike-weekly": "crypto_btc_above_wk_20261110",
    "alt-strike-weekly": "crypto_alt_above_wk_20261110",
    "btc-range-weekly": "crypto_btc_range_wk_20261110",
    "alt-range-weekly": "crypto_alt_range_wk_20261110",
    "btc-hit-weekly": "crypto_btc_hit_wk_20261110",
    "alt-hit-weekly": "crypto_alt_hit_wk_20261110",
}


def ts(s):
    if not s:
        return None
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:  # noqa: BLE001
        return None


def asset_of(slug):
    for a, p in (("btc", "cpc-btc"), ("eth", "cpceth"), ("sol", "cpcsol"),
                 ("xrp", "cpcxrp")):
        if slug.startswith(p):
            return a
    return "?"


def series_key(r):
    fam = r["fam"]
    if fam.startswith("updown-"):
        return f"{asset_of(r['slug'])}-{fam}"
    return fam


def prog_key(series):
    a, rest = series.split("-", 1)
    return ("btc-" if a == "btc" else "alt-") + rest


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _open(path):
    """Plain file, or its .gz copy (the committed evidence is gzipped)."""
    import gzip
    if os.path.exists(path):
        return open(path)
    return gzip.open(path + ".gz", "rt")


def load():
    rows = collections.defaultdict(list)
    for line in _open(os.path.join(D, "books.jsonl")):
        r = json.loads(line)
        if r.get("err") or r.get("state") not in (None, "MARKET_STATE_OPEN"):
            continue
        r["bid"] = r["b"][0][0] if r.get("b") else None
        r["ask"] = r["a"][0][0] if r.get("a") else None
        r["mid"] = (r["bid"] + r["ask"]) / 2 if r["bid"] is not None and \
            r["ask"] is not None else None
        r["sh"] = f(r.get("shares"))
        r["lp"] = f(r.get("last"))
        rows[r["slug"]].append(r)
    for v in rows.values():
        v.sort(key=lambda r: r["t"])
    meta = [json.loads(l) for l in _open(os.path.join(D, "meta.jsonl"))]
    oc = json.load(_open(os.path.join(D, "outcomes.json")))["markets"]
    progs = json.load(_open(os.path.join(OUT, "programmes.json")))["rows"]
    return rows, meta, oc, progs


def up_outcome(o):
    if not o or not o.get("settled"):
        return None
    op = o.get("outcomePrices")
    try:
        if op and float(op[0]) in (0.0, 1.0) and float(op[0]) + float(op[1]) == 1.0:
            return float(op[0])
    except Exception:  # noqa: BLE001
        pass
    s = f(o.get("settlementPrice"))
    mt = o.get("marketType") or ""
    if s is None:
        return None
    if "UP_DOWN" in mt and f(o.get("priceToBeat")) is not None:
        return 1.0 if s >= f(o["priceToBeat"]) else 0.0
    if "ABOVE_BELOW" in mt and f(o.get("strike")) is not None:
        return 1.0 if s >= f(o["strike"]) else 0.0
    if "RANGE" in mt:
        lo, hi = f(o.get("rangeLower")), f(o.get("rangeUpper"))
        return 1.0 if (lo is None or s >= lo) and (hi is None or s <= hi) else 0.0
    return None


def window_bounds(slug, o, rs):
    we = ts((o or {}).get("windowEnd"))
    if we is None:
        ed = ts((o or {}).get("endDate"))
        we = (ed - 1800) if ed else rs[-1]["t"] + 1
    ws = ts((o or {}).get("windowStart"))
    return ws, we


# ------------------------------------------------------------- book stats

def depth(levels, best, ticks, is_bid):
    if best is None:
        return 0.0
    out = 0.0
    for px, q in levels:
        if (is_bid and px >= best - ticks * TICK - 1e-9) or \
                (not is_bid and px <= best + ticks * TICK + 1e-9):
            out += q
    return out


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs), 4) if xs else None


def mean(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 5) if xs else None


def book_stats(rs):
    sp, tb, ta, d5b, d5a, one, empty, zone = [], [], [], [], [], 0, 0, 0
    for r in rs:
        hb, ha = r["bid"] is not None, r["ask"] is not None
        if not hb and not ha:
            empty += 1
        elif hb != ha:
            one += 1
        if hb and ha:
            sp.append(round((r["ask"] - r["bid"]) / TICK))
            if 0.15 <= r["mid"] <= 0.85:
                zone += 1
        tb.append(r["b"][0][1] if hb else 0.0)
        ta.append(r["a"][0][1] if ha else 0.0)
        d5b.append(depth(r["b"], r["bid"], 4, True))
        d5a.append(depth(r["a"], r["ask"], 4, False))
    n = len(rs)
    return {"n_snap": n, "spread_ticks_med": med(sp),
            "spread_ticks_p75": (sorted(sp)[int(0.75 * (len(sp) - 1))] if sp else None),
            "top_qty_bid_med": med(tb), "top_qty_ask_med": med(ta),
            "depth5_bid_med": med(d5b), "depth5_ask_med": med(d5a),
            "one_sided_frac": round(one / n, 3) if n else None,
            "empty_frac": round(empty / n, 3) if n else None,
            "mid_in_15_85_frac": round(zone / n, 3) if n else None}


# ------------------------------------------------------------- prints

def mid_at(rs, i0, t, tol):
    for r in rs[i0:]:
        if r["t"] >= t and r["mid"] is not None:
            return r["mid"] if r["t"] - t <= tol else None
    return None


def print_stats(rs, we):
    vol, dur, active, n_int = 0.0, 0.0, 0, 0
    mk = {30: [], 60: []}
    mkw = {30: [0.0, 0.0], 60: [0.0, 0.0]}
    for i in range(1, len(rs)):
        a, b = rs[i - 1], rs[i]
        if a["sh"] is None or b["sh"] is None or b["t"] > we:
            continue
        dv = b["sh"] - a["sh"]
        dtt = b["t"] - a["t"]
        if dtt <= 0 or dtt > 90 or dv < 0:
            continue
        n_int += 1
        dur += dtt
        vol += dv
        if dv > 1e-9:
            active += 1
            L, m0 = b["lp"], a["mid"]
            if L is None or m0 is None or L == m0:
                continue
            sgn = 1.0 if L > m0 else -1.0       # tick rule vs prior mid
            for h in (30, 60):
                if b["t"] + h > we - 2:
                    continue
                m1 = mid_at(rs, i, b["t"] + h, 25)
                if m1 is None:
                    continue
                v = -sgn * (m1 - L)             # maker's markout
                mk[h].append(v)
                mkw[h][0] += v * dv
                mkw[h][1] += dv
    return {"intervals": n_int,
            "vol_per_min": round(vol / dur * 60, 2) if dur else None,
            "active_interval_frac": round(active / n_int, 3) if n_int else None,
            "maker_markout_30s_c": (round(100 * mean(mk[30]), 2) if mk[30] else None),
            "maker_markout_60s_c": (round(100 * mean(mk[60]), 2) if mk[60] else None),
            "maker_markout_60s_volw_c": (round(100 * mkw[60][0] / mkw[60][1], 2)
                                         if mkw[60][1] else None),
            "n_markout_60": len(mk[60])}


# ------------------------------------------------------------- replay

def filled(rs, j, side, px, test):
    """Did a resting bid (UP bid at px, or DOWN bid represented as an UP
    offer at 1-px) posted at snapshot j-1 fill by snapshot j?"""
    r, p = rs[j], rs[j - 1]
    if side == "UP":
        if test == "through":
            return r["ask"] is not None and r["ask"] <= px + 1e-9
        return (r["sh"] is not None and p["sh"] is not None and r["sh"] > p["sh"]
                and r["lp"] is not None and r["lp"] <= px + 1e-9)
    offer = 1.0 - px
    if test == "through":
        return r["bid"] is not None and r["bid"] >= offer - 1e-9
    return (r["sh"] is not None and p["sh"] is not None and r["sh"] > p["sh"]
            and r["lp"] is not None and r["lp"] >= offer - 1e-9)


def replay(rs, ws, we, out_up, test):
    """Sequential controller on one market. Returns a dict of $ results per
    contract; settlement uses out_up (None -> marked at last mid)."""
    span = (we - ws) if ws else None
    no_new = max(30.0, 0.1 * span) if span else 30.0
    valid = [r for r in rs if r["t"] < we]
    if len(valid) < 3:
        return None
    last_mid = next((r["mid"] for r in reversed(valid) if r["mid"] is not None), None)
    settle_up = out_up if out_up is not None else last_mid
    if settle_up is None:
        return None
    pairs, margin, cap = 0, 0.0, 0.0
    hold = None              # (side, px, t)
    fills = []               # (side, px, t, idx)
    quotes = {}
    for j in range(len(valid)):
        r = valid[j]
        if j > 0 and quotes:
            done = [s for s, q in quotes.items() if filled(valid, j, s, q, test)]
            if hold is None and done:
                if len(done) == 2:      # both filled in one step: a pair
                    q_up, q_dn = quotes["UP"], quotes["DOWN"]
                    pairs += 1
                    margin += 1 - q_up - q_dn
                    cap += q_up + q_dn
                    fills += [("UP", q_up, r["t"], j), ("DOWN", q_dn, r["t"], j)]
                else:
                    s = done[0]
                    hold = (s, quotes[s], r["t"])
                    cap += quotes[s]
                    fills.append((s, quotes[s], r["t"], j))
            elif hold is not None and done:
                s = done[0]
                q = quotes[s]
                pairs += 1
                margin += 1 - hold[1] - q
                cap += q
                fills.append((s, q, r["t"], j))
                hold = None
        quotes = {}
        if r["t"] >= we - 2:
            break
        up_bid = r["bid"]
        dn_bid = (1.0 - r["ask"]) if r["ask"] is not None else None
        if hold is None:
            if r["t"] < we - no_new and (ws is None or r["t"] >= ws + 5):
                if up_bid is not None and up_bid >= 0.02:
                    quotes["UP"] = up_bid
                if dn_bid is not None and dn_bid >= 0.02:
                    quotes["DOWN"] = round(dn_bid, 4)
        else:
            s, p, _ = hold
            other = "DOWN" if s == "UP" else "UP"
            touch = dn_bid if other == "DOWN" else up_bid
            q = round(PAIR_CAP - p, 4)
            if touch is not None:
                q = min(q, touch)
            if q >= 0.01:
                quotes[other] = q
    resid = 0.0
    if hold is not None:
        s, p, _ = hold
        resid = (settle_up if s == "UP" else 1 - settle_up) - p
    # 30/60 s markouts of every fill (contract mid after minus price)
    mko = {30: [], 60: []}
    for s, p, t, j in fills:
        for h in (30, 60):
            if t + h > we - 2:
                continue
            m1 = mid_at(valid, j, t + h, 25)
            if m1 is None:
                continue
            mko[h].append((m1 - p) if s == "UP" else ((1 - m1) - p))
    return {"pairs": pairs, "margin": margin, "resid": resid,
            "has_resid": hold is not None, "cap": cap, "n_fills": len(fills),
            "mk30": mko[30], "mk60": mko[60],
            "settled": out_up is not None,
            "dur_h": (min(we, valid[-1]["t"]) - valid[0]["t"]) / 3600.0}


# ------------------------------------------------------------- rewards

def programme_for(slug, series, meta, progs):
    """Terms of the programme row naming this slug if the venue listed one
    during the sample; else the series programme (flagged)."""
    seen = None
    for m in meta:
        if m.get("kind") != "incentives":
            continue
        for r in m.get("rows") or []:
            if r.get("marketSlug") == slug:
                for tp in r.get("timePeriods") or []:
                    if tp.get("status") == "active":
                        seen = tp
    pid = PROG_OF.get(prog_key(series))
    if seen:
        return seen, "slug_row_listed"
    if not pid:
        return None, "no_programme"
    for r in progs:
        for tp in r.get("timePeriods") or []:
            if tp.get("programId") == pid and tp.get("status") == "active":
                return tp, "series_programme_row_not_seen_for_slug"
    return None, "programme_not_active"


def m_sharing(pid, progs):
    return sum(1 for r in progs for tp in r.get("timePeriods") or []
               if tp.get("programId") == pid and tp.get("status") == "active")


def reward_stats(rs, prog, M):
    pays, s1, sd = 0, [], []
    for r in rs:
        md = {"bids": [{"px": p, "qty": q} for p, q in r["b"]],
              "offers": [{"px": p, "qty": q} for p, q in r["a"]]}
        q1, qd = [], []
        if r["bid"] is not None:
            q1.append(("YES", r["bid"], 1.0))
            qd.append(("YES", r["bid"], 1.0 / max(r["bid"], 0.01)))
        if r["ask"] is not None:
            q1.append(("NO", 1 - r["ask"], 1.0))
            qd.append(("NO", 1 - r["ask"], 1.0 / max(1 - r["ask"], 0.01)))
        a1 = CR.assess(md, prog, TICK, quotes=q1)
        ad = CR.assess(md, prog, TICK, quotes=qd)
        pays += 1 if a1["pays"] else 0
        s1.append(a1["share"])
        sd.append(ad["share"])
    n = len(rs)
    pool = float(prog.get("rewardPool") or 0)
    sh1, shd = (sum(s1) / n if n else 0.0), (sum(sd) / n if n else 0.0)
    return {"pays_frac": round(pays / n, 3) if n else None,
            "share_1c": round(sh1, 6), "share_1usd": round(shd, 6),
            "pool": pool, "target": prog.get("targetSize"),
            "maxSpread": prog.get("maxSpread"), "df": prog.get("discountFactor"),
            "M_sharing": M,
            # MODELLED $ per day of continuous quoting, two bases
            "usd_day_1c_per_contract_basis": round(sh1 * pool, 4),
            "usd_day_1c_shared_basis": round(sh1 * pool / max(M, 1), 5),
            "usd_day_1usd_per_contract_basis": round(shd * pool, 4),
            "usd_day_1usd_shared_basis": round(shd * pool / max(M, 1), 5)}


# ------------------------------------------------------------- main

def main():
    rows, meta, oc, progs = load()
    by_series = collections.defaultdict(list)
    for slug, rs in rows.items():
        if rs:
            by_series[series_key(rs[0])].append(slug)
    res = {}
    for series, slugs in sorted(by_series.items()):
        allrows, rep = [], {"through": [], "volume": []}
        prints = []
        rw = []
        for slug in slugs:
            rs = rows[slug]
            o = oc.get(slug)
            ws, we = window_bounds(slug, o, rs)
            rs_in = [r for r in rs if r["t"] < we]
            allrows += rs_in
            prints.append(print_stats(rs, we))
            outu = up_outcome(o)
            for test in ("through", "volume"):
                x = replay(rs, ws, we, outu, test)
                if x:
                    x["slug"] = slug
                    rep[test].append(x)
            prog, why = programme_for(slug, series, meta, progs)
            if prog and rs_in:
                M = m_sharing(prog.get("programId"), progs)
                rw.append((len(rs_in), reward_stats(rs_in, prog, M), why))
        bs = book_stats(allrows)
        # aggregate prints over markets (interval-weighted)
        tot_int = sum(p["intervals"] for p in prints) or 1
        pr = {"vol_per_min": round(sum((p["vol_per_min"] or 0) * p["intervals"]
                                       for p in prints) / tot_int, 2),
              "active_interval_frac": round(sum((p["active_interval_frac"] or 0)
                                                * p["intervals"] for p in prints)
                                            / tot_int, 3)}
        for k in ("maker_markout_30s_c", "maker_markout_60s_c"):
            vals = [(p[k], p["n_markout_60"]) for p in prints if p[k] is not None]
            w = sum(n for _, n in vals)
            pr[k] = round(sum(v * n for v, n in vals) / w, 2) if w else None
        pr["n_markout_60"] = sum(p["n_markout_60"] for p in prints)
        reps = {}
        for test, xs in rep.items():
            if not xs:
                continue
            cap = sum(x["cap"] for x in xs)
            m = sum(x["margin"] for x in xs)
            rsd = sum(x["resid"] for x in xs)
            hrs = sum(x["dur_h"] for x in xs)
            per_mk = [x["margin"] + x["resid"] for x in xs]
            se = (st.stdev(per_mk) / math.sqrt(len(per_mk))) if len(per_mk) > 1 else None
            mk60 = [v for x in xs for v in x["mk60"]]
            mk30 = [v for x in xs for v in x["mk30"]]
            reps[test] = {
                "markets": len(xs), "settled_markets": sum(x["settled"] for x in xs),
                "hours": round(hrs, 3),
                "pairs": sum(x["pairs"] for x in xs),
                "fills": sum(x["n_fills"] for x in xs),
                "resid_markets": sum(x["has_resid"] for x in xs),
                "capital_usd": round(cap, 3),
                "matched_usd": round(m, 3), "resid_usd": round(rsd, 3),
                "net_usd": round(m + rsd, 3),
                "net_per_market": round((m + rsd) / len(xs), 4),
                "net_per_market_se": round(se, 4) if se else None,
                "net_per_capital": round((m + rsd) / cap, 4) if cap else None,
                "matched_per_capital": round(m / cap, 4) if cap else None,
                "resid_per_capital": round(rsd / cap, 4) if cap else None,
                "capital_per_hour": round(cap / hrs, 3) if hrs else None,
                "fills_per_hour": round(sum(x["n_fills"] for x in xs) / hrs, 2) if hrs else None,
                "fill_markout_30s_c": round(100 * sum(mk30) / len(mk30), 2) if mk30 else None,
                "fill_markout_60s_c": round(100 * sum(mk60) / len(mk60), 2) if mk60 else None,
                "n_fill_markout_60": len(mk60)}
        rws = None
        if rw:
            n = sum(k for k, _, _ in rw)
            keys = ("pays_frac", "share_1c", "share_1usd",
                    "usd_day_1c_per_contract_basis", "usd_day_1c_shared_basis",
                    "usd_day_1usd_per_contract_basis", "usd_day_1usd_shared_basis")
            rws = {k: round(sum(s[k] * w for w, s, _ in rw) / n, 6) for k in keys}
            s0 = rw[0][1]
            rws.update({k: s0[k] for k in ("pool", "target", "maxSpread", "df",
                                            "M_sharing")})
            rws["programme_evidence"] = sorted({w for _, _, w in rw})
            rws["usd_day_1c_cal_sports_pooled_shared"] = round(
                rws["usd_day_1c_shared_basis"] * CAL_SPORTS_POOLED, 5)
            rws["usd_day_1c_cal_sports_pooled_per_contract"] = round(
                rws["usd_day_1c_per_contract_basis"] * CAL_SPORTS_POOLED, 4)
        res[series] = {"markets": slugs, "book": bs, "prints": pr,
                       "replay": reps, "reward": rws}
    json.dump({"label": "BOOK STATE + MODELLED replay on public snapshots; "
                        "never a fill, never P&L, never a paid reward",
               "pair_cap": PAIR_CAP, "series": res},
              open(os.path.join(OUT, "series_metrics.json"), "w"), indent=1)
    hdr = ("series", "snap", "sprd", "top b/a", "d5 b/a", "1side", "zone",
           "vol/min", "mk60c", "thr net/$", "thr mk60", "vol net/$", "fills/h",
           "pays", "rw1c$d sh/pc")
    print(" | ".join(hdr))
    for s, r in res.items():
        b, p, t, v, w = r["book"], r["prints"], r["replay"].get("through", {}), \
            r["replay"].get("volume", {}), r["reward"] or {}
        print(" | ".join(str(x) for x in (
            s, b["n_snap"], b["spread_ticks_med"],
            f"{b['top_qty_bid_med']}/{b['top_qty_ask_med']}",
            f"{b['depth5_bid_med']}/{b['depth5_ask_med']}",
            b["one_sided_frac"], b["mid_in_15_85_frac"], p["vol_per_min"],
            p.get("maker_markout_60s_c"), t.get("net_per_capital"),
            t.get("fill_markout_60s_c"), v.get("net_per_capital"),
            t.get("fills_per_hour"), w.get("pays_frac"),
            f"{w.get('usd_day_1c_shared_basis')}/{w.get('usd_day_1c_per_contract_basis')}")))


if __name__ == "__main__":
    main()
