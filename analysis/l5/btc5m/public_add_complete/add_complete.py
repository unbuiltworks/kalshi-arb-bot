"""OFFLINE measurement on recorded PUBLIC market data (not our fills, not realized profit).

Question (Campaign 8 pattern): after a cheap-side maker add of 0.12, how often would the complement have been
fillable at a pair cost <= CAP, how fast, and what do completed pairs and unmatched adds net at settlement?

Fill rule for a resting BUY: a public trade strictly THROUGH the price fills it (STRICT). A trade only AT the
price is ambiguous (queue position unknown): counted as a fill only in the LOOSE variant; sequences whose
outcome differs between the two are reported as UNKNOWN. Book and trades are the UP book of each window;
DOWN bid = 1 - UP ask. Maker fee 0; no rebate or reward.
"""
import gzip, glob, json, sys, bisect, collections, datetime as dt, statistics as st

import os
CAP = float(os.environ.get("AC_CAP", "0.96")); CHEAP_MAX = float(os.environ.get("AC_CHEAP", "0.40"))
ADD_REST_S = float(os.environ.get("AC_REST", "20"))
QTY, T0, T_LAST_ADD, T_END = 0.12, 30.0, 200.0, 270.0

def ep(iso):
    return dt.datetime.fromisoformat(iso[:26].rstrip("Z") + "+00:00").timestamp() if iso else None

W = collections.defaultdict(lambda: {"depth": [], "trades": [], "strike": None, "settle": None})
lat, clock, idx = [], [], []
for f in sorted(glob.glob(sys.argv[1] + "/btc5m_*.jsonl.gz")):
    for line in gzip.open(f, "rt"):
        r = json.loads(line); k = r["kind"]
        if k == "depth":
            b, a = r["bids"], r["asks"]
            W[r["slug"]]["depth"].append((r["recv_t"], float(b[0][0]) if b else None, float(a[0][0]) if a else None))
        elif k == "trade":
            et = ep(r.get("event_time"))
            if et is not None: lat.append(r["recv_t"] - et)
            W[r["slug"]]["trades"].append((et if et is not None else r["recv_t"], float(r["price"]), float(r["qty"])))
        elif k == "strike": W[r["slug"]]["strike"] = r
        elif k == "settle": W[r["slug"]]["settle"] = r
        elif k == "clock": clock.append(r["recv_t"] - r["server_date_s"])
        elif k == "index": idx.append(r["event_ts"])

def book_at(dep, ts, t):
    i = bisect.bisect_right(ts, t) - 1
    return dep[i] if i >= 0 else None

def first_fill(trades, tt, side, px, t_from, t_to, loose):
    """side UP: buy UP at px. side DOWN: buy DOWN at px == sell UP at 1-px."""
    i = bisect.bisect_right(tt, t_from)
    while i < len(trades) and trades[i][0] <= t_to:
        p = trades[i][1]
        if side == "UP":
            if p < px - 1e-9 or (loose and abs(p - px) < 1e-9): return trades[i][0]
        else:
            lim = 1 - px
            if p > lim + 1e-9 or (loose and abs(p - lim) < 1e-9): return trades[i][0]
        i += 1
    return None

def run(w, loose):
    dep, tr = w["depth"], w["trades"]; ts = [d[0] for d in dep]; tt = [x[0] for x in tr]
    s0, win = w["strike"]["window_start"], w["winner"]
    out, t = [], T0
    while t <= T_LAST_ADD:
        bk = book_at(dep, ts, s0 + t)
        if not bk or bk[1] is None or bk[2] is None: t += 5; continue
        bid = {"UP": bk[1], "DOWN": round(1 - bk[2], 4)}
        side = min(bid, key=bid.get)
        p1 = bid[side]
        if not (0.02 <= p1 <= CHEAP_MAX): t += 5; continue
        f1 = first_fill(tr, tt, side, p1, s0 + t, s0 + t + ADD_REST_S, loose)
        if f1 is None:
            # the bid rested for ADD_REST_S and expired unfilled: the next decision is after its expiry, so no
            # later trade can influence an earlier submission (look-ahead fix, issue #251 7921528666)
            out.append({"t": t, "side": side, "p1": p1, "res": "ADD_NOT_FILLED"}); t += ADD_REST_S; continue
        other = "DOWN" if side == "UP" else "UP"
        bk2 = book_at(dep, ts, f1)
        ob = bk2[1] if other == "UP" else round(1 - bk2[2], 4)
        c = round(min(ob, CAP - p1), 2)
        f2 = first_fill(tr, tt, other, c, f1, s0 + T_END, loose) if c >= 0.01 else None
        rec = {"t": t, "side": side, "p1": p1, "t_add": f1 - s0, "c": c, "at_bid": abs(c - ob) < 1e-9}
        if f2 is not None:
            rec.update(res="PAIR", t_pair=f2 - s0, pnl=QTY * (1 - p1 - c)); out.append(rec)
            t = (int((f2 - s0) // 5) + 1) * 5.0
        else:
            rec.update(res="UNMATCHED", pnl=QTY * ((1.0 if win == side else 0.0) - p1)); out.append(rec); break
    return out

good, excl = {}, collections.Counter()
for slug, w in W.items():
    if not w["strike"] or not w["settle"]: excl["no_strike_or_settle"] += 1; continue
    s0 = w["strike"]["window_start"]; ts = [d[0] for d in w["depth"] if s0 <= d[0] <= s0 + 300]
    if not ts or ts[0] - s0 > 10: excl["depth_starts_late"] += 1; continue
    if max(b - a for a, b in zip(ts, ts[1:] + [s0 + 300])) > 30: excl["depth_gap_over_30s"] += 1; continue
    sp, k = float(w["settle"]["settlement_price"]), float(w["settle"]["price_to_beat"])
    if abs(k - float(w["strike"]["price_to_beat"])) > 1e-6: excl["strike_mismatch"] += 1; continue
    if sp == k: excl["tie"] += 1; continue
    w["winner"] = "UP" if sp > k else "DOWN"; w["depth"].sort(); w["trades"].sort(); good[slug] = w

lat.sort(); q = lambda v, p: v[int(p * (len(v) - 1))]
idx = sorted(set(idx)); miss = sum(1 for a, b in zip(idx, idx[1:]) if b - a > 1)
rep = {"windows_total": len(W), "windows_used": len(good), "excluded": dict(excl),
       "trade_recv_minus_event_s": {"n": len(lat), "p01": q(lat, .01), "p50": q(lat, .5), "p99": q(lat, .99), "max": lat[-1], "min": lat[0]},
       "clock_recv_minus_server_date_s": {"n": len(clock), "min": min(clock), "max": max(clock)},
       "index_seconds": len(idx), "index_breaks": miss}
res = {}
for name, loose in (("STRICT", False), ("LOOSE", True)):
    seqs = {s: run(w, loose) for s, w in good.items()}
    al = [x for v in seqs.values() for x in v]
    pr = [x for x in al if x["res"] == "PAIR"]; um = [x for x in al if x["res"] == "UNMATCHED"]; nf = [x for x in al if x["res"] == "ADD_NOT_FILLED"]
    gap = sorted(x["t_pair"] - x["t_add"] for x in pr)
    perw = [sum(x.get("pnl", 0) for x in v) for v in seqs.values()]
    res[name] = {"add_attempts": len(al), "add_not_filled": len(nf), "add_filled": len(pr) + len(um),
        "pairs": len(pr), "unmatched": len(um), "completion_rate": round(len(pr) / max(1, len(pr) + len(um)), 4),
        "pair_pnl": round(sum(x["pnl"] for x in pr), 4), "pair_avg_margin_c": round(100 * st.mean(1 - x["p1"] - x["c"] for x in pr), 2) if pr else None,
        "unmatched_pnl": round(sum(x["pnl"] for x in um), 4), "unmatched_wins": sum(1 for x in um if x["pnl"] > 0),
        "unmatched_avg_p1": round(st.mean(x["p1"] for x in um), 3) if um else None,
        "net": round(sum(perw), 4), "net_per_window": round(sum(perw) / len(perw), 5),
        "windows_with_fill": sum(1 for v in seqs.values() if any(x["res"] != "ADD_NOT_FILLED" for x in v)),
        "windows_pos": sum(1 for p in perw if p > 1e-9), "windows_neg": sum(1 for p in perw if p < -1e-9),
        "gap_s_p50": q(gap, .5) if gap else None, "gap_s_p75": q(gap, .75) if gap else None, "within_22s": sum(1 for g in gap if g <= 22),
        "complement_at_bid": sum(1 for x in pr + um if x["at_bid"])}
    res[name + "_seqs"] = seqs
rep["STRICT"], rep["LOOSE"] = res["STRICT"], res["LOOSE"]
print(json.dumps(rep))
json.dump({"report": rep, "strict": res["STRICT_seqs"], "loose": res["LOOSE_seqs"]}, open(sys.argv[2], "w"))
