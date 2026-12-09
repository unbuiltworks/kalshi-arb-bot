#!/usr/bin/env python3
"""HELD-OUT replay of the hybrid execution layer (src/l5_btc5m_hybrid_exec.py).

Same loader, p_up, chronological halves, 10 s decision cadence, clip, loss
room, 2 live orders and CONSERVATIVE TRADE-THROUGH fills as
maker_adapt_heldout.py (UP at b fills when ask <= b - tick; DOWN at d when
UP bid >= 1 - d + tick; full qty at our price; no queue priority; no fill at
the touch). Every residual is settled on the BRTI proxy. No rewards/rebates.

Arms (the orders pass through the REAL `HX.apply`, flag set per arm):
  BASELINE  frozen straddle: post-only BUY UP at bid, DOWN at 1-ask
  A         competitive post-only maker
  B_LOCK    A + selective taker completion, positive locked margin only
  B_EV      A + selective taker completion, conservative EV vs hold
  C         execution ladder (passive -> competitive -> taker last, LOCK)

Taker legs: executable ask = the tape's top of book + 1 slippage tick, fee
0.11 p(1-p), max $1.00/completion (the code ceiling), 0.25 depth haircut.
THE TAPES HAVE NO SIZE: depth is ASSUMED clip x 100 (most favourable). No
depth-bearing tape covers this period (see the result file).

Extra measurements, all arms:
  queue_resets   cancels of a working order to reprice (time priority lost),
                 and the queue age in seconds thrown away;
  races          a cancel whose old price was traded through within 2 s of
                 the cancel decision (latency): counted AS FILLED (the
                 cancel lost the race), conservative for every arm;
  partial fills  the fill model fills whole orders; taker legs may be
                 partial against the depth haircut and are counted.
Labels: MODELED counterfactual, not live, not realized.
"""
import argparse, json, os, random, sys, types
from decimal import Decimal as D
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", ".."))
sys.path.insert(0, os.path.join(HERE, "..", "sizing_heldout"))
import heldout_eval as H                          # noqa: E402
from src import l5_btc5m_controller as C          # noqa: E402
from src import l5_btc5m_hybrid_exec as HX        # noqa: E402

TICK = D("0.01")
LAT = 2.0
GRANT = types.SimpleNamespace(taker_completion_only=True)
TCFG = {"fee_coef": D("0.11"), "min_margin": D("0.01"), "max_usd": D("1.00"),
        "slippage": TICK, "haircut": D("0.25")}
ARMS = {"BASELINE": None, "A": {"L5_BTC5M_HYBRID_EXEC": "A"},
        "B_LOCK": {"L5_BTC5M_HYBRID_EXEC": "B", "L5_BTC5M_HYBRID_TAKER_POLICY": "LOCK"},
        "B_EV": {"L5_BTC5M_HYBRID_EXEC": "B", "L5_BTC5M_HYBRID_TAKER_POLICY": "EV"},
        "C": {"L5_BTC5M_HYBRID_EXEC": "C"},
        #: CONTROL: the ladder with the taker grant withheld (maker rungs only)
        "C_MAKER_ONLY": {"L5_BTC5M_HYBRID_EXEC": "C"}}
NOGRANT = types.SimpleNamespace(taker_completion_only=False)


def _through(side, px, bid, ask):
    return (ask <= px - TICK) if side == "UP" else (bid >= (1 - px) + TICK)


def run_window(arm, ser, ws, q, winner, clip, room, pcache):
    env = ARMS[arm]
    inv = {"UP": [D(0), D(0)], "DOWN": [D(0), D(0)]}
    rest, qi, nid = {}, 0, 0
    st = {"fills": 0, "maker_qty": D(0), "taker_legs": 0, "taker_partial": 0,
          "taker_qty": D(0), "taker_fee": D(0), "queue_resets": 0,
          "queue_age_lost_s": 0.0, "races": 0}

    def fill(side, px, qty):
        inv[side][0] += qty; inv[side][1] += qty * px
        st["fills"] += 1; st["maker_qty"] += qty

    for off in range(10, 290, 10):
        while qi < len(q) and q[qi][0] <= off:
            t, bid, ask = q[qi]; qi += 1
            for oid in list(rest):
                side, px, qty, pt = rest[oid]
                if t > pt and _through(side, px, bid, ask):
                    fill(side, px, qty); del rest[oid]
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
        want = {"UP": bid, "DOWN": 1 - ask}
        r = {"action": "X", "orders": []}
        for side, px in want.items():
            if not (D("0.01") <= px <= D("0.99")):
                continue
            w = [k for k, v in rest.items() if v[0] == side]
            if w and rest[w[0]][1] != px:
                r["orders"].append({"op": "CANCEL", "id": w[0]})
            if not w or rest[w[0]][1] != px:
                r["orders"].append(C._place(side, px, clip, "STRADDLE"))
        if env is not None:
            invd = {s: {"qty": str(v[0]), "cost": str(v[1])} for s, v in inv.items()}
            rl = [{"id": k, "side": v[0], "price": str(v[1]), "qty": str(v[2]),
                   "age_s": off - v[3]} for k, v in rest.items()]
            # every step re-evaluates both sides from scratch (continuous
            # replenishment / reassessment); cancels are derived below
            r = {"action": "X", "orders": [C._place(side, px, clip, "STRADDLE")
                                           for side, px in want.items()
                                           if D("0.01") <= px <= D("0.99")]}
            bk = {"bid": str(bid), "ask": str(ask), "age_s": 0.1,
                  "bid_shares": str(clip * 100), "ask_shares": str(clip * 100)}
            r = HX.apply(r, book=bk, inventory=invd, resting=rl, p_up=p,
                         loss_room_usd=room, params=NOGRANT if arm == "C_MAKER_ONLY" else GRANT, env=env, taker_cfg=TCFG)
            # a PLACE equal to the order already working is a no-op; a
            # different price is a cancel + replace
            ords = []
            for o in r["orders"]:
                if o["op"] == "PLACE" and o["post_only"]:
                    w = [k for k, v in rest.items() if v[0] == o["side"]]
                    if w and rest[w[0]][1] == o["price"]:
                        continue
                    if w and {"op": "CANCEL", "id": w[0]} not in ords:
                        ords.append({"op": "CANCEL", "id": w[0]})
                ords.append(o)
            r["orders"] = ords
        # cancels, with the latency race
        for o in r["orders"]:
            if o["op"] != "CANCEL" or o["id"] not in rest:
                continue
            side, px, qty, pt = rest.pop(o["id"])
            st["queue_resets"] += 1; st["queue_age_lost_s"] += off - pt
            if any(off < x[0] <= off + LAT and _through(side, px, x[1], x[2]) for x in q[qi:qi + 3]):
                st["races"] += 1
                fill(side, px, qty)
        invt = {s: (v[0], v[1]) for s, v in inv.items()}
        for o in r["orders"]:
            if o["op"] != "PLACE":
                continue
            side, px, qty = o["side"], D(o["price"]), D(o["qty"])
            if not o["post_only"]:
                # taker completion: never more than the unmatched FILLED qty
                other = "DOWN" if side == "UP" else "UP"
                unm = inv[other][0] - inv[side][0] - sum(
                    (v[2] for v in rest.values() if v[0] == side), D(0))
                tq = min(qty, max(D(0), unm))
                if tq <= 0:
                    continue
                s_ask = ask if side == "UP" else 1 - bid
                fpx = s_ask + TICK
                fee = D("0.11") * fpx * (1 - fpx)
                inv[side][0] += tq; inv[side][1] += tq * (fpx + fee)
                st["taker_legs"] += 1; st["taker_qty"] += tq; st["taker_fee"] += tq * fee
                if tq < unm:
                    st["taker_partial"] += 1
                invt = {s: (v[0], v[1]) for s, v in inv.items()}
                continue
            if len(rest) >= 2 or any(v[0] == side for v in rest.values()):
                continue
            live = [(v[0], v[1], v[2]) for v in rest.values()]
            w0 = C.worst_case_loss_usd(invt, live)
            while qty > 0 and C.worst_case_loss_usd(invt, live + [(side, px, qty)]) > room \
                    and C.worst_case_loss_usd(invt, live + [(side, px, qty)]) > w0:
                qty -= TICK
            if qty <= 0:
                continue
            nid += 1
            rest[nid] = (side, px, qty, off)
    m = min(inv["UP"][0], inv["DOWN"][0])
    avg = {s: (inv[s][1] / inv[s][0] if inv[s][0] else D(0)) for s in inv}
    mp = m - m * (avg["UP"] + avg["DOWN"])
    rp = sum((inv[s][0] - m) * ((1 if s == winner else 0) - avg[s]) for s in inv)
    return dict(st, matched_pnl=mp, resid_pnl=rp,
                qty=inv["UP"][0] + inv["DOWN"][0], capital=inv["UP"][1] + inv["DOWN"][1])


def summ(rows):
    mp = sum(r["matched_pnl"] for r in rows); rp = sum(r["resid_pnl"] for r in rows)
    Q = sum(r["qty"] for r in rows)
    g = lambda k: sum(r[k] for r in rows)                       # noqa: E731
    return {"windows": len(rows), "fills": g("fills"), "contracts": str(Q),
            "completed_gain": str(round(mp, 4)), "residual_pnl": str(round(rp, 4)),
            "taker_legs": g("taker_legs"), "taker_partial": g("taker_partial"),
            "taker_qty": str(g("taker_qty")), "taker_fees": str(round(g("taker_fee"), 4)),
            "net": str(round(mp + rp, 4)),
            "net_per_contract": round(float(mp + rp) / max(1e-9, float(Q)), 5),
            "queue_resets": g("queue_resets"),
            "queue_age_lost_s": round(g("queue_age_lost_s"), 1),
            "cancel_fill_races": g("races")}


def ci(a, b, n=2000):
    rng = random.Random(7); k = len(a); d = []
    for _ in range(n):
        idx = [rng.randrange(k) for _ in range(k)]
        d.append(sum(float(b[i]["matched_pnl"] + b[i]["resid_pnl"]
                           - a[i]["matched_pnl"] - a[i]["resid_pnl"]) for i in idx))
    d.sort()
    return [round(d[int(.025 * n)], 4), round(d[int(.975 * n)], 4)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--brti", required=True); ap.add_argument("--quotes", required=True)
    ap.add_argument("--clip", default="0.17"); ap.add_argument("--room", default="0.20")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    for k in ("L5_BTC5M_HYBRID_EXEC", "L5_BTC5M_HYBRID_TAKER_POLICY"):
        os.environ.pop(k, None)
    ser, wins = H.load(a.brti, a.quotes)
    if a.limit:
        wins = wins[:a.limit]
    half = len(wins) // 2
    out = {"label": "MODELED COUNTERFACTUAL; conservative trade-through fills; "
                    "taker depth ASSUMED clip x 100; not realized",
           "windows_total": len(wins), "clip": a.clip, "room_per_window": a.room}
    pc = {}
    for name, ws in (("first_half", wins[:half]), ("held_out", wins[half:])):
        rows = {arm: [run_window(arm, ser, w[0], w[2], w[3], D(a.clip), D(a.room), pc)
                      for w in ws] for arm in ARMS}
        out[name] = {"span": [ws[0][1], ws[-1][1]],
                     **{k: summ(v) for k, v in rows.items()},
                     "ci95_net_diff_vs_BASELINE": {k: ci(rows["BASELINE"], v)
                                                   for k, v in rows.items() if k != "BASELINE"},
                     "ci95_net_diff_vs_A": {k: ci(rows["A"], v)
                                            for k, v in rows.items() if k not in ("BASELINE", "A")},
                     "ci95_net_diff_C_vs_C_MAKER_ONLY": ci(rows["C_MAKER_ONLY"], rows["C"])}
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
