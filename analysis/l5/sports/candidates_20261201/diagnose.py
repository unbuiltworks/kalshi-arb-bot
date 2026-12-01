"""Why the flag changed the outcome in the touch-only replay: per market,
the orders and fills of each arm and the brain's own numbers at the first
decision where it sent something the engine had not added.

Re-runs the SAME 14-market replay (replay.py) with the logs kept; no new
inputs, no parameter search. Historical replay only."""
import io
import json
import sys
from contextlib import redirect_stdout
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import replay as RP  # noqa: E402


def logs(buf, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in buf.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def arm(slug, cand):
    b = io.StringIO()
    with redirect_stdout(b):
        r = RP.run(slug, RP.MARKETS[slug], cand, (0,))
    s = b.getvalue()
    return r, s


def main():
    out = []
    for slug in sorted(RP.MARKETS):
        (ro, so), (rn, sn) = arm(slug, False), arm(slug, True)
        if ro == rn:
            continue
        px = RP.SETTLE[slug]
        row = {"slug": slug, "settle_yes": str(px), "off": ro, "on": rn}
        for name, s in (("off", so), ("on", sn)):
            row[name + "_orders"] = [(o["side"], o["px"], o["qty"])
                                     for o in logs(s, "ORDER")]
            row[name + "_fills"] = [(f["side"], f["px"], f["qty"])
                                    for f in logs(s, "FILL")]
        first = None
        n_beyond = 0
        for d in logs(sn, "L5_BRAIN_DECISION"):
            c = (d.get("act") or {}).get("candidates")
            if c and c["beyond_engine"]:
                n_beyond += 1
                if first is None:
                    a = d["act"]
                    first = {
                        "engine_additions": c["engine_additions"],
                        "sent": c["beyond_engine"],
                        "per_level": [
                            {k: p[k] for k in ("side", "px", "edge_usd",
                                               "as_usd", "fill_prob",
                                               "sent_qty")}
                            for p in a["per_level"]],
                        "fill_basis": a.get("fill_basis"),
                        "as_basis": sorted({x.get("basis") for x in a[
                            "learned_estimates_used"]["adverse_selection"]}),
                        "reward_in_choice": a.get("reward_in_choice"),
                        "inventory_action": (a.get("inventory_action")
                                             or {}).get("action"),
                        "pos": d["state"]["inventory"]["pos"]}
        row["decisions_beyond_engine"] = n_beyond
        row["first_beyond"] = first
        out.append(row)
        print("\n== %s  settle YES=%s" % (slug, px))
        for name in ("off", "on"):
            r = row[name]
            print(" %-3s orders %s\n     fills %s -> pos YES %s NO %s | "
                  "pair %.2f resid %.2f net %.2f" % (
                      name, row[name + "_orders"], row[name + "_fills"],
                      r["yes"], r["no"], float(r["pair_edge"]),
                      float(r["residual"]), float(r["net"])))
        if first:
            print("  first decision beyond the engine: engine=%s sent=%s "
                  "pos=%s" % (first["engine_additions"], first["sent"],
                              first["pos"]))
            for p in first["per_level"]:
                print("    %s" % p)
            print("    fill_basis=%s as_basis=%s reward_in_choice=%s "
                  "inventory_action=%s" % (
                      first["fill_basis"], first["as_basis"],
                      first["reward_in_choice"], first["inventory_action"]))
    json.dump(out, open(Path(__file__).resolve().parent /
                        "diagnose_results.json", "w"), indent=1, default=str)
    d_pair = sum(D(r["on"]["pair_edge"]) - D(r["off"]["pair_edge"])
                 for r in out)
    d_res = sum(D(r["on"]["residual"]) - D(r["off"]["residual"]) for r in out)
    print("\nmarkets that differ: %d | pair edge on-off %+.2f | residual "
          "on-off %+.2f | net %+.2f" % (len(out), d_pair, d_res,
                                        d_pair + d_res))


if __name__ == "__main__":
    main()
