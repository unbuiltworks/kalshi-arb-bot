"""Offline A vs B (adaptive completion) on recorded corpora. MODELED.

A = recorded behaviour (actual fills). B = the same fills plus, whenever
src/l5_btc5m_adaptive_completion would reprice the light side, a simulated
post-only order at its target, FILLED ONLY IF a later recorded light-side
ask is <= its price (5 s snapshots, queue ignored except that a fill needs
the ask to reach the price). A B fill removes the same quantity of later
actual light-side fills (the core completions B replaced). Payoffs use the
window winner (Friday: venue settlement; live: own index, UNVERIFIED).

usage: python3 offline_eval.py LIVE_STEPS_JSONL LIVE_REPORTS_JSON FRI_STEPS FRI_FILLS FRI_SETTLE
"""
import csv
import dataclasses
import json
import sys
from collections import defaultdict
from decimal import Decimal as D

sys.path.insert(0, __file__.rsplit("/analysis/", 1)[0])
from src import l5_btc5m_adaptive_completion as AC  # noqa: E402
from src import l5_btc5m_controller as C  # noqa: E402

PARAMS = dataclasses.replace(
    C.Params(), adaptive_completion=True, max_exposure_usd=D("2.00"),
    straddle_max_window_loss_usd=D("0.50"), ac_loss_budget_usd=D("0.05"))
RES = {"action": C.HOLD_OR_SKIP, "why": "X", "orders": [],
       "evaluation": {"pair_completion": {}}}


def sim(steps, fills, winner):
    """steps: [(t, bid, ask, p, bid_sh, ask_sh)], fills: [(t, side, q, px)]"""
    def inv_at(fl):
        inv = {"UP": [D(0), D(0)], "DOWN": [D(0), D(0)]}
        for _, s, q, px in fl:
            inv[s][0] += q
            inv[s][1] += q * px
        return inv

    def pay(inv):
        c = inv["UP"][1] + inv["DOWN"][1]
        return inv[winner][0] - c if winner else None
    A = pay(inv_at(fills))
    order, bfill, unm_since, trace = None, None, None, []
    for (t, bid, ask, p, bs, as_) in steps:
        fl = [f for f in fills if f[0] <= t]
        inv = inv_at(fl)
        U = abs(inv["UP"][0] - inv["DOWN"][0])
        if order and bfill is None:
            lt_ask = ask if order["side"] == "UP" else 1 - bid
            if t > order["t"] and lt_ask <= order["price"]:
                bfill = dict(order, tf=t)
                trace.append(("FILL", float(t), str(order["price"])))
                break
        if bfill or p is None:
            continue
        if U == 0:
            unm_since, order = None, None
            continue
        unm_since = t if unm_since is None else unm_since
        it = {k: {"qty": str(v[0]), "cost": str(v[1])} for k, v in inv.items()}
        hv = "UP" if inv["UP"][0] > inv["DOWN"][0] else "DOWN"
        lt = "DOWN" if hv == "UP" else "UP"
        if order:
            rest = [{"id": "b", "side": order["side"], "price": order["price"],
                     "qty": order["qty"], "age_s": t - order["t"],
                     "reason": AC.AC_REASON}]
        else:
            rest = [{"id": "core", "side": lt, "price": "0.01",
                     "qty": str(U), "age_s": float(t - unm_since),
                     "reason": "STRADDLE_LEG"}]
        out = AC.apply(dict(RES), book={"bid": bid, "ask": ask, "age_s": 0,
                       "bid_shares": bs, "ask_shares": as_},
                       t_in_window_s=t, inventory=it, resting=rest, p_up=p,
                       loss_room_usd="2.00", params=PARAMS)
        tr = out["adaptive_completion"]
        if tr["action"] in ("CANCEL", "CANCEL_TO_REPRICE") and order:
            trace.append(("CANCEL", float(t), tr.get("why")))
            order = None
        if tr["action"] in ("CANCEL_TO_REPRICE", "REPRICE") and not order:
            px = D(tr.get("target") or tr.get("price"))
            order = {"side": lt, "price": px, "qty": AC._floor_qty(U),
                     "t": t + 5}       # placed next step, after the cancel
            trace.append(("PLACE", float(t), str(px), str(order["qty"])))
    if not bfill:
        return A, A, trace, False
    fb = list(fills) + [(bfill["tf"], bfill["side"], bfill["qty"],
                         bfill["price"])]
    drop = bfill["qty"]
    out = []
    for f in sorted(fb, key=lambda x: x[0]):
        if f[0] > bfill["tf"] and f[1] == bfill["side"] and drop > 0 \
                and f is not fb[-1]:
            k = min(drop, f[2])
            drop -= k
            if f[2] - k > 0:
                out.append((f[0], f[1], f[2] - k, f[3]))
            continue
        out.append(f)
    return A, pay(inv_at(out)), trace, True


def live(steps_path, rep_path):
    W = defaultdict(lambda: {"steps": [], "fills": []})
    for line in open(steps_path):
        s = json.loads(line)
        if s.get("bid") is None:
            continue
        w = W[s["market"]]
        t = D(str(s["t_in_window_s"]))
        d = s.get("depth_at_decision") or {}
        w["steps"].append((t, D(s["bid"]), D(s["ask"]),
                           None if s.get("p_up") is None else D(str(s["p_up"])),
                           d.get("bid_shares"), d.get("ask_shares")))
        for f in s.get("fills") or []:
            w["fills"].append((t, f[0], D(f[1]), D(f[2])))
    win = {}
    for r in json.load(open(rep_path)):
        win[r["market"]] = (r.get("settle_recon") or {}).get("outcome_own")
    return [(m[-5:], v, win.get(m), None) for m, v in sorted(W.items())]


def friday(sp, fp, stp):
    W = defaultdict(lambda: {"steps": [], "fills": []})
    for r in csv.DictReader(open(sp)):
        if not r["yes_bid"]:
            continue
        W[r["window"]]["steps"].append((
            D(r["t_s"]), D(r["yes_bid"]), D(r["yes_ask"]),
            D(r["p_up"]) if r["p_up"] else None,
            r["yes_bid_shares"] or None, r["yes_ask_shares"] or None))
    for r in csv.DictReader(open(fp)):
        W[r["window"]]["fills"].append((D(r["t_fill_s"]), r["side"],
                                        D(r["qty"]), D(r["own_price"])))
    st = {r["window"]: r for r in csv.DictReader(open(stp))}
    return [(k, v, st.get(k, {}).get("winner"),
             st.get(k, {}).get("settled_net_usd")) for k, v in sorted(W.items())]


def main():
    corp = {"live_20261210": live(sys.argv[1], sys.argv[2]),
            "friday_20261204": friday(*sys.argv[3:6])}
    for name, rows in corp.items():
        print("\n## %s\n" % name)
        print("| window | winner | venue settled (A) | A fill-basis | B modeled | B-A | residual side won? | B trace |")
        print("|---|---|---|---|---|---|---|---|")
        tA = tB = D(0)
        for w, v, win, settled in rows:
            if not v["fills"] or win not in ("UP", "DOWN"):
                continue
            v["steps"].sort(key=lambda x: x[0])
            A, B, tr, filled = sim(v["steps"], sorted(v["fills"], key=lambda x: x[0]), win)
            inv = defaultdict(D)
            for f in v["fills"]:
                inv[f[1]] += f[2]
            hv = "UP" if inv["UP"] > inv["DOWN"] else "DOWN" if inv["DOWN"] > inv["UP"] else None
            tA += A
            tB += B
            print("| %s | %s | %s | %.4f | %.4f | %+.4f | %s | %s |" % (
                w, win, settled or "n/a", A, B, B - A,
                "n/a" if hv is None else ("YES" if hv == win else "no"),
                "; ".join(" ".join(map(str, x)) for x in tr[:4]) or "-"))
        print("\n**Total** A %.4f, B %.4f, B-A %+.4f" % (tA, tB, tB - tA))


if __name__ == "__main__":
    main()
