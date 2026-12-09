"""OFFLINE: join `unpaired_caps_shadow` log lines to later settlements.

Usage:
  python3 analysis/l5/sports_economics/unpaired_shadow_join.py LOGFILE SETTLE_CSV [FILLS_CSV]
LOGFILE: raw service log (lines containing 'PMUS_TWO_SIDED {json}').
SETTLE_CSV: columns slug, settle_px_yes (e.g. campaigns/*/markets.csv).
FILLS_CSV (optional): columns slug, side, px, qty; if given, only shadow
  lines whose (slug, side, px) later filled count as "filled"; without it
  every line is treated as IF fully filled (upper bound, labelled).
Output JSON per verdict: lines, suppressed qty, and the settlement payoff of
the suppressed part = sum (qty - would_allow) * (payout - px). Negative =
the policy would have avoided a loss. Label: OFFLINE SHADOW JOIN, NOT
realized; no path effects; rewards ignored.
"""
import csv, json, sys
from collections import defaultdict
from decimal import Decimal as D


def shadow_lines(path):
    for ln in open(path, errors="replace"):
        i = ln.find("PMUS_TWO_SIDED ")
        if i < 0 or '"unpaired_caps_shadow"' not in ln:
            continue
        try:
            rec = json.loads(ln[i + len("PMUS_TWO_SIDED "):])
        except ValueError:
            continue
        if rec.get("kind") == "unpaired_caps_shadow":
            yield rec


def join(lines, settle, fills=None):
    filled = None
    if fills is not None:
        filled = {(f["slug"], f["side"], D(f["px"])) for f in fills}
    out = defaultdict(lambda: dict(lines=0, unsettled=0, not_filled=0,
                                   suppressed_qty=D(0), suppressed_payoff=D(0)))
    for r in lines:
        a = out[r["verdict"]]
        a["lines"] += 1
        if r["slug"] not in settle:
            a["unsettled"] += 1
            continue
        px = D(r["px"])
        if filled is not None and (r["slug"], r["side"], px) not in filled:
            a["not_filled"] += 1
            continue
        sy = settle[r["slug"]]
        pay = sy if r["side"] == "YES" else 1 - sy
        sup = D(r["qty"]) - D(r["would_allow_qty"])
        a["suppressed_qty"] += sup
        a["suppressed_payoff"] += sup * (pay - px)
    return {k: {kk: (str(vv) if isinstance(vv, D) else vv) for kk, vv in v.items()}
            for k, v in out.items()}


def main(argv):
    settle = {r["slug"]: D(r["settle_px_yes"]) for r in csv.DictReader(open(argv[2]))
              if r.get("settle_px_yes")}
    fills = list(csv.DictReader(open(argv[3]))) if len(argv) > 3 else None
    print(json.dumps({"label": "OFFLINE SHADOW JOIN: NOT realized; "
                      + ("joined to fills" if fills is not None
                         else "UPPER BOUND: every line treated as filled"),
                      "by_verdict": join(shadow_lines(argv[1]), settle, fills)},
                     indent=1))


if __name__ == "__main__":
    main(sys.argv)
