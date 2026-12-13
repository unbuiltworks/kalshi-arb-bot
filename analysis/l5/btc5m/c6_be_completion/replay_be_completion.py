"""Offline replay of the C6 break-even completion rule over the Campaign 4 one-sided windows.

For every lane STEP after the first leg filled (inventory one-sided), quote
    px = min(BE_cap, light_ask - 0.01),  BE_cap = floor_cent(1 - heavy_avg - fee - margin)   (fee 0, margin 0)
using the step's own book, and compare with the recorder trade tape (UP-quoted prints). The quote is assumed
to rest from step + LAT_S until the next step + LAT_S. A print strictly THROUGH the quote (UP light: UP print
< px; DOWN light: UP print > 1 - px) is maker-fill evidence independent of queue; prints AT px are counted
separately (queue-dependent). Labels: a quote is not a fill; nothing here is realized P&L.

usage: python -I replay_be_completion.py <os7_dir>   (expects tl_<win>.txt and tr_<win>.tsv; no ids printed)
"""
import json
import re
import sys
from decimal import Decimal as D, ROUND_FLOOR

WINDOWS = ("1325", "1335", "1350", "1355", "1400", "1415", "1435")
LAT_S = 1.0
TICK = D("0.01")
STEP = re.compile(r"^(\d\d):(\d\d):(\d\d\.\d) (\d{4})z (\S+) b/a (\S+) (\S+) .*? rp=(\S*) .*?held=(\{[^}]*\})")
FILL = re.compile(r'fills=\[\["(UP|DOWN)","([0-9.]+)","([0-9.]+)"')


def secs(h, m, s):
    return int(h) * 3600 + int(m) * 60 + float(s)


def cent(x):
    return (x / TICK).to_integral_value(rounding=ROUND_FLOOR) * TICK


def load_trades(path):
    out = []
    for ln in open(path):
        f = ln.split("\t")
        if len(f) < 3:
            continue
        h, m, s = f[0].split(":")
        out.append((secs(h, m, s), D(f[1]), D(f[2])))
    return out


def replay(d, win):
    trades = load_trades("%s/tr_%s.tsv" % (d, win))
    steps, heavy = [], None
    for ln in open("%s/tl_%s.txt" % (d, win)):
        m = STEP.match(ln)
        if not m or m.group(4) != win or m.group(6) == "-":
            continue
        fm = FILL.search(ln)
        if fm and heavy is None:
            heavy = (fm.group(1), D(fm.group(3)))
        held = json.loads(m.group(9))
        if heavy is None or not held:
            continue
        q = {k: D(v) for k, v in held.items()}
        if not (q.get(heavy[0], 0) > 0 and q.get("UP" if heavy[0] == "DOWN" else "DOWN", 0) == 0):
            continue
        rp = m.group(8)
        ours = rp.split(">")[-1] if ">" in rp else ""
        steps.append((secs(*m.group(1, 2, 3)), m.group(1, 2, 3), D(m.group(5)), D(m.group(6)), D(m.group(7)),
                      ours))
    if heavy is None:
        return []
    hs, havg = heavy
    lt = "UP" if hs == "DOWN" else "DOWN"
    cap = cent(1 - havg)
    rows = []
    for i, (ts, hms, t, bid, ask, ours) in enumerate(steps):
        lb, la = (bid, ask) if lt == "UP" else (1 - ask, 1 - bid)
        px = min(cap, cent(la - TICK))
        a = ts + LAT_S
        b = (steps[i + 1][0] if i + 1 < len(steps) else ts + 5.3) + LAT_S
        thr = at = ZERO = D(0)
        for tt, p, sz in trades:
            if a <= tt < b:
                lp = p if lt == "UP" else 1 - p          # print in light-side terms
                if lp < px:
                    thr += sz
                elif lp == px:
                    at += sz
        rows.append({"win": win, "time": "%s:%s:%s" % hms, "t": str(t), "light": lt, "be_cap": str(cap),
                     "light_bid": str(lb), "light_ask": str(la), "be_px": str(px), "observed_ours": ours or "-",
                     "through_sh": str(thr.quantize(D("0.01"))), "at_sh": str(at.quantize(D("0.01"))),
                     "filled_evidence": "THROUGH" if thr > 0 else ("AT_ONLY" if at > 0 else "-")})
        if t >= 295:
            break
    return rows


def main(d):
    cols = ["win", "time", "t", "light", "be_cap", "light_bid", "light_ask", "be_px", "observed_ours",
            "through_sh", "at_sh", "filled_evidence"]
    print("\t".join(cols))
    summary = []
    for w in WINDOWS:
        rows = replay(d, w)
        first = next((r for r in rows if r["filled_evidence"] == "THROUGH"), None)
        for r in rows:
            print("\t".join(r[c] for c in cols))
        # cancel-confirmed-before-replace: a partner already resting at fill time is cancelled on the first
        # one-sided step and the BE price is placed on the next, so the first step's interval is lost
        lag = next((r for r in rows[1:] if r["filled_evidence"] == "THROUGH"), None)
        summary.append((w, len(rows), first["time"] if first else "-", first["be_px"] if first else "-",
                        first["through_sh"] if first else "-", lag["time"] if lag else "-",
                        lag["be_px"] if lag else "-", lag["through_sh"] if lag else "-"))
    print()
    print("win\tsteps_one_sided\tfirst_step_with_through_volume\tbe_px_then\tthrough_sh_then"
          "\twith_cancel_lag_first_step\tbe_px\tthrough_sh")
    for s in summary:
        print("\t".join(str(x) for x in s))


if __name__ == "__main__":
    main(sys.argv[1])
