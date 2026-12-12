"""Path-aware MODELLED replay of L5_BTC5M_ACCUM_CTRL against logged STEPs.

NO ORDERS, NO NETWORK.  Input: lane log text (`L5_BTC5M_* {json}` lines, or a
Railway deploy-log JSON export).  For every window with a SETTLE_RECON
outcome, two arms are replayed through the SAME fill model on the logged
STEP books (top of book, ~5 s apart):

  baseline   the controller's logged placements, resting until modelled
             filled, logged-cancelled, or window end;
  candidate  the same logged placements passed through
             src/l5_btc5m_accum_ctrl.apply each step (reprice/resize,
             requotes with cancel -> replacement on a later step,
             replenishment adds, residual policy), on the arm's OWN
             modelled inventory and resting orders.

Fill models (pre-declared):
  conservative  a resting bid fills only when a later STEP's own-side ask is
                at least one tick THROUGH it (ask <= px - 0.01);
  neutral       a resting bid fills when a later STEP's own-side ask
                reaches it (ask <= px).
Fills are whole-order.  Settlement: own-oracle outcome (UNVERIFIED).
Everything here is MODELLED; nothing is a fill or realized P&L.
"""
from __future__ import annotations

import sys
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from l5_btc5m_capacity_report import (Fill, iter_records, load_lines,  # noqa: E402
                                      inventory, order_token, settled_split)
from src import l5_btc5m_accum_ctrl as AX  # noqa: E402
from src import l5_btc5m_controller as C  # noqa: E402

Z = D(0)
TICK = D("0.01")
ON = {"L5_BTC5M_ACCUM_CTRL": "ON"}


def params():
    return C.Params(max_exposure_usd=D("2.00"),
                    straddle_max_window_loss_usd=D("0.50"),
                    straddle_max_unmatched_usd=D("0.40"),
                    straddle_max_side_usd=D("1.00"), clip_usd=D("0.10"),
                    straddle_max_completed_pair_cost=D("0.96"))


def windows(records):
    steps, outcome = defaultdict(list), {}
    for lab, r in records:
        m = r.get("market")
        if lab == "L5_BTC5M_STEP" and m:
            steps[m].append(r)
        elif lab == "L5_BTC5M_SETTLE_RECON" and m:
            outcome[m] = r.get("outcome_venue") or r.get("outcome_own")
    return steps, outcome


def _book(s):
    d = s.get("depth_at_decision") or {}
    try:
        b, a = D(str(d["bid"])), D(str(d["ask"]))
    except Exception:                                          # noqa: BLE001
        return None
    if not Z < b < a < 1:
        return None
    return {"bid": str(b), "ask": str(a), "bid_shares": d.get("bid_shares"),
            "ask_shares": d.get("ask_shares")}


def _fills(rest, bk, model):
    b, a = D(bk["bid"]), D(bk["ask"])
    out = []
    for oid, o in list(rest.items()):
        own_ask = a if o["side"] == "UP" else 1 - b
        thr = o["px"] - TICK if model == "conservative" else o["px"]
        if own_ask <= thr:
            out.append((o["side"], o["qty"], o["px"], o.get("reason")))
            del rest[oid]
    return out


def replay(ss, *, model, candidate, prm):
    rest, fills, st = {}, [], {}
    seq = [0]
    counts = defaultdict(int)

    def inv_raw():
        out = {}
        for s in ("UP", "DOWN"):
            lots = [[str(q), str(q * p)] for sd, q, p, _ in fills if sd == s]
            out[s] = {"qty": str(sum((D(x[0]) for x in lots), Z)),
                      "cost": str(sum((D(x[1]) for x in lots), Z)), "lots": lots}
        return out

    for i, s in enumerate(ss):
        bk = _book(s)
        if bk is None:
            continue
        t = D(str(s.get("t_in_window_s") or 0))
        for f in _fills(rest, bk, model):
            fills.append(f)
            counts["fills"] += 1
        # STEP.cancelled carries venue ids; placed[3] carries the same id raw,
        # or its oid- token in sanitized fixtures (older fixtures left
        # `cancelled` raw).  Key both through order_token so they match.
        for oid in s.get("cancelled") or []:
            rest.pop(order_token(oid), None)
        places = []
        for p in s.get("placed") or []:
            oid = (order_token(p[3]) if len(p) > 3 and p[3]
                   else ("anon", i, p[0], str(p[1])))
            places.append({"op": "PLACE", "side": p[0], "price": D(str(p[1])),
                           "qty": D(str(p[2])), "post_only": True,
                           "intent": "BUY", "reason": "STRADDLE_LEG",
                           "slot": 0, "_oid": oid})
        if candidate:
            resting = [{"id": k, "side": o["side"], "price": str(o["px"]),
                        "qty": str(o["qty"]), "age_s": float(t - o["t"]),
                        "reason": o.get("reason") or "STRADDLE_LEG"}
                       for k, o in rest.items()]
            dec, tr = AX.apply({"action": "X", "orders": places},
                               market=s["market"], book=bk,
                               inventory=inv_raw(), resting=resting,
                               p_up=None, loss_room_usd="0.50", params=prm,
                               t_in_window_s=t, state=st, max_live=4, env=ON)
            orders = dec["orders"]
        else:
            orders = places
        for o in orders:
            if o.get("op") == "CANCEL":
                rest.pop(o["id"], None)
                counts["cancels"] += 1
            elif o.get("op") == "PLACE":
                seq[0] += 1
                oid = o.get("_oid") or ("ax", i, seq[0])
                rest[oid] = {"side": o["side"], "px": D(str(o["price"])),
                             "qty": D(str(o["qty"])), "t": t,
                             "reason": o.get("reason")}
                counts["orders"] += 1
    return [Fill(sd, q, p, "MODEL", None, None) for sd, q, p, _ in fills], counts


def run(paths, model):
    recs = []
    for p in paths:
        recs += list(iter_records(load_lines(Path(p).read_text())))
    steps, outcome = windows(recs)
    prm = params()
    rows = []
    for m, ss in sorted(steps.items()):
        oc = outcome.get(m)
        if oc not in ("UP", "DOWN"):
            continue
        r = {"market": m}
        for arm in ("base", "cand"):
            fl, cnt = replay(ss, model=model, candidate=arm == "cand", prm=prm)
            inv = inventory(fl)
            r[arm] = dict(settled_split(inv, Z, oc), matched_q=inv["matched"],
                          resid_q=inv["residual"], fills=cnt["fills"],
                          orders=cnt["orders"], cancels=cnt["cancels"])
        rows.append(r)
    return rows


def summarize(rows, title, model):
    def s(a, k):
        return sum((r[a][k] for r in rows), Z)
    out = [f"### {title} — {model} fills (MODELLED): {len(rows)} settled windows",
           "| arm | matched $ | residual $ | net $ | matched ct | residual ct | fills | orders | cancels |",
           "|---|---|---|---|---|---|---|---|---|"]
    for a, lab in (("base", "baseline (logged placements, same fill model)"),
                   ("cand", "+ ACCUM_CTRL")):
        out.append(f"| {lab} | {s(a,'matched'):+.4f} | {s(a,'residual'):+.4f} | "
                   f"{s(a,'net'):+.4f} | {s(a,'matched_q')} | {s(a,'resid_q')} | "
                   f"{s(a,'fills')} | {s(a,'orders')} | {s(a,'cancels')} |")
    return "\n".join(out)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", action="append", nargs="+", metavar=("TITLE", "LOG"))
    a = ap.parse_args()
    for title, *logs in a.set:
        for model in ("conservative", "neutral"):
            print(summarize(run(logs, model), title, model))
            print()
