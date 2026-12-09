"""Taker shadow reads the evidence tape's in-memory depth (no request)."""
from decimal import Decimal as D

from src import pmus_evidence_capture as EVC
from src import pmus_taker_shadow as TS


class _Tape:
    def __init__(self, depth, now):
        self.depth = depth
        self.clock = lambda: now


class _Eng:
    def taker_shadow_levels(self, slug):
        return EVC.shadow_levels(slug)


def _bind(t):
    old = EVC._tape
    EVC.bind_tape(t)
    return old


def test_levels_from_tape_feed_book_for_both_sides():
    tape = _Tape({"m": {"rt": 100.0, "vts": "x",
                        "bids": [{"px": {"value": "0.55"}, "qty": "10"},
                                 {"px": {"value": "0.54"}, "qty": "4"}],
                        "asks": [["0.57", "3"], ["0.58", "9"]]}}, 101.5)
    old = _bind(tape)
    try:
        lv = EVC.shadow_levels("m")
        assert lv["age_s"] == 1.5 and lv["source"] == "ws_depth_tape"
        bbo = {"bid": "0.55", "ask": "0.57"}
        yes = TS.book_for(_Eng(), "m", "YES", bbo, 0.0)
        assert yes["touch_only"] is False
        assert yes["levels"] == [(D("0.57"), D("3")), (D("0.58"), D("9"))]
        no = TS.book_for(_Eng(), "m", "NO", bbo, 0.0)
        assert no["levels"][0] == (D("0.45"), D("10"))
        assert len(no["levels"]) == 2
    finally:
        EVC.bind_tape(old)


def test_unknown_market_or_no_tape_is_none():
    old = _bind(None)
    try:
        assert EVC.shadow_levels("m") is None
        EVC.bind_tape(_Tape({}, 0.0))
        assert EVC.shadow_levels("m") is None
        EVC.bind_tape(_Tape({"m": {"rt": "bad", "bids": [["0.5", "1"]]}}, 1))
        assert EVC.shadow_levels("m") is None
    finally:
        EVC.bind_tape(old)
