#!/usr/bin/env python3
"""RN1 maker follow-ups, tests F-sports and M of
reports/evidence/rn1_maker_followups_20261205/PREREGISTRATION.md (HYPOTHETICAL; markouts are not P&L).

Runs scripts/l5_sports_eval/queue_position_tape.py UNCHANGED (runpy) on the 5 Dec recorder tape
18:00-20:48Z with the union of the two public-bbo settlement files, then:
  F-sports  placements priced 0.80..0.98 (own side), sports families, FRONT/BACK: P(fill), mo60, settled
  M         gate = refuse a placement when the bought side's mid rose > 0.5c over the prior 300 s;
            per-fill and per-placement value, fill-rate cost, halves, out-of-sample cut (t0 >= 19:44Z),
            200 within-market random gates removing the same count, family x price-bin cells.

usage: rn1_followups_eval.py <scratch_dir> <out.txt> <out.json> [REFRESH_BBO_JSON]
REFRESH_BBO_JSON (optional, sensitivity run only): a later keyless /bbo fetch of markets still OPEN in the
union; its EXPIRED settlementPx values are added. The pre-registered primary run omits it.
"""
import datetime as dt
import json
import os
import random
import runpy
import sys
from collections import defaultdict

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
EV = os.path.join(REPO, "reports/evidence")
OOS = dt.datetime(2026, 12, 5, 19, 44, tzinfo=dt.timezone.utc).timestamp()
SPORTS = ("tennis", "table tennis", "TT props")


def run_tape(scratch, refresh=None):
    os.makedirs(scratch, exist_ok=True)
    a = json.load(open(os.path.join(EV, "queue_position_20261205/tape_markets_public_bbo.json")))
    b = json.load(open(os.path.join(EV, "sports_reward_at_size_20261205/tape_markets_public_bbo_extra.json")))
    m = dict(a["markets"])
    for k, v in b["markets"].items():
        if k not in m or (m[k].get("settlementPx") is None and v.get("settlementPx") is not None):
            m[k] = v
    if refresh:
        for k, v in json.load(open(refresh))["markets"].items():
            px = v.get("settlementPx")
            px = px.get("value") if isinstance(px, dict) else px
            if k in m and m[k].get("state") != "MARKET_STATE_EXPIRED" and v.get("state") == "MARKET_STATE_EXPIRED" \
                    and px is not None:
                m[k] = {"state": v["state"], "settlementPx": px, "refreshed": True}
    bbo = os.path.join(scratch, "bbo_union.json")
    json.dump({"markets": m}, open(bbo, "w"))
    sys.argv = ["queue_position_tape.py",
                os.path.join(EV, "sports_reward_at_size_20261205/tape_ws_status_touch_1800_2048Z.jsonl.gz"), bbo,
                os.path.join(EV, "sports_winwin_20261205/phase3/catalogue_index.json"),
                os.path.join(scratch, "qp.md"), os.path.join(scratch, "qp.json"),
                os.path.join(EV, "sports_reward_at_size_20261205/tape_trade_rows_1800_2048Z.json.gz")]
    return runpy.run_path(os.path.join(REPO, "scripts/l5_sports_eval/queue_position_tape.py"), run_name="__main__")


def main():
    scratch, out, out_json = sys.argv[1:4]
    g = run_tape(scratch, sys.argv[4] if len(sys.argv) > 4 else None)
    rows, ST, mid_at, SET = g["rows"], g["ST"], g["mid_at"], g["SET"]
    stx = {s: {x[0]: x for x in L} for s, L in ST.items()}
    for r in rows:
        q = stx[r["slug"]][r["t0"]]
        r["ppx"] = q[1] if r["side"] == "YES" else 1 - q[2]
        a, b = mid_at(r["slug"], r["t0"]), mid_at(r["slug"], r["t0"] - 300)
        r["mom"] = None if (a is None or b is None) else ((a - b) if r["side"] == "YES" else (b - a))
        r["gated"] = r["mom"] is not None and r["mom"] > 0.005
        r["has_settle"] = r["slug"] in SET
    rows = [r for r in rows if r["fam"] in SPORTS]
    med = sorted(r["t0"] for r in rows)[len(rows) // 2]
    for r in rows:
        r["half"] = "H1" if r["t0"] < med else "H2"
    rng = random.Random(3)
    lines = ["RN1 maker follow-ups on the PMUS sports recorder tape 2026-12-05 18:00-20:48Z (HYPOTHETICAL 1-share",
             "touch orders; markouts are not P&L; settled = public settlementPx - price). 90% CI: market bootstrap.",
             f"placements (sports) {len(rows)}; half split at {dt.datetime.fromtimestamp(med, dt.timezone.utc):%H:%M:%SZ}; "
             f"out-of-sample cut 19:44Z; settled markets {len(SET)}"
             + ("; SENSITIVITY: settlements refreshed by a later keyless fetch" if len(sys.argv) > 4 else ""), ""]
    J = {"half_cut": med}

    def boot(R, key):
        R = [x for x in R if x.get(key) is not None]
        if len(R) < 2:
            return None
        by = defaultdict(list)
        for x in R:
            by[x["slug"]].append(x[key])
        ks = list(by)
        est = 100 * sum(x[key] for x in R) / len(R)
        bs = []
        for _ in range(1000):
            s = [by[ks[rng.randrange(len(ks))]] for _ in ks]
            bs.append(100 * sum(sum(v) for v in s) / sum(len(v) for v in s))
        bs.sort()
        return [est, bs[50], bs[949], len(R), len(ks)]

    def mean(R, key):
        R = [x for x in R if x.get(key) is not None]
        return 100 * sum(x[key] for x in R) / len(R) if R else None

    def fmt(b):
        return "n/a" if b is None else f"{b[0]:+6.2f} [{b[1]:+6.2f},{b[2]:+6.2f}] n={b[3]} mk={b[4]}"

    # ---------------- F-sports
    lines.append("== F-sports: favourite maker, own price 0.80-0.98")
    J["F"] = {}
    for qc in ("FRONT", "BACK"):
        P = [r for r in rows if r["qc"] == qc and 0.80 <= r["ppx"] <= 0.98]
        F = [r for r in P if r["filled"]]
        lo = [r for r in rows if r["qc"] == qc and r["ppx"] < 0.80 and r["filled"] and r["slug"] in {x["slug"] for x in P}]
        res = {"placements": len(P), "markets": len({r["slug"] for r in P}), "fills": len(F),
               "fill_markets": len({r["slug"] for r in F}), "pfill": len(F) / len(P) if P else None,
               "mo60": boot(F, "edge"), "settled": boot(F, "settled"),
               "settled_n_with_settle": sum(1 for r in F if r.get("settled") is not None),
               "H1": {"mo60": mean([r for r in F if r["half"] == "H1"], "edge"),
                      "settled": mean([r for r in F if r["half"] == "H1"], "settled")},
               "H2": {"mo60": mean([r for r in F if r["half"] == "H2"], "edge"),
                      "settled": mean([r for r in F if r["half"] == "H2"], "settled")},
               "emptied_share": (sum(1 for r in F if r["fc"] == "EMPTIED") / len(F)) if F else None,
               "same_markets_below_0.80": {"mo60": boot(lo, "edge"), "settled": boot(lo, "settled")},
               "by_family": {}}
        for fam in SPORTS:
            FF = [r for r in F if r["fam"] == fam]
            res["by_family"][fam] = {"fills": len(FF), "mo60": boot(FF, "edge"), "settled": boot(FF, "settled")}
        n_ok = sum(1 for r in F if r.get("settled") is not None)
        mk_ok = len({r["slug"] for r in F if r.get("settled") is not None})
        if n_ok < 30 or mk_ok < 10:
            verdict = "BLOCKED (insufficient sample)"
        else:
            s, h1, h2 = res["settled"], res["H1"], res["H2"]
            ok = (s[1] > 0 and (h1["settled"] or -1) > 0 and (h2["settled"] or -1) > 0
                  and (h1["mo60"] or -1) > 0 and (h2["mo60"] or -1) > 0)
            verdict = "PASS" if ok else "FAIL"
        res["verdict"] = verdict
        J["F"][qc] = res
        lines.append(f"  {qc}: placements {len(P)} in {res['markets']} mkts; fills {len(F)} in {res['fill_markets']} mkts; "
                     f"P(fill) {res['pfill']:.3f}; EMPTIED {res['emptied_share']:.2f}" if P and F else f"  {qc}: no sample")
        lines.append(f"     mo60 {fmt(res['mo60'])}")
        res["settled_losses"] = sum(1 for r in F if r.get("settled") is not None and r["settled"] < 0)
        res["markets_lost"] = len({r["slug"] for r in F if r.get("settled") is not None and r["settled"] < 0})
        res["fill_markets_unsettled"] = len({r["slug"] for r in F if r.get("settled") is None})
        lines.append(f"     settled {fmt(res['settled'])}  (fills with settlement {n_ok} in {mk_ok} mkts; losing fills "
                     f"{res['settled_losses']} in {res['markets_lost']} mkts; fill markets unsettled "
                     f"{res['fill_markets_unsettled']})")
        lines.append(f"     halves mo60 {h_(res, 'mo60')}; settled {h_(res, 'settled')}")
        lines.append(f"     same markets, fills < 0.80: mo60 {fmt(res['same_markets_below_0.80']['mo60'])}; "
                     f"settled {fmt(res['same_markets_below_0.80']['settled'])}")
        for fam, v in res["by_family"].items():
            lines.append(f"     {fam:13s} fills {v['fills']:4d} mo60 {fmt(v['mo60'])} | settled {fmt(v['settled'])}")
        lines.append(f"     VERDICT {qc}: {verdict}")
    lines.append("")

    # ---------------- M: momentum gate
    lines.append("== M: momentum gate (refuse a placement when the bought side rose > 0.5c in the prior 300 s)")
    J["M"] = {}
    rngc = random.Random(17)
    for qc in ("FRONT", "BACK"):
        J["M"][qc] = {}
        for scope, sel in (("ALL", lambda r: True), ("OOS>=19:44Z", lambda r: r["t0"] >= OOS)):
            P = [r for r in rows if r["qc"] == qc and sel(r)]
            K = [r for r in P if not r["gated"]]

            def stats(PP):
                F = [r for r in PP if r["filled"]]
                st = [r for r in F if r.get("settled") is not None]
                v_pl = (sum(r["settled"] for r in st) / len([r for r in PP if r["has_settle"]])
                        if any(r["has_settle"] for r in PP) else None)
                return {"placements": len(PP), "fills": len(F), "pfill": len(F) / len(PP) if PP else None,
                        "mo60": mean(F, "edge"), "settled": mean(F, "settled"),
                        "value_per_placement_c": 100 * v_pl if v_pl is not None else None,
                        "H": {h: {"mo60": mean([r for r in F if r["half"] == h], "edge"),
                                  "settled": mean([r for r in F if r["half"] == h], "settled")} for h in ("H1", "H2")}}
            base, gate = stats(P), stats(K)
            # random gates: within market remove the same number of placements
            rem = defaultdict(int)
            bym = defaultdict(list)
            for r in P:
                bym[r["slug"]].append(r)
                if r["gated"]:
                    rem[r["slug"]] += 1
            ctrl = []
            for _ in range(200):
                KK = []
                for s, L in bym.items():
                    drop = set(rngc.sample(range(len(L)), rem[s])) if rem[s] else set()
                    KK += [x for i, x in enumerate(L) if i not in drop]
                c = stats(KK)
                ctrl.append(c)
            cm = sorted(c["mo60"] for c in ctrl if c["mo60"] is not None)
            cs = sorted(c["settled"] for c in ctrl if c["settled"] is not None)
            pct_mo = sum(1 for x in cm if gate["mo60"] > x) / len(cm)
            pct_st = sum(1 for x in cs if gate["settled"] > x) / len(cs)
            d = {"base": base, "gate": gate, "ctrl_mo60_p90": cm[int(0.9 * len(cm))], "ctrl_mo60_mean": sum(cm) / len(cm),
                 "ctrl_settled_mean": sum(cs) / len(cs), "beats_ctrl_mo60": pct_mo, "beats_ctrl_settled": pct_st,
                 "placements_removed": 1 - len(K) / len(P), "fills_removed": 1 - gate["fills"] / max(1, base["fills"])}
            if scope == "ALL":
                ok = all((gate["H"][h]["mo60"] or -99) > (base["H"][h]["mo60"] or 99) for h in ("H1", "H2")) and \
                    pct_mo >= 0.9 and \
                    all((gate["H"][h]["settled"] or -99) > (base["H"][h]["settled"] or 99) for h in ("H1", "H2"))
                d["verdict"] = "PASS" if ok else "FAIL"
            J["M"][qc][scope] = d
            lines.append(f"  {qc} {scope}: placements {base['placements']} -> {gate['placements']} "
                         f"(removed {d['placements_removed']:.2f}); fills {base['fills']} -> {gate['fills']} "
                         f"(removed {d['fills_removed']:.2f}); P(fill) {base['pfill']:.3f} -> {gate['pfill']:.3f}")
            lines.append(f"     mo60/fill {base['mo60']:+.2f} -> {gate['mo60']:+.2f} (random gates mean {d['ctrl_mo60_mean']:+.2f}, "
                         f"p90 {d['ctrl_mo60_p90']:+.2f}; beats {pct_mo:.2f})")
            lines.append(f"     settled/fill {fm(base['settled'])} -> {fm(gate['settled'])} (random {d['ctrl_settled_mean']:+.2f}; "
                         f"beats {pct_st:.2f}); value/placement {fm(base['value_per_placement_c'])} -> "
                         f"{fm(gate['value_per_placement_c'])} c")
            for h in ("H1", "H2"):
                lines.append(f"     {h}: mo60 {fm(base['H'][h]['mo60'])} -> {fm(gate['H'][h]['mo60'])}; settled "
                             f"{fm(base['H'][h]['settled'])} -> {fm(gate['H'][h]['settled'])}")
            if "verdict" in d:
                lines.append(f"     VERDICT {qc}: {d['verdict']}")
        J["M"][qc]["by_family"] = {}
        for fam in SPORTS:
            P = [r for r in rows if r["qc"] == qc and r["fam"] == fam]
            K = [r for r in P if not r["gated"]]
            fb, fg = [r for r in P if r["filled"]], [r for r in K if r["filled"]]
            d = {"placements": [len(P), len(K)], "fills": [len(fb), len(fg)],
                 "mo60": [mean(fb, "edge"), mean(fg, "edge")], "settled": [mean(fb, "settled"), mean(fg, "settled")],
                 "H": {h: {"mo60": [mean([r for r in fb if r["half"] == h], "edge"),
                                    mean([r for r in fg if r["half"] == h], "edge")],
                           "settled": [mean([r for r in fb if r["half"] == h], "settled"),
                                       mean([r for r in fg if r["half"] == h], "settled")]} for h in ("H1", "H2")}}
            J["M"][qc]["by_family"][fam] = d
            lines.append(f"  {qc} {fam:13s} placements {len(P)}->{len(K)} fills {len(fb)}->{len(fg)} mo60 "
                         f"{fm(d['mo60'][0])}->{fm(d['mo60'][1])} settled {fm(d['settled'][0])}->{fm(d['settled'][1])} | "
                         + " ".join(f"{h} mo60 {fm(d['H'][h]['mo60'][0])}->{fm(d['H'][h]['mo60'][1])} settled "
                                    f"{fm(d['H'][h]['settled'][0])}->{fm(d['H'][h]['settled'][1])}" for h in ("H1", "H2")))
        # family x price-bin cells (ALL scope), gated
        lines.append(f"  {qc} gated cells (family x own-price bin): fills, mo60, settled, halves")
        cells = []

        def pb(p):
            return "<0.40" if p < 0.40 else "0.40-0.60" if p < 0.60 else "0.60-0.80" if p < 0.80 else ">=0.80"
        for fam in SPORTS:
            for bn in ("<0.40", "0.40-0.60", "0.60-0.80", ">=0.80"):
                F = [r for r in rows if r["qc"] == qc and not r["gated"] and r["filled"] and r["fam"] == fam
                     and pb(r["ppx"]) == bn]
                if not F:
                    continue
                mk = len({r["slug"] for r in F})
                e, s = boot(F, "edge"), boot(F, "settled")
                hh = {h: (mean([r for r in F if r["half"] == h], "edge"), mean([r for r in F if r["half"] == h], "settled"))
                      for h in ("H1", "H2")}
                pos = (len(F) >= 20 and mk >= 5 and all(v[0] is not None and v[1] is not None and v[0] > 0 and v[1] > 0
                                                          for v in hh.values()))
                cells.append({"family": fam, "bin": bn, "fills": len(F), "markets": mk, "mo60": e, "settled": s,
                              "halves": hh, "turns_positive": pos})
                lines.append(f"     {fam:13s} {bn:10s} fills {len(F):4d} mk {mk:3d} mo60 {fmt(e)[:23]} settled "
                             f"{fmt(s)[:23]} H1 {fm(hh['H1'][0])}/{fm(hh['H1'][1])} H2 {fm(hh['H2'][0])}/{fm(hh['H2'][1])}"
                             f"{'  TURNS POSITIVE' if pos else ''}")
        J["M"][qc]["cells"] = cells
    open(out, "w").write("\n".join(lines) + "\n")
    json.dump(J, open(out_json, "w"), indent=1, default=float)
    print("\n".join(lines))


def fm(x):
    return "  n/a" if x is None else f"{x:+.2f}"


def h_(res, key):
    return f"H1 {fm(res['H1'][key])} / H2 {fm(res['H2'][key])}"


if __name__ == "__main__":
    main()
