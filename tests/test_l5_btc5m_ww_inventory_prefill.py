"""Pins analysis/l5/btc5m/winwin_inventory/PREFILL_SIGNAL.md (DESCRIPTIVE / SIMULATED, analysis only) and checks the
feature mechanics on a synthetic window. Regenerate: L5_WWP_WRITE=1."""
from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent / "analysis" / "l5" / "btc5m" / "winwin_inventory"
sys.path.insert(0, str(HERE))
DOC = HERE / "PREFILL_SIGNAL.md"


def _window(path, outcome, trades):
    book, bid = [], None
    for s in range(300):
        bid = path.get(s, bid)
        book.append(None if bid is None else (bid / 100.0, (bid + 1) / 100.0, 40.0, 60.0, {}, {}))
    return {"slug": "synthetic-window", "book": book, "trades": list(trades), "outcome": outcome}


def test_features_of_a_scripted_fall():
    import prefill_signal as P
    #: UP 49 until 57 s, then 47, 45, 43 at 58, 59, 60 s; sells print at the bid on the way down
    w = _window({0: 49, 58: 47, 59: 45, 60: 43}, "DOWN", [(59.5, 0.45, 2.0), (60.5, 0.42, 6.0), (60.6, 0.43, 2.0)])
    f = P.features(w, P.book(w), "UP", 60.6)
    assert f["dmid_1"] == -2.0 and f["dmid_3"] == -6.0 and f["dmid_5"] == -6.0
    assert f["downticks"] == 3.0 and f["spread"] == 1.0 and f["dist50"] == 6.5 and abs(f["t_rem"] - 239.4) < 1e-9
    assert f["vol_1"] == 8.0 and f["vol_3"] == 10.0 and f["imb_3"] == 1.0
    assert f["big_print"] == 0.75 and f["bid_size"] == 40.0 and f["bid_depl_5"] == 1.0
    #: the mirror: for DOWN the same prints lift its ask
    g = P.features(w, P.book(w), "DOWN", 60.6)
    assert g["dmid_3"] == 6.0 and g["imb_3"] == -1.0 and g["bid_size"] == 60.0


def test_auc():
    import prefill_signal as P
    assert P.auc([0.1, 0.2, 0.8, 0.9], [False, False, True, True]) == 1.0
    assert P.auc([0.9, 0.8, 0.2, 0.1], [False, False, True, True]) == 0.0
    assert P.auc([0.5, 0.5, 0.5, 0.5], [False, True, False, True]) == 0.5


def test_prefill_document_is_pinned():
    import prefill_signal as P
    doc = P.render()
    if os.environ.get("L5_WWP_WRITE") == "1":
        DOC.write_text(doc)
    assert DOC.read_text() == doc
    assert "DESCRIPTIVE" in doc and "BTC spot is not in the recording" in doc and "out of sample" in doc
