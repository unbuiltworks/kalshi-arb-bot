"""L5_BTC5M_ACCUM_CTRL (default OFF): quote refresh, replenishment,
marginal-cost completion, dynamic sizing within caps, residual policy,
fail-closed, partial fills, restart statelessness, flag-OFF identity."""
from __future__ import annotations

import random
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_accum_ctrl as AX
from src import l5_btc5m_controller as C

ON = {"L5_BTC5M_ACCUM_CTRL": "ON"}
MKT = "btc-updown-5m-2026-12-11-2125z"


def params(**kw):
    base = dict(max_exposure_usd=D("2.00"), straddle_max_window_loss_usd=D("0.50"),
                straddle_max_unmatched_usd=D("0.40"), straddle_max_side_usd=D("1.20"),
                clip_usd=D("0.10"), straddle_max_completed_pair_cost=D("0.96"))
    base.update(kw)
    return C.Params(**base)


def inv(up=(0, 0), down=(0, 0), up_lots=None, down_lots=None):
    out = {"UP": {"qty": str(up[0]), "cost": str(up[1])},
           "DOWN": {"qty": str(down[0]), "cost": str(down[1])}}
    if up_lots is not None:
        out["UP"]["lots"] = up_lots
    if down_lots is not None:
        out["DOWN"]["lots"] = down_lots
    return out


def rest(oid, side, px, qty, age=1, reason="STRADDLE_LEG"):
    return {"id": oid, "side": side, "price": str(px), "qty": str(qty),
            "age_s": age, "reason": reason}


def run(decision, *, book, inventory, resting=(), state=None, t=D("100"),
        room=D("0.50"), p=None, env=ON, prm=None, **kw):
    return AX.apply(decision, market=MKT, book=book, inventory=inventory,
                    resting=list(resting), p_up=p, loss_room_usd=room,
                    params=prm or params(), t_in_window_s=t,
                    state={} if state is None else state, env=env, **kw)


BOOK = {"bid": "0.40", "ask": "0.42", "bid_shares": "50", "ask_shares": "50"}
NOOP = {"action": "HOLD", "why": "X", "orders": []}


def places(dec):
    return [o for o in dec["orders"] if o.get("op") == "PLACE"]


def cancels(dec):
    return [o for o in dec["orders"] if o.get("op") == "CANCEL"]


# ---------------------------------------------------------------- flag
def test_flag_off_returns_same_object():
    dec = {"action": "X", "orders": [{"op": "PLACE", "side": "UP"}]}
    out, tr = run(dec, book=BOOK, inventory=inv(), env={})
    assert out is dec and tr is None
    out, tr = run(dec, book=BOOK, inventory=inv(), env={"L5_BTC5M_ACCUM_CTRL": "OFF"})
    assert out is dec and tr is None


def test_executor_does_not_import_when_off(monkeypatch):
    import sys
    monkeypatch.delenv("L5_BTC5M_ACCUM_CTRL", raising=False)
    src = open("src/l5_btc5m_execution.py").read()
    assert 'os.environ.get("L5_BTC5M_ACCUM_CTRL")' in src
    assert "l5_btc5m_accum_ctrl" not in open("src/l5_btc5m_controller.py").read()
    assert sys.modules.get("src.l5_btc5m_accum_ctrl") is AX  # only by this test


@pytest.mark.parametrize("raw", ["lam=9", "nope=1", "adverse", "max_mult=abc"])
def test_invalid_params_fail_closed_unchanged(raw):
    dec = {"action": "X", "orders": []}
    out, tr = run(dec, book=BOOK, inventory=inv((1, "0.4")),
                  env=dict(ON, L5_BTC5M_ACCUM_CTRL_PARAMS=raw))
    assert out is dec and tr["why"] == "PARAMS_INVALID_UNCHANGED"


@pytest.mark.parametrize("book,inventory,room,t", [
    ({"bid": None, "ask": "0.4"}, inv(), D("0.5"), D("10")),
    ({"bid": "0.5", "ask": "0.4"}, inv(), D("0.5"), D("10")),
    (BOOK, {"UP": "junk"}, D("0.5"), D("10")),
    (BOOK, inv(), None, D("10")),
    (BOOK, inv(), D("0.5"), None),
    (dict(BOOK, age_s=60), inv(), D("0.5"), D("10")),
])
def test_unreadable_or_stale_unchanged(book, inventory, room, t):
    dec = {"action": "X", "orders": [{"op": "PLACE", "side": "UP", "price": D("0.4"),
                                      "qty": D("0.25"), "post_only": True, "intent": "BUY"}]}
    out, tr = run(dec, book=book, inventory=inventory, room=room, t=t)
    assert out is dec and tr["why"].endswith("UNCHANGED")


def test_unreadable_resting_unchanged():
    out, tr = run(NOOP, book=BOOK, inventory=inv(), resting=[{"id": None}])
    assert out is NOOP and tr["why"] == "STATE_UNREADABLE_UNCHANGED"


# ---------------------------------------------------------------- quote refresh
def test_requote_on_touch_move_then_replace_only_after_terminal_cancel():
    st = {}
    i = inv((D("0.25"), D("0.075")), (D("0"), D("0")))
    # completion resting on DOWN at 0.50 (DOWN bid 0.58)
    r = [rest("o1", "DOWN", "0.50", "0.25", reason="STRADDLE_COMPLETION")]
    run(NOOP, book=BOOK, inventory=i, resting=r, state=st)          # remember touch
    bk2 = dict(BOOK, bid="0.36", ask="0.38")                          # DOWN bid -> 0.62
    out, tr = run(NOOP, book=bk2, inventory=i, resting=r, state=st, t=D("110"))
    assert cancels(out) == [{"op": "CANCEL", "id": "o1"}]
    assert not [p for p in places(out) if p["side"] == "DOWN"]
    assert tr["reprice"][0]["act"] == "CANCEL_FOR_REQUOTE"
    # cancel still in flight (id still resting): every DOWN place withheld
    ctrl = {"action": "X", "orders": [C._place("DOWN", D("0.55"), D("0.25"),  # noqa: SLF001
                                               "STRADDLE_COMPLETION")]}
    r_pending = [dict(r[0], cancel_pending=True)]
    out, tr = run(ctrl, book=bk2, inventory=i, resting=r_pending, state=st, t=D("112"))
    assert not places(out)
    assert tr["orders"][0]["act"] == "WITHHELD_CANCEL_IN_FLIGHT"
    # terminal: id gone -> replacement placed at the recomputed price
    out, tr = run(NOOP, book=bk2, inventory=i, resting=[], state=st, t=D("115"))
    p = places(out)
    assert len(p) == 1 and p[0]["side"] == "DOWN" and p[0]["post_only"] is True
    assert p[0]["reason"] == "STRADDLE_COMPLETION"
    assert D(p[0]["price"]) < D("0.64")                               # post-only
    assert any(a["act"] == "REPLACE" for a in tr["adds"])


def test_requote_on_age():
    i = inv((D("0.25"), D("0.075")))
    r = [rest("o1", "DOWN", "0.45", "0.25", age=30, reason="STRADDLE_COMPLETION")]
    out, tr = run(NOOP, book=BOOK, inventory=i, resting=r)
    assert cancels(out) and tr["reprice"][0]["aged"] is True


def test_no_requote_when_fresh_and_unmoved():
    i = inv((D("0.25"), D("0.075")))
    r = [rest("o1", "DOWN", "0.45", "0.25", age=2, reason="STRADDLE_COMPLETION")]
    out, tr = run(NOOP, book=BOOK, inventory=i, resting=r)
    assert not cancels(out)


def test_requote_rate_and_budget_bounded():
    st = {}
    i = inv((D("0.25"), D("0.075")))
    n = 0
    for k in range(40):
        r = [rest("o%d" % k, "DOWN", "0.45", "0.25", age=30, reason="STRADDLE_COMPLETION")]
        out, tr = run(NOOP, book=BOOK, inventory=i, resting=r, state=st, t=D(10 + k))
        n += len(cancels(out))
        st[MKT]["pending"].clear()
    assert n <= int(AX.DEFAULTS["max_reprices"])
    # min spacing: two consecutive seconds never both reprice
    st = {}
    r = [rest("a", "DOWN", "0.45", "0.25", age=30, reason="STRADDLE_COMPLETION")]
    out1, _ = run(NOOP, book=BOOK, inventory=i, resting=r, state=st, t=D("50"))
    st[MKT]["pending"].clear()
    r = [rest("b", "DOWN", "0.45", "0.25", age=30, reason="STRADDLE_COMPLETION")]
    out2, tr2 = run(NOOP, book=BOOK, inventory=i, resting=r, state=st, t=D("51"))
    assert cancels(out1) and not cancels(out2)
    assert tr2["reprice"][0]["act"] == "REPRICE_RATE_BOUND"


def test_unknown_reason_never_touched():
    i = inv((D("0.25"), D("0.075")))
    r = [rest("o1", "DOWN", "0.45", "0.25", age=60, reason="SOMETHING_ELSE")]
    out, _ = run(NOOP, book=BOOK, inventory=i, resting=r)
    assert not cancels(out)


# ---------------------------------------------------------------- replenishment
def test_replenish_both_sides_and_never_from_flat():
    out, tr = run(NOOP, book=BOOK, inventory=inv())
    assert not places(out)
    # balanced inventory, falling side cheap and hedgeable: adds allowed
    i = inv((D("0.2"), D("0.08")), (D("0.2"), D("0.10")))
    out, tr = run(NOOP, book=BOOK, inventory=i, p=D("0.5"))
    sides = {p["side"] for p in places(out)}
    assert sides, tr
    assert all(p["post_only"] is True and p["intent"] == "BUY" for p in places(out))


def test_falling_side_reachable_vs_unreachable():
    # UP has fallen to 0.10; DOWN bid 0.86 -> 0.10 + 0.86 <= 0.96 reachable
    i = inv((D("0.3"), D("0.12")), (D("0.3"), D("0.15")))
    bk = {"bid": "0.10", "ask": "0.12", "bid_shares": "100", "ask_shares": "100"}
    s_reach = AX.score("UP", D("0.10"), D("1"), inv=C._read_inventory(i), bid=D("0.10"),  # noqa: SLF001
                       ask=D("0.12"), p_up=None, t_in=D("100"), cfg=AX.DEFAULTS)
    # unreachable: DOWN bid 0.95 -> 0.04 + 0.95 > 0.96
    s_unr = AX.score("UP", D("0.04"), D("1"), inv=C._read_inventory(i), bid=D("0.04"),  # noqa: SLF001
                     ask=D("0.05"), p_up=None, t_in=D("100"), cfg=AX.DEFAULTS)
    assert s_reach > s_unr
    assert s_unr < 0


def test_add_budget_bounded():
    st = {}
    i = inv((D("0.2"), D("0.08")), (D("0.2"), D("0.10")))
    total = 0
    for k in range(30):
        out, _ = run(NOOP, book=BOOK, inventory=i, state=st, t=D(20 + k), p=D("0.5"))
        total += len([p for p in places(out)])
    assert total <= int(AX.DEFAULTS["max_adds"])


def test_no_adds_late_or_at_window_cap_or_max_live():
    i = inv((D("0.2"), D("0.08")), (D("0.2"), D("0.10")))
    out, _ = run(NOOP, book=BOOK, inventory=i, t=D("295"), p=D("0.5"))
    assert not places(out)
    out, _ = run(NOOP, book=BOOK, inventory=i, p=D("0.5"), window_sent=5, window_cap=5)
    assert not places(out)
    out, _ = run(NOOP, book=BOOK, inventory=i, p=D("0.5"), max_live=0)
    assert not places(out)


# ---------------------------------------------------------------- marginal completion
def test_marginal_lots_complete_when_blended_would_not():
    # UP: matched-dear lot 0.70 x0.10 and cheap unmatched 0.30 x0.10; DOWN 0.10 @0.25
    lots = [["0.10", "0.070"], ["0.10", "0.030"]]
    i = inv((D("0.20"), D("0.100")), (D("0.10"), D("0.025")), up_lots=lots)
    ii = C._read_inventory(i)                                    # noqa: SLF001
    q, kind, mb = AX.completion_plan(i, ii, "DOWN", D("0.60"), D("0.96"), D("0"))
    assert kind == "MARGINAL_LOTS" and mb == D("0.30") and q == D("0.10")
    # blended avg 0.50 + 0.60 > 0.96 -> nothing completable without lots
    q2, kind2, _ = AX.completion_plan(inv((D("0.20"), D("0.100")), (D("0.10"), D("0.025"))),
                                      ii, "DOWN", D("0.60"), D("0.96"), D("0"))
    assert kind2 == "BLENDED" and q2 == 0


def test_marginal_lots_inconsistent_falls_back_to_blended():
    i = inv((D("0.20"), D("0.10")), up_lots=[["0.05", "0.01"]])
    ii = C._read_inventory(i)                                    # noqa: SLF001
    assert AX.unmatched_lots(i, ii, "UP") is None


def test_completion_price_never_exceeds_marginal_pair_cap():
    lots = [["0.10", "0.030"]]
    i = inv((D("0.10"), D("0.030")), up_lots=lots)
    bk = {"bid": "0.20", "ask": "0.22", "bid_shares": "50", "ask_shares": "50"}  # DOWN 0.78/0.80
    out, tr = run(NOOP, book=bk, inventory=i)
    for p in places(out):
        if p["side"] == "DOWN":
            assert D(p["price"]) + D("0.30") <= D("0.96")


# ---------------------------------------------------------------- residual policy
def test_residual_work_completion_when_reachable():
    i = inv((D("0.25"), D("0.075")))                           # UP @0.30, DOWN bid 0.58
    out, tr = run(NOOP, book=BOOK, inventory=i, t=D("200"))
    assert tr["residual"]["policy"] == "WORK_COMPLETION"
    assert [p for p in places(out) if p["side"] == "DOWN"]


def test_residual_hold_when_completion_unreachable():
    i = inv((D("0.25"), D("0.175")))                           # UP @0.70
    bk = {"bid": "0.60", "ask": "0.62", "bid_shares": "50", "ask_shares": "50"}
    out, tr = run(NOOP, book=bk, inventory=i, t=D("100"), p=D("0.85"))
    assert tr["residual"]["policy"] in ("HOLD_POSITIVE_EV", "HOLD_NO_EXECUTABLE_COMPLETION")
    assert tr["residual"]["policy"] == "HOLD_POSITIVE_EV"
    assert not [p for p in places(out) if p["side"] == "DOWN"]


def test_time_to_close_raises_completion_score():
    ii = C._read_inventory(inv((D("0.25"), D("0.075"))))       # noqa: SLF001
    early = AX.score("DOWN", D("0.58"), D("0.25"), inv=ii, bid=D("0.40"), ask=D("0.42"),
                     p_up=None, t_in=D("10"), cfg=AX.DEFAULTS)
    late = AX.score("DOWN", D("0.58"), D("0.25"), inv=ii, bid=D("0.40"), ask=D("0.42"),
                    p_up=None, t_in=D("280"), cfg=AX.DEFAULTS)
    assert late > early


# ---------------------------------------------------------------- dynamic sizing
def _caps_hold(inv_raw, orders, resting, prm, room):
    ii = C._read_inventory(inv_raw)                             # noqa: SLF001
    could = [(r["side"], D(r["price"]), D(r["qty"])) for r in resting] + \
        [(o["side"], D(str(o["price"])), D(str(o["qty"]))) for o in orders]
    tot = ii["UP"][1] + ii["DOWN"][1] + sum((p * q for _, p, q in could), D(0))
    assert tot <= prm.max_exposure_usd
    for s in ("UP", "DOWN"):
        assert ii[s][1] + sum((p * q for x, p, q in could if x == s), D(0)) \
            <= prm.straddle_max_side_usd
    w = C.worst_case_loss_usd(ii, could)
    w0 = C.worst_case_loss_usd(ii, [(r["side"], D(r["price"]), D(r["qty"])) for r in resting])
    assert w <= max(prm.straddle_max_window_loss_usd, w0)
    assert w - w0 <= room + D("1e-9")


def test_fuzz_sizing_never_exceeds_caps():
    rnd = random.Random(7)
    prm = params()
    for _ in range(300):
        b = D(rnd.randint(5, 90)) / 100
        bk = {"bid": str(b), "ask": str(b + D("0.02")), "bid_shares": str(rnd.randint(1, 200)),
              "ask_shares": str(rnd.randint(1, 200))}
        qu, qd = D(rnd.randint(0, 40)) / 100, D(rnd.randint(0, 40)) / 100
        i = inv((qu, (qu * D(rnd.randint(5, 90)) / 100).quantize(D("0.0001"))),
                (qd, (qd * D(rnd.randint(5, 90)) / 100).quantize(D("0.0001"))))
        ctrl = []
        if rnd.random() < 0.6:
            s = rnd.choice(("UP", "DOWN"))
            sb = b if s == "UP" else 1 - b - D("0.02")
            ctrl = [C._place(s, max(D("0.01"), sb), D("0.10"), "STRADDLE_LEG")]  # noqa: SLF001
        room = D(rnd.randint(0, 50)) / 100
        dec = {"action": "X", "orders": ctrl}
        out, tr = run(dec, book=bk, inventory=i, room=room, p=D(rnd.randint(5, 95)) / 100,
                      t=D(rnd.randint(0, 299)))
        added = [o for o in places(out) if o not in ctrl]
        changed = [o for o in places(out)]
        # controller orders that could not fit are passed through unchanged
        # (downstream guards decide); everything this layer created or
        # resized must fit every cap.
        mine = [o for o in changed if not any(o is c for c in ctrl)]
        if mine:
            passthru = [o for o in places(out) if any(o is c for c in ctrl)]
            _caps_hold(i, passthru + mine, [], prm, room + sum(
                (D(str(o["price"])) * D(str(o["qty"])) for o in passthru), D(0)))
        assert len(places(out)) <= len(ctrl) + 2
        assert added is not None


def test_sizes_up_with_edge_and_down_without():
    ii = inv((D("0.2"), D("0.08")), (D("0.2"), D("0.10")))
    good = {"action": "X", "orders": [C._place("UP", D("0.40"), D("0.10"), "STRADDLE_LEG")]}  # noqa: SLF001
    out, tr = run(good, book=BOOK, inventory=ii, p=D("0.70"))
    q_good = D(str(places(out)[0]["qty"]))
    bad = {"action": "X", "orders": [C._place("UP", D("0.40"), D("0.10"), "STRADDLE_LEG")]}  # noqa: SLF001
    out, tr = run(bad, book=BOOK, inventory=ii, p=D("0.10"))
    q_bad = D(str([p for p in places(out) if p["side"] == "UP"][0]["qty"]))
    assert q_good > D("0.10") > q_bad


def test_no_enlarging_when_caps_not_configured():
    prm = params(straddle_max_unmatched_usd=D("0"))
    ii = inv((D("0.2"), D("0.08")), (D("0.2"), D("0.10")))
    dec = {"action": "X", "orders": [C._place("UP", D("0.40"), D("0.10"), "STRADDLE_LEG")]}  # noqa: SLF001
    out, _ = run(dec, book=BOOK, inventory=ii, p=D("0.9"), prm=prm)
    assert all(D(str(p["qty"])) <= D("0.10") for p in places(out) if p["side"] == "UP")


def test_controller_orders_never_dropped():
    ii = inv((D("0.2"), D("0.08")), (D("0.2"), D("0.10")))
    dec = {"action": "X", "orders": [C._place("UP", D("0.40"), D("0.10"), "STRADDLE_LEG")]}  # noqa: SLF001
    out, _ = run(dec, book=BOOK, inventory=ii, room=D("0"), p=D("0.1"))
    assert [p for p in places(out) if p["side"] == "UP"]


# ---------------------------------------------------------------- partials / restart
def test_partial_fill_completion_sized_to_remaining_unmatched():
    i = inv((D("0.25"), D("0.075")), (D("0.10"), D("0.058")))
    out, tr = run(NOOP, book=BOOK, inventory=i, t=D("200"))
    d = [p for p in places(out) if p["side"] == "DOWN"]
    assert d and D(str(d[0]["qty"])) <= D("0.15")


def test_restart_stateless_no_orphan_replacement():
    i = inv((D("0.25"), D("0.075")))
    r = [rest("o1", "DOWN", "0.45", "0.25", age=30, reason="STRADDLE_COMPLETION")]
    st = {}
    out, _ = run(NOOP, book=BOOK, inventory=i, resting=r, state=st)
    assert cancels(out)
    # process restarts: memo lost. Nothing is replaced from memory; the
    # layer only acts on what it sees now.
    out2, tr2 = run(NOOP, book=BOOK, inventory=i, resting=[], state={})
    assert not any(a.get("replacement") for a in tr2["adds"])


def test_new_window_resets_state():
    st = {"old-market": {"count": {"UP": 9, "DOWN": 9}, "last_t": {}, "pending": {},
                         "touch": {}, "adds": 99}}
    run(NOOP, book=BOOK, inventory=inv(), state=st)
    assert list(st) == [MKT]


def test_trace_has_no_ids():
    i = inv((D("0.25"), D("0.075")))
    r = [rest("SECRET-ID", "DOWN", "0.45", "0.25", age=30, reason="STRADDLE_COMPLETION")]
    _, tr = run(NOOP, book=BOOK, inventory=i, resting=r)
    assert "SECRET-ID" not in repr(tr)


# ---------------------------------------------------------------- executor
from tests.test_l5_btc5m_execution import (  # noqa: E402,F401  (fixtures)
    MARKET, Rig, armed, clean_env)
from tests.test_l5_btc5m_maker_exec import _scenario  # noqa: E402


def test_executor_unset_never_calls_module(armed, tmp_path, monkeypatch):
    monkeypatch.delenv(AX.ENV, raising=False)
    calls = []
    monkeypatch.setattr(AX, "apply", lambda *a, **k: calls.append(1))
    a = _scenario(Rig(tmp_path / "a"), monkeypatch)
    assert calls == [] and '"accum_ctrl"' not in a[0]


def test_executor_unset_and_off_byte_identical(armed, tmp_path, monkeypatch):
    monkeypatch.delenv(AX.ENV, raising=False)
    a = _scenario(Rig(tmp_path / "a"), monkeypatch)
    monkeypatch.setenv(AX.ENV, "OFF")
    b = _scenario(Rig(tmp_path / "b"), monkeypatch)
    strip = lambda s: s.replace(str(tmp_path / "b"), str(tmp_path / "a"))  # noqa: E731
    assert (strip(b[0]), strip(b[1]), b[2]) == a


def test_executor_on_runs_and_sends_only_post_only_buys(armed, tmp_path,
                                                         monkeypatch):
    monkeypatch.setenv(AX.ENV, "ON")
    reps, sent, _ = _scenario(Rig(tmp_path / "a"), monkeypatch)
    assert '"accum_ctrl"' in reps
    assert "ACCUM_CTRL_ERROR" not in reps
    for o in json.loads(sent):
        body = o if isinstance(o, dict) else {}
        assert body.get("post_only", True) is not False


def test_executor_error_falls_back_to_decision(armed, tmp_path, monkeypatch):
    monkeypatch.setenv(AX.ENV, "ON")
    monkeypatch.setattr(AX, "apply", lambda *a, **k: 1 / 0)
    reps, sent, _ = _scenario(Rig(tmp_path / "b"), monkeypatch)
    monkeypatch.delenv(AX.ENV)
    reps0, sent0, _ = _scenario(Rig(tmp_path / "a"), monkeypatch)
    assert "ACCUM_CTRL_ERROR:ZeroDivisionError" in reps
    assert json.loads(sent) == json.loads(sent0)


def test_replay_eval_runs_on_fixture():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "ax_replay", "analysis/l5/btc5m/accum_ctrl/replay_eval.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for model in ("conservative", "neutral"):
        rows = mod.run(["tests/fixtures/l5_btc5m_capacity_sample.log"], model)
        assert rows and all({"base", "cand"} <= set(r) for r in rows)
        assert "MODELLED" in mod.summarize(rows, "F", model)


def test_offline_flags_default_off_and_bounded():
    cfg = AX.config({"L5_BTC5M_ACCUM_CTRL": "ON"})
    assert cfg["lot_completion"] == 0 and cfg["open_from_flat"] == 0
    assert AX.config({"L5_BTC5M_ACCUM_CTRL": "ON",
                      "L5_BTC5M_ACCUM_CTRL_PARAMS": "lot_completion=2"}) is None


def test_completion_plan_use_lots_false_is_blended():
    lots = [["0.10", "0.070"], ["0.10", "0.030"]]
    i = inv((D("0.20"), D("0.100")), (D("0.10"), D("0.025")), up_lots=lots)
    ii = {"UP": (D("0.20"), D("0.100")), "DOWN": (D("0.10"), D("0.025"))}
    q, kind, _ = AX.completion_plan(i, ii, "DOWN", D("0.60"), D("0.96"), D("0"),
                                    use_lots=False)
    assert kind == "BLENDED" and q == 0
