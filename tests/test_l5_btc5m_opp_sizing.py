"""Opportunity sizing (L5_BTC5M_OPP_SIZING): off byte-identical, enlarges
only pair completions, never exceeds unmatched or any cap."""
import json
import random
from decimal import Decimal as D

from src import l5_btc5m_controller as C
from src import l5_btc5m_opp_sizing as OPS

P = C.Params()
BOOK = {"bid": "0.40", "ask": "0.42", "bid_shares": "150", "ask_shares": "150"}


def place(side, px, q, reason="STRADDLE_COMPLETION"):
    return {"op": "PLACE", "side": side, "price": D(px), "qty": D(q),
            "post_only": True, "intent": "BUY", "reason": reason}


def res(*orders):
    return {"action": "PLACE", "why": "X", "orders": list(orders)}


INV = {"UP": {"qty": "0.20", "cost": "0.080"}}   # UP 0.20 @ 0.40


def run(r, inv=INV, rest=(), room="0.50", params=P):
    return OPS.apply(r, book=BOOK, inventory=inv, resting=list(rest),
                     loss_room_usd=room, params=params)


def test_arm_modes():
    assert OPS.arm(3, {})["mode"] == "OFF"
    assert OPS.arm(3, {"L5_BTC5M_OPP_SIZING": "junk"})["on"] is False
    assert OPS.arm(3, {"L5_BTC5M_OPP_SIZING": "ALTERNATE"})["arm"] == "B"
    assert OPS.arm(4, {"L5_BTC5M_OPP_SIZING": "ALTERNATE"})["on"] is False
    assert OPS.arm(None, {"L5_BTC5M_OPP_SIZING": "ALTERNATE"})["on"] is False
    assert OPS.arm(4, {"L5_BTC5M_OPP_SIZING": "on"})["on"] is True


def test_off_is_identity():
    r = res(place("DOWN", "0.50", "0.07"))
    snap = json.dumps(r, default=str, sort_keys=True)
    out = C._opp_sized(r, book=BOOK, inventory=INV, resting=[],   # noqa: SLF001
                       loss_room_usd="0.5", params=P)
    assert out is r and json.dumps(out, default=str, sort_keys=True) == snap
    assert P.opp_sizing is False


def test_enlarges_completion_up_to_unmatched():
    out = run(res(place("DOWN", "0.50", "0.07")))
    o = out["orders"][0]
    assert o["qty"] == D("0.20")                      # min(4x0.07, unmatched 0.20)
    t = out["opp_sizing"]["orders"][0]
    assert t["kind"] == "COMPLETE" and t["why"] == "ENLARGED_COMPLETION"
    assert D(t["worst_after"]) <= D(t["worst_before"])
    assert o["price"] == D("0.50") and o["post_only"] is True


def test_multiplier_bounded():
    inv = {"UP": {"qty": "1.00", "cost": "0.30"}}
    out = run(res(place("DOWN", "0.50", "0.05")), inv=inv, room="5")
    assert out["orders"][0]["qty"] == D("0.20")       # 4x clip, not 1.00


def test_never_sizes_imbalance_growing():
    for o in (place("UP", "0.40", "0.07", "STRADDLE_LEG"),):
        out = run(res(o))
        assert out["orders"][0]["qty"] == D("0.07")
        assert out["opp_sizing"]["orders"][0]["why"] == "NOT_A_COMPLETION"
    flat = run(res(place("DOWN", "0.50", "0.07")), inv={})
    assert flat["orders"][0]["qty"] == D("0.07")


def test_low_lock_untouched():
    out = run(res(place("DOWN", "0.58", "0.07")))     # pair cost 0.98
    assert out["orders"][0]["qty"] == D("0.07")
    assert out["opp_sizing"]["orders"][0]["why"] == "LOCK_BELOW_MIN"


def test_resting_same_side_counts():
    rest = [{"id": "a", "side": "DOWN", "price": "0.50", "qty": "0.15",
             "age_s": 1}]
    out = run(res(place("DOWN", "0.49", "0.03")), rest=rest)
    assert out["orders"][0]["qty"] == D("0.05")       # only 0.05 still unmatched


def test_caps_respected():
    p = C.Params(max_exposure_usd=D("0.12"))
    out = run(res(place("DOWN", "0.50", "0.04")), params=p)
    q = out["orders"][0]["qty"]
    assert D("0.08") + q * D("0.50") <= D("0.12")
    out = run(res(place("DOWN", "0.50", "0.04")), room="0.01")
    assert out["orders"][0]["qty"] <= D("0.06")


def test_fuzz_limits():
    rng = random.Random(5)
    for _ in range(400):
        uq = D(rng.randint(0, 60)) / 100
        ucost = uq * D(rng.randint(5, 95)) / 100
        dq = D(rng.randint(0, 60)) / 100
        dcost = dq * D(rng.randint(5, 95)) / 100
        inv = {"UP": {"qty": str(uq), "cost": str(ucost)},
               "DOWN": {"qty": str(dq), "cost": str(dcost)}}
        side = rng.choice(["UP", "DOWN"])
        px = D(rng.randint(2, 95)) / 100
        q = D(rng.randint(1, 20)) / 100
        cap = D(rng.randint(10, 300)) / 100
        p = C.Params(max_exposure_usd=cap)
        room = D(rng.randint(0, 100)) / 100
        out = run(res(place(side, str(px), str(q))), inv=inv, room=room, params=p)
        nq = out["orders"][0]["qty"]
        assert nq >= q and nq <= 4 * q
        if nq > q:
            oth = "DOWN" if side == "UP" else "UP"
            held = {"UP": uq, "DOWN": dq}
            assert held[side] + nq <= held[oth]         # never over-completes
            assert ucost + dcost + px * nq <= cap
            assert (nq - q) * px <= room
            i = C._read_inventory(inv)                  # noqa: SLF001
            assert C.worst_case_loss_usd(i, [(side, px, nq)]) <= \
                C.worst_case_loss_usd(i, [(side, px, q)])
