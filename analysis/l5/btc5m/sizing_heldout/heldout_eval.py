#!/usr/bin/env python3
"""FIXED vs CURRENT vs CORRECTED sizing on recorded quote tapes. OFFLINE.

Policy shape (all arms identical except the sizer): every 10 s from t=10 to
t=280 the straddle quotes post-only BUY UP at the bid and DOWN at 1-ask at
the fixed clip, keeping at most one resting order per side (re-priced when
the touch moves). FIXED submits the clip (shrunk only to the per-window
loss room); CURRENT passes it through `apply`; CORRECTED through
`apply_corrected`. Same caps everywhere: loss room per window, 2 live
orders, min qty, venue step.

FILLS ARE CONSERVATIVE: a resting bid fills only when a later quote TRADES
THROUGH it (UP at b: ask <= b - tick; DOWN at d: UP bid >= 1 - d + tick),
at our price, for the full resting qty (the tape has no depth or queue; a
trade-through clears any queue). No fill at touch. Settlement from the BRTI
proxy (close >= open -> UP). p_up from src.l5_btc_reference as in live.

Chronological split: the first half of windows calibrates the corrected
sizer's p_complete (completion rate of first legs under the FIXED arm);
the second half is the held-out test. Rewards/rebates: none counted.
Labels: MODELED counterfactual, not live, not realized.
"""
import argparse, gzip, json, os, sys
from datetime import datetime
from decimal import Decimal as D
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", ".."))
os.environ.setdefault("L5_BTC5M_CONTROLLER", "ON")
from src import l5_btc_reference as R            # noqa: E402
from src import l5_btc5m_controller as C         # noqa: E402
from src import l5_btc5m_dynamic_sizing as DS    # noqa: E402

TICK = D("0.01")


def load(brti, quotes):
    ser = {}
    for l in gzip.open(brti, "rt"):
        e, v, _ = json.loads(l)
        ser[int(e)] = float(v)
    qs = {}
    for l in gzip.open(quotes, "rt"):
        r = json.loads(l)
        if r.get("bid") is None or r.get("ask") is None:
            continue
        qs.setdefault(r["slug"], []).append((float(r["t"]), D(r["bid"]), D(r["ask"])))
    wins = []
    for slug, q in qs.items():
        q.sort(key=lambda x: x[0])
        hh = slug.split("-")[-1].rstrip("z")
        day = "-".join(slug.split("-")[-4:-1])
        ws = int(datetime.fromisoformat(f"{day}T{hh[:2]}:{hh[2:]}:00+00:00").timestamp())
        if ws not in ser or (ws + 299) not in ser:
            continue
        wins.append((ws, slug, q, "UP" if ser[ws + 299] >= ser[ws] else "DOWN"))
    wins.sort()
    return ser, wins


def p_at(ser, ws, off):
    hist = [(b, ser[b]) for b in range(ws + off - 400, ws + off) if b in ser]
    if len(hist) < 350:
        return None
    est = R.probability_up(series=hist, strike=ser[ws], window_end=ws + 300, now=ws + off + 0.5)
    return est.get("p_up") if est.get("ok") else None


def run_window(arm, ser, ws, q, winner, clip, room, cp, pcache):
    inv = {"UP": [D(0), D(0)], "DOWN": [D(0), D(0)]}
    rest = {}            # side -> (price, qty, placed_t)
    first_leg = None     # (side, t) of the first fill
    completed_after_first = False
    qi = 0
    for off in range(10, 290, 10):
        # 1. fills on the tape between the previous decision and now
        while qi < len(q) and q[qi][0] <= off:
            t, bid, ask = q[qi]; qi += 1
            for side in list(rest):
                px, qty, pt = rest[side]
                if t <= pt:
                    continue
                hit = (ask <= px - TICK) if side == "UP" else (bid >= (1 - px) + TICK)
                if hit:
                    inv[side][0] += qty; inv[side][1] += qty * px
                    del rest[side]
                    if first_leg is None:
                        first_leg = side
                    elif side != first_leg:
                        completed_after_first = True
        cur = [x for x in q if x[0] <= off]
        if not cur or off - cur[-1][0] > 10:
            continue
        _, bid, ask = cur[-1]
        key = (ws, off)
        if key not in pcache:
            pcache[key] = p_at(ser, ws, off)
        p = pcache[key]
        if p is None:
            continue
        want = {"UP": bid, "DOWN": 1 - ask}
        orders, resting = [], []
        for side, (px, qty, pt) in list(rest.items()):
            if px != want[side]:
                orders.append({"op": "CANCEL", "id": side})
            resting.append({"id": side, "side": side, "price": px, "qty": qty, "age_s": off - pt})
        for side, px in want.items():
            if not (D("0.01") <= px <= D("0.99")):
                continue
            if side in rest and rest[side][0] == px:
                continue
            orders.append(C._place(side, px, clip, "STRADDLE"))
        res = {"action": "OPEN_FAVORITE", "why": "", "orders": orders, "evaluation": {}}
        invd = {s: {"qty": str(v[0]), "cost": str(v[1])} for s, v in inv.items()}
        book = {"bid": str(bid), "ask": str(ask), "age_s": 0.1}
        kw = dict(book=book, t_in_window_s=off, inventory=invd, resting=resting,
                  p_up=p, p_age_s=1.0, loss_room_usd=str(room))
        if arm == "CURRENT":
            res = DS.apply(res, **kw)
        elif arm == "CORRECTED":
            res = DS.apply_corrected(res, cp=cp, **kw)
        # apply: cancels, then places (FIXED: shrink to loss room, 2 live)
        for o in res["orders"]:
            if o["op"] == "CANCEL":
                rest.pop(o["id"], None)
        live = [(s, v[0], v[1]) for s, v in rest.items()]
        invt = {s: (v[0], v[1]) for s, v in inv.items()}
        for o in res["orders"]:
            if o["op"] != "PLACE" or len(rest) >= 2:
                continue
            qty = D(o["qty"])
            if arm == "FIXED":
                w0 = C.worst_case_loss_usd(invt, live)
                while qty > 0 and C.worst_case_loss_usd(invt, live + [(o["side"], o["price"], qty)]) > room \
                        and C.worst_case_loss_usd(invt, live + [(o["side"], o["price"], qty)]) > w0:
                    qty -= TICK
                if qty <= 0:
                    continue
            rest[o["side"]] = (o["price"], qty, off)
            live.append((o["side"], o["price"], qty))
    m = min(inv["UP"][0], inv["DOWN"][0])
    avg = {s: (inv[s][1] / inv[s][0] if inv[s][0] else D(0)) for s in inv}
    matched_cost = m * (avg["UP"] + avg["DOWN"])
    matched_pnl = m - matched_cost
    resid_pnl = D(0)
    for s in inv:
        rq = inv[s][0] - m
        resid_pnl += rq * ((1 if s == winner else 0) - avg[s])
    return {"matched_pnl": matched_pnl, "resid_pnl": resid_pnl,
            "capital": inv["UP"][1] + inv["DOWN"][1], "qty": inv["UP"][0] + inv["DOWN"][0],
            "first_leg": first_leg, "completed": completed_after_first}


def summarize(rows):
    mp = sum(r["matched_pnl"] for r in rows); rp = sum(r["resid_pnl"] for r in rows)
    traded = [r for r in rows if r["qty"] > 0]
    nets = sorted(float(r["matched_pnl"] + r["resid_pnl"]) for r in rows)
    return {"windows": len(rows), "windows_traded": len(traded),
            "contracts": str(sum(r["qty"] for r in rows)),
            "capital_usd": str(round(sum(r["capital"] for r in rows), 4)),
            "completed_gain": str(round(mp, 4)), "residual_pnl": str(round(rp, 4)),
            "net": str(round(mp + rp, 4))}


def boot_ci(a_rows, b_rows, n=2000):
    import random
    rng = random.Random(7); k = len(a_rows); d = []
    for _ in range(n):
        idx = [rng.randrange(k) for _ in range(k)]
        d.append(sum(float(b_rows[i]["matched_pnl"] + b_rows[i]["resid_pnl"]
                           - a_rows[i]["matched_pnl"] - a_rows[i]["resid_pnl"]) for i in idx))
    d.sort()
    return [round(d[int(0.025 * n)], 4), round(d[int(0.975 * n)], 4)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--brti", required=True)
    ap.add_argument("--quotes", required=True)
    ap.add_argument("--clip", default="0.17")
    ap.add_argument("--room", default="0.20")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    ser, wins = load(a.brti, a.quotes)
    if a.limit:
        wins = wins[:a.limit]
    half = len(wins) // 2
    train, test = wins[:half], wins[half:]
    clip, room, pc = D(a.clip), D(a.room), {}
    fx_train = [run_window("FIXED", ser, w[0], w[2], w[3], clip, room, None, pc)
                for w in train]
    firsts = [r for r in fx_train if r["first_leg"]]
    p_c = D(sum(1 for r in firsts if r["completed"])) / D(len(firsts)) if firsts else D(0)
    p_c = p_c.quantize(D("0.01"))
    out = {"label": "MODELED COUNTERFACTUAL on recorded quotes; conservative trade-through fills; not realized",
           "windows_total": len(wins), "train_windows": len(train), "test_windows": len(test),
           "train_span": [train[0][1], train[-1][1]] if train else None,
           "test_span": [test[0][1], test[-1][1]] if test else None,
           "clip": a.clip, "room_per_window": a.room,
           "calibrated_p_complete_train_fixed": str(p_c), "train_first_legs": len(firsts),
           "train": {"FIXED": summarize(fx_train)}, "test": {}}
    rows = {}
    for arm, cp in (("FIXED", None), ("CURRENT", None),
                    ("CORRECTED", DS.CorrectedParams(p_complete=p_c)),
                    ("CORRECTED_pc0.30", DS.CorrectedParams())):
        rows[arm] = [run_window(arm.split("_")[0], ser, w[0], w[2], w[3], clip, room, cp, pc) for w in test]
        out["test"][arm] = summarize(rows[arm])
    out["test_net_diff_CI95_vs_FIXED"] = {k: boot_ci(rows["FIXED"], rows[k]) for k in rows if k != "FIXED"}
    out["test_net_diff_CI95_CORRECTED_vs_CURRENT"] = boot_ci(rows["CURRENT"], rows["CORRECTED"])
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
