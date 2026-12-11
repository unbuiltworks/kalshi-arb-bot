"""L5_BTC5M_ACQ_QUALITY (default OFF): may only cut an EXTEND back to its
fixed qty or drop it; never enlarges, never touches OPEN/COMPLETE, every
existing cap still binds."""
import importlib
import json
import random
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_acq_quality as ACQ
from src import l5_btc5m_controller as C
from src import l5_btc5m_opp_sizing as OPS

CAMP = C.Params(max_exposure_usd=D("2.00"), straddle_max_unmatched_usd=D("0.40"),
                straddle_max_window_loss_usd=D("0.50"))
SEG = {"L5_BTC5M_SEG_SIZING": "ON"}
SEG_ACQ = dict(SEG, L5_BTC5M_ACQ_QUALITY="ON")

# 2125z (2026-12-11) state before the 0.47 DOWN extend: DOWN heavy 0.10 @0.681,
# UP 0.08 @0.281, UP book 0.49/0.50 (logged).
INV_2125 = {"DOWN": {"qty": "0.10", "cost": "0.0681"}, "UP": {"qty": "0.08", "cost": "0.0225"}}
BOOK_2125 = {"bid": "0.49", "ask": "0.50", "bid_shares": "234", "ask_shares": "74"}
# 2130z: matched 0.10/0.10, UP book 0.48/0.49
INV_2130 = {"UP": {"qty": "0.10", "cost": "0.046"}, "DOWN": {"qty": "0.10", "cost": "0.050"}}
BOOK_2130 = {"bid": "0.48", "ask": "0.49", "bid_shares": "300", "ask_shares": "300"}


def place(side, px, q, reason="ACCUMULATE_EXTEND"):
    return {"op": "PLACE", "side": side, "price": D(px), "qty": D(q),
            "post_only": True, "intent": "BUY", "reason": reason}


def run(orders, inv, book, env, rest=(), room="5", params=CAMP):
    return OPS.apply({"action": "PLACE", "why": "X", "orders": list(orders)},
                     book=book, inventory=inv, resting=list(rest),
                     loss_room_usd=room, params=params, env=env)


def test_config_default_off_and_fail_closed():
    assert ACQ.config({}) is None
    assert ACQ.config({"L5_BTC5M_ACQ_QUALITY": "alternate"}) is None
    assert ACQ.config({"L5_BTC5M_ACQ_QUALITY": "ON"}) == ACQ.DEFAULTS
    for bad in ("adverse=x", "tol=0.5", "nope=1", "adverse", "admission=2"):
        assert ACQ.config({"L5_BTC5M_ACQ_QUALITY": "ON",
                           "L5_BTC5M_ACQ_QUALITY_PARAMS": bad}) is None


def test_off_is_byte_identical():
    o = [place("DOWN", "0.47", "0.02")]
    a = run(o, INV_2125, BOOK_2125, SEG)
    b = run(o, INV_2125, BOOK_2125, dict(SEG, L5_BTC5M_ACQ_QUALITY="off"))
    assert json.dumps(a, default=str, sort_keys=True) == json.dumps(b, default=str, sort_keys=True)
    assert "acq" not in a["opp_sizing"]["orders"][0]


def test_2125z_enlarged_falling_side_extend_dropped():
    base = run([place("DOWN", "0.47", "0.02")], INV_2125, BOOK_2125, SEG)
    assert base["orders"][0]["qty"] == D("0.10")          # what went live (5x)
    out = run([place("DOWN", "0.47", "0.02")], INV_2125, BOOK_2125, SEG_ACQ)
    assert out["orders"] == []
    t = out["opp_sizing"]["orders"][0]
    assert t["dropped"] is True and t["acq"]["why"] == "ACQ_REFUSE_UNREACHABLE_NEG_EV"


def test_reservation_only_cuts_back_to_fixed():
    env = dict(SEG_ACQ, L5_BTC5M_ACQ_QUALITY_PARAMS="admission=0")
    out = run([place("DOWN", "0.47", "0.02")], INV_2125, BOOK_2125, env)
    assert out["orders"][0]["qty"] == D("0.02")
    assert out["opp_sizing"]["orders"][0]["acq"]["why"] == "ACQ_RESERVATION_CUT"


def test_reachable_replenishment_keeps_enlargement():
    base = run([place("DOWN", "0.48", "0.02")], INV_2130, BOOK_2130, SEG)
    out = run([place("DOWN", "0.48", "0.02")], INV_2130, BOOK_2130, SEG_ACQ)
    assert out["orders"][0]["qty"] == base["orders"][0]["qty"] > D("0.02")
    assert out["opp_sizing"]["orders"][0]["acq"]["why"] == "COMPLETION_REACHABLE"


def test_asymmetric_light_side_add_untouched():
    # UP is the light side: adding UP shrinks unmatched -> not reviewed as a grow
    new, tr = ACQ.review(kind="EXTEND", side="UP", px=D("0.30"), q0=D("0.01"),
                         qty=D("0.01"), held={"UP": (D("0.08"), D("0.0225")),
                                              "DOWN": (D("0.10"), D("0.0681"))},
                         same_side_resting=(D(0), D(0)), bid=D("0.30"), ask=D("0.31"),
                         min_lock=D("0.04"), fee=D(0), cfg=ACQ.DEFAULTS)
    assert new == D("0.01") and tr["why"] == "DOES_NOT_GROW_UNMATCHED"


def test_positive_fill_adjusted_ev_residual_kept():
    cfg = dict(ACQ.DEFAULTS, adverse=D("0"))
    new, tr = ACQ.review(kind="EXTEND", side="DOWN", px=D("0.40"), q0=D("0.02"),
                         qty=D("0.02"), held={"UP": (D("0"), D("0")),
                                              "DOWN": (D("0.10"), D("0.07"))},
                         same_side_resting=(D(0), D(0)), bid=D("0.50"), ask=D("0.52"),
                         min_lock=D("0.04"), fee=D(0), cfg=cfg)
    assert new == D("0.02") and tr["why"] == "UNREACHABLE_POSITIVE_EV_KEPT"


def test_open_and_complete_never_touched():
    out = run([place("UP", "0.30", "0.07", "STRADDLE_RESTING")], {}, BOOK_2125, SEG_ACQ)
    assert out["orders"][0]["qty"] == D("0.07") and "acq" not in out["opp_sizing"]["orders"][0]
    out = run([place("UP", "0.27", "0.02", "STRADDLE_LEG")], INV_2125, BOOK_2125, SEG_ACQ)
    t = out["opp_sizing"]["orders"][0]
    assert t["kind"] == "COMPLETE" and "acq" not in t and len(out["orders"]) == 1


def test_partial_fill_resting_remainder_counts():
    # same-side resting remainder of a partially filled order raises the
    # blended basis: a reachable add becomes unreachable
    held = {"UP": (D("0.10"), D("0.046")), "DOWN": (D("0.10"), D("0.050"))}
    kw = dict(kind="EXTEND", side="DOWN", px=D("0.48"), q0=D("0.10"), qty=D("0.10"),
              held=held, bid=D("0.48"), ask=D("0.49"), min_lock=D("0.04"),
              fee=D(0), cfg=ACQ.DEFAULTS)
    assert ACQ.review(same_side_resting=(D(0), D(0)), **kw)[0] == D("0.10")
    assert ACQ.review(same_side_resting=(D("0.10"), D("0.07")), **kw)[0] is None


def test_cancel_pending_same_side_still_counts():
    rest = [{"id": "r1", "side": "DOWN", "price": "0.70", "qty": "0.10", "age_s": 3}]
    r = {"action": "PLACE", "why": "X",
         "orders": [{"op": "CANCEL", "id": "r1"}, place("DOWN", "0.48", "0.02")]}
    out = OPS.apply(r, book=BOOK_2130, inventory=INV_2130, resting=rest,
                    loss_room_usd="5", params=CAMP, env=SEG_ACQ)
    t = [x for x in out["opp_sizing"]["orders"] if x.get("kind") == "EXTEND"][0]
    assert t["acq"]["why"] == "ACQ_REFUSE_UNREACHABLE_NEG_EV"
    assert [o for o in out["orders"] if o.get("op") == "CANCEL"]   # cancel kept


def test_stale_or_unreadable_book_never_enlarges():
    out = run([place("DOWN", "0.47", "0.02")], INV_2125, {"bid": None, "ask": "0.5"}, SEG_ACQ)
    assert out["orders"][0]["qty"] == D("0.02")
    assert out["opp_sizing"]["why"] == "STATE_UNREADABLE"


def test_review_error_falls_back_to_fixed(monkeypatch):
    def boom(**_):
        raise ValueError("x")
    monkeypatch.setattr(ACQ, "review", boom)
    out = run([place("DOWN", "0.48", "0.02")], INV_2130, BOOK_2130, SEG_ACQ)
    assert out["orders"][0]["qty"] == D("0.02")
    assert out["opp_sizing"]["orders"][0]["acq"]["why"].startswith("ACQ_ERROR")


def test_restart_stateless():
    a = run([place("DOWN", "0.47", "0.02")], INV_2125, BOOK_2125, SEG_ACQ)
    importlib.reload(ACQ)
    b = run([place("DOWN", "0.47", "0.02")], INV_2125, BOOK_2125, SEG_ACQ)
    assert json.dumps(a, default=str, sort_keys=True) == json.dumps(b, default=str, sort_keys=True)


def test_fuzz_never_larger_and_caps_bind():
    rnd = random.Random(7)
    for _ in range(400):
        u, d = D(rnd.randint(0, 30)) / 100, D(rnd.randint(0, 30)) / 100
        inv = {"UP": {"qty": str(u), "cost": str((u * D(rnd.randint(10, 90)) / 100).quantize(D("0.0001")))},
               "DOWN": {"qty": str(d), "cost": str((d * D(rnd.randint(10, 90)) / 100).quantize(D("0.0001")))}}
        b = D(rnd.randint(5, 94)) / 100
        book = {"bid": str(b), "ask": str(b + D("0.01")), "bid_shares": "200", "ask_shares": "200"}
        side = rnd.choice(("UP", "DOWN"))
        px = D(rnd.randint(3, 95)) / 100
        o = [place(side, str(px), str(D(rnd.randint(1, 10)) / 100))]
        off = run(o, inv, book, SEG)
        on = run(o, inv, book, SEG_ACQ)
        qoff = off["orders"][0]["qty"]
        if on["orders"]:
            qon = on["orders"][0]["qty"]
            assert qon <= qoff
            tot = D(inv["UP"]["cost"]) + D(inv["DOWN"]["cost"]) + px * qon
            assert tot <= CAMP.max_exposure_usd or qon <= o[0]["qty"]
            i = C._read_inventory(inv)                         # noqa: SLF001
            if qon > o[0]["qty"]:
                assert C.worst_case_loss_usd(i, [(side, px, qon)]) <= CAMP.straddle_max_window_loss_usd


def test_offline_tools_run_on_fixture():
    import sys
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "analysis/l5/btc5m/acquisition_quality"))
    import heldout_eval as H
    import reconstruct as R
    fx = root / "tests/fixtures/l5_btc5m_capacity_sample.log"
    rows = H.run([fx])
    for r in rows:
        assert r["matched_cand"] <= r["matched_base"] or r["decisions"] == []
    recs = list(R.iter_records(R.load_lines(fx.read_text())))
    out = R.reconstruct(recs)
    assert isinstance(R.render(out), str)
    blob = json.dumps(rows, default=str) + R.render(out)
    assert "venue_order_id" not in blob
