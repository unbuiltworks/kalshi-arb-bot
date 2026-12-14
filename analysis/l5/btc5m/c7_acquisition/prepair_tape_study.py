"""C7 PRE-PAIR tape study (MODELED; offline only, no network, no account data). Never a live path.

Question (owner #251 01:23Z): should the engine add BEFORE the initial pair completes? Compares, on recorded
public 2 s top-of-book quotes ({slug, t, bid, ask, y}; y = 1 if UP settled), for a 0.50/side two-sided seed:

  D_proxy     as c7c_tape_study.py: both seeds SEED_TICKS below the touch at t >= 10 s; after the first fill the
              complement rests at its seed price, sized to the whole current gap (D's light side completes the
              gap exactly). No other order.
  PRE_a<x>    D_proxy plus the REAL scorer src.l5_btc5m_c7.seed_replenish (prepair "EV", pre_adverse x), called
              every row while exactly one side has filled, with D's caps emulated over every fill subset
              (per side $1.20, unmatched $0.40, worst-case window loss $0.50). As in DI.engine, a pre-pair
              candidate is dropped on the side D already quotes (the light side), so in practice it is a
              heavy-side (same-side EXTEND) add. One own pre-pair order at a time, replaced only when the scorer
              says so (REP_KEEP_RESTING otherwise). Once the complement fills (pair established) pre-pair adds
              stop and an unfilled pre-pair order is cancelled. Any heavy add that filled enlarges the gap the
              complement must fill.
Fill models: CENTRAL -- a resting buy fills when a later row trades THROUGH it (opposite touch at/through our
price); PESSIMISTIC -- one tick through. No oracle fills, no queue position. Maker fee 0, rewards 0, rebates 0.
Split (chronological): TRAIN = Nov 17-18, TEST = Nov 19-20. pre_adverse is chosen on TRAIN only.
Score: settled net per window in dollars. One-sided outcomes (complement never filled) and completed pairs are
reported separately, with the pre-pair add's own contribution.

  python analysis/l5/btc5m/c7_acquisition/prepair_tape_study.py ROWS.json
"""
import collections
import itertools
import json
import os
import sys
from decimal import Decimal as D

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../..")))
from src import l5_btc5m_c7 as C7  # noqa: E402

SEED_TICKS = 5
QTY = D("0.5")
T_SEED, T_END = 10.0, 270.0
SIDE_CAP, UNM_CAP, LOSS_CAP = D("1.20"), D("0.40"), D("0.50")
Z = D("0")


def caps_ok(q, c, orders):
    """every subset of `orders` (side, qty, px) filling: per-side cost, unmatched $ and worst-case loss."""
    for r in range(len(orders) + 1):
        for sub in itertools.combinations(orders, r):
            qq, cc = dict(q), dict(c)
            for s, x, p in sub:
                qq[s] += x
                cc[s] += x * p
            tot = cc["UP"] + cc["DOWN"]
            if max(cc.values()) > SIDE_CAP or -min(qq["UP"] - tot, qq["DOWN"] - tot) > LOSS_CAP:
                return False
            h = "UP" if qq["UP"] >= qq["DOWN"] else "DOWN"
            lt = "DOWN" if h == "UP" else "UP"
            if qq[h] > 0 and (qq[h] - qq[lt]) * cc[h] / qq[h] > UNM_CAP:
                return False
    return True


def run(qs, arm, fm, adverse):
    th = D("0") if fm == "CENTRAL" else D("0.01")
    qs = [q for q in qs if q["t"] >= T_SEED]
    if len(qs) < 20:
        return None
    y = qs[0]["y"]
    b0, a0 = D(str(qs[0]["bid"])), D(str(qs[0]["ask"]))
    pu, pd = b0 - SEED_TICKS * C7.TICK, (1 - a0) - SEED_TICKS * C7.TICK
    first = None
    for i, q in enumerate(qs[1:], 1):
        if q["t"] > T_END:
            break
        bid, ask = D(str(q["bid"])), D(str(q["ask"]))
        if ask <= pu - th:
            first = ("UP", pu, i)
            break
        if bid >= 1 - pd + th:
            first = ("DOWN", pd, i)
            break
    if first is None:
        return ("none", Z, Z, 0)
    h, pa, i = first
    lt = "DOWN" if h == "UP" else "UP"
    seed_c = pd if h == "UP" else pu
    qty = {"UP": Z, "DOWN": Z}
    cost = {"UP": Z, "DOWN": Z}
    qty[h], cost[h] = QTY, QTY * pa
    pre = None                      # (side, qty, px) own pre-pair order
    add_q, add_c = Z, Z            # filled pre-pair adds
    p7 = C7.config({C7.ENV: json.dumps({"prepair": "EV", "pre_adverse": str(adverse), "rep_qty": "0.15",
                                        "rep_margin": "0.04", "rep_adverse": "0.02",
                                        "pre_pairsafe": "ON" if arm.endswith("_ps") else "OFF",
                                        **({"pre_pcomp": "1", "pre_resid": "0"} if arm.endswith("_uncond")
                                           else {})})})
    paired = False

    def side_px(side, bid, ask):    # (bid, ask) of a side from the UP quote
        return (bid, ask) if side == "UP" else (1 - ask, 1 - bid)

    for q in qs[i + 1:]:
        if q["t"] > T_END:
            break
        bid, ask = D(str(q["bid"])), D(str(q["ask"]))
        gap = qty[h] - qty[lt]
        # fills of orders resting from the previous row (trade-through of this row)
        _, cask = side_px(lt, bid, ask)
        if gap > 0 and cask <= seed_c - th:
            qty[lt] += gap
            cost[lt] += gap * seed_c
            paired = True
        if pre is not None:
            s, x, p = pre
            _, sa = side_px(s, bid, ask)
            if sa <= p - th:
                qty[s] += x
                cost[s] += x * p
                add_q += x
                add_c += x * p
                pre = None
        if paired:
            # a pre-pair fill on the heavy side in the same row enlarges the gap: complement stays resting
            if qty[h] - qty[lt] > 0:
                paired = False
            else:
                pre = None
                break
        if arm == "D_proxy":
            continue
        t = D(str(q["t"]))
        gap = qty[h] - qty[lt]
        pend = [(lt, gap, seed_c)] if gap > 0 else []
        own = [(pre[0], pre[1], pre[2])] if pre else []

        def fits(orders, _p=pend, _own=own):
            unc = [o for o in _own if o[0] in {x["side"] for x in orders}]
            allo = _p + unc + [(o["side"], o["qty"], o["price"]) for o in orders]
            ok = caps_ok(qty, cost, allo)
            return ok, ([] if ok else ["UNMATCHED"]), ok
        cands, tr = C7.candidates(qty=qty, cost=cost, pending=[(s, x, p) for s, x, p in pend],
                                  fills=[(h,)], book={"bid": bid, "ask": ask}, t_in_window_s=t, fee=Z, c7=p7,
                                  own=own, fits=fits, pre_exclude={lt})
        cands = [o for o in cands if o["src"] == C7.PRE_SRC and o["side"] != lt]   # D quotes the light side
        if cands:
            o = cands[0]
            pre = (o["side"], o["qty"], o["price"])
        else:
            pre = None
    complete = qty[lt] >= qty[h]
    pay_up, pay_dn = qty["UP"] - cost["UP"] - cost["DOWN"], qty["DOWN"] - cost["UP"] - cost["DOWN"]
    net = pay_up if y == 1 else pay_dn
    add_pnl = (add_q * (1 if (h == "UP") == (y == 1) else 0)) - add_c
    return ("pair" if complete else "one", net, add_pnl, 1 if add_q > 0 else 0)


def main(path):
    rows = json.load(open(path))
    W = collections.defaultdict(list)
    for r in rows:
        if 0 < r["bid"] < r["ask"] < 1:
            W[r["slug"]].append(r)
    names = sorted(W)
    split = {"TRAIN_nov17_18": [w for w in names if "-11-17-" in w or "-11-18-" in w],
             "TEST_nov19_20": [w for w in names if "-11-19-" in w or "-11-20-" in w]}
    arms = [("D_proxy", None), ("PRE_a0.035_uncond", D("0.035")), ("PRE_a0.035", D("0.035")),
            ("PRE_a0.000", D("0")), ("PRE_a0.035_ps", D("0.035"))]
    print("MODELED (offline replay of public 2 s quotes; not realized). %d windows; 0.5 shares/leg seed; "
          "pre-pair clip <= 0.15; $ per window total." % len(names))
    for sp, ws in split.items():
        for fm in ("CENTRAL", "PESSIMISTIC"):
            res = {a: {w: run(sorted(W[w], key=lambda x: x["t"]), a, fm, adv) for w in ws} for a, adv in arms}
            dd = res["D_proxy"]
            print("\n### %s / %s" % (sp, fm))
            print("| arm | n | net $ | vs D $ | pairs | one-sided | one-sided net $ | windows w/ add filled | "
                  "delta vs D in arm-one-sided windows $ | delta vs D in arm-paired windows $ | "
                  "pairs D lost to the add (D paired, arm one-sided) |")
            print("|---|---|---|---|---|---|---|---|---|---|---|")
            base = sum(x[1] for x in dd.values() if x)
            for a, _ in arms:
                rr = {w: x for w, x in res[a].items() if x}
                c = collections.Counter(x[0] for x in rr.values())
                net = sum(x[1] for x in rr.values())
                dl = {k: sum(x[1] - dd[w][1] for w, x in rr.items() if x[0] == k) for k in ("one", "pair")}
                lost = sum(1 for w, x in rr.items() if x[0] == "one" and dd[w][0] == "pair")
                print("| %s | %d | %+.3f | %+.3f | %d | %d | %+.3f | %d | %+.3f | %+.3f | %d |" % (
                    a, len(rr), net, net - base, c["pair"], c["one"],
                    sum(x[1] for x in rr.values() if x[0] == "one"), sum(x[3] for x in rr.values()),
                    dl["one"], dl["pair"], lost))

if __name__ == "__main__":
    main(sys.argv[1])
