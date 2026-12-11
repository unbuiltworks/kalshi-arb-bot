"""Opportunity-OPEN sizing (L5_BTC5M_DYN_OPEN, default OFF)."""
import json
import random
from decimal import Decimal as D

from src import l5_btc5m_controller as C
from src import l5_btc5m_opp_sizing as OPS

BOOK = {"bid": "0.15", "ask": "0.17", "bid_shares": "500", "ask_shares": "500"}
CAMP = C.Params(max_exposure_usd=D("2.00"),
                straddle_max_unmatched_usd=D("0.40"),
                straddle_max_window_loss_usd=D("0.50"))
ON = {"L5_BTC5M_DYN_OPEN": "ON"}


def place(side, px, q, reason="STRADDLE_OPEN", post_only=True):
    return {"op": "PLACE", "side": side, "price": D(px), "qty": D(q),
            "post_only": post_only, "intent": "BUY", "reason": reason}


def res(*orders):
    return {"action": "PLACE", "why": "X", "orders": list(orders)}


def run(r, env=ON, inv=None, rest=(), room="0.50", params=CAMP, p_up="0.30",
        t=30, book=BOOK):
    return OPS.apply(r, book=book, inventory=inv or {}, resting=list(rest),
                     loss_room_usd=room, params=params, p_up=p_up,
                     t_in_window_s=t, env=env)


def dump(x):
    return json.dumps(x, sort_keys=True, default=str)


def test_config():
    assert OPS.open_config({}) is None
    assert OPS.open_config({"L5_BTC5M_DYN_OPEN": "OFF"}) is None
    c = OPS.open_config(dict(ON, L5_BTC5M_DYN_OPEN_PARAMS="mult=2,max_px=0.25"))
    assert c["mult"] == D("2") and c["max_px"] == D("0.25")
    for bad in ("mult=9", "x=1", "mult", "max_px=abc", "min_edge=-1"):
        assert OPS.open_config(dict(ON, L5_BTC5M_DYN_OPEN_PARAMS=bad)) is None


def test_unset_byte_identical():
    """Flag unset / OFF / invalid params: output identical to the 72f1a2a8
    call (no p_up, no t, default env) for many random first legs."""
    rng = random.Random(3)
    for _ in range(300):
        px = str(D(rng.randint(1, 60)) / 100)
        r = res(place(rng.choice(["UP", "DOWN"]), px, "0.07"))
        ref = dump(OPS.apply(r, book=BOOK, inventory={}, resting=[],
                             loss_room_usd="0.5", params=CAMP, env={}))
        for env in ({}, {"L5_BTC5M_DYN_OPEN": "OFF"},
                    dict(ON, L5_BTC5M_DYN_OPEN_PARAMS="mult=99")):
            assert dump(run(r, env=env)) == ref


def test_cheap_edge_open_enlarged():
    out = run(res(place("UP", "0.15", "0.07")))
    o, t = out["orders"][0], out["opp_sizing"]["orders"][0]
    assert o["qty"] == D("0.21") and t["why"] == "ENLARGED_OPEN"
    assert D(t["fcv_edge"]) >= D("0.03")
    assert o["price"] == D("0.15") and o["post_only"] is True


def test_conditions_gate():
    assert run(res(place("UP", "0.25", "0.07")))["opp_sizing"]["orders"][0][
        "why"] == "OPEN_NOT_CHEAP"
    assert run(res(place("UP", "0.15", "0.07")), t=200)["opp_sizing"][
        "orders"][0]["why"] == "OPEN_TOO_LATE"
    assert run(res(place("UP", "0.15", "0.07")), p_up="0.10")["opp_sizing"][
        "orders"][0]["why"] == "OPEN_EDGE_BELOW_MIN"
    assert run(res(place("UP", "0.15", "0.07")), p_up=None)["opp_sizing"][
        "orders"][0]["why"] == "OPEN_FCV_UNREADABLE"
    for kw in ({"t": 200}, {"p_up": "0.10"}, {"p_up": None}):
        assert run(res(place("UP", "0.15", "0.07")), **kw)["orders"][0][
            "qty"] == D("0.07")


def test_prelock_extend_no_lock_required():
    inv = {"UP": {"qty": "0.10", "cost": "0.015"}}
    out = run(res(place("UP", "0.15", "0.07", "ACCUMULATE")), inv=inv)
    t = out["opp_sizing"]["orders"][0]
    assert t["kind"] == "EXTEND" and t["why"] == "ENLARGED_OPEN"
    assert out["orders"][0]["qty"] == D("0.21")
    # not cheap -> 1x, flag off -> the old NO_LOCKED_PAIR path
    out = run(res(place("UP", "0.30", "0.07", "ACCUMULATE")), inv=inv)
    assert out["orders"][0]["qty"] == D("0.07")
    out = run(res(place("UP", "0.15", "0.07", "ACCUMULATE")), inv=inv, env={})
    assert out["opp_sizing"]["orders"][0]["why"] == "NO_LOCKED_PAIR"


def test_base_clip_mult():
    p = C.Params(clip_usd=D("0.05"), max_exposure_usd=D("2"),
                 straddle_max_unmatched_usd=D("0.40"),
                 straddle_max_window_loss_usd=D("0.50"))
    assert OPS.base_mult(p, {}) == 1
    assert OPS.base_mult(p, {"L5_BTC5M_DYN_CLIP_USD": "0.15"}) == 3
    assert OPS.base_mult(p, {"L5_BTC5M_DYN_CLIP_USD": "0.03"}) == 1
    assert OPS.base_mult(p, {"L5_BTC5M_DYN_CLIP_USD": "0.90"}) == 1
    assert OPS.base_mult(p, {"L5_BTC5M_DYN_CLIP_USD": "x"}) == 1
    env = {"L5_BTC5M_DYN_CLIP_USD": "0.15"}
    out = run(res(place("UP", "0.40", "0.12")), env=env, params=p)
    assert out["orders"][0]["qty"] == D("0.36")
    assert out["opp_sizing"]["orders"][0]["why"] == "ENLARGED_BASE"
    # completions untouched by the base clip
    inv = {"DOWN": {"qty": "0.12", "cost": "0.054"}}
    out = run(res(place("UP", "0.40", "0.12")), env=env, params=p, inv=inv)
    assert out["orders"][0]["qty"] == D("0.12")
    # caps still bind
    p2 = C.Params(clip_usd=D("0.05"), max_exposure_usd=D("0.10"),
                  straddle_max_unmatched_usd=D("0.40"),
                  straddle_max_window_loss_usd=D("0.50"))
    out = run(res(place("UP", "0.40", "0.12")), env=env, params=p2)
    assert out["orders"][0]["qty"] * D("0.40") <= D("0.10")


def test_no_taker():
    o = place("UP", "0.15", "0.07", post_only=False)
    out = run(res(o))
    assert out["orders"][0] is o
    assert out["opp_sizing"]["orders"][0]["why"] == "NOT_MAKER"


def test_caps_bind():
    p = C.Params(max_exposure_usd=D("2"), straddle_max_unmatched_usd=D("0.04"),
                 straddle_max_window_loss_usd=D("0.50"))
    q = run(res(place("UP", "0.15", "0.10")), params=p)["orders"][0]["qty"]
    assert q * D("0.15") <= D("0.04") and q > D("0.10")
    p = C.Params(max_exposure_usd=D("0.03"), straddle_max_unmatched_usd=D("1"),
                 straddle_max_window_loss_usd=D("0.50"))
    out = run(res(place("UP", "0.15", "0.10")), params=p)
    assert out["orders"][0]["qty"] == D("0.20")
    assert out["opp_sizing"]["orders"][0]["binding"] == "max_exposure"
    q = run(res(place("UP", "0.15", "0.10")), room="0.01")["orders"][0]["qty"]
    assert (q - D("0.10")) * D("0.15") <= D("0.01")
    assert run(res(place("UP", "0.15", "0.10")), params=C.Params())[
        "orders"][0]["qty"] == D("0.10")            # caps not configured


def _um_cap(u):
    return C.Params(max_exposure_usd=D("2"), straddle_max_unmatched_usd=D(u),
                    straddle_max_window_loss_usd=D("0.50"))


def test_reservation_counts_resting_and_cancel_pending():
    rest = [{"id": "r1", "side": "UP", "price": "0.15", "qty": "0.20",
             "status": "open"}]
    p = _um_cap("0.05")                       # 0.03 already reserved by r1
    q = run(res(place("UP", "0.15", "0.07")), rest=rest, params=p)[
        "orders"][0]["qty"]
    assert (q + D("0.20")) * D("0.15") <= D("0.05")
    r = res({"op": "CANCEL", "id": "r1"}, place("UP", "0.15", "0.07"))
    q2 = run(r, rest=rest, params=p)["orders"][1]["qty"]
    assert q2 == q                             # cancel-pending still counted


def test_reservation_counts_same_step_queued():
    p = _um_cap("0.05")
    r = res(place("UP", "0.15", "0.10"), place("UP", "0.14", "0.10"))
    out = run(r, params=p)
    q1, q2 = (o["qty"] for o in out["orders"])
    assert q1 * D("0.15") <= D("0.05")
    tot = q1 * D("0.15") + q2 * D("0.14")
    assert tot <= D("0.05") or q2 == D("0.10")


def test_fuzz_caps():
    rng = random.Random(11)
    for _ in range(300):
        um = D(rng.randint(2, 60)) / 100
        ex = D(rng.randint(5, 200)) / 100
        p = C.Params(max_exposure_usd=ex, straddle_max_unmatched_usd=um,
                     straddle_max_window_loss_usd=D(rng.randint(2, 60)) / 100)
        px = D(rng.randint(2, 20)) / 100
        q0 = D(rng.randint(1, 20)) / 100
        out = run(res(place("UP", str(px), str(q0))), params=p,
                  room=str(D(rng.randint(1, 50)) / 100))
        q = out["orders"][0]["qty"]
        assert q0 <= q <= 3 * q0
        if q > q0:
            assert q * px <= um and q * px <= ex
            assert out["orders"][0]["post_only"] is True


# --- SEG_SIZING open class never exceeds this gate -------------------------
SEGB = dict(ON, L5_BTC5M_SEG_SIZING="ON",
            L5_BTC5M_DYN_OPEN_PARAMS="mult=3,max_px=0.20,min_edge=0.03,"
            "min_t_left_s=150")


def test_seg_open_matches_gate_when_qualifying():
    a = run(res(place("UP", "0.15", "0.07")), env=SEGB)
    b = run(res(place("UP", "0.15", "0.07")))
    assert a["orders"][0]["qty"] == b["orders"][0]["qty"] == D("0.21")
    assert a["opp_sizing"]["orders"][0]["why"] == "ENLARGED_SEG_OPEN"


def test_seg_open_never_exceeds_gate():
    rng = random.Random(11)
    for _ in range(300):
        px = str(D(rng.randint(1, 60)) / 100)
        side = rng.choice(["UP", "DOWN"])
        kw = dict(p_up=rng.choice([None, "0.10", "0.30", "0.60", "0.90"]),
                  t=rng.randint(0, 299))
        for open_on in (True, False):
            g_env = ON if open_on else {}
            s_env = dict(SEGB) if open_on else {"L5_BTC5M_SEG_SIZING": "ON"}
            for pp in ("", "open=5"):
                s_env["L5_BTC5M_SEG_SIZING_PARAMS"] = pp
                g = run(res(place(side, px, "0.07")), env=g_env, **kw)
                s = run(res(place(side, px, "0.07")), env=s_env, **kw)
                assert s["orders"][0]["qty"] <= g["orders"][0]["qty"]
