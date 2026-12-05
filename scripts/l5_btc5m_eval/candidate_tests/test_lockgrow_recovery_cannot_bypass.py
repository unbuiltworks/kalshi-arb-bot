"""Recovery cannot bypass the lock-and-grow protected floor (candidate 3e261e46e).

Run against the candidate checkout (copy into its tests/, run, remove):
    cp scripts/l5_btc5m_eval/candidate_tests/test_lockgrow_recovery_cannot_bypass.py <cand>/tests/
    (cd <cand> && python3 -m pytest -q tests/test_lockgrow_recovery_cannot_bypass.py)

The executor property test never reached a recovery trigger in its synthetic
windows (0 recovery orders sent in any arm), so recovery is pinned here at the
controller boundary instead:
 1. NEW recovery can only be placed when the whole-position mark at mid is
    <= the trigger (-0.01). The mark is a mid-weighted average of the two
    outcomes, so it is >= w = min(outcomes). With w >= 0 nothing can be placed:
    checked over random states with every resting / pending / want mix.
 2. The trigger is a fixed Param, not an environment input.
 3. A recovery order ALREADY WORKING when the window locks is an ordinary
    resting order to `_lock_protect`, which runs BEFORE recovery in the step:
    under arm B (preserve, M = 0.01) it is cancelled if any fill state could
    take the floor below w; recovery then adds no PLACE.
"""
import inspect
import random
from decimal import Decimal as D

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from tests.test_l5_btc5m_recovery_activation_checks import _state
from tests.test_l5_btc5m_recovery_optin import CAPS, NO_HISTORY, _o, _p


def _w(inv):
    c = inv[C.UP][1] + inv[C.DOWN][1]
    return min(inv[C.UP][0] - c, inv[C.DOWN][0] - c)


def test_no_new_recovery_order_at_any_non_negative_guarantee():
    rng = random.Random(3261)
    n = 0
    while n < 4000:
        st = _state(rng)
        qu, qd = st["inv"][C.UP][0], st["inv"][C.DOWN][0]
        #: rebuild a locked inventory: costs scaled so that w >= 0
        k = D(str(round(rng.uniform(0.05, 0.98), 4)))
        cost = (min(qu, qd) * k).quantize(D("0.0001"))
        cu = (cost * D(str(round(rng.uniform(0.2, 0.8), 3)))).quantize(D("0.0001"))
        st["inv"] = {C.UP: (qu, cu), C.DOWN: (qd, cost - cu)}
        if _w(st["inv"]) < 0 or qu + qd == 0:
            continue
        n += 1
        r = C.recovery_plan(caps=CAPS, **st)
        assert not r["action"].startswith("PLACE_"), (st, r)
        assert not any(o.get("op") == "PLACE" for o in r["orders"]), r
        assert r.get("triggered") in (False, None), r


def test_the_trigger_is_not_an_environment_input():
    assert C.Params().straddle_recovery_mark_trigger == D("-0.01")
    for mod in (X, R):
        assert "straddle_recovery_mark_trigger" not in inspect.getsource(mod)


LOCKED = {C.UP: [D("1"), D("0.45")], C.DOWN: [D("1"), D("0.50")]}   # w = 0.05


def _arm(b):
    return C.Params(straddle_trajectory_dip_usd=D("0.02"),
                    straddle_trajectory_lock_preserve=b,
                    straddle_trajectory_lock_min_usd=D("0.01") if b else D("0"))


def test_a_working_recovery_order_is_held_to_the_protected_floor():
    #: UP 0.05 @ 0.40 filling takes DOWN wins to 0.03: inside the live
    #: rule (0.05 - 0.02) but below the arm-B floor (0.05 >= M)
    rec = _o("rec1", C.UP, "0.40", "0.05", reason=C.RECOVERY_REASON)
    b = C._lock_protect(LOCKED, [rec], [], [], _arm(True))
    a = C._lock_protect(LOCKED, [rec], [], [], _arm(False))
    assert b["cancelled"] == ["rec1"] and D(b["trajectory_floor"]) == D("0.05")
    assert a["cancelled"] == [] and D(a["trajectory_floor"]) == D("0.03")
    #: and recovery, which runs after, adds no order of its own
    r = C.recovery_plan(inv={s: tuple(v) for s, v in LOCKED.items()},
                        resting=[rec], want=[{"op": "CANCEL", "id": "rec1"}],
                        bid=D("0.45"), ask=D("0.46"), book={"bid_shares": "50",
                                                            "ask_shares": "50"},
                        t=120.0, params=_p(), history=dict(NO_HISTORY),
                        caps=CAPS)
    assert not any(o.get("op") == "PLACE" for o in r["orders"]), r


def test_recovery_runs_after_lock_protect_in_the_step():
    src = inspect.getsource(C)
    assert src.index("_lock_protect(inv, rest, _pend, want, params)") < \
        src.index("_rp = recovery_plan(")


def test_control_the_same_generator_does_place_recovery_below_zero():
    """So the first test can fail: unlocked (w < 0) states from the same
    generator do produce recovery PLACEs."""
    rng = random.Random(3261)
    placed = 0
    for _ in range(4000):
        st = _state(rng)
        if _w(st["inv"]) >= 0:
            continue
        r = C.recovery_plan(caps=CAPS, **st)
        placed += r["action"].startswith("PLACE_")
    assert placed >= 20, placed
