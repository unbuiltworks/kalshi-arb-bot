#!/usr/bin/env python3
"""FROZEN BASELINE vs MAKER_ADAPT on recorded tapes, chronological held-out.

Reuses sizing_heldout/heldout_eval.py's loader, p_up and policy shape: every
10 s the straddle quotes post-only BUY UP at the bid and DOWN at 1-ask at the
fixed clip, one resting order per side, re-priced when the wanted price
changes, loss room per window, 2 live orders. BASELINE = that frozen policy.
ADAPT = the same orders passed through src.l5_btc5m_maker_adapt.apply (flag
ON): one tick behind when the side's mid or model fell since the previous
decision. No parameter is fitted; the first half is reported only as a
consistency check, the second half is the held-out test.

FILLS ARE CONSERVATIVE: trade-through only (UP at b fills when ask <= b-tick;
DOWN at d when UP bid >= 1-d+tick), full qty at our price, no queue priority,
no fill at touch. Every residual is settled (BRTI proxy). No rewards/rebates.
Labels: MODELED counterfactual, not live, not realized.
"""
import argparse, json, os, random, sys
from decimal import Decimal as D
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(HERE, "..", "sizing_heldout"))
import heldout_eval as H                          # noqa: E402
from src import l5_btc5m_controller as C          # noqa: E402
from src import l5_btc5m_maker_adapt as MA        # noqa: E402
from src import l5_btc5m_dynamic_sizing as DS     # noqa: E402

TICK = D("0.01")
ON = {MA.FLAG_ENV: "ON"}


def run_window(arm, ser, ws, q, winner, clip, room, pcache, rate=0.0, rng=None):
    inv = {"UP": [D(0), D(0)], "DOWN": [D(0), D(0)]}
    rest, qi, prev = {}, 0, None
    nfill = nback = nquote = 0
    tk = []
    for off in range(10, 290, 10):
        while qi < len(q) and q[qi][0] <= off:
            t, bid, ask = q[qi]; qi += 1
            for side in list(rest):
                px, qty, pt = rest[side]
                if t <= pt:
                    continue
                if (ask <= px - TICK) if side == "UP" else (bid >= (1 - px) + TICK):
                    inv[side][0] += qty; inv[side][1] += qty * px
                    del rest[side]; nfill += 1
        cur = [x for x in q if x[0] <= off]
        if not cur or off - cur[-1][0] > 10:
            continue
        _, bid, ask = cur[-1]
        key = (ws, off)
        if key not in pcache:
            pcache[key] = H.p_at(ser, ws, off)
        p = pcache[key]
        if p is None:
            continue
        book = {"bid": str(bid), "ask": str(ask)}
        want = {"UP": bid, "DOWN": 1 - ask}
        if arm == "ADAPT":
            res = MA.apply({"orders": [C._place(s, px, clip, "STRADDLE") for s, px in want.items()]},
                           book=book, prev_book=prev and prev[0], p_up=p,
                           prev_p_up=prev and prev[1], env=ON)
            want = {o["side"]: o["price"] for o in res["orders"]}
            nback += sum(1 for t_ in res["maker_adapt"]["orders"] if t_["changed"])
        elif arm == "RANDOM":
            #: CONTROL: one tick behind at random, at ADAPT's own back-off
            #: rate, to separate "better fills" from "fewer fills"
            want = {s_: (px - TICK if rng.random() < rate and px - TICK >= TICK else px)
                    for s_, px in want.items()}
        nquote += 2
        prev = (book, p)
        if arm in ("TAKER_SEL", "TAKER_ALWAYS"):
            #: COORDINATOR ARM (#251): cross to complete a stranded leg.
            #: The tape has no size: depth is assumed (clip x 100) and the
            #: 0.25 haircut never binds -- the most favourable liquidity.
            for hs in ("UP", "DOWN"):
                ho = "DOWN" if hs == "UP" else "UP"
                unm = inv[ho][0] - inv[hs][0]
                if unm <= 0:
                    continue
                ask_hs = ask if hs == "UP" else 1 - bid
                q_hs = D(str(p)) if hs == "UP" else 1 - D(str(p))
                invt0 = {s_: (v[0], v[1]) for s_, v in inv.items()}
                if arm == "TAKER_SEL":
                    v = DS.taker_completion_qty(
                        side=hs, ask=ask_hs, ask_shares=clip * 100, book_age_s=0.1,
                        inv=invt0, rest_fills=[], fixed=unm, q=q_hs, room=room,
                        fee_coef=D("0.11"), min_margin=D("0.01"), max_usd=D("1000"),
                        slippage=TICK, haircut=D("0.25"), maker_px=want[hs],
                        step=TICK, min_qty=TICK)
                    tq = v["qty"]
                    if tq <= 0:
                        continue
                    pxf = v["px"] + v["fee_per_ct"]
                else:
                    tq = unm
                    if not (D(0) < ask_hs < 1):
                        continue
                    pxf = ask_hs + D("0.11") * ask_hs * (1 - ask_hs)
                basis = inv[ho][1] / inv[ho][0]
                inv[hs][0] += tq; inv[hs][1] += tq * pxf
                rest.pop(hs, None)
                tk.append({"qty": tq, "margin": 1 - basis - pxf,
                           "hold_settle": tq * ((1 if winner == ho else 0) - basis),
                           "hold_ev": tq * ((1 - q_hs) - basis)})
        orders = []
        for side, (px, qty, pt) in list(rest.items()):
            if px != want.get(side):
                orders.append({"op": "CANCEL", "id": side})
        for side, px in want.items():
            if not (D("0.01") <= px <= D("0.99")):
                continue
            if side in rest and rest[side][0] == px:
                continue
            orders.append(C._place(side, px, clip, "STRADDLE"))
        for o in orders:
            if o["op"] == "CANCEL":
                rest.pop(o["id"], None)
        live = [(s, v[0], v[1]) for s, v in rest.items()]
        invt = {s: (v[0], v[1]) for s, v in inv.items()}
        for o in orders:
            if o["op"] != "PLACE" or len(rest) >= 2:
                continue
            qty = D(o["qty"])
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
    mp = m - m * (avg["UP"] + avg["DOWN"])
    rp = sum((inv[s][0] - m) * ((1 if s == winner else 0) - avg[s]) for s in inv)
    return {"matched_pnl": mp, "resid_pnl": rp, "fills": nfill,
            "taker": tk, "backoffs": nback, "quotes": nquote,
            "qty": inv["UP"][0] + inv["DOWN"][0], "capital": inv["UP"][1] + inv["DOWN"][1]}


def summ(rows):
    mp = sum(r["matched_pnl"] for r in rows); rp = sum(r["resid_pnl"] for r in rows)
    return {"windows": len(rows), "fills": sum(r["fills"] for r in rows),
            "net_per_contract": round(float(mp + rp) / max(1e-9, float(sum(r["qty"] for r in rows))), 5),
            "net_per_capital_usd": round(float(mp + rp) / max(1e-9, float(sum(r["capital"] for r in rows))), 5),
            "windows_traded": sum(1 for r in rows if r["qty"] > 0),
            "contracts": str(sum(r["qty"] for r in rows)),
            "capital_usd": str(round(sum(r["capital"] for r in rows), 4)),
            "completed_gain": str(round(mp, 4)), "residual_pnl": str(round(rp, 4)),
            "net": str(round(mp + rp, 4))}


def ci(a, b, n=2000):
    rng = random.Random(7); k = len(a); d = []
    for _ in range(n):
        idx = [rng.randrange(k) for _ in range(k)]
        d.append(sum(float(b[i]["matched_pnl"] + b[i]["resid_pnl"] - a[i]["matched_pnl"] - a[i]["resid_pnl"]) for i in idx))
    d.sort()
    return [round(d[int(.025 * n)], 4), round(d[int(.975 * n)], 4)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--brti", required=True); ap.add_argument("--quotes", required=True)
    ap.add_argument("--clip", default="0.17"); ap.add_argument("--room", default="0.20")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    ser, wins = H.load(a.brti, a.quotes)
    if a.limit:
        wins = wins[:a.limit]
    half = len(wins) // 2
    out = {"label": "MODELED COUNTERFACTUAL; conservative trade-through fills; not realized",
           "windows_total": len(wins), "clip": a.clip, "room_per_window": a.room}
    pc = {}
    for name, ws in (("first_half", wins[:half]), ("held_out", wins[half:])):
        rows = {arm: [run_window(arm, ser, w[0], w[2], w[3], D(a.clip), D(a.room), pc) for w in ws]
                for arm in ("BASELINE", "ADAPT")}
        rate = sum(r["backoffs"] for r in rows["ADAPT"]) / max(1, sum(r["quotes"] for r in rows["ADAPT"]))
        rng = random.Random(11)
        rows["RANDOM"] = [run_window("RANDOM", ser, w[0], w[2], w[3], D(a.clip), D(a.room), pc, rate, rng)
                          for w in ws]
        out[name] = {"span": [ws[0][1], ws[-1][1]], "adapt_backoff_rate": round(rate, 4),
                     **{k: summ(v) for k, v in rows.items()},
                     "net_diff_ADAPT_minus_BASELINE_CI95": ci(rows["BASELINE"], rows["ADAPT"]),
                     "net_diff_ADAPT_minus_RANDOM_CI95": ci(rows["RANDOM"], rows["ADAPT"]),
                     "net_diff_RANDOM_minus_BASELINE_CI95": ci(rows["BASELINE"], rows["RANDOM"])}
        if name == "held_out":
            for arm in ("TAKER_SEL", "TAKER_ALWAYS"):
                rr = [run_window(arm, ser, w[0], w[2], w[3], D(a.clip), D(a.room), pc) for w in ws]
                t = [x for r in rr for x in r["taker"]]
                Q = sum((x["qty"] for x in t), D(0))
                out[name][arm] = summ(rr) | {
                    "taker_completions": len(t), "taker_qty": str(Q),
                    "locked_margin_per_ct": None if not Q else round(float(sum(x["margin"] * x["qty"] for x in t) / Q), 5),
                    "locked_margin_usd": round(float(sum(x["margin"] * x["qty"] for x in t)), 4),
                    "held_shares_settled_if_not_crossed_usd": round(float(sum(x["hold_settle"] for x in t)), 4),
                    "held_shares_ev_given_up_usd": round(float(sum(x["hold_ev"] for x in t)), 4),
                    "net_diff_vs_BASELINE_CI95": ci(rows["BASELINE"], rr)}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
