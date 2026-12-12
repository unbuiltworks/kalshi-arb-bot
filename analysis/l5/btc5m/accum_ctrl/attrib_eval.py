"""Attribution, component ablation and residual-budget evaluation of the
accumulation controller (MODELLED, offline; owner #251, 2026-12-12).

NO ORDERS, NO NETWORK.  Same inputs, fill models (conservative / neutral),
whole-order fills and own-oracle settlement as replay_eval.py, whose helpers
are reused unchanged.  Every number is MODELLED from logged STEP books;
nothing is a fill, a settled result or realized P&L.

Per modelled fill it records: action type at placement (OPENING = flat
inventory, EXTENSION = controller order on the heavy/equal side,
REPLENISHMENT = layer-originated add on the heavy/equal side, COMPLETION =
any order on the light side), source (logged controller order, layer add,
requote replacement), lot size, quote age at fill, time remaining at fill,
own-side mid move over the next ~30 s, completion REACHABILITY (some later
book in the window would have filled a maker bid on the other side at
<= 0.96 - fill price under the same fill model), the marginal change of the
worst-case settlement floor, the book-implied EV at fill
qty*(own mid - px), and the settled split (matched / residual; unmatched
contracts are allocated pro rata within a side = average-cost split).

usage: attrib_eval.py --set NAME LOG [LOG ...] [--set ...]
       [--arms base,full,...] [--budget 0.10] [--models conservative,neutral]
       [--attrib] [--json OUT]
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_eval as RE  # noqa: E402
from replay_eval import AX  # noqa: E402

Z = D(0)
CAP = D("0.96")
MOVE_S = D("30")

#: arm -> ACCUM_CTRL params (None = layer OFF, the logged placements).
#: "full" = c26284a0 behaviour with per-lot completion (HELDOUT_RESULT `lot`).
_OFF3 = "refresh=0,replenish=0,dynsize=0"
ARMS = {
    "base": None,
    "full": "lot_completion=1",
    "null_on": _OFF3,                                   # layer ON, every component off
    "+refresh": "replenish=0,dynsize=0",
    "+replenish": "refresh=0,dynsize=0",
    "+dynsize": "refresh=0,replenish=0",
    "+lotcompl": _OFF3 + ",lot_completion=1",
    "-refresh": "lot_completion=1,refresh=0",
    "-replenish": "lot_completion=1,replenish=0",
    "-dynsize": "lot_completion=1,dynsize=0",
    "-lotcompl(avg)": "",
}


def budget_arm(b, taper="0.25"):
    return f"lot_completion=1,resid_budget={b},resid_taper={taper}"


def _mid_side(bk, side):
    b, a = D(bk["bid"]), D(bk["ask"])
    m = (b + a) / 2
    return m if side == "UP" else 1 - m


def _floor(q, c):
    return min(q["UP"], q["DOWN"]) - c["UP"] - c["DOWN"]


def replay(ss, *, model, params_env, prm):
    rest, fills = {}, []
    st = {}
    seq = [0]
    cnt = defaultdict(int)
    books = []
    env = None if params_env is None else {"L5_BTC5M_ACCUM_CTRL": "ON",
                                           "L5_BTC5M_ACCUM_CTRL_PARAMS": params_env}
    q = {"UP": Z, "DOWN": Z}
    c = {"UP": Z, "DOWN": Z}
    for i, s in enumerate(ss):
        bk = RE._book(s)                                        # noqa: SLF001
        if bk is None:
            continue
        t = D(str(s.get("t_in_window_s") or 0))
        books.append((t, bk))
        b, a = D(bk["bid"]), D(bk["ask"])
        for oid, o in list(rest.items()):
            own_ask = a if o["side"] == "UP" else 1 - b
            thr = o["px"] - RE.TICK if model == "conservative" else o["px"]
            if own_ask <= thr:
                del rest[oid]
                sd, qq, px = o["side"], o["qty"], o["px"]
                f0 = _floor(q, c)
                other_bid = (1 - a) if sd == "UP" else b
                q[sd] += qq
                c[sd] += qq * px
                fills.append({
                    "side": sd, "qty": qq, "px": px, "t": t, "age": t - o["t"],
                    "kind": o["kind"], "src": o["src"],
                    "feasible_touch": px + other_bid <= CAP,
                    "dF": _floor(q, c) - f0,
                    "ev": qq * (_mid_side(bk, sd) - px), "nbk": len(books) - 1})
                cnt["fills"] += 1
        for oid in s.get("cancelled") or []:
            rest.pop(RE.order_token(oid), None)
        places = []
        for p in s.get("placed") or []:
            oid = (RE.order_token(p[3]) if len(p) > 3 and p[3]
                   else ("anon", i, p[0], str(p[1])))
            places.append({"op": "PLACE", "side": p[0], "price": D(str(p[1])),
                           "qty": D(str(p[2])), "post_only": True,
                           "intent": "BUY", "reason": "STRADDLE_LEG",
                           "slot": 0, "_oid": oid})
        if env is not None:
            raw = {}
            for sd in ("UP", "DOWN"):
                lots = [[str(f["qty"]), str(f["qty"] * f["px"])] for f in fills if f["side"] == sd]
                raw[sd] = {"qty": str(q[sd]), "cost": str(c[sd]), "lots": lots}
            resting = [{"id": k, "side": o["side"], "price": str(o["px"]),
                        "qty": str(o["qty"]), "age_s": float(t - o["t"]),
                        "reason": o.get("reason") or "STRADDLE_LEG"}
                       for k, o in rest.items()]
            dec, _ = AX.apply({"action": "X", "orders": places},
                              market=s["market"], book=bk, inventory=raw,
                              resting=resting, p_up=None, loss_room_usd="0.50",
                              params=prm, t_in_window_s=t, state=st,
                              max_live=4, env=env)
            orders = dec["orders"]
        else:
            orders = places
        for o in orders:
            if o.get("op") == "CANCEL":
                rest.pop(o["id"], None)
                cnt["cancels"] += 1
            elif o.get("op") == "PLACE":
                seq[0] += 1
                sd = o["side"]
                if q["UP"] == 0 and q["DOWN"] == 0:
                    kind = "OPENING"
                elif q[sd] < q["DOWN" if sd == "UP" else "UP"]:
                    kind = "COMPLETION"
                elif o.get("_oid"):
                    kind = "EXTENSION"
                else:
                    kind = "REPLENISHMENT"
                src = "controller" if o.get("_oid") else (
                    "layer_add" if o.get("reason") == "STRADDLE_LEG" or kind == "COMPLETION"
                    else "replacement")
                oid = o.get("_oid") or ("ax", i, seq[0])
                rest[oid] = {"side": sd, "px": D(str(o["price"])),
                             "qty": D(str(o["qty"])), "t": t,
                             "reason": o.get("reason"), "kind": kind, "src": src}
                cnt["orders"] += 1
    # price move after fill (~30 s later, or the last book); completion
    # REACHABLE later in the window: some later book whose other-side ask is
    # low enough that a maker bid at <= cap - px would fill under this model
    for f in fills:
        oth = "DOWN" if f["side"] == "UP" else "UP"
        thr = CAP - f["px"] - (RE.TICK if model == "conservative" else Z)
        f["feasible"] = any(
            ((D(bk["ask"]) if oth == "UP" else 1 - D(bk["bid"])) <= thr)
            for _, bk in books[f["nbk"] + 1:])
        j = f["nbk"]
        while j + 1 < len(books) and books[j][0] < f["t"] + MOVE_S:
            j += 1
        f["move"] = _mid_side(books[j][1], f["side"]) - _mid_side(books[f["nbk"]][1], f["side"])
    return fills, cnt


def settle(fills, outcome):
    """Per-fill matched / residual quantity and settled P&L.  Matched
    contracts are allocated PRO RATA within a side (average-cost basis, the
    same split as l5_btc5m_capacity_report.settled_split, so totals match
    HELDOUT_RESULT.md conventions)."""
    q = {s: sum((f["qty"] for f in fills if f["side"] == s), Z) for s in ("UP", "DOWN")}
    m = min(q.values())
    for f in fills:
        fr = m / q[f["side"]]
        win = D(1) if f["side"] == outcome else Z
        f["mq"] = f["qty"] * fr
        f["rq"] = f["qty"] - f["mq"]
        f["matched"] = f["mq"] * (win - f["px"])
        f["resid"] = f["rq"] * (win - f["px"])
    return fills


def run(paths, model, arms):
    recs = []
    for p in paths:
        recs += list(RE.iter_records(RE.load_lines(Path(p).read_text())))
    steps, outcome = RE.windows(recs)
    prm = RE.params()
    out = {a: [] for a in arms}
    for mk, ss in sorted(steps.items()):
        oc = outcome.get(mk)
        if oc not in ("UP", "DOWN"):
            continue
        for a, pe in arms.items():
            fl, cnt = replay(ss, model=model, params_env=pe, prm=prm)
            settle(fl, oc)
            q = {s: sum((f["qty"] for f in fl if f["side"] == s), Z) for s in ("UP", "DOWN")}
            cst = sum((f["qty"] * f["px"] for f in fl), Z)
            out[a].append({"market": mk, "fills": fl, "cnt": cnt,
                           "end_floor": min(q.values()) - cst,
                           "pairs": min(q.values())})
    return out


# ---------------------------------------------------------------- tables
def _sum(rows, k):
    return sum((f[k] for r in rows for f in r["fills"]), Z)


def summary(res):
    out = ["| arm | windows | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels "
           "| sum end floor $ | sum book EV at fill $ |", "|" + "---|" * 12]
    for a, rows in res.items():
        out.append(
            f"| {a} | {len(rows)} | {_sum(rows,'matched') + _sum(rows,'resid'):+.4f} | "
            f"{_sum(rows,'matched'):+.4f} | {_sum(rows,'resid'):+.4f} | {_sum(rows,'mq'):.2f} | "
            f"{_sum(rows,'rq'):.2f} | {sum(r['cnt']['fills'] for r in rows)} | "
            f"{sum(r['cnt']['orders'] for r in rows)} | {sum(r['cnt']['cancels'] for r in rows)} | "
            f"{sum((r['end_floor'] for r in rows), Z):+.4f} | {_sum(rows,'ev'):+.4f} |")
    return "\n".join(out)


def _bucket(f, dim):
    if dim == "action":
        return f["kind"]
    if dim == "source":
        return f["src"]
    if dim == "lot":
        n = f["qty"] * f["px"]
        return "<$0.05" if n < D("0.05") else "$0.05-0.10" if n < D("0.10") else \
            "$0.10-0.20" if n < D("0.20") else ">=$0.20"
    if dim == "quote_age":
        a = f["age"]
        return "<=5s" if a <= 5 else "5-20s" if a <= 20 else "20-60s" if a <= 60 else ">60s"
    if dim == "time_left":
        tl = 300 - f["t"]
        return ">=200s" if tl >= 200 else "100-200s" if tl >= 100 else "30-100s" if tl >= 30 else "<30s"
    if dim == "move_30s":
        m = f["move"]
        return "adverse <=-0.03" if m <= D("-0.03") else "-0.03..0" if m < 0 else \
            "0..+0.03" if m < D("0.03") else "favorable >=+0.03"
    if dim == "completion_feasible":
        if f["kind"] == "COMPLETION":
            return "n/a (is completion)"
        return "reachable later" if f["feasible"] else "NOT reachable in window"
    raise KeyError(dim)


DIMS = ("action", "source", "lot", "quote_age", "time_left", "move_30s", "completion_feasible")


def attribution(res, a, b, dim):
    agg = {x: defaultdict(lambda: Z) for x in (a, b)}
    for x in (a, b):
        for r in res[x]:
            for f in r["fills"]:
                k = _bucket(f, dim)
                g = agg[x][k]  # noqa: F841
                for key in ("qty", "rq", "resid", "matched", "dF", "ev"):
                    agg[x][(k, key)] += f[key]
                agg[x][(k, "n")] += 1
    keys = sorted({k for x in (a, b) for (k, _) in [kk for kk in agg[x] if isinstance(kk, tuple)]})
    out = [f"| {dim} | fills {a} / {b} | resid ct {a} / {b} | resid $ {a} / {b} | "
           f"incr resid $ ({b}-{a}) | incr matched $ | incr floor dF $ | incr book EV $ |",
           "|" + "---|" * 8]
    for k in keys:
        def g(x, key):
            return agg[x][(k, key)]
        out.append(f"| {k} | {g(a,'n')} / {g(b,'n')} | {g(a,'rq'):.2f} / {g(b,'rq'):.2f} | "
                   f"{g(a,'resid'):+.4f} / {g(b,'resid'):+.4f} | {g(b,'resid') - g(a,'resid'):+.4f} | "
                   f"{g(b,'matched') - g(a,'matched'):+.4f} | {g(b,'dF') - g(a,'dF'):+.4f} | "
                   f"{g(b,'ev') - g(a,'ev'):+.4f} |")
    return "\n".join(out)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", action="append", nargs="+", metavar=("TITLE", "LOG"))
    ap.add_argument("--arms", default=",".join(ARMS))
    ap.add_argument("--budget", action="append", default=[],
                    help="add arm full+budget=B (USD)")
    ap.add_argument("--models", default="conservative,neutral")
    ap.add_argument("--attrib", action="store_true")
    ap.add_argument("--json")
    a = ap.parse_args()
    arms = {k: ARMS[k] for k in a.arms.split(",") if k}
    for bgt in a.budget:
        arms[f"full+budget{bgt}"] = budget_arm(bgt)
    dump = {}
    for title, *logs in a.set:
        for model in a.models.split(","):
            res = run(logs, model, arms)
            print(f"## {title} - {model} fills (MODELLED)\n")
            print(summary(res))
            print()
            if a.attrib and "base" in res and "full" in res:
                for dim in DIMS:
                    print(attribution(res, "base", "full", dim))
                    print()
            dump[f"{title}/{model}"] = {
                k: [{"market": r["market"], "net": str(sum((f["matched"] + f["resid"] for f in r["fills"]), Z)),
                     "matched": str(sum((f["matched"] for f in r["fills"]), Z)),
                     "resid": str(sum((f["resid"] for f in r["fills"]), Z))} for r in v]
                for k, v in res.items()}
    if a.json:
        Path(a.json).write_text(json.dumps(dump))
