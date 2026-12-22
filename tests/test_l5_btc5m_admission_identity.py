"""Offline controls for the BTC5m admission evidence."""
from decimal import Decimal as D

import pytest

from tests import l5_btc5m_admission_check as A


def send(key, up=".5", dn=".6", side="UP", step=1):
    return dict(client_order_id=key, side=side, price=D(".40"), qty=D(".10"), step=step,
                inv_before={"UP": dict(qty=D(up), cost=D(".25")), "DOWN": dict(qty=D(dn), cost=D(".30"))})


def row(key):
    return dict(client_order_id=key, side="UP", price=".40", qty=".10", filled_qty=".05")


@pytest.mark.parametrize("reverse", [True, False])
def test_same_price_partial_fill_belongs_only_to_its_send(reverse):
    a, b = send("original"), send("replacement", up=".65")
    sends = [b, a] if reverse else [a, b]
    assert A._complement_fills(sends, {"replacement": row("replacement")}, set()) == set()
    assert A._complement_fills(sends, {"original": row("original")}, set()) == {"original"}
    assert not A._complement_fills(sends, {"original": dict(row("original"), filled_qty="0")}, set())


@pytest.mark.parametrize("bad", [dict(client_order_id="x"), dict(client_order_id=None),
                                 dict(filled_qty=".11"), dict(price=".39"), dict(qty=".06"),
                                 dict(side="DOWN"), dict(filled_qty="NaN"), dict(filled_qty="-.01")])
def test_unknown_or_conflicting_fill_cannot_be_credited(bad):
    with pytest.raises(ValueError):
        A._complement_fills([send("a")], {"a": dict(row("a"), **bad)}, set())


@pytest.mark.parametrize("ids", [["x", "x"], [None], [""], [" "], ["unexpected"]])
def test_missing_or_reused_local_identity(ids):
    with pytest.raises(ValueError):
        A._complement_fills([send(i) for i in ids], {"x": row("x")}, set())


def test_preloaded_fills_are_never_evidence_for_this_run():
    assert not A._complement_fills([], {"seed": row("seed")}, {"seed"})
    with pytest.raises(ValueError):
        A._complement_fills([send("seed")], {"seed": row("seed")}, {"seed"})


@pytest.mark.parametrize("first", ["UP", "DOWN"])
def test_open_requires_one_decision_even_if_threads_finish_out_of_order(first):
    other = "DOWN" if first == "UP" else "UP"
    a, b = send("a", "0", "0", first), send("b", "0", "0", other)
    assert A._two_opening_legs([a, b])
    assert not A._two_opening_legs([a, dict(b, step=2)])


def test_second_complement_does_not_prove_reaccumulation():
    k = "f_reaccumulate_after_rebalance"
    s = dict(send("b"), complement_filled_before=True)
    assert k not in A._classify([s], D(".5"))
    assert k in A._classify([s, send("c", ".6", ".6")], D(".5"))


@pytest.mark.parametrize("fault", ["refusals", "recovery_outcomes", "qty_match", "cost_match",
                                   "halted", "working_at_close", None])
def test_verdict_includes_rare_and_final_failures(monkeypatch, fault):
    r = dict(preflight="PASSED", maker_only=True, capabilities=dict.fromkeys(A.CAPS, 1),
             reconcile=dict(qty_match=True, cost_match=True), halted=False, working_at_close=0,
             refusals={}, recovery_outcomes={})
    if fault in ("refusals", "recovery_outcomes"):
        r[fault] = A._reasons(["OTHER_%d" % i for i in range(15)] * 3 + ["NO_CROSS:RESERVATION_ROOM"])
    elif fault in ("qty_match", "cost_match"):
        r["reconcile"][fault] = False
    elif fault:
        r[fault] = 1
    monkeypatch.setattr(A, "run_scenario", lambda *a, **kw: r)
    env = {"L5_BTC5M_CAMPAIGN_LOSS_HALT": '{"max_loss_usd":"0.70"}'}
    report = A.simulate_admission(env, {"case": []})
    assert report["ok"] is (fault is None)
    assert bool(report["reservation_refusals"]) is (fault in ("refusals", "recovery_outcomes"))


def test_evidence_uses_both_trace_branches_and_no_payloads():
    slots = {"rung_vetoes": [{"why": "ONE_RUNG", "client_order_id": "no-leak"}]}
    assert A._decision_counts([{"winwin_dyn": {"cheap_ladder": {"payoff_slots": slots}},
                                "winwin_set": {"profit_keep": {"changed": [{"why": "PROTECT"}]}}}]) == {
        "retention.PROTECT": 1, "rung.ONE_RUNG": 1}
