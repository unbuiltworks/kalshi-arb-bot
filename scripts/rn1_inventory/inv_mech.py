#!/usr/bin/env python3
"""Mechanism tables (DESCRIPTIVE): for touch maker fills with no intl input (NOINTL_D0, BACK), where
was the intl fair BEFORE the fill? Could a guard with a given latency have pulled the bid?

    python3 scripts/rn1_inventory/inv_mech.py design OUT.json
    python3 scripts/rn1_inventory/inv_mech.py fwd TAPE.jsonl SETTLE.json T_CUT OUT.json

For each fill: lead_L = side intl fair at (fill time - L) minus our price, for L in 2/5/10/30 s
(fair received <= that time, age <= 10 s). "Warned at L" = lead_L <= -1 tick (intl already below our
bid by a tick L seconds before the fill). Reports shares and markouts of warned vs not-warned fills.
SIMULATED; markouts are not P&L.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import inv_sim as V  # noqa: E402

S = V.S
LAGS = (2, 5, 10, 30)


def main():
    mode = sys.argv[1]
    if mode == "design":
        out_fn = sys.argv[2]
        data = V.load_design(os.environ.get("IL_CACHE", "/tmp"))
        settle = json.load(open(os.path.join(V.REPO, "reports/evidence/rn1_g1_taker_20261205/settlements.json")))
    else:
        tape, sfn, t_cut, out_fn = sys.argv[2], sys.argv[3], float(sys.argv[4]), sys.argv[5]
        data = V.load_fwd(tape, t_cut)
        settle = json.load(open(sfn)).get("markets") or {}
    MK, _d, _b = S.prepare(data, settle, latmax=15.0)
    rows = []
    for m in MK:
        fills, _st = V.run(m, V.P_NOINTL(0), "BACK")
        for f in fills:
            f["lead"] = {}
            for L in LAGS:
                g = V.side_fair(m, f["t"] - L, f["side"])
                f["lead"][L] = None if g is None else g - f["P"]
            f["tick"] = m["tick"]
            rows.append(f)
    out = {"label": "DESCRIPTIVE, SIMULATED (NOINTL_D0 BACK fills)", "fills": len(rows), "by_lag": {}}
    for L in LAGS:
        known = [r for r in rows if r["lead"][L] is not None]
        warned = [r for r in known if r["lead"][L] <= -r["tick"] + 1e-9]
        clear = [r for r in known if r["lead"][L] > -r["tick"] + 1e-9]

        def s(rs):
            g = {}
            for r in rs:
                g.setdefault(r["slug"], []).append(r)
            o = {"fills": round(sum(r["q"] for r in rs), 1)}
            for k, fn in (("mo30_c", lambda r: None if r["mo"][30] is None else 100 * r["mo"][30]),
                          ("mo300_c", lambda r: None if r["mo"][300] is None else 100 * r["mo"][300]),
                          ("settled_c", lambda r: 100 * r["settled"])):
                v = V.boot_ci(g, lambda x, fn=fn: V.wmean(x, fn))
                o[k] = [None if z is None else round(z, 3) for z in v]
            o["pt_share"] = round(sum(r["q"] for r in rs if r["cls"] == "PT") / max(1e-9, sum(r["q"] for r in rs)), 3)
            return o
        out["by_lag"][L] = {"known_share": round(len(known) / max(1, len(rows)), 3),
                            "warned_share": round(sum(r["q"] for r in warned) / max(1e-9, sum(r["q"] for r in known)), 3),
                            "warned": s(warned), "not_warned": s(clear)}
        print(L, json.dumps(out["by_lag"][L]), flush=True)
    json.dump(out, open(out_fn, "w"), indent=1)


if __name__ == "__main__":
    main()
