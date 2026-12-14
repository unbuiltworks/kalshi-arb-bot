"""C7 scenario traces (MODELED; offline, synthetic books, no network). Never a live path.

Each scenario: arm D's 0.50/side seed with one side filled at the opening, D's complement resting at its seed
price (5 ticks under its touch; it fills when the path trades through it), and C7 prepair scoring every step
via src.l5_btc5m_c7.candidates with the existing caps emulated over every fill subset (per side $1.20,
unmatched $0.40, window loss $0.50). A placed pre-pair add fills when the next step trades through it.
Two scorer models: FILL_CONDITIONED (defaults: pre_pcomp 0.45, pre_resid 0.37) and UNCOND (pre_pcomp 1,
pre_resid 0; the unconditional table). Output: scenario_traces.json + scenario_traces.md.

  python analysis/l5/btc5m/c7_playbook/scenario_traces.py
"""
import json
import os
import sys
from decimal import Decimal as D

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "../../../..")))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "../c7_acquisition")))
from src import l5_btc5m_c7 as C7  # noqa: E402
from prepair_tape_study import caps_ok  # noqa: E402

Z, T = D("0"), D("0.01")
BASE = {"prepair": "EV", "pre_adverse": "0.035", "rep_qty": "0.15", "rep_margin": "0.04"}
MODELS = {"FILL_CONDITIONED": BASE, "UNCOND": dict(BASE, pre_pcomp="1", pre_resid="0")}


def mids(p0, kind, n=12):
    out, m = [], p0
    steps = {"one_way_down": [-3] * n, "one_way_up": [3] * n, "oscillating": [4, -4] * (n // 2),
             "reversal": [-4] * (n // 2) + [6] * (n - n // 2), "stagnant": [0] * n,
             "falling_then_flat": [-4] * 4 + [0] * (n - 4)}[kind]
    for s in steps:
        m = max(D("0.03"), min(D("0.97"), m + s * T))
        out.append(m)
    return out


SCENARIOS = [  # name, opening UP mid, path, first-filled side, hard-case tags
    ("one_way_down_UP_first_p50", D("0.50"), "one_way_down", "UP", "one-way move; complement never fills"),
    ("one_way_up_DOWN_first_p50", D("0.50"), "one_way_up", "DOWN", "one-way move (mirror)"),
    ("falling_flat_UP_first_p70", D("0.70"), "falling_then_flat", "UP", "consecutive same-side buys?"),
    ("oscillating_UP_first_p50", D("0.50"), "oscillating", "UP", "complement may fill"),
    ("reversal_UP_first_p60", D("0.60"), "reversal", "UP", "rapid reversal"),
    ("stagnant_DOWN_first_p80", D("0.80"), "stagnant", "DOWN", "stagnant, favourite DOWN cheap side"),
    ("one_way_down_UP_first_p90", D("0.90"), "one_way_down", "UP", "95/05-type favourite collapsing"),
    ("one_way_up_DOWN_first_p10", D("0.10"), "one_way_up", "DOWN", "mirror of p90"),
]


def run(name, p0, path, h, model):
    p = C7.config({C7.ENV: json.dumps(MODELS[model])})
    lt = "DOWN" if h == "UP" else "UP"
    bk0 = {"bid": p0 - T, "ask": p0 + T}
    hb, _ = C7.quote(h, bk0)
    lb, _ = C7.quote(lt, bk0)
    seed_h, seed_l = hb - 5 * T, lb - 5 * T
    qty, cost = {"UP": Z, "DOWN": Z}, {"UP": Z, "DOWN": Z}
    qty[h], cost[h] = D("0.5"), D("0.5") * seed_h
    pre, rows = None, []
    for i, m in enumerate(mids(p0, path)):
        t = D(20 + 20 * i)
        bk = {"bid": m - T, "ask": m + T}
        ev_ = []
        gap = qty[h] - qty[lt]
        _, la = C7.quote(lt, bk)
        if gap > 0 and la <= seed_l:
            qty[lt] += gap
            cost[lt] += gap * seed_l
            ev_.append("D complement FILLED %s %s @ %s" % (lt, gap, seed_l))
        if pre is not None:
            _, sa = C7.quote(pre[0], bk)
            if sa <= pre[2]:
                qty[pre[0]] += pre[1]
                cost[pre[0]] += pre[1] * pre[2]
                ev_.append("pre-pair add FILLED %s %s @ %s" % pre)
                pre = None
        decision, reason = "-", "-"
        paired = qty[lt] >= qty[h]
        if paired:
            if pre is not None:
                ev_.append("pre-pair order CANCELLED (pair established)")
            pre = None
            reason = "pair established: pre-pair stage over"
        elif t < p["rep_cutoff_s"]:
            gap = qty[h] - qty[lt]
            pend = [(lt, gap, seed_l)]
            own = [pre] if pre else []

            def fits(orders, _p=pend, _own=own):
                unc = [o for o in _own if o[0] in {x["side"] for x in orders}]
                ok = caps_ok(qty, cost, _p + unc + [(o["side"], o["qty"], o["price"]) for o in orders])
                return ok, ([] if ok else ["CAPS"]), ok
            cands, tr = C7.candidates(qty=qty, cost=cost, pending=pend, fills=[(h,)], book=bk, t_in_window_s=t,
                                      fee=Z, c7=p, own=own, fits=fits, pre_exclude={lt})
            why = (tr.get("pre_why") or ["-"])[-1]
            best = tr.get("pre", {}).get("best")
            if cands:
                o = cands[0]
                new = (o["side"], o["qty"], o["price"])
                decision = ("KEEP %s %s @ %s" if o.get("kept") else "PLACE %s %s @ %s") % new
                if pre and not o.get("kept") and pre != new:
                    decision = "ADJUST -> " + decision
                pre = new
            else:
                if pre:
                    ev_.append("pre-pair order CANCELLED")
                pre = None
                decision = "HOLD"
            reason = why + ("" if not best else " (best %s %s@%s EV %s)" % (best["side"], best["qty"],
                                                                         best["price"], best["ev"][:8]))
        else:
            reason = "cutoff"
        tc = cost["UP"] + cost["DOWN"]
        rows.append({"step": i, "t": str(t), "up_bid": str(bk["bid"]), "up_ask": str(bk["ask"]),
                     "events": "; ".join(ev_) or "-", "decision": decision, "reason": reason,
                     "qty_up": str(qty["UP"]), "qty_down": str(qty["DOWN"]),
                     "avg_up": str((cost["UP"] / qty["UP"]).quantize(D("0.0001"))) if qty["UP"] else "-",
                     "avg_down": str((cost["DOWN"] / qty["DOWN"]).quantize(D("0.0001"))) if qty["DOWN"] else "-",
                     "pnl_if_up": str(qty["UP"] - tc), "pnl_if_down": str(qty["DOWN"] - tc)})
    n_add = sum(1 for r in rows if "add FILLED" in r["events"])
    return {"scenario": name, "model": model, "opening_up_mid": str(p0), "path": path, "first_filled": h,
            "seed": {h: {"qty": "0.5", "px": str(seed_h)}, lt: {"qty": "0.5 (resting)", "px": str(seed_l)}},
            "pre_pair_adds_filled": n_add, "rows": rows}


def main():
    out = [run(n, p0, path, h, mdl) for n, p0, path, h, _ in SCENARIOS for mdl in MODELS]
    json.dump(out, open(os.path.join(HERE, "scenario_traces.json"), "w"), indent=1)
    md = ["# C7 scenario traces (MODELED, synthetic books; not realized)\n",
          "Generated by scenario_traces.py. FILL_CONDITIONED = shipped defaults; UNCOND = unconditional "
          "completion table (rejected on tape).\n", "| scenario | model | pre-pair adds filled | final qty UP/DOWN "
          "| P&L if UP | P&L if DOWN |", "|---|---|---|---|---|---|"]
    for s in out:
        r = s["rows"][-1]
        md.append("| %s | %s | %d | %s / %s | %s | %s |" % (s["scenario"], s["model"], s["pre_pair_adds_filled"],
                                                          r["qty_up"], r["qty_down"], r["pnl_if_up"],
                                                          r["pnl_if_down"]))
    for s in out:
        md.append("\n## %s / %s\nopening UP mid %s, path %s, first filled %s, seed %s\n" % (
            s["scenario"], s["model"], s["opening_up_mid"], s["path"], s["first_filled"], json.dumps(s["seed"])))
        md.append("| step | t | UP bid/ask | events | decision | reason | qty U/D | avg U/D | P&L if UP | "
                  "P&L if DOWN |")
        md.append("|---|---|---|---|---|---|---|---|---|---|")
        for r in s["rows"]:
            md.append("| %d | %s | %s/%s | %s | %s | %s | %s/%s | %s/%s | %s | %s |" % (
                r["step"], r["t"], r["up_bid"], r["up_ask"], r["events"], r["decision"], r["reason"], r["qty_up"],
                r["qty_down"], r["avg_up"], r["avg_down"], r["pnl_if_up"], r["pnl_if_down"]))
    open(os.path.join(HERE, "scenario_traces.md"), "w").write("\n".join(md) + "\n")
    for s in out:
        print(s["scenario"], s["model"], s["pre_pair_adds_filled"], s["rows"][-1]["pnl_if_up"],
              s["rows"][-1]["pnl_if_down"])


if __name__ == "__main__":
    main()
