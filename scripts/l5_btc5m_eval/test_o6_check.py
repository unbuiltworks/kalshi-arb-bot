"""O6 attribution: never misses a certified breach, never blames a fill
the controller did not leave working. Run: python3 -m pytest scripts/l5_btc5m_eval/test_o6_check.py"""
import os
import sys
from decimal import Decimal as D

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import o6_check as O  # noqa: E402


def st(t, placed=(), cancelled=(), fills=(), cancel_fills=None, lock=None,
       refused=()):
    d = {"market": "m", "utc": "2026-12-06T00:00:%02dZ" % t,
         "t_in_window_s": t, "placed": [list(p) for p in placed],
         "cancelled": list(cancelled), "fills": [list(f) for f in fills],
         "refused": list(refused)}
    if cancel_fills is not None:
        d["cancel_fills"] = cancel_fills
    if lock is not None:
        d["sizing"] = {"unified_lock": lock}
    return O.normalize(d)


OPEN = [("UP", "0.45", "1", "u1"), ("DOWN", "0.50", "1", "d1")]
LOCK_FILLS = [("UP", "1", "0.45", "u1"), ("DOWN", "1", "0.50", "d1")]  # f=0.05


def run(steps, floor="preserve"):
    return O.check_window(steps, floor=floor)


def test_certified_fill_that_lowers_the_lock_is_o6():
    r = run([st(1, placed=OPEN),
             st(2, fills=LOCK_FILLS, placed=[("UP", "0.40", "1", "u3")]),
             st(3, fills=[("UP", "1", "0.40", "u3")])])
    assert len(r["violations"]) == 1 and r["violations"][0]["k"] == 2


def test_a_pre_lock_order_filling_before_any_locked_step_is_not_o6():
    r = run([st(1, placed=OPEN + [("UP", "0.40", "1", "u2")]),
             st(2, fills=LOCK_FILLS + [("UP", "1", "0.40", "u2")]),
             st(3)])
    assert r["violations"] == [] and r["leakage"] == []


def test_a_pre_lock_order_the_locked_step_left_working_is_checked():
    r = run([st(1, placed=OPEN + [("UP", "0.40", "1", "u2")]),
             st(2, fills=LOCK_FILLS),                 # locked; u2 still working
             st(3, fills=[("UP", "1", "0.40", "u2")])])
    assert len(r["violations"]) == 1


def test_a_pre_lock_order_cancelled_at_the_lock_then_filled_is_leakage():
    r = run([st(1, placed=OPEN + [("UP", "0.40", "1", "u2")]),
             st(2, fills=LOCK_FILLS, cancelled=["u2"]),
             st(3, fills=[("UP", "1", "0.40", "u2")])])
    assert r["violations"] == []
    assert r["leakage"][0]["causes"] == {"PENDING_CANCEL:PRE_LOCK_ORDER": 1}


def test_the_cancel_race_is_leakage_not_o6():
    """The cancel's re-read finds the fill AFTER step 2 decided."""
    r = run([st(1, placed=OPEN + [("UP", "0.40", "1", "u2")]),
             st(2, fills=LOCK_FILLS + [("UP", "1", "0.40", "u2")],
                cancelled=["u2"], cancel_fills={"u2": "1"}),
             st(3)])
    assert r["violations"] == []
    assert r["leakage"][0]["causes"] == {"CANCEL_RACE:PRE_LOCK_ORDER": 1}


def test_race_without_the_new_field_uses_the_stale_decision_marker():
    r = run([st(1, placed=OPEN + [("UP", "0.40", "1", "u2")]),
             st(2, fills=LOCK_FILLS + [("UP", "1", "0.40", "u2")],
                cancelled=["u2"],
                refused=[{"reason": O.STALE, "order": {}}]),
             st(3)])
    assert r["violations"] == [] and len(r["leakage"]) == 1


def test_unmanaged_fill_is_leakage_for_the_watchdog():
    r = run([st(1, placed=OPEN), st(2, fills=LOCK_FILLS),
             st(3, fills=[("UP", "1", "0.40", "zz")])])
    assert r["violations"] == []
    assert r["leakage"][0]["causes"] == {"UNMANAGED": 1}


def test_partial_fills_are_checked_one_interval_at_a_time():
    """A lopsided lock (UP wins 0.27, DOWN wins 0.07): partial fills of a
    DOWN bid raise the floor and are clean; a later certified UP fill that
    takes DOWN below the then-current lock is O6."""
    r = run([st(1, placed=[("UP", "0.40", "1.2", "a"), ("DOWN", "0.45", "1", "b"),
                           ("DOWN", "0.30", "0.2", "c")]),
             st(2, fills=[("UP", "1.2", "0.40", "a"), ("DOWN", "1", "0.45", "b")]),
             st(3, fills=[("DOWN", "0.1", "0.30", "c")]),       # f 0.07 -> 0.14
             st(4, fills=[("DOWN", "0.1", "0.30", "c")],        # f -> 0.21
                placed=[("UP", "0.50", "1", "e")]),
             st(5, fills=[("UP", "1", "0.50", "e")])])          # DOWN wins -0.29
    assert [v["k"] for v in r["violations"]] == [4]


def test_live_floor_allows_the_dip_and_only_the_dip():
    r = run([st(1, placed=OPEN),
             st(2, fills=LOCK_FILLS, placed=[("UP", "0.04", "0.5", "u5")]),
             st(3, fills=[("UP", "0.5", "0.04", "u5")])], floor="live")
    #: DOWN wins 0.05 - 0.02 = 0.03 >= 0.05 - 0.02: allowed by the live rule
    assert r["violations"] == []
    r = run([st(1, placed=OPEN),
             st(2, fills=LOCK_FILLS, placed=[("UP", "0.04", "0.5", "u5")]),
             st(3, fills=[("UP", "0.5", "0.04", "u5")])], floor="preserve")
    assert len(r["violations"]) == 1


def test_logged_floors_are_used_when_present():
    lk = {"on": True, "locked": True, "floor": "0.05",
          "trajectory_floor": "0.05", "pending_risk": False}
    r = O.check_window([
        st(1, placed=OPEN, lock={"on": True, "locked": False, "floor": "0"}),
        st(2, fills=LOCK_FILLS, placed=[("UP", "0.40", "1", "u3")], lock=lk),
        st(3, fills=[("UP", "1", "0.40", "u3")],
           lock={"on": True, "locked": False, "floor": "-0.35"})],
        floor="logged")
    assert len(r["violations"]) == 1 and r["violations"][0]["src"] == "LOGGED"
    #: and a logged floor that held is clean even if the rebuild differs
    r = O.check_window([
        st(1, placed=OPEN, lock={"on": True, "locked": False, "floor": "0"}),
        st(2, fills=LOCK_FILLS, lock=lk),
        st(3, lock=dict(lk, floor="0.05"))], floor="logged")
    assert r["violations"] == [] and r["leakage"] == []


def test_lockgrow_arm_matches_the_candidates_slug_parity():
    assert O.lock_grow_arm("btc-updown-5m-2026-12-06-0235z") == "B"   # idx 31
    assert O.lock_grow_arm("btc-updown-5m-2026-12-06-0230z") == "A"   # idx 30
    assert O.lock_grow_arm("garbage") == "A"


def _dip_after_lock(floor, arm):
    #: lock f = 0.05 >= M, then a certified UP fill takes DOWN wins to 0.03
    return O.check_window([st(1, placed=OPEN),
                           st(2, fills=LOCK_FILLS,
                              placed=[("UP", "0.04", "0.5", "u5")]),
                           st(3, fills=[("UP", "0.5", "0.04", "u5")])],
                          floor=floor, arm=arm)


def test_lockgrow_arm_b_holds_a_lock_at_or_above_m():
    assert len(_dip_after_lock("lockgrow", "B")["violations"]) == 1


def test_lockgrow_arm_a_is_the_live_rule():
    assert _dip_after_lock("lockgrow", "A")["violations"] == []


def test_lockgrow_arm_b_below_m_allows_the_dip():
    #: lock f = 0.005 < M: the dip is still allowed in arm B
    opn = [("UP", "0.495", "1", "u1"), ("DOWN", "0.50", "1", "d1")]
    lf = [("UP", "1", "0.495", "u1"), ("DOWN", "1", "0.50", "d1")]
    r = O.check_window([st(1, placed=opn),
                        st(2, fills=lf, placed=[("UP", "0.04", "0.25", "u5")]),
                        st(3, fills=[("UP", "0.25", "0.04", "u5")])],
                       floor="lockgrow", arm="B")
    assert r["violations"] == [] and len(r["intervals"]) == 1
