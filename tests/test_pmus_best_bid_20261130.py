"""dev/l5-best-bid (30 Nov): PMUS_BEST_BID_MODE (default off). One post-only
bid per side at the best bid, admitted by one inequality; queue kept unless
an economic or safety reason; replenish after fills; every hard limit
unchanged. Flag off: the RN1 path is untouched. No network, no orders."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)

PROB = {"p": D("0.55"), "lo": D("0.54"), "hi": D("0.56"), "source": "intl"}


def test_default_off():
    import os
    if os.getenv("PMUS_BEST_BID_MODE") is None:
        assert M.BEST_BID_MODE is False
    assert 'getenv("PMUS_BEST_BID_MODE"' in open(M.__file__).read()


# ---------------------------------------------------- flag off: unchanged
@pytest.mark.rn1_edge_gate
def test_flag_off_never_enters_best_bid_path(eng, monkeypatch):
    """The existing continuous-controller fixture gives exactly its known
    orders with the flag off, and the best-bid path is never reached."""
    e, v = eng
    monkeypatch.setattr(M, "BEST_BID_MODE", False)

    def boom(*a, **k):
        raise AssertionError("best-bid path entered with flag off")
    monkeypatch.setattr(e, "_rn1_best_bid", boom)
    e.b.m(SLUG)
    e.step_market(SLUG)
    assert resting(v) == [("NO", "0.49", "4"), ("YES", "0.47", "4")]
    e.b.m(SLUG)["game_start"] = None
    e.step_market(SLUG)
    assert resting(v) == [("NO", "0.49", "4"), ("YES", "0.47", "4")]


# ------------------------------------------------------------- flag on
@pytest.fixture
def bb(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "BEST_BID_MODE", True)
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0.01"))
    monkeypatch.setattr(M, "BEST_BID_MIN_EDGE_USD", D("0.01"))
    monkeypatch.setattr(R, "QTY", D("3"))
    e.guard = None
    box = {"prob": dict(PROB)}
    monkeypatch.setattr(e, "rn1_directional_prob",
                        lambda slug: box["prob"])
    return e, v, box


def test_admission_inequality_exact():
    a = M.Engine.best_bid_admit(PROB, "YES", D("0.48"))
    fee = R.fee(D("0.48"), R.MAKER_FEE_RATE)
    assert D(a["net"]) == D("0.54") - D("0.48") - fee - M.BEST_BID_AS_USD
    assert a["ok"] and a["reward"] == "0"
    assert not M.Engine.best_bid_admit(PROB, "NO", D("0.50"))["ok"]
    assert M.Engine.best_bid_admit(None, "YES", D("0.1"))["why"] == \
        "bb_no_fair"


def test_joins_best_bid_one_side_whole_qty(bb):
    e, v, _ = bb
    e.step_market(SLUG)
    # YES: 0.54 - 0.48 - 0.01 >= 0.01 -> joins 0.48; NO 0.50 vs fair 0.44
    # refused. Integer quantity = PMUS_RN1_QTY, no phase cap.
    assert resting(v) == [("YES", "0.48", "3")]


def test_queue_kept_across_steps(bb):
    e, v, box = bb
    e.step_market(SLUG)
    ids = {k for k, o in v.orders.items() if o["open"]}
    box["prob"] = dict(PROB, lo=D("0.535"))     # fair moves, still admits
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert {k for k, o in v.orders.items() if o["open"]} == ids


def test_cancel_when_admission_fails(bb, capsys):
    e, v, box = bb
    e.step_market(SLUG)
    box["prob"] = dict(PROB, lo=D("0.49"))
    e.step_market(SLUG)
    assert resting(v) == []
    rows = [json.loads(l.split(" ", 1)[1]) for l in
            capsys.readouterr().out.splitlines()
            if "BEST_BID_CANCEL" in l]
    assert rows and rows[-1]["reason"] == "economic:admission_fails"


def test_rejoin_when_touch_moves_away(bb, capsys):
    e, v, _ = bb
    e.step_market(SLUG)
    v.bid = D("0.49")              # someone bids above us
    e.step_market(SLUG)            # cancel (touch moved, rejoin admissible)
    e.step_market(SLUG)            # re-join at the new touch
    assert resting(v) == [("YES", "0.49", "3")]
    out = capsys.readouterr().out
    assert "economic:touch_moved_rejoin" in out


def test_kept_behind_touch_when_rejoin_not_admissible(bb):
    e, v, box = bb
    e.step_market(SLUG)
    box["prob"] = dict(PROB, lo=D("0.505"))
    v.bid = D("0.49")              # .505-.49-.01 < .01: no re-join
    e.step_market(SLUG)            # .505-.48-.01 >= .01: keep queue
    assert resting(v) == [("YES", "0.48", "3")]


def test_safety_cancels_no_fair(bb, capsys):
    e, v, box = bb
    e.step_market(SLUG)
    box["prob"] = None
    e.step_market(SLUG)
    assert resting(v) == []
    assert "safety:bb_no_fair" in capsys.readouterr().out


def test_safety_block_cancels(bb, monkeypatch, capsys):
    e, v, _ = bb
    e.step_market(SLUG)
    monkeypatch.setattr(e, "halt_new_exposure", lambda: True)
    e.step_market(SLUG)
    assert resting(v) == []
    assert "safety:halt_new_exposure" in capsys.readouterr().out


def _fill(v, side, part=None):
    for oid, o in v.orders.items():
        if o["open"] and o["side"] == side:
            if part is None:
                o["filled"], o["open"] = o["qty"], False
            else:
                o["filled"] = D(str(part))
            return oid
    raise AssertionError("no resting %s bid" % side)


def test_replenish_and_asymmetric_inside_caps(bb, monkeypatch):
    e, v, _ = bb
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("4"))
    for _ in range(6):
        e.step_market(SLUG)
        if any(o["open"] for o in v.orders.values()):
            _fill(v, "YES")
        e.step_market(SLUG)
    mk = e.b.m(SLUG)
    y = D(str(mk["pos"]["YES"]))
    assert y > 0 and D(str(mk["pos"]["NO"])) == 0     # asymmetric, no
    # forced completion; unpaired held inside the per-market cap
    assert R.unmatched_usd(mk["pos"], mk["cost"]) <= D("4")
    for o in v.orders.values():
        assert D(str(o["qty"])) == D(str(o["qty"])).to_integral_value()


def test_partial_fill_keeps_remaining_in_queue(bb):
    e, v, _ = bb
    e.step_market(SLUG)
    oid = _fill(v, "YES", "1")
    e.step_market(SLUG)
    assert v.orders[oid]["open"]
    assert D(str(e.b.m(SLUG)["pos"]["YES"])) == 1


def test_final_gate_and_lease_still_apply(bb, monkeypatch):
    e, v, _ = bb

    class L:
        why = "test"

        def held(self):
            return False
    e.lease = L()
    e.step_market(SLUG)
    assert resting(v) == []


def test_campaign_cap_still_applies(bb, monkeypatch):
    e, v, _ = bb
    monkeypatch.setattr(R, "TOTAL_SPEND_USD", D("0.50"))
    e.step_market(SLUG)
    assert resting(v) == []


def test_activity_select_implied_only_by_mode():
    import os
    if os.getenv("PMUS_BEST_BID_MODE") is None and \
            os.getenv("PMUS_RN1_ACTIVITY_SELECT") is None:
        assert M.RN1_ACTIVITY_SELECT is False


def test_pair_cap_recorded_not_spammed(bb, monkeypatch, capsys):
    e, v, _ = bb
    monkeypatch.setattr(R, "PAIR_CAP", D("0.97"))
    mk = e.b.m(SLUG)
    mk["pos"]["NO"], mk["cost"]["NO"] = "2", "1.00"    # held NO @0.50
    e.step_market(SLUG)
    assert resting(v) == []                            # 0.48+0.50 > 0.97
    out = capsys.readouterr().out
    assert "bb_pair_cap" in out and "place_refused_final_gate" not in out
