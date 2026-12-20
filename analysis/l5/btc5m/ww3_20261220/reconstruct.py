"""Offline reconstruction of first-fill recovery for btc5m-ww3-20261220-0030z.

Reads the Railway log exports (not committed: they carry order ids) and, for every
window, prints each decision step from the first one-leg fill until the light leg
filled: the executable light-side ask taken from the step's own authenticated book
(`pricing`, the same book the fallback evaluated), the existing fallback gates
(loss/ct <= 0.08 incl. exact taker fee, light <= pair_cap - heavy_avg, pair all-in
<= 1.15), what the existing trigger said, and what the r9 first-fill taker hook
(4c1074c: fee/ct <= 0.08, pair all-in <= 0.98) would have said. Quotes only: a
feasible row is a quote that was seen, never a fill.

usage: python3 reconstruct.py /path/to/ww3_0030
"""
import json
import sys
from decimal import Decimal as D

COEF, PCL, PAIR_CAP, FF_CEIL = D("0.11"), D("0.08"), D("1.15"), D("0.98")


def load(d):
    rows = []
    for f in ("step1.json", "nonstep.json"):
        for t, m in json.load(open(d + "/" + f))["rows"]["rows"]:
            k, j = m.split(" ", 1)
            try:
                rows.append((t, k, json.loads(j)))
            except ValueError:
                pass
    rows.sort(key=lambda r: r[0])
    return rows


def main(d):
    rows = load(d)
    steps = [(t, s) for t, k, s in rows if k == "L5_BTC5M_STEP"]
    for w in ("0030", "0035", "0040", "0045", "0050", "0055"):
        ws = [(t, s) for t, s in steps if s["market"].endswith(w + "z")]
        print("\n== window %s" % w)
        print("| utc | t_s | UP bid/ask | heavy@avg | light ask | loss/ct | existing gates | trigger verdict | outcome | r9 ff hook |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        held, cost = {"UP": D(0), "DOWN": D(0)}, {"UP": D(0), "DOWN": D(0)}
        first = None
        for t, s in ws:
            for side, q, px, _vid in s.get("fills") or []:
                held[side] += D(q)
                cost[side] += D(q) * D(px)
            if held["UP"] == held["DOWN"]:
                if first is not None:
                    print("| %s | %s | light leg filled -> balanced %s |" % (t[11:19], s["t_in_window_s"], held))
                    first = None
                continue
            if held["UP"] > 0 and held["DOWN"] > 0:
                continue  # accumulation phase, not a one-leg opening
            if first is None:
                first = s["t_in_window_s"]
            h = "UP" if held["UP"] > held["DOWN"] else "DOWN"
            avg = cost[h] / held[h]
            b, a = s["pricing"].get("bid"), s["pricing"].get("ask")
            if b is None or a is None:
                print("| %s | %s | book unreadable |" % (t[11:19], s["t_in_window_s"]))
                continue
            la = D(a) if h == "DOWN" else D(1) - D(b)
            fee = COEF * la * (1 - la)
            lpc = avg + la + fee - 1
            gates = []
            if la > (PAIR_CAP - avg).quantize(D("0.01"), rounding="ROUND_FLOOR"):
                gates.append("LIGHT_ABOVE_CAP")
            if avg + la + fee > PAIR_CAP:
                gates.append("PAIR>1.15")
            if lpc > PCL:
                gates.append("LOSS/CT>0.08")
            fb = (s.get("maker_hybrid") or {}).get("fallback") or {}
            ev = fb.get("eval") or {}
            ff = "PAIR_ABOVE_CEILING" if avg + la + fee > FF_CEIL else "WOULD_TRIGGER"
            print("| %s | %s | %s/%s | %s@%.4f | %s | %.4f | %s | %s | %s | %s |" % (
                t[11:19], s["t_in_window_s"], b, a, h, avg, la, lpc, ",".join(gates) or "FEASIBLE",
                ev.get("verdict"), fb.get("outcome"), ff))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/home/user/l5_durable/ww3_0030")
