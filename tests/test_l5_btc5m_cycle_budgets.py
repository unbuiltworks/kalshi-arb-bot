"""Position-cycle per-window budgets (offline; simulated venue and clock).

  * four orders that add new risk, hard;
  * beyond them only verified gap-reducing maker orders, a finite budget;
  * a bound on re-sends after an unfilled cancellation;
  * one crossing order, its own slot;
all derived from the durable ledger, so a restart cannot reset any of them.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests.l5_btc5m_inventory_first_admission import lane_env
from tests.test_l5_btc5m_first_check import first_check_env
from tests.test_l5_btc5m_inventory_first_owner_decisions import _package
from tests.test_l5_btc5m_package_inventory_first import COMMON
from tests.test_l5_btc5m_winwin_live_fix2 import T0

UP, DOWN = "UP", "DOWN"
MAKER = COMMON + ["--position-cycle", "--winwin-phased", "2", "--two-sided-open",
                  "--orders-per-window", "4", "--maker-only"]


def maker_env():
    env = lane_env(_package(MAKER)["arm_set"])
    assert X.position_cycle_fault(env, arming=True) is None
    return env


def test_the_constants_are_small_explicit_and_in_one_place():
    assert (X.CYCLE_REDUCING_SEND_BUDGET, X.CYCLE_UNFILLED_REPLACE_LIMIT,
            X.CYCLE_TAKER_SEND_LIMIT, X.WINDOW_ABORT_LIMIT) == (6, 2, 1, 6)
    assert X.CYCLE_BOUNDS == {"last_add_s": 210, "late_from_s": 210,
                              "complete_until_s": 295, "orders_per_window": 4}


def _row(side, *, state=X.CANCELLED, filled="0", post_only=True, klass=None,
         replace=False, abort=False, vid="v", reason="WINWIN_SEED", market="M"):
    r = {"market": market, "side": side, "state": state, "filled_qty": filled,
         "filled_cost": "0", "post_only": post_only, "reason": reason,
         "venue_order_id": None if abort else vid, "created_at": None}
    if klass:
        r[X.CYCLE_CLASS_KEY] = klass
    if replace:
        r[X.CYCLE_REPLACE_KEY] = True
    if abort:
        r["presend_abort"] = {"why": "PRESEND_TOUCH_MOVED"}
    return r


def test_counts_come_from_the_durable_rows_and_survive_a_reload():
    import json
    rows = {
        "open-up": _row(UP, state=X.FILLED, filled="0.5", klass=X.CYCLE_RISK),
        "open-down": _row(DOWN, klass=X.CYCLE_RISK),
        "cover-1": _row(DOWN, klass=X.CYCLE_REDUCE, replace=True),
        "cover-2": _row(DOWN, klass=X.CYCLE_REDUCE, replace=True, state=X.LIVE),
        "no-marker": _row(UP),                                   # unreadable class = new risk
        "aborted": _row(UP, klass=X.CYCLE_RISK, abort=True),
        "aborted-cover": _row(DOWN, klass=X.CYCLE_REDUCE, abort=True),
        "ioc-refused": _row(DOWN, post_only=False, abort=True, reason=X.TAKER_OPEN_COMPLETE_REASON),
        "elsewhere": _row(UP, klass=X.CYCLE_RISK, market="other"),
    }
    for view in (rows, json.loads(json.dumps(rows))):
        assert X.cycle_window_counts(view, "M") == {
            X.CYCLE_RISK: 3, X.CYCLE_REDUCE: 2, X.CYCLE_TAKER: 1, "replaced": 2,
            "aborted": 1, "aborted_reducing": 1}
    # an uncertain or half-written abort is a send, never a free attempt
    rows["aborted"]["state"] = X.UNCERTAIN
    assert X.cycle_window_counts(rows, "M")[X.CYCLE_RISK] == 4


def test_a_resend_is_recognised_only_after_an_unfilled_cancel():
    rows = {"a": _row(UP), "b": _row(DOWN, filled="0.10")}
    assert X.cycle_replaces_unfilled(rows, "M", UP) is True
    assert X.cycle_replaces_unfilled(rows, "M", DOWN) is False        # it filled
    rows["c"] = _row(UP, state=X.LIVE)
    assert X.cycle_replaces_unfilled(rows, "M", UP) is False          # one works now
    rows["d"] = _row(UP, abort=True)                                  # never sent: ignored
    assert X.cycle_replaces_unfilled(rows, "M", UP) is False
    assert X.cycle_replaces_unfilled(rows, "other", UP) is False
    assert X.cycle_replaces_unfilled({"t": _row(UP, post_only=False)}, "M", UP) is False


def _moving(tmp_path, env, *, heavy=None, restart_at=None, steps=5, drift=D(".03")):
    """A book that keeps moving. No fill unless `heavy` names the opening leg
    filled at second 5. Optionally a fresh executor over the same ledger."""
    seen = {"refused": [], "why": [], "restarted": False}

    def path(t):
        n = min(int(t // steps), 6)
        mid = D(".50") - drift * n if heavy != DOWN else D(".50") + drift * n
        if heavy is None:
            mid = D(".50") + drift * (n % 2) * (1 if (n // 2) % 2 == 0 else -1) * 2
        return {"bid": mid - D(".01"), "ask": mid + D(".01"), "age_s": .1}

    def prepare(sim):
        v = sim.venue
        # Bypass only Sim._book's auto-fill rule: no book move fills anything.
        sim.session.book_fn = lambda m: path(sim.clock() - T0.timestamp())

        def wrap(ex):
            step = ex.step

            def traced(**kw):
                t = kw["t_in_window_s"]
                if heavy and t == 5 and "filled" not in seen:
                    oid = next(o for o, r in v.by_oid.items() if r["side"] == heavy)
                    v.fill(oid)
                    seen["filled"] = oid
                out = step(**kw)
                seen["refused"] += [w for w in out.get("refused") or ()]
                seen["why"].append((t, (out.get("winwin") or {}).get("why")))
                if restart_at is not None and t == restart_at and not seen["restarted"]:
                    old = sim.ex
                    new = X.Btc5mExecutor(v, old.ledger_path, old.params, old._now_fn,
                                          old.max_live_orders, old._ev_waiver_fn, old._accum_arm_fn)
                    for field in ("presend_quote", "open_redecide_take", "open_redecide_book",
                                  "book_reread_fn"):
                        if hasattr(old, field):
                            setattr(new, field, getattr(old, field))
                    sim.ex = sim.session.ex = new
                    v.cancel_owner_oracle = new.owns_venue_order_id
                    seen["restarted"] = True
                    seen["sent_at_restart"] = len(v.by_oid)
                    wrap(new)
                return out
            ex.step = traced
        wrap(sim.ex)

    def inspect(sim, out):
        seen["rows"] = {k: dict(r) for k, r in sim.ex.orders().items()}
        seen["counts"] = X.cycle_window_counts(sim.ex._ledger["orders"], next(
            iter(sim.ex._ledger["orders"].values()))["market"])

    r = A.run_scenario(env, "moving_no_fill", path, workdir=str(tmp_path),
                       conservative=D(1), venue=D(10), prepare=prepare, inspect=inspect)
    assert not r.get("error") and r["preflight"] == "PASSED", r.get("error")
    assert r["reconcile"]["qty_match"]
    return r, seen


@pytest.mark.parametrize("limit", [0, 1, 2])
@pytest.mark.parametrize("restart_at", [None, 10, 20])
def test_unfilled_opening_is_not_resent_past_the_bound(tmp_path, monkeypatch, limit, restart_at):
    """The book keeps moving and nothing ever fills. Re-pricing the opening
    stops at the bound, and a restart in the middle changes nothing."""
    monkeypatch.setattr(X, "CYCLE_UNFILLED_REPLACE_LIMIT", limit)
    r, seen = _moving(tmp_path, maker_env(), restart_at=restart_at)
    orders = r["orders"]
    assert all(o["post_only"] for o in orders)
    assert seen["counts"]["replaced"] <= limit
    # without the bound this book draws two re-sends (see the last test here)
    assert len(orders) == 2 + limit and seen["counts"]["replaced"] == limit
    assert seen["counts"][X.CYCLE_RISK] == len(orders) <= 4
    assert sum(1 for x in seen["rows"].values() if x.get(X.CYCLE_REPLACE_KEY)) == seen["counts"]["replaced"]
    assert all(float(q) == 0 for q in r["reconcile"]["rows_qty"].values())
    if restart_at is not None:
        assert seen["restarted"]


@pytest.mark.parametrize("heavy", [UP, DOWN])
@pytest.mark.parametrize("limit", [0, 1, 2])
@pytest.mark.parametrize("restart_at", [None, 10])
def test_unfilled_cover_is_not_chased_past_the_bound(tmp_path, monkeypatch, heavy, limit, restart_at):
    """One opening leg fills; the other side's bid then rises every step and
    the cover never fills. The cover is re-sent at most `limit` times."""
    monkeypatch.setattr(X, "CYCLE_UNFILLED_REPLACE_LIMIT", limit)
    r, seen = _moving(tmp_path, maker_env(), heavy=heavy, restart_at=restart_at, drift=D(".01"))
    orders = r["orders"]
    light = DOWN if heavy == UP else UP
    later = orders[2:]
    assert all(o["post_only"] and o["side"] == light for o in later)
    assert all(D(o["qty"]) <= D(o["inv_before"][heavy]) - D(o["inv_before"][light]) for o in later)
    assert len(later) == seen["counts"]["replaced"] <= limit
    assert seen["counts"][X.CYCLE_REDUCE] == len(later)
    assert seen["counts"][X.CYCLE_TAKER] == 0
    if limit < 2:
        # the unbounded behaviour sends more: the bound is what stopped it
        assert len(later) == limit


def test_without_the_bound_the_same_book_draws_more_resends(tmp_path, monkeypatch):
    monkeypatch.setattr(X, "CYCLE_UNFILLED_REPLACE_LIMIT", 99)
    r, seen = _moving(tmp_path, maker_env(), restart_at=None)
    assert len(r["orders"]) == 4 and seen["counts"]["replaced"] == 2   # the cap of four
    r2, seen2 = _moving(tmp_path / "b", maker_env(), heavy=UP, drift=D(".01"))
    assert seen2["counts"]["replaced"] >= 1


def _planner(**kw):
    cfg = WW.config({"L5_BTC5M_WINWIN_SEED_PARAMS": __import__("json").dumps(
        {"phased": 2, "two_sided_open": True, "max_imbalance_shares": "0.50", "retain_frac": 0.5,
         "last_add_s": 210, "late_from_s": 210, "complete_until_s": 295})})
    base = dict(qty={UP: D(".50"), DOWN: D(0)}, cost={UP: D(".24"), DOWN: D(0)},
                fills=[(UP, D(".50"), D(".24"))], pending=[], own=[], confirmed=[],
                book={"bid": D(".46"), "ask": D(".48"), "bid_shares": D(100), "ask_shares": D(100)},
                t=D(20), cfg=cfg, cap=D(1), peak=D(0), fees=(D(0), D(0), D(0)), slots=2,
                limits={"exposure_usd": D(1), "window_loss_usd": D(".5"), "unmatched_usd": D(".40"),
                        "side_usd": D(1)},
                unsettled=False, stable=True)
    base.update(kw)
    return WW.position_cycle(**base)


def test_planner_keeps_a_resting_cover_when_no_resend_is_left():
    want, tr = _planner()
    assert want, tr
    cover = want[0]
    assert cover["side"] == DOWN and cover["kind"] == "COMPLEMENT"
    resting = (DOWN, cover["qty"], cover["price"] - D(".02"))
    moved, _ = _planner(own=[resting])
    assert moved[0]["price"] == cover["price"]                 # budget left: follows the bid
    for kw in ({"replace_left": 0}, {"reduce_left": 0}):
        kept, tr = _planner(own=[resting], **kw)
        assert [(o["side"], o["qty"], o["price"]) for o in kept] == [resting], tr
    # nothing rests and the last cover was an unfilled cancel: no new one
    none, tr = _planner(replace_left=0, replaces=(DOWN,))
    assert none == [] and tr["why"] == "REPLACEMENT_BUDGET_SPENT"
    none, tr = _planner(reduce_left=0)
    assert none == [] and tr["why"] == "REDUCING_BUDGET_SPENT"


def test_profile_refuses_every_alternative_the_owner_removed():
    env = maker_env()
    bad = X.POSITION_CYCLE_INVALID + ":"
    import json
    params = json.loads(env["L5_BTC5M_WINWIN_SEED_PARAMS"])
    assert (params["last_add_s"], params["late_from_s"], params["complete_until_s"]) == (210, 210, 295)
    for change in ({"last_add_s": 260}, {"late_from_s": 260}, {"complete_until_s": 270},
                   {"last_add_s": 285}, {"complete_until_s": 300},
                   {"last_add_s": 260, "late_from_s": 260, "complete_until_s": 270}):
        lane = dict(env, L5_BTC5M_WINWIN_SEED_PARAMS=json.dumps(dict(params, **change)))
        for arming in (False, True):
            assert X.position_cycle_fault(lane, arming=arming) == bad + "BOUND", change
    for cap in ("8", "5", "3", "", " 4", "04"):
        assert X.position_cycle_fault(dict(env, **{X.WINDOW_ORDER_CAP_ENV: cap})) == bad + "BOUND"
    # the inventory-first selector stays off under this profile
    for value in ("ON", "OFF", "0"):
        assert X.position_cycle_fault(dict(env, **{X.INVENTORY_FIRST_ENV: value})) \
            == bad + X.INVENTORY_FIRST_ENV
    # maker pair ceiling 0.98 cannot be raised
    lane = dict(env, L5_BTC5M_WINWIN_SEED_PARAMS=json.dumps(dict(params, seed_max_pair=0.99)))
    assert X.position_cycle_fault(lane) == bad + "BOUND"


def test_recovery_cannot_be_given_a_retry_or_a_second_order():
    env = first_check_env()
    assert X.position_cycle_fault(env, arming=True) is None
    for key, value in ((X.WW_OPEN_TAKER_RETRY_ENV, "2"), (X.WW_OPEN_TAKER_RETRY_ENV, "3"),
                       (X.WW_OPEN_TAKER_ORDERS_ENV, "2"), (X.TAKER_SLIPPAGE_TICKS_ENV, "1"),
                       (X.WW_OPEN_TAKER_CAP_ENV, "1.16"), (X.WW_OPEN_TAKER_LOSS_ENV, "0.05")):
        assert X.position_cycle_fault(dict(env, **{key: value})), (key, value)
    # without the explicit switch the documents alone grant nothing
    off = dict(env)
    off.pop(X.WW_OPEN_TAKER_ENV)
    assert X.position_cycle_fault(off)
    assert X.ww_open_taker_cfg({k: v for k, v in env.items() if k != X.WW_OPEN_TAKER_ENV}) is None


@pytest.mark.parametrize("book,why", [
    ({}, "FIRST_CHECK_UNRESERVED_FEE"),                          # nobody looked
    ({"fee_coefficient": None}, "FIRST_CHECK_UNRESERVED_FEE"),   # the venue did not say
    ({"fee_coefficient": "n/a"}, "FIRST_CHECK_UNRESERVED_FEE"),
    ({"fee_coefficient": "-0.01"}, "FIRST_CHECK_UNRESERVED_FEE"),
    ({"fee_coefficient": "0.12"}, "FIRST_CHECK_UNRESERVED_FEE"),  # above the reserved coefficient
    ({"fee_coefficient": "0.11"}, None),
    ({"fee_coefficient": "0"}, None),
])
def test_crossing_is_refused_without_a_readable_fee_coefficient(monkeypatch, book, why):
    for k in list(__import__("os").environ):
        if k.startswith("L5_"):
            monkeypatch.delenv(k)
    assert X.first_check_order_fault(book, D(".56"), D(".50"), True) == why
    # a resting maker order is not a crossing: unchanged
    assert X.first_check_order_fault(book, D(".46"), D(".50"), False) is None
    assert X.first_check_order_fault(None, D(".56"), D(".50"), True) == "FIRST_CHECK_BOOK_UNREADABLE"


@pytest.mark.parametrize("budget", [0, 1])
def test_reducing_orders_have_a_finite_budget(tmp_path, monkeypatch, budget):
    """With the reducing budget spent nothing new is sent to cover; the
    order already resting on the light side stays and keeps working."""
    monkeypatch.setattr(X, "CYCLE_REDUCING_SEND_BUDGET", budget)
    r, seen = _moving(tmp_path, maker_env(), heavy=UP, drift=D(".01"), restart_at=10)
    later = r["orders"][2:]
    assert len(later) == seen["counts"][X.CYCLE_REDUCE] == budget
    assert seen["counts"][X.CYCLE_RISK] == 2
    assert any(why in ("IMBALANCE_LIMIT", "AWAIT_CONFIRMED_COVER", "REDUCE_ONLY")
               for _, why in seen["why"])
    # no new risk was added while a gap was open and no cover could be sent
    assert all(D(o["qty"]) <= D(o["inv_before"][UP]) - D(o["inv_before"][DOWN]) for o in later)


@pytest.mark.parametrize("heavy", [UP, DOWN])
@pytest.mark.parametrize("fault", ["miss", "partial", None])
def test_exactly_one_crossing_order_whatever_its_outcome(tmp_path, heavy, fault):
    """The crossing order is its own slot. A miss, a partial fill or a full
    fill all spend it; no budget above can produce a second one."""
    from tests import test_l5_btc5m_first_check_race as R
    r, seen = R._race(tmp_path, heavy, fault=fault)
    takers = [o for o in r["orders"] if not o["post_only"]]
    assert len(takers) == 1 and len(seen["ioc"]) == 1
    light = DOWN if heavy == UP else UP
    assert takers[0]["side"] == light and D(takers[0]["inv_before"][light]) == 0
    assert D(takers[0]["qty"]) <= D(takers[0]["inv_before"][heavy])
    assert takers[0]["reason"] == X.TAKER_OPEN_COMPLETE_REASON and takers[0]["t"] <= 120
    after = r["orders"][r["orders"].index(takers[0]) + 1:]
    assert all(o["post_only"] for o in after)
    assert len(r["orders"]) <= 4 + X.CYCLE_REDUCING_SEND_BUDGET + X.CYCLE_TAKER_SEND_LIMIT


def test_the_crossing_slot_is_enforced_at_placement(tmp_path, monkeypatch):
    """Negative control: with the slot set to zero the same planned crossing
    is refused inside `_place` and nothing crosses."""
    from tests import test_l5_btc5m_first_check_race as R
    monkeypatch.setattr(X, "CYCLE_TAKER_SEND_LIMIT", 0)
    refused = []
    real = X.Btc5mExecutor.step

    def step(self, **kw):
        out = real(self, **kw)
        refused.extend(out.get("refused") or ())
        return out
    monkeypatch.setattr(X.Btc5mExecutor, "step", step)
    try:
        r, seen = R._race(tmp_path, "UP")
    except AssertionError:
        r, seen = None, None
    assert refused and {w["reason"] for w in refused if isinstance(w, dict)} == {"WINDOW_TAKER_LIMIT"}
    assert all(w["order"]["post_only"] is False for w in refused if isinstance(w, dict))
    if r is not None:
        assert all(o["post_only"] for o in r["orders"]) and not seen["ioc"]
