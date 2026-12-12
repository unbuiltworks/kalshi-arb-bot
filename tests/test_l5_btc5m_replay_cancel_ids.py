"""Replay must apply logged cancels: STEP.cancelled carries venue ids while
placements carry the same id raw or as a sanitized oid- token."""
import importlib.util
from decimal import Decimal as D
from pathlib import Path

from src import l5_btc5m_capacity_report as CR

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "replay_eval", ROOT / "analysis/l5/btc5m/accum_ctrl/replay_eval.py")
RE = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(RE)

VID = "E8TESTVENUE01"


def _step(t, bid, ask, placed=(), cancelled=()):
    return {"market": "m", "t_in_window_s": t, "placed": [list(p) for p in placed],
            "cancelled": list(cancelled),
            "depth_at_decision": {"bid": bid, "ask": ask}}


def _tape(sanitize_placed, sanitize_cancel):
    pid = CR.order_token(VID) if sanitize_placed else VID
    cid = CR.order_token(VID) if sanitize_cancel else VID
    return [_step(10, "0.40", "0.45", placed=[("UP", "0.42", "1", pid)]),
            _step(15, "0.40", "0.45", cancelled=[cid]),
            # the book later trades through 0.42: a resting bid would fill
            _step(20, "0.35", "0.38")]


def test_cancel_matches_in_every_id_form():
    for sp in (False, True):
        for sc in (False, True):
            fills, cnt = RE.replay(_tape(sp, sc), model="conservative",
                                   candidate=False, prm=RE.params())
            assert fills == [], (sp, sc)
            assert cnt["orders"] == 1


def test_uncancelled_order_still_fills():
    t = _tape(True, True)
    t[1]["cancelled"] = []
    fills, _ = RE.replay(t, model="conservative", candidate=False,
                         prm=RE.params())
    assert [(f.side, f.qty, f.price) for f in fills] == [("UP", D("1"), D("0.42"))]


def test_sanitize_tokenizes_cancelled_like_placed():
    rec = CR.sanitize("L5_BTC5M_STEP", {"placed": [["UP", "0.42", "1", VID]],
                                        "cancelled": [VID]})
    assert rec["cancelled"] == [rec["placed"][0][3]]
    assert VID not in str(rec)
    assert CR.order_token(rec["cancelled"][0]) == rec["cancelled"][0]
