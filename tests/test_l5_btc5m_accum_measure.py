"""MEASUREMENT MODE of the accumulation admission logic.

  L5_BTC5M_WW_PAYOFF_SLOTS  = MEASURE | MEASURE:{json}   the live orders are EXACTLY the switch-off ones; the
                              step trace (cheap_ladder.payoff_slots_measure) records what the rule would have
                              admitted / refused / restored, only where it differs, rate-limited, no order id
  L5_BTC5M_WW_FILL_REASSESS = MEASURE                    never re-enters; the step line says when it would have

Simulated venue (the accumulation candidate's recorded-opening fixtures and the scripted reversal window of
tests/test_l5_btc5m_accum_e2e): mechanism evidence only.
"""
from __future__ import annotations

import json
import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_accum_e2e as E
from tests import test_l5_btc5m_cheap_ladder as L
from tests import test_l5_btc5m_integrated_prod as IP
from tests import test_l5_btc5m_lot_complement as LC
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401  (autouse fixture)

UP, DOWN = "UP", "DOWN"
PS, FR = WW.PAYOFF_SLOTS_ENV, X.FILL_REASSESS_ENV
MEASURE = {PS: "MEASURE", FR: "MEASURE"}
SCRIPTS = {"reversal": (E.REVERSAL, E.TWO_RUNGS),
           "reversal_partials": (E.REVERSAL, E.TWO_RUNGS + [(150.0, DOWN, "0.10"), (170.0, DOWN)]),
           "two_reversals": (E.REVERSAL + [(180.0, "0.3000", "0.3200")],
                             E.TWO_RUNGS + [(150.0, DOWN), (165.0, DOWN)]),
           "no_reversal": (E.NO_REVERSAL, E.TWO_RUNGS)}


def run(tmp_path, mp, env, script="reversal", loop=False, setup=None):
    rows, fills = SCRIPTS[script]
    with mp.context() as m:
        m.setitem(E.MODES, "M", dict(env))
        return E.run(tmp_path, m, "M", fills, rows=rows, loop=loop, setup=setup)


def records(sim):
    out = []
    for s in IP.steps(sim):
        r = ((s.get("winwin_dyn") or {}).get("cheap_ladder") or {}).get("payoff_slots_measure")
        if r:
            out.append((s["t_in_window_s"], r))
    return out


# ---------------------------------------------------------------- the values
def test_measure_values_parse_and_never_enable_the_live_rule():
    live = lambda v: WW.payoff_slots_config({PS: v})                     # noqa: E731
    meas = lambda v: WW.payoff_slots_measure_config({PS: v})             # noqa: E731
    assert live("MEASURE") is None and meas("MEASURE") == WW.PAYOFF_SLOTS_DEFAULT
    got = meas('MEASURE:{"complement_fill": "0.4", "base_usd": "0.03"}')
    assert live('MEASURE:{"complement_fill": "0.4"}') is None
    assert (got["complement_fill"], got["base_usd"]) == (D("0.4"), D("0.03"))
    for bad in ("MEASURE:", "MEASURE:ON", "MEASURE:{", 'MEASURE:{"x": 1}', 'MEASURE:{"ceiling": "1.2"}'):
        assert meas(bad) == WW.INVALID and live(bad) is None, bad
    #: every other value is what it was: not measurement
    for v in ("", "ON", "measure", "MEASURED", "Measure", '{"base_usd": "0.03"}', "yes"):
        assert meas(v) is None, v
    assert WW.payoff_slots_measure_config({}) is None
    assert live("ON") == WW.PAYOFF_SLOTS_DEFAULT and live("measure") == WW.INVALID


# ---------------------------------------------------------------- live orders identical to OFF
@pytest.mark.parametrize("name", sorted(L.TAKER))
@pytest.mark.parametrize("through", [False, True])
@pytest.mark.parametrize("value", ["MEASURE", 'MEASURE:{"base_usd": "0.03", "locked_frac": "0.5"}', "MEASURE:{"])
def test_existing_fixtures_measure_places_and_cancels_exactly_what_off_does(tmp_path, monkeypatch, name,
                                                                            through, value):
    off = L.run(tmp_path, monkeypatch, name, LC.on("0.98"), through)
    sim = L.run(tmp_path, monkeypatch, name, dict(LC.on("0.98"), **{PS: value, FR: "MEASURE"}), through)
    assert len(off.ev) > 3 and sim.ev == off.ev
    assert sim.inv == off.inv and sim.limits == off.limits
    #: and the ON arm does differ somewhere on these fixtures (so the comparison is not vacuous)
    assert "payoff_slots_measure" in json.dumps([s for s in sim.steps()], default=str)


@pytest.mark.parametrize("script", sorted(SCRIPTS))
@pytest.mark.parametrize("loop", [False, True])
def test_scripted_windows_measure_is_off_event_for_event(tmp_path, monkeypatch, script, loop):
    off = run(tmp_path, monkeypatch, {}, script, loop)
    sim = run(tmp_path, monkeypatch, MEASURE, script, loop)
    E.safe(sim)
    assert sim.ev == off.ev and sim.filled == off.filled and sim.inv == off.inv and sim.posts == off.posts
    #: the step lines differ ONLY by the measurement keys
    def strip(s):
        s = json.loads(json.dumps(s, default=str))
        ((s.get("winwin_dyn") or {}).get("cheap_ladder") or {}).pop("payoff_slots_measure", None)
        s.pop("fill_reassess_measure", None)
        for k in ("latency", "decision_utc", "utc"):
            s.pop(k, None)
        return s
    a, b = [strip(s) for s in IP.steps(off)], [strip(s) for s in IP.steps(sim)]
    assert len(a) == len(b) and a == b


def test_without_the_ladder_measure_does_nothing_at_all(tmp_path, monkeypatch):
    name = sorted(L.TAKER)[0]
    a = L.run(tmp_path, monkeypatch, name, L.ENV, True)
    b = L.run(tmp_path, monkeypatch, name, dict(L.ENV, **MEASURE), True)
    assert a.ev == b.ev and "payoff_slots_measure" not in json.dumps(b.steps(), default=str)


# ---------------------------------------------------------------- what the record says
class TestTheRecord:

    def test_the_reversal_is_recorded_as_a_restored_whole_complement(self, tmp_path, monkeypatch):
        sim = run(tmp_path, monkeypatch, MEASURE)
        on = run(tmp_path, monkeypatch, E.BOTH)
        t, r = [x for x in records(sim) if x[0] >= 120][0]
        assert t == 120.0 and r["mode"] == "MEASURE" and r["why"] == "OK"
        assert [(w["price"], w["qty"]) for w in r["live"]] == [("0.38", "0.12"), ("0.33", "0.12")]
        assert r["would_restore"] == [{"side": DOWN, "price": "0.38", "qty": "0.24", "kind": "COMPLEMENT",
                                       "payoff_slot": "CONTROLLER_COMPLEMENT", "class": "BASE"}]
        assert [(w["price"], w["qty"]) for w in r["would_admit"]] == [("0.38", "0.24")]
        assert [(w["price"], w["qty"]) for w in r["would_refuse"]] == [("0.38", "0.12")]
        #: the reasons: the evaluation of every selected / dropped order, inventory and both payoffs
        assert r["selected"][0]["pairs_qty"] == "0.24" and D(r["selected"][1]["complement_prob"]) < 1
        assert set(r["payoff_now"]) == set(r["payoff_all_fill"]) == {UP, DOWN} and r["unmatched"][UP]["qty"] == "0.24"
        #: it is what the live switch then actually sends at that step
        assert [(e[3], e[4]) for e in E.sends(on, 120, 135, DOWN)] == [(w["price"], w["qty"]) for w in r["would"]]

    def test_a_refused_new_exposure_is_recorded_with_its_reason(self, tmp_path, monkeypatch):
        sim = run(tmp_path, monkeypatch, MEASURE)
        t, r = records(sim)[0]
        assert t == 20.0 and r["would_admit"] == [] and len(r["would_refuse"]) >= 1
        assert {d["why"] for d in r["dropped"]} == {"NEW_EXPOSURE_VALUE"}

    @pytest.mark.parametrize("script", sorted(SCRIPTS))
    def test_no_order_id_and_only_json(self, tmp_path, monkeypatch, script):
        sim = run(tmp_path, monkeypatch, MEASURE, script, True)
        blob = json.dumps([r for _t, r in records(sim)])
        ids = list(sim.venue.by_oid) + list(sim.ex._ledger["orders"])
        assert ids and not any(i in blob for i in ids) and "b5m-" not in blob

    def test_one_record_per_new_difference_then_at_most_one_per_30_s(self, tmp_path, monkeypatch):
        sim = run(tmp_path, monkeypatch, MEASURE, "reversal", True)
        on = run(tmp_path, monkeypatch, E.BOTH, "reversal", True)
        recs = [x for x in records(sim) if 120 <= x[0] < 210]
        steps = [s for s in IP.steps(sim) if 120 <= s["t_in_window_s"] < 210]
        changed = [t for t, tr in E.ps_traces(on) if 120 <= t < 210 and tr.get("why") == "OK"]
        assert len(steps) > 30 and len(changed) > 3              # the rule differs on many decisions ...
        assert 2 <= len(recs) <= 5                               # ... and is logged a handful of times
        ts = [t for t, _r in recs]
        assert ts[0] < 121 and all(b - a >= 29.9 or recs[i + 1][1]["would"] != recs[i][1]["would"]
                                   or recs[i + 1][1]["live"] != recs[i][1]["live"]
                                   for i, (a, b) in enumerate(zip(ts, ts[1:])))
        assert sum(r["suppressed"] for _t, r in recs) > 10       # what was left out is counted

    def test_unreadable_measure_parameters_are_said_once(self, tmp_path, monkeypatch):
        off = run(tmp_path, monkeypatch, {})
        sim = run(tmp_path, monkeypatch, {PS: "MEASURE:{"})
        assert sim.ev == off.ev
        assert [r for _t, r in records(sim)] == [{"mode": "MEASURE", "on": False, "why": "PARAMS_INVALID_OFF"}]


# ---------------------------------------------------------------- it cannot raise or slow the trading path
class TestCannotHurtTheTradingPath:

    @pytest.mark.parametrize("exc", [RuntimeError, ZeroDivisionError, KeyError, RecursionError, MemoryError])
    def test_an_exception_in_the_evaluation_is_swallowed_and_logged(self, tmp_path, monkeypatch, exc):
        off = run(tmp_path, monkeypatch, {})

        def boom(**k):
            raise exc("x")
        with monkeypatch.context() as m:
            m.setattr(WW, "payoff_slots", boom)
            sim = run(tmp_path, m, MEASURE)
        E.safe(sim)
        assert sim.ev == off.ev and sim.inv == off.inv
        errs = [r for _t, r in records(sim)]
        assert errs and all(r == {"mode": "MEASURE", "error": exc.__name__} for r in errs)

    def test_an_exception_in_the_record_builder_is_swallowed_too(self, tmp_path, monkeypatch):
        off = run(tmp_path, monkeypatch, {})

        def boom(self, *a, **k):
            raise ValueError("x")
        with monkeypatch.context() as m:
            m.setattr(X.Btc5mExecutor, "_payoff_slots_measure", boom)
            sim = run(tmp_path, m, MEASURE)
        assert sim.ev == off.ev and records(sim) and records(sim)[0][1]["error"] == "ValueError"

    def test_the_evaluation_cannot_change_the_live_set_even_if_it_mutates_what_it_is_given(self, tmp_path,
                                                                                         monkeypatch):
        off = run(tmp_path, monkeypatch, {})
        real = WW.payoff_slots

        def vandal(**k):
            got = real(**k)
            for w in k["out"] + k["want"]:
                w["price"], w["qty"] = D("0.99"), D("5")
            k["out"].clear()
            k["qty"][UP] = D("99")
            return got
        with monkeypatch.context() as m:
            m.setattr(WW, "payoff_slots", vandal)
            sim = run(tmp_path, m, MEASURE)
        E.safe(sim)
        assert sim.ev == off.ev and sim.inv == off.inv

    def test_a_slow_evaluation_switches_measurement_off_for_the_process(self, tmp_path, monkeypatch):
        off = run(tmp_path, monkeypatch, {})
        with monkeypatch.context() as m:
            m.setattr(X, "PAYOFF_SLOTS_MEASURE_BUDGET_S", -1.0)          # every evaluation is "too slow"
            calls = []
            real = WW.payoff_slots
            m.setattr(WW, "payoff_slots", lambda **k: calls.append(1) or real(**k))
            sim = run(tmp_path, m, MEASURE)
        assert sim.ev == off.ev
        recs = [r for _t, r in records(sim)]
        assert len(recs) == 1 and recs[0]["why"] == "DISABLED_SLOW" and len(calls) == 1

    def test_the_evaluation_is_well_inside_its_budget_here(self, tmp_path, monkeypatch):
        sim = run(tmp_path, monkeypatch, MEASURE, "two_reversals", True)
        ev = [r["eval_s"] for _t, r in records(sim) if "eval_s" in r]
        assert ev and sorted(ev)[len(ev) // 2] < X.PAYOFF_SLOTS_MEASURE_BUDGET_S == 0.25


# ---------------------------------------------------------------- fill reassess in measurement mode
class TestFillReassessMeasure:
    FILLS = E.OPEN + [(40.0, UP)]

    def run(self, tmp_path, mp, env, part=None):
        with mp.context() as m:
            m.setitem(E.MODES, "M", dict(env))
            return E.run(tmp_path, m, "M", self.FILLS, setup=E.racing("0.05", part))

    def marks(self, sim):
        return [(s["t_in_window_s"], s["fill_reassess_measure"]) for s in IP.steps(sim)
                if s.get("fill_reassess_measure")]

    @pytest.mark.parametrize("part", [None, "0.05"])
    def test_never_re_enters_and_says_when_it_would_have(self, tmp_path, monkeypatch, part):
        off = self.run(tmp_path, monkeypatch, {}, part)
        sim = self.run(tmp_path, monkeypatch, MEASURE, part)
        on = self.run(tmp_path, monkeypatch, E.BOTH, part)
        E.safe(sim)
        assert sim.ev == off.ev and sim.inv == off.inv
        assert E.sends(sim, 40, 41) == [] and E.sends(on, 40, 41) != []          # live ON acts at 40 s
        assert self.marks(sim) == [(40.0, {"mode": "MEASURE", "would_reassess": True,
                                           "fills_booked_by_cancel": 1, "live": "NEXT_STEP"})]
        assert self.marks(off) == [] and self.marks(on) == []

    def test_the_unit_rule_returns_false_in_every_state_and_swallows_errors(self, monkeypatch):
        ex = types.SimpleNamespace(_c6_reentered=False, _ledger_ok=True, halted_reason=None,
                                   _ledger={"inventory": {F.M0: {UP: {"qty": "0.62"}, DOWN: {"qty": "0.5"}}}})
        call = lambda tr, **k: X.Btc5mExecutor._fill_reassess_ok(                    # noqa: E731
            ex, k.get("sc", {"ok": True, "fills0": 0}), {"fills": [1] * k.get("fills", 1)}, F.M0, tr)
        monkeypatch.setenv(FR, "MEASURE")
        tr = {}
        assert call(tr) is False and tr["fill_reassess_measure"]["would_reassess"] is True
        for kw in ({"fills": 0}, {"sc": {"ok": False, "fills0": 0}}):
            tr = {}
            assert call(tr, **kw) is False and tr == {}
        assert call(None) is False                                    # no trace to write to

        class Bad(dict):
            def __setitem__(self, k, v):
                raise RuntimeError("x")
        assert call(Bad()) is False
        ex._ledger = None                                             # unreadable state
        tr = {}
        assert call(tr) is False and tr["fill_reassess_measure"]["error"] == "TypeError"
        monkeypatch.setenv(FR, "measure")
        assert call({}) is False
