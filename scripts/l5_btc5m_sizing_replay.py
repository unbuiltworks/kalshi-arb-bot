#!/usr/bin/env python3
"""Offline replay of the BTC5m dynamic sizer over logged L5_BTC5M_STEP lines.

NO ORDERS, NO NETWORK. Input: a JSON file {"deploy":[{"timestamp","message"}]}
(Railway log export); lines not prefixed "L5_BTC5M_STEP " are ignored.

Per step it reconstructs:
  * book: bid/ask/bid_shares/ask_shares from `depth_at_decision`;
  * p_up, t_in_window_s; p_age_s assumed 1.0 (not logged -> APPROXIMATE);
  * inventory from the window's logged fills (flat at window start);
  * resting from logged placements minus logged cancels/fills (age 0);
  * loss room = entry.room_usd, else --room (default 0.2566).
The FIXED orders are taken, in order of preference, from
  1. the step's `fixed_counterfactual` (logged from this branch on), or
  2. `_decide_fixed` when --env-json gives the lane's controller variables
     (read through the executor's own effective_params), or
  3. a SYNTHESIZED straddle quote (APPROXIMATE): post-only BUY UP at the
     bid and DOWN at 1-ask, qty --fixed-qty, skipping a side that already
     rests, only on steps the controller logged as a straddle placement
     decision (action OPEN_FAVORITE).
Then it runs `apply` (CURRENT) and `apply_corrected` (CORRECTED) and prints
every component, plus a per-window aggregate.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
from collections import Counter, defaultdict
from decimal import Decimal as D

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from src import l5_btc5m_controller as C          # noqa: E402
from src import l5_btc5m_dynamic_sizing as DS     # noqa: E402

PREFIX = "L5_BTC5M_STEP "


def load(path):
    with open(path) as f:
        d = json.load(f)
    rows = d.get("deploy", d) if isinstance(d, dict) else d
    out = []
    for e in rows:
        m = e.get("message") or ""
        if m.startswith(PREFIX):
            try:
                out.append(json.loads(m[len(PREFIX):]))
            except ValueError:
                pass
    out.sort(key=lambda s: (s.get("market") or "", s.get("utc") or ""))
    return out


def fixed_from_env(step, book, inv, rest, room, env):
    from src import l5_btc5m_execution as X
    old = dict(os.environ)
    try:
        os.environ.update(env)
        stub = type("S", (), {"params": C.Params()})()
        params = X.Executor.effective_params(stub, None) \
            if hasattr(X, "Executor") else C.Params()
        return C._decide_fixed(book=book, t_in_window_s=step["t_in_window_s"],
                               inventory=inv, resting=rest, params=params,
                               p_up=step.get("p_up"), p_age_s=1.0,
                               loss_room_usd=room)
    finally:
        os.environ.clear()
        os.environ.update(old)


def synth_fixed(book, rest, qty):
    sides = {r["side"] for r in rest}
    o = []
    bid, ask = D(book["bid"]), D(book["ask"])
    if "UP" not in sides and D("0") < bid < D("1"):
        o.append(C._place("UP", bid, qty, "SYNTH_STRADDLE"))
    if "DOWN" not in sides and D("0") < D("1") - ask < D("1"):
        o.append(C._place("DOWN", D("1") - ask, qty, "SYNTH_STRADDLE"))
    return {"action": "OPEN_FAVORITE", "why": "SYNTH", "orders": o, "evaluation": {}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("logs")
    ap.add_argument("--room", default="0.2566")
    ap.add_argument("--fixed-qty", default="0.17")
    ap.add_argument("--env-json", help="JSON {VAR: value} of the lane's controller vars")
    ap.add_argument("--quiet", action="store_true", help="aggregates only")
    a = ap.parse_args()
    env = json.load(open(a.env_json)) if a.env_json else None
    steps = load(a.logs)
    win = defaultdict(lambda: {"inv": {"UP": [D(0), D(0)], "DOWN": [D(0), D(0)]},
                               "rest": {}, "rows": []})
    for s in steps:
        mk = s.get("market")
        w = win[mk]
        dd = s.get("depth_at_decision") or {}
        p = s.get("p_up")
        logged_live = [(pl[0], pl[1], pl[2]) for pl in s.get("placed") or []]
        if dd.get("read") and p is not None and s.get("action") == "OPEN_FAVORITE":
            book = {"bid": dd["bid"], "ask": dd["ask"], "age_s": 0.1,
                    "bid_shares": dd.get("bid_shares"), "ask_shares": dd.get("ask_shares")}
            inv = {k: {"qty": str(v[0]), "cost": str(v[1])} for k, v in w["inv"].items()}
            rest = [{"id": k, "side": v[0], "price": v[1], "qty": v[2], "age_s": 0}
                    for k, v in w["rest"].items()]
            room = (s.get("entry") or {}).get("room_usd") or a.room
            src = "SYNTH"
            if s.get("fixed_counterfactual"):
                fx = {"action": "X", "why": "X", "evaluation": {}, "orders": [
                    C._place(o["side"], D(o["price"]), D(o["qty"]), o.get("reason"),
                             post_only=o.get("post_only", True))
                    for o in s["fixed_counterfactual"]]}
                src = "LOGGED"
            elif env is not None:
                fx = fixed_from_env(s, book, inv, rest, room, env)
                src = "DECIDE_FIXED"
            else:
                fx = synth_fixed(book, rest, D(a.fixed_qty))
            kw = dict(book=book, t_in_window_s=s["t_in_window_s"], inventory=inv,
                      resting=rest, p_up=p, p_age_s=1.0, loss_room_usd=room)
            cur = DS.apply(fx, **kw)
            cor = DS.apply_corrected(fx, **kw)
            for tr_c in (cur.get("dynamic_sizing") or {}).get("orders") or []:
                tr_k = next((t for t in (cor.get("dynamic_sizing") or {}).get("orders") or []
                             if t["side"] == tr_c["side"] and t["price"] == tr_c["price"]), {})
                row = {"market": mk, "t": s["t_in_window_s"], "src": src, "p_up": round(p, 4),
                       "side": tr_c["side"], "px": tr_c["price"], "fixed": tr_c["fixed_qty"],
                       "cur_qty": tr_c["qty"], "cur_binding": tr_c.get("binding"),
                       "cor_qty": tr_k.get("qty"), "cor_kind": tr_k.get("kind"),
                       "cor_binding": tr_k.get("binding"),
                       "live_placed": logged_live, "live_why": s.get("why"),
                       "c": tr_c.get("components") or {}, "k": tr_k.get("components") or {}}
                w["rows"].append(row)
                if not a.quiet:
                    c = row["c"]
                    print(f"{mk[-6:]} t={row['t']:6.1f} {row['side']:4} px={row['px']} q={c.get('q')} "
                          f"raw={c.get('raw_edge')} unc={c.get('uncertainty_penalty')} "
                          f"robust={c.get('robust_edge')} hedge={c.get('hedge_per_ct')} "
                          f"ratio={c.get('ratio_pre_clamp')}->{c.get('ratio')} "
                          f"tf={c.get('time_factor')} if={c.get('inventory_factor')} "
                          f"mult={c.get('qty_after_multipliers')} dcap={c.get('depth_cap')}(vis {c.get('depth_visible')}) "
                          f"floor={c.get('qty_after_floor')} room={c.get('qty_after_loss_room')} "
                          f"w={c.get('worst_before')}->{c.get('worst_after')} "
                          f"fixed={row['fixed']} CUR={row['cur_qty']}[{row['cur_binding']}] "
                          f"COR={row['cor_qty']}[{row['cor_kind']}/{row['cor_binding']}] "
                          f"live={logged_live}")
        # advance state from what the live lane actually did this step
        for f in s.get("fills") or []:
            side, q, px, oid = f[0], D(str(f[1])), D(str(f[2])), f[3]
            w["inv"][side][0] += q
            w["inv"][side][1] += q * px
            if oid in w["rest"]:
                r = w["rest"][oid]
                left = r[2] - q
                if left <= 0:
                    del w["rest"][oid]
                else:
                    w["rest"][oid] = (r[0], r[1], left)
        for oid in s.get("cancelled") or []:
            w["rest"].pop(oid, None)
        for pl in s.get("placed") or []:
            w["rest"][pl[3]] = (pl[0], D(str(pl[1])), D(str(pl[2])))
    print("\n=== per-window aggregate ===")
    summary = {}
    for mk, w in win.items():
        rs = w["rows"]
        if not rs:
            continue
        fixed_n = sum(D(r["fixed"]) * D(r["px"]) for r in rs)
        agg = {
            "fixed_place_orders": len(rs),
            "decisions": len({r["t"] for r in rs}),
            "cur_sized_zero": sum(1 for r in rs if D(r["cur_qty"]) == 0),
            "cor_sized_zero": sum(1 for r in rs if D(r["cor_qty"] or 0) == 0),
            "cur_binding": dict(Counter(r["cur_binding"] for r in rs)),
            "cor_binding": dict(Counter(r["cor_binding"] for r in rs)),
            "cor_kind": dict(Counter(r["cor_kind"] for r in rs)),
            "median_robust_edge": str(statistics.median(D(r["c"]["robust_edge"]) for r in rs if r["c"].get("robust_edge"))),
            "median_raw_edge": str(statistics.median(D(r["c"]["raw_edge"]) for r in rs if r["c"].get("raw_edge"))),
            "fixed_notional_usd": str(fixed_n.quantize(D("0.0001"))),
            "cur_notional_usd": str(sum(D(r["cur_qty"]) * D(r["px"]) for r in rs).quantize(D("0.0001"))),
            "cor_notional_usd": str(sum(D(r["cor_qty"] or 0) * D(r["px"]) for r in rs).quantize(D("0.0001"))),
            "live_placements": [p for r in rs for p in r["live_placed"]],
        }
        summary[mk] = agg
        print(mk, json.dumps(agg, indent=1, default=str))
    return summary


if __name__ == "__main__":
    main()
