"""INDEPENDENT REVIEW of 273d77d44 (L5_BTC5M_INVENTORY_FIRST), AFTER THE
FIXES. Offline only.

Scripted fills on a simulated venue: mechanism evidence, never a result and
never evidence of profitability. The review's five strict-xfail tests of
required behaviour (B1, B2 twice, S1, S2 of kb/invfirst/REVIEW.md) are
ordinary tests here and pass; each "demonstration" that pinned a defect now
pins the fixed behaviour and says in its docstring what it pinned before.
Tests of what was checked and held are unchanged apart from the lane.

The lane is tests/l5_btc5m_inventory_first_lane: the harness arm set plus
what the mode now requires (pre-send re-read, an envelope granting no
taker). The research-session fixture is not used: the production start-up
runs as it is.
"""
import collections
import datetime as dt
import json
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import l5_btc5m_inventory_first_lane as LANE

#: the environment the patch's own executor tests use (side cap 0.5), on
#: the maker-only lane the mode requires
ENV = LANE.env(L5_BTC5M_STRADDLE_MAX_SIDE_USD=".5")
CEIL = D("0.98")
LIMITS = dict(unmatched_usd=D(".4"), window_loss_usd=D(".5"),
              exposure_usd=D("1"), side_usd=D(".5"))
CFG = dict(WW.DEFAULTS, phased=D("1"), swing=D(".05"), seed_downside_usd=D(".4"))


def static(t):
    return {"bid": D(".49"), "ask": D(".51"), "age_s": 0.1}


def venue_open(sim):
    v = sim.venue
    return [o for o in v.by_oid if o not in v.full and o not in v.retired]


def run(sim, mutate=None, before=None, swap=None):
    """Drive the production Session; record every executor step."""
    step, log = sim.ex.step, []

    def wrapped(**kw):
        t = float(kw["t_in_window_s"])
        if mutate:
            kw = mutate(t, kw)
        if before:
            before(t, kw)
        n0 = len(sim.venue.sent)
        rep = (swap(t) or step)(**kw) if swap else step(**kw)
        w = rep.get("winwin") or {}
        log.append({
            "t": t, "action": rep.get("action"), "why": rep.get("why"),
            "ww": w.get("why"), "kind": w.get("placed_kind"),
            "kept": w.get("kept"), "cx": w.get("cancelled"),
            "sent": len(sim.venue.sent) - n0, "floor": w.get("floor"),
            "payoffs": w.get("payoffs"),
            "open": [r for r in sim.ex._ledger["orders"].values()
                     if r.get("state") in X.OPEN],
            "pending_cancel": any(
                r.get("cancel_requested") and r.get("state") in X.OPEN
                for r in sim.ex._ledger["orders"].values()),
            "vopen": len(venue_open(sim)),
            "skipped": rep.get("winwin_core_cancel_skipped")})
        return rep
    sim.ex.step = wrapped
    return log, sim.session.run()


def sent(sim):
    return [(s["side"], str(s["price"]), str(s["qty"])) for s in sim.venue.sent]


def unit(fills=(), book=None, t=10, cfg=CFG, limits=LIMITS, **kw):
    qty = {s: D(0) for s in WW.SIDES}
    cost = dict(qty)
    for s, q, c in fills:
        qty[s] += q
        cost[s] += c
    return IF.propose(qty=qty, cost=cost, pending=kw.pop("pending", []),
                      fills=list(fills), book=book or {"bid": ".49", "ask": ".51"},
                      t_in_window_s=t, cfg=cfg, cap_usd=D(1), limits=limits, **kw)


# ===================================================================== Q1
@pytest.mark.parametrize("val", ["on", "1", "TRUE", "OFF", " ON", ""])
def test_q1_any_value_but_exact_ON_decides_byte_identically_to_unset(
        tmp_path, monkeypatch, val):
    """Same scripted window with the switch unset and with a non-"ON"
    value in force from the first step on: identical orders and identical
    STEP records (no report key). The value is set once the session has
    started, because a start-up with any value but "" or "ON" is refused
    by name (next test) and would send nothing at all."""
    out = []
    for i, v in enumerate((None, val)):
        with monkeypatch.context() as mp:
            env = {k: x for k, x in ENV.items() if k != IF.ENV}
            sim = F.Sim(tmp_path / str(i), mp, F.oscillating, extra_env=env)
            start = sim.session.start

            def started(start=start, v=v, mp=mp):
                r = start()
                if v is not None:
                    mp.setenv(IF.ENV, v)
                return r
            sim.session.start = started
            sim.session.run()
            out.append((sent(sim), json.dumps(sim.steps(), sort_keys=True,
                                              default=str)))
    assert out[0][0] and out[0] == out[1]
    assert "inventory_first" not in out[1][1]
    assert "INVENTORY_FIRST" not in out[1][1]


def test_q1_any_other_value_is_refused_by_name_and_inert_at_runtime():
    """Was: a misspelt value is caught by the research-only list. Now the
    selector is an exact-value setting: absent or empty is off; every
    other value but "ON" is refused by its own name wherever a lane is
    armed, and never turns the mode on."""
    for v in ("on", "1", "TRUE", " ON", "ON ", "yes", "OFF", " OFF"):
        assert X.inventory_first_fault({IF.ENV: v}) == \
            "INVENTORY_FIRST_INVALID:VALUE_NOT_EXACTLY_ON"
        assert not X.inventory_first_on({IF.ENV: v})
    for env in ({}, {IF.ENV: ""}):
        assert X.inventory_first_fault(env) is None
        assert X.inventory_first_fault(env, arming=True) is None
    assert IF.ENV not in X.OPEN_EXPERIMENTS
    assert X.blocked_open_experiments({IF.ENV: "ON"}) == ()


# ===================================================================== Q6
CONFLICTS = [
    ({WW.PARAMS_ENV: json.dumps({"phased": 2, "two_sided_open": True})},
     "TWO_SIDED_OPEN"),
    ({X.WW_OPEN_TAKER_ENV: "ON"}, "WW_OPEN_TAKER"),
    ({X.SIMPLE_RULES_ENV: "ON"}, "SIMPLE_RULES"),
    ({"L5_BTC5M_PROFIT_ACCUM": "ON"}, "PROFIT_ACCUM"),
    ({"L5_BTC5M_PROFIT_ABC": "ROTATE"}, "PROFIT_ACCUM"),
    ({WW.PARAMS_ENV: "{not json"}, "SEED_PARAMS_INVALID"),
    ({"L5_BTC5M_WINWIN_SEED": ""}, "WINWIN_SEED_OFF"),
    ({WW.PARAMS_ENV: json.dumps({"phased": 2, "retain_frac": 0.4})},
     "RETENTION_BELOW_HALF"),
    ({X.TAKER_COMPLETION_ENV: "YES"}, "TAKER_COMPLETION"),
    ({X.RECOVERY_TAKER_ENV: "YES"}, "RECOVERY_TAKER"),
    ({"L5_BTC5M_MAKER_HYBRID": "YES"}, "MAKER_HYBRID_ON"),
    ({"L5_BTC5M_TAKER_OPEN": "YES"}, "TAKER_OPEN"),
    ({"L5_BTC5M_PRESEND_BOOK_REFRESH": ""}, "NO_PRESEND_REREAD"),
    ({WW.LOT_COMPLEMENT_ENV: "1.20"}, "LOT_COMPLEMENT_CEILING_UNREADABLE"),
    ({"L5_BTC5M_OPEN_QTY": "x"}, "OPEN_QTY_UNREADABLE"),
    # S5: controls of other deciders the mode never reads
    ({"L5_BTC5M_OPEN_PAIR_OR_SKIP": "ON"},
     "NOT_HONOURED:L5_BTC5M_OPEN_PAIR_OR_SKIP"),
    ({"L5_BTC5M_C6_INTEGRATED": "ON"}, "NOT_HONOURED:L5_BTC5M_C6_INTEGRATED"),
    ({"L5_BTC5M_WW_CHEAP_LADDER": "ON"},
     "NOT_HONOURED:L5_BTC5M_WW_CHEAP_LADDER"),
    ({"L5_BTC5M_WW_COMPLETION_PAYOFF": "ACCUMULATION"},
     "NOT_HONOURED:L5_BTC5M_WW_COMPLETION_PAYOFF"),
    ({"L5_BTC5M_WW_FILL_REASSESS": "ON"},
     "NOT_HONOURED:L5_BTC5M_WW_FILL_REASSESS"),
    ({"L5_BTC5M_WW_PREPAIR_ACCUM": "ON"},
     "NOT_HONOURED:L5_BTC5M_WW_PREPAIR_ACCUM"),
    ({"L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP": "1.15"},
     "NOT_HONOURED:L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP"),
    ({"L5_BTC5M_WW_PROFIT_KEEP": '{"retain": 0.6}'},
     "NOT_HONOURED:L5_BTC5M_WW_PROFIT_KEEP"),
    ({"L5_BTC5M_RACED_FILL_RECOVERY": "ON"},
     "NOT_HONOURED:L5_BTC5M_RACED_FILL_RECOVERY"),
    ({"L5_BTC5M_SAME_CYCLE_REPLACE": "ON"},
     "NOT_HONOURED:L5_BTC5M_SAME_CYCLE_REPLACE"),
    ({"L5_BTC5M_MAKER_HYBRID_PARAMS": '{"pair_ceiling": "0.96"}'},
     "NOT_HONOURED:L5_BTC5M_MAKER_HYBRID_PARAMS"),
    # second review: the cap is required at run time (a whole number 1..4)
    ({X.WINDOW_ORDER_CAP_ENV: ""}, "WINDOW_ORDER_CAP_NOT_1_TO_4"),
    ({X.WINDOW_ORDER_CAP_ENV: "5"}, "WINDOW_ORDER_CAP_NOT_1_TO_4"),
    ({X.WINDOW_ORDER_CAP_ENV: "four"}, "WINDOW_ORDER_CAP_NOT_1_TO_4"),
    # ... the completing order's count budget may not be one that can run out
    #     (BELOW_<n> and WINDOWS_UNREADABLE: tests/test_l5_btc5m_inventory_first_review2)
    ({"L5_LIVE_AUTH_MAX_COMPLETE": "many"}, "L5_LIVE_AUTH_MAX_COMPLETE_UNREADABLE"),
    # ... the three shared-path switches act on exactly "ON" only
    ({"L5_BTC5M_FIRST_RUNG_FALLBACK": "on"},
     "NOT_EXACTLY_ON:L5_BTC5M_FIRST_RUNG_FALLBACK"),
    ({"L5_BTC5M_OPEN_FAST_PAIR": "YES"},
     "NOT_EXACTLY_ON:L5_BTC5M_OPEN_FAST_PAIR"),
    ({"L5_BTC5M_OPEN_FAST_HISTORY": "ON"},
     "OPEN_FAST_HISTORY_WITHOUT_OPEN_FAST_PAIR"),
    # ... and "0" is a setting of a taker the mode does not have
    ({"L5_BTC5M_TAKER_MIN_MARGIN": "0"},
     "NOT_HONOURED:L5_BTC5M_TAKER_MIN_MARGIN"),
    ({"L5_BTC5M_TAKER_COMPLETION_MAX_USD": "0"},
     "NOT_HONOURED:L5_BTC5M_TAKER_COMPLETION_MAX_USD"),
    ({"L5_BTC5M_WW_OPEN_TAKER_WAIT_S": "0"},
     "NOT_HONOURED:L5_BTC5M_WW_OPEN_TAKER_WAIT_S"),
    ({"L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS": "0"},
     "NOT_HONOURED:L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS"),
]


@pytest.mark.parametrize("extra, name", CONFLICTS,
                         ids=[c[1].split(":")[-1] for c in CONFLICTS])
def test_q6_every_conflict_is_refused_by_name_and_sends_nothing(
        tmp_path, monkeypatch, extra, name):
    """Was: six listed conflicts send nothing. Now each conflict has a
    NAME, the same one at readiness (so the lane is never armed) and on
    every step (the value is put in force after the start here, to show
    the step's own refusal: nothing sent, an order of the mode withdrawn)."""
    fault = "INVENTORY_FIRST_INVALID:" + name
    assert X.inventory_first_fault(dict(_base_env(), **extra)) == fault
    sim = F.Sim(tmp_path, monkeypatch, static, extra_env=ENV)
    box = {}

    def before(t, kw):
        if t == 10.0:
            box["open"] = len(venue_open(sim))
            for k, v in extra.items():
                monkeypatch.setenv(k, v)
    log, _ = run(sim, before=before)
    assert box["open"] == 1 and len(sim.venue.sent) == 1
    late = [l for l in log if l["t"] >= 10]
    assert {l["ww"] for l in late} == {"INVENTORY_FIRST_CONFIG_CONFLICT"}
    assert all(l["sent"] == 0 for l in late)
    assert all(l["vopen"] == 0 for l in late[1:])
    faults = {s_["inventory_first"]["fault"] for s_ in sim.steps()
              if (s_.get("inventory_first") or {}).get("fault")}
    assert faults == {fault}


def _base_env():
    _pkg, arm = F.package()
    return dict(arm, **ENV)


def test_q6_the_lane_itself_has_no_fault_and_inactive_values_are_not_one():
    env = _base_env()
    assert X.inventory_first_fault(env) is None
    assert X.inventory_first_fault(env, arming=True) is None
    for k in ("L5_BTC5M_WW_CHEAP_LADDER", "L5_BTC5M_C6_INTEGRATED",
              "L5_BTC5M_WW_OPEN_TAKER_RECOVERY"):
        for v in ("", "OFF", "NO", "0"):
            assert X.inventory_first_fault(dict(env, **{k: v})) is None
    #: arming only: the standing envelope must grant no taker
    doc = json.loads(env[LANE.ENVELOPE])
    assert doc["taker_allowed"] is False
    granted = dict(env, **{LANE.ENVELOPE: json.dumps(
        dict(doc, taker_allowed=True))})
    assert X.inventory_first_fault(granted) is None
    assert X.inventory_first_fault(granted, arming=True) == \
        "INVENTORY_FIRST_INVALID:TAKER_ALLOWED_IN_ENVELOPE"


def test_q6_package_controls_the_mode_reads_are_obeyed(tmp_path, monkeypatch):
    """Was: OPEN_QTY=1 strict, pair-or-skip, the 0.98 lot ceiling and C6
    were accepted and did nothing. Now pair-or-skip and C6 are refused by
    name (above); OPEN_QTY is the clip, strict means an opening the limits
    would shrink is not sent, and the lot ceiling binds the complement."""
    sim = F.Sim(tmp_path, monkeypatch, static, extra_env=dict(
        ENV, L5_BTC5M_OPEN_QTY="0.30", L5_BTC5M_OPEN_QTY_STRICT="ON",
        L5_BTC5M_WW_LOT_COMPLEMENT_CEILING="0.95"))
    log, _ = run(sim)
    assert log[0]["ww"] == "OK" and log[0]["kind"] == "START"
    assert sent(sim)[0] == ("UP", "0.49", "0.30")
    doc = X.inventory_first_doc()
    assert (doc["clip_qty"], doc["open_qty"], doc["open_qty_strict"]) == (
        "0.30", "0.30", True)
    assert doc["complement_ceiling"] == doc["lot_complement_ceiling"] == "0.95"
    #: strict: an unmatched limit of 0.20 admits 0.40 at 0.49, not 0.50 ->
    #: no order (the off-grid book this used to be shown on is no longer
    #: priced from at all: BOOK_OFF_GRID, below)
    order, tr = unit(limits=dict(LIMITS, unmatched_usd=D(".2")),
                     strict_open=True)
    assert order is None and tr["skipped"] == {
        "UP": "OPEN_QTY_STRICT", "DOWN": "OPEN_QTY_STRICT"}
    assert unit(limits=dict(LIMITS, unmatched_usd=D(".2")))[0]["qty"] == D(".40")
    #: the lot ceiling: 0.49 + 0.47 = 0.96 passes 0.98, not 0.95
    late = dict(book={"bid": ".52", "ask": ".53"}, t=220)
    assert unit(HELD, **late)[0]["price"] == D(".47")
    order, tr = unit(HELD, lot_ceiling=D(".95"), **late)
    assert order is None and tr["skipped"]["DOWN"] == "ABOVE_CEILING"


# ================================================================ Q4 (a)
def _stale(t, kw):
    if t <= 60 and isinstance(kw.get("book"), dict):
        kw = dict(kw, book=dict(kw["book"], age_s=60.0))
    return kw


def test_q4a_stale_book_fails_closed(tmp_path, monkeypatch):
    """Was (B1): on a book 60 s old the mode SENT an opening and KEPT it
    for the 60 s, the controller's cancel filtered out. Now: nothing is
    sent, the step says INVENTORY_FIRST_BOOK_STALE, the controller's
    cancels are not filtered, and the opening goes out on the first fresh
    book. The bound is the existing one (`simple_rules_book`)."""
    sim = F.Sim(tmp_path, monkeypatch, static, extra_env=ENV)
    log, _ = run(sim, _stale)
    stale = [l for l in log if l["t"] <= 60]
    assert sim.ex.params.stale_book_s == 3.0
    assert {l["why"] for l in stale} == {"BOOK_STALE"}
    assert {l["ww"] for l in stale} == {"INVENTORY_FIRST_BOOK_STALE"}
    assert all(l["sent"] == 0 and l["vopen"] == 0 for l in stale)
    assert not any(l["skipped"] for l in stale)
    #: owner, 25 Dec ("require a fresh, stable quote before resubmitting"): nothing on the first fresh book
    #: after a stale one; the opening goes out on the second consecutive fresh book that agrees with it
    first, second = [l for l in log if l["t"] > 60][:2]
    assert first["sent"] == 0 and first["ww"] == "QUOTE_NOT_STABLE"
    assert second["sent"] == 1 and second["kind"] == "START"


def test_q4a_stale_book_must_send_and_keep_nothing(tmp_path, monkeypatch):
    """The review's required behaviour (was strict xfail, B1)."""
    sim = F.Sim(tmp_path, monkeypatch, static, extra_env=ENV)
    log, _ = run(sim, _stale)
    stale = [l for l in log if l["t"] <= 60]
    assert sum(l["sent"] for l in stale) == 0
    assert all(l["vopen"] == 0 for l in stale)


@pytest.mark.parametrize("age", [60.0, None, "x", -1.0, 2.5])
def test_q4a_an_order_resting_when_the_book_goes_stale_is_withdrawn(
        tmp_path, monkeypatch, age):
    """The opening rests from t=0 on a fresh book. From t=20 to t=40 the
    book is stale, of unknown or unreadable age, or over the pricing bound
    (2.0 s): the order is withdrawn on the first such step, nothing rests
    or is sent through the interval, and it is sent again once the quote is
    fresh and stable (the second fresh step)."""
    def aged(t, kw):
        if 20 <= t <= 40 and isinstance(kw.get("book"), dict):
            bk = dict(kw["book"])
            if age is None:
                bk.pop("age_s", None)
            else:
                bk["age_s"] = age
            kw = dict(kw, book=bk)
        return kw
    sim = F.Sim(tmp_path, monkeypatch, static, extra_env=ENV)
    log, _ = run(sim, aged)
    before = [l for l in log if l["t"] < 20]
    during = [l for l in log if 20 <= l["t"] <= 40]
    assert before[0]["sent"] == 1 and all(l["vopen"] == 1 for l in before)
    assert all(l["sent"] == 0 and l["vopen"] == 0 for l in during)
    assert {l["ww"] for l in during} == {"INVENTORY_FIRST_BOOK_STALE"}
    #: re-sent on the second consecutive fresh book that agrees with the first, not on the first
    assert [l["sent"] for l in log if l["t"] > 40][:2] == [0, 1]
    assert len(sim.venue.sent) == 2


@pytest.mark.parametrize("third", ["MOVED", "MISSING"])
def test_q4a_the_presend_reread_is_required_and_aborts_a_moved_book(
        tmp_path, monkeypatch, third):
    """Was (S3): the mode ran without the pre-send re-read. Now a lane
    without it is refused by name (NO_PRESEND_REREAD, in the conflict
    table above), and with it a send is aborted when the re-read is
    missing, unverified, moved, or would cross.

    An aborted send leaves an order row, and the window order cap (which
    the mode now requires, 1 to 4) counts every row: three aborts and the
    send are the four this window has, so the four kinds of abort are shown
    over two runs of three."""
    sim = F.Sim(tmp_path, monkeypatch, static, extra_env=ENV)
    assert X.presend_refresh_on()
    fresh = {"ok": True, "bid": D(".49"), "ask": D(".51")}
    box = {"q": dict(fresh)}

    def before(t, kw):
        sim.ex.presend_quote = lambda: box["q"]
        box["q"] = (
            {"ok": False, "reason": "AUTH_BOOK_STALE"} if t < 5 else
            dict(fresh, bid=D(".47"), ask=D(".48")) if t < 10 else   # crosses
            (dict(fresh, bid=D(".45")) if third == "MOVED" else None)
            if t < 15 else dict(fresh))
    log, _ = run(sim, before=before)
    held = [l for l in log if l["t"] < 15]
    assert all(l["sent"] == 0 and l["vopen"] == 0 for l in held)
    aborted = [r for r in sim.ex._ledger["orders"].values()
               if r.get("venue_order_id") is None]
    assert len(aborted) == 3
    assert next(l for l in log if l["t"] >= 15)["sent"] == 1
    assert len(sim.venue.sent) == 1


# ================================================================ Q4 (b)
def test_q4b_unreadable_or_crossed_books_propose_nothing():
    for bk in (None, {}, {"bid": ".9", "ask": ".1"}, {"bid": ".5", "ask": ".5"},
               {"bid": "0", "ask": ".5"}, {"bid": ".5", "ask": "1"},
               {"bid": "x", "ask": ".5"}, {"bid": ".5"}, {"bid": "NaN", "ask": ".6"}):
        order, tr = IF.propose(
            qty={s: D(0) for s in WW.SIDES}, cost={s: D(0) for s in WW.SIDES},
            pending=[], fills=[], book=bk, t_in_window_s=10, cfg=CFG,
            cap_usd=D(1), limits=LIMITS)
        assert order is None and tr["why"] == "BOOK_UNREADABLE", bk


def test_q4_fuzz_every_proposal_is_a_bounded_bid_below_its_own_ask():
    """Checked, no defect: 4000 random states. Price is on the cent grid,
    at or below the side's own bid and strictly below its ask; every
    partial fill of the one order stays inside window loss, unmatched,
    side and exposure limits (subset_risk, fee included); the reserved
    floor respects the threshold; the worst all-in loss never exceeds
    min(seed_downside, window loss, unmatched) while no floor was banked."""
    rnd, seen = random.Random(7), collections.Counter()
    for _ in range(4000):
        b = D(rnd.randrange(5, 990)) / 1000
        a = b + D(rnd.randrange(1, 60)) / 1000
        if a >= 1:
            continue
        fee = D(rnd.choice(["0", "0", "0.005", "0.01"]))
        fills = []
        for _n in range(rnd.randrange(0, 4)):
            s = rnd.choice(WW.SIDES)
            q = D(rnd.randrange(1, 60)) / 100
            fills.append((s, q, q * D(rnd.randrange(2, 70)) / 100))
        t = rnd.choice([0, 30, 89, 90, 150, 209, 210, 250, 294])
        order, tr = unit(fills, {"bid": str(b), "ask": str(a)}, t,
                         fee_per_share=fee)
        seen[tr["why"] if order is None else order["kind"]] += 1
        if order is None:
            continue
        s, px, q = order["side"], order["price"], order["qty"]
        own_bid = b if s == "UP" else 1 - a
        own_ask = a if s == "UP" else 1 - b
        assert order["post_only"] is True
        assert px % D("0.01") == 0 and q % D("0.01") == 0 and q > 0
        assert D("0.01") <= px <= own_bid < own_ask
        qty = {x: sum((f[1] for f in fills if f[0] == x), D(0)) for x in WW.SIDES}
        cost = {x: sum((f[2] for f in fills if f[0] == x), D(0)) for x in WW.SIDES}
        assert WW.subset_risk(qty, cost, [(s, q, px, q * fee)], LIMITS)["ok"]
        assert D(tr["reserved_floor"]) >= D(tr["threshold"])
        if t >= 210:
            assert order["kind"] == "IMPROVE_FLOOR"
        if D(tr["high_water"]) <= 0:
            worst = min(WW.reserved(qty, cost, [(s, q, px, q * fee)]).values())
            assert worst >= D("-0.40")
    assert {"START", "IMPROVE_FLOOR", "ACCUMULATE"} <= set(seen), seen


def test_q4c_subset_risk_is_monotone_in_the_single_order_quantity():
    """Checked, no defect: the binary search assumes ok(q) is monotone.
    Exhaustive on the cent grid for representative states and prices."""
    states = [({"UP": D(0), "DOWN": D(0)}, {"UP": D(0), "DOWN": D(0)}),
              ({"UP": D(".5"), "DOWN": D(0)}, {"UP": D(".245"), "DOWN": D(0)}),
              ({"UP": D("1.2"), "DOWN": D(".3")}, {"UP": D(".30"), "DOWN": D(".09")}),
              ({"UP": D(".5"), "DOWN": D(".5")}, {"UP": D(".2"), "DOWN": D(".2")})]
    for qty, cost in states:
        for s in WW.SIDES:
            for px in (D(".02"), D(".19"), D(".49"), D(".74"), D(".97")):
                oks = [WW.subset_risk(qty, cost, [(s, D(m) / 100, px, D(m) / 100 * D(".01"))],
                                      LIMITS)["ok"] for m in range(1, 121)]
                assert oks == sorted(oks, reverse=True), (qty, s, px)


# ================================================================ Q4 (d)
def test_q4d_one_sided_accumulation_walks_to_the_whole_loss_limit():
    """N1 (by design, stated plainly). Repeated same-side adds with NO
    opposite inventory end at exactly min(seed_downside, window loss,
    unmatched) = 0.40 all-in, under the frozen control limits (clip 0.50,
    exposure 1.00, unmatched 0.40, window loss 0.50) and the test's."""
    for limits in (LIMITS, dict(LIMITS, side_usd=D("1.20"))):
        fills, bid = [], D(".49")
        for _ in range(400):
            order, tr = unit(fills, {"bid": str(bid), "ask": str(bid + D(".02"))},
                             limits=limits)
            if order is None:
                if bid <= D(".01"):
                    break
                bid = max(D(".01"), bid - D(".01"))
                continue
            if order["side"] != "UP":      # the opposite bid never fills
                bid = max(D(".01"), bid - D(".01"))
                continue
            fills.append(("UP", order["qty"], order["qty"] * order["price"]))
        cost = sum(f[2] for f in fills)
        assert len(fills) >= 2 and D("0.39") < cost <= D("0.40")
        got = unit(fills, {"bid": ".01", "ask": ".03"}, limits=limits)[0]
        assert got is None or got["side"] == "DOWN"       # UP is exhausted
        assert all(f[0] == "UP" for f in fills)


def test_q4d_scripted_oscillating_window_one_sided_then_late_complement(
        tmp_path, monkeypatch):
    """Scripted simulation, not a result. START DOWN 0.50@0.34, ACCUMULATE
    0.50@0.28 and 0.34@0.26: 1.34 DOWN, 0 UP, all-in 0.3984 at t=35 s.
    Was: the complement was then bought EARLY at 0.74/0.73 (pair cost
    1.03) and the window settled at -0.2199. Now no complement is sent
    before 210 s (no single clip makes the worst settlement non-negative),
    and late ones only inside the 0.98 ceiling: UP 0.50@0.68 and 0.24@0.66
    against a 0.2973 average. Final vector UP -0.1568 / DOWN +0.4432; the
    script settles UP, i.e. -0.1568."""
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=ENV)
    log, rep = run(sim)
    at35 = next(l for l in log if l["t"] == 35.0)
    assert at35["payoffs"] == {"UP": "-0.3984", "DOWN": "0.9416"}
    assert sent(sim) == [("DOWN", "0.34", "0.50"), ("DOWN", "0.28", "0.50"),
                         ("DOWN", "0.26", "0.34"), ("UP", "0.68", "0.50"),
                         ("UP", "0.66", "0.24")]
    kinds = [(l["t"], l["kind"]) for l in log if l["kind"]]
    assert [k for _t, k in kinds] == ["START", "ACCUMULATE", "ACCUMULATE",
                                      "IMPROVE_FLOOR", "IMPROVE_FLOOR"]
    assert all(t >= 210 for t, k in kinds if k == "IMPROVE_FLOOR")
    inv = sim.ex.inventory(F.M0)
    up, dn = inv["UP"], inv["DOWN"]
    assert (up["qty"], up["cost"], dn["qty"], dn["cost"]) == (
        D("0.74"), D("0.4984"), D("1.34"), D("0.3984"))
    total = up["cost"] + dn["cost"]
    assert (up["qty"] - total, dn["qty"] - total) == (D("-0.1568"), D("0.4432"))
    assert D(str(rep["settlement"]["settlement_pnl"])) == D("-0.1568")
    for px in ("0.68", "0.66"):
        assert D(px) + dn["cost"] / dn["qty"] <= CEIL


def test_q4g_control_property_pair_cost_below_one(tmp_path, monkeypatch):
    """The review's required behaviour (was strict xfail, B2):
    tests/test_l5_btc5m_winwin_live_fix2.py asserts cu/up + cd/dn < 1 for
    the control mode; the same assertion on this mode's window."""
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=ENV)
    sim.session.run()
    inv = sim.ex.inventory(F.M0)
    assert (inv["UP"]["cost"] / inv["UP"]["qty"]
            + inv["DOWN"]["cost"] / inv["DOWN"]["qty"]) < D("1")


# ================================================================ Q4 (g)
HELD = [("UP", D(".5"), D(".245"))]                 # 0.50 UP at 0.49


def test_q4g_the_complement_is_bounded_early_and_late():
    """Was (B2): late, the complement was bid at 0.98 against a 0.49 leg
    (pair 1.47); early, a 1.01 pair was taken at once. Now the ONE place
    that admits a complement is `IF.complement_verdict`:

      early  only when the worst settlement after it is non-negative;
      late   risk reduction, but pair cost at or under the existing
             ceiling (0.98 here: seed_max_pair, COMPLETION_CAP_MAX)."""
    order, tr = unit(HELD, {"bid": ".01", "ask": ".02"}, t=220)
    assert order is None and tr["skipped"]["DOWN"] == "ABOVE_CEILING"
    order, tr = unit(HELD, {"bid": ".47", "ask": ".48"}, t=20)
    assert order is None and tr["skipped"]["DOWN"] == "ABOVE_CEILING"
    assert tr["ceiling"] == "0.98" and tr["phase"] == "EARLY"
    #: each side of the LATE bound: 0.49 + 0.49 = 0.98 is sent, 0.50 is not
    order, tr = unit(HELD, {"bid": ".50", "ask": ".51"}, t=220)
    assert (order["kind"], order["side"], order["price"], order["qty"]) == (
        "IMPROVE_FLOOR", "DOWN", D(".49"), D(".5"))
    assert {k: D(v) for k, v in tr["if_filled"].items()} == {
        "UP": D("0.01"), "DOWN": D("0.01")}
    order, tr = unit(HELD, {"bid": ".49", "ask": ".50"}, t=220)
    assert order is None and tr["skipped"]["DOWN"] == "ABOVE_CEILING"
    #: the fee is inside the pair cost: 0.49 + 0.01 + 0.49 > 0.98
    order, tr = unit(HELD, {"bid": ".50", "ask": ".51"}, t=220,
                     fee_per_share=D(".01"))
    assert order is None and tr["skipped"]["DOWN"] == "ABOVE_CEILING"
    #: each side of the EARLY bound, on an imbalance one clip cannot close:
    #: 1.00 UP for 0.31; 0.50 DOWN at 0.39 leaves DOWN at -0.005 (not sent
    #: early, sent late: pair 0.70), at 0.38 leaves exactly 0 (sent early)
    big = [("UP", D("1"), D(".31"))]
    order, tr = unit(big, {"bid": ".60", "ask": ".61"}, t=20)
    assert order is None and tr["skipped"]["DOWN"] == "EARLY_NEGATIVE"
    order, _ = unit(big, {"bid": ".60", "ask": ".61"}, t=220)
    assert (order["side"], order["price"], order["qty"]) == (
        "DOWN", D(".39"), D(".5"))
    order, tr = unit(big, {"bid": ".61", "ask": ".62"}, t=20)
    assert (order["side"], order["price"]) == ("DOWN", D(".38"))
    assert min(D(v) for v in tr["if_filled"].values()) == 0
    for late in (False, True):
        assert IF.complement_verdict(late=late, unit=D(".49"),
                                     other_unit=D(".49"), worst_after=D("0"),
                                     ceiling=None) == "NO_CEILING"
    assert IF.complement_ceiling(CFG) == D("0.98")
    assert IF.complement_ceiling(CFG, D("0.95")) == D("0.95")
    assert IF.complement_ceiling(CFG, D("0.99")) == D("0.98")
    assert IF.complement_ceiling(dict(CFG, seed_max_pair=D("0.90"))) == D("0.90")
    assert IF.complement_ceiling(dict(CFG, seed_max_pair=None)) is None


def test_q4g_no_completion_above_the_locked_ceiling():
    """The review's required behaviour (was strict xfail, B2)."""
    order, _ = unit(HELD, {"bid": ".01", "ask": ".02"}, t=220)
    assert order is None or D(".49") + order["price"] <= WW.COMPLETION_CAP_MAX


def test_q4_start_has_no_price_band():
    """N2. The opening takes whichever side is cheaper, at any price: a
    0.02 lottery leg. Was also: 0.40 shares at 0.98 when the other side is
    off the cent grid; such a book now gives no order at all."""
    order, _ = unit(book={"bid": ".02", "ask": ".04"})
    assert (order["kind"], order["side"], order["price"]) == ("START", "UP", D(".02"))
    order, tr = unit(book={"bid": ".005", "ask": ".015"})
    assert order is None and tr["why"] == "BOOK_OFF_GRID"


# ================================================================ Q4 (e,f)
def test_q4e_fee_is_never_negative_in_the_proposal():
    order, tr = unit(HELD, {"bid": ".19", "ask": ".20"}, fee_per_share=D("-0.01"))
    assert order is None and tr["why"] == "INVALID_STATE"
    assert WW.BOUNDS["maker_fee_per_share"][0] == 0
    row = {"post_only": True, "venue_fees": "-0.02", "price": "0.3"}
    assert X.booked_order_fee(row, D(".5"), D("0.11")) == 0      # rebate -> 0


@pytest.mark.parametrize("fee", ["0", "0.01", "0.02"])
@pytest.mark.parametrize("side_cap", [".5", "1.00"])
def test_q4ef_sizing_reserves_the_commission_the_venue_states(
        tmp_path, monkeypatch, fee, side_cap):
    """Was (S2): the venue stated 0.02 a maker fill, the mode sized with
    the configured 0, the one-sided all-in cost reached 0.42 against the
    0.40 limit and the mode answered FLOOR_ALREADY_BREACHED for the other
    250 s. Now each order reserves the largest commission the venue has
    stated for one of ours (`_inventory_first_fees`): at 0, 0.01 and 0.02
    a fill the all-in floor never goes below -0.40, the breach is never
    reported, and the late complement is still sent."""
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=dict(
        ENV, L5_BTC5M_STRADDLE_MAX_SIDE_USD=side_cap))
    sim.venue.fee = fee
    log, _ = run(sim)
    assert "FLOOR_ALREADY_BREACHED" not in {l["ww"] for l in log}
    floors = [D(l["floor"]) for l in log if l["floor"] is not None]
    assert floors and min(floors) >= -LIMITS["unmatched_usd"]
    st = sim.ex._profit_lock_state(F.M0)
    n = sum(1 for r in sim.ex._ledger["orders"].values()
            if D(r["filled_qty"]) > 0)
    raw = sim.ex._ledger["inventory"][F.M0]
    assert sum(st["cost"].values()) == sum(
        D((raw.get(s_) or {}).get("cost", "0")) for s_ in WW.SIDES) + D(fee) * n
    assert any(l["kind"] == "IMPROVE_FLOOR" for l in log)
    assert st["qty"]["UP"] > 0 and st["qty"]["DOWN"] > 0
    assert sim.ex._inventory_first_fees(0)[1] == D(fee)


def test_q4e_all_in_cost_with_venue_commission_stays_within_limit(
        tmp_path, monkeypatch):
    """The review's required behaviour (was strict xfail, S2)."""
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=ENV)
    sim.venue.fee = "0.02"
    log, _ = run(sim)
    for l in log:
        if l["floor"] is not None:
            assert D(l["floor"]) >= -LIMITS["unmatched_usd"], l["t"]


def test_q4e_the_fee_basis_and_what_it_cannot_know():
    """The reserve is max(configured fee a share x q, largest stated
    commission an order, largest stated commission a share x q). Before
    the venue has stated any commission only the configured fee is known:
    the FIRST fill of a ledger is the one order that can be charged more
    than was reserved. It breaches the 0.40 limit only if that opening was
    priced above 0.76 (0.50 shares), which the opening rule reaches only
    when the other side's bid is under one cent (next test, N2)."""
    assert IF.order_fee(D(".5"), D("0"), D("0"), D("0")) == 0
    assert IF.order_fee(D(".5"), D(".01"), D(".02"), D(".03")) == D(".02")
    assert IF.order_fee(D("1"), D(".01"), D(".02"), D(".03")) == D(".03")
    assert IF.order_fee(D("4"), D(".01"), D(".02"), D("0")) == D(".04")
    held = [("UP", D(".5"), D(".265"))]            # 0.49 + 0.02 stated
    a, _ = unit(held, {"bid": ".30", "ask": ".32"})
    b, tr = unit(held, {"bid": ".30", "ask": ".32"}, fee_per_order=D(".02"))
    assert (a["qty"], b["qty"]) == (D(".45"), D(".38"))
    assert tr["reserved_fee"] == "0.02"
    assert D(tr["reserved_floor"]) >= D("-0.40")
    assert D(".265") + b["qty"] * b["price"] + D(".02") <= D(".40")


def test_q4f_breached_floor_proposes_no_risk_reduction():
    """S2/N: floor below the threshold -> nothing, even a 0.10 complement
    that would turn +0.59/-0.41 into +0.49/+0.49 is not offered."""
    fills = [("UP", D("1"), D(".41"))]
    order, tr = unit(fills, {"bid": ".89", "ask": ".90"})
    assert order is None and tr["why"] == "FLOOR_ALREADY_BREACHED"


def test_q4h_fees_are_inside_the_state_cost_exactly_once(tmp_path,
                                                         monkeypatch):
    """Checked, no defect: `_profit_lock_state` adds each booked fee to the
    RAW ledger cost, so the cost the proposer reads is fee-inclusive once
    with payoff sizing ON (inventory() adds the fee too) and OFF."""
    out = {}
    for i, ps in enumerate(("ON", "")):
        with monkeypatch.context() as mp:
            sim = F.Sim(tmp_path / str(i), mp, F.oscillating, extra_env=dict(
                ENV, **{X.STRADDLE_PAYOFF_SIZING_ENV: ps}))
            sim.venue.fee = "0.02"
            sim.session.run()
            st = sim.ex._profit_lock_state(F.M0)
            raw = sim.ex._ledger["inventory"][F.M0]
            n = sum(1 for r in sim.ex._ledger["orders"].values()
                    if D(r["filled_qty"]) > 0)
            assert sum(st["cost"].values()) == sum(
                D((raw.get(s) or {}).get("cost", "0")) for s in WW.SIDES) + D("0.02") * n
            out[ps] = (bool(X.straddle_payoff_sizing()), sum(st["cost"].values()),
                       sum(v["cost"] for v in sim.ex.inventory(F.M0).values()),
                       D("0.02") * n)
    assert out["ON"][0] is True and out[""][0] is False
    assert out["ON"][1] == out[""][1] == out["ON"][2]          # all-in, once
    assert out[""][3] > 0
    assert out[""][2] == out[""][1] - out[""][3]  # inventory() without fees


# ===================================================================== Q5
def rest_path(t):
    """START UP 0.50@0.49 fills at t=5; the book is then static 0.30/0.32."""
    if t < 4:
        return {"bid": D(".49"), "ask": D(".51"), "age_s": 0.1}
    return {"bid": D(".30"), "ask": D(".32"), "age_s": 0.1}


@pytest.mark.parametrize("side_cap", [".5", "1.00"])
def test_q5_static_book_no_cancel_replace_loop(tmp_path, monkeypatch,
                                               side_cap):
    """Was (S1a): on a book that does not move for 260 s the same order
    was sent, cancelled on the next step and sent again, 28 sends in one
    window, because the per-side ceiling counted the mode's OWN resting
    order as a second commitment. Now: 2 sends in the window (the opening
    and one discounted add), the add RESTS from t=5 to the late phase and
    is withdrawn once at 210 s; nothing is sent late (the complement at
    0.68 would make a 1.17 pair)."""
    sim = F.Sim(tmp_path, monkeypatch, rest_path, extra_env=dict(
        ENV, L5_BTC5M_STRADDLE_MAX_SIDE_USD=side_cap))
    log, _ = run(sim)
    assert sent(sim) == [("UP", "0.49", "0.50"), ("UP", "0.30", "0.50")]
    resting = [l for l in log if 10 <= l["t"] < 210]
    assert all(l["kept"] and l["sent"] == 0 and l["vopen"] == 1
               for l in resting)
    assert len({l["kept"] for l in resting}) == 1
    late = [l for l in log if l["t"] >= 210]
    assert late[0]["cx"] and all(l["sent"] == 0 for l in late)
    assert all(l["vopen"] == 0 for l in late[1:])
    rows = list(sim.ex._ledger["orders"].values())
    assert collections.Counter(r["state"] for r in rows) == {
        "FILLED": 1, "CANCELLED": 1}


def test_q5_static_book_keeps_its_order(tmp_path, monkeypatch):
    """The review's required behaviour (was strict xfail, S1)."""
    sim = F.Sim(tmp_path, monkeypatch, rest_path, extra_env=ENV)
    run(sim)
    assert len(sim.venue.sent) <= 4


@pytest.mark.parametrize("ticks, sends", [("", 4), ("1", 4), ("2", 4)])
def test_q5_moving_bid_repricing_is_bounded_by_the_existing_band(
        tmp_path, monkeypatch, ticks, sends):
    """Was (S1b): pegged to a bid that moves a tick a step, 9 sent and 9
    cancelled in the 90 s an opening may be sent. Without a keep band that
    is unchanged (the order is priced AT the bid, so any move is a
    re-price). With the package's existing L5_BTC5M_KEEP_VALID_RESTING the
    order is kept while the bid is within that many ticks: 6 sends at 1
    tick (the frozen package's value), 5 at 2. The market runs away from a
    maker bid on this path: nothing fills, the window ends flat.

    Those three figures were measured on a lane without the window order
    cap. The mode no longer runs without one (1 to 4), and every re-priced
    opening is an order row the cap counts: 4 sends on each, the rest
    refused WINDOW_ORDER_CAP; the band still keeps the order (below)."""
    sim = F.Sim(tmp_path, monkeypatch, F.one_way, extra_env=dict(
        ENV, L5_BTC5M_KEEP_VALID_RESTING=ticks))
    log, _ = run(sim)
    rows = sim.ex._ledger["orders"].values()
    assert len(sim.venue.sent) == sends
    assert collections.Counter(r["state"] for r in rows) == {
        "CANCELLED": sends}
    inv = sim.ex.inventory(F.M0)
    assert all(v["qty"] == 0 and v["cost"] == 0 for v in inv.values())
    assert max(l["vopen"] for l in log) == 1
    if ticks:
        kept = [s_["inventory_first"]["reprice_suppressed"]
                for s_ in sim.steps()
                if (s_.get("inventory_first") or {}).get("reprice_suppressed")]
        assert kept and all(k["band_ticks"] == int(ticks) for k in kept)


@pytest.mark.parametrize("path", [F.oscillating, F.one_way, rest_path, static])
def test_q5_the_window_order_ceiling_cannot_be_passed_by_churn(
        tmp_path, monkeypatch, path):
    """With the existing per-window ceiling (L5_BTC5M_MAX_ORDERS_PER_WINDOW)
    set to 4, at most 4 orders that ADD risk are sent on any path; further
    ones are refused WINDOW_ORDER_CAP by `_place`, and an order that
    reduces unmatched inventory is still not refused by it."""
    sim = F.Sim(tmp_path, monkeypatch, path, extra_env=dict(
        ENV, **{X.WINDOW_ORDER_CAP_ENV: "4"}))
    log, _ = run(sim)
    adds = [k for k in (l["kind"] for l in log if l["sent"])
            if k != "IMPROVE_FLOOR"]
    assert len(adds) <= 4
    assert max(l["vopen"] for l in log) <= 1


def test_q5_partial_fill_cancel_in_flight_and_late_fill(tmp_path,
                                                        monkeypatch):
    """Checked, no defect. Opening fills 0.20, the remainder's cancel stays
    unconfirmed for 8 reads and a further 0.15 fills meanwhile: nothing is
    sent while the cancel is unconfirmed, never two orders at the venue or
    in the ledger, and the complement is sized on the 0.35 actually held."""
    sim, box = F.Sim(tmp_path, monkeypatch, static, extra_env=ENV), {}

    def before(t, kw):
        v = sim.venue
        if t == 5.0:
            box["oid"] = venue_open(sim)[0]
            v.fill(box["oid"], "0.20")
            v.lag[box["oid"]] = 8
        if t == 15.0:
            v.cum[box["oid"]] = "0.35"
    log, _ = run(sim, before=before)
    waiting = [l for l in log if l["pending_cancel"]]
    assert len(waiting) >= 5 and all(l["sent"] == 0 for l in waiting)
    assert max(l["vopen"] for l in log) == 1
    assert max(len(l["open"]) for l in log) == 1
    assert sent(sim)[:2] == [("UP", "0.49", "0.50"), ("DOWN", "0.49", "0.35")]
    assert sim.ex.inventory(F.M0)["UP"]["qty"] == D("0.35")


def test_q5_fill_that_beats_the_cancel_is_booked_before_the_next_order(
        tmp_path, monkeypatch):
    """Checked, no defect."""
    def path(t):
        return static(t) if t < 4 else {"bid": D(".50"), "ask": D(".52"), "age_s": .1}
    sim = F.Sim(tmp_path, monkeypatch, path, extra_env=ENV)

    def before(t, kw):
        if t == 5.0:
            sim.venue.fill_on_cancel.add(venue_open(sim)[0])
    log, _ = run(sim, before=before)
    assert log[1]["cx"] and log[1]["sent"] == 0
    assert sent(sim)[:2] == [("UP", "0.49", "0.50"), ("DOWN", "0.48", "0.50")]
    assert max(l["vopen"] for l in log) == 1


def test_q5_restart_mid_window_keeps_the_one_open_order(tmp_path,
                                                        monkeypatch):
    """Checked, no defect: a NEW executor on the same durable ledger from
    t=10 s finds the resting order, keeps it and sends no second one."""
    sim, box = F.Sim(tmp_path, monkeypatch, static, extra_env=ENV), {}

    def swap(t):
        if t >= 10.0 and "ex" not in box:
            box["ex"] = X.Btc5mExecutor(
                sim.venue, sim.ledger, now_fn=lambda: dt.datetime.fromtimestamp(
                    sim.clock(), F.UTC))
            box["open"] = [r for r in box["ex"]._ledger["orders"].values()
                           if r.get("state") in X.OPEN]
        return box["ex"].step if "ex" in box else None
    log, _ = run(sim, swap=swap)
    assert len(box["open"]) == 1 and box["open"][0]["reason"] == WW.REASON
    assert len(sim.venue.sent) == 1 and max(l["vopen"] for l in log) == 1


# ===================================================================== Q3
def test_q3_last_step_is_265s_and_the_runner_close_withdraws_the_order(
        tmp_path, monkeypatch):
    """Checked. `step` is last called at t=265 (runner stop = 270). Was:
    the mode still SENT a new complement at 215..265 (0.68 against a 0.49
    leg). Now nothing is sent from 210 s on this path (that complement is
    above the ceiling) and the add resting at 210 is withdrawn there. An
    order that IS resting at the cutoff (the late complement of the second
    script, bid from 215 s and never reached) is withdrawn by the runner's
    close: nothing is open in the ledger or at the venue afterwards."""
    sim = F.Sim(tmp_path, monkeypatch, rest_path, extra_env=ENV)
    log, rep = run(sim)
    assert log[-1]["t"] == 265.0
    assert all(l["sent"] == 0 for l in log if l["t"] >= 210)
    assert not [r for r in sim.ex._ledger["orders"].values()
                if r.get("state") in X.OPEN]
    assert venue_open(sim) == []
    assert rep["settlement"]["settled"] is True
    assert sim.ex.inventory(F.M0)["DOWN"]["qty"] == 0


def test_q3_an_order_resting_at_the_cutoff_is_withdrawn_by_the_close(
        tmp_path, monkeypatch):
    def path(t):
        if t < 4:
            return static(t)
        if t < 212:                 # UP 0.49 fills; DOWN bid 0.68: no pair
            return {"bid": D(".30"), "ask": D(".32"), "age_s": 0.1}
        return {"bid": D(".52"), "ask": D(".54"), "age_s": 0.1}  # DOWN 0.46
    sim = F.Sim(tmp_path, monkeypatch, path, extra_env=ENV)
    log, rep = run(sim)
    late = [l for l in log if l["t"] >= 215]
    assert late[0]["sent"] == 1 and late[0]["kind"] == "IMPROVE_FLOOR"
    assert sent(sim)[-1] == ("DOWN", "0.46", "0.50")
    assert log[-1]["t"] == 265.0 and log[-1]["vopen"] == 1
    assert not [r for r in sim.ex._ledger["orders"].values()
                if r.get("state") in X.OPEN]
    assert venue_open(sim) == []
    assert sim.ex.inventory(F.M0)["DOWN"]["qty"] == 0


# ===================================================================== Q8
def test_q8_what_the_patch_executor_tests_do_not_look_at(tmp_path,
                                                         monkeypatch):
    """S4. The patch counts OPEN rows in the ledger only (the venue is
    never counted), the scripted venue charges no fee, and its final
    assertion holds for an empty inventory."""
    sim = F.Sim(tmp_path, monkeypatch, F.oscillating, extra_env=ENV)
    assert sim.venue.fee == "0"
    log, _ = run(sim)
    assert max(l["vopen"] for l in log) == 1          # holds, but unasserted
    empty = {s: {"qty": D(0), "cost": D(0)} for s in WW.SIDES}
    assert min(empty[s]["qty"] for s in WW.SIDES) - sum(
        empty[s]["cost"] for s in WW.SIDES) >= D("-.4")
