"""Opportunity sizing (L5_BTC5M_DYN_SIZE): off byte-identical, enlarges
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
    assert OPS.arm(3, {"L5_BTC5M_DYN_SIZE": "junk"})["on"] is False
    assert OPS.arm(3, {"L5_BTC5M_DYN_SIZE": "ALTERNATE"})["arm"] == "B"
    assert OPS.arm(4, {"L5_BTC5M_DYN_SIZE": "ALTERNATE"})["on"] is False
    assert OPS.arm(None, {"L5_BTC5M_DYN_SIZE": "ALTERNATE"})["on"] is False
    assert OPS.arm(4, {"L5_BTC5M_DYN_SIZE": "on"})["on"] is True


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
    assert o["qty"] == D("0.20")                      # min(5x0.07, unmatched 0.20)
    t = out["opp_sizing"]["orders"][0]
    assert t["kind"] == "COMPLETE" and t["why"] == "ENLARGED_COMPLETION"
    assert D(t["worst_after"]) <= D(t["worst_before"])
    assert o["price"] == D("0.50") and o["post_only"] is True


def test_multiplier_bounded():
    inv = {"UP": {"qty": "1.00", "cost": "0.30"}}
    out = run(res(place("DOWN", "0.50", "0.05")), inv=inv, room="5")
    assert out["orders"][0]["qty"] == D("0.25")       # 5x clip, not 1.00


def test_never_sizes_imbalance_growing():
    for o in (place("UP", "0.40", "0.07", "STRADDLE_LEG"),):
        out = run(res(o))
        assert out["orders"][0]["qty"] == D("0.07")
        assert out["opp_sizing"]["orders"][0]["why"] == "NO_LOCKED_PAIR"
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
        assert nq >= q and nq <= 5 * q
        if nq > q:
            oth = "DOWN" if side == "UP" else "UP"
            held = {"UP": uq, "DOWN": dq}
            assert held[side] + nq <= held[oth]         # never over-completes
            assert ucost + dcost + px * nq <= cap
            assert (nq - q) * px <= room
            i = C._read_inventory(inv)                  # noqa: SLF001
            assert C.worst_case_loss_usd(i, [(side, px, nq)]) <= \
                C.worst_case_loss_usd(i, [(side, px, q)])


# ---- post-lock replenish (dyn sizing) -------------------------------------

#: one locked pair 0.10/0.10 (cost 0.094), campaign caps
LOCKED = {"UP": {"qty": "0.10", "cost": "0.045"},
          "DOWN": {"qty": "0.10", "cost": "0.049"}}
CAMP = C.Params(max_exposure_usd=D("2.00"),
                straddle_max_unmatched_usd=D("0.40"),
                straddle_max_window_loss_usd=D("0.50"))


def test_post_lock_extend_enlarged_to_mult():
    out = run(res(place("DOWN", "0.15", "0.07", "ACCUMULATE")),
              inv=LOCKED, params=CAMP)
    o = out["orders"][0]
    assert o["qty"] == D("0.35")                     # 5 x 0.07
    t = out["opp_sizing"]["orders"][0]
    assert t["why"] == "ENLARGED_POST_LOCK" and t["kind"] == "EXTEND"
    assert o["price"] == D("0.15") and o["post_only"] is True


def test_no_lock_means_no_enlarging():
    inv = {"UP": {"qty": "0.39", "cost": "0.0624"}}  # the 07:40Z state
    out = run(res(place("UP", "0.06", "0.20", "ACCUMULATE")), inv=inv,
              params=CAMP)
    assert out["orders"][0]["qty"] == D("0.20")
    assert out["opp_sizing"]["orders"][0]["why"] == "NO_LOCKED_PAIR"


def test_caps_not_configured_fail_closed():
    out = run(res(place("DOWN", "0.15", "0.07")), inv=LOCKED, params=P)
    assert out["orders"][0]["qty"] == D("0.07")
    assert out["opp_sizing"]["orders"][0]["why"] == "CAPS_NOT_CONFIGURED"


def test_mult_one_disables_post_lock():
    out = OPS.apply(res(place("DOWN", "0.15", "0.07")), book=BOOK,
                    inventory=LOCKED, resting=[], loss_room_usd="1",
                    params=CAMP, op=OPS.OppParams(post_lock_mult=D("1")))
    assert out["orders"][0]["qty"] == D("0.07")


def _cap_case(params, inv=LOCKED, px="0.40", q="0.20", room="5", rest=()):
    out = OPS.apply(res(place("UP", px, q)), book=BOOK, inventory=inv,
                    resting=list(rest), loss_room_usd=room, params=params,
                    op=OPS.OppParams(post_lock_mult=D("5")))
    return out["orders"][0]["qty"], out["opp_sizing"]["orders"][0]


def test_exposure_cap_binds_at_max_mult():
    p = C.Params(max_exposure_usd=D("0.30"),
                 straddle_max_unmatched_usd=D("5"),
                 straddle_max_window_loss_usd=D("5"))
    q, t = _cap_case(p)
    assert D("0.094") + q * D("0.40") <= D("0.30") and q < D("1.00")
    assert t["binding"] == "max_exposure"


def test_unmatched_cap_binds_at_max_mult():
    p = C.Params(max_exposure_usd=D("5"),
                 straddle_max_unmatched_usd=D("0.15"),
                 straddle_max_window_loss_usd=D("5"))
    rest = [{"id": "r", "side": "UP", "price": "0.40", "qty": "0.02",
             "age_s": 1}]
    q, t = _cap_case(p, rest=rest)
    i = C._read_inventory(LOCKED)                     # noqa: SLF001
    assert C._prospective_unmatched_usd(              # noqa: SLF001
        "UP", D("0.40"), q, i,
        [{"side": "UP", "price": D("0.40"), "qty": D("0.02")}]) <= D("0.15")
    assert t["binding"] == "unmatched_cap" and q > D("0.20")


def test_window_loss_cap_binds_at_max_mult():
    p = C.Params(max_exposure_usd=D("5"),
                 straddle_max_unmatched_usd=D("5"),
                 straddle_max_window_loss_usd=D("0.10"))
    q, t = _cap_case(p)
    i = C._read_inventory(LOCKED)                     # noqa: SLF001
    assert C.worst_case_loss_usd(i, [("UP", D("0.40"), q)]) <= D("0.10")
    assert t["binding"] == "window_loss_cap"


def test_loss_room_binds():
    q, t = _cap_case(CAMP, room="0.02")
    assert (q - D("0.20")) * D("0.40") <= D("0.02")


def test_never_taker():
    o = dict(place("DOWN", "0.15", "0.07"), post_only=False)
    out = run(res(o), inv=LOCKED, params=CAMP)
    assert out["orders"][0] is o and o["qty"] == D("0.07")
    assert out["opp_sizing"]["orders"][0]["why"] == "NOT_MAKER"
    rng = random.Random(9)
    for _ in range(200):
        side = rng.choice(["UP", "DOWN"])
        r = res(place(side, str(D(rng.randint(2, 95)) / 100), "0.05"))
        out = run(r, inv=LOCKED, params=CAMP, room="1")
        for a, b in zip(r["orders"], out["orders"]):
            assert b["post_only"] is True and b["price"] == a["price"]
            assert b["side"] == a["side"] and b["op"] == "PLACE"
        assert len(out["orders"]) == len(r["orders"])


def test_fuzz_post_lock_caps_hold():
    rng = random.Random(11)
    for _ in range(300):
        lq = D(rng.randint(1, 40)) / 100
        uq = lq + D(rng.randint(0, 20)) / 100
        inv = {"UP": {"qty": str(uq), "cost": str(uq * D(rng.randint(5, 90)) / 100)},
               "DOWN": {"qty": str(lq), "cost": str(lq * D(rng.randint(5, 90)) / 100)}}
        p = C.Params(max_exposure_usd=D(rng.randint(20, 300)) / 100,
                     straddle_max_unmatched_usd=D(rng.randint(1, 60)) / 100,
                     straddle_max_window_loss_usd=D(rng.randint(5, 80)) / 100)
        px = D(rng.randint(2, 95)) / 100
        q = D(rng.randint(1, 20)) / 100
        room = D(rng.randint(1, 100)) / 100
        out = OPS.apply(res(place("UP", str(px), str(q))), book=BOOK,
                        inventory=inv, resting=[], loss_room_usd=room,
                        params=p, op=OPS.OppParams(post_lock_mult=D("5")))
        nq = out["orders"][0]["qty"]
        assert q <= nq <= 5 * q
        if nq > q:
            i = C._read_inventory(inv)                  # noqa: SLF001
            assert i["UP"][1] + i["DOWN"][1] + px * nq <= p.max_exposure_usd
            assert C._prospective_unmatched_usd(        # noqa: SLF001
                "UP", px, nq, i, []) <= p.straddle_max_unmatched_usd
            assert C.worst_case_loss_usd(i, [("UP", px, nq)]) <= \
                p.straddle_max_window_loss_usd
            assert (nq - q) * px <= room


def test_alternate_arm_assignment_by_slot():
    env = {"L5_BTC5M_DYN_SIZE": "ALTERNATE"}
    # 07:25Z = slot 89 (odd) -> B; 07:40Z = slot 92 (even) -> A
    assert OPS.arm(89, env) == {"mode": "ALTERNATE", "arm": "B", "on": True,
                                "window_index": 89}
    assert OPS.arm(92, env)["arm"] == "A" and OPS.arm(92, env)["on"] is False
    assert OPS.arm(None, env)["why"] == "SLUG_UNPARSEABLE"
    assert OPS.arm(89, {"L5_BTC5M_DYN_SIZE": "ON"})["arm"] == "B"
    assert OPS.arm(89, {"L5_BTC5M_DYN_SIZE": ""})["mode"] == "OFF"


def test_decide_unset_is_byte_identical():
    """Flag unset -> Params.opp_sizing False -> `decide` output identical to
    the same call with the layer disabled, across random states."""
    rng = random.Random(3)
    for _ in range(60):
        bid = D(rng.randint(5, 90)) / 100
        book = {"bid": str(bid), "ask": str(bid + D("0.01")),
                "bid_shares": "200", "ask_shares": "200"}
        uq = D(rng.randint(0, 30)) / 100
        dq = D(rng.randint(0, 30)) / 100
        inv = {"UP": {"qty": str(uq), "cost": str(uq * bid)},
               "DOWN": {"qty": str(dq), "cost": str(dq * (1 - bid))}}
        kw = dict(book=book, t_in_window_s=rng.randint(5, 260),
                  inventory=inv, resting=[])
        a = C.decide(params=C.Params(), **kw)
        b = C.decide(params=C.Params(opp_sizing=False), **kw)
        assert json.dumps(a, default=str, sort_keys=True) == \
            json.dumps(b, default=str, sort_keys=True)
        assert "opp_sizing" not in a


# --- segmented per-class sizing (L5_BTC5M_SEG_SIZING) -----------------------
SEG = {"L5_BTC5M_SEG_SIZING": "ON"}


def _seg(order, inv, env=SEG, book=BOOK, params=CAMP, room="5", rest=()):
    out = OPS.apply(res(order), book=book, inventory=inv, resting=list(rest),
                    loss_room_usd=room, params=params, env=env)
    return out["orders"][0], out["opp_sizing"]["orders"][0]


def test_seg_config_parsing_fail_closed():
    assert OPS.seg_config({}) is None
    assert OPS.seg_config({"L5_BTC5M_SEG_SIZING": "off"}) is None
    c = OPS.seg_config(SEG)
    assert c["open"] == D("3") and c["ext_dir"] == D("1") \
        and c["ext_hedge"] == D("5") and c["ext_pre"] == D("1")
    e = dict(SEG, L5_BTC5M_SEG_SIZING_PARAMS="open=2,ext_dir=1,hedge_gap=0.02")
    assert OPS.seg_config(e)["open"] == D("2")
    for bad in ("open=9", "ext_dir=0.5", "foo=1", "open", "open=x",
                "hedge_gap=0.5"):
        assert OPS.seg_config(dict(SEG, L5_BTC5M_SEG_SIZING_PARAMS=bad)) is None


def test_seg_open_capped_by_dyn_open_gate():
    # DYN_OPEN off: SEG may not open larger than 1x
    o, t = _seg(place("UP", "0.40", "0.05", "STRADDLE_LEG"), {})
    assert o["qty"] == D("0.05") and t["seg_class"] == "open"
    assert t["open_gate"] == "OPEN_GATE_OFF" and t["why"] == "MULT_ONE"
    # DYN_OPEN on but 0.40 > max_px 0.20: gate refuses -> 1x
    o, t = _seg(place("UP", "0.40", "0.05", "STRADDLE_LEG"), {},
                env=dict(SEG, L5_BTC5M_DYN_OPEN="ON"))
    assert o["qty"] == D("0.05") and t["open_gate"] == "OPEN_NOT_CHEAP"


def test_seg_pre_lock_extend_stays_1x():
    o, t = _seg(place("UP", "0.30", "0.05", "ACCUMULATE"), INV)
    assert o["qty"] == D("0.05") and t["seg_class"] == "ext_pre"
    assert t["why"] == "MULT_ONE"


def test_seg_post_lock_directional_extend_stays_1x():
    # cheap DOWN at 0.11 with UP own bid 0.88: 0.99 > 0.96, no executable hedge
    book = {"bid": "0.88", "ask": "0.90", "bid_shares": "150", "ask_shares": "150"}
    o, t = _seg(place("DOWN", "0.11", "0.07", "ACCUMULATE"), LOCKED, book=book)
    assert t["seg_class"] == "ext_dir" and o["qty"] == D("0.07")


def test_seg_post_lock_hedgeable_extend_enlarged():
    # DOWN at 0.50 + UP own bid 0.40 = 0.90 <= 0.96 -> hedgeable pair cluster
    o, t = _seg(place("DOWN", "0.50", "0.05", "ACCUMULATE"), LOCKED)
    assert t["seg_class"] == "ext_hedge" and o["qty"] == D("0.25")
    e = dict(SEG, L5_BTC5M_SEG_SIZING_PARAMS="hedge_gap=0.07")
    o, t = _seg(place("DOWN", "0.50", "0.05", "ACCUMULATE"), LOCKED, env=e)
    assert t["seg_class"] == "ext_dir" and o["qty"] == D("0.05")


def test_seg_caps_still_bind():
    p = C.Params(max_exposure_usd=D("5"), straddle_max_unmatched_usd=D("0.05"),
                 straddle_max_window_loss_usd=D("5"))
    o, t = _seg(place("DOWN", "0.50", "0.05", "ACCUMULATE"), LOCKED, params=p)
    assert o["qty"] < D("0.25") and t["binding"] == "unmatched_cap"
    o, t = _seg(place("DOWN", "0.50", "0.05", "ACCUMULATE"), LOCKED,
                params=C.Params())
    assert o["qty"] == D("0.05") and t["why"] == "CAPS_NOT_CONFIGURED"


def test_seg_overrides_post_lock_and_base_clip():
    env = dict(SEG, L5_BTC5M_DYN_CLIP_USD="0.30", L5_BTC5M_DYN_OPEN="ON")
    book = {"bid": "0.88", "ask": "0.90", "bid_shares": "150", "ask_shares": "150"}
    o, t = _seg(place("DOWN", "0.11", "0.07", "ACCUMULATE"), LOCKED, env=env,
                book=book)
    assert o["qty"] == D("0.07") and t["seg_class"] == "ext_dir"


def test_seg_completion_path_unchanged():
    r = res(place("DOWN", "0.50", "0.05"))
    a = OPS.apply(r, book=BOOK, inventory=INV, resting=[], loss_room_usd="0.50",
                  params=P, env={})
    b = OPS.apply(r, book=BOOK, inventory=INV, resting=[], loss_room_usd="0.50",
                  params=P, env=SEG)
    assert a["orders"] == b["orders"]
    assert b["opp_sizing"]["orders"][0]["kind"] == "COMPLETE"


def test_seg_unset_byte_identical():
    for inv in ({}, INV, LOCKED):
        for o in (place("UP", "0.40", "0.05"), place("DOWN", "0.15", "0.07")):
            a = OPS.apply(res(dict(o)), book=BOOK, inventory=inv, resting=[],
                          loss_room_usd="5", params=CAMP, env={})
            b = OPS.apply(res(dict(o)), book=BOOK, inventory=inv, resting=[],
                          loss_room_usd="5", params=CAMP,
                          env={"L5_BTC5M_SEG_SIZING": "OFF"})
            assert json.dumps(a, default=str) == json.dumps(b, default=str)


def test_seg_alternate_needs_window_flag():
    env = {"L5_BTC5M_SEG_SIZING": "ALTERNATE"}
    book = {"bid": "0.88", "ask": "0.90", "bid_shares": "150", "ask_shares": "150"}
    # arm A window (flag False): uniform post-lock 5x applies
    o, t = _seg(place("DOWN", "0.11", "0.07", "ACCUMULATE"), LOCKED, env=env,
                book=book)
    assert o["qty"] == D("0.35") and t["why"] == "ENLARGED_POST_LOCK"
    # arm B window (executor sets seg_sizing): directional add stays 1x
    p = C.Params(**dict(vars(CAMP), seg_sizing=True))
    o, t = _seg(place("DOWN", "0.11", "0.07", "ACCUMULATE"), LOCKED, env=env,
                book=book, params=p)
    assert o["qty"] == D("0.07") and t["seg_class"] == "ext_dir"


def test_seg_arm_modes():
    assert OPS.seg_arm(3, {})["on"] is False
    assert OPS.seg_arm(4, {"L5_BTC5M_SEG_SIZING": "ON"})["on"] is True
    a = {"L5_BTC5M_SEG_SIZING": "ALTERNATE"}
    assert OPS.seg_arm(3, a)["on"] is True and OPS.seg_arm(4, a)["on"] is False
    assert OPS.seg_arm(None, a)["on"] is False
    bad = dict(a, L5_BTC5M_SEG_SIZING_PARAMS="open=99")
    assert OPS.seg_arm(3, bad) == {"mode": "ALTERNATE", "on": False,
                                   "why": "PARAMS_INVALID"}
