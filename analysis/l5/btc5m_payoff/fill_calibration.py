"""Maker-fill calibration: venue-confirmed BTC5m live orders vs the replay's
fill models, judged on the books the live lane itself recorded each step.

For every live resting BUY: lifetime = placement step -> (fill | cancel |
last step). Model fill if, at any later step book in that lifetime, the
order's side ask is <= px - 1 tick (TRADE-THROUGH, the replay default) or
<= px (TOUCH). Compared with whether the venue actually filled it.
Usage: fill_calibration.py <evidence dir> <out.json>"""
import json
import os
import sys

EV, OUT = sys.argv[1], sys.argv[2]
TICK = 0.01


def windows():
    for z in ("1420z", "1705z"):
        st = [json.loads(x) for x in open(os.path.join(EV, "window_%s_steps.jsonl" % z))]
        yield "2026-11-20-" + z, st
    d = json.load(open(os.path.join(EV, "live_windows_20261121.json")))
    for k, st in d["steps"].items():
        yield k, st


def side_ask(s, side):
    b, a = float(s["bid"]), float(s["ask"])
    return a if side == "UP" else round(1 - b, 4)


def side_bid(s, side):
    b, a = float(s["bid"]), float(s["ask"])
    return b if side == "UP" else round(1 - a, 4)


rows = []
for name, st in windows():
    st = [s for s in st if s.get("bid") and s.get("ask")]
    live = {}
    for i, s in enumerate(st):
        for f in s.get("fills") or []:
            oid = f[3]
            if oid in live:
                live[oid]["end"], live[oid]["filled"] = i, True
                live[oid]["fill_qty"] = float(f[1])
        for oid in s.get("cancelled") or []:
            if oid in live and live[oid]["end"] is None:
                live[oid]["end"] = i
        for side, px, q, oid in s.get("placed") or []:
            px = float(px)
            live[oid] = {"w": name, "side": side, "px": px, "qty": float(q),
                         "start": i, "end": None, "filled": False,
                         "at_bid": abs(px - side_bid(s, side)) < 1e-9,
                         "ticks_below": round((side_bid(s, side) - px) / TICK)}
    for o in live.values():
        end = o["end"] if o["end"] is not None else len(st) - 1
        span = st[o["start"] + 1:end + 1]
        o["steps"] = len(span)
        o["tt"] = any(side_ask(s, o["side"]) <= o["px"] - TICK + 1e-9 for s in span)
        o["touch"] = any(side_ask(s, o["side"]) <= o["px"] + 1e-9 for s in span)
        rows.append(o)


def summ(rs):
    n = len(rs)
    f = sum(r["filled"] for r in rs)
    tt = sum(r["tt"] for r in rs)
    to = sum(r["touch"] for r in rs)
    return {"orders": n, "venue_filled": f, "tradethrough_filled": tt,
            "touch_filled": to,
            "filled_not_tradethrough": sum(r["filled"] and not r["tt"] for r in rs),
            "tradethrough_not_filled": sum(r["tt"] and not r["filled"] for r in rs),
            "ratio_venue_to_tradethrough": round(f / tt, 3) if tt else None,
            "ratio_venue_to_touch": round(f / to, 3) if to else None}


out = {"all": summ(rows),
       "joined_bid": summ([r for r in rows if r["at_bid"]]),
       "below_bid": summ([r for r in rows if not r["at_bid"]]),
       "by_window": {w: summ([r for r in rows if r["w"] == w])
                     for w in sorted({r["w"] for r in rows})},
       "caveat": ("books are the lane's own step snapshots (~5-8 s apart), not "
                  "a tape; a touch or trade-through between snapshots is "
                  "invisible, so model fills are LOWER bounds on both models")}
json.dump(out, open(OUT, "w"), indent=1)
print(json.dumps(out, indent=1))
