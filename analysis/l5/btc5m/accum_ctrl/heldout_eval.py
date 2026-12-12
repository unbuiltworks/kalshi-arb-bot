"""Held-out MODELLED replay: lot-level vs average-cost completion, the
controller-driven OPEN arm, opening bottleneck and accumulation cycles.

NO ORDERS, NO NETWORK.  Same inputs, fill models and settlement as
replay_eval.py (whose helpers are reused unchanged).  Every number is
MODELLED from logged STEP books; nothing is a fill or realized P&L.

Arms (every hard cap in params() and fit_caps stays active in all arms):
  base      logged placements only
  avg       + ACCUM_CTRL, completion on the window-average basis (default)
  lot       + ACCUM_CTRL, lot_completion=1 (per-lot pair cap)
  avg_open  avg + open_from_flat=1
  lot_open  lot + open_from_flat=1
Stage A (isolation) = avg vs lot.  Stage B (full) = lot_open (avg_open shown).

usage: heldout_eval.py --set NAME LOG [LOG ...] [--set ...]
"""
from __future__ import annotations

import sys
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay_eval as RE  # noqa: E402
from replay_eval import AX, Fill, inventory, settled_split  # noqa: E402

Z = D(0)
CAP = D("0.96")
ARMS = {
    "base": None,
    "avg": "",
    "lot": "lot_completion=1",
    "avg_open": "open_from_flat=1",
    "lot_open": "lot_completion=1,open_from_flat=1",
}


def _inv(fills):
    q = {"UP": Z, "DOWN": Z}
    c = {"UP": Z, "DOWN": Z}
    for sd, qq, p, _ in fills:
        q[sd] += qq
        c[sd] += qq * p
    return q, c


def _floor(q, c):
    return min(q["UP"], q["DOWN"]) - c["UP"] - c["DOWN"]


def _resid_usd(q, c):
    h = "UP" if q["UP"] > q["DOWN"] else "DOWN"
    l_ = "DOWN" if h == "UP" else "UP"
    if q[h] <= q[l_]:
        return Z
    return (q[h] - q[l_]) * c[h] / q[h]


def replay(ss, *, model, params_env, prm):
    """Mirror of replay_eval.replay with per-step tracking."""
    rest, fills, st = {}, [], {}
    seq = [0]
    cnt = defaultdict(int)
    tr = {"first_fill_t": None, "first_place_t": None, "flat_idle_steps": 0,
          "flat_steps": 0, "peak_dep": Z, "dep_sum": Z, "n": 0,
          "peak_resid": Z, "worst_floor": None, "cycles": []}
    env = None if params_env is None else {"L5_BTC5M_ACCUM_CTRL": "ON",
                                           "L5_BTC5M_ACCUM_CTRL_PARAMS": params_env}
    prev_m = Z
    for i, s in enumerate(ss):
        bk = RE._book(s)                                        # noqa: SLF001
        if bk is None:
            continue
        t = D(str(s.get("t_in_window_s") or 0))
        for f in RE._fills(rest, bk, model):                    # noqa: SLF001
            fills.append(f)
            cnt["fills"] += 1
            if tr["first_fill_t"] is None:
                tr["first_fill_t"] = t
        q, c = _inv(fills)
        m = min(q["UP"], q["DOWN"])
        if m > prev_m:                       # a completion closed a cycle
            tr["cycles"].append((str(t), _floor(q, c)))
            prev_m = m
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
                lots = [[str(qq), str(qq * pp)] for s2, qq, pp, _ in fills if s2 == sd]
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
        flat = q["UP"] == 0 and q["DOWN"] == 0
        n_place = 0
        for o in orders:
            if o.get("op") == "CANCEL":
                rest.pop(o["id"], None)
                cnt["cancels"] += 1
            elif o.get("op") == "PLACE":
                seq[0] += 1
                n_place += 1
                oid = o.get("_oid") or ("ax", i, seq[0])
                rest[oid] = {"side": o["side"], "px": D(str(o["price"])),
                             "qty": D(str(o["qty"])), "t": t,
                             "reason": o.get("reason")}
                cnt["orders"] += 1
                if tr["first_place_t"] is None:
                    tr["first_place_t"] = t
        if flat:
            tr["flat_steps"] += 1
            if not rest:
                tr["flat_idle_steps"] += 1
        dep = c["UP"] + c["DOWN"] + sum((o["px"] * o["qty"] for o in rest.values()), Z)
        tr["peak_dep"] = max(tr["peak_dep"], dep)
        tr["dep_sum"] += dep
        tr["n"] += 1
        tr["peak_resid"] = max(tr["peak_resid"], _resid_usd(q, c))
        fl = _floor(q, c)
        tr["worst_floor"] = fl if tr["worst_floor"] is None else min(tr["worst_floor"], fl)
    q, c = _inv(fills)
    tr["end_resid"] = _resid_usd(q, c)
    tr["pair_cost"] = (c["UP"] / q["UP"] + c["DOWN"] / q["DOWN"]) \
        if q["UP"] > 0 and q["DOWN"] > 0 else None
    tr["end_floor"] = _floor(q, c)
    return [Fill(sd, qq, p, "MODEL", None, None) for sd, qq, p, _ in fills], cnt, tr


def run(paths, model):
    recs = []
    for p in paths:
        recs += list(RE.iter_records(RE.load_lines(Path(p).read_text())))
    steps, outcome = RE.windows(recs)
    prm = RE.params()
    rows = []
    for mk, ss in sorted(steps.items()):
        oc = outcome.get(mk)
        if oc not in ("UP", "DOWN"):
            continue
        r = {"market": mk}
        for arm, pe in ARMS.items():
            fl, cnt, tr = replay(ss, model=model, params_env=pe, prm=prm)
            inv = inventory(fl)
            r[arm] = dict(settled_split(inv, Z, oc), matched_q=inv["matched"],
                          resid_q=inv["residual"], **cnt, **tr)
        rows.append(r)
    return rows


def _s(rows, a, k):
    return sum((r[a].get(k, 0) for r in rows), Z)


def table_econ(rows, arms):
    out = ["| arm | net $ | matched $ | residual $ | matched ct | residual ct | fills | orders | cancels "
           "| peak deployed $ (cap 2.00) | avg deployed $ | worst floor $ (campaign) | mean window worst floor $ "
           "| peak resid $ | end resid $ (sum) | windows pair cost > 0.96 / with pairs |",
           "|" + "---|" * 16]
    n = len(rows) or 1
    for a in arms:
        pk = max((r[a]["peak_dep"] for r in rows), default=Z)
        avg = sum((r[a]["dep_sum"] / r[a]["n"] for r in rows if r[a]["n"]), Z) / n
        wf = [r[a]["worst_floor"] for r in rows if r[a]["worst_floor"] is not None]
        pcs = [r[a]["pair_cost"] for r in rows if r[a]["pair_cost"] is not None]
        out.append(
            f"| {a} | {_s(rows,a,'net'):+.4f} | {_s(rows,a,'matched'):+.4f} | "
            f"{_s(rows,a,'residual'):+.4f} | {_s(rows,a,'matched_q')} | {_s(rows,a,'resid_q')} | "
            f"{_s(rows,a,'fills')} | {_s(rows,a,'orders')} | {_s(rows,a,'cancels')} | "
            f"{pk:.4f} | {avg:.4f} | {min(wf, default=Z):+.4f} | "
            f"{(sum(wf, Z) / (len(wf) or 1)):+.4f} | "
            f"{max((r[a]['peak_resid'] for r in rows), default=Z):.4f} | "
            f"{_s(rows,a,'end_resid'):.4f} | {sum(1 for p in pcs if p > CAP)} / {len(pcs)} |")
    return "\n".join(out)


def table_open(rows, arms):
    out = ["| arm | windows | no fill (never opened) | no order placed | median t first order s "
           "| median t first fill s | flat steps | flat+idle steps (no resting order) |",
           "|" + "---|" * 8]

    def med(xs):
        xs = sorted(xs)
        return "n/a" if not xs else f"{xs[len(xs) // 2]:.1f}"
    for a in arms:
        out.append(
            f"| {a} | {len(rows)} | {sum(1 for r in rows if r[a]['first_fill_t'] is None)} | "
            f"{sum(1 for r in rows if r[a]['first_place_t'] is None)} | "
            f"{med([r[a]['first_place_t'] for r in rows if r[a]['first_place_t'] is not None])} | "
            f"{med([r[a]['first_fill_t'] for r in rows if r[a]['first_fill_t'] is not None])} | "
            f"{_s(rows,a,'flat_steps')} | {_s(rows,a,'flat_idle_steps')} |")
    return "\n".join(out)


def table_cycles(rows, arms):
    out = ["| arm | windows with >=1 cycle | total cycles | max cycles/window "
           "| windows floor GROWS across cycles | windows PAIRS ONLY (floor not higher than after 1st cycle) |",
           "|" + "---|" * 6]
    for a in arms:
        cy = [r[a]["cycles"] for r in rows]
        multi = [c for c in cy if len(c) >= 2]
        grows = sum(1 for c in multi if c[-1][1] > c[0][1])
        out.append(f"| {a} | {sum(1 for c in cy if c)} | {sum(len(c) for c in cy)} | "
                   f"{max((len(c) for c in cy), default=0)} | {grows} | {len(multi) - grows} |")
    return "\n".join(out)


def per_window(rows, a):
    out = [f"| window | cycles | floor after each cycle $ | end floor $ | pair cost | net $ |",
           "|---|---|---|---|---|---|"]
    for r in rows:
        x = r[a]
        fl = ", ".join(f"{f:+.3f}" for _, f in x["cycles"]) or "-"
        pc = "-" if x["pair_cost"] is None else f"{x['pair_cost']:.3f}"
        out.append(f"| {r['market'][-5:]} | {len(x['cycles'])} | {fl} | "
                   f"{x['end_floor']:+.3f} | {pc} | {x['net']:+.4f} |")
    return "\n".join(out)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", action="append", nargs="+", metavar=("TITLE", "LOG"))
    ap.add_argument("--windows-arm", default="lot_open")
    a = ap.parse_args()
    for title, *logs in a.set:
        for model in ("conservative", "neutral"):
            rows = run(logs, model)
            print(f"## {title} - {model} fills (MODELLED), {len(rows)} settled windows\n")
            print("Economics / capital / exposure\n")
            print(table_econ(rows, list(ARMS)))
            print("\nOpening\n")
            print(table_open(rows, list(ARMS)))
            print("\nAccumulation cycles\n")
            print(table_cycles(rows, list(ARMS)))
            if model == "conservative" and title.startswith("HO_"):
                print(f"\nPer window ({a.windows_arm}, conservative)\n")
                print(per_window(rows, a.windows_arm))
            print()
