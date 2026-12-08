"""REPLAY (not realized): the Sports Win-Win controller over recorded fills.

Input: analysis/l5/sports/counterfactual_20261202/fills_classified.csv (233
historical sports fills, older controllers, 22 Nov - 2 Dec 2026; settled
P&L per fill from venue settlement, maker fee 0).

Method. Per market, in time order, each historical fill is offered to the
controller as a candidate maker BUY at its own price and quantity, against
the inventory the controller has KEPT so far. The controller can only
KEEP, SHRINK or REFUSE a recorded fill; it can never invent one. Any fill
the controller would want that is not in the record (e.g. a completion at
a better price) goes through `executable()`, which refuses every price
that was never executed on that side of that market at or after that time,
and even then the harness credits NOTHING (reported only).

Caveats (also in the output): outstanding orders at each fill are not in
the CSV (treated as none); fair is present for 7/233 fills only, so most
avg-down refusals are "no fair -> unproven"; refusing a fill would have
changed later queue position, book and order flow, which this cannot
model; settled P&L is linear per fill so avoided P&L = minus the settled
P&L of the refused quantity.

Usage: python analysis/l5/sports/winwin/controller_replay.py [--out PATH]
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import sys
from decimal import Decimal as D
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from src import l5_sports_winwin_controller as WC  # noqa: E402

CSV = ROOT / "analysis/l5/sports/counterfactual_20261202/fills_classified.csv"
ZERO = D(0)


def won_side(r) -> str:
    """Settled outcome of the market from one fill's settled P&L."""
    q, px, s = D(r["qty"]), D(r["px"]), D(r["settled_old"])
    win = abs(s - q * (1 - px)) <= abs(s + q * px)
    return r["side"] if win else WC.other(r["side"])


def executable(evidence, slug, side, px, t) -> bool:
    """True only if a recorded fill on (slug, side) at a price <= px exists
    at or after t. Anything else was never shown executable."""
    return any(e_t >= t and e_px <= D(str(px))
               for e_t, e_px in evidence.get((slug, side), ()))


def load(path=CSV):
    rows = list(csv.DictReader(open(path)))
    rows.sort(key=lambda r: r["t"])
    return rows


def hist_cause(pos, cost, r) -> str:
    return WC.classify(pos, cost, r["side"], D(r["px"]))


def settle(pos, cost, win):
    m = min(pos["YES"], pos["NO"])
    avg = {s: (cost[s] / pos[s] if pos[s] else ZERO) for s in WC.SIDES}
    matched = m - m * (avg["YES"] + avg["NO"])
    total = pos[win] - cost["YES"] - cost["NO"]
    return total, matched, total - matched


def run(rows, cfg=None, fair_from_csv=True):
    cfg = dict(cfg or WC.config({}))
    evidence = collections.defaultdict(list)
    for r in rows:
        evidence[(r["slug"], r["side"])].append((r["t"], D(r["px"])))
    by = collections.defaultdict(list)
    for r in rows:
        by[r["slug"]].append(r)
    per_fill, mk = [], {}
    proposals = {"wanted": 0, "refused_never_executable": 0,
                 "had_evidence_not_credited": 0}
    for slug, rs in by.items():
        win = won_side(rs[0])
        hp = {s: ZERO for s in WC.SIDES}; hc = dict(hp)     # historical
        kp = dict(hp); kc = dict(hp)                         # controller
        for r in rs:
            side, px, q = r["side"], D(r["px"]), D(r["qty"])
            cause = hist_cause(hp, hc, r)
            fair = None
            if fair_from_csv and r.get("fair_d"):
                # fair_d = fair - px for the fill's side (counterfactual.py)
                f = px + D(r["fair_d"])
                fy = f if side == "YES" else 1 - f
                fair = (fy, fy)
            ev = WC.evaluate(kp, kc, {"side": side, "px": px, "qty": q},
                             fair=fair, cfg=cfg)
            kq = D(ev["qty"])
            s_old = D(r["settled_old"])
            per_fill.append({"camp": r["camp"], "t": r["t"], "slug": slug,
                             "side": side, "px": str(px), "qty": str(q),
                             "hist_cause": cause, "ctrl_role": ev["role"],
                             "decision": ev["decision"], "kept": str(kq),
                             "reason": ev["reason"],
                             "settled_old": str(s_old),
                             "avoided_settled": str(-s_old * (q - kq) / q)})
            hp[side] += q; hc[side] += q * px
            kp[side] += kq; kc[side] += kq * px
            # would the controller now want a completion the record lacks?
            v = WC.vector(kp, kc)
            if kp["YES"] + kp["NO"] > 0 and v["YES"] != v["NO"]:
                short = "YES" if v["YES"] < v["NO"] else "NO"
                held_o = kp[WC.other(short)]
                if held_o:
                    cap = 1 - kc[WC.other(short)] / held_o   # pair < 1
                    tgt = (cap - cfg["tick"]).quantize(D("0.01"))
                    if tgt > 0:
                        proposals["wanted"] += 1
                        if executable(evidence, slug, short, tgt, r["t"]):
                            proposals["had_evidence_not_credited"] += 1
                        else:
                            proposals["refused_never_executable"] += 1
        mk[slug] = {"camp": rs[0]["camp"], "hist": settle(hp, hc, win),
                    "ctrl": settle(kp, kc, win)}
    return per_fill, mk, proposals


def summarize(per_fill, mk, proposals):
    def tot(i, which, keys=None):
        return float(sum((v[which][i] for k, v in mk.items()
                          if keys is None or k in keys), ZERO))
    cause = collections.defaultdict(lambda: [0, ZERO, ZERO, 0])
    for f in per_fill:
        c = cause[f["hist_cause"]]
        c[0] += 1; c[1] += D(f["settled_old"]); c[2] += D(f["avoided_settled"])
        c[3] += f["decision"] != "KEEP"
    reasons = collections.Counter(
        f["reason"] for f in per_fill if f["decision"] != "KEEP")
    ts = sorted(f["t"] for f in per_fill)
    cut = ts[len(ts) // 2]
    first = {f["slug"] for f in per_fill if f["t"] < cut}
    late = set(mk) - first
    return {
        "label": "REPLAY (not realized); recorded fills only; no invented fills",
        "fills": len(per_fill), "markets": len(mk),
        "historical": {"net": tot(0, "hist"), "matched": tot(1, "hist"),
                       "residual": tot(2, "hist")},
        "controller_replay": {"net": tot(0, "ctrl"), "matched": tot(1, "ctrl"),
                              "residual": tot(2, "ctrl")},
        "split_by_market_first_fill_time": {
            "first_half": {"markets": len(first), "hist": tot(0, "hist", first),
                           "ctrl": tot(0, "ctrl", first)},
            "second_half": {"markets": len(late), "hist": tot(0, "hist", late),
                            "ctrl": tot(0, "ctrl", late)}},
        "by_historical_cause": {k: {"fills": v[0], "hist_settled": float(v[1]),
                                    "avoided_settled_replay": float(v[2]),
                                    "not_kept": v[3]}
                                for k, v in sorted(cause.items())},
        "refusal_reasons": dict(reasons.most_common()),
        "completion_proposals": proposals,
        "decisions": dict(collections.Counter(f["decision"] for f in per_fill)),
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).with_name(
        "controller_replay_result.json")))
    a = ap.parse_args(argv)
    out = {}
    for loss in ("1", "2", "5"):
        cfg = WC.config({"PMUS_SPORTS_WINWIN_MAX_LOSS_USD": loss})
        pf, mk, pr = run(load(), cfg)
        out["max_loss_usd=" + loss] = summarize(pf, mk, pr)
    Path(a.out).write_text(json.dumps(out, indent=1, sort_keys=True))
    print(json.dumps(out["max_loss_usd=2"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
