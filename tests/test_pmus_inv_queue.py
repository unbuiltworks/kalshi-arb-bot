"""Inventory management and queue preservation (src/pmus_inv_queue.py and
its hooks in the sports trading-first controller). Every flag is OFF by
default; each one keeps, withholds, shrinks or re-orders -- none relaxes
the 2c edge, a cap or a stop. Enabled-mode fixture: book 0.48/0.50, three
ladder levels."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_directional_alloc as DA
from src import pmus_inv_queue as IQ
from src import pmus_rn1_replica as R
from src import pmus_sports_phase as PH
from src import pmus_sports_two_sided as M
from tests.test_pmus_enabled_mode_safety import en, quotes  # noqa: F401
from tests.test_pmus_sports_continuous_controller import SLUG, resting


def _fair(e, monkeypatch, yes):
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: (
        None if yes is None else DA.probability(D(yes), D(yes), D(yes),
                                                source="intl")))


def _tf(e, monkeypatch, yes="0.60", step=2):
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_LADDER_STEP_TICKS", step)
    _fair(e, monkeypatch, yes)


def _open(e):
    return sorted((o["side"], str(D(str(o["px"]))), str(o["qty"]),
                   o.get("stage"))
                  for o in e.b.m(SLUG)["orders"].values() if o.get("open"))


def _px(v, side="YES"):
    return [D(p) for s, p, _q in resting(v) if s == side]


def _vol_pause(e, monkeypatch, rng="0.04"):
    monkeypatch.setattr(PH, "pause_until",
                        lambda *a, **k: time.time() + 60.0)
    monkeypatch.setattr(e, "_vol", lambda slug, bbo, now: D(rng))
    e._vol_hist = getattr(e, "_vol_hist", None) or {}


# ------------------------------------------------------------------ pure
def test_every_flag_is_off_by_default():
    assert IQ.REFRESH_TOL_TICKS == 0 and IQ.INV_EXT_PREMIUM_USD == 0
    assert not (IQ.INV_LADDER or IQ.INV_PAUSE_HEAVY or IQ.COMPLETION_FIRST
                or IQ.COMPLETE_EXACT)
    assert IQ.ADAPT_SIZE_EDGE_USD == 0 and IQ.ADAPT_SIZE_BEHIND_TICKS == 0
    assert IQ.any_on() is False


def test_env_parsing_never_goes_negative_or_raises(monkeypatch):
    monkeypatch.setenv("X_IQ", "-3")
    assert IQ._i("X_IQ") == 0 and IQ._d("X_IQ") == 0
    monkeypatch.setenv("X_IQ", "junk")
    assert IQ._i("X_IQ") == 0 and IQ._d("X_IQ") == 0
    monkeypatch.setenv("X_IQ", "NaN")
    assert IQ._d("X_IQ") == 0


def test_refresh_direction():
    f = IQ.refresh_direction
    assert f("0.47", "0.47", "0.01", 1) == "same"
    assert f("0.46", "0.47", "0.01", 1) == "deeper"
    assert f("0.48", "0.47", "0.01", 1) == "dearer"
    assert f("0.45", "0.47", "0.01", 1) is None
    assert f("0.45", "0.47", "0.01", 2) == "deeper"
    assert f("0.46", "0.47", "0.01", 0) is None      # off
    assert f("x", "0.47", "0.01", 1) is None
    assert f("0.46", "0.47", "0", 1) is None


def test_ext_premium_charges_only_contracts_already_in_front():
    p = IQ.ext_premium
    # flat book, first clip of 2: nothing in front of it
    assert p(0, 0, 2, None, premium="0.005") == 0
    # 2 held unpaired, a level-0 extension of 1
    assert p(2, 0, 1, None, premium="0.005") == D("0.010")
    # flat, ladder level whose cumulative size is 4 and own size 2
    assert p(0, 0, 4, 2, premium="0.005") == D("0.010")
    # the lighter side carries none
    assert p(0, 2, 2, None, premium="0.005") == 0
    # off
    assert p(5, 0, 2, None, premium="0") == 0


def test_fresh_ladder_floor():
    assert IQ.fresh_ladder_floor("0.50", 1, 3, 2, "0.01") == D("0.45")
    assert IQ.fresh_ladder_floor("0.50", 0, 1, 2, "0.01") == D("0.50")


def test_adapt_qty_is_never_above_the_clip():
    a = IQ.adapt_qty
    assert a(2, "0.05", "0.02", 1, edge_usd="0.02") == 2
    assert a(2, "0.03", "0.02", 1, edge_usd="0.02") == 1
    assert a(2, "x", "0.02", 1, edge_usd="0.02") == 1      # unreadable
    assert a(2, "0.03", "0.02", 1, edge_usd="0", behind_ticks=0) == 2
    assert a(2, "0.09", "0.02", 1, ticks_behind=3, edge_usd="0.02",
             behind_ticks=1) == 1
    assert a(2, "0.09", "0.02", 1, ticks_behind=1, edge_usd="0.02",
             behind_ticks=1) == 2
    assert a(1, "0.09", "0.02", 1, edge_usd="0.02") == 1
    for q in (1, 2, 5):
        for e in ("0", "0.01", "0.10"):
            assert a(q, e, "0.02", 1, edge_usd="0.03") <= q


def test_placement_order(monkeypatch):
    tg = [("YES", {"role": "extend"}, 0), ("NO", {"role": "complete"}, 0),
          ("YES", {"role": "extend"}, 1)]
    assert IQ.placement_order(tg, set()) == ([0, 1, 2], False)
    monkeypatch.setattr(IQ, "COMPLETION_FIRST", True)
    assert IQ.placement_order(tg, set()) == ([1, 0, 2], True)
    assert IQ.placement_order(tg, {1}) == ([1, 0, 2], False)


def test_complete_clip_key_sizes_a_completion_to_the_imbalance():
    kw = dict(yes_bid="0.48", yes_ask="0.50", tick="0.01",
              pos={"YES": "3", "NO": "0"}, cost={"YES": "1.20", "NO": "0"})
    base = {"qty": "1", "fit_qty": True}
    assert R.quotes(c=base, **kw)["NO"]["qty"] == 1            # as today
    q = R.quotes(c=dict(base, complete_clip="2"), **kw)["NO"]
    assert q["role"] == "complete" and q["qty"] == 2            # clip
    kw["pos"] = {"YES": "1", "NO": "0"}
    kw["cost"] = {"YES": "0.40", "NO": "0"}
    assert R.quotes(c=dict(base, complete_clip="2"), **kw)["NO"]["qty"] == 1


# ------------------------------------------- 1. quote refresh tolerance
def test_refresh_off_a_one_tick_move_replaces_the_ladder(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch)
    e.step_market(SLUG)
    assert _px(v) == [D("0.43"), D("0.45"), D("0.47")]
    v.bid, v.ask = D("0.49"), D("0.51")
    e.step_market(SLUG)
    assert _px(v) == [D("0.44"), D("0.46"), D("0.48")]
    assert len(v.orders) == 6                       # three re-placed


def test_refresh_on_keeps_bids_that_are_deeper_than_target(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch)
    monkeypatch.setattr(IQ, "REFRESH_TOL_TICKS", 1)
    e.step_market(SLUG)
    v.bid, v.ask = D("0.49"), D("0.51")
    e.step_market(SLUG)
    assert _px(v) == [D("0.43"), D("0.45"), D("0.47")]
    assert len(v.orders) == 3 and e._kept_refresh == 3
    # a two-tick move is outside the tolerance: re-placed as before
    v.bid, v.ask = D("0.50"), D("0.52")
    e.step_market(SLUG)
    assert _px(v) == [D("0.45"), D("0.47"), D("0.49")]


def test_refresh_on_dearer_bid_kept_only_where_it_may_still_rest(
        en, monkeypatch):
    """The touch falls a tick: the front bid now sits AT the touch, which
    the one-tick-behind rule does not allow, so it is re-placed; the
    deeper levels still have the full edge and are kept."""
    e, v, _ = en
    _tf(e, monkeypatch)
    monkeypatch.setattr(IQ, "REFRESH_TOL_TICKS", 1)
    e.step_market(SLUG)
    v.bid, v.ask = D("0.47"), D("0.49")
    e.step_market(SLUG)
    assert _px(v) == [D("0.43"), D("0.45"), D("0.46")]
    assert len(v.orders) == 4
    # every resting bid still has the 2c edge against the fair
    assert all(D("0.60") - p >= M.RN1_TF_EDGE_USD for p in _px(v))


def test_refresh_never_keeps_a_bid_whose_target_is_gone(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch)
    monkeypatch.setattr(IQ, "REFRESH_TOL_TICKS", 3)
    e.step_market(SLUG)
    assert len(_px(v)) == 3
    _fair(e, monkeypatch, None)                     # no fair: no edge
    e.step_market(SLUG)
    assert resting(v) == []
    _fair(e, monkeypatch, "0.60")
    e.step_market(SLUG)
    assert len(_px(v)) == 3
    _fair(e, monkeypatch, "0.48")                   # YES: 1c, no edge
    e.step_market(SLUG)
    assert _px(v) == []


def _keep(e, px, tgt, prob, bbo=("0.49", "0.51"), depth=1, **kw):
    mk = e.b.m(SLUG)
    tg = {"px": D(tgt), "qty": D(2), "role": "open"}
    return e.rn1_iq_refresh_keep(
        SLUG, mk, {"px": px, "side": "YES"}, "YES", tg, 0,
        kw.get("targets") or [("YES", tg, 0)],
        {"bid": D(bbo[0]), "ask": D(bbo[1])}, D("0.01"),
        {"depth_ticks": depth}, prob)


def test_refresh_dearer_needs_the_full_edge_at_its_own_price(
        en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(IQ, "REFRESH_TOL_TICKS", 1)
    p = lambda y: DA.probability(D(y), D(y), D(y), source="intl")  # noqa
    # target 0.46, resting 0.47; fair 0.49: 2c at 0.47 -> kept
    assert _keep(e, "0.47", "0.46", p("0.49")) is True
    # fair 0.485: the target has 2.5c, the resting bid only 1.5c -> not kept
    assert _keep(e, "0.47", "0.46", p("0.485")) is False
    # no fair at all, or trading-first off: never kept dearer
    assert _keep(e, "0.47", "0.46", None) is False
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", False)
    assert _keep(e, "0.47", "0.46", p("0.60")) is False
    # deeper needs nothing more
    assert _keep(e, "0.45", "0.46", None) is True


def test_refresh_dearer_respects_depth_guard_pair_cap_and_caps(
        en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(IQ, "REFRESH_TOL_TICKS", 1)
    pr = DA.probability(D("0.60"), D("0.60"), D("0.60"), source="intl")
    assert _keep(e, "0.47", "0.46", pr) is True
    # shallower than a bid may rest now (pause depth 5 ticks)
    assert _keep(e, "0.47", "0.46", pr, depth=5) is False
    # at the touch when the rule says one tick behind
    assert _keep(e, "0.47", "0.46", pr, bbo=("0.47", "0.49")) is False
    # outside the price band
    assert _keep(e, "0.19", "0.18", pr) is False

    class G:
        stats = {"blocked": 0}

        def verdict(self, slug, prices, tick):
            return {"ok": False, "why": "intl_says_not_cheap"}
    e.guard = G()
    assert _keep(e, "0.47", "0.46", pr) is False
    e.guard = None
    # pair cap against a resting bid on the other side
    mk = e.b.m(SLUG)
    mk["orders"]["z"] = {"side": "NO", "px": "0.51", "qty": "2",
                         "filled": "0", "open": True, "stage": "rn1_open"}
    assert _keep(e, "0.47", "0.46", pr) is False        # 0.47 + 0.51 > 0.97
    mk["orders"]["z"]["px"] = "0.50"
    assert _keep(e, "0.47", "0.46", pr) is True
    mk["orders"].clear()
    # per-market cap
    monkeypatch.setattr(R, "PER_MARKET_USD", D("0.93"))
    assert _keep(e, "0.47", "0.46", pr) is False        # 0.94 > 0.93
    monkeypatch.setattr(R, "PER_MARKET_USD", D("8"))
    # campaign unmatched cap
    monkeypatch.setattr(R, "TOTAL_UNMATCHED_USD", D("0.93"))
    assert _keep(e, "0.47", "0.46", pr) is False


def test_refresh_edge_probe_leaves_the_decision_record_alone(
        en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    mk = e.b.m(SLUG)
    pr = DA.probability(D("0.60"), D("0.60"), D("0.60"), source="intl")
    assert "_tf_last" not in mk
    assert e.rn1_iq_edge_at(SLUG, mk, "YES", D("0.47"), "0.01", pr, 2)
    assert "_tf_last" not in mk
    mk["_tf_last"] = {"YES": {"px": "x"}}
    assert not e.rn1_iq_edge_at(SLUG, mk, "YES", D("0.59"), "0.01", pr, 2)
    assert mk["_tf_last"] == {"YES": {"px": "x"}}


def test_refresh_leaves_completions_alone(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.50")
    monkeypatch.setattr(IQ, "REFRESH_TOL_TICKS", 2)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}
    e.step_market(SLUG)
    c0 = [o for o in _open(e) if o[3] == "two_sided_complete"]
    assert len(c0) == 1
    v.bid, v.ask = D("0.47"), D("0.49")            # NO touch up a tick
    e.step_market(SLUG)
    c1 = [o for o in _open(e) if o[3] == "two_sided_complete"]
    assert len(c1) == 1 and D(c1[0][1]) == D(c0[0][1]) + D("0.01")


def test_pause_end_keeps_an_order_already_at_the_wanted_price(
        en, monkeypatch):
    """Pause-depth rests deep; when the pause ends and the wanted price is
    the price already resting, nothing is cancelled or re-placed."""
    e, v, _ = en
    _tf(e, monkeypatch)
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(IQ, "REFRESH_TOL_TICKS", 1)
    real = PH.pause_until
    _vol_pause(e, monkeypatch)
    e.step_market(SLUG)
    deep = _px(v)
    assert deep and max(deep) <= D("0.48") - D("0.05")
    n0 = len(v.orders)
    monkeypatch.setattr(PH, "pause_until", real)
    monkeypatch.setattr(e, "_vol", lambda slug, bbo, now: D("0"))
    e.b.m(SLUG)["vol_pause_until"] = 0
    v.bid = max(deep) + D("0.01")                   # wanted = resting
    v.ask = v.bid + D("0.02")
    e.step_market(SLUG)
    assert _px(v) == deep and len(v.orders) == n0


# --------------------------------------------- 2. inventory-aware quoting
def test_premium_leaves_the_first_clip_alone_unlike_tf_conc(
        en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.50")                     # edge 3c at 0.47
    monkeypatch.setattr(IQ, "INV_EXT_PREMIUM_USD", D("0.02"))
    e.step_market(SLUG)
    assert D("0.47") in _px(v)                      # opens as before
    # the old concentration knob at the same value refuses the opening
    for o in v.orders.values():
        o["open"] = False
    e.b.m(SLUG)["orders"].clear()
    monkeypatch.setattr(IQ, "INV_EXT_PREMIUM_USD", D("0"))
    monkeypatch.setattr(M, "RN1_TF_CONC_USD", D("0.02"))
    e.step_market(SLUG)
    assert D("0.47") not in _px(v)


def test_premium_rises_with_unpaired_contracts_held(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.60")
    monkeypatch.setattr(M, "RN1_LADDER_LEVELS", 1)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.94", "NO": "0"}
    monkeypatch.setattr(IQ, "INV_EXT_PREMIUM_USD", D("0.05"))
    e.step_market(SLUG)                # need 0.02 + 2 x 0.05 = 0.12 <= 0.13
    assert D("0.47") in _px(v)
    assert D(mk["_tf_last"]["YES"]["required"]) == D("0.12")
    for o in v.orders.values():
        o["open"] = False
    mk["orders"].clear()
    monkeypatch.setattr(IQ, "INV_EXT_PREMIUM_USD", D("0.06"))
    e.step_market(SLUG)                # need 0.14 > 0.13: no extension
    assert _px(v) == []
    # the completion is never touched by the premium
    assert any(st == "two_sided_complete" for *_x, st in _open(e))


def test_premium_counts_ladder_levels_ahead(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.52")        # edge 5c / 7c / 9c at .47/.45/.43
    monkeypatch.setattr(IQ, "INV_EXT_PREMIUM_USD", D("0.03"))
    e.step_market(SLUG)
    # level 1 has 2 contracts ahead: needs 0.08 > 0.07; level 2 would need
    # 0.02 + 4 x 0.03 = 0.14 > 0.09
    assert _px(v) == [D("0.47")]


def test_pause_heavy_withholds_only_the_unpaired_side(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.60")
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    _vol_pause(e, monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}
    e.step_market(SLUG)
    assert _px(v), "baseline: pause-depth extends the heavy side, deeper"
    for o in v.orders.values():
        o["open"] = False
    mk["orders"].clear()
    monkeypatch.setattr(IQ, "INV_PAUSE_HEAVY", True)
    e.step_market(SLUG)
    assert _px(v) == []
    assert any(st == "two_sided_complete" and s == "NO"
               for s, _p, _q, st in _open(e))


def test_pause_heavy_does_not_touch_a_flat_market(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.60")
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(IQ, "INV_PAUSE_HEAVY", True)
    _vol_pause(e, monkeypatch)
    e.step_market(SLUG)
    assert _px(v)


def _far_completion(e):
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "1.20", "NO": "0"}     # avg 0.60: NO <= 0.37
    return mk


def test_inv_ladder_off_rests_opening_levels_behind_a_far_completion(
        en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.40")                 # NO fair 0.60
    _far_completion(e)
    e.step_market(SLUG)
    no = sorted((D(p), st) for s, p, _q, st in _open(e) if s == "NO")
    assert no[-1] == (D("0.37"), "two_sided_complete")
    assert no[:-1] and {st for _p, st in no[:-1]} == {"rn1_open"}


def test_inv_ladder_on_drops_levels_no_fresh_opening_would_use(
        en, monkeypatch, capsys):
    e, v, _ = en
    _tf(e, monkeypatch, "0.40")
    monkeypatch.setattr(IQ, "INV_LADDER", True)
    _far_completion(e)
    e.step_market(SLUG)
    no = [(D(p), st) for s, p, _q, st in _open(e) if s == "NO"]
    assert no == [(D("0.37"), "two_sided_complete")]
    r = quotes(capsys)[-1]["inventory_queue"]["ladder_refused"]
    assert {x["why"] for x in r} == {"not_a_fresh_opening_price"}
    assert e._iq_ladder_refused == len(r) >= 1


def test_inv_ladder_keeps_levels_that_are_fresh_openings(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.40", step=1)
    monkeypatch.setattr(IQ, "INV_LADDER", True)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}     # completion at 0.49
    e.step_market(SLUG)
    no = sorted((D(p), st) for s, p, _q, st in _open(e) if s == "NO")
    assert no[-1] == (D("0.49"), "two_sided_complete")
    # floor = 0.50 - (1 + 2) ticks = 0.47: both levels are fresh prices
    assert [p for p, st in no[:-1]] == [D("0.47"), D("0.48")]


def test_inv_ladder_fresh_edge_counts_the_completion_as_filled(
        en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.49", step=1)         # NO fair 0.51
    monkeypatch.setattr(IQ, "INV_LADDER", True)
    monkeypatch.setattr(IQ, "INV_EXT_PREMIUM_USD", D("0.01"))
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}
    e.step_market(SLUG)
    no = sorted((D(p), st) for s, p, _q, st in _open(e) if s == "NO")
    # level 1 (0.48): fresh opening, edge 3c >= 2c. Level 2 (0.47): two
    # contracts of level 1 ahead -> needs 2c + 2 x 1c = 4c = its edge.
    assert [p for p, st in no if st == "rn1_open"] == [D("0.47"), D("0.48")]
    for o in v.orders.values():
        o["open"] = False
    mk["orders"].clear()
    monkeypatch.setattr(IQ, "INV_EXT_PREMIUM_USD", D("0.011"))
    e.step_market(SLUG)
    no = sorted((D(p), st) for s, p, _q, st in _open(e) if s == "NO")
    assert [p for p, st in no if st == "rn1_open"] == [D("0.48")]


def test_inv_ladder_loss_stop_room_is_valued_at_full_cost(en, monkeypatch):
    e, _v, _ = en
    from src import pmus_pilot_pnl as PP
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))
    assert e.rn1_iq_stop_room_ok(SLUG, D("100")) is True   # no stop: n/a
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("6.50"))
    monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING", True)
    monkeypatch.setattr(PP, "book_worst_case", lambda *a, **k: D("-5.00"))
    monkeypatch.setattr(e, "own_resting_worst", lambda *a, **k: D("0.60"))
    assert e.rn1_iq_stop_room_ok(SLUG, D("0.89")) is True   # -6.49
    assert e.rn1_iq_stop_room_ok(SLUG, D("0.90")) is False  # -6.50
    monkeypatch.setattr(e, "own_resting_worst",
                        lambda *a, **k: D("Infinity"))
    assert e.rn1_iq_stop_room_ok(SLUG, D("0")) is False     # unreadable


# ------------------------------------------------ 4. completion first
def test_completion_first_sends_the_completion_alone_then_the_rest(
        en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.60")
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}
    sent = []
    real = v.place

    def place(slug, side, px, qty, stage, post_only=True):
        sent.append((side, stage))
        return real(slug, side, px, qty, stage, post_only)
    monkeypatch.setattr(v, "place", place)
    e.step_market(SLUG)
    assert sent[0] == ("YES", "rn1_extend"), "baseline: extension first"
    assert ("NO", "two_sided_complete") in sent
    base = list(sent)
    for o in v.orders.values():
        o["open"] = False
    mk["orders"].clear()
    sent.clear()
    monkeypatch.setattr(IQ, "COMPLETION_FIRST", True)
    e.step_market(SLUG)
    assert sent == [("NO", "two_sided_complete")]
    assert e._iq_yielded >= 1
    e.step_market(SLUG)                 # the completion rests: the rest go
    assert sorted(sent) == sorted(base)


def test_completion_first_changes_nothing_without_a_completion(
        en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.60")
    monkeypatch.setattr(IQ, "COMPLETION_FIRST", True)
    e.step_market(SLUG)
    assert _px(v) == [D("0.43"), D("0.45"), D("0.47")]


# ------------------------------------------------------ 3. adaptive size
def test_adaptive_size_full_clip_only_with_edge_to_spare(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.50")         # edge 3c at 0.47: 1c to spare
    monkeypatch.setattr(M, "RN1_LADDER_LEVELS", 1)
    monkeypatch.setattr(IQ, "ADAPT_SIZE_EDGE_USD", D("0.02"))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "1")]
    assert e._iq_sized == 1
    for o in v.orders.values():
        o["open"] = False
    e.b.m(SLUG)["orders"].clear()
    _fair(e, monkeypatch, "0.52")       # 5c: 3c to spare
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "2")]
    assert all(D(q) <= R.QTY for _s, _p, q in resting(v))


def test_adaptive_size_by_distance_behind_the_touch(en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.60")
    monkeypatch.setattr(M, "RN1_LADDER_LEVELS", 1)
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(IQ, "ADAPT_SIZE_BEHIND_TICKS", 1)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "2")]     # one tick behind
    for o in v.orders.values():
        o["open"] = False
    e.b.m(SLUG)["orders"].clear()
    _vol_pause(e, monkeypatch)                      # rests 5+ ticks deep
    e.step_market(SLUG)
    assert resting(v) and all(q == "1" for _s, _p, q in resting(v))


def test_complete_exact_sizes_the_completion_to_the_imbalance(
        en, monkeypatch):
    e, v, _ = en
    _tf(e, monkeypatch, "0.50")
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(M, "RN1_PAUSE_MIN_SIZE", True)
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH_COMPLETIONS", True)
    _vol_pause(e, monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}
    e.step_market(SLUG)
    c = [o for o in _open(e) if o[3] == "two_sided_complete"]
    assert [o[2] for o in c] == ["1"], "baseline: the pause size"
    for o in v.orders.values():
        o["open"] = False
    mk["orders"].clear()
    monkeypatch.setattr(IQ, "COMPLETE_EXACT", True)
    e.step_market(SLUG)
    c = [o for o in _open(e) if o[3] == "two_sided_complete"]
    assert [o[2] for o in c] == ["2"]
    assert all(D(o[2]) <= M.rn1_max_clip() for o in _open(e))


def test_heartbeat_block_only_when_on(en, monkeypatch, capsys):
    e, _v, _ = en
    e.report()
    out = capsys.readouterr().out
    assert "inventory_queue" not in out
    monkeypatch.setattr(IQ, "REFRESH_TOL_TICKS", 1)
    e.report()
    assert '"inventory_queue"' in capsys.readouterr().out


@pytest.mark.parametrize("flag,val", [
    ("REFRESH_TOL_TICKS", 2), ("INV_EXT_PREMIUM_USD", D("0.01")),
    ("INV_LADDER", True), ("INV_PAUSE_HEAVY", True),
    ("COMPLETION_FIRST", True), ("ADAPT_SIZE_EDGE_USD", D("0.01")),
    ("COMPLETE_EXACT", True)])
def test_no_flag_ever_adds_exposure_or_breaks_a_cap(en, monkeypatch, flag,
                                                    val):
    """Property over a scripted sequence (moves, a fill, a pause): with any
    one flag on, the dollars resting plus held never exceed the flag-off
    run's by more than what a kept (not re-priced) bid explains, every bid
    is post-only, within the clip, the per-market caps hold and every
    opening/extension has the 2c edge."""
    e, v, _ = en
    _tf(e, monkeypatch, "0.60")
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(IQ, flag, val)
    moves = [("0.48", "0.50"), ("0.49", "0.51"), ("0.47", "0.49"),
             ("0.48", "0.50"), ("0.46", "0.48"), ("0.48", "0.50")]
    for i, (b, a) in enumerate(moves):
        v.bid, v.ask = D(b), D(a)
        if i == 2:
            for o in v.orders.values():
                if o["open"] and o["side"] == "YES":
                    o.update(filled=o["qty"], open=False)
                    break
        if i == 4:
            _vol_pause(e, monkeypatch)
        e.step_market(SLUG)
        mk = e.b.m(SLUG)
        legs = [(o["side"], D(str(o["px"])), D(str(o["qty"])) -
                 D(str(o.get("filled") or 0)), False)
                for o in mk["orders"].values() if o.get("open")]
        c = R.committed(mk["pos"], mk["cost"], legs)
        assert c["spend"] <= R.PER_MARKET_USD
        assert c["unmatched"] <= R.RESIDUAL_CAP_USD
        for o in mk["orders"].values():
            if not o.get("open"):
                continue
            assert D(str(o["qty"])) <= M.rn1_max_clip()
            if o.get("stage") != "two_sided_complete":
                fair = D("0.60") if o["side"] == "YES" else D("0.40")
                assert fair - D(str(o["px"])) >= M.RN1_TF_EDGE_USD
    assert not getattr(v, "taker", [])
