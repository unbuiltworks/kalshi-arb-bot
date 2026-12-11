"""Maker-execution A/B candidate (L5_BTC5M_MAKER_EXEC, default OFF):
default-off identity, deterministic stratified randomisation, post-only on
every placement, no duplicate exposure during a reprice, reprice refused
when the economics fail, and limits/sizing unchanged across arms.
Deterministic and offline; nothing here is venue evidence."""
from __future__ import annotations

import collections
import copy
import json
import random
import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_exec as MX
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    ARMED, MARKET, Rig, armed, clean_env, place, scripted)

FLAT = {"UP": {"qty": "0", "cost": "0"}, "DOWN": {"qty": "0", "cost": "0"}}
P = types.SimpleNamespace(straddle_min_ev_per_share=D("0"),
                          straddle_pair_ceiling=D("0.96"),
                          straddle_payoff_gate=False)
SLUG = "btc-updown-5m-2026-12-11-%02d%02dz"


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.delenv(MX.FLAG_ENV, raising=False)
    yield


def pl(side, px, qty="0.10", reason="STRADDLE_LEG", post_only=True):
    return C._place(side, D(px), D(qty), reason, post_only=post_only)


def dec(*orders):
    return {"action": "X", "why": "X", "orders": list(orders), "evaluation": {}}


def run(d, mode, *, cell=None, book=None, inv=FLAT, rest=(), p="0.60",
        room="0.50", params=P, state=None, monkeypatch=None):
    if cell is not None:
        monkeypatch.setattr(MX, "assign", lambda m, r, mo=None: {
            "A": cell[0], "B": cell[1]})
    return MX.apply(copy.deepcopy(d), market=SLUG % (12, 0),
                    book=book or {"bid": "0.50", "ask": "0.53"},
                    inventory=inv, resting=list(rest), p_up=p,
                    loss_room_usd=room, params=params,
                    state={} if state is None else state,
                    env={MX.FLAG_ENV: mode})


def places(d):
    return [o for o in d["orders"] if o["op"] == "PLACE"]


def cancels(d):
    return [o for o in d["orders"] if o["op"] == "CANCEL"]


# ------------------------------------------------------------ flag parsing
@pytest.mark.parametrize("raw,want", [
    (None, "OFF"), ("", "OFF"), ("off", "OFF"), (" OFF ", "OFF"),
    ("PLACEMENT", "PLACEMENT"), ("reprice", "REPRICE"),
    ("FACTORIAL", "FACTORIAL"), ("ON", "INVALID"), ("1", "INVALID")])
def test_flag_parsing(raw, want):
    assert MX.mode({} if raw is None else {MX.FLAG_ENV: raw}) == want


# ------------------------------------------------------ default-off identity
def test_off_returns_the_same_object_and_no_trace():
    d = dec(pl("UP", "0.48"))
    out, tr = MX.apply(d, market=SLUG % (12, 0), book={"bid": "0.5", "ask": "0.53"},
                       inventory=FLAT, resting=[], p_up="0.6",
                       loss_room_usd="0.5", params=P, state={}, env={})
    assert out is d and tr is None


def test_invalid_flag_changes_no_order(monkeypatch):
    d = dec(pl("UP", "0.48"))
    out, tr = run(d, "BOGUS")
    assert out == d and tr["mode"] == "INVALID"


def _scenario(rig, monkeypatch):
    """A real-controller sequence: open, fill, book moves, completion. Each
    run gets its own shared reservation and authorization ledger."""
    from src import l5_live_authorization as AUTH
    monkeypatch.setenv("L5_SHARED_RESERVATION", rig.path + ".resv.json")
    monkeypatch.setenv(AUTH.LEDGER_ENV, rig.path + ".auth.jsonl")
    reps = []
    for bid, ask, p in (("0.60", "0.62", "0.75"), ("0.61", "0.63", "0.75"),
                        ("0.63", "0.65", "0.78"), ("0.58", "0.60", "0.70")):
        reps.append(rig.ex.step(market=MARKET,
                                book={"bid": bid, "ask": ask, "age_s": 0.1},
                                t_in_window_s=30.0, p_up=p, p_source="TEST",
                                loss_room_usd="0.50"))
        rig.tick(5)
        if rig.venue.sent and len(reps) == 2:
            rig.venue.fill("v1")
    return json.dumps(reps, sort_keys=True, default=str), \
        json.dumps(rig.venue.sent, sort_keys=True, default=str), \
        list(rig.venue.cancelled)


def test_unset_flag_never_imports_or_calls_the_module(armed, tmp_path,
                                                      monkeypatch):
    calls = []
    monkeypatch.setattr(MX, "apply", lambda *a, **k: calls.append(1))
    a = _scenario(Rig(tmp_path / "a"), monkeypatch)
    assert calls == []
    assert '"maker_exec"' not in a[0]


def test_unset_and_off_are_byte_identical(armed, tmp_path, monkeypatch):
    a = _scenario(Rig(tmp_path / "a"), monkeypatch)
    monkeypatch.setenv(MX.FLAG_ENV, "OFF")
    b = _scenario(Rig(tmp_path / "b"), monkeypatch)
    strip = lambda s: s.replace(str(tmp_path / "b"), str(tmp_path / "a"))  # noqa: E731
    assert (strip(b[0]), strip(b[1]), b[2]) == a


def test_control_cell_everywhere_changes_no_venue_action(armed, tmp_path,
                                                         monkeypatch):
    """FACTORIAL with every role forced to CONTROL: venue actions identical
    to unset (only the trace is added)."""
    a = _scenario(Rig(tmp_path / "a"), monkeypatch)
    monkeypatch.setenv(MX.FLAG_ENV, "FACTORIAL")
    monkeypatch.setattr(MX, "assign", lambda m, r, mo=None: {
        "A": "CONTROL", "B": "CONTROL"})
    b = _scenario(Rig(tmp_path / "b"), monkeypatch)
    assert json.loads(b[1]) == json.loads(a[1]) and b[2] == a[2]
    assert '"maker_exec"' in b[0]


# ------------------------------------------------ deterministic randomisation
@pytest.mark.parametrize("mode", MX.MODES)
def test_assignment_is_a_pure_function_of_slug_role_mode(mode):
    for hh in range(24):
        for mm in range(0, 60, 5):
            for r in MX.ROLES:
                a = MX.assign(SLUG % (hh, mm), r, mode)
                assert a == MX.assign(SLUG % (hh, mm), r, mode)
                assert a == MX.assign("cpc-" + SLUG % (hh, mm), r, mode)


@pytest.mark.parametrize("mode", MX.MODES)
def test_every_block_is_exactly_balanced_per_role(mode):
    k = len(MX._cells(mode))
    for r in MX.ROLES:
        for block in range(288 // k):
            got = collections.Counter()
            for j in range(k):
                idx = block * k + j
                a = MX.assign(SLUG % (idx * 5 // 60, idx * 5 % 60), r, mode)
                got[(a["A"], a["B"])] += 1
            assert sorted(got) == sorted(MX._cells(mode)) and set(got.values()) == {1}


def test_factor_is_held_at_control_in_single_factor_modes():
    for idx in range(288):
        s = SLUG % (idx * 5 // 60, idx * 5 % 60)
        for r in MX.ROLES:
            assert MX.assign(s, r, "PLACEMENT")["B"] == "CONTROL"
            assert MX.assign(s, r, "REPRICE")["A"] == "CONTROL"


def test_roles_are_randomised_independently_and_not_alternating():
    seq = {r: [MX.assign(SLUG % (i * 5 // 60, i * 5 % 60), r, "PLACEMENT")["A"]
               for i in range(288)] for r in MX.ROLES}
    assert seq["OPEN"] != seq["EXTEND"] != seq["COMPLETE"]
    alt = ["CONTROL", "JOIN"] * 144
    assert seq["OPEN"] != alt and seq["OPEN"] != alt[::-1]


def test_unparseable_slug_is_control():
    for r in MX.ROLES:
        a = MX.assign("btc-updown-5m-garbage", r, "FACTORIAL")
        assert (a["A"], a["B"]) == ("CONTROL", "CONTROL")


def test_role_classification():
    z = (D(0), D(0))
    assert MX.role_of("UP", {"UP": z, "DOWN": z}) == "OPEN"
    inv = {"UP": (D(1), D("0.5")), "DOWN": z}
    assert MX.role_of("UP", inv) == "EXTEND"
    assert MX.role_of("DOWN", inv) == "COMPLETE"


# -------------------------------------------------------- factor A, placement
def test_join_raises_a_below_best_bid_to_the_touch(monkeypatch):
    out, tr = run(dec(pl("UP", "0.48")), "PLACEMENT", cell=("JOIN", "CONTROL"),
                  monkeypatch=monkeypatch)
    (o,) = places(out)
    assert o["price"] == D("0.50") and o["qty"] == D("0.10")
    assert o["post_only"] is True
    assert tr["orders"][0]["act"] == "JOIN_RAISED"


def test_control_keeps_the_controller_price(monkeypatch):
    d = dec(pl("UP", "0.48"))
    out, _ = run(d, "PLACEMENT", cell=("CONTROL", "CONTROL"),
                 monkeypatch=monkeypatch)
    assert out["orders"] == d["orders"]


def test_join_never_lowers_or_touches_an_order_already_at_or_above_bid(
        monkeypatch):
    for px in ("0.50", "0.51"):
        out, _ = run(dec(pl("UP", px)), "PLACEMENT", cell=("JOIN", "CONTROL"),
                     monkeypatch=monkeypatch)
        assert places(out)[0]["price"] == D(px)


def test_join_leaves_taker_and_sell_orders_alone(monkeypatch):
    d = dec(pl("UP", "0.48", post_only=False),
            dict(pl("DOWN", "0.40"), intent="SELL"))
    out, _ = run(d, "FACTORIAL", cell=("JOIN", "FAST"), monkeypatch=monkeypatch)
    assert out["orders"] == d["orders"]


@pytest.mark.parametrize("why,kw", [
    ("EDGE", dict(p="0.51")),                       # q - 0.50 - 0.019 <= 0
    ("PAIR_COST", dict(inv={"UP": {"qty": "0", "cost": "0"},
                            "DOWN": {"qty": "1", "cost": "0.47"}})),
    ("FLOOR", dict(room="0.01")),
    ("ROOM_UNREADABLE", dict(room=None)),
    ("PAIR_CEILING_UNSET", dict(
        inv={"UP": {"qty": "0", "cost": "0"}, "DOWN": {"qty": "1", "cost": "0.30"}},
        params=types.SimpleNamespace(straddle_min_ev_per_share=D(0),
                                     straddle_pair_ceiling=D(0),
                                     straddle_payoff_gate=False))),
])
def test_join_refused_when_economics_fail(monkeypatch, why, kw):
    d = dec(pl("UP", "0.48"))
    out, tr = run(d, "PLACEMENT", cell=("JOIN", "CONTROL"),
                  monkeypatch=monkeypatch, **kw)
    assert out["orders"] == d["orders"]
    assert tr["orders"][0]["act"] == "JOIN_REFUSED_ECON"
    assert tr["orders"][0]["why"] == why


def test_join_refused_by_the_payoff_gate(monkeypatch):
    monkeypatch.setattr(C, "payoff_admission", lambda *a: {"ok": False})
    p = types.SimpleNamespace(**dict(vars(P), straddle_payoff_gate=True))
    d = dec(pl("UP", "0.48"))
    out, tr = run(d, "PLACEMENT", cell=("JOIN", "CONTROL"), params=p,
                  monkeypatch=monkeypatch)
    assert out["orders"] == d["orders"] and tr["orders"][0]["why"] == "PAYOFF_GATE"


def test_unreadable_state_is_control(monkeypatch):
    d = dec(pl("UP", "0.48"))
    out, tr = run(d, "FACTORIAL", cell=("JOIN", "FAST"), p=None,
                  monkeypatch=monkeypatch)
    assert out["orders"] == d["orders"] and tr["why"] == "STATE_UNREADABLE_CONTROL"


# ---------------------------------------------- post-only on every placement
def test_every_emitted_place_is_post_only_below_the_own_ask(monkeypatch):
    rng = random.Random(7)
    for _ in range(3000):
        bid = D(rng.randint(2, 95)) / 100
        ask = bid + D(rng.randint(1, 4)) / 100
        if ask >= 1:
            continue
        side = rng.choice(("UP", "DOWN"))
        sbid, sask = MX.side_book(side, bid, ask)
        px = max(D("0.01"), sbid - D(rng.randint(0, 3)) / 100)
        rest = [{"id": "r%d" % i, "side": rng.choice(("UP", "DOWN")),
                 "price": str(max(D("0.01"), sbid - D(rng.randint(1, 5)) / 100)),
                 "qty": "0.10", "age_s": rng.random() * 60,
                 "reason": "STRADDLE_LEG"} for i in range(rng.randint(0, 2))]
        out, _ = run(dec(pl(side, str(px))), "FACTORIAL",
                     cell=(rng.choice(("JOIN", "CONTROL")),
                           rng.choice(("FAST", "CONTROL"))),
                     book={"bid": str(bid), "ask": str(ask)},
                     p=str(D(rng.randint(5, 95)) / 100), rest=rest,
                     room=str(D(rng.randint(0, 100)) / 100),
                     monkeypatch=monkeypatch)
        for o in places(out):
            s_bid, s_ask = MX.side_book(o["side"], bid, ask)
            assert o["post_only"] is True and o["price"] < s_ask
            assert o["qty"] == D("0.10")


# ------------------------------------------- factor B, reprice / no duplicate
def rest_row(side="UP", px="0.47", qty="0.10", age=10.0, cp=False,
             reason="STRADDLE_LEG", rid="o1"):
    return {"id": rid, "side": side, "price": px, "qty": qty, "age_s": age,
            "reason": reason, "cancel_pending": cp}


def test_fast_cancels_a_bid_the_book_moved_above_and_withholds_the_side(
        monkeypatch):
    st = {}
    d = dec(pl("UP", "0.48"), pl("DOWN", "0.40"))
    out, tr = run(d, "REPRICE", cell=("CONTROL", "FAST"), rest=[rest_row()],
                  state=st, monkeypatch=monkeypatch)
    assert cancels(out) == [{"op": "CANCEL", "id": "o1"}]
    assert [o["side"] for o in places(out)] == ["DOWN"]
    assert tr["reprice"][0]["act"] == "CANCEL_FOR_REPRICE"
    assert "o1" not in json.dumps(tr)                  # no ids in the trace
    # cancel still in flight: the order is still resting -> side withheld
    out2, tr2 = run(dec(pl("UP", "0.48")), "REPRICE", cell=("CONTROL", "FAST"),
                    rest=[rest_row(cp=True)], state=st, monkeypatch=monkeypatch)
    assert places(out2) == [] and cancels(out2) == []
    assert tr2["orders"][0]["act"] == "WITHHELD_CANCEL_IN_FLIGHT"
    # terminal: the controller's next UP place is the replacement, at the bid
    out3, tr3 = run(dec(pl("UP", "0.48")), "REPRICE", cell=("CONTROL", "FAST"),
                    rest=[], state=st, monkeypatch=monkeypatch)
    (o,) = places(out3)
    assert o["price"] == D("0.50") and o["qty"] == D("0.10")
    assert tr3["orders"][0]["act"] == "REPLACE_RAISED"


def test_fast_refused_when_economics_fail_keeps_the_order(monkeypatch):
    d = dec()
    out, tr = run(d, "REPRICE", cell=("CONTROL", "FAST"), rest=[rest_row()],
                  room="0.01", monkeypatch=monkeypatch)
    assert out["orders"] == [] and tr["reprice"][0]["act"] == "REFUSED_ECON"
    out, tr = run(d, "REPRICE", cell=("CONTROL", "FAST"), rest=[rest_row()],
                  p="0.505", monkeypatch=monkeypatch)
    assert out["orders"] == [] and tr["reprice"][0]["why"] == "EDGE"


def test_fast_never_touches_unknown_or_pending_or_at_touch_orders(monkeypatch):
    for r in (rest_row(reason=None), rest_row(reason="STRADDLE_RECOVERY"),
              rest_row(cp=True), rest_row(px="0.50")):
        out, _ = run(dec(), "REPRICE", cell=("CONTROL", "FAST"), rest=[r],
                     monkeypatch=monkeypatch)
        assert out["orders"] == []


def test_fast_respects_the_per_side_reprice_cap(monkeypatch):
    st = {}
    for i in range(MX.MAX_REPRICES_PER_SIDE + 2):
        out, tr = run(dec(), "REPRICE", cell=("CONTROL", "FAST"),
                      rest=[rest_row(rid="o%d" % i)], state=st,
                      monkeypatch=monkeypatch)
        run(dec(), "REPRICE", cell=("CONTROL", "FAST"), rest=[], state=st,
            monkeypatch=monkeypatch)
        st[SLUG % (12, 0)]["pending"].clear()
    assert tr["reprice"][0]["act"] == "CAP_REACHED" and cancels(out) == []


def test_control_reprice_cell_never_cancels(monkeypatch):
    out, _ = run(dec(), "REPRICE", cell=("CONTROL", "CONTROL"),
                 rest=[rest_row()], monkeypatch=monkeypatch)
    assert out["orders"] == []


# --------------------------------------- through the real executor and venue
def _step(rig, bid, ask, p="0.75"):
    return rig.ex.step(market=MARKET, book={"bid": bid, "ask": ask, "age_s": 0.1},
                       t_in_window_s=30.0, p_up=p, p_source="TEST",
                       loss_room_usd="0.50")


def _open_on_venue(venue, side):
    return [o for o, i in venue.by_oid.items() if i["side"] == side
            and o not in venue.full and o not in venue.retired]


def test_executor_reprice_never_holds_two_orders_on_a_side(armed, tmp_path,
                                                          monkeypatch):
    monkeypatch.setenv(MX.FLAG_ENV, "REPRICE")
    monkeypatch.setattr(MX, "assign", lambda m, r, mo=None: {
        "A": "CONTROL", "B": "FAST"})
    rig = Rig(tmp_path)
    _step(rig, "0.60", "0.62")
    assert len(rig.venue.sent) == 1
    first = rig.venue.sent[0]
    assert first["post_only"] is True
    rig.venue.lag["v1"] = 2                       # cancel not terminal at once
    seen_max = 0
    for _ in range(6):
        rig.tick(2)
        rep = _step(rig, "0.64", "0.66", "0.80")
        seen_max = max(seen_max, len(_open_on_venue(rig.venue, "UP")))
        for s in rig.venue.sent:
            assert s["post_only"] is True
    assert rig.venue.cancelled and rig.venue.cancelled[0][0] == "v1"
    assert seen_max <= 1
    # the replacement went out only after v1 was terminal, at the touch
    later = [s for s in rig.venue.sent[1:] if s["side"] == "UP"]
    if later:
        assert D(str(later[0]["price"])) <= D("0.64")
        #: quantity is the controller's own for the new state (its clip
        #: sizing); this layer never changes a quantity
    assert "maker_exec" in rep


def test_executor_join_keeps_quantity_and_limits(armed, tmp_path, monkeypatch):
    """Same decision in CONTROL and JOIN: same quantity, same order count;
    the live-order limit still refuses a second concurrent order."""
    out = {}
    for cell in ("CONTROL", "JOIN"):
        monkeypatch.setenv(MX.FLAG_ENV, "PLACEMENT")
        monkeypatch.setattr(MX, "assign", lambda m, r, mo=None, c=cell: {
            "A": c, "B": "CONTROL"})
        rig = Rig(tmp_path / cell)
        _step(rig, "0.60", "0.62")
        out[cell] = rig.venue.sent
    assert len(out["CONTROL"]) == len(out["JOIN"]) == 1
    assert out["CONTROL"][0]["qty"] == out["JOIN"][0]["qty"]
    assert D(str(out["CONTROL"][0]["price"])) == D("0.58")
    assert D(str(out["JOIN"][0]["price"])) == D("0.60")
    assert out["JOIN"][0]["post_only"] is True


def test_executor_live_order_limit_unchanged_under_the_flag(armed, tmp_path,
                                                           monkeypatch):
    monkeypatch.setenv(MX.FLAG_ENV, "FACTORIAL")
    monkeypatch.setattr(MX, "assign", lambda m, r, mo=None: {
        "A": "JOIN", "B": "FAST"})
    scripted(monkeypatch, place("UP", "0.58"), place("UP", "0.57"),
             place("DOWN", "0.36"))
    rig = Rig(tmp_path)
    base_limit = X.MAX_LIVE_ORDERS if hasattr(X, "MAX_LIVE_ORDERS") else None
    rep = _step(rig, "0.60", "0.62")
    assert len(rig.venue.sent) <= (base_limit or 1) or rep["refused"]
    assert all(s["post_only"] is True for s in rig.venue.sent)


def test_executor_module_error_fails_closed(armed, tmp_path, monkeypatch):
    monkeypatch.setenv(MX.FLAG_ENV, "FACTORIAL")

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(MX, "apply", boom)
    rig = Rig(tmp_path)
    rep = _step(rig, "0.60", "0.62")
    assert rig.venue.sent == []
    assert rep["maker_exec"]["why"] == "MAKER_EXEC_ERROR:RuntimeError"
