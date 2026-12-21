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


def analyse(w, s0, side, px, t0, t1, tol=TOL_S, pre=True):
    """Order live on [t0, t1] (window seconds). Returns state at placement and first through/touch times.
    pre=False: only observations received at or after placement count (no carried-in book state)."""
    a0, a1 = s0 + t0 - tol, s0 + t1 + tol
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
    prev = book_at(w, a0) if pre else None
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


def assign(placed, fills, orders):
    """Final state and fills per placement. placed: [t, side, px, qty] sorted by t; fills: [t, side, qty, px];
    orders: [side, px, qty, cum, status]. Returns one dict per placement:
      status, got, t_fill, fill_px, how in EXACT | BETTER_PRICE | NO_FILL_ROW | NONE, ambiguous (bool).
    A fill is matched at the order's exact price, to the earliest unmatched fill at or after the placement and
    before the next placement with the same (side, price, qty). The better-price fallback is used only for an
    order whose final state is filled and that has no exact-price fill, and only on fills before the next
    same-side placement; it is flagged. ambiguous = more than one placement could own the fill."""
    pool = defaultdict(list)
    for o in orders:
        pool[(o[0], D(o[1]), D(o[2]))].append(o)
    used, out = set(), []
    for i, (tp, side, px, qty) in enumerate(placed):
        px, qty = D(px), D(qty)
        key = (side, px, qty)
        nxt_key = next((p[0] for p in placed[i + 1:] if (p[1], D(p[2]), D(p[3])) == key), float("inf"))
        nxt_side = next((p[0] for p in placed[i + 1:] if p[1] == side), float("inf"))
        exact = [j for j, f in enumerate(fills) if j not in used and f[1] == side and D(f[3]) == px
                 and tp - 0.01 <= f[0] <= nxt_key]
        cands = pool[key]
        pick = next((o for o in cands if (float(o[3]) > 0) == bool(exact)), None) or (cands[0] if cands else None)
        if pick is not None:
            cands.remove(pick)
        status = pick[4] if pick is not None else "UNKNOWN"
        cum = D(pick[3]) if pick is not None else D(0)
        how, js = "NONE", []
        if cum > 0:
            how, js = "EXACT", exact
            if not js:
                js = [j for j, f in enumerate(fills) if j not in used and f[1] == side and D(f[3]) < px
                      and tp - 0.01 <= f[0] <= nxt_side]
                how = "BETTER_PRICE" if js else "NO_FILL_ROW"
        got, tf, fpx = D(0), None, None
        for j in js:
            if got >= cum:
                break
            used.add(j)
            got += D(fills[j][2])
            tf = fills[j][0] if tf is None else tf
            fpx = D(fills[j][3])
        amb = cum > 0 and bool(js) and sum(
            1 for k, p in enumerate(placed) if p[1] == side and p[0] <= fills[js[0]][0] + 0.01
            and (D(p[2]) == D(fills[js[0]][3]) if how == "EXACT" else D(p[2]) > D(fills[js[0]][3]))
            and (k == i or (how == "EXACT" and (p[1], D(p[2]), D(p[3])) == key))) > 1
        out.append({"status": status, "got": got, "t_fill": tf, "fill_px": fpx, "how": how, "ambiguous": bool(amb),
                    "next_same_side": None if nxt_side == float("inf") else nxt_side})
    return out, len(fills) - len(used)


def main(argv):
    files = argv[1:argv.index("--fixture")]
    fx = json.load(open(argv[argv.index("--fixture") + 1]))
    W = load(files)
    rows, unmatched = [], 0
    for hhmm, v in sorted(fx.items()):
        w = W.get(f"cpc-btc-updown-5m-2026-12-14-{hhmm}z")
        if w is None or w["start"] is None or not w["depth"]:
            rows.append({"window": hhmm, "missing": True})
            continue
        s0 = w["start"]
        placed = sorted(v["placed"], key=lambda x: x[0])
        fills = sorted(v["fills"], key=lambda x: x[0])
        asg, left = assign(placed, fills, v["orders"])
        unmatched += left
        hold = {"UP": D(0), "DOWN": D(0)}
        for (tp, side, px, qty), a in zip(placed, asg):
            px, qty = D(px), D(qty)
            grp = ("REJECTED" if a["status"] == "REJECTED" else
                   "FILLED_TIMED" if a["status"] == "FILLED" and a["t_fill"] is not None else
                   "FILLED_TIMING_UNKNOWN" if a["status"] == "FILLED" else
                   "CANCELED_ZERO_FILL" if a["status"] == "CANCELED" and a["got"] == 0 else "OTHER")
            ends = {"fill": a["t_fill"], "next_same_side": a["next_same_side"] or 295.0, "window": 295.0}
            t1 = a["t_fill"] if grp == "FILLED_TIMED" else ends["next_same_side"]
            r = {"window": hhmm, "side": side, "px": str(px), "qty": str(qty), "t_place": tp, "status": a["status"],
                 "group": grp, "how": a["how"], "ambiguous": a["ambiguous"], "t_fill": a["t_fill"],
                 "fill_px": None if a["fill_px"] is None else str(a["fill_px"])}
            for name, tol, pre, end in (("tol1", TOL_S, True, t1), ("tol0", 0.0, False, t1),
                                        ("tol1_to_window_end", TOL_S, True, 295.0),
                                        ("tol0_to_window_end", 0.0, False, 295.0)):
                x = analyse(w, s0, side, px, tp, end, tol, pre)
                cls = ("CROSSING_AT_PLACEMENT" if x["rel"] == "CROSSING" else "THROUGH" if x["through"] is not None
                       else "TOUCH" if x["touch"] is not None else "NEITHER")
                r[name] = {"class": cls, "t_through": None if x["through"] is None else round(x["through"], 2),
                           "t_touch": None if x["touch"] is None else round(x["touch"], 2)}
                if name == "tol1":
                    r.update(bid_at_place=str(x["bid0"]), ask_at_place=str(x["ask0"]), vs_book=x["rel"])
                    for back in (1.0, 2.0):
                        bk = book_at(w, s0 + tp - back)
                        if bk is not None and x["bid0"] is not None:
                            b = bk[1] if side == UP else 1 - bk[2]
                            r[f"ticks_behind_{int(back)}s_before"] = int(((b - px) * 100).to_integral_value())
                    if x["bid0"] is not None:
                        r["ticks_behind_at_place"] = int(((x["bid0"] - px) * 100).to_integral_value())
            rows.append(r)
    ok = [r for r in rows if not r.get("missing")]

    def tab(g, name):
        return dict(Counter(r[name]["class"] for r in g))
    S = {"windows": len(fx), "windows_with_data": len({r["window"] for r in ok}), "placements": len(ok),
         "status": dict(Counter(r["status"] for r in ok)), "group": dict(Counter(r["group"] for r in ok)),
         "matching": {"how": dict(Counter(r["how"] for r in ok)), "ambiguous": sum(r["ambiguous"] for r in ok),
                      "fill_rows_unmatched": unmatched},
         "tolerance_s": TOL_S}
    rest = [r for r in ok if r["vs_book"] != "CROSSING"]
    S["crossing_at_placement"] = dict(Counter(r["group"] for r in ok if r["vs_book"] == "CROSSING"))
    for g in ("FILLED_TIMED", "FILLED_TIMING_UNKNOWN", "CANCELED_ZERO_FILL", "REJECTED"):
        gg = [r for r in rest if r["group"] == g]
        S[g] = {"n": len(gg), "vs_book": dict(Counter(r["vs_book"] for r in gg)),
                "ticks_behind_at_place_median": sorted(r["ticks_behind_at_place"] for r in gg)[len(gg) // 2] if gg else None,
                "ticks_behind_changed_in_prior_2s": sum(1 for r in gg if r.get("ticks_behind_2s_before") is not None
                                                        and r["ticks_behind_2s_before"] != r["ticks_behind_at_place"]),
                "to_fill_or_next_same_side": {"tol1": tab(gg, "tol1"), "tol0_no_pre_placement": tab(gg, "tol0")},
                "to_window_end": {"tol1": tab(gg, "tol1_to_window_end"), "tol0_no_pre_placement": tab(gg, "tol0_to_window_end")}}
    # one outstanding order per side? a same-side placement while an earlier same-side order is not yet filled
    S["same_side_overlap_possible"] = "not provable from the fixture: it has no cancel times"
    json.dump({"summary": S, "orders": rows}, open(argv[argv.index("--out") + 1], "w"), indent=1, default=str)
    print(json.dumps(S, default=str))


if __name__ == "__main__":
    main(sys.argv)
