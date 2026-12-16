"""KEEP VALID RESTING (L5_BTC5M_KEEP_VALID_RESTING, default unset = nothing changes).

The set step keeps a resting order only when the step's proposal carries the SAME price; the complement is
pegged to the touch, so every tick of book jitter is a cancel by exact id and a new order at the back of the
queue one step later -- more often with more decision ticks (L5_BTC5M_EVENT_LOOP=ON). With the switch a resting
order that the current rules still admit keeps its place.

Production runner + executor + the real proposer over the simulated venue (tests/test_l5_btc5m_integrated_prod
harness: deployed behavioural keys, exact clock). Offline, SIMULATED: mechanism evidence only -- the simulated
book does not contain our own order, so the counts here are not live cancel rates.
"""
from __future__ import annotations

import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_integrated_prod as IP
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401  (autouse fixture)

UP, DOWN = "UP", "DOWN"
KEY = X.KEEP_VALID_RESTING_ENV
#: opening pair at 7.4 s, one more UP lot at 60 s (left unmatched: the DOWN side is then quoted as its complement)
FILLS = [(7.4, DOWN), (7.41, UP), (60.0, UP)]


def jitter(t0=150.0, step=3.0):
    """0.48/0.50 until t0, then the bid moves a tick or two every `step` seconds until the end."""
    rows = [(0.0, "0.4800", "0.5000")]
    seq = ["0.48", "0.49", "0.48", "0.47", "0.48", "0.49", "0.50", "0.49", "0.48", "0.49"]
    t, i = t0, 0
    while t < 300:
        b = D(seq[i % len(seq)])
        rows.append((t, str(b), str(b + D("0.02"))))
        t += step
        i += 1
    return rows


def run(tmp_path, mp, value=None, loop=False, rows=None, fills=FILLS):
    env = dict(IP.ALL)
    if not loop:
        env.pop(LAT.EVENT_LOOP_ENV)
    if value is not None:
        env[KEY] = value
    with mp.context() as m:
        m.delenv(KEY, raising=False)
        return IP.prod_run(tmp_path, m, rows or jitter(), env, fill_at=fills)


def cancels(sim, lo, hi):
    return [e for e in sim.ev if e[0] == "CANCEL" and lo <= e[1] < hi]


def sends(sim, lo, hi):
    return [e for e in sim.ev if e[0] == "SEND" and lo <= e[1] < hi]


def kept(sim):
    return [(s["t_in_window_s"], k) for s in IP.steps(sim)
            for k in s.get("kept_valid_resting") or ()]


# ---------------------------------------------------------------- the switch
@pytest.mark.parametrize("raw,want", [(None, None), ("", None), ("ON", 2), ("1", 1), ("5", 5), ("0", None),
                                      ("6", None), ("on", None), ("YES", None), ("2.0", None), ("-1", None),
                                      ("١", None)])
def test_switch_values(raw, want):
    assert X.keep_valid_resting_ticks({} if raw is None else {KEY: raw}) == want


@pytest.mark.parametrize("value", ["", "on", "0", "6", "YES"])
@pytest.mark.parametrize("loop", [False, True])
def test_anything_but_on_or_1_to_5_changes_no_order(tmp_path, monkeypatch, value, loop):
    base = run(tmp_path, monkeypatch, None, loop)
    sim = run(tmp_path, monkeypatch, value, loop)
    assert len(base.ev) > 10 and sim.ev == base.ev and kept(sim) == []


# ------------------------------------------- cancel / replace counts, before and after
class TestLateWindowChurn:
    LATE = (210.0, 270.0)         # after the accumulation cutoff, before the shutdown cancel

    def test_the_base_churns_and_the_event_loop_churns_more(self, tmp_path, monkeypatch):
        off = run(tmp_path, monkeypatch, None, False)
        on = run(tmp_path, monkeypatch, None, True)
        assert len(cancels(off, 150, 270)) == 9 and len(cancels(on, 150, 270)) == 17
        #: the late complement is re-sent at a price it had already rested at
        px = [e[3] for e in sends(on, *self.LATE)]
        assert len(px) > len(set(px))

    @pytest.mark.parametrize("loop", [False, True])
    def test_with_the_switch_the_late_complement_keeps_its_place(self, tmp_path, monkeypatch, loop):
        base = run(tmp_path, monkeypatch, None, loop)
        sim = run(tmp_path, monkeypatch, "ON", loop)
        IP.invariants(sim)
        assert len(cancels(base, *self.LATE)) >= 3
        assert cancels(sim, *self.LATE) == [] and sends(sim, *self.LATE) == []
        #: it is the order placed before the cutoff that is still resting, and it was judged every step
        assert [k for t, k in kept(sim) if t >= 210] != []
        assert all(k["side"] == DOWN and k["band_ticks"] == 2
                   and abs(D(k["resting_px"]) - D(k["wanted_px"])) <= D("0.02")
                   and D(k["resting_rem"]) <= D(k["wanted_qty"]) for _t, k in kept(sim))

    def test_the_event_loop_with_the_switch_cancels_less_than_the_base_without_the_loop(self, tmp_path,
                                                                                         monkeypatch):
        base_off = run(tmp_path, monkeypatch, None, False)
        on_keep = run(tmp_path, monkeypatch, "ON", True)
        assert len(cancels(on_keep, 150, 270)) < len(cancels(base_off, 150, 270))
        assert len(sends(on_keep, 150, 270)) < len(sends(base_off, 150, 270))

    @pytest.mark.parametrize("band,most", [("1", 12), ("2", 6), ("ON", 6)])
    def test_the_band_is_a_parameter(self, tmp_path, monkeypatch, band, most):
        sim = run(tmp_path, monkeypatch, band, True)
        IP.invariants(sim)
        assert len(cancels(sim, 150, 270)) <= most < 17

    @pytest.mark.parametrize("loop", [False, True])
    def test_inventory_and_fills_are_unchanged_by_keeping(self, tmp_path, monkeypatch, loop):
        """Nothing fills after 60 s in this script: the switch changed which order rests, not what was bought."""
        base = run(tmp_path, monkeypatch, None, loop)
        sim = run(tmp_path, monkeypatch, "ON", loop)
        assert sim.inv == base.inv
        assert [e for e in sim.ev if e[1] < 150] == [e for e in base.ev if e[1] < 150]


# ------------------------------------------- an order the rules refuse is still cancelled at once
class TestInvalidOrdersStillCancelled:

    STEADY = [(0.0, "0.4800", "0.5000"), (150.0, "0.5000", "0.5200")]

    @pytest.mark.parametrize("loop", [False, True])
    def test_ladder_rungs_are_withdrawn_at_the_accumulation_cutoff(self, tmp_path, monkeypatch, loop):
        """Rungs (0.07 each, part new exposure) rest into 210 s; from then only the 0.06 completion is wanted:
        more quantity than the rules admit now -> cancelled on the first late step, widest band or not."""
        base = run(tmp_path, monkeypatch, None, loop, rows=self.STEADY)
        sim = run(tmp_path, monkeypatch, "5", loop, rows=self.STEADY)
        IP.invariants(sim)
        for s_ in (base, sim):
            c = cancels(s_, 209.9, 212.0)
            assert len(c) == 2 and all(e[4] == "0.07" for e in c)
        assert [e for e in sim.ev if e[1] < 212] == [e for e in base.ev if e[1] < 212]

    @pytest.mark.parametrize("loop", [False, True])
    def test_everything_is_withdrawn_at_the_shutdown_cutoff(self, tmp_path, monkeypatch, loop):
        sim = run(tmp_path, monkeypatch, "5", loop)
        IP.invariants(sim)                     # incl. nothing resting, no reservation hold at the end
        last = [e for e in sim.ev if e[0] == "CANCEL"][-1]
        assert 270.0 <= last[1] <= 271.0 and sends(sim, 270.0, 400.0) == []

    @pytest.mark.parametrize("loop", [False, True])
    def test_a_move_beyond_the_band_is_still_followed(self, tmp_path, monkeypatch, loop):
        """The DOWN bid runs 5 ticks away at 230 s: the resting completion is withdrawn and re-priced."""
        rows = [(0.0, "0.4800", "0.5000"), (230.0, "0.4300", "0.4500")]
        base = run(tmp_path, monkeypatch, None, loop, rows=rows)
        sim = run(tmp_path, monkeypatch, "ON", loop, rows=rows)
        IP.invariants(sim)
        assert cancels(sim, 230.0, 236.0) == cancels(base, 230.0, 236.0) != []
        assert sends(sim, 230.0, 245.0) == sends(base, 230.0, 245.0) != []


# ------------------------------------------- the rule itself, on the real limit arithmetic
def _call(rest_px, rem, want, *, tr=None, cap=D("2.00"), reserve=True, ticks=2, qty=None, cost=None, lims=None,
          guard=None, mp=None):
    me = types.SimpleNamespace(_winwin_reserve_ok=lambda *a: reserve)
    st = {"qty": qty or {UP: D("0.56"), DOWN: D("0.50")}, "cost": cost or {UP: D("0.2422"), DOWN: D("0.23")},
          "fills": []}
    tr = {} if tr is None else tr
    out = X.Btc5mExecutor._keep_valid_resting(
        me, {"side": DOWN, "price": str(rest_px)}, D(rem), list(want), list(want), st, [],
        {"min_qty": D("0.05")}, None, lims or {}, D("0"), cap, tr, ticks)
    return out, tr


def _w(px, q="0.06", side=DOWN, **kw):
    return dict({"side": side, "price": D(px), "qty": D(q), "post_only": True, "kind": "COMPLETE"}, **kw)


CAPS = {"completion_payoff": {"side": DOWN, "cap": "0.63"}}


class TestTheRule:

    def test_a_cheaper_resting_order_inside_the_band_is_kept(self):
        w = _w("0.51")
        out, tr = _call("0.49", "0.06", [w])
        assert out is w
        assert tr["kept_valid_resting"] == [{"side": DOWN, "resting_px": "0.49", "resting_rem": "0.06",
                                             "wanted_px": "0.51", "wanted_qty": "0.06",
                                             "wanted_kind": "COMPLETE", "band_ticks": 2}]

    def test_outside_the_band_is_not_kept(self):
        assert _call("0.48", "0.06", [_w("0.51")])[0] is None
        assert _call("0.54", "0.06", [_w("0.51")], tr=dict(CAPS))[0] is None
        assert _call("0.50", "0.06", [_w("0.51")], ticks=1)[0] is not None
        assert _call("0.49", "0.06", [_w("0.51")], ticks=1)[0] is None

    def test_more_than_the_wanted_quantity_is_not_kept(self):
        assert _call("0.50", "0.07", [_w("0.51", "0.06")])[0] is None
        assert _call("0.50", "0.04", [_w("0.51", "0.06")])[0] is not None

    def test_the_other_side_or_no_wanted_order_is_not_kept(self):
        assert _call("0.50", "0.06", [_w("0.51", side=UP)])[0] is None
        assert _call("0.50", "0.06", [])[0] is None

    def test_a_dearer_resting_order_needs_a_readable_cap_and_must_be_under_it(self):
        w = _w("0.49")
        assert _call("0.51", "0.06", [w])[0] is None                                   # no cap reported
        assert _call("0.51", "0.06", [w], tr={"completion_payoff": {"side": UP, "cap": "0.63"}})[0] is None
        assert _call("0.51", "0.06", [w], tr={"completion_payoff": {"side": DOWN, "cap": "x"}})[0] is None
        assert _call("0.51", "0.06", [w], tr={"completion_payoff": {"side": DOWN, "cap": "0.50"}})[0] is None
        assert _call("0.51", "0.06", [w], tr=dict(CAPS))[0] is w
        #: every reported cap binds: the lot-complement cap under the resting price refuses
        both = dict(CAPS, cheap_ladder={"lot_complement": {"side": DOWN, "cap": "0.50"}})
        assert _call("0.51", "0.06", [w], tr=both)[0] is None

    def test_a_rung_is_never_kept_above_the_ladders_top_level(self):
        w = _w("0.45", "0.07", kind="LADDER_RUNG")
        lad = lambda top: dict(CAPS, cheap_ladder={"side": DOWN, "levels": [top, "0.41"]})  # noqa: E731
        assert _call("0.46", "0.07", [w], tr=lad("0.46"))[0] is w
        assert _call("0.47", "0.07", [w], tr=lad("0.46"))[0] is None
        assert _call("0.46", "0.07", [w], tr=dict(CAPS, cheap_ladder={"side": UP, "levels": ["0.46"]}))[0] is None

    def test_a_restored_whole_complement_is_not_stood_in_for_by_a_smaller_order(self):
        w = _w("0.50", "0.12", payoff_slot="CONTROLLER_COMPLEMENT")
        assert _call("0.49", "0.06", [w])[0] is None
        assert _call("0.49", "0.10", [w])[0] is w                 # the difference is under the minimum order

    def test_the_exposure_cap_refuses(self):
        w = _w("0.51")
        assert _call("0.50", "0.06", [w], cap=D("0.5022"))[0] is w        # 0.4722 held + 0.03
        assert _call("0.50", "0.06", [w], cap=D("0.5021"))[0] is None

    def test_the_any_subset_hard_limits_refuse(self):
        """Real WW.subset_risk: a one-sided 0.50 position; the resting order adds to the heavy side."""
        q, c = {UP: D("0"), DOWN: D("0.50")}, {UP: D("0"), DOWN: D("0.23")}
        w = _w("0.51", "0.50")
        assert _call("0.50", "0.50", [w], qty=q, cost=c)[0] is None                   # 0.48 unmatched > 0.40
        assert WW.subset_risk(q, c, [(DOWN, D("0.50"), D("0.50"), D("0"))], {})["breach"] != []
        assert _call("0.50", "0.06", [_w("0.51")], qty=q, cost=c)[0] is not None

    def test_the_protected_floor_refuses(self):
        assert _call("0.50", "0.06", [_w("0.51")], reserve=False)[0] is None

    def test_the_extend_profit_guard_refuses_a_rung(self, monkeypatch):
        w = _w("0.46", "0.07", kind="LADDER_RUNG")
        tr = dict(CAPS, cheap_ladder={"side": DOWN, "levels": ["0.46"]})
        cpm = X._CPM()
        monkeypatch.setattr(cpm, "guard_on", lambda: True)
        monkeypatch.setattr(cpm, "guard_verdict", lambda *a, **k: {"ok": False})
        assert _call("0.45", "0.07", [w], tr=dict(tr))[0] is None
        monkeypatch.setattr(cpm, "guard_verdict", lambda *a, **k: {"ok": True})
        assert _call("0.45", "0.07", [w], tr=dict(tr))[0] is w

    def test_an_unreadable_resting_row_is_not_kept(self):
        assert _call("x", "0.06", [_w("0.51")])[0] is None
        assert _call("0.50", "0", [_w("0.51")])[0] is None


def test_an_error_in_the_rule_falls_back_to_the_unchanged_cancel(tmp_path, monkeypatch):
    def boom(self, *a, **k):
        raise RuntimeError("x")
    base = run(tmp_path, monkeypatch, None, True)
    with monkeypatch.context() as m:
        m.setattr(X.Btc5mExecutor, "_keep_valid_resting", boom)
        sim = run(tmp_path, m, "ON", True)
    IP.invariants(sim)
    assert sim.ev == base.ev
    assert any(s.get("keep_valid_resting_error") for s in IP.steps(sim))
