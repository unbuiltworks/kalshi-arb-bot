"""Dynamic-sizing audit + CONTROLLED ASYMMETRIC ACCUMULATION (L5_BTC5M_ASYM_ACCUM; default unset).

Part 1 reproduces WHY `L5_BTC5M_DYNAMIC_SIZING` never resizes anything in the live Win-Win seed package,
beyond the switch being off: (a) on realistic neutral states its robust edge is negative, so it sizes a
maker opening/extend to ZERO; (b) it only resizes the core decision's PLACE orders, which seed mode refuses
wholesale (WINWIN_MODE_OWNS_PLACEMENT); (c) any missing/stale probability zeroes every PLACE.

Part 2 tests the asymmetric accumulation layer on the cheap ladder: off = identical, grows only within the
existing whole-set limits, payoff-vector rule, asymmetry/reversal bounds, fail-closed paths, telemetry.
"""
from __future__ import annotations

import copy
import inspect
from decimal import Decimal as D

import pytest

from src import l5_btc5m_asym_accum as AA
from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_sizing as DS
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from src import l5_btc5m_winwin_seed as WW

UP, DOWN = "UP", "DOWN"
FLAT = {"UP": {"qty": "0", "cost": "0"}, "DOWN": {"qty": "0", "cost": "0"}}
BOOK = {"bid": "0.49", "ask": "0.51", "age_s": 0.1, "bid_shares": "500", "ask_shares": "500"}
#: the live limits (unchanged): unmatched 0.80, window loss 0.80, side 1.20
LIMS = {"unmatched_usd": D("0.80"), "window_loss_usd": D("0.80"), "side_usd": D("1.20")}


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(AA.BUDGET_PATH_ENV, str(tmp_path / "asym_budget.json"))
    for k in (DS.FLAG_ENV, AA.FLAG_ENV, AA.PARAMS_ENV):
        monkeypatch.delenv(k, raising=False)
    AA.reset()
    yield
    AA.reset()


def res(*orders):
    return {"action": "X", "why": "X", "orders": list(orders), "evaluation": {}}


def ds(r, *, p, age=1.0, inv=FLAT, t=30.0, room="0.80"):
    return DS.apply(copy.deepcopy(r), book=BOOK, t_in_window_s=t, inventory=inv, resting=[], p_up=p,
                    p_age_s=age, loss_room_usd=room)


# ======================================================== part 1: dynamic-sizing audit (root cause)
def test_audit_neutral_opening_is_sized_to_zero():
    """Opening at the bid, p = market mid (no predictive edge): robust edge = 0.5 - 0.49 - 0.02 adverse -
    0.10*0.5 uncertainty = -0.06 < 0 -> ratio 0 -> qty 0 -> the opening is DROPPED."""
    out = ds(res(C._place(UP, D("0.49"), D("0.5"), "OPEN")), p="0.50")
    assert not [o for o in out["orders"] if o["op"] == "PLACE"]
    assert out["why"] == "DYNAMIC_SIZING_ZERO:NO_POSITIVE_FEASIBLE_QTY"
    tr = out["dynamic_sizing"]["orders"][0]
    assert D(tr["edge_per_ct"]) < 0 and tr["components"]["ratio"] == "0.0000"
    assert tr["binding"] == "edge_ratio"


def test_audit_edge_needed_to_keep_the_fixed_clip_is_a_forecast():
    """Only a probability >= ~0.61 for a 0.49 bid restores the fixed 0.5 (score >= ref_edge 0.05) -- an
    11-point forecast edge the evidence does not support (p_edge_validated = 0)."""
    def qty(p):
        o = ds(res(C._place(UP, D("0.49"), D("0.5"), "OPEN")), p=p)
        pl = [x for x in o["orders"] if x["op"] == "PLACE"]
        return pl[0]["qty"] if pl else D("0")
    assert qty("0.55") == 0
    assert qty("0.60") < D("0.5")
    assert qty("0.62") >= D("0.5")


def test_audit_missing_or_stale_probability_zeroes_every_place():
    r = res(C._place(UP, D("0.49"), D("0.5"), "OPEN"))
    assert ds(r, p=None)["dynamic_sizing"]["why"] == "P_UNREADABLE"
    assert ds(r, p="0.5", age=30)["dynamic_sizing"]["why"] == "P_STALE"


def test_audit_completion_is_held_at_clip_not_grown():
    """A completion gets floor credit, but without positive robust edge it may keep the clip, never grow."""
    inv = {"UP": {"qty": "0.5", "cost": "0.245"}, "DOWN": {"qty": "0", "cost": "0"}}
    out = ds(res(C._place(DOWN, D("0.45"), D("0.5"), "COMPLETE")), p="0.50", inv=inv)
    pl = [o for o in out["orders"] if o["op"] == "PLACE"]
    assert pl and pl[0]["qty"] <= D("0.5")


def test_audit_seed_mode_refuses_every_core_place_so_sizing_has_no_effect():
    """The sizing layer resizes `decide()`'s PLACE orders; in seed mode the executor refuses each of them
    (WINWIN_MODE_OWNS_PLACEMENT) and the seed builds its own orders (open_qty / ladder / accumulation),
    which never pass through DS.apply. Source-order check of the executor's placement loop."""
    src = inspect.getsource(X)
    i_ref = src.index('"reason": "WINWIN_MODE_OWNS_PLACEMENT"')
    i_seed_env = src.rindex('os.environ.get("L5_BTC5M_WINWIN_SEED")', 0, i_ref)
    assert i_ref - i_seed_env < 300
    assert "l5_btc5m_dynamic_sizing" not in inspect.getsource(WW)


# ======================================================== part 2: asymmetric accumulation
def cfg():
    c = dict(WW.DEFAULTS)
    c.update(early_until_s=D("90"), late_from_s=D("210"), complete_until_s=D("285"), last_add_s=D("285"),
             add_qty=D("0.5"), min_qty=D("0.01"))
    return c


CL = WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: "ON"})


def mkfits(qty, cost, pend=(), fee=D("0")):
    def fits(orders):
        add = [(w["side"], w["qty"], w["price"], w["qty"] * fee) for w in orders]
        return bool(WW.subset_risk(qty, cost, list(pend) + add, LIMS)["ok"])
    return fits


def ladder(*, qty=None, cost=None, up_bid="0.59", slots=1, own=(), fits=None, asym=True, lots=None):
    qty = qty or {UP: D("0.5"), DOWN: D("0.5")}
    cost = cost or {UP: D("0.24"), DOWN: D("0.25")}
    kw = {"asym_ctx": {"pending": [], "limits": LIMS, "market": "m0"}} if asym else {}
    return WW.cheap_ladder(want=[], qty=qty, cost=cost, own=list(own),
                           book={"bid": up_bid, "ask": str(D(up_bid) + D("0.01"))}, t_in_window_s=30,
                           cfg=cfg(), fee=D("0"), slots=slots, open_lots=lots or {UP: [], DOWN: []},
                           fits=fits or mkfits(qty, cost), cl=CL, **kw)


def test_flag_parsing_fail_closed():
    assert AA.mode({}) == "OFF" and AA.mode({AA.FLAG_ENV: "off"}) == "OFF"
    assert AA.mode({AA.FLAG_ENV: "ON"}) == "ON"
    assert AA.mode({AA.FLAG_ENV: "yes"}) == AA.INVALID
    assert AA.params({}) == AA.DEFAULTS
    for bad in ('{"max_mult": 5}', '{"max_ratio": 0.5}', '{"floor_budget_usd": 1}', '{"x": 1}', "[1]",
                '{"max_mult": true}', "nan", '{"max_mult": "NaN"}'):
        assert AA.params({AA.PARAMS_ENV: bad}) == AA.INVALID, bad


def test_off_is_byte_identical_to_the_base_ladder(monkeypatch):
    """Without asym_ctx (what the executor passes with the flag unset) the wrapper returns the base call's
    exact objects; and the executor adds asym_ctx only when the flag is set."""
    qty, cost = {UP: D("0.5"), DOWN: D("0.5")}, {UP: D("0.24"), DOWN: D("0.25")}
    common = dict(want=[], qty=qty, cost=cost, own=[], book={"bid": "0.59", "ask": "0.60"}, t_in_window_s=30,
                  cfg=cfg(), fee=D("0"), slots=4, open_lots={UP: [], DOWN: []}, fits=mkfits(qty, cost), cl=CL)
    a = WW.cheap_ladder(**common)
    b = WW._cheap_ladder_base(**common)
    assert repr(a) == repr(b)
    src = inspect.getsource(X.Executor._winwin_cheap_ladder) if hasattr(X, "Executor") else inspect.getsource(X)
    assert 'if _AA.mode() != "OFF":' in src


def test_off_and_on_runner_step_field():
    assert R.asym_accum_step_fields({"winwin": {"cheap_ladder": {"why": "OK"}}}) == {}
    assert R.asym_accum_step_fields({}) == {}
    got = R.asym_accum_step_fields({"winwin": {"cheap_ladder": {"asym": {"why": "KEEP", "reversals": 1}}}})
    assert got == {"asym_accum": {"why": "KEEP", "reversals": 1}}


def test_on_grows_heavy_rung_within_floor_budget_and_limits(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    base, _ = ladder(asym=False)
    out, tr = ladder()
    a = tr["asym"]
    b0 = [o for o in base if o["kind"] == "LADDER_RUNG"][0]
    o1 = [o for o in out if o["kind"] == "LADDER_RUNG"][0]
    assert (o1["side"], o1["price"], o1["post_only"]) == (b0["side"], b0["price"], True)
    assert b0["qty"] < o1["qty"] <= b0["qty"] * 2
    assert a["decision"] == "GROW" and a["why"] == "FLOOR_IN_BUDGET_BEST_IMPROVED"
    assert D(a["floor_after"]) >= D(a["floor_before"]) - D("0.05")
    assert D(a["best_after"]) > D(a["best_before"])
    for k in ("reversals", "asym_ratio_before", "asym_ratio_after", "floor_before", "floor_after",
              "qty_base", "qty", "why", "decision"):
        assert k in a
    assert len(out) == len(base)


def test_growth_never_exceeds_existing_limits(monkeypatch):
    """With a much larger multiplier allowed by the rule, the whole-set `fits` (0.80/0.80/1.20) binds."""
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    monkeypatch.setenv(AA.PARAMS_ENV, '{"max_mult": 3, "max_ratio": 4, "floor_budget_usd": 0.20}')
    qty, cost = {UP: D("0.5"), DOWN: D("0.5")}, {UP: D("0.24"), DOWN: D("0.25")}
    tight = {"unmatched_usd": D("0.05"), "window_loss_usd": D("0.05"), "side_usd": D("1.20")}

    def fits(orders):
        add = [(w["side"], w["qty"], w["price"], D("0")) for w in orders]
        return bool(WW.subset_risk(qty, cost, add, tight)["ok"])
    out, tr = ladder(fits=fits)
    for o in out:
        assert fits([o])
    assert WW.subset_risk(qty, cost, [(o["side"], o["qty"], o["price"], D("0")) for o in out], tight)["ok"]


def test_floor_budget_zero_blocks_heavier_side(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    monkeypatch.setenv(AA.PARAMS_ENV, '{"floor_budget_usd": 0}')
    base, _ = ladder(asym=False)
    out, tr = ladder()
    assert repr(out) == repr(base)
    assert tr["asym"]["decision"] == "KEEP" and tr["asym"]["why"] == "FLOOR_BUDGET_EXCEEDED"


def test_complement_on_light_side_grows_because_floor_improves(monkeypatch):
    """UP heavy (0.8 vs 0.5): the DOWN ladder rung is a complement; growing it raises the filled floor."""
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    monkeypatch.setenv(AA.PARAMS_ENV, '{"floor_budget_usd": 0}')
    qty, cost = {UP: D("0.8"), DOWN: D("0.5")}, {UP: D("0.40"), DOWN: D("0.25")}
    out, tr = ladder(qty=qty, cost=cost, lots={UP: [(D("0.3"), D("0.5"))], DOWN: []})
    a = tr["asym"]
    assert a["side"] == DOWN
    assert a["decision"] == "GROW" and a["why"] == "FLOOR_IMPROVED"
    assert D(a["floor_after"]) >= D(a["floor_before"])


def test_asymmetry_ratio_bound(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    monkeypatch.setenv(AA.PARAMS_ENV, '{"max_ratio": 1}')
    base, _ = ladder(asym=False)
    out, tr = ladder()
    assert repr(out) == repr(base) and tr["asym"]["why"] == "ASYM_RATIO_BOUND"


def test_reversal_bound_and_counter(monkeypatch):
    AA.note_market("m0")  # same market as ladder(): reversals are per market
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    seq = [{UP: D("1"), DOWN: D("0.5")}, {UP: D("0.5"), DOWN: D("1")}] * 3
    counts = [AA.note_heavy(t) for t in seq]
    assert counts == [0, 1, 2, 3, 4, 5]
    base, _ = ladder(asym=False)
    out, tr = ladder()
    assert tr["asym"]["why"] == "REVERSAL_BOUND" and repr(out) == repr(base)
    assert AA.note_heavy({UP: D("0"), DOWN: D("0")}) == 0


def test_invalid_flag_or_params_never_grow(monkeypatch):
    base, _ = ladder(asym=False)
    monkeypatch.setenv(AA.FLAG_ENV, "maybe")
    out, tr = ladder()
    assert repr(out) == repr(base) and tr["asym"]["why"] == "FLAG_INVALID_NO_GROWTH"
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    monkeypatch.setenv(AA.PARAMS_ENV, "{bad")
    out, tr = ladder()
    assert repr(out) == repr(base) and tr["asym"]["why"] == "PARAMS_INVALID_NO_GROWTH"


def test_error_fails_closed_to_base(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    base, _ = ladder(asym=False)

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(AA, "extend", boom)
    out, tr = ladder()
    assert repr(out) == repr(base) and tr["asym"]["why"] == "ERROR_NO_GROWTH"


def test_resting_rung_is_never_grown(monkeypatch):
    """A rung re-quoted at a price we already rest at keeps its quantity (no cancel/replace churn)."""
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    out, tr = ladder(own=[(DOWN, D("0.12"), D("0.35"))])
    assert tr["asym"]["why"] == "NO_NEW_RUNG"


def test_no_probability_or_reward_is_read():
    src = inspect.getsource(AA)
    assert "p_up" not in src and "reward" not in src.replace("NO reward or rebate credit", "")
    assert WW.SURPLUS_DEFAULTS["p_edge_validated"] == 0


# ------------------------------------------------ cumulative per-window floor budget
def test_window_floor_budget_param_defaults_and_bounds():
    assert AA.params({})["window_floor_budget_usd"] == D("0.05")
    assert AA.params({AA.PARAMS_ENV: '{"floor_budget_usd": 0.1}'})["window_floor_budget_usd"] == D("0.1")
    assert AA.params({AA.PARAMS_ENV: '{"window_floor_budget_usd": 0.2}'})["window_floor_budget_usd"] == D("0.2")
    for bad in ('{"window_floor_budget_usd": 0.21}', '{"window_floor_budget_usd": -0.01}',
                '{"window_floor_budget_usd": true}'):
        assert AA.params({AA.PARAMS_ENV: bad}) == AA.INVALID, bad


def _grow(market="m1"):
    qty, cost = {UP: D("0.5"), DOWN: D("0.5")}, {UP: D("0.24"), DOWN: D("0.25")}
    return WW.cheap_ladder(want=[], qty=qty, cost=cost, own=[], book={"bid": "0.59", "ask": "0.60"},
                           t_in_window_s=30, cfg=cfg(), fee=D("0"), slots=1, open_lots={UP: [], DOWN: []},
                           fits=mkfits(qty, cost), cl=CL,
                           asym_ctx={"pending": [], "limits": LIMS, "market": market})


def test_window_floor_budget_is_cumulative_and_refuses_once_spent(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    base, _ = ladder(asym=False)
    spent, grows = D("0"), 0
    for _ in range(20):
        out, tr = _grow()
        a = tr["asym"]
        if a.get("decision") == "GROW":
            grows += 1
            spent += D(a["floor_before"]) - D(a["floor_after"])
            assert D(a["window_floor_spent_after"]) <= D("0.05")
        else:
            assert repr(out) == repr(base)
            assert a["why"] in ("WINDOW_FLOOR_BUDGET_SPENT", "WINDOW_FLOOR_BUDGET_EXCEEDED")
    assert grows >= 1 and spent <= D("0.05") + D("0.0001")
    assert AA.STATE["floor_spent"] <= D("0.05")
    assert tr["asym"]["decision"] == "KEEP"


def test_window_floor_budget_zero_blocks_and_resets_per_market(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    monkeypatch.setenv(AA.PARAMS_ENV, '{"window_floor_budget_usd": 0}')
    _, tr = _grow()
    assert tr["asym"]["why"] == "WINDOW_FLOOR_BUDGET_SPENT"
    monkeypatch.delenv(AA.PARAMS_ENV)
    for _ in range(20):
        _, tr = _grow("m1")
    assert tr["asym"]["decision"] == "KEEP"
    _, tr = _grow("m2")
    assert tr["asym"]["decision"] == "GROW" and tr["asym"]["window_floor_spent"] == "0.0000"
    #: going flat does not refill the budget within a market
    AA.STATE["floor_spent"] = D("0.05")
    AA.note_heavy({UP: D("0"), DOWN: D("0")})
    assert AA.STATE["floor_spent"] == D("0.05")


def test_window_floor_budget_corrupt_state_fails_closed(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    base, _ = ladder(asym=False)
    _grow("m1")
    AA.STATE["floor_spent"] = D("NaN")
    out, tr = _grow("m1")
    assert repr(out) == repr(base) and tr["asym"]["why"] == "ERROR_NO_GROWTH"


# ======================================== release review: DURABLE cumulative floor budget (2026-12-20)
import importlib  # noqa: E402
import json as _json  # noqa: E402
import os as _os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402


def _spend_all(market="m1"):
    for _ in range(20):
        _grow(market)
    return AA.durable_spent(market)


def test_budget_charged_durably_on_admission(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    _, tr = _grow("m1")
    assert tr["asym"]["decision"] == "GROW" and tr["asym"]["why"] == "FLOOR_IN_BUDGET_BEST_IMPROVED"
    on_disk = AA.durable_spent("m1")
    assert on_disk > 0 and on_disk == D(tr["asym"]["window_floor_spent_after"])
    js = _json.load(open(AA.budget_path()))
    assert D(js["markets"]["m1"]) == on_disk


def test_budget_survives_process_restart_in_memory_reset_and_module_reload(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    spent = _spend_all("m1")
    assert spent > D("0.04")
    AA.reset()                                    # what a restart does to the in-memory STATE
    _, tr = _grow("m1")
    assert tr["asym"]["decision"] == "KEEP" and D(tr["asym"]["window_floor_spent"]) == spent
    mod = importlib.reload(AA)                    # brand-new module globals
    assert mod.STATE["floor_spent"] == 0
    _, tr = _grow("m1")
    assert tr["asym"]["decision"] == "KEEP"


def test_budget_survives_a_real_second_process(monkeypatch, tmp_path):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    spent = _spend_all("m1")
    code = ("from src import l5_btc5m_asym_accum as AA;"
            "print(AA.note_market('m1'), AA.durable_spent('m2'))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60,
                         cwd=_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))),
                         env=dict(_os.environ)).stdout.split()
    assert D(out[0]) == spent and D(out[1]) == 0


@pytest.mark.parametrize("garbage", ["{not json", "[]", '{"markets": {"m1": "-1"}}', '{"markets": {"m1": "NaN"}}',
                                     '{"markets": {"m1": "abc"}}', '{"v": 1}'])
def test_unreadable_or_corrupt_budget_fails_closed(monkeypatch, garbage):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    base, _ = ladder(asym=False)
    open(AA.budget_path(), "w").write(garbage)
    out, tr = _grow("m1")
    assert repr(out) == repr(base) and tr["asym"]["why"] == "ERROR_NO_GROWTH"


def test_unwritable_budget_fails_closed_no_growth(monkeypatch, tmp_path):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    blocker = tmp_path / "afile"
    blocker.write_text("x")
    monkeypatch.setenv(AA.BUDGET_PATH_ENV, str(blocker / "sub" / "b.json"))   # parent is a file
    base, _ = ladder(asym=False)
    out, tr = _grow("m1")
    assert repr(out) == repr(base) and tr["asym"]["why"] == "ERROR_NO_GROWTH"


def test_missing_market_slug_fails_closed(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    base, _ = ladder(asym=False)
    for m in (None, "", "  "):
        out, tr = _grow(m)
        assert repr(out) == repr(base) and tr["asym"]["why"] == "ERROR_NO_GROWTH"


def test_pending_then_cancelled_order_stays_charged(monkeypatch):
    """Charged when the grown rung is admitted (before any fill). The order then never fills and is
    cancelled -- confirmed or uncertain -- so it is absent from `pending`: nothing is refunded."""
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    _, tr = _grow("m1")
    charged = AA.durable_spent("m1")
    assert tr["asym"]["decision"] == "GROW" and charged > 0
    # uncertain cancel: the order is still reported outstanding; confirmed cancel: it is gone
    for pend in ([(UP, D("1.0"), D("0.59"), D("0"))], []):
        qty, cost = {UP: D("0.5"), DOWN: D("0.5")}, {UP: D("0.24"), DOWN: D("0.25")}
        WW.cheap_ladder(want=[], qty=qty, cost=cost, own=[], book={"bid": "0.59", "ask": "0.60"},
                        t_in_window_s=30, cfg=cfg(), fee=D("0"), slots=1, open_lots={UP: [], DOWN: []},
                        fits=mkfits(qty, cost, pend), cl=CL,
                        asym_ctx={"pending": pend, "limits": LIMS, "market": "m1"})
        assert AA.durable_spent("m1") >= charged
    assert not any(n in dir(AA) for n in ("refund", "release", "uncharge"))


def test_circumvention_paths_cannot_reset_the_budget(monkeypatch):
    monkeypatch.setenv(AA.FLAG_ENV, "ON")
    spent = _spend_all("m1")
    assert spent > D("0.04")

    def still_spent():
        _, tr = _grow("m1")
        assert tr["asym"]["decision"] == "KEEP", tr["asym"]
        assert D(tr["asym"]["window_floor_spent"]) >= spent

    # 1. going flat
    AA.note_heavy({UP: D("0"), DOWN: D("0")})
    still_spent()
    # 2. reversal-counter reset (flip heavy side back and forth, then flat)
    for t in ({UP: D("2"), DOWN: D("1")}, {UP: D("1"), DOWN: D("2")}, {UP: D("0"), DOWN: D("0")}):
        AA.note_heavy(t)
    AA.STATE["reversals"] = 0
    still_spent()
    # 3. parameter reload (explicit defaults, then a smaller cap, then unset again)
    for raw in ('{"window_floor_budget_usd": 0.05, "floor_budget_usd": 0.05}', '{"max_mult": 3}', ""):
        monkeypatch.setenv(AA.PARAMS_ENV, raw)
        still_spent()
    monkeypatch.delenv(AA.PARAMS_ENV)
    # 4. a new STATE object / in-memory zeroing
    monkeypatch.setattr(AA, "STATE", {"heavy": None, "reversals": 0, "market": None, "floor_spent": D("0")})
    still_spent()
    AA.STATE["floor_spent"] = D("0")
    still_spent()
    AA.reset()
    still_spent()
    # 5. visiting another market and coming back
    _grow("m2")
    still_spent()
    # only a genuinely new slug starts at zero
    _, tr = _grow("m3")
    assert tr["asym"]["decision"] == "GROW" and tr["asym"]["window_floor_spent"] == "0.0000"


def test_flags_off_never_touch_the_budget_ledger(monkeypatch):
    """Baseline parity: flag unset => the executor passes no asym_ctx, extend/charge are never reached and
    no file is created."""
    monkeypatch.setattr(AA, "extend", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    monkeypatch.setattr(AA, "charge", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    a, ta = ladder(asym=False)
    b, tb = WW._cheap_ladder_base(want=[], qty={UP: D("0.5"), DOWN: D("0.5")},
                                  cost={UP: D("0.24"), DOWN: D("0.25")}, own=[],
                                  book={"bid": "0.59", "ask": "0.60"}, t_in_window_s=30, cfg=cfg(), fee=D("0"),
                                  slots=1, open_lots={UP: [], DOWN: []},
                                  fits=mkfits({UP: D("0.5"), DOWN: D("0.5")}, {UP: D("0.24"), DOWN: D("0.25")}),
                                  cl=CL)
    assert repr((a, ta)) == repr((b, tb)) and "asym" not in ta
    assert AA.mode() == "OFF" and not _os.path.exists(AA.budget_path())
