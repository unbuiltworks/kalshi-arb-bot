"""Inventory-first: the second review's confirmed items, as tests (offline; SCRIPTED SIMULATION throughout).

  1. PARTIAL FILL   an order whose SMALLEST fill is charged the whole reserved commission may not take the
                    bought side's settlement below the threshold (retention, or the seed loss budget): such an
                    order is shrunk or not sent, and an order already resting is no longer admitted.
  2. CAP AT RUN TIME  the mode does not run without a window order cap from 1 to 4.
  3. COMPLEMENT CHURN a resting complement the policy still admits is kept, not cancelled to follow the bid.
  4. COUNT BUDGETS  the completing order's class budget may not be set; a flat total, when set, must cover the
                    windows.
  7-11.             exact "ON" for the three shared-path switches, the four taker numbers refused at "0", the
                    quantity-aware cap exemption, no order from an off-grid book, the venue's stated minimum.
  12.               what is reserved before the venue has stated a commission (documented residual).

Each test of a fix also shows the behaviour WITHOUT it (the helper or branch is disabled for that check), so
it fails if the fix is removed. Nothing here is a trading result.
"""
import inspect
import json
import random
import textwrap
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_inventory_first_owner_decisions as OD
from tests import test_l5_btc5m_inventory_first_review_mechanism as M
from tests import test_l5_btc5m_package_inventory_first as TP
from tests import test_l5_btc5m_winwin_live_fix2 as F

UP, DOWN = "UP", "DOWN"
ZERO, CENT = D("0"), D("0.01")
CFG, LIMITS = M.CFG, M.LIMITS
BAD = X.INVENTORY_FIRST_INVALID + ":"
CAP = X.WINDOW_ORDER_CAP_ENV


@pytest.fixture(autouse=True)
def _no_stage_left_selected():
    P.set_stage(None)
    yield
    P.set_stage(None)


def _without_least_fill(monkeypatch):
    """The proposer as it was before the fix: the smallest-fill condition always holds."""
    monkeypatch.setattr(IF, "least_fill_payoff", lambda *a, **k: D("1000"))


# ============================================================ 1. the smallest fill with the whole commission
#: the review's state: UP 0.50 for 0.23, DOWN 1.00 for 0.245; best floor 0.04 -> threshold 0.020; the venue
#: has stated 0.01 an order. Floor now 0.025.
REVIEW_STATE = [(UP, D(".5"), D(".23")), (DOWN, D("1"), D(".245"))]
REVIEW_KW = dict(book={"bid": ".67", "ask": ".68"}, t=100, observed_peak=D(".04"), fee_per_order=D(".01"))


def test_a_complement_whose_smallest_fill_breaches_retention_is_not_sent(monkeypatch):
    order, tr = M.unit(REVIEW_STATE, **REVIEW_KW)
    assert tr["floor"] == "0.025" and tr["threshold"] == "0.020"
    assert order is None or order["kind"] != "IMPROVE_FLOOR"
    #: ... and the same order, already resting, is no longer one the policy admits
    _o, tr = M.unit(REVIEW_STATE, resting=(UP, D(".38"), D(".67")), **REVIEW_KW)
    assert tr["resting"] == "PARTIAL_FILL_FLOOR"
    #: 0.01 share at 0.67 with the whole 0.01: 0.025 + 0.0033 - 0.01 = 0.0183 < 0.020
    assert IF.least_fill_payoff(UP, D(".5"), D(".67"), D(".01"), {UP: D(".5"), DOWN: D("1")},
                                {UP: D(".23"), DOWN: D(".245")}) == D("0.0183")
    #: WITHOUT THE FIX the proposer sends exactly the order the review found
    with monkeypatch.context() as mp:
        _without_least_fill(mp)
        order, tr = M.unit(REVIEW_STATE, **REVIEW_KW)
        #: (0.38, not 0.50: the 0.50 per-side limit of this test lane, as the review noted)
        assert (order["kind"], order["side"], order["qty"], order["price"]) == (
            "IMPROVE_FLOOR", UP, D(".38"), D(".67"))
        assert tr["reserved_floor"] == "0.025"                   # the whole-fill check saw no problem


def test_a_commission_proportional_to_the_fill_is_not_refused():
    """A per-share rate scales with the quantity, so the smallest fill carries the smallest commission... but
    the reserve of the WHOLE order is what is charged against its smallest fill here (conservative): with a
    rate of 0.02 a share the order is SHRUNK until its reserve fits the room above the threshold; with no
    commission it is sent whole (0.40: the per-side limit of this test lane)."""
    order, _ = M.unit(REVIEW_STATE, **dict(REVIEW_KW, fee_per_order=ZERO))
    assert (order["kind"], order["qty"], order["price"]) == ("IMPROVE_FLOOR", D(".40"), D(".67"))
    order, tr = M.unit(REVIEW_STATE, **dict(REVIEW_KW, fee_per_order=ZERO, fee_rate=D(".02")))
    #: 0.005 of room above the threshold, plus the 0.0033 the smallest fill itself pays that side
    assert order["kind"] == "IMPROVE_FLOOR" and ZERO < order["qty"] < D(".40")
    assert D(tr["reserved_fee"]) - CENT * (1 - D(".67")) <= D(".005")
    assert D(tr["reserved_fee"]) == order["qty"] * D(".02")


def _metrics(qty, cost):
    total = cost[UP] + cost[DOWN]
    h = UP if qty[UP] >= qty[DOWN] else DOWN
    l_ = DOWN if h == UP else UP
    return {"floor": min(qty.values()) - total, "exposure": total, "side": max(cost.values()),
            "unmatched": (qty[h] - qty[l_]) * cost[h] / qty[h] if qty[h] > 0 else ZERO}


def _drive(seed, fee, model, readmit, fills_per_order=3):
    """One scripted window on the PURE proposer. Every order fills in up to `fills_per_order` pieces, the
    first of them 0.01 share half the time. `model` PER_ORDER: the venue charges `fee` once, on the first
    piece; PER_FILL: on every piece. `readmit`: between two pieces the remainder is put to the policy again
    as its resting order (as the executor does every step) and withdrawn when it is not admitted.

    Returns the worst margin seen: min over every state after a piece of
      floor - threshold in force, 0.40 - unmatched, 0.50 - side, 1.00 - exposure, floor + 0.50 (window loss)
    each with its name. A negative margin is a breach."""
    rng = random.Random(seed)
    qty, cost, peak, t = {UP: ZERO, DOWN: ZERO}, {UP: ZERO, DOWN: ZERO}, ZERO, 0
    worst = {"floor": D("9"), "unmatched": D("9"), "side": D("9"), "exposure": D("9"), "window": D("9"),
             "orders": 0, "pieces": 0, "improve": 0}

    def ask(resting=None):
        return IF.propose(qty=dict(qty), cost=dict(cost), pending=[], fills=[], book=book, t_in_window_s=t,
                          cfg=CFG, cap_usd=D(1), limits=LIMITS, observed_peak=peak, fee_per_order=fee,
                          resting=resting)
    while True:
        t += rng.choice([5, 10, 20, 30])
        if t >= 290:
            return worst
        bid = D(rng.randrange(1, 98)) * CENT
        book = {"bid": str(bid), "ask": str(min(D(".99"), bid + CENT * rng.choice([1, 1, 2, 3, 8])))}
        order, tr = ask()
        if order is None:
            continue
        worst["orders"] += 1
        worst["improve"] += order["kind"] == "IMPROVE_FLOOR"
        s, px, left, thr = order["side"], order["price"], order["qty"], D(tr["threshold"])
        for i in range(fills_per_order):
            if left <= 0:
                break
            piece = CENT if rng.random() < .5 else min(left, CENT * rng.randrange(1, int(left / CENT) + 1))
            if i == fills_per_order - 1 and rng.random() < .5:
                piece = left
            qty[s] += piece
            cost[s] += piece * px + (fee if (model == "PER_FILL" or i == 0) else ZERO)
            left -= piece
            m = _metrics(qty, cost)
            worst["pieces"] += 1
            for k, v in (("floor", m["floor"] - thr), ("unmatched", D(".4") - m["unmatched"]),
                         ("side", D(".5") - m["side"]), ("exposure", D("1") - m["exposure"]),
                         ("window", m["floor"] + D(".5"))):
                worst[k] = min(worst[k], v)
            peak = max(peak, m["floor"])
            if left > 0 and readmit:
                t += 5
                _o, tr2 = ask(resting=(s, left, px))
                if tr2.get("resting", "GONE") is not None:
                    break                                        # withdrawn: not admitted any more
                thr = D(tr2["threshold"])


FEES = [ZERO, D(".01"), D(".02")]
SEEDS = range(120)


@pytest.mark.parametrize("fee", FEES, ids=["fee0", "fee001", "fee002"])
@pytest.mark.parametrize("model, readmit", [("PER_ORDER", False), ("PER_ORDER", True), ("PER_FILL", True)])
def test_no_limit_and_no_threshold_is_breached_at_any_partial_fill(fee, model, readmit):
    """Randomised (fixed seeds): 120 scripted windows a case. The commission is charged whole on the first
    piece of an order (PER_ORDER), or on every piece with the remainder put to the policy again in between
    (PER_FILL, as the executor does each step). After EVERY piece: the worst settlement is at or above the
    threshold in force (half the best floor, or the seed loss budget), and unmatched <= 0.40, per side <=
    0.50, exposure <= 1.00, window loss <= 0.50."""
    tot = {"orders": 0, "pieces": 0, "improve": 0}
    for seed in SEEDS:
        w = _drive(seed, fee, model, readmit)
        for k in ("floor", "unmatched", "side", "exposure", "window"):
            assert w[k] >= 0, (seed, k, w[k])
        for k in tot:
            tot[k] += w[k]
    assert tot["orders"] > 300 and tot["pieces"] > tot["orders"] and tot["improve"] > 20, tot


@pytest.mark.parametrize("fee", [D(".01"), D(".02")], ids=["fee001", "fee002"])
def test_the_same_run_breaches_without_the_fix(monkeypatch, fee):
    _without_least_fill(monkeypatch)
    worst = min(_drive(seed, fee, "PER_ORDER", False)["floor"] for seed in SEEDS)
    assert -fee < worst < 0                                      # below the threshold, by under one commission


@pytest.mark.parametrize("fee", [D(".01"), D(".02")], ids=["fee001", "fee002"])
def test_what_cannot_hold_several_charged_fills_of_one_order_inside_one_step(fee):
    """THE ONE MODEL THE PROPERTY DOES NOT HOLD UNDER: the venue charges the commission on EVERY fill and an
    order fills in several pieces before the policy sees it again (inside one 5 s step). One commission is
    reserved an order, so k charged pieces can pass the threshold by up to (k - 1) commissions -- and the
    0.40 / 0.50 / 1.00 dollar limits by the same amount. Measured here for k = 3: never more than 2
    commissions, and the breach does occur."""
    runs = [_drive(seed, fee, "PER_FILL", False) for seed in SEEDS]
    for k in ("floor", "unmatched", "side", "exposure"):
        assert min(w[k] for w in runs) >= -2 * fee, k
    assert min(w["floor"] for w in runs) < 0
    assert min(w["window"] for w in runs) >= 0


# ============================================================ 10. off-grid book, 11. the venue's own minimum
@pytest.mark.parametrize("book", [{"bid": ".005", "ask": ".20"}, {"bid": ".005", "ask": ".015"},
                                  {"bid": ".30", "ask": ".515"}, {"bid": ".305", "ask": ".32"},
                                  {"bid": ".98", "ask": ".995"}])
def test_an_off_grid_book_gives_no_order_at_all(book):
    """Was: the side whose bid floored below a cent was skipped and the OTHER side opened, 0.50 @ 0.80 on the
    first book here. Now neither side is priced from a quote off the cent grid."""
    for held in ((), M.HELD):
        order, tr = M.unit(held, book=book, t=10)
        assert order is None and tr == {"why": "BOOK_OFF_GRID"}


@pytest.mark.parametrize("book", [{"bid": ".01", "ask": ".02"}, {"bid": ".98", "ask": ".99"},
                                  {"bid": ".49", "ask": ".51"}, {"bid": "0.490", "ask": "0.5100"}])
def test_an_on_grid_book_is_priced_as_before(book):
    order, tr = M.unit(book=book, t=10)
    assert tr["why"] != "BOOK_OFF_GRID" and order is not None and order["kind"] == "START"


#: one-sided, 0.0005 under the unmatched limit: at a bid of 0.04 the limits admit exactly 0.01 share
DUST_STATE = [(UP, D("1.05"), D(".3995"))]


def test_a_book_stated_minimum_above_a_cent_suppresses_the_dust_order():
    book = {"bid": ".04", "ask": ".06"}
    order, _ = M.unit(DUST_STATE, book=book, t=100)
    assert (order["kind"], order["side"], order["qty"]) == ("ACCUMULATE", UP, D(".01"))
    for stated, sent in (("0.01", True), ("0.02", False), ("0.05", False), ("x", True), ("0.011", False)):
        order, tr = M.unit(DUST_STATE, book=dict(book, min_trade_qty=stated), t=100)
        assert (order is not None and order["side"] == UP) is sent, stated
        if not sent:
            assert tr["skipped"][UP] == "SIZE"
    assert WW.venue_min_qty(CFG, dict(book, min_trade_qty="0.011")) == D("0.02")   # rounded UP to the grid


# ============================================================ 2 / 4 / 7 / 8. the lane check
def _lane():
    return M._base_env()                                                              # noqa: SLF001


@pytest.mark.parametrize("raw", [None, "", " ", "0", "5", "40", "-1", "+4", "4.0", "four", "\uff14", "\u0664",
                                 "1_0"])
def test_the_mode_does_not_run_without_a_cap_from_1_to_4(raw):
    env = _lane()
    assert X.inventory_first_fault(env) is None and env[CAP] == "4"
    env.pop(CAP)
    if raw is not None:
        env[CAP] = raw
    assert X.inventory_first_fault(env) == BAD + "WINDOW_ORDER_CAP_NOT_1_TO_4"
    assert X.inventory_first_fault(env, arming=True) == BAD + "WINDOW_ORDER_CAP_NOT_1_TO_4"
    assert X.inventory_first_window_cap(env) is None
    #: the selector off: nothing of this is read
    env.pop(IF.ENV)
    assert X.inventory_first_fault(env) is None


@pytest.mark.parametrize("raw, cap", [("1", 1), ("2", 2), ("3", 3), ("4", 4), (" 4 ", 4), ("04", 4)])
def test_a_cap_from_1_to_4_is_accepted(raw, cap):
    env = dict(_lane(), **{CAP: raw})
    assert X.inventory_first_fault(env, arming=True) is None and X.inventory_first_window_cap(env) == cap
    assert X.INVENTORY_FIRST_MAX_WINDOW_ORDERS == P.INVENTORY_FIRST_ORDERS_PER_WINDOW == IFA.MODE_CAP_MAX == 4


def test_the_package_tool_reads_the_cap_as_ascii_decimal_only(capsys):
    """Was: a digit that is not ascii reached int() and raised ValueError instead of the named refusal."""
    mode = OD._package(TP.MODE)                                                        # noqa: SLF001
    for raw in ("\uff14", "\u0664", "\u00b2"):
        assert ("inventory_first", CAP, "NOT_1_TO_4") in P.inventory_first_failures(
            dict(mode["arm_set"], **{CAP: raw}))
        with pytest.raises(SystemExit) as exc:
            P.inventory_first_order_cap(raw)
        assert str(exc.value).startswith(P.INVENTORY_FIRST_REFUSAL)
    assert P.inventory_first_order_cap(None) == "4" and P.inventory_first_order_cap(" 3 ") == "3"
    capsys.readouterr()


@pytest.mark.parametrize("key", ["L5_BTC5M_OPEN_FAST_PAIR", "L5_BTC5M_OPEN_FAST_HISTORY",
                                 "L5_BTC5M_FIRST_RUNG_FALLBACK"])
def test_the_three_shared_path_switches_are_absent_inactive_or_exactly_ON(key):
    base = dict(_lane(), L5_BTC5M_OPEN_FAST_PAIR="ON")
    for v in ("", "OFF", "NO", "0", "ON"):
        assert X.inventory_first_fault(dict(base, **{key: v})) is None, v
    for v in ("on", "On", "YES", "1", "TRUE", " ON", "ON ", "ON\n"):
        assert X.inventory_first_fault(dict(base, **{key: v})) == BAD + "NOT_EXACTLY_ON:" + key, v


def test_the_fast_history_scan_needs_the_fast_save():
    env = _lane()
    for pair in (None, "", "OFF"):
        e = dict(env, L5_BTC5M_OPEN_FAST_HISTORY="ON")
        if pair is not None:
            e["L5_BTC5M_OPEN_FAST_PAIR"] = pair
        assert X.inventory_first_fault(e) == BAD + "OPEN_FAST_HISTORY_WITHOUT_OPEN_FAST_PAIR"
    assert X.inventory_first_fault(dict(env, L5_BTC5M_OPEN_FAST_HISTORY="ON",
                                        L5_BTC5M_OPEN_FAST_PAIR="ON")) is None
    assert X.inventory_first_fault(dict(env, L5_BTC5M_OPEN_FAST_PAIR="ON")) is None


ABSENT_ONLY = ["L5_BTC5M_TAKER_SLIPPAGE_TICKS", "L5_BTC5M_TAKER_MIN_MARGIN", "L5_BTC5M_TAKER_COMPLETION_MAX_USD",
               "L5_BTC5M_WW_OPEN_TAKER_WAIT_S", "L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS"]


@pytest.mark.parametrize("key", ABSENT_ONLY)
def test_a_taker_number_is_refused_at_zero_by_the_lane_check_and_the_package_tool_alike(key, capsys):
    assert set(ABSENT_ONLY) == set(X._IF_ABSENT_ONLY)                                  # noqa: SLF001
    env = _lane()
    for v in ("0", "OFF", "NO", "0.02", "30"):
        assert X.inventory_first_fault(dict(env, **{key: v})) == BAD + "NOT_HONOURED:" + key, v
    assert X.inventory_first_fault(dict(env, **{key: ""})) is None
    mode = OD._package(TP.MODE)                                                        # noqa: SLF001
    bad = P.inventory_first_failures(dict(mode["arm_set"], **{key: "0"}))
    assert ("inventory_first", IF.ENV, BAD + "NOT_HONOURED:" + key) in bad
    capsys.readouterr()


KEY, WIN = "L5_LIVE_AUTH_MAX_COMPLETE", "L5_LIVE_AUTH_MAX_WINDOWS"


def test_the_bound_on_complement_sends_is_derived_from_the_runner():
    """One order a step; reconciliation steps STEP_S apart while t < window - CANCEL_LEAD_S (never more of
    them with the own-fill wake); with the event wake ON, early decisions up to its cap, never above the
    steps of a window. Tickets are durable for the campaign: per window times the authorized windows."""
    from src import l5_btc5m_runner as R
    assert X.INVENTORY_FIRST_STEPS_PER_WINDOW == int((R.WINDOW_S - R.CANCEL_LEAD_S) / R.STEP_S) == 54
    assert (X.INVENTORY_FIRST_EARLY_DEFAULT, X.INVENTORY_FIRST_EARLY_CEILING) == (
        R.WAKE_MAX_EARLY_DEFAULT, R.WAKE_MAX_EARLY_CEILING) == (20, 60)
    assert X.INVENTORY_FIRST_WINDOWS_ENV == WIN == __import__("src.l5_live_authorization").l5_live_authorization.MAX_WINDOWS_ENV
    f = X.inventory_first_complement_bound
    assert (f({WIN: "3"}), f({WIN: "1"}), f({WIN: "12"})) == (162, 54, 648)
    assert f({WIN: "3", R.EVENT_WAKEUP_ENV: "ON"}) == 3 * 74
    assert f({WIN: "3", R.EVENT_WAKEUP_ENV: "ON", R.WAKE_MAX_EARLY_ENV: "500"}) == 3 * 114
    assert f({WIN: "3", R.EVENT_WAKEUP_ENV: "ON", R.WAKE_MAX_EARLY_ENV: "5"}) == 3 * 59
    assert f({WIN: "3", R.EVENT_WAKEUP_ENV: "on"}) == 162            # the runner acts on exactly ON
    for raw in (None, "", "0", "x", "3.0", "-3", "\uff13"):
        assert f({WIN: raw}) is None, raw


def test_the_completing_orders_budget_is_accepted_only_when_it_cannot_run_out(capsys, monkeypatch):
    """L5_LIVE_AUTH_MAX_COMPLETE is the one count budget that refuses the order which REDUCES unmatched
    inventory (src/l5_live_authorization.claim_class_ticket: COMPLETE_BUDGET_EXHAUSTED). It is a standing
    authorization protection (960 on the service) and stays; what is refused, by name, is a value the
    campaign could exhaust. The REPLACE budget cannot refuse a complement: `_order_class` classes a buy of
    the light side within the unmatched quantity COMPLETE before it looks at earlier cancels."""
    env = dict(_lane(), **{WIN: "3"})
    for arming in (False, True):                                     # at the step and at arming
        assert X.inventory_first_fault(dict(env, **{KEY: "960"}), arming=arming) is None
        assert X.inventory_first_fault(dict(env, **{KEY: "162"}), arming=arming) is None
        assert X.inventory_first_fault(dict(env, **{KEY: ""}), arming=arming) is None
        assert X.inventory_first_fault(env, arming=arming) is None
        for v in ("161", "2", "0"):                                  # 2: the review's stranding script
            assert X.inventory_first_fault(dict(env, **{KEY: v}), arming=arming) == BAD + KEY + "_BELOW_162"
        for v in ("x", "9e9", "-1", "960.0", "\uff19\uff16\uff10"):
            assert X.inventory_first_fault(dict(env, **{KEY: v}), arming=arming) == BAD + KEY + "_UNREADABLE"
        for w in (None, "", "0", "three"):
            e = dict(env, **{KEY: "960"})
            e.pop(WIN) if w is None else e.update({WIN: w})
            assert X.inventory_first_fault(e, arming=arming) == BAD + KEY + "_WINDOWS_UNREADABLE"
        assert X.inventory_first_fault(dict(env, **{KEY: "960", WIN: "18"}), arming=arming) == \
            BAD + KEY + "_BELOW_972"
    assert X.inventory_first_fault(dict(env, **{KEY: "960", "L5_LIVE_AUTH_MAX_REPLACE": "960",
                                                "L5_LIVE_AUTH_MAX_OPEN": "960"}), arming=True) is None
    #: at the step itself: the process environment is what is read
    with monkeypatch.context() as mp:
        for k, v in dict(env, **{KEY: "2"}).items():
            mp.setenv(k, v)
        assert X.inventory_first_fault() == BAD + KEY + "_BELOW_162"
        mp.setenv(KEY, "960")
        assert X.inventory_first_fault() is None
    #: the package tool: same rule, same names
    arm = OD._package(TP.MODE)["arm_set"]                                               # noqa: SLF001
    assert KEY not in arm and arm[WIN] == "3"
    assert P.inventory_first_failures(dict(arm, **{KEY: "960"})) == []
    assert P.inventory_first_failures(dict(arm, **{KEY: "2"})) == [
        ("inventory_first", X.INVENTORY_FIRST_ENV, BAD + KEY + "_BELOW_162"), ("inventory_first", KEY, "BELOW_162")]
    assert ("inventory_first", KEY, "UNREADABLE") in P.inventory_first_failures(dict(arm, **{KEY: "many"}))
    #: through the tool's own validation of a complete set: 960 is a package, 2 is not
    assert P.stage_failures(dict(arm, **{KEY: "960"})) == P.stage_failures(arm)
    assert ("inventory_first", X.INVENTORY_FIRST_ENV, BAD + KEY + "_BELOW_162") in P.stage_failures(
        dict(arm, **{KEY: "2"}))
    assert ("inventory_first", KEY, "WINDOWS_UNREADABLE") in P.inventory_first_failures(
        dict(arm, **{KEY: "960", WIN: ""}))
    src = inspect.getsource(X.Btc5mExecutor._order_class)                              # noqa: SLF001
    assert src.index('return "COMPLETE", True') < src.index("replaced = any(")
    capsys.readouterr()


def test_the_flat_submission_total_is_not_refused_and_never_refuses_a_complement(capsys):
    """The 5-minute authorization claim REQUIRES the flat total to be configured (unset is refused there:
    BTC5M_SUBMISSION_BUDGET_NOT_SET), so the mode cannot refuse it set. It never refuses a complement
    (`total_backstop_binds`); every send spends one of its locks, and a complement that follows a rising bid
    has no count, so no fixed total is provably enough: what it can run out for is a later OPENING."""
    from src import l5_live_authorization as AUTH
    key = AUTH.MAX_SUBMISSIONS_ENV
    assert key == P.INVENTORY_FIRST_TOTAL_ENV and key not in X.INVENTORY_FIRST_NO_BUDGET
    assert AUTH.total_backstop_binds(True) is False and AUTH.total_backstop_binds(False) is True
    assert "BTC5M_SUBMISSION_BUDGET_NOT_SET" in inspect.getsource(AUTH)
    assert X.inventory_first_fault(dict(_lane(), **{key: "26"})) is None
    arm = OD._package(TP.MODE + ["--max-submissions", "26"])["arm_set"]                 # noqa: SLF001
    assert arm[key] == "26" and P.inventory_first_failures(arm) == []
    capsys.readouterr()


# ============================================================ 9. the cap's exemption counts the quantity
def test_the_cap_exemption_is_quantity_aware_for_inventory_and_cycle(tmp_path, monkeypatch):
    sim = F.Sim(tmp_path, monkeypatch, M.static, extra_env=M.ENV)
    ex = sim.ex
    ex._ledger["inventory"][F.M0] = {UP: {"qty": "0.50", "cost": "0.245"},              # noqa: SLF001
                                     DOWN: {"qty": "0", "cost": "0"}}
    assert X.inventory_first_on()
    for qty, exempt in (("0.01", True), ("0.50", True), ("0.51", False), ("1.00", False)):
        assert ex._reduces_exposure(F.M0, DOWN, D(qty)) is True                         # noqa: SLF001
        assert ex._cap_exempt(F.M0, DOWN, D(qty)) is exempt, qty                        # noqa: SLF001
    assert ex._cap_exempt(F.M0, UP, D("0.01")) is False                                 # noqa: SLF001
    # Legacy selectors retain their original heavy-side-only test.
    monkeypatch.setenv(IF.ENV, "")
    for qty in ("0.50", "0.51", "1.00"):
        assert ex._cap_exempt(F.M0, DOWN, D(qty)) is True                               # noqa: SLF001
    src = inspect.getsource(X.Btc5mExecutor._place)                                     # noqa: SLF001
    # The cycle also needs a quantity-aware exemption. A bid that
    # overshoots the actual gap cannot use the longer send deadline.
    monkeypatch.setenv(X.POSITION_CYCLE_ENV, "ON")
    for qty, exempt in (("0.01", True), ("0.50", True), ("0.51", False), ("1.00", False)):
        assert ex._cap_exempt(F.M0, DOWN, D(qty)) is exempt, qty
    assert ex._cap_exempt(F.M0, UP, D("0.01")) is False
    # Pin all three roles independently. A third unrelated invocation
    # must not compensate for losing either original guard.
    flat = " ".join(src.split())
    assert src.count("self._cap_exempt(") == 4 and "self._reduces_exposure(" not in src
    assert "_cx = self._cap_exempt(market, side, qty)" in flat
    assert "if not self._cap_exempt(market, side, qty): _mer = measured_entry_refusal()" in flat
    # REWRITTEN: the cap block is entered for every risk-adding order, so the
    # pre-send abort bound applies with or without a configured ceiling.
    assert "_wcap, _wbad = window_order_cap()" in flat
    assert "if not self._cap_exempt(market, side, qty): if _wbad: return refuse(_wbad, env=WINDOW_ORDER_CAP_ENV)" in flat
    assert "if _wcap is not None and _sent >= _wcap: return refuse(\"WINDOW_ORDER_CAP\"" in flat
    assert "if _aborts >= WINDOW_ABORT_LIMIT: return refuse(\"WINDOW_PRESEND_ABORT_CAP\"" in flat
    # REWRITTEN: the existing cutoffs (210 new risk, 270 runner stop), not 260/270.
    assert ("cycle_stop_s = (CYCLE_RUNNER_STOP_S if self._cap_exempt(market, side, qty) "
            "else CYCLE_ADD_STOP_S)") in flat
    assert (X.CYCLE_ADD_STOP_S, X.CYCLE_RUNNER_STOP_S, X.CYCLE_COMPLETE_UNTIL_S) == (210, 270, 295)
    assert "at >= start + dt.timedelta(seconds=cycle_stop_s)" in flat


# ============================================================ 3. a resting complement is kept
def _without_the_keep(monkeypatch, how="if False:"):
    """The step as it was before the fix: the new keep branch never taken (`how`: another variant)."""
    src = textwrap.dedent(inspect.getsource(X.Btc5mExecutor._winwin_step))              # noqa: SLF001
    line = "if not _go:"
    assert src.count(line) == 1
    ns = {}
    exec(src.replace(line, how), X.__dict__, ns)                                # noqa: S102
    monkeypatch.setattr(X.Btc5mExecutor, "_winwin_step", ns["_winwin_step"])


def _wide_then_trade(t):
    """`OD._wide` (the complement side's bid moves 3 ticks every step, nothing trades), and from 200 s the
    market trades down to 0.40 on that side."""
    if t < 200:
        return OD._wide(t)                                                              # noqa: SLF001
    return {"bid": D("0.60"), "ask": D("0.62"), "age_s": 0.1}


def _rising(t):
    """Opening UP fills; the DOWN bid then RISES a tick a step from 0.30 to 0.44 and at 120 s the market
    trades at 0.44 on that side."""
    if t < 8:
        return {"bid": D("0.49"), "ask": D("0.51"), "age_s": 0.1}
    if t < 14:
        return {"bid": D("0.47"), "ask": D("0.49"), "age_s": 0.1}
    if t < 120:
        return {"bid": D("0.30"), "ask": max(D("0.56"), D("0.70") - CENT * int((t - 14) / 5)), "age_s": 0.1}
    return {"bid": D("0.56"), "ask": D("0.58"), "age_s": 0.1}


def _nobody_trades(sim, t, open_):
    """Scripted: from 14 s (the opening has filled) no resting order of ours is ever hit."""
    if t >= 14:
        sim.venue.fill = lambda *a, **k: None


def _falling(t):
    """Opening UP fills; the DOWN bid then FALLS 3 ticks every step, from 0.46 (used with `_nobody_trades`:
    on this venue a bid that falls through a resting order would otherwise fill it)."""
    if t < 8:
        return {"bid": D("0.49"), "ask": D("0.51"), "age_s": 0.1}
    if t < 14:
        return {"bid": D("0.47"), "ask": D("0.49"), "age_s": 0.1}
    return {"bid": D("0.20"), "ask": min(D("0.98"), D("0.54") + D("0.03") * int((t - 14) / 5)), "age_s": 0.1}


def _counts(env, name, path, tmp_path, **kw):
    lim = IFA._limits(env)                                                              # noqa: SLF001
    r = IFA.run(env, name, path, cons=D("0.7604"), ven=D("20.7"), workdir=str(tmp_path / name), **kw)
    assert IFA._common(r, lim) == []                                                    # noqa: SLF001
    log = r["if"]["log"]
    return {"comp": sum(1 for l in log if l["sent"] and l["kind"] == "IMPROVE_FLOOR"),
            "adds": sum(1 for l in log if l["sent"] and l["kind"] in IFA.RISK_ADDING),
            "cancels": r["if"]["cancels"], "fills": r["if"]["fills"],
            "floor": min(r["if"]["payoff"].values()), "qty": r["if"]["qty"],
            "prices": [o["price"] for o in r["orders"] if o["side"] == DOWN]}


@pytest.fixture(scope="module")
def lane():
    P.set_stage(None)
    return IFA.lane_env(OD._package(TP.MODE)["arm_set"])                                # noqa: SLF001


def _stairs(step, hold=2):
    """Opening UP fills; the DOWN bid then RISES `step` ticks (negative: falls) every `hold` steps from 0.30 (each level is
    seen on `hold` consecutive fresh books, so it is a stable quote on the second), and at 200 s the market
    trades at the level reached."""
    def path(t):
        if t < 8:
            return {"bid": D("0.49"), "ask": D("0.51"), "age_s": 0.1}
        if t < 14:
            return {"bid": D("0.47"), "ask": D("0.49"), "age_s": 0.1}
        n = int((min(t, 195) - 14) / (5 * hold))
        ask = min(D("0.98"), max(D("0.56"), D("0.70") - CENT * step * n))
        if t >= 200:
            return {"bid": ask + CENT, "ask": ask + 3 * CENT, "age_s": 0.1}
        return {"bid": D("0.20"), "ask": ask, "age_s": 0.1}
    return path


def test_the_26_resend_churn_is_gone_and_the_complement_still_fills(lane, tmp_path, monkeypatch):
    """The review's script: 26 complements sent and cancelled in one window (the wanted price alternates 3
    ticks every step, nothing trades). Now 1: the resting complement is still admitted, and a quote that
    moves every step is never stable, so it is never given up. When the market comes to it, it fills."""
    now = _counts(lane, "wide", OD._wide, tmp_path)                                     # noqa: SLF001
    assert (now["comp"], now["adds"], now["cancels"]) == (1, 1, 1)                       # 1 cancel: the close
    traded = _counts(lane, "wide_trade", _wide_then_trade, tmp_path)
    assert traded["comp"] == 1 and traded["fills"] == 2 and traded["floor"] > 0
    assert traded["qty"][UP] == traded["qty"][DOWN] == D("0.50")
    with monkeypatch.context() as mp:
        _without_the_keep(mp)
        was = _counts(lane, "wide_was", OD._wide, tmp_path)                             # noqa: SLF001
        assert was["comp"] == 26
        was_traded = _counts(lane, "wide_trade_was", _wide_then_trade, tmp_path)
        assert was_traded["fills"] == 2                          # it completed before; it still does
    print("COMPLEMENT_SENDS wide: before=%d after=%d" % (was["comp"], now["comp"]))


def test_a_rising_bid_is_followed_without_a_count_and_completes(lane, tmp_path, monkeypatch):
    """Owner, 25 Dec: "Follow the rising bid within existing economic and risk limits. Don't let an arbitrary
    submission cap prevent necessary risk reduction." A resting complement is re-priced UP whenever the new
    price is admitted by the proposer on that book, the move exceeds the existing band and the quote is
    fresh and stable; the count of 4 does not stop it. What bounds it: one re-price a stable level (two
    steps at least), the pair ceiling, the 270 s stop."""
    assert X.presend_touch_tol(lane) == (0, 0)             # this lane: two fresh books must agree exactly
    now = _counts(lane, "rising", _rising, tmp_path)       # a tick a step to 0.44, held there, then trades
    assert now["fills"] == 2 and now["floor"] > 0 and now["qty"][UP] == now["qty"][DOWN] == D("0.50")
    assert now["prices"] == sorted(now["prices"]) and now["comp"] == len(set(now["prices"]))
    stairs = _counts(lane, "stairs", _stairs(2), tmp_path)
    assert stairs["comp"] > 4 and stairs["fills"] == 2 and stairs["floor"] > 0
    assert stairs["prices"] == sorted(stairs["prices"])
    with monkeypatch.context() as mp:                      # the rule as first written: downward only
        _without_the_keep(mp, "if not (_stb and -_d > _band and _nc < _cap_n):")
        down_only = _counts(lane, "rising_down_only", _rising, tmp_path)
    assert down_only["comp"] == 1 and down_only["fills"] == 1 and down_only["floor"] == D("-0.2450")
    print("RISING_BID sends: tick-a-step then held=%d (completes), 2 ticks every 2 steps=%d (completes), "
          "downward-only rule=1 (strands)" % (now["comp"], stairs["comp"]))


def test_a_quote_that_moves_every_step_is_never_followed(lane, tmp_path):
    """Stated, not hidden: a re-price needs two consecutive fresh books that agree within the pre-send
    touch tolerance. A bid that moves every step never gives one (exact on this lane; the last approved
    lane's tolerance of 1 down / 2 up ticks would follow a tick a step), so the complement rests where it
    was sent until the quote holds for two steps."""
    def climbing(t):
        if t < 14:
            return _rising(t)
        return {"bid": D("0.10"), "ask": D("0.70") - CENT * int((t - 14) / 5), "age_s": 0.1}
    r = _counts(lane, "climbing", climbing, tmp_path, before=_nobody_trades)
    assert r["comp"] == 1
    tol = _counts(dict(lane, L5_BTC5M_PRESEND_TOUCH_TOL_TICKS="1,2"), "climbing_tol", climbing, tmp_path,
                  before=_nobody_trades)
    assert tol["comp"] > 4 and tol["prices"] == sorted(tol["prices"])
    print("MONOTONE tick-a-step: exact tolerance sends=%d; tolerance 1,2 sends=%d" % (r["comp"], tol["comp"]))


def test_a_lower_wanted_price_re_prices_at_most_until_the_cap_count(lane, tmp_path, monkeypatch):
    """DOWNWARD is only cheaper for us, not risk reduction: it keeps the count. The wanted price falls 2
    ticks every 2 steps: the resting complement is given up for the cheaper price while this window has sent
    fewer than 4 complements, then the fourth is kept."""
    kw = {"before": _nobody_trades}
    now = _counts(lane, "falling", _stairs(-2), tmp_path, **kw)
    assert now["comp"] == 4 and now["prices"] == sorted(now["prices"], reverse=True)
    assert len(set(now["prices"])) == 4
    for cap, n in (("2", 2), ("1", 1)):
        assert _counts(dict(lane, **{CAP: cap}), "falling" + cap, _stairs(-2), tmp_path, **kw)["comp"] == n
    #: falling every step: not re-priced while it moves, once when it finally holds (at the 0.98 ask)
    assert _counts(lane, "falling_fast", _falling, tmp_path, **kw)["comp"] == 2
    with monkeypatch.context() as mp:
        _without_the_keep(mp)
        was = _counts(lane, "falling_was", _falling, tmp_path, **kw)
    assert was["comp"] > 8
    print("COMPLEMENT_SENDS falling: before=%d after=%d" % (was["comp"], now["comp"]))


def test_after_a_stale_book_nothing_is_sent_until_the_quote_is_fresh_and_stable(lane, tmp_path):
    """Owner, 25 Dec: "Require a fresh, stable quote before resubmitting. Never weaken the stale-book
    protection." A stale book still withdraws the resting order at once. With the book stale every other
    step there are never two consecutive fresh books: NOTHING more is sent (25 sends before). When the book
    recovers, the order goes out on the second consecutive fresh book that agrees with the first."""
    def alternating(t):
        return 99.0 if t >= 20 and int(t / 5) % 2 else None
    r = _counts(lane, "stale_alt", OD._wide, tmp_path, age=alternating, before=_nobody_trades)   # noqa: SLF001
    assert r["comp"] == 1 and r["cancels"] == 1

    def recovers(t):
        return 99.0 if 20 <= t < 60 and int(t / 5) % 2 else None
    env = lane
    lim = IFA._limits(env)                                                              # noqa: SLF001
    def calm(t):
        if t < 14:
            return _rising(t)
        return ({"bid": D("0.30"), "ask": D("0.57"), "age_s": 0.1} if t < 200
                else {"bid": D("0.60"), "ask": D("0.62"), "age_s": 0.1})
    run = IFA.run(env, "stale_rec", calm, cons=D("0.7604"), ven=D("20.7"),
                  workdir=str(tmp_path / "rec"), age=recovers)
    assert IFA._common(run, lim) == []                                                  # noqa: SLF001
    log = run["if"]["log"]
    during = [l for l in log if 25 <= l["t"] < 60]
    assert not any(l["sent"] for l in during)
    assert {l["why"] for l in during} == {"INVENTORY_FIRST_BOOK_STALE", "QUOTE_NOT_STABLE"}
    after = [l for l in log if l["t"] >= 60]                 # 55 s stale; 60 s fresh; 65 s fresh, agreeing
    assert (after[0]["sent"], after[0]["why"]) == (0, "QUOTE_NOT_STABLE")
    assert after[1]["sent"] == 1 and after[1]["kind"] == "IMPROVE_FLOOR"
    assert run["if"]["fills"] == 2
    print("COMPLEMENT_SENDS stale every other step: before=25 after=%d" % r["comp"])
    #: an order the policy wants on the OTHER side still takes the slot (if_s: complement, then the add)
    src = inspect.getsource(X.Btc5mExecutor._winwin_step)                               # noqa: SLF001
    assert 'and (prop is None or r.get("side") == prop["side"])' in src
    assert 'tr.get("why") not in ("RESERVE_BREACH_CANCEL",' in src


def test_a_presend_abort_also_owes_a_stable_quote(tmp_path, monkeypatch):
    """After an aborted send the next one needs the same fresh and stable quote."""
    src = inspect.getsource(X.Btc5mExecutor.step)
    assert '_q["need"] = True                  # a pre-send abort' in src
    ex = X.Btc5mExecutor.__new__(X.Btc5mExecutor)
    book = {"bid": D("0.49"), "ask": D("0.51")}
    q = ex._inventory_first_quote("m", book)                                            # noqa: SLF001
    assert q["need"] is False and q["stable"] == {UP: False, DOWN: False}   # a first step owes nothing
    q["need"] = True
    q = ex._inventory_first_quote("m", book)                                            # noqa: SLF001
    assert q["need"] is True and q["stable"] == {UP: True, DOWN: True}
    q = ex._inventory_first_quote("m", {"bid": D("0.50"), "ask": D("0.51")})            # noqa: SLF001
    assert q["stable"] == {UP: False, DOWN: True}
    monkeypatch.setenv("L5_BTC5M_PRESEND_TOUCH_TOL_TICKS", "1,2")
    q = ex._inventory_first_quote("m", {"bid": D("0.52"), "ask": D("0.54")})            # noqa: SLF001
    assert q["stable"] == {UP: True, DOWN: False}            # UP +2 within 2 up; DOWN -3 beyond 1 down
    ex._if_quote = None                                       # a step the mode did not run                # noqa: SLF001
    assert ex._inventory_first_quote("m", book)["need"] is True                         # noqa: SLF001


# ============================================================ 12. before the venue has stated a commission
def test_the_reserve_before_the_venue_states_a_commission():
    """Nothing is reserved an order until a filled post-only order of the ledger carries a venue commission
    (`_inventory_first_fees`). On an on-grid book the first order is a START of at most 0.50 x 0.49 = 0.245,
    so a commission of up to 0.155 on it reaches no limit. From the first STATED commission on, every order
    reserves it. The gap that remains: if the venue states the commission LATER than the fill, every order
    filled before the first statement was sized with nothing reserved, and the all-in one-sided cost can end
    above 0.40 by one commission for each such order beyond what the clips left unused (not fixed here: it
    needs a stated figure, which is a new package value)."""
    worst = ZERO
    for b in range(1, 99):
        for a in range(b + 1, 100):
            order, tr = M.unit(book={"bid": str(D(b) * CENT), "ask": str(D(a) * CENT)}, t=5)
            assert order["kind"] == "START" and D(tr["reserved_fee"]) == 0
            worst = max(worst, order["qty"] * order["price"])
    assert worst == D("0.2450")
    #: stated with the first fill: the second order reserves it and the total stays inside 0.40
    c = D(".02")
    held = [(UP, D(".5"), D(".245") + c)]
    order, tr = M.unit(held, book={"bid": ".19", "ask": ".21"}, t=60, fee_per_order=c)
    assert D(tr["reserved_fee"]) == c
    assert held[0][2] + order["qty"] * order["price"] + c <= D(".40")
    #: not stated until three orders have filled: each was sized with nothing reserved, the third exactly
    #: to the limit, and three commissions then arrive -> 0.46 one-sided against 0.40
    order, tr = M.unit([(UP, D(".5"), D(".245"))], book={"bid": ".19", "ask": ".21"}, t=60)
    assert D(tr["reserved_fee"]) == 0 and order["qty"] * order["price"] == D(".095")
    order, tr = M.unit([(UP, D("1"), D(".34"))], book={"bid": ".12", "ask": ".14"}, t=90)
    assert D(tr["reserved_fee"]) == 0 and D(".34") + order["qty"] * order["price"] == D(".40")
    assert D(".40") + 3 * c == D(".46")


def test_the_package_tool_does_not_introduce_the_first_rung_switch(capsys):
    """The tool emits none of the three shared-path switches: a lane that already has FIRST_RUNG_FALLBACK
    ON keeps it (the lane check accepts exactly "ON"), and nothing here turns it on for a lane that has not."""
    arm = OD._package(TP.MODE)["arm_set"]                                               # noqa: SLF001
    assert not [k for k in arm if k in X._IF_EXACT_ON]                                  # noqa: SLF001
    assert P.inventory_first_failures(dict(arm, L5_BTC5M_FIRST_RUNG_FALLBACK="ON")) == []
    capsys.readouterr()
