"""Offline counterfactual of L5_BTC5M_ACQ_QUALITY on logged lane windows.

NO ORDERS, NO NETWORK.  MODELLED: for every logged OPEN/EXTEND placement the
review (src/l5_btc5m_acq_quality.review) is re-run on the state at that
STEP (filled inventory from logged fills so far; the UP-leg book in
depth_at_decision; same-side resting orders counted from logged placements
not yet filled or cancelled).  If the review drops or cuts the order, its
logged fill is reduced accordingly.  CONSERVATIVE fill assumption for the
candidate: every contract removed from an add also removes the same
quantity of later other-side COMPLETE fills in that window, cheapest first
(i.e. the candidate loses the most profitable completions).  Path effects
(what the controller would have done next instead) are NOT modelled.
Settlement: own-oracle outcome from L5_BTC5M_SETTLE_RECON (UNVERIFIED).
"""
from __future__ import annotations

import sys
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
from l5_btc5m_capacity_report import (Fill, iter_records, load_lines,  # noqa: E402
                                      inventory, settled_split, _role_for)
from src import l5_btc5m_acq_quality as ACQ  # noqa: E402

Z = D(0)


def windows(records):
    steps, outcome = defaultdict(list), {}
    for lab, r in records:
        m = r.get("market")
        if lab == "L5_BTC5M_STEP" and m:
            steps[m].append(r)
        elif lab == "L5_BTC5M_SETTLE_RECON" and m:
            outcome[m] = r.get("outcome_venue") or r.get("outcome_own")
    return steps, outcome


def evaluate_window(ss, cfg, min_lock=D("0.04"), fee=Z, cut_completions=True):
    held = {"UP": [Z, Z], "DOWN": [Z, Z]}
    orders = {}            # oid -> dict
    fills = []             # (oid, side, qty, px, role)
    decisions = []
    for i, s in enumerate(ss):
        d = s.get("depth_at_decision") or {}
        bid, ask = d.get("bid"), d.get("ask")
        live = [o for o in orders.values() if not o["done"]]
        for p in s.get("placed") or []:
            side, px, qty = p[0], D(str(p[1])), D(str(p[2]))
            oid = p[3] if len(p) > 3 else ("anon", i, side, str(px))
            role = _role_for(s, side, px)
            opp = next((o for o in (s.get("opp_sizing") or {}).get("orders") or []
                        if o.get("side") == side and D(str(o.get("price"))) == px), {})
            q0 = D(str(opp["fixed_qty"])) if opp.get("fixed_qty") else qty
            keep = qty
            if role in ("OPEN", "EXTEND") and bid is not None and ask is not None:
                same = [o for o in live if o["side"] == side]
                kind = "EXTEND" if (held["UP"][0] or held["DOWN"][0]) else "OPEN"
                new, tr = ACQ.review(
                    kind=kind, side=side, px=px, q0=min(q0, qty), qty=qty,
                    held={k: tuple(v) for k, v in held.items()},
                    same_side_resting=(sum((o["rem"] for o in same), Z),
                                       sum((o["rem"] * o["px"] for o in same), Z)),
                    bid=D(bid), ask=D(ask), min_lock=min_lock, fee=fee, cfg=cfg)
                keep = Z if new is None else new
                if keep != qty:
                    decisions.append((s.get("t_in_window_s"), side, px, qty, keep, tr["why"]))
            orders[oid] = dict(side=side, px=px, rem=qty, keep=keep, role=role, done=False)
        for f in s.get("fills") or []:
            side, q, px = f[0], D(str(f[1])), D(str(f[2]))
            oid = f[3] if len(f) > 3 else None
            o = orders.get(oid) or next((x for x in orders.values() if x["side"] == side
                                         and x["px"] == px and not x["done"]), None)
            role = o["role"] if o else "UNKNOWN"
            fills.append([side, q, px, role, o])
            held[side][0] += q
            held[side][1] += q * px
            if o:
                o["rem"] -= q
                o["done"] = o["rem"] <= 0
        for oid in s.get("cancelled") or []:
            if oid in orders:
                orders[oid]["done"] = True
    base = [Fill(f[0], f[1], f[2], f[3], None, None) for f in fills]
    # apply cuts
    used = defaultdict(lambda: Z)
    removed = {"UP": Z, "DOWN": Z}
    cf = []
    for side, q, px, role, o in fills:
        if o is not None and role in ("OPEN", "EXTEND"):
            allow = o["keep"] - used[id(o)]
            q2 = max(Z, min(q, allow))
            used[id(o)] += q2
            removed[side] += q - q2
            q = q2
        cf.append([side, q, px, role])
    for side in (("UP", "DOWN") if cut_completions else ()):
        other = "DOWN" if side == "UP" else "UP"
        r = removed[side]
        for row in sorted((x for x in cf if x[0] == other and x[3] == "COMPLETE"),
                          key=lambda x: x[2]):
            if r <= 0:
                break
            cut = min(r, row[1])
            row[1] -= cut
            r -= cut
    cand = [Fill(s, q, p, ro, None, None) for s, q, p, ro in cf if q > 0]
    return base, cand, decisions


def run(paths, cfg=None, cut_completions=True):
    cfg = cfg or dict(ACQ.DEFAULTS)
    recs = []
    for p in paths:
        recs += list(iter_records(load_lines(Path(p).read_text())))
    steps, outcome = windows(recs)
    rows = []
    for m, ss in sorted(steps.items()):
        if m not in outcome or outcome[m] not in ("UP", "DOWN"):
            continue
        base, cand, dec = evaluate_window(ss, cfg, cut_completions=cut_completions)
        if not base:
            continue
        b = settled_split(inventory(base), Z, outcome[m])
        c = settled_split(inventory(cand), Z, outcome[m]) if cand else {"matched": Z, "residual": Z, "net": Z}
        rows.append(dict(market=m, base=b, cand=c, matched_base=inventory(base)["matched"],
                         matched_cand=inventory(cand)["matched"] if cand else Z, decisions=dec))
    return rows


def summarize(rows, title):
    s = lambda k, f: sum((r[k][f] for r in rows), Z)  # noqa: E731
    out = [f"### {title}: {len(rows)} settled windows with fills",
           "| arm | matched | residual | net | matched contracts |", "|---|---|---|---|---|",
           f"| integrated baseline (as logged) | {s('base','matched'):+.4f} | {s('base','residual'):+.4f} | {s('base','net'):+.4f} | {sum(r['matched_base'] for r in rows)} |",
           f"| + ACQ_QUALITY (MODELLED, conservative) | {s('cand','matched'):+.4f} | {s('cand','residual'):+.4f} | {s('cand','net'):+.4f} | {sum(r['matched_cand'] for r in rows)} |",
           "", "| window | base net | cand net | delta | changed orders (t, side, px, qty→kept, why) |", "|---|---|---|---|---|"]
    for r in rows:
        if r["decisions"] or r["base"]["net"] != r["cand"]["net"]:
            dec = "; ".join(f"{t:.0f}s {sd} {px} {q}→{k} {w}" for t, sd, px, q, k, w in r["decisions"])
            out.append(f"| {r['market'][-16:]} | {r['base']['net']:+.4f} | {r['cand']['net']:+.4f} | "
                       f"{r['cand']['net'] - r['base']['net']:+.4f} | {dec} |")
    return "\n".join(out)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", action="append", nargs="+", metavar=("TITLE", "LOG"),
                    help="TITLE LOG [LOG...]; repeatable")
    ap.add_argument("--admission", default="1")
    ap.add_argument("--no-completion-cut", action="store_true")
    ap.add_argument("--totals-only", action="store_true")
    a = ap.parse_args()
    cfg = dict(ACQ.DEFAULTS, admission=D(a.admission))
    for title, *logs in a.set:
        txt = summarize(run(logs, cfg, not a.no_completion_cut), title)
        print("\n".join(txt.splitlines()[:5]) if a.totals_only else txt)
        print()
