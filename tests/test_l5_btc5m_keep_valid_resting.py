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


def run(tmp_path, mp, value=None, loop=False, rows=None, fills=FILLS, extra=None):
    env = dict(IP.ALL, **(extra or {}))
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


# ------------------------------------------- the engine's propose / withdraw oscillation
class TestRestScoringOscillation:
    """Second cause, in the engine (dynamic_inventory.engine, REST SCORING): a resting completion whose hold
    value is under -min_improve is withdrawn, and with nothing resting the proposer -- which admits a BASE
    action whatever its score -- places the SAME order (price, quantity) again on the next decision. Here
    0.24 UP is unmatched and the market reverses at 207 s: the 0.24 completion rests at 0.38 on a still book."""
    ROWS = [(0.0, "0.4800", "0.5000"), (20.0, "0.1000", "0.1200"), (207.0, "0.6000", "0.6200")]
    FILLS = [(7.4, DOWN), (7.41, UP), (40.0, UP), (60.0, UP)]
    ACCUM = {WW.PAYOFF_SLOTS_ENV: "ON", X.FILL_REASSESS_ENV: "ON"}
    REV = [(0.0, "0.4800", "0.5000"), (20.0, "0.1000", "0.1200"), (120.0, "0.6000", "0.6200")]

    def late(self, sim):
        return [(e[0], e[3], e[4]) for e in sim.ev if 212 <= e[1] < 270]

    def test_the_base_withdraws_and_re_places_the_same_order_on_a_still_book(self, tmp_path, monkeypatch):
        base = run(tmp_path, monkeypatch, None, False, rows=self.ROWS, fills=self.FILLS)
        ev = self.late(base)
        assert ev[0] == ("SEND", "0.38", "0.24") and set(ev) == {("SEND", "0.38", "0.24"),
                                                               ("CANCEL", "0.38", "0.24")}
        assert len([e for e in ev if e[0] == "CANCEL"]) == 3 and len(ev) == 7
        dec = [(s.get("winwin_dyn") or {}).get("rest_scoring", {}).get(DOWN, {}).get("decision")
               for s in IP.steps(base) if 212 <= s["t_in_window_s"] < 270]
        assert dec.count("CANCEL") == 3

    def test_with_the_switch_it_is_placed_once_and_rests(self, tmp_path, monkeypatch):
        sim = run(tmp_path, monkeypatch, "ON", False, rows=self.ROWS, fills=self.FILLS)
        IP.invariants(sim)
        assert self.late(sim) == [("SEND", "0.38", "0.24")]
        dec = [(s.get("winwin_dyn") or {}).get("rest_scoring", {}).get(DOWN, {}).get("decision")
               for s in IP.steps(sim) if 212 <= s["t_in_window_s"] < 270]
        assert "CANCEL" not in dec and dec.count("HOLD_KEEP_VALID_RESTING") >= 3
        #: withdrawn at the shutdown cutoff as always
        assert [e for e in sim.ev if e[0] == "CANCEL"][-1][:2] == ["CANCEL", 270.0]

    def test_more_decision_ticks_more_churn_and_none_with_the_switch(self, tmp_path, monkeypatch):
        """The accumulation candidate's restored 0.24 complement, resting from 125 s into the late window."""
        n = {}
        for loop in (False, True):
            for v in (None, "ON"):
                sim = run(tmp_path, monkeypatch, v, loop, rows=self.REV, fills=self.FILLS, extra=self.ACCUM)
                IP.invariants(sim)
                n[loop, v] = len([e for e in sim.ev if e[0] == "CANCEL" and 211 <= e[1] < 270])
        assert n == {(False, None): 3, (True, None): 7, (False, "ON"): 0, (True, "ON"): 0}

    # ---- the engine rule itself: DI.engine with the proposer's output fixed
    def eng(self, mp, value, *, kind="COMPLETE", own=("0.45", "0.24"), move="0", src_px="0.45", qty="0.24",
            rest="ON"):
        from src import l5_btc5m_dynamic_inventory as DI
        from tests import test_l5_btc5m_c6_engine as E
        o = {"side": DOWN, "price": D(src_px), "qty": D(qty), "post_only": True, "kind": kind, "state": "X"}
        with mp.context() as m:
            m.setattr(WW, "propose_set", lambda **k: ([dict(o)], {"why": "OK"}))
            if value is None:
                m.delenv(KEY, raising=False)
            else:
                m.setenv(KEY, value)
            #: UP 0.53 / 0.55: DOWN bid 0.45, mid 0.46 -> a DOWN bid at 0.45 has a negative edge after haircuts
            out, tr = DI.engine(qty={UP: D("0.74"), DOWN: D("0.50")}, cost={UP: D("0.244"), DOWN: D("0.23")},
                                pending=[], fills=[], book={"bid": D("0.53"), "ask": D("0.55")},
                                t_in_window_s=215, cfg=E.CFG, limits=E.LIM, dcfg=E.ecfg(rest_scoring=rest),
                                own=[(DOWN, D(own[1]), D(own[0]))],
                                fast_move={"signed_move": move})
        rs = (tr.get("rest_scoring") or tr.get("would_cancel"))[DOWN]
        return [(x["side"], x["price"], x["qty"]) for x in out], rs

    def test_engine_unset_withdraws_and_the_switch_keeps_a_completion(self, monkeypatch):
        out, rs = self.eng(monkeypatch, None)
        assert out == [] and rs["decision"] == "CANCEL" and D(rs["hold_value"]) < D("-0.002")
        for v in ("ON", "1", "5"):
            out, rs = self.eng(monkeypatch, v)
            assert out == [(DOWN, D("0.45"), D("0.24"))] and rs["decision"] == "HOLD_KEEP_VALID_RESTING"
            assert rs["would_cancel"] is True               # the score is still on the record
        for v in ("on", "0", "YES"):
            assert self.eng(monkeypatch, v)[1]["decision"] == "CANCEL"

    def test_engine_a_move_running_toward_the_order_still_withdraws_it(self, monkeypatch):
        out, rs = self.eng(monkeypatch, "ON", move="0.04")          # UP rose: DOWN falls toward our bid
        assert out == [] and rs["decision"] == "CANCEL" and D(rs["toward"]) == D("0.04")

    @pytest.mark.parametrize("kind", ["ACCUM_2S", "EXTEND", "LADDER_RUNG", "SEED_DYN", "BE_COMPLETE"])
    def test_engine_an_extending_or_accumulating_order_is_still_withdrawn(self, monkeypatch, kind):
        out, rs = self.eng(monkeypatch, "ON", kind=kind)
        assert out == [] and rs["decision"] == "CANCEL"

    @pytest.mark.parametrize("kind", ["COMPLEMENT", "COMPLETE", "OPEN_2S"])
    def test_engine_a_completion_or_an_opening_leg_is_spared(self, monkeypatch, kind):
        out, rs = self.eng(monkeypatch, "ON", kind=kind)
        assert out == [(DOWN, D("0.45"), D("0.24"))] and rs["decision"] == "HOLD_KEEP_VALID_RESTING"
        out, rs = self.eng(monkeypatch, "ON", kind=kind, move="0.04")
        assert out == [] and rs["decision"] == "CANCEL"

    def test_engine_more_resting_than_proposed_is_still_withdrawn(self, monkeypatch):
        out, rs = self.eng(monkeypatch, "ON", own=("0.45", "0.30"))
        assert out == [] and rs["decision"] == "CANCEL"

    def test_engine_shadow_mode_is_untouched(self, monkeypatch):
        """rest scoring not live: nothing was withdrawn before, and the trace is the shadow's own."""
        out, rs = self.eng(monkeypatch, "ON", rest="OFF")
        assert out and rs["decision"] == "HOLD_SHADOW_WOULD_CANCEL"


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


# ------------------------------------------- the opening's missing leg (no upward maker re-price)
class TestOpeningLegIsNotRepricedUpward:
    """After the first opening leg fills, the unfilled leg must keep its original price and queue place.
    SYNTHETIC proposer (as tests/test_l5_btc5m_integrated_prod.TestHoldScope: the real one proposes no upward
    re-price in this shape): once anything is held, every wanted price is `ticks` above the proposer's own.
    The patient-wait switch is NOT set here, so only this switch can keep the leg."""

    def run(self, tmp_path, mp, value, ticks, loop=False):
        from src import l5_btc5m_dynamic_inventory as DI
        with mp.context() as m:
            real = DI.engine

            def engine(**kw):
                want, tr = real(**kw)
                q = kw["qty"]
                if q[UP] > 0 or q[DOWN] > 0:
                    want = [dict(w, price=w["price"] + D("0.01") * ticks) for w in want]
                return want, tr
            m.setattr(DI, "engine", engine)
            env = {k: v for k, v in IP.ALL.items() if k not in (IP.WAIT, IP.MOVE)}
            if not loop:
                env.pop(LAT.EVENT_LOOP_ENV)
            if value is not None:
                env[KEY] = value
            m.delenv(KEY, raising=False)
            return IP.prod_run(tmp_path, m, IP.FLAT, env, fill_at=[(7.4, DOWN)])

    def up_maker(self, sim, hi=29.0):
        return [(e[0], e[3]) for e in sim.ev if e[2] == UP and e[1] < hi and (e[0] == "CANCEL" or e[5] is True)]

    @pytest.mark.parametrize("loop", [False, True])
    @pytest.mark.parametrize("ticks", [1, 2, 3])
    def test_the_base_cancels_and_re_places_the_missing_leg_higher(self, tmp_path, monkeypatch, ticks, loop):
        base = self.run(tmp_path, monkeypatch, None, ticks, loop)
        ev = self.up_maker(base)
        assert ev[0] == ("SEND", "0.44") and ("CANCEL", "0.44") in ev
        assert any(k == "SEND" and D(p) > D("0.44") for k, p in ev[1:])

    @pytest.mark.parametrize("loop", [False, True])
    @pytest.mark.parametrize("value,ticks", [("ON", 1), ("ON", 2), ("3", 3), ("1", 1)])
    def test_with_the_switch_the_leg_keeps_its_original_price_and_place(self, tmp_path, monkeypatch, value,
                                                                        ticks, loop):
        sim = self.run(tmp_path, monkeypatch, value, ticks, loop)
        assert self.up_maker(sim) == [("SEND", "0.44")]          # sent once, never cancelled or re-sent
        assert [k for t, k in kept(sim) if k["side"] == UP and k["resting_px"] == "0.44"] != []
        assert sim.live_max[0] <= 2 and sim.open_dupes == [] and sim.resv_short == 0

    def test_a_wanted_raise_beyond_the_band_is_not_covered_by_this_switch(self, tmp_path, monkeypatch):
        """ON = 2 ticks: a 3-tick raise is followed as before (the patient-wait switch, which has no tick
        bound inside its wait, is the one that holds the opening leg then)."""
        sim = self.run(tmp_path, monkeypatch, "ON", 3)
        assert ("CANCEL", "0.44") in self.up_maker(sim)


class TestOpeningLegOscillation:
    """Flat, the book moves once (UP 0.40 -> 0.21 bid, one tick wide) and then stands still. The re-priced UP
    opening leg rests AT the bid, where the engine's rest scoring values it under zero: it is withdrawn, and
    the proposer places the same leg at the same price on the next decision -- for the rest of the window."""
    ROWS = [(0.0, "0.4000", "0.4100"), (10.0, "0.2100", "0.2200")]

    def n(self, sim):
        ev = [(e[0], e[3]) for e in sim.ev if e[2] == UP]
        return ev.count(("SEND", "0.21")), ev.count(("CANCEL", "0.21"))

    def test_the_base_re_places_the_same_opening_leg_all_window_more_often_with_the_event_loop(
            self, tmp_path, monkeypatch):
        off = run(tmp_path, monkeypatch, None, False, rows=self.ROWS, fills=[])
        on = run(tmp_path, monkeypatch, None, True, rows=self.ROWS, fills=[])
        assert self.n(off) == (20, 20) and self.n(on) == (50, 50)

    @pytest.mark.parametrize("loop", [False, True])
    def test_with_the_switch_it_is_placed_once_and_keeps_its_place(self, tmp_path, monkeypatch, loop):
        sim = run(tmp_path, monkeypatch, "ON", loop, rows=self.ROWS, fills=[])
        IP.invariants(sim, takers=0)
        assert self.n(sim) == (1, 1)                      # the one cancel is the opening cutoff's
        assert [e[1] for e in sim.ev if e[0] == "CANCEL" and e[3] == "0.21"] == [210.0]
        assert sim.inv[UP]["qty"] == sim.inv[DOWN]["qty"] == 0
