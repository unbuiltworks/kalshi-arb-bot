"""Offline: adverse-selection screen for prop and set/period-winner reward
markets, from the 11 Dec public book snapshot in ../discover_kinds/
inventory.json. No network. All reward figures MODELLED (see that file's
note); markout is NOT measured here (no public trade tape offline)."""
import json, statistics as st, os
here = os.path.dirname(os.path.abspath(__file__))
d = json.load(open(os.path.join(here, "..", "discover_kinds", "inventory.json")))
SOLE = 1.0          # a touch with < 1 contract resting: we would be ~sole maker
out = {}
for k in ("prop", "other_derivative", "moneyline"):
    rows = [r for r in d["books_sample"].get(k, []) if not r.get("empty")
            and r.get("period") == "live"]
    sole = [r for r in rows if min(r["best_bid_qty"], r["best_ask_qty"]) < SOLE]
    crowd = [r for r in rows if min(r["best_bid_qty"], r["best_ask_qty"]) >= SOLE]
    med = lambda v: round(st.median(v), 4) if v else None
    rate = lambda rs: [r["MODELLED_usd_per_contract_hour"] for r in rs]
    # breakeven adverse markout per filled contract (c) at a fill rate of
    # f fills per resting contract-hour: m* = rate / f
    be = {f: {"sole_med_c": (round(100 * med(rate(sole)) / f, 2) if sole else None),
              "crowd_med_c": (round(100 * med(rate(crowd)) / f, 2) if crowd else None)}
          for f in (0.25, 1.0, 4.0)}
    out[k] = {"n_live": len(rows), "n_sole_side": len(sole),
              "rate_med_sole": med(rate(sole)), "rate_med_crowded": med(rate(crowd)),
              "rate_share_from_sole": (round(sum(rate(sole)) / max(1e-9, sum(rate(rows))), 3)),
              "breakeven_markout_cents_per_fill": be}
print(json.dumps(out, indent=1))
json.dump(out, open(os.path.join(here, "adverse.json"), "w"), indent=1)
