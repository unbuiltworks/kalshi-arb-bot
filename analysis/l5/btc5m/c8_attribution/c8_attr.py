"""Attribution of authenticated Campaign 8 fills (2026-12-14): opening pair vs everything after it.
Input: tests/fixtures/l5_c8_actions_20261214.json (fills = [t_s, side, qty, price]; final = settled result)."""
import json, sys
from decimal import Decimal as D
d = json.load(open(sys.argv[1]))
rows, tot = [], {}
for w, r in sorted(d.items()):
    fills = sorted(([f[0], f[1], D(str(f[2])), D(str(f[3]))] for f in r["fills"]), key=lambda f: f[0])
    cost_f = sum(f[2] * f[3] for f in fills); cost, final = D(r["cost"]), D(r["final"])
    q = {"UP": sum(f[2] for f in fills if f[1] == "UP"), "DOWN": sum(f[2] for f in fills if f[1] == "DOWN")}
    win = [s for s in q if abs(q[s] - cost - final) < D("0.00005")]
    winner = win[0] if len(win) == 1 else ("AMBIG" if win else "NONE")
    inv, c, eps, cur, opened = {"UP": D(0), "DOWN": D(0)}, D(0), [], None, None
    for t, s, qty, px in fills:
        before = {k: inv[k] - c for k in inv}
        inv[s] += qty; c += qty * px
        after = {k: inv[k] - c for k in inv}
        bal = inv["UP"] == inv["DOWN"] and inv["UP"] > 0
        if opened is None:
            if bal:
                opened = {"t": t, "qty": inv["UP"], "cost": c, "lock": inv["UP"] - c}
            continue
        if cur is None:
            cur = {"t0": t, "fills": [], "start": before}
        cur["fills"].append((t, s, str(qty), str(px)))
        if bal:
            cur.update(t1=t, closed=True, d_up=after["UP"] - cur["start"]["UP"], d_down=after["DOWN"] - cur["start"]["DOWN"]); eps.append(cur); cur = None
    if cur is not None:
        after = {k: inv[k] - c for k in inv}
        cur.update(t1=None, closed=False, d_up=after["UP"] - cur["start"]["UP"], d_down=after["DOWN"] - cur["start"]["DOWN"]); eps.append(cur)
    fee_gap = cost - cost_f
    row = {"w": w, "arm": r["arm"], "n": len(fills), "winner": winner, "cost": str(cost), "fill_cost": str(cost_f), "cost_gap": str(fee_gap),
           "final": str(final), "opening": None if not opened else {k: str(v) for k, v in opened.items()}, "episodes": []}
    if opened:
        post = final - opened["lock"]
        row["post_pair_delta"] = str(post)
        for e in eps:
            real = e["d_up"] if winner == "UP" else e["d_down"] if winner == "DOWN" else None
            row["episodes"].append({"t0": e["t0"], "t1": e["t1"], "closed": e["closed"], "n": len(e["fills"]), "fills": e["fills"],
                                    "d_up": str(e["d_up"]), "d_down": str(e["d_down"]), "d_lock": str(min(e["d_up"], e["d_down"])),
                                    "realized": None if real is None else str(real)})
    rows.append(row)
json.dump(rows, open(sys.argv[2], "w"), indent=1)
Z = D(0)
print("win  arm n  winner fillcost gap    opening  final   post    | episodes: closed(lock,realized) ; terminal(unmatched cost-side, realized)")
agg = {"open": Z, "final": Z, "closed_real": Z, "closed_lock": Z, "term_real": Z, "term_worst": Z, "n_closed": 0, "n_term": 0, "one_sided": Z, "n_one": 0, "gap": Z}
for r in rows:
    if not r["opening"]:
        agg["one_sided"] += D(r["final"]); agg["n_one"] += 1
        print(r["w"], r["arm"], r["n"], r["winner"], r["fill_cost"], r["cost_gap"], "NO BALANCED OPENING", r["final"]); continue
    cl = [e for e in r["episodes"] if e["closed"]]; te = [e for e in r["episodes"] if not e["closed"]]
    agg["open"] += D(r["opening"]["lock"]); agg["final"] += D(r["final"]); agg["gap"] += D(r["cost_gap"])
    for e in cl: agg["closed_real"] += D(e["realized"] or 0); agg["closed_lock"] += D(e["d_lock"]); agg["n_closed"] += 1
    for e in te: agg["term_real"] += D(e["realized"] or 0); agg["term_worst"] += D(e["d_lock"]); agg["n_term"] += 1
    print(r["w"], r["arm"], r["n"], r["winner"], r["fill_cost"], r["cost_gap"], "t=%s q=%s lock=%s" % (r["opening"]["t"], r["opening"]["qty"], r["opening"]["lock"]), r["final"], r["post_pair_delta"], "|",
          "; ".join("C[%s-%s n%d lock %s real %s]" % (e["t0"], e["t1"], e["n"], e["d_lock"], e["realized"]) for e in cl),
          "; ".join("T[%s n%d worst %s real %s up %s dn %s]" % (e["t0"], e["n"], e["d_lock"], e["realized"], e["d_up"], e["d_down"]) for e in te))
print({k: str(v) for k, v in agg.items()})
