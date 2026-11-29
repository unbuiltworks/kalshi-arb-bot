"""Live order / fill / latency facts from a production log slice, for
calibrating the replay (29 Nov 2026, Window A, release 1c92611cf).

    python3 -I analysis/l5/sports/throughput/window_a_calibration.py \
        l1.json l2.json l3.json > WINDOW_A_CALIBRATION_20261129.txt

Input: JSON files {"deploy": [{"timestamp", "message"}]} whose messages are
`PMUS_TWO_SIDED {json}`. Read-only. Lines of any other kind are ignored and
never printed; no order id, account figure or credential is written.
LIVE figures: venue-reported fills, not realized until settlement."""
import datetime as dt
import json
import statistics
import sys
from collections import Counter

PRE = "PMUS_TWO_SIDED "


def load(paths):
    seen, out = set(), []
    for p in paths:
        for r in json.load(open(p)).get("deploy") or []:
            m = r.get("message") or ""
            if not m.startswith(PRE):
                continue
            try:
                j = json.loads(m[len(PRE):])
                t = dt.datetime.fromisoformat(j["t"]).timestamp()
            except Exception:
                continue
            k = (j.get("t"), j.get("kind"), j.get("slug"), j.get("px"),
                 j.get("side"), j.get("order_id"))
            if k in seen:
                continue
            seen.add(k)
            out.append((t, j))
    out.sort(key=lambda x: x[0])
    return out


def med(x):
    return None if not x else round(statistics.median(x), 2)


def main():
    ev = load(sys.argv[1:])
    kinds = Counter(j.get("kind") for _t, j in ev)
    orders = [(t, j) for t, j in ev if j.get("kind") == "ORDER"]
    fills = [(t, j) for t, j in ev if j.get("kind") == "FILL"]
    quotes = [(t, j) for t, j in ev if j.get("kind") == "RN1_QUOTE"]
    filled = {j["order_id"]: (t, j) for t, j in fills}
    print("LIVE log slice %s .. %s" % (
        dt.datetime.fromtimestamp(ev[0][0], dt.timezone.utc).strftime("%d %b %H:%MZ"),
        dt.datetime.fromtimestamp(ev[-1][0], dt.timezone.utc).strftime("%H:%MZ")))
    print("orders %d, fills %d, pair-locked events %d, order-not-sent %d "
          "(%s)" % (len(orders), len(fills), kinds["PAIR_LOCKED"],
                    kinds["ORDER_NOT_SENT"],
                    ", ".join("%s %d" % kv for kv in Counter(
                        j.get("why") for _t, j in ev
                        if j.get("kind") == "ORDER_NOT_SENT").items())))
    # ---- per order: placement vs the touch the decision saw, outcome
    print("\nPER ORDER (stage, side, px, qty, cents behind its touch at "
          "the decision, pause, outcome)")
    by = Counter()
    lat_place = []
    last_px = {}
    same30 = {"open": 0, "complete": 0}
    n_stage = Counter()
    for t, o in orders:
        q = [x for x in quotes if x[1]["slug"] == o["slug"] and
             x[0] <= t and t - x[0] < 15]
        beh = pause = dq = None
        if q:
            tq, qq = q[-1]
            bid, ask = float(qq["bid"]), float(qq["ask"])
            touch = bid if o["side"] == "YES" else 1 - ask
            beh = round((touch - float(o["px"])) * 100, 1)
            pause = (qq.get("pause_depth") or {}).get("reason")
            want = [w for w in [(qq.get("want") or {}).get(o["side"])] +
                    [l for l in (qq.get("ladder") or [])
                     if l["side"] == o["side"]] if w]
            if want and abs(float(want[0]["px"]) - float(o["px"])) < 1e-9:
                dq = t - tq          # the first order of the pass
                lat_place.append(dq)
        cls = "complete" if "complete" in o["stage"] else "open"
        n_stage[cls] += 1
        key = (o["slug"], o["side"], o["px"])
        if key in last_px and t - last_px[key] <= 30:
            same30[cls] += 1
        last_px[key] = t
        f = filled.get(o["order_id"])
        out = "not filled"
        if f:
            out = "FILLED after %.0f s (seen %.1f s late)" % (
                f[0] - t, f[1].get("seen_late_s") or 0)
        bucket = "unknown" if beh is None else \
            "at/inside" if beh <= 0 else "<=1c" if beh <= 1 else \
            "<=2c" if beh <= 2 else "<=5c" if beh <= 5 else ">5c"
        by[(cls, bucket, bool(f))] += 1
        print("  %s %-18s %-3s %s x%s  behind %s  pause %s  %s" % (
            dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%H:%M:%S"),
            o["stage"], o["side"], o["px"], o["qty"],
            "?" if beh is None else "%.1fc" % beh, pause or "-", out))
    print("\nFILL RATE BY CLASS AND DISTANCE BEHIND THE TOUCH")
    for cls in ("open", "complete"):
        for b in ("at/inside", "<=1c", "<=2c", "<=5c", ">5c", "unknown"):
            n = by[(cls, b, True)] + by[(cls, b, False)]
            if n:
                print("  %-8s %-9s orders %2d  filled %d" % (
                    cls, b, n, by[(cls, b, True)]))
    no, nc = n_stage["open"], n_stage["complete"]
    fo = sum(v for (c, _b, f), v in by.items() if c == "open" and f)
    fc = sum(v for (c, _b, f), v in by.items() if c == "complete" and f)
    print("  opening/extension: %d orders, %d filled (%.1f%%); completion: "
          "%d orders, %d filled (%.1f%%); all: %d / %d (%.1f%%)" % (
              no, fo, 100.0 * fo / max(no, 1), nc, fc,
              100.0 * fc / max(nc, 1), no + nc, fo + fc,
              100.0 * (fo + fc) / max(no + nc, 1)))
    print("  re-placed at the same price within 30 s: opening %d of %d "
          "(%.0f%%), completion %d of %d" % (
              same30["open"], no, 100.0 * same30["open"] / max(no, 1),
              same30["complete"], nc))
    ttf = sorted(round(filled[o["order_id"]][0] - t) for t, o in orders
                 if o["order_id"] in filled)
    print("  time from placement to fill, s: %s" % ttf)
    # ---- latencies
    print("\nLATENCY")
    print("  decision (RN1_QUOTE) -> first ORDER of the pass, s: median %s,"
          " n %d, max %s" % (med(lat_place), len(lat_place),
                             round(max(lat_place), 2) if lat_place else None))
    gaps = [round(b[0] - a[0], 2) for a, b in zip(orders, orders[1:])
            if b[0] - a[0] < 3 and a[1]["slug"] == b[1]["slug"]]
    print("  consecutive ORDERs of one pass, s apart: median %s, n %d" % (
        med(gaps), len(gaps)))
    rp = [j for _t, j in ev if j.get("kind") == "reactive_pull"]
    print("  reactive cancel: %s" % [
        {k: j.get(k) for k in ("latency_ms", "queue_ms", "cancel_ms",
                               "legs")} for j in rp])
    late = [j.get("seen_late_s") for _t, j in fills]
    print("  fill seen late, s: %s (median %s)" % (late, med(late)))
    nxt = []
    for t, f in fills:
        after = [x for x in orders if x[0] > t and
                 x[1]["slug"] == f["slug"]]
        if after:
            nxt.append((round(after[0][0] - t, 2), after[0][1]["stage"]))
    print("  FILL -> next ORDER in that market, s: %s" % nxt)
    for t, j in ev:
        if j.get("kind") == "PAIR_LOCKED":
            after = [x for x in orders if x[0] > t and
                     x[1]["slug"] == j["slug"]]
            print("  PAIR_LOCKED (pairs %s, avg pair cost %s) -> next "
                  "ORDER %s s (%s)" % (
                      j.get("pairs"), j.get("avg_pair_cost"),
                      round(after[0][0] - t, 2) if after else None,
                      after[0][1]["stage"] if after else None))
    ns = [(t, j) for t, j in ev if j.get("kind") == "ORDER_NOT_SENT"]
    d = []
    for t, j in ns:
        after = [x for x in orders if x[0] > t and
                 x[1]["slug"] == j["slug"] and x[1]["stage"] == j["stage"]]
        d.append((j["stage"], round(after[0][0] - t, 2) if after else None))
    print("  ORDER_NOT_SENT (request budget) -> that order finally sent, "
          "s: %s" % d)
    # ---- why a wanted opening disappeared (decision log)
    why = Counter()
    for _t, j in quotes:
        for s_, w in (j.get("why") or {}).items():
            if w:
                why[str(w).split(":")[0] + (":" + str(w).split(":")[1]
                    if str(w).startswith("directional") else "")] += 1
        if j.get("block"):
            why["block:" + str(j["block"]).split(":")[0]] += 1
    print("\nWHY A SIDE HAD NO OPENING TARGET (decision records, %d): %s"
          % (len(quotes), dict(why.most_common(12))))
    hb = [j for _t, j in ev if j.get("kind") == "heartbeat" and
          j.get("venue_requests")]
    if hb:
        vr = hb[-1]["venue_requests"]
        print("\nREQUESTS (last heartbeat): budget %s/s, sent %s/s, by "
              "route %s, deferred %s" % (
                  vr.get("rps_budget"), vr.get("sent_rps"),
                  vr.get("by_route"), vr.get("deferred_by_route")))


if __name__ == "__main__":
    main()
