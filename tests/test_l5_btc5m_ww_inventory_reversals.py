"""Pins analysis/l5/btc5m/winwin_inventory/REVERSALS.md (fall-and-recover census; DESCRIPTIVE / SIMULATED) and checks
the census mechanics on synthetic windows. Regenerate the document: L5_WWV_WRITE=1."""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "analysis" / "l5" / "btc5m" / "winwin_inventory"
sys.path.insert(0, str(HERE))
DOC = HERE / "REVERSALS.md"


def _window(path, outcome, trades=()):
    """path: {second: UP bid in cents}; the book is bid / bid + 1."""
    book, bid = [], None
    for s in range(300):
        bid = path.get(s, bid)
        book.append(None if bid is None else (bid / 100.0, (bid + 1) / 100.0, 10.0, 10.0, {}, {}))
    return {"slug": "synthetic-window", "book": book, "trades": list(trades), "outcome": outcome}


def test_fall_then_recovery_is_counted_and_valued():
    import reversals as V
    #: UP opens 49, falls to 29 at 60 s (trades print down to 28), recovers to 70 at 120 s (trades up to 71): DOWN
    #: then trades far below 96 - 39, so a 10c fall on UP (bought at 39) completes at 0.96; UP wins.
    tr = [(61.0, 0.28, 1.0), (121.0, 0.71, 1.0)]
    falls, adds = V.census([_window({0: 49, 60: 29, 120: 70}, "UP", tr)])
    f = [x for x in falls if x["ref"] == "OPEN" and x["side"] == "UP" and x["d"] == 10][0]
    assert f["P"] == 39 and f["T"] == 240 and f["win"] and f["maker"]["100"] is not None
    a = [x for x in adds if x["ref"] == "OPEN" and x["side"] == "UP" and x["d"] == 10 and x["model"] == "THROUGH"][0]
    assert a["done"]["96"] and a["ev"]["96"] == 4 and a["hold"] == 61


def test_one_way_fall_is_lost_in_full():
    import reversals as V
    falls, adds = V.census([_window({0: 49, 60: 29, 120: 5}, "DOWN", [(61.0, 0.28, 1.0), (121.0, 0.04, 1.0)])])
    f = [x for x in falls if x["ref"] == "OPEN" and x["side"] == "UP" and x["d"] == 10][0]
    assert f["maker"]["100"] is None and not f["win"]
    a = [x for x in adds if x["ref"] == "OPEN" and x["side"] == "UP" and x["d"] == 10 and x["model"] == "THROUGH"][0]
    assert not a["done"]["96"] and a["ev"]["96"] == -39 == a["hold"]


def test_swing_count():
    import reversals as V
    assert V.swings([50, 55, 61, 58, 49, 62, 40], 10) == 4
    assert V.swings([50, 52, 48, 55], 10) == 0
    assert V.swings([50, 70, 90], 10) == 1


def test_reversals_document_is_pinned():
    import reversals as V
    doc = V.render()
    if os.environ.get("L5_WWV_WRITE") == "1":
        DOC.write_text(doc)
    assert DOC.read_text() == doc
    assert "DESCRIPTIVE" in doc and "POST HOC" in doc and "n<10, not reliable" in doc
