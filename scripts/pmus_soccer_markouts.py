"""Soccer fill markouts by rule, league, leg and state (29 Nov).

Question: does ANY soccer quoting rule give modelled fills whose markout
against the international mid at +30 s and +120 s is not worse than the
in-play CFB moneylines already traded (-1.67 +- 0.32c at +30 s under the
production rule on the same harness)? Markouts need no settlement, so
markets still open are included (they get a dummy settlement and their
P&L is NOT reported). Recording-gap guard on (harness default).

Rules (maker only; three-way integration gate required for all):
  prod_mid2c        production: 1 tick behind, international MID - 2c
  mid2c_inside      mid - 2c, at or inside the touch
  book0_behind      bid <= international best BID for the side (x = 0),
                    1 tick behind
  book1_behind      ... - 1c, 1 tick behind
  book0_inside      bid <= international best bid, at or inside the touch
  book1_inside      ... - 1c, at or inside the touch
  book2_inside      ... - 2c, at or inside the touch
  baseline          production quoting + per-market guard (no edge rule)
"wide" variants use the gate WITHOUT the 5c per-leg cap (the book-edge
price handles a wide leg by its own quote; freshness, the sum check and
the 30 s hold still apply).

THEORETICAL: recorded books, modelled fills. Nothing realized.
usage: python3 scripts/pmus_soccer_markouts.py TAPE.jsonl [...]
       --holdout-from EPOCH [--out PREFIX]
"""
import json
import sys
from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pmus_soccer_replay as RP  # noqa: E402
import pmus_soccer_validate as V  # noqa: E402
from src import pmus_soccer_integration as SI  # noqa: E402

BENCH = (-1.67, 0.32)
NOEDGE = {"require_fair": True, "edge_min": "0", "ev_fill_loss": "0",
          "hedge_give": "0.01"}


def stats(xs):
    n = len(xs)
    if not n:
        return None
    m = sum(xs) / n
    se = (sum((x - m) ** 2 for x in xs) / (n - 1) / n) ** 0.5 if n > 1 \
        else None
    return {"n": n, "mean_c": round(100 * m, 2),
            "se_c": None if se is None else round(100 * se, 2)}


def main(argv):
    paths = [a for a in argv if a.endswith((".jsonl", ".gz"))]
    opt = {argv[i]: argv[i + 1] for i in range(len(argv) - 1)
           if argv[i] in ("--holdout-from", "--out")}
    hold_from = float(opt["--holdout-from"])
    out_p = opt.get("--out", "analysis/l5/sports/soccer/"
                    "SOCCER_MARKOUTS_20261129")
    frames = RP.load(paths)
    al = RP._alignment(frames)
    meta = {s: {"tick": "0.01", "outcome_yes": 0, "flip": al[s]["flip"]}
            for s in frames}
    ko = RP.starts(paths)
    iser = V.intl_series(frames)
    cap, hold = str(SI.MAX_LEG_SPREAD), SI.BREAK_HOLD_S
    g_tf, _ = RP.three_way_gate(frames, max_spread=cap, hold_s=hold)
    g_wide, _ = RP.three_way_gate(frames, hold_s=hold)
    g_base, _ = RP.three_way_gate(frames, max_spread=cap, hold_s=hold,
                                  stable_s=0.0, max_range="1")
    rules = [
        ("prod_mid2c", g_tf, V.TF),
        ("mid2c_inside", g_tf, dict(V.TF, fair_peg="inside")),
        ("book0_behind", g_tf, dict(NOEDGE, intl_book_edge="0")),
        ("book1_behind", g_tf, dict(NOEDGE, intl_book_edge="0.01")),
        ("book0_inside", g_tf, dict(NOEDGE, intl_book_edge="0",
                                    book_peg="inside")),
        ("book1_inside", g_tf, dict(NOEDGE, intl_book_edge="0.01",
                                    book_peg="inside")),
        ("book2_inside", g_tf, dict(NOEDGE, intl_book_edge="0.02",
                                    book_peg="inside")),
        ("book1_inside_wide", g_wide, dict(NOEDGE, intl_book_edge="0.01",
                                           book_peg="inside")),
        ("book2_inside_wide", g_wide, dict(NOEDGE, intl_book_edge="0.02",
                                           book_peg="inside")),
        ("baseline", g_base, {}),
    ]
    lines = [V.LABEL + ". Markouts vs international mid, cents per "
             "contract-fill. Benchmark: CFB in-play moneylines %.2f +- "
             "%.2fc at +30 s. Hold-out = kick-off at or after %s. Tapes: %s"
             % (BENCH[0], BENCH[1], opt["--holdout-from"],
                ", ".join(Path(p).name for p in paths))]
    res = {}
    for name, src, pol in rules:
        for fill in ("touch", "through", "queue"):
            r = V.one_run(src, meta, pol, {"guard_require": True,
                                           "fill": fill}, ko, iser)
            fl = [f for f in r["fill_list"] if f["role"] != "complete"]
            for f in fl:
                f["set"] = "holdout" if (ko.get(f["slug"]) or 0) >= \
                    hold_from else "insample"
                sp = None if f["us_spread"] is None else D(f["us_spread"])
                f["spread_state"] = None if sp is None else (
                    "us>=3c" if sp >= D("0.03") else
                    "us2c" if sp >= D("0.02") else "us1c")
            key = "%s | %s" % (name, fill)
            res[key] = {"fills": fl, "decisions": r["decisions"]}
            for st in ("holdout", "insample"):
                sub = [f for f in fl if f["set"] == st]
                a30 = stats([float(D(f["markout_30s"])) for f in sub
                             if f["markout_30s"] is not None])
                a120 = stats([float(D(f["markout_120s"])) for f in sub
                              if f["markout_120s"] is not None])
                res[key][st] = {"opening_fills": len(sub),
                                "matches": len({f["match"] for f in sub}),
                                "m30": a30, "m120": a120}
                lines.append("%-18s %-7s %-8s fills %3d matches %2d  "
                             "+30s %s  +120s %s" % (
                                 name, fill, st, len(sub),
                                 res[key][st]["matches"], a30, a120))
            cells = defaultdict(list)
            for f in fl:
                if f["set"] != "holdout" or f["markout_30s"] is None:
                    continue
                for dim in ("league", "leg", "phase", "spread_state",
                            "vs_touch"):
                    cells[(dim, f[dim])].append(f)
                cells[("cell", "%s/%s/%s" % (f["league"], f["leg"],
                                             f["phase"]))].append(f)
            brk = {}
            for (dim, val), fs in sorted(cells.items(), key=str):
                brk["%s=%s" % (dim, val)] = {
                    "m30": stats([float(D(f["markout_30s"])) for f in fs]),
                    "m120": stats([float(D(f["markout_120s"])) for f in fs
                                   if f["markout_120s"] is not None])}
            res[key]["holdout_breakdown"] = brk
            for k, v in brk.items():
                if not k.startswith("cell=") and v["m30"]["n"] >= 3:
                    lines.append("      %-26s +30s %s  +120s %s" % (
                        k, v["m30"], v["m120"]))
    Path(out_p).parent.mkdir(parents=True, exist_ok=True)
    Path(out_p + ".txt").write_text("\n".join(lines) + "\n")
    json.dump({"label": V.LABEL, "benchmark_cfb_30s_c": BENCH,
               "holdout_from": hold_from, "rules": res},
              open(out_p + ".json", "w"), indent=1, default=str)
    print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1:])
