"""MODELED offline comparison of completion pricing modes on the meas12
filled accumulation adds (data: ../meas12_20261209/add_audit_data.json).

For each window with a filled add the matched inventory before the add, the
add lot and the completion fill the live lane actually got are known. Modes:
  CURRENT    blended held-avg cap (8b953f75 default): the actual completion.
  UNMATCHED  cap = 0.96 - avg(unmatched held lots, FIFO)  [opt-in flag]
  RIGID      whole-inventory pair cost <= 0.96             [opt-in flag]
  HOLD       never complete the add.
A mode whose cap price is >= the actual completion fill price is modeled
as getting the same fill; otherwise the completion is modeled as NOT filled
(the add stays unmatched). This is MODELED: a lower resting bid might still
have filled later in the window; nothing here is settled or realized.
Worst case = min over the two settlement outcomes of payout - total cost.
"""
import json
import sys
from decimal import Decimal as D, ROUND_FLOOR
from pathlib import Path

CAP, TICK = D("0.96"), D("0.01")
HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "meas12_20261209" / "add_audit_data.json"
COMPLETION_PX = {"2335z": D("0.33"), "2345z": D("0.28"),
                 "0005z": D("0.13"), "0015z": D("0.47")}   # ADD_AUDIT sec. 2


def fl(x):
    return (x / TICK).to_integral_value(ROUND_FLOOR) * TICK


def outcome(inv):
    pay = {s: inv[s][0] for s in inv}
    cost = inv["UP"][1] + inv["DOWN"][1]
    return {s: pay[s] - cost for s in pay}


def main():
    d = json.loads(DATA.read_text())
    rows = []
    for a in d["add_decisions"]:
        if a["sent"] != "PLACED" or a["win"] not in COMPLETION_PX:
            continue
        if a["win"] == "2335z" and a["price"] != "0.6000":
            continue                                   # 0.88 add never filled
        side, oth = a["side"], ("DOWN" if a["side"] == "UP" else "UP")
        inv0 = {s: (D(q), D(c)) for s, (q, c) in a["inv_before"].items()}
        px, q = D(a["sent_px"]), D(a["qty"])
        held = (inv0[side][0] + q, inv0[side][1] + px * q)
        lag = inv0[oth]
        after_add = {side: held, oth: lag}
        caps = {
            "CURRENT": fl(CAP - held[1] / held[0]),
            "UNMATCHED": fl(CAP - px),
            "RIGID": fl((CAP * held[0] - held[1] - lag[1]) / q),
        }
        cpx = COMPLETION_PX[a["win"]]
        res = {}
        for m, cp in list(caps.items()) + [("HOLD", None)]:
            if cp is not None and cpx <= cp:
                inv = {side: held, oth: (lag[0] + q, lag[1] + cpx * q)}
                fill = True
            else:
                inv, fill = after_add, False
            o = outcome(inv)
            res[m] = {"cap_px": None if cp is None else str(cp),
                      "completes": fill,
                      "pair_cost": str(((inv["UP"][1] + inv["DOWN"][1])
                                        / max(inv["UP"][0], inv["DOWN"][0])
                                        ).quantize(D("0.0001"))),
                      "worst_case": str(min(o.values())),
                      "if_UP": str(o["UP"]), "if_DOWN": str(o["DOWN"])}
        base = outcome(inv0)
        rows.append({"win": a["win"], "add": "%s %s@%s" % (side, q, px),
                     "completion_actual": str(cpx),
                     "matched_only_worst_case": str(min(base.values())),
                     "modes": res})
    out = {"label": "MODELED (offline arithmetic on meas12 fills; not settled,"
                    " not realized)", "rows": rows}
    tot = {m: str(sum(D(r["modes"][m]["worst_case"]) for r in rows))
           for m in ("CURRENT", "UNMATCHED", "RIGID", "HOLD")}
    out["sum_worst_case"] = tot
    json.dump(out, sys.stdout, indent=1)


if __name__ == "__main__":
    main()
