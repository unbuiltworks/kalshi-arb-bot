"""BTC5m hybrid shadow, END TO END through the real executor hook.

Every scenario drives `Btc5mExecutor.step` (src/l5_btc5m_execution.py) --
the one place the straddle controller decides per book update and per
fill -- against the scripted venue of tests/test_l5_btc5m_execution.py.
State (inventory, resting orders) is built by real placements and real
venue fills booked by the executor's own poll; the final step is the
decision under test and the record is read from `report["hybrid_shadow"]`.

The controller's decision is scripted ONLY to build state and to keep the
decision step from placing (so the record is judged on a known state); the
hook, adapter, engine, inventory, ledger and resting-order reads are all
real. `test_flag_unset_*` uses the REAL controller.
"""
from __future__ import annotations

import ast
import copy
import json
import socket
import urllib.request
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_hybrid_shadow as HY
from tests.test_l5_btc5m_execution import (          # noqa: F401
    ARMED, MARKET, T0, W_1200, W_1205, Rig, armed, authorize_5m, clean_env,
    place, rig, scripted,
)

FLAG = HY.FLAG_ENV


@pytest.fixture(autouse=True)
def _flag_clean(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.delenv("L5_BTC5M_TAKER_FEE_COEF_FLOOR", raising=False)


def book(bid, ask, bq="50", aq="50", **kw):
    b = {"bid": bid, "ask": ask, "age_s": 0.1}
    if bq is not None:
        b["bid_shares"] = bq
    if aq is not None:
        b["ask_shares"] = aq
    b.update(kw)
    return b


def step(rig, bk, p_up="0.50", t=60.0, loss_room="5"):
    return rig.ex.step(market=MARKET, book=bk, t_in_window_s=t, p_up=p_up,
                       p_source="TEST", loss_room_usd=loss_room)


def build(rig, mp, legs):
    """legs: (side, px, qty, fill) -> placed through the executor, then
    the venue fills the ones marked; the NEXT step's poll books them."""
    if not legs:
        return
    scripted(mp, *[place(s, px, q) for s, px, q, _f in legs])
    rep = step(rig, book("0.30", "0.70"), t=30.0)
    assert len(rep["placed"]) == len(legs), rep["refused"]
    for i, (_s, _px, _q, f) in enumerate(legs):
        if f:
            rig.venue.fill("v%d" % (i + 1), None if f is True else f)
    scripted(mp)                     # the decision step places nothing
    rig.tick()


def decide(rig, mp, legs, bk, p_up, **kw):
    mp.setenv(FLAG, "1")
    build(rig, mp, legs)
    rep = step(rig, bk, p_up=p_up, **kw)
    rec = rep["hybrid_shadow"]
    assert "error" not in rec, rec
    assert rec["shadow_only"] is True
    assert rep["placed"] == []       # the shadow never places
    json.dumps(rec)                  # loggable as is
    return rep, rec


def alt(rec, name):
    return next(a for a in rec["alternatives"] if a["alternative"] == name)


def every_class_has_a_reason(rec):
    ba = rec["btc_alternatives"]
    assert set(ba) == set(HY.CLASSES)
    for c, v in ba.items():
        assert v["rows"] or v["reason"], c
        for r in v["rows"]:
            assert r["admissible"] or r["rejection"], (c, r)


def hold_is_justified(rec):
    assert rec["chosen"] == "HOLD"
    assert rec["hold_why"] and all(rec["hold_why"].values())


# --------------------------------------------------------------- scenarios

@pytest.mark.parametrize("p_up,side,cls", [
    ("0.68", "ENTER_YES", "MAKER_INITIATION_UP"),
    ("0.32", "ENTER_NO", "MAKER_INITIATION_DOWN")])
def test_one_sided_maker_entry(rig, armed, monkeypatch, p_up, side, cls):
    rep, rec = decide(rig, monkeypatch, [], book("0.50", "0.52"), p_up)
    assert rec["cause"][0] == "book_update"
    assert rec["chosen"] == side and rec["chosen_btc"] == cls
    a = alt(rec, side)
    assert D(a["qty"]) == D("0.20")          # clip 0.10 USD / 0.49, 0.01 grid
    assert D(a["fee_gross_full"]) == 0       # maker: fee 0, no rebate
    assert D(a["reward_marginal"]) == 0 and a["reward_verified"] is False
    assert D(a["adverse_selection"]) > 0
    every_class_has_a_reason(rec)


def test_both_sided_open(rig, armed, monkeypatch):
    rep, rec = decide(rig, monkeypatch, [], book("0.40", "0.60"), "0.50")
    assert rec["chosen"] == "OPEN_PAIR"
    assert rec["chosen_btc"] == "BOTH_SIDED_OPEN"
    a = alt(rec, "OPEN_PAIR")
    # every subset of the two legs (one leg only included) bounds the floor
    assert a["scenarios"] == 4 and a["fill_model"] == "each leg independent"
    assert D(a["worst_case_settlement"]) == -D("0.40") * D("0.20")
    assert D(a["pair_price"]) == D("0.80")


def test_profitable_taker_completion_after_a_fill(rig, armed, monkeypatch):
    rep, rec = decide(rig, monkeypatch,
                      [("UP", "0.40", "2", True)],
                      book("0.50", "0.52"), "0.50")
    assert rec["cause"][0] == "fill" and rep["fills"]
    assert rec["chosen"] == "TAKER_COMPLETE"
    assert rec["chosen_btc"] == "TAKER_COMPLETION"
    a = alt(rec, "TAKER_COMPLETE")
    # DOWN ask = 1 - 0.50; fee 0.11 x 2 x 0.5 x 0.5 = 0.055 -> 0.06 (banker's)
    assert a["fills_full"] == [["0.50", "2.00"]]
    assert D(a["fee_gross_full"]) == D("0.06")
    assert D(a["floor_full"]) == D("2") - D("0.80") - D("1.00") - D("0.06")
    assert rec["inputs"]["fee_theta"]["value"] == "0.11"


def test_profitable_maker_completion(rig, armed, monkeypatch):
    rep, rec = decide(rig, monkeypatch,
                      [("UP", "0.40", "1", True), ("DOWN", "0.20", "1", False)],
                      book("0.30", "0.70"), "0.50")
    assert rec["chosen"] == "MAKER_COMPLETE"
    assert rec["chosen_btc"] == "MAKER_COMPLETION"
    assert rec["pending_orders"] == 1          # the resting DOWN leg
    a = alt(rec, "MAKER_COMPLETE")
    assert a["scenarios"] > 3                  # partial x pending subsets
    assert D(a["floor_full"]) > 0


def test_replenishment_counts_the_resting_leg(rig, armed, monkeypatch):
    rep, rec = decide(rig, monkeypatch,
                      [("UP", "0.40", "1", True), ("DOWN", "0.20", "1", False)],
                      book("0.30", "0.70"), "0.50")
    rows = rec["btc_alternatives"]["MAKER_REPLENISHMENT"]["rows"]
    assert {r["alternative"] for r in rows} >= {"GROW_ASYMMETRIC",
                                                 "ENTER_NO"}
    g = alt(rec, "GROW_ASYMMETRIC")
    # with the resting DOWN 1 counted as filled, UP is no longer long:
    # the tie goes to the lower bid, and every pending subset is a scenario
    assert g["scenarios"] == 4 and g["admissible"]


def test_lock_and_grow(rig, armed, monkeypatch):
    rep, rec = decide(rig, monkeypatch,
                      [("UP", "0.40", "2", True), ("DOWN", "0.45", "2", True)],
                      book("0.50", "0.52"), "0.30")
    assert rec["locked"] is True and D(rec["floor_now"]) == D("0.30")
    assert rec["chosen"] == "GROW_LOCKED"
    assert rec["chosen_btc"] == "LOCK_AND_GROW"
    g = alt(rec, "GROW_LOCKED")
    assert g["side"] == "NO" and D(g["worst_case_settlement"]) >= \
        D(rec["floor_now"]) - D("1.00")


def test_taker_initiation_is_considered_and_can_win(rig, armed, monkeypatch):
    rep, rec = decide(rig, monkeypatch, [], book("0.50", "0.52"), "0.95")
    assert rec["chosen"] == "TAKER_ENTER_YES"
    assert rec["chosen_btc"] == "TAKER_INITIATION"
    a = alt(rec, "TAKER_ENTER_YES")
    assert a["shadow_only_alternative"] is True
    # 0.11 x 0.20 x 0.52 x 0.48 = 0.00549 -> 0.01 (banker's, to the cent)
    assert D(a["fee_gross_full"]) == D("0.01")
    assert D(a["executable_depth"]) == D("50")
    # and it is still evaluated (rejected, with a reason) when unattractive
    _r, rec2 = decide(rig, monkeypatch, [], book("0.50", "0.52"), "0.51")
    t = alt(rec2, "TAKER_ENTER_YES")
    assert t["admissible"] is False and t["rejection"] == "ev_negative"


def test_same_side_accumulation(rig, armed, monkeypatch):
    rep, rec = decide(rig, monkeypatch, [("UP", "0.40", "0.20", True)],
                      book("0.50", "0.52"), "0.90")
    rows = rec["btc_alternatives"]["SAME_SIDE_ACCUMULATION"]["rows"]
    (r,) = [r for r in rows if r["alternative"] == "ENTER_YES"]
    assert r["admissible"] is True
    a = alt(rec, "ENTER_YES")
    assert D(a["score"]) > D(alt(rec, "HOLD")["score"])


def test_reduction_sell(rig, armed, monkeypatch):
    rep, rec = decide(rig, monkeypatch, [("UP", "0.40", "2", True)],
                      book("0.70", "0.72"), "0.30")
    s = alt(rec, "SELL")
    assert s["admissible"] and s["order_action"] == "SELL"
    assert rec["btc_alternatives"]["REDUCTION_SELL"]["rows"][0][
        "admissible"] is True
    # selling 2 UP at 0.70 (fee 0.11 x 2 x 0.21 = 0.0462 -> 0.05)
    assert D(s["fee_gross_full"]) == D("0.05")
    assert D(s["floor_full"]) == D("1.40") - D("0.80") - D("0.05")
    # it ties the economically identical completion and beats HOLD
    best = max(D(a["score"]) for a in rec["alternatives"] if a["admissible"])
    assert D(s["score"]) == best > D(alt(rec, "HOLD")["score"])
    assert rec["chosen"] in ("SELL", "TAKER_COMPLETE")


def test_unattractive_opportunity_is_an_economic_hold(rig, armed,
                                                      monkeypatch):
    rep, rec = decide(rig, monkeypatch, [], book("0.50", "0.52"), "0.51")
    hold_is_justified(rec)
    assert rec["hold_kind"] == "economic_or_risk"
    assert rec["chosen_btc"] == "HOLD"
    assert not any(str(v).startswith("missing_input")
                   for v in rec["hold_why"].values())
    every_class_has_a_reason(rec)


@pytest.mark.parametrize("bk,missing", [
    (book("0.50", "0.52", bq=None, aq=None), "depth"),
    (book("0.50", "0.52", age_s=99), "fresh_bbo")])
def test_missing_input_is_a_non_economic_hold(rig, armed, monkeypatch, bk,
                                              missing):
    rep, rec = decide(rig, monkeypatch, [], bk, "0.95")
    hold_is_justified(rec)
    assert rec["hold_kind"] == "missing_input"
    assert missing in rec["missing_inputs"]
    for a in rec["alternatives"][1:]:
        assert a["rejection"] == "missing_input:%s" % missing


def test_missing_time_to_close_and_loss_room_are_typed(rig, armed,
                                                       monkeypatch):
    rep, rec = decide(rig, monkeypatch, [], book("0.50", "0.52"), "0.95",
                      loss_room=None)
    assert rec["inputs"]["loss_room_usd"]["status"] == "missing"
    assert alt(rec, "HOLD")["admissible"]
    skipped = {s["alternative"]: s["rejection"]
               for s in rec["not_considered"]}
    assert skipped["ENTER_YES"] == "missing_input:loss_room"
    assert rec["hold_kind"] == "missing_input"
    rec2 = HY.evaluate_step(
        market=MARKET, book=book("0.50", "0.52"), t_in_window_s=None,
        inventory={"UP": {"qty": 0, "cost": 0}, "DOWN": {"qty": 0, "cost": 0}},
        resting=[], params=C.Params(), p_up="0.95", loss_room_usd="5")
    assert "time_to_close" in rec2["missing_inputs"]
    assert rec2["hold_kind"] == "missing_input"


def test_venue_fee_coefficient_on_the_book_wins_when_higher(rig, armed,
                                                            monkeypatch):
    rep, rec = decide(rig, monkeypatch, [], book(
        "0.50", "0.52", fee_coefficient="0.15"), "0.95")
    assert rec["inputs"]["fee_theta"] == {
        "status": "present", "value": "0.15",
        "source": "venue_feeCoefficient"}
    assert HY.fee_theta({"fee_coefficient": "0.095"}, {})["theta"] == \
        D("0.095")


# ---------------------------------------------------- safety and identity

def test_flag_unset_leaves_the_executor_byte_identical(tmp_path,
                                                       monkeypatch):
    """Two executors, the REAL controller, the same scripted venue history;
    one with the flag set. Orders sent, ledger and every report key except
    `hybrid_shadow` are identical; unset adds no key at all."""
    def run(sub, flag):
        # each run gets its OWN approval, claim ledger and shared
        # reservation, so the two histories start from the same state
        authorize_5m(monkeypatch, tmp_path / sub, now_fn=lambda: T0,
                     starts=(W_1200, W_1205))
        for k, v in ARMED.items():
            monkeypatch.setenv(k, v)
        monkeypatch.setenv("L5_SHARED_RESERVATION",
                           str(tmp_path / sub / "shared_reservation.json"))
        if flag:
            monkeypatch.setenv(FLAG, "1")
        else:
            monkeypatch.delenv(FLAG, raising=False)
        r = Rig(tmp_path / sub)
        reps = [r.step()]
        if r.venue.sent:
            r.venue.fill("v1")
        for i, (b, a, t) in enumerate([("0.60", "0.62", 31.0),
                                       ("0.55", "0.57", 60.0),
                                       ("0.40", "0.42", 120.0),
                                       ("0.45", "0.47", 280.0)]):
            r.tick()
            reps.append(r.step(bid=b, ask=a, t=t))
            if len(r.venue.sent) > 1 and i == 1:
                r.venue.fill("v%d" % len(r.venue.sent))
        return r, reps

    off, reps_off = run("off", False)
    on, reps_on = run("on", True)
    assert off.venue.sent and off.venue.sent == on.venue.sent
    assert off.disk() == on.disk()
    assert all("hybrid_shadow" not in r for r in reps_off)
    assert all("hybrid_shadow" in r for r in reps_on)
    stripped = [{k: v for k, v in r.items() if k != "hybrid_shadow"}
                for r in reps_on]
    assert json.dumps(stripped, default=str, sort_keys=True) == \
        json.dumps(reps_off, default=str, sort_keys=True)


def test_flag_unset_never_imports_or_calls_the_adapter(rig, armed,
                                                       monkeypatch):
    def boom(**_kw):
        raise AssertionError("called with the flag unset")
    monkeypatch.setattr(HY, "shadow_step", boom)
    rep = rig.step()
    assert "hybrid_shadow" not in rep
    assert HY.shadow_step is boom
    for v in ("0", "", "off"):
        assert HY.enabled({FLAG: v}) is False
    assert HY.enabled({}) is False and HY.enabled({FLAG: "1"}) is True


def test_an_adapter_crash_never_fails_the_step(rig, armed, monkeypatch):
    monkeypatch.setenv(FLAG, "1")

    def boom(**_kw):
        raise RuntimeError("x")
    monkeypatch.setattr(HY, "evaluate_step", boom)
    rep = rig.step()
    assert rep["hybrid_shadow"]["error"].startswith("RuntimeError")
    assert rep["action"] not in ("CONTROLLER_ERROR",)


def test_the_hook_makes_no_network_io(rig, armed, monkeypatch):
    def deny(*_a, **_k):
        raise AssertionError("network I/O from the shadow hook")
    monkeypatch.setattr(socket, "socket", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    monkeypatch.setattr(urllib.request, "urlopen", deny)
    try:
        import httpx
        monkeypatch.setattr(httpx.Client, "send", deny)
        monkeypatch.setattr(httpx.AsyncClient, "send", deny)
    except ImportError:                                    # pragma: no cover
        pass
    rep, rec = decide(rig, monkeypatch, [("UP", "0.40", "2", True)],
                      book("0.50", "0.52"), "0.50")
    assert rec["chosen"] == "TAKER_COMPLETE"
    # the pure entry point too
    HY.evaluate_step(market=MARKET, book=book("0.5", "0.52"),
                     t_in_window_s=10, inventory={}, resting=[],
                     params=C.Params(), p_up="0.5", loss_room_usd="5")


def test_adapter_and_engine_have_no_order_or_transport_path():
    root = Path(__file__).resolve().parents[1] / "src"
    for name in ("l5_btc5m_hybrid_shadow.py", "l5_hybrid_shadow.py"):
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        mods = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                mods |= {a.name for a in n.names}
            elif isinstance(n, ast.ImportFrom):
                mods.add(n.module or "")
                mods |= {"%s.%s" % (n.module, a.name) for a in n.names}
        srcmods = {m for m in mods if m.startswith("src.")}
        assert srcmods <= {"src.l5_hybrid_shadow", "src.pmus_l5_payoff",
                           "src.pmus_fill_markout"}, (name, srcmods)
        assert not mods & {"socket", "urllib", "urllib.request", "httpx",
                           "requests", "websockets"}, name


def test_the_image_ships_the_shadow_modules():
    df = (Path(__file__).resolve().parents[1] / "deploy" / "l5_btc5m_live"
          / "Dockerfile").read_text(encoding="utf-8")
    for m in ("l5_btc5m_hybrid_shadow", "l5_hybrid_shadow", "pmus_l5_payoff",
              "pmus_fees", "pmus_fill_markout"):
        assert "COPY src/%s.py src/%s.py" % (m, m) in df, m
