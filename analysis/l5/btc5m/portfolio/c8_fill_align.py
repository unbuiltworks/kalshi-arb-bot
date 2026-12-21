"""OFFLINE. Campaign 8 (2026-12-14) own orders aligned with the recorder's public depth and trades.
Inputs: tests/fixtures/l5_c8_actions_20261214.json (placements, fills, final order states; window-relative
seconds) and the exported calib hour files (PRIVATE recorder data, not committed).
For each order, in its own side's price terms (DOWN = 1 - UP book):
  THROUGH  the opposite best ask was at or below our price at some receipt time while the order was live
           (the replay's fill rule);
  TOUCH    not through, but a public trade printed at or below our price while live;
  NEITHER  no such book state or print.
Cancel times are not in the fixture: a canceled order's live interval is bounded above by the next placement
on the same side, else 295 s. Clock offset between the lane and the recorder is unknown: TOL_S is applied.
  python -I analysis/l5/btc5m/portfolio/c8_fill_align.py <calib .jsonl>... --fixture <json> --out <json>
"""
import bisect
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal as D

TOL_S = 1.0
UP = "UP"


def side_px(side, up_px):
    return up_px if side == UP else 1 - up_px


def load(files):
    W = defaultdict(lambda: {"depth": [], "trades": [], "start": None})
    for f in files:
        for line in open(f):
            r = json.loads(line)
            k = r.get("kind")
            if k == "depth" and r["bids"] and r["asks"]:
                W[r["slug"]]["depth"].append((r["recv_t"], D(r["bids"][0][0]), D(r["asks"][0][0]),
                                              r["bids"], r["asks"]))
            elif k == "trade":
                W[r["slug"]]["trades"].append((r["recv_t"], D(r["price"]), D(r["qty"]), r.get("event_time")))
            elif k == "strike":
                W[r["slug"]]["start"] = r["window_start"]
    for w in W.values():
        w["depth"].sort(key=lambda x: x[0])
        w["trades"].sort(key=lambda x: x[0])
    return W


def book_at(w, t):
    ts = [d[0] for d in w["depth"]]
    i = bisect.bisect_right(ts, t) - 1
    return None if i < 0 else w["depth"][i]


def analyse(w, s0, side, px, t0, t1):
    """Order live on [t0, t1] (window seconds). Returns state at placement and first through/touch times."""
    a0, a1 = s0 + t0 - TOL_S, s0 + t1 + TOL_S
    bk = book_at(w, s0 + t0)
    out = {"bid0": None, "ask0": None, "rel": None, "ahead": None}
    if bk is not None:
        bid, ask = (bk[1], bk[2]) if side == UP else (1 - bk[2], 1 - bk[1])
        out["bid0"], out["ask0"] = bid, ask
        out["rel"] = "CROSSING" if px >= ask else "IMPROVES" if px > bid else "JOINS" if px == bid else "BEHIND"
        lv = bk[3] if side == UP else bk[4]
        want = px if side == UP else 1 - px
        out["ahead"] = next((D(q) for p, q in lv if D(p) == want), D(0))
    through = None
    prev = book_at(w, a0)
    seq = ([prev] if prev is not None else []) + [d for d in w["depth"] if a0 < d[0] <= a1]
    for d in seq:
        ask = d[2] if side == UP else 1 - d[1]
        if ask <= px:
            through = max(d[0], a0) - s0
            break
    touch, vol = None, D(0)
    for t, p, q, _ in w["trades"]:
        if a0 <= t <= a1 and side_px(side, p) <= px:
            vol += q
            if touch is None:
                touch = t - s0
    out.update(through=through, touch=touch, vol=vol)
    return out


def main(argv):
    files = argv[1:argv.index("--fixture")]
    fx = json.load(open(argv[argv.index("--fixture") + 1]))
    W = load(files)
    rows = []
    lat = []
    for w in W.values():
        for t, _, _, ev in w["trades"]:
            if ev:
                import datetime as dt
                e = dt.datetime.fromisoformat(ev[:26].rstrip("Z") + "+00:00").timestamp()
                lat.append(t - e)
    for hhmm, v in sorted(fx.items()):
        slug = f"cpc-btc-updown-5m-2026-12-14-{hhmm}z"
        w = W.get(slug)
        if w is None or w["start"] is None or not w["depth"]:
            rows.append({"window": hhmm, "missing": True})
            continue
        s0 = w["start"]
        placed = sorted(v["placed"], key=lambda x: x[0])
        fills = sorted(v["fills"], key=lambda x: x[0])
        used = set()
        # final state per placement: orders are keyed by (side, price, qty); same-key orders are assigned in
        # time order, FILLED to the placements that have an exact-price fill after them
        pool = defaultdict(list)
        for o in v["orders"]:
            pool[(o[0], D(o[1]), D(o[2]))].append(o)
        assign = {}
        for i, (tp, side, px, qty) in enumerate(placed):
            px, qty = D(px), D(qty)
            cands = pool[(side, px, qty)]
            nxt_same = next((p[0] for p in placed[i + 1:] if (p[1], D(p[2]), D(p[3])) == (side, px, qty)), 1e9)
            js = [j for j, f in enumerate(fills) if j not in used and f[1] == side and tp - 0.01 <= f[0] <= nxt_same
                  and (D(f[3]) == px)]
            want = "FILLED" if js else None
            pick = next((o for o in cands if want and float(o[3]) > 0), None) or \
                next((o for o in cands if not want and float(o[3]) == 0), None) or (cands[0] if cands else None)
            if pick is not None:
                cands.remove(pick)
            got = D(0)
            tf = fpx = None
            if pick is not None and float(pick[3]) > 0:
                if not js:      # taker fill at a better price than the limit
                    js = [j for j, f in enumerate(fills) if j not in used and f[1] == side and f[0] >= tp - 0.01
                          and D(f[3]) <= px]
                for j in js:
                    if got >= D(pick[3]):
                        break
                    used.add(j)
                    got += D(fills[j][2])
                    tf = fills[j][0] if tf is None else tf
                    fpx = D(fills[j][3])
            assign[i] = (pick[4] if pick is not None else "UNKNOWN", got, tf, fpx)
        for i, (tp, side, px, qty) in enumerate(placed):
            px, qty = D(px), D(qty)
            status, got, tf, fpx = assign[i]
            nxt = next((p[0] for p in placed[i + 1:] if p[1] == side), None)
            filled = got > 0
            t1 = tf if filled else (nxt if nxt is not None else 295.0)
            a = analyse(w, s0, side, px, tp, t1)
            late = analyse(w, s0, side, px, tp, 295.0) if filled else a
            if a["rel"] == "CROSSING":
                cls = "CROSSING_AT_PLACEMENT"
            elif a["through"] is not None:
                cls = "THROUGH"
            elif a["touch"] is not None:
                cls = "TOUCH"
            else:
                cls = "NEITHER"
            rows.append({
                "window": hhmm, "side": side, "px": str(px), "qty": str(qty), "t_place": tp, "status": status,
                "filled": filled, "filled_qty": str(got), "t_fill": tf, "live_s": round(t1 - tp, 2),
                "fill_px": str(fpx) if filled else None,
                "bid_at_place": str(a["bid0"]), "ask_at_place": str(a["ask0"]), "vs_book": a["rel"],
                "displayed_at_our_price": str(a["ahead"]), "class": cls,
                "t_through": None if a["through"] is None else round(a["through"], 2),
                "t_touch": None if a["touch"] is None else round(a["touch"], 2),
                "public_qty_at_or_below_px": str(a["vol"]),
                "replay_rule_fill_t_by_295": None if late["through"] is None else round(late["through"], 2)})
        rows[-1]["unmatched_fills"] = len(fills) - len(used) if len(fills) != len(used) else 0
    ok = [r for r in rows if not r.get("missing")]

    def tab(g):
        return {"n": len(g), "class": dict(Counter(r["class"] for r in g)),
                "vs_book": dict(Counter(r["vs_book"] for r in g))}
    S_status = dict(Counter(r["status"] for r in ok))
    rej = [r for r in ok if r["status"] == "REJECTED"]
    ok_all, ok = ok, [r for r in ok if r["status"] in ("FILLED", "CANCELED")]
    rest = [r for r in ok if r["vs_book"] != "CROSSING"]
    f_, c_ = [r for r in rest if r["filled"]], [r for r in rest if not r["filled"]]
    dly = sorted(r["replay_rule_fill_t_by_295"] - r["t_fill"] for r in f_ if r["replay_rule_fill_t_by_295"] is not None)
    lat.sort()
    S = {
        "windows": len(fx), "windows_with_data": len({r["window"] for r in ok}),
        "missing_windows": [r["window"] for r in rows if r.get("missing")],
        "placements": len(ok_all), "status": S_status, "rejected": tab(rej),
        "orders": len(ok), "unmatched_fills": sum(r.get("unmatched_fills", 0) for r in ok_all),
        "crossing_at_placement": tab([r for r in ok if r["vs_book"] == "CROSSING"]),
        "resting_filled": tab(f_), "resting_not_filled": tab(c_),
        "replay_rule_on_resting_filled": {
            "would_fill_by_actual_fill_time": sum(1 for r in f_ if r["class"] == "THROUGH"),
            "would_fill_later_in_window": sum(1 for r in f_ if r["class"] != "THROUGH" and r["replay_rule_fill_t_by_295"] is not None),
            "would_never_fill": sum(1 for r in f_ if r["replay_rule_fill_t_by_295"] is None),
            "delay_s_when_it_fills": {"n": len(dly), "median": dly[len(dly) // 2] if dly else None,
                                      "max": dly[-1] if dly else None}},
        "replay_rule_on_resting_not_filled": {
            "would_fill_within_upper_bound_interval": sum(1 for r in c_ if r["class"] == "THROUGH"),
            "would_not_fill": sum(1 for r in c_ if r["class"] != "THROUGH")},
        "trade_receipt_minus_event_s": None if not lat else {
            "n": len(lat), "p50": round(lat[len(lat) // 2], 3), "p95": round(lat[int(len(lat) * .95)], 3),
            "max": round(lat[-1], 3)},
        "tolerance_s": TOL_S}
    json.dump({"summary": S, "orders": rows}, open(argv[argv.index("--out") + 1], "w"), indent=1, default=str)
    print(json.dumps(S, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv)
