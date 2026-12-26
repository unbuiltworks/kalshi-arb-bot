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
            "aborted": 1, "aborted_reducing": 1, "sent": 5}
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
    """REWRITTEN for the chronological limit: the budget bounds the reducing
    sends that come AFTER the limit was reached. To reach it with the two
    opening sends the enforcement figure is read as 2 here (the profile
    itself still requires 4); the cover is then the first send beyond it."""
    monkeypatch.setattr(X, "CYCLE_REDUCING_SEND_BUDGET", budget)
    monkeypatch.setattr(X, "window_order_cap", lambda: (2, None))
    r, seen = _moving(tmp_path, maker_env(), heavy=UP, drift=D(".01"), restart_at=10)
    later = r["orders"][2:]
    assert len(later) == budget and seen["counts"]["sent"] == 2 + budget
    assert all(o["side"] == DOWN and D(o["qty"]) <= D(".50") for o in later)
    if not budget:
        assert "WINDOW_REDUCING_BUDGET" not in str(seen["refused"])   # the planner never asks


def test_a_reducing_order_inside_the_limit_is_one_of_the_four(tmp_path):
    """Opening legs, then the cover of the unfilled leg: three sends, the third
    is reducing and still counts toward the four."""
    r, seen = _moving(tmp_path, maker_env(), heavy=UP, drift=D(".01"), restart_at=10)
    assert len(r["orders"]) == seen["counts"]["sent"] == 3
    assert seen["counts"][X.CYCLE_REDUCE] == 1 and seen["counts"][X.CYCLE_RISK] == 2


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


# ---- terminal fee verification of the crossing order ----

def _ioc(filled="0.50", price="0.53", **kw):
    r = _row(DOWN, post_only=False, reason=X.TAKER_OPEN_COMPLETE_REASON,
             state=X.FILLED if filled == "0.50" else X.CANCELLED, filled=filled)
    r.update(price=price, **kw)
    return r


def _fee_state(row, **kw):
    import json
    rows = {"open-up": _row(UP, state=X.FILLED, filled="0.5", klass=X.CYCLE_RISK), "ioc": row}
    a = X.cycle_recovery_fee_state(rows, "M", **kw)
    assert a == X.cycle_recovery_fee_state(json.loads(json.dumps(rows)), "M", **kw)   # durable
    return a


def test_reserved_maximum_is_the_formula_fee_at_the_limit():
    # .11 * .50 * .53 * .47 = .0137 -> .02 ; a .25 partial: .0069 -> .01
    assert _fee_state(_ioc(venue_fees_terminal="0.02"))["rows"][0]["reserved_max"] == "0.02"
    assert _fee_state(_ioc(filled="0.25"))["rows"][0]["reserved_max"] == "0.01"


@pytest.mark.parametrize("stated,state,counted", [
    ("0.02", X.RECOVERY_FEE_VERIFIED, "0.02"),       # present and equal to the reserve
    ("0.01", X.RECOVERY_FEE_VERIFIED, "0.01"),
    ("0", X.RECOVERY_FEE_VERIFIED, "0"),             # a stated zero is evidence of zero
    ("0.03", X.RECOVERY_FEE_EXCEEDED, "0.03"),       # higher than reserved
    (None, X.RECOVERY_FEE_UNVERIFIED, "0.02"),       # missing: NOT zero, the reserved maximum
    ("n/a", X.RECOVERY_FEE_UNVERIFIED, "0.02"),
    ("-0.01", X.RECOVERY_FEE_UNVERIFIED, "0.02"),
])
def test_terminal_fee_is_verified_against_the_reserve(stated, state, counted):
    row = _ioc() if stated is None else _ioc(venue_fees_terminal=stated)
    out = _fee_state(row)
    assert out["state"] == state and D(out["rows"][0]["counted"]) == D(counted)


def test_fee_missing_on_a_partial_fill_is_unverified_not_zero():
    out = _fee_state(_ioc(filled="0.25", venue_fees="0"))      # a non-terminal zero is no evidence
    assert out["state"] == X.RECOVERY_FEE_UNVERIFIED and out["rows"][0]["counted"] == "0.01"


def test_a_fee_arriving_on_a_later_read_is_counted_once():
    row = _ioc()
    assert _fee_state(row)["state"] == X.RECOVERY_FEE_UNVERIFIED
    row.update(venue_fees="0.02", venue_fees_terminal="0.02")          # the later terminal read
    for _ in range(3):                                                # read again: same row, same amount
        out = _fee_state(row)
        assert out["state"] == X.RECOVERY_FEE_VERIFIED
        assert [r["counted"] for r in out["rows"]] == ["0.02"]


@pytest.mark.parametrize("cost_down,state", [
    ("0.285", X.RECOVERY_FEE_VERIFIED),      # .24 + .285 - .50 = .025 <= .04
    ("0.30", X.RECOVERY_FEE_VERIFIED),       # exactly .04
    ("0.305", X.RECOVERY_FEE_EXCEEDED),      # .045 > .04
])
def test_actual_fill_and_fee_are_checked_against_the_loss_bound(cost_down, state):
    out = _fee_state(_ioc(venue_fees_terminal="0.02"),
                     qty={UP: D(".50"), DOWN: D(".50")},
                     cost={UP: D(".24"), DOWN: D(cost_down)}, max_loss=D(".04"))
    assert out["state"] == state


def test_no_crossing_fill_means_nothing_to_verify():
    assert _fee_state(_ioc(filled="0"))["state"] == X.RECOVERY_FEE_NONE
    assert _fee_state(_row(DOWN, klass=X.CYCLE_REDUCE))["state"] == X.RECOVERY_FEE_NONE


def test_an_attempt_whose_abort_is_not_confirmed_counts_as_sent():
    unknown = _row(UP, klass=X.CYCLE_RISK, abort=True)
    unknown["venue_order_id"] = "maybe-live"            # the venue may hold it
    half = _row(UP, klass=X.CYCLE_RISK, abort=True)
    half["presend_abort"] = True                         # marker without a readable reason
    rows = {"a": unknown, "b": half, "c": _row(DOWN, klass=X.CYCLE_RISK, abort=True)}
    n = X.cycle_window_counts(rows, "M")
    assert n["sent"] == 2 and n["aborted"] == 1 and n[X.CYCLE_RISK] == 2
    assert X._window_counts(rows, "M") == (2, 1)


def test_planner_withdraws_a_resting_add_when_the_fee_state_stops_new_risk():
    """Balanced with surplus: an add rests. With the stop, the planner wants
    nothing (so the executor cancels the resting add); with a gap, only the
    cover stays wanted."""
    even = dict(qty={UP: D(".50"), DOWN: D(".50")}, cost={UP: D(".24"), DOWN: D(".23")},
                fills=[(UP, D(".50"), D(".24")), (DOWN, D(".50"), D(".23"))])
    want, tr = _planner(**even)
    assert [o["kind"] for o in want] and all(o["kind"] == "EXTEND" for o in want), tr
    resting = [(o["side"], o["qty"], o["price"]) for o in want]
    kept, _ = _planner(own=resting, **even)
    assert [(o["side"], o["qty"], o["price"]) for o in kept] == resting
    stopped, tr = _planner(own=resting, no_new_risk=True, **even)
    assert stopped == [] and tr["why"] == "RECOVERY_FEE_STOP"
    # with a gap the cover is still wanted, and nothing else
    cover, tr = _planner(no_new_risk=True)
    assert [o["kind"] for o in cover] == ["COMPLEMENT"] and cover[0]["side"] == DOWN


# ---- the reducing class is decided at send time, net of working quantity ----

def _bare(inv, rows):
    ex = X.Btc5mExecutor.__new__(X.Btc5mExecutor)
    ex._ledger = {"orders": rows, "inventory": {"M": {s: {"qty": q, "cost": "0"} for s, q in inv.items()}}}
    return ex


def test_reducing_means_within_the_confirmed_gap_net_of_working_quantity(monkeypatch):
    monkeypatch.setenv(X.POSITION_CYCLE_ENV, "ON")
    ex = _bare({UP: "0.50", DOWN: "0"}, {})
    assert ex._order_class("M", DOWN, D(".50")) == ("COMPLETE", True)
    assert ex._order_class("M", DOWN, D(".51"))[1] is False          # larger than the gap
    assert ex._order_class("M", UP, D(".01"))[1] is False            # the heavy side
    # a cover of .30 already rests unfilled on the light side: only .20 is left
    working = {"c": dict(_row(DOWN, state=X.LIVE), qty="0.30", price="0.45")}
    ex = _bare({UP: "0.50", DOWN: "0"}, working)
    assert ex._order_class("M", DOWN, D(".20"))[1] is True
    assert ex._order_class("M", DOWN, D(".21"))[1] is False
    assert ex._order_class("M", DOWN, D(".50"))[1] is False
    # the same resting cover once cancelled no longer counts
    working["c"]["state"] = X.CANCELLED
    assert ex._order_class("M", DOWN, D(".50"))[1] is True


def test_a_fill_between_decision_and_send_turns_a_cover_into_new_risk(tmp_path, monkeypatch):
    """The planner decides a .50 cover of the light side. Before `_place`
    runs, .30 of that side is booked (a fill arriving in between): the gap is
    .20, the order is no longer reducing. It is classed as new risk at send
    time and, the limit being reached, refused: it is not sent."""
    monkeypatch.setattr(X, "window_order_cap", lambda: (2, None))    # the two opening sends reach it
    real = X.Btc5mExecutor._place
    seen_place = {}

    def place(self, market, order, *a, **kw):
        held = (self._ledger["inventory"].get(market) or {}).get(UP) or {}
        if order.get("side") == DOWN and D(str(held.get("qty", "0"))) > 0 and "done" not in seen_place:
            seen_place["done"] = True
            legs = self._ledger["inventory"][market]
            assert DOWN not in legs                       # nothing booked on the light side yet
            seen_place["exempt_at_decision"] = self._cap_exempt(market, order["side"], order["qty"])
            legs[DOWN] = {"qty": "0.30", "cost": "0.1440"}   # the fill that arrived in between
            seen_place["exempt_at_send"] = self._cap_exempt(market, order["side"], order["qty"])
            n = len(self._ledger["orders"])
            try:
                out = real(self, market, order, *a, **kw)
            finally:
                del legs[DOWN]                            # keep the simulated venue and ledger agreed
            seen_place["rows_added"] = len(self._ledger["orders"]) - n
            seen_place["order"] = dict(order)
            return out
        return real(self, market, order, *a, **kw)
    monkeypatch.setattr(X.Btc5mExecutor, "_place", place)
    r, seen = _moving(tmp_path, maker_env(), heavy=UP, drift=D(".01"))
    assert seen_place["exempt_at_decision"] is True and seen_place["exempt_at_send"] is False
    assert seen_place["rows_added"] == 0                              # nothing recorded, nothing sent
    reasons = [w.get("reason") if isinstance(w, dict) else w for w in seen["refused"]]
    assert "WINDOW_ORDER_CAP" in reasons and "WINDOW_REDUCING_BUDGET" not in reasons
    assert D(seen_place["order"]["qty"]) == D(".50")
