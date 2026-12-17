"""Maker sacrifice / stranded saving of early opening recovery, per opening timeline (offline).

Input rows (CSV header below, or the built-in table of 2026-12-17 seed openings, coordinator-supplied):
  window,first_side,first_px,first_t,second_px,second_t,settled_usd,light_ask_0,moved_ticks_0
second_t empty = the second (light) maker leg never filled (stranded). light_ask_0 = the light side's
executable ask at the first fill, if recorded; else BOUNDED as 1 - first_px (the heavy maker fills when the
heavy bid reaches our price; the light ask is the complement of the heavy bid). moved_ticks_0 = the
trigger's moved_ticks at the first evaluation, if recorded (else unknown).

Per window, with q contracts and venue-rounded taker fee (TO.worst_fee, the production function):
  taker_pair   = first_px + light_ask + fee/q           (all-in, what an early cross pays)
  in_limits    = taker_pair <= 1.15 and (taker_pair - 1) <= 0.08/ct (and q*(taker_pair-1) <= 0.40)
  paired:   sacrifice = q * (taker_pair - (first_px + second_px))   (maker profit given up if it fires)
  stranded: saving    = q * (1 - taker_pair) - settled_usd           (vs the settled loss, if in limits)
  fires_time = always (pure time rule); fires_move(N) = moved_ticks_0 >= N, None when unknown.
Usage: python3 -I sacrifice.py [table.csv] [N]
"""
import csv
import os
import sys
from decimal import Decimal as D

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from src import l5_btc5m_taker_open as TO  # noqa: E402

Q, COEF, CEIL, PER_CT, ALLOW = D("5"), D("0.11"), D("1.15"), D("0.08"), D("0.40")
FIELDS = ["window", "first_side", "first_px", "first_t", "second_px", "second_t", "settled_usd",
          "light_ask_0", "moved_ticks_0"]
#: 2026-12-17 seed openings (venue times, s from window start); settled_usd only where supplied
TABLE_20261217 = [
    ["1000z", "DOWN", ".50", "14.3", ".40", "19.5", "", "", ""],
    ["1010z", "DOWN", ".44", "17.5", ".45", "", "", "", ""],
    ["1015z", "UP", ".57", "60.4", ".34", "67.7", "", "", ""],
    ["1025z", "DOWN", ".37", "46.9", ".54", "", "-1.85", "", ""],
    ["1510z", "DOWN", ".32", "38.5", ".59", "45.5", "", "", ""],
    ["1515z", "UP", ".43", "104.3", ".50", "", "-2.15", ".56", "0"],
    ["1900z", "DOWN", ".59", "10.4", ".30", "16.5", "0.2752", "", ""],
    ["1905z", "UP", ".72", "48.5", ".19", "71.7", "0.1874", "", ""],
    ["1910z", "DOWN", ".49", "46.8", ".42", "65.6", "0.4695", "", ""],
    ["1915z", "UP", ".85", "54.7", ".06", "73.8", "0.3168", "", ""],
    ["1920z", "UP", ".44", "44.8", ".47", "", "-2.20", ".60", "8"],
]


def rows_from(path=None):
    if path is None:
        return [dict(zip(FIELDS, r)) for r in TABLE_20261217]
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def evaluate(row, move_ticks=6, q=Q):
    hp = D(row["first_px"])
    known = bool((row.get("light_ask_0") or "").strip())
    ask = D(row["light_ask_0"]) if known else 1 - hp
    fee = TO.worst_fee(ask, ask, q, COEF, True)
    tp = hp + ask + fee / q
    loss_ct = tp - 1
    ok = tp <= CEIL and loss_ct <= PER_CT and q * loss_ct <= ALLOW
    mv = (row.get("moved_ticks_0") or "").strip()
    out = {"window": row["window"], "light_ask": str(ask), "ask_source": "RECORDED" if known else "BOUND_1_MINUS_HEAVY",
           "fee": str(fee), "taker_pair": str(tp.quantize(D("0.0001"))), "in_limits": ok,
           "fires_time": True, "fires_move": None if not mv else int(mv) >= move_ticks}
    if (row.get("second_t") or "").strip():
        mp = hp + D(row["second_px"])
        out.update(kind="PAIRED", maker_pair=str(mp),
                   sacrifice_usd=str((q * (tp - mp)).quantize(D("0.0001"))) if ok else "0 (no cross: out of limits)")
    else:
        s = (row.get("settled_usd") or "").strip()
        out.update(kind="STRANDED", locked_usd=str((q * (1 - tp)).quantize(D("0.0001"))),
                   saving_usd=(str((q * (1 - tp) - D(s)).quantize(D("0.0001"))) if ok and s else
                               "0 (no cross)" if not ok else "unknown (not settled in table)"))
    return out


def main(argv):
    rows = rows_from(argv[1] if len(argv) > 1 and argv[1] else None)
    n = int(argv[2]) if len(argv) > 2 else 6
    w = csv.writer(sys.stdout)
    keys = ["window", "kind", "light_ask", "ask_source", "fee", "taker_pair", "in_limits", "maker_pair",
            "sacrifice_usd", "locked_usd", "saving_usd", "fires_time", "fires_move"]
    w.writerow(keys)
    for r in rows:
        e = evaluate(r, n)
        w.writerow([e.get(k, "") for k in keys])


if __name__ == "__main__":
    main(sys.argv)
