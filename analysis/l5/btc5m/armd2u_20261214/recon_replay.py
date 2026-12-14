"""btc5m-armd2u-20261214-0330z: settlement reconciliation + Arm D replay validation (offline, read-only).

Inputs (railql row exports, not committed; they carry venue order ids):
  session_reports.json  lane 09271601 L5_BTC5M_SESSION_REPORT rows, 03:29-04:05Z
  ws_HHMM.json          pmus-ws-evidence-recorder PMUS_LADDER_ROWS + PMUS_TRADE_ROWS, window open .. +5:30
Outcomes: the public recorder BTC5M_SETTLED lines (["1","0"] = UP won), passed as OUTCOMES below (DERIVED).

Replay rule = the Arm D maker-fill rule of analysis/l5/btc5m/preopen/w0320_reconstruct.py (dev/l5-btc5m-c8-acq-quality,
a22fd802): an UP bid at p fills at the first public trade with px < p, or px == p and dir == sell; a DOWN bid at q
fills at the first UP-leg trade with px > 1-q, or px == 1-q and dir == buy. Applied to each ACTUAL live order at its
venue createTime and price, until its live cancel time (cancelled orders) or window end (filled orders). Full fill
assumed at the first qualifying print (the rule has no queue model).

  python -I recon_replay.py DIR
"""
import json
import os
import sys
from datetime import datetime, timezone

WINDOWS = ["0330", "0335", "0340", "0345", "0350", "0355"]
OUTCOMES = {"0330": "UP", "0335": "UP", "0340": "UP", "0345": "UP", "0350": "DOWN", "0355": "DOWN"}  # DERIVED


def ts(s):
    s = s.rstrip("Z")
    if "." in s:
        a, b = s.split(".")
        s = a + "." + b[:6]
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()


def slug(w):
    return "cpc-btc-updown-5m-2026-12-14-%sz" % w


def ws_open(w):
    return datetime(2026, 12, 14, int(w[:2]), int(w[2:]), tzinfo=timezone.utc).timestamp()


def load_reports(path):
    out = {}
    for _t, m in json.load(open(path))["rows"]["rows"]:
        r = json.loads(m.partition(" ")[2])
        out[r["market"][-5:-1]] = r
    return out


def load_ws(path, s):
    lad, tr, seen = [], [], set()
    for _t, m in json.load(open(path))["rows"]["rows"]:
        k, _, b = m.partition(" ")
        try:
            j, _ = json.JSONDecoder().raw_decode(b)  # a few log lines carry trailing text
        except ValueError:
            continue
        rows = j.get("markets", {}).get(s, [])
        if k == "PMUS_LADDER_ROWS":
            lad += rows
        elif k == "PMUS_TRADE_ROWS":
            for x in rows:
                key = (x["t"], x["px"], x["qty"], x["dir"])
                if key not in seen:
                    seen.add(key)
                    tr.append(x)
    lad.sort(key=lambda x: x["t"])
    tr.sort(key=lambda x: x["t"])
    return lad, tr


def book_at(lad, t):
    b = None
    for x in lad:
        if x["t"] > t:
            break
        b = x
    return b


def replay_order(o, tr, end):
    p = float(o["price"])
    t0 = ts(o["venue"]["createTime"])
    stop = ts(o["venue"]["lastTransactTime"]) if o["state"] == "CANCELLED" else end
    for x in tr:
        if x["t"] < t0 or x["t"] > stop:
            continue
        px = float(x["px"])
        if o["side"] == "UP" and (px < p - 1e-9 or (abs(px - p) < 1e-9 and x["dir"] == "sell")):
            return x["t"]
        if o["side"] == "DOWN" and (px > 1 - p + 1e-9 or (abs(px - (1 - p)) < 1e-9 and x["dir"] == "buy")):
            return x["t"]
    return None


def econ(fills, winner):
    up = sum(q for s, q, p in fills if s == "UP")
    dn = sum(q for s, q, p in fills if s == "DOWN")
    cost = sum(q * p for s, q, p in fills)
    return {"up": up, "dn": dn, "cost": cost, "matched": min(up, dn), "floor": min(up, dn) - cost,
            "pnl": (up if winner == "UP" else dn) - cost}


def main(d):
    reps = load_reports(os.path.join(d, "session_reports.json"))
    tot = {"live": 0.0, "rep": 0.0}
    agg = {"both": 0, "live_only": 0, "rep_only": 0, "neither": 0, "dt": []}
    print("# per-order live vs replay (t = s from window open)\n")
    print("| window | side | px | qty | submit t | live | live fill t | replay fill t | dt replay-live s | book at submit (UP bid/ask) |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    summ = []
    for w in WINDOWS:
        r, s, w0 = reps[w], slug(w), ws_open(w)
        lad, tr = load_ws(os.path.join(d, "ws_%s.json" % w), s)
        end = w0 + 300
        lf, rf, first_l, first_r = [], [], None, None
        for o in sorted(r["orders"], key=lambda o: o["venue"]["createTime"]):
            c = ts(o["venue"]["createTime"])
            lt = ts(o["venue"]["lastTransactTime"]) if float(o["filled_qty"]) > 0 else None
            rt = replay_order(o, tr, end)
            q, p = float(o["qty"]), float(o["price"])
            if lt:
                lf.append((o["side"], float(o["filled_qty"]), p))
                first_l = first_l or (lt, o["side"])
                first_l = min(first_l, (lt, o["side"]))
            if rt:
                rf.append((o["side"], q, p))
                first_r = min(first_r, (rt, o["side"])) if first_r else (rt, o["side"])
            k = "both" if lt and rt else "live_only" if lt else "rep_only" if rt else "neither"
            agg[k] += 1
            if lt and rt:
                agg["dt"].append(rt - lt)
            b = book_at(lad, c)
            print("| %s | %s | %.2f | %.2f | %.1f | %s | %s | %s | %s | %s |" % (
                w, o["side"], p, q, c - w0, o["state"], "-" if not lt else "%.1f" % (lt - w0),
                "-" if not rt else "%.1f" % (rt - w0), "-" if not (lt and rt) else "%+.1f" % (rt - lt),
                "-" if not b else "%s/%s" % (b.get("bid"), b.get("ask"))))
        L, R = econ(lf, OUTCOMES[w]), econ(rf, OUTCOMES[w])
        tot["live"] += L["pnl"]
        tot["rep"] += R["pnl"]
        summ.append((w, L, R, first_l, first_r, w0, len(tr)))
    print("\n# per-window live vs replay\n")
    print("| window | winner (DERIVED) | live UP/DOWN qty | replay UP/DOWN qty | live cost | replay cost | live floor | replay floor |"
          " live first side | replay first side | live pnl | replay pnl | trades |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for w, L, R, fl, fr, w0, n in summ:
        print("| %s | %s | %.2f/%.2f | %.2f/%.2f | %.4f | %.4f | %+.4f | %+.4f | %s | %s | %+.4f | %+.4f | %d |" % (
            w, OUTCOMES[w], L["up"], L["dn"], R["up"], R["dn"], L["cost"], R["cost"], L["floor"], R["floor"],
            "-" if not fl else "%s@%.1f" % (fl[1], fl[0] - w0), "-" if not fr else "%s@%.1f" % (fr[1], fr[0] - w0),
            L["pnl"], R["pnl"], n))
    dt = sorted(agg["dt"])
    print("\nTOTAL live pnl %+.4f (PROVISIONAL), replay pnl %+.4f (MODELED)" % (tot["live"], tot["rep"]))
    print("orders: both filled %(both)d, live-only %(live_only)d, replay-only %(rep_only)d, neither %(neither)d" % agg)
    if dt:
        print("replay-live fill time (s): n=%d median %+.1f min %+.1f max %+.1f" % (len(dt), dt[len(dt) // 2], dt[0], dt[-1]))


if __name__ == "__main__":
    main(sys.argv[1])
