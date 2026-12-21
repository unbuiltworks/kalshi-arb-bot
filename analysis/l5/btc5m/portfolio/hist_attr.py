"""HISTORICAL fill attribution through the offline selector (research.portfolio_accum). Not a replay.

Each recorded own fill after both sides are first held is offered to the selector as ONE fresh clip, with the
inventory and peak as they were just before it. Static: later fills are taken as they happened even when an
earlier one is refused. Value conditional on a fill = book mid of the side at the last recorded row at or before
the SUBMIT, less the controller's default adverse haircut; where no book is recorded the valuation is
UNAVAILABLE and only the risk / retention test is reported. risk_left = 0 (no budget created).

  python analysis/l5/btc5m/portfolio/hist_attr.py c8 tests/fixtures/l5_c8_actions_20261214.json out.json
  python analysis/l5/btc5m/portfolio/hist_attr.py f  <bench_rows6.json> out.json
"""
import bisect, json, sys
from decimal import Decimal as D
sys.path.insert(0, ".")
from research import portfolio_accum as PA  # noqa: E402
from src import l5_btc5m_dynamic_inventory as DI  # noqa: E402
from src import l5_btc5m_winwin_seed as WW  # noqa: E402

Z = D(0)
HAIR = DI.DEFAULTS["adverse_haircut"]
LIM = WW.bound_limits()


def walk(fills, submits, rows, winner):
    """fills [(t, side, qty, px)], submits [(t, side, px, qty)], rows [(t, bid, ask)] or None"""
    qty, cost, peak, out = {"UP": Z, "DOWN": Z}, {"UP": Z, "DOWN": Z}, None, []
    ts = [r[0] for r in rows] if rows else []
    for t, s, q, px in sorted(fills):
        two = min(qty.values()) > 0
        rec = {"t": t, "side": s, "qty": str(q), "price": str(px), "phase": "post_pair" if two else "initial"}
        if two:
            fl = WW.floor(qty, cost)
            peak = max(Z, fl if peak is None else peak, fl)      # protected profit is never negative
            retain = peak / 2 if peak > 0 else fl
            probe = PA.Bid(s, q, px, Z, D(1), D(1))
            worst, ok = PA.assess(qty, cost, [probe], LIM)
            rec.update(floor_before=str(fl), peak=str(peak), retain=str(retain), worst_if_resting=str(min(worst.values())),
                       risk_ok=bool(ok), retention_ok=bool(min(worst.values()) >= retain))
            sub = max((x[0] for x in submits if x[1] == s and D(str(x[2])) == px and x[0] <= t + 0.01), default=None)
            val = None
            if rows and sub is not None:
                r = rows[max(0, bisect.bisect_right(ts, sub) - 1)]
                if r[0] <= sub and r[1] is not None:
                    m = (D(r[1]) + D(r[2])) / 2
                    val = (m if s == "UP" else 1 - m) - HAIR
                    rec.update(submit_t=sub, book_t=r[0], book_age_s=round(sub - r[0], 2), value=str(val))
            if val is None:
                rec["value"] = "UNAVAILABLE"
                rec["selected"] = None
            else:
                b = PA.Bid(s, q, px, Z, min(D(1), max(Z, val)), D(1))
                rec["edge_ok"] = bool(q * (b.value - px) > 0)
                rec["selected"] = bool(PA.select(qty, cost, peak, (), (b,), LIM, ready=True) == (b,)) if PA.valid(b) else False
            rec["settled_contribution"] = None if winner is None else str((q if s == winner else Z) - q * px)
        qty[s] += q
        cost[s] += q * px
        out.append(rec)
    return out, qty, cost


def main(kind, src, dst):
    d, res = json.load(open(src)), []
    for w, r in sorted(d.items()):
        if kind == "c8":
            fills = [(f[0], f[1], D(str(f[2])), D(str(f[3]))) for f in r["fills"]]
            submits = [(p[0], p[1], p[2], p[3]) for p in r["placed"]]
            rows = None
            q = {s: sum(f[2] for f in fills if f[1] == s) for s in ("UP", "DOWN")}
            win = [s for s in q if abs(q[s] - D(r["cost"]) - D(r["final"])) < D("0.00005")]
            winner, wsrc = (win[0] if len(win) == 1 else None), "settled result in the fixture"
            if len(win) == 2:   # balanced inventory: the window total is the same for either winner
                winner, wsrc = "UP", "BALANCED: per-fill split arbitrary, window total exact"
        else:
            ev = r[1][0] if r[1] and isinstance(r[1][0][0], list) else r[1]
            fills = [(e[0], e[2], D(str(e[4])), D(str(e[3]))) for e in ev if e[1] == "fill"]
            submits = [(e[0], e[2], e[3], e[4]) for e in ev if e[1] == "submit"]
            rows = [(float(t), b, a) for t, b, a in r[0]]
            winner, wsrc = ("UP" if D(r[0][-1][1]) > D("0.5") else "DOWN"), "INFERRED from the last recorded bid"
        steps, qty, cost = walk(fills, submits, rows, winner)
        res.append({"window": w, "winner": winner, "winner_src": wsrc, "fills": steps,
                    "final_qty": {k: str(v) for k, v in qty.items()}, "final_cost": {k: str(v) for k, v in cost.items()}})
    json.dump(res, open(dst, "w"), indent=1)
    post = [f for x in res for f in x["fills"] if f["phase"] == "post_pair"]
    S = lambda fs: str(sum((D(f["settled_contribution"]) for f in fs if f["settled_contribution"] is not None), Z))
    print(kind, "windows", len(res), "one-sided", sum(1 for x in res if min(D(v) for v in x["final_qty"].values()) == 0),
          "| post-pair fills", len(post), "settled contribution", S(post))
    print("  retention+risk ok:", sum(1 for f in post if f["retention_ok"] and f["risk_ok"]), S([f for f in post if f["retention_ok"] and f["risk_ok"]]),
          "| refused:", sum(1 for f in post if not (f["retention_ok"] and f["risk_ok"])), S([f for f in post if not (f["retention_ok"] and f["risk_ok"])]))
    v = [f for f in post if f["value"] != "UNAVAILABLE"]
    print("  valuation available:", len(v), "| selected:", sum(1 for f in v if f["selected"]), S([f for f in v if f["selected"]]),
          "| not selected:", sum(1 for f in v if not f["selected"]), S([f for f in v if not f["selected"]]),
          "| no edge:", sum(1 for f in v if not f["edge_ok"]))


if __name__ == "__main__":
    main(*sys.argv[1:4])
