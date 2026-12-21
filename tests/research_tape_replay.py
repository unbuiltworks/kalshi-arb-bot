"""OFFLINE, MODELED. Replays the unchanged controller (757ab0d33 sources) on recorded public top-of-book rows,
one 5-minute window at a time, recovery alone vs combined accumulation + recovery, and scores each window at
its recorded settlement. Every window is kept, one-sided ones included.

Run: L5_TAPE_ROWS=<rows json> L5_TAPE_OUT=<out json> [L5_TAPE_SLICE=i/n] python -m pytest tests/research_tape_replay.py -q -p no:cacheprovider
Fill model: the harness's through-only rule on recorded top-of-book (an order fills only when the book moves
through its price). No queue model, public data only: NOT fill evidence, NOT realized profit.
Taker fee ceil_cent(0.11 q p (1-p)); maker 0; no rebate or reward. No source file is changed.
"""
import json
import os
from decimal import Decimal as D

import pytest

from tests import research_combined_add_classes as R
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

SRC = os.environ.get("L5_TAPE_ROWS")
TAPE = json.load(open(SRC)) if SRC else {}
i, n = (int(x) for x in os.environ.get("L5_TAPE_SLICE", "0/1").split("/"))
SLUGS = [s for k, s in enumerate(sorted(TAPE)) if k % n == i]
OPENINGS = [o for o in os.environ.get("L5_TAPE_OPENINGS", "default,atbid").split(",") if o]
OUT = []


@pytest.mark.parametrize("opening", OPENINGS)
@pytest.mark.parametrize("slug", SLUGS)
def test_window(tmp_path, monkeypatch, slug, opening, capsys):
    w = TAPE[slug]
    rows = [(float(t), b, a) for t, b, a in w["rows"]]
    if os.environ.get("L5_TAPE_BACKDATE", "0") == "1":  # superseded: moved the first quote to t=0
        rows = [(0.0, rows[0][1], rows[0][2])] + [r for r in rows if r[0] > 0]
    rec0 = rows[0][0]  # actual first in-window receipt
    if rec0 > 0 and os.environ.get("L5_TAPE_BACKDATE", "0") != "1":
        # the simulator would otherwise serve the first row for every earlier instant: give it an explicit
        # NO-BOOK row from t=0 until the first recorded receipt
        rows = [(0.0, None, None)] + rows
    rec = {"slug": slug, "opening": opening, "winner": w["winner"], "first_receipt_s": rec0}
    for arm in ("recovery", "all"):
        try:
            sim, seen = R.run(tmp_path, monkeypatch, rows, R.OPENINGS[opening], arm)
            r = R.summarise(sim, seen)
            pay = D(r["pay_up"] if w["winner"] == "UP" else r["pay_down"])
            rec[arm] = {"inv": r["inv"], "fees": r["fees"], "taker": r["taker"], "pay_up": r["pay_up"], "pay_down": r["pay_down"],
                        "settled": str(pay), "outlay": r["outlay"], "n_adds_steps": len(r["adds_admitted"]),
                        "reasons": sorted({a["plan_why"] or "NONE" for a in r["adds_admitted"]})}
        except Exception as e:  # keep the window, record the failure
            rec[arm] = {"error": "%s: %s" % (type(e).__name__, str(e)[:200])}
    OUT.append(rec)
    capsys.readouterr()


def test_zz_write():
    dst = os.environ.get("L5_TAPE_OUT")
    if dst:
        json.dump(OUT, open(dst, "w"))
