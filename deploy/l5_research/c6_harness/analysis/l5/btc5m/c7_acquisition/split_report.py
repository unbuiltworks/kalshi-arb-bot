"""C7 held-out report from the ablation harness JSON (scripts/l5_btc5m_c6_ablation.py --json OUT.json).

Offline, reads only the harness output. Windows are sorted by name and split by index: EVEN = train (select an arm
here), ODD = test (report only; never tune on it). Per split and fill model, per arm vs the reference arm:
  net, vs ref, one-sided-window net (windows where the REFERENCE never completed its initial pair), paired-window
  net, initial-inventory net (acquisition) and post-initial-pair net (replenishment/accumulation), kept apart.
Then: the arm with the best TRAIN net under BOTH fill models, and its TEST result.

  python analysis/l5/btc5m/c7_acquisition/split_report.py OUT.json [--ref D]
"""
import argparse
import json
from collections import OrderedDict
from decimal import Decimal as D

Q = D("0.0001")


def split_rows(rows):
    ws = sorted({r["window"] for r in rows})
    return {"TRAIN_even": set(ws[0::2]), "TEST_odd": set(ws[1::2]), "ALL": set(ws)}


def summarise(rows, ref):
    out = OrderedDict()
    splits = split_rows(rows)
    arms = list(OrderedDict.fromkeys(r["arm"] for r in rows))
    for sp, wset in splits.items():
        for fm in ("CENTRAL", "PESSIMISTIC"):
            refr = {r["window"]: r for r in rows if r["arm"] == ref and r["fill_model"] == fm and r["window"] in wset}
            one = {w for w, r in refr.items() if not r.get("initial_pair_completed")}
            for a in arms:
                rs = [r for r in rows if r["arm"] == a and r["fill_model"] == fm and r["window"] in wset]
                if not rs:
                    continue

                def s(k, sel=lambda r: True):
                    return sum((D(str(r.get(k) or 0)) for r in rs if sel(r)), D(0))
                net = s("net")
                out[(sp, fm, a)] = {
                    "windows": len(rs), "net": net, "vs_ref": net - sum((D(str(r["net"])) for r in refr.values()), D(0)),
                    "one_sided_net": s("net", lambda r: r["window"] in one), "n_one_sided": len(one),
                    "paired_net": s("net", lambda r: r["window"] not in one),
                    "acquisition_net": s("initial_inventory_net"), "post_pair_net": s("accumulation_incremental"),
                    "paired": sum(1 for r in rs if r.get("initial_pair_completed")),
                    "worst_window": min(D(str(r["net"])) for r in rs)}
    return out, arms


def render(rows, ref):
    res, arms = summarise(rows, ref)
    lines = []
    for sp in ("TRAIN_even", "TEST_odd", "ALL"):
        for fm in ("CENTRAL", "PESSIMISTIC"):
            lines.append("### %s / %s (ref %s)" % (sp, fm, ref))
            lines.append("| arm | windows | net | vs ref | one-sided net (ref one-sided n) | paired-window net | "
                         "acquisition (initial inventory) net | post-pair (replenish/accum) net | paired | worst window |")
            lines.append("|" + "---|" * 10)
            for a in arms:
                x = res.get((sp, fm, a))
                if x:
                    lines.append("| %s | %d | %s | %s | %s (%d) | %s | %s | %s | %d | %s |" % (
                        a, x["windows"], x["net"].quantize(Q), x["vs_ref"].quantize(Q), x["one_sided_net"].quantize(Q),
                        x["n_one_sided"], x["paired_net"].quantize(Q), x["acquisition_net"].quantize(Q),
                        x["post_pair_net"].quantize(Q), x["paired"], x["worst_window"].quantize(Q)))
            lines.append("")
    # replenishment reason-code histogram per arm (all windows, per fill model)
    from collections import Counter
    for fm in ("CENTRAL", "PESSIMISTIC"):
        lines.append("### replenishment decisions by reason code (%s, all windows; one per step)" % fm)
        for a in arms:
            h = Counter()
            for r in rows:
                if r["arm"] == a and r["fill_model"] == fm:
                    h.update(r.get("c7_rep_reasons") or {})
            if h:
                lines.append("- %s: %s" % (a, ", ".join("%s %d" % kv for kv in sorted(h.items(), key=lambda kv: -kv[1]))))
        lines.append("")
    # C7c: max feasible size (existing retention / all-subset pending-fill / venue minimum) on REJECTED post-pair
    # adds, logged separately from the fill-conditioned EV verdict
    for fm in ("CENTRAL", "PESSIMISTIC"):
        lines.append("### rejected post-pair adds: max feasible size under existing limits (%s, all windows)" % fm)
        for a in arms:
            v = sorted(D(x) for r in rows if r["arm"] == a and r["fill_model"] == fm
                       for x in (r.get("c7_rep_maxfeas") or []))
            if v:
                lines.append("- %s: n %d, zero %d, median %s, mean %s, max %s" % (
                    a, len(v), sum(1 for x in v if x == 0), v[len(v) // 2], (sum(v) / len(v)).quantize(Q), v[-1]))
        lines.append("")
    # selection on TRAIN only: an arm qualifies if it beats ref on train under BOTH fill models
    #: arms named *_owner loosen the floor/retention policy: diagnostics only, never selected
    cand = [a for a in arms if a != ref and not a.endswith("_owner") and all(res[("TRAIN_even", fm, a)]["vs_ref"] > 0
                                                for fm in ("CENTRAL", "PESSIMISTIC"))]
    if cand:
        best = max(cand, key=lambda a: min(res[("TRAIN_even", fm, a)]["vs_ref"] for fm in ("CENTRAL", "PESSIMISTIC")))
        t = {fm: res[("TEST_odd", fm, best)]["vs_ref"] for fm in ("CENTRAL", "PESSIMISTIC")}
        lines.append("SELECTED ON TRAIN: %s; TEST vs %s: CENTRAL %s, PESSIMISTIC %s -> %s" % (
            best, ref, t["CENTRAL"].quantize(Q), t["PESSIMISTIC"].quantize(Q),
            "BEATS REF ON HELD-OUT UNDER BOTH" if all(v > 0 for v in t.values()) else "DOES NOT BEAT REF ON HELD-OUT"))
    else:
        lines.append("SELECTED ON TRAIN: none (no arm beats %s on train windows under both fill models)" % ref)
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("json")
    ap.add_argument("--ref", default="D")
    a = ap.parse_args(argv)
    print(render(json.load(open(a.json)), a.ref))


if __name__ == "__main__":
    main()
