"""dev/l5-reward-aware (30 Nov, issue #251): PMUS_REWARD_LEDGER (default
off). Measurement of what our ACTUAL resting best-bid orders score in each
programme period, a conservative projection against the programme minimum
under a NAMED aggregation assumption, exact-once reconciliation of venue
reward rows, and a ranking REPORT that is not wired into selection.
No network, no orders, no money."""
import json
import os
import time
from decimal import Decimal as D

import pytest

from src import pmus_reward_allocation_advisory as RA
from src import pmus_reward_calibration as RC
from src import pmus_rn1_replica as R
from src import pmus_sports_rewards as SR
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, resting)

PROB = {"p": D("0.55"), "lo": D("0.54"), "hi": D("0.56"), "source": "intl"}
PER = {"programId": "P1", "period": "daily", "df": 0.5, "targetSize": 100.0,
       "maxSpread": 0.03, "pool_rate_usd_s": 40.0 / 86400.0}


def _book(bids, offers):
    return {"bids": [{"px": {"value": str(p)}, "qty": str(q)}
                     for p, q in bids],
            "offers": [{"px": {"value": str(p)}, "qty": str(q)}
                       for p, q in offers]}


# --------------------------------------------------------- flags
def test_flags_default_off():
    if os.getenv("PMUS_REWARD_LEDGER") is None:
        assert M.REWARD_LEDGER is False
    if os.getenv("PMUS_REWARD_LEDGER_SELECT") is None:
        assert M.REWARD_LEDGER_SELECT is False
    src = open(M.__file__).read()
    assert 'getenv("PMUS_REWARD_LEDGER"' in src
    # the reserved flag is echoed in the report and read nowhere else
    uses = [ln for ln in src.splitlines() if "REWARD_LEDGER_SELECT" in ln
            and not ln.lstrip().startswith("#")]
    assert len(uses) == 2 and any("select_flag_reserved" in u for u in uses)


def test_default_minimum_scope_is_the_documented_one():
    assert RA.MIN_SCOPE_DEFAULT == "program_period_day"
    assert RA.min_scope("nonsense") == "program_period_day"
    assert RA.min_scope(" Account_Day ") == "account_day"
    assert "inferred" in RA.MIN_SCOPE_BASIS["account_day"]
    assert "unverified" in RA.MIN_SCOPE_BASIS["program_period_day"]


# ------------------------------------------- a. qualifying measurement
def test_own_size_is_excluded_from_the_competing_denominator():
    # 60 at the touch of which 10 are ours, 80 one tick back (2 ours)
    s = SR.own_side_detail([(0.48, 60), (0.47, 80), (0.46, 500)],
                           [(0.48, 10), (0.47, 2), (0.46, 2)],
                           0.01, 0.5, 100.0, True)
    assert s["qualifies"] and s["levels_in_range"] == 2
    assert s["own_score"] == pytest.approx(10 + 0.5 * 2)
    assert s["competing_score"] == pytest.approx(50 + 0.5 * 78)
    assert s["competing_size_in_range"] == pytest.approx(128)
    assert s["share"] == pytest.approx(11 / (11 + 89))
    lv = {o["ticks_from_best"]: o for o in s["own_levels"]}
    assert lv[0]["inside_walk"] and lv[1]["inside_walk"]
    # the third level is beyond the Target Size walk: rests, scores nothing
    assert not lv[2]["inside_walk"] and lv[2]["score"] == 0.0
    assert s["own_qty"] == 14 and s["own_qty_inside"] == 12


def test_side_below_target_size_scores_nothing():
    s = SR.own_side_detail([(0.48, 20), (0.47, 30)], [(0.48, 2)],
                           0.01, 0.5, 100.0, True)
    assert not s["qualifies"] and s["share"] == 0.0 and s["own_score"] == 0.0


def test_max_spread_needs_both_sides_or_nothing_scores():
    own_y, own_n = [(0.48, 2)], [(0.50, 2)]         # NO 0.50 = offer 0.50
    ok = SR.resting_qualification(
        _book([(0.48, 300)], [(0.50, 300)]), PER, own_y, own_n, 0.01)
    assert ok["max_spread_ok"] is True
    assert ok["qualifying_qty"] == 4 and ok["resting_qty"] == 4
    assert ok["share"] == pytest.approx(0.5 * (2 / 300 + 2 / 300))
    assert ok["competing_size_in_range"] == pytest.approx(596)
    assert ok["sides"]["NO"]["levels"][0]["px"] == pytest.approx(0.50)
    # the offer side is too thin: with maxSpread NEITHER side scores
    thin = SR.resting_qualification(
        _book([(0.48, 300)], [(0.50, 20)]), PER, own_y, own_n, 0.01)
    assert thin["max_spread_ok"] is False and thin["share"] == 0.0
    assert thin["qualifying_qty"] == 0 and thin["rate_usd_s"] == 0.0
    assert thin["why"] == "max_spread_or_target_not_met"
    # book wider than 2 x maxSpread: nothing scores
    wide = SR.resting_qualification(
        _book([(0.40, 300)], [(0.50, 300)]), PER, [(0.40, 2)], own_n, 0.01)
    assert wide["share"] == 0.0
    # no maxSpread: each side stands alone
    free = SR.resting_qualification(
        _book([(0.48, 300)], [(0.50, 20)]), dict(PER, maxSpread=None),
        own_y, own_n, 0.01)
    assert free["sides"]["YES"]["share"] > 0
    assert free["sides"]["NO"]["share"] == 0.0 and free["qualifying_qty"] == 2


def test_paying_periods_lists_every_period_and_flags_unknown_terms():
    prog = {"eventStartTime": None, "periods": [
        {"programId": "A", "pool": 40.0, "period": "daily", "df": 0.5,
         "target": 100.0, "maxSpread": 0.03, "status": "active",
         "start": "2026-01-01T00:00:00Z", "unknown_terms": []},
        {"programId": "B", "pool": 30.0, "period": "live", "df": 0.5,
         "target": 50.0, "maxSpread": None, "status": "active",
         "start": "2026-01-01T00:00:00Z", "unknown_terms": ["rewardCap"]},
        {"programId": "C", "pool": 30.0, "period": "daily", "df": 0.5,
         "target": 50.0, "maxSpread": None, "status": "ended",
         "start": "2026-01-01T00:00:00Z", "unknown_terms": []}]}
    got = SR.paying_periods(prog, 1_800_000_000.0, event_live=True)
    assert [p["programId"] for p in got] == ["A", "B"]
    assert got[0]["eligible"] and not got[1]["eligible"]
    assert got[0]["pool_rate_usd_s"] == pytest.approx(40.0 / 86400.0)


# ---------------------------- c. minimum: a named, configurable assumption
FIVE = [{"day": "2026-11-30", "slug": "m%d" % i, "programId": "P%d" % i,
         "period": "live", "usd": "0.20"} for i in range(5)]


def test_owner_example_five_programmes_at_20_cents_pay_nothing():
    """$0.20 in each of five programmes with a $1 minimum: nothing is
    payable under the documented programme-period reading."""
    g = RA.payable_by_group(FIVE, "program_period_day", 1)
    assert len(g) == 5 and all(v["below_minimum"] for v in g.values())
    assert sum(D(v["payable_if_paid_as_projected_usd"])
               for v in g.values()) == 0
    assert all(v["shortfall_usd"] == "0.800000" for v in g.values())
    assert all(v["markets_needed_at_this_rate"] == 5 for v in g.values())
    c = RA.concentration({k: v["projected_usd"] for k, v in g.items()}, 1)
    assert c["spread_payable_usd"] == "0"
    assert D(c["concentrated_payable_usd"]) == D("1.00")
    assert c["concentration_crosses_minimum"] is True
    assert D(c["lost_to_minimum_when_spread_usd"]) == D("1.00")


def test_the_inferred_account_day_reading_is_a_different_answer():
    """The same projections under the INFERRED account-day reading clear
    the minimum. The two readings disagree, so the scope is reported, never
    assumed silently."""
    g = RA.payable_by_group(FIVE, "account_day", 1)
    assert list(g) == ["account|2026-11-30"]
    assert not g["account|2026-11-30"]["below_minimum"]
    assert D(g["account|2026-11-30"]["payable_if_paid_as_projected_usd"]) \
        == D("1.00")
    assert all(v["below_minimum"] for v in RA.payable_by_group(
        FIVE, "contract_period", 1).values())


def test_same_programme_markets_pool_but_dates_and_programmes_do_not():
    items = [
        {"day": "d1", "slug": "a", "programId": "P", "period": "live",
         "usd": 0.6},
        {"day": "d1", "slug": "b", "programId": "P", "period": "live",
         "usd": 0.5},
        {"day": "d2", "slug": "a", "programId": "P", "period": "live",
         "usd": 0.9},
        {"day": "d1", "slug": "c", "programId": "Q", "period": "live",
         "usd": 0.9}]
    g = RA.payable_by_group(items, "program_period_day", 1)
    assert not g["P|live|d1"]["below_minimum"]
    assert g["P|live|d2"]["below_minimum"] and g["Q|live|d1"]["below_minimum"]
    # a buffer raises the bar (allocation frontier arithmetic)
    assert RA.payable_by_group(items, "program_period_day", 1, 0.25)[
        "P|live|d1"]["below_minimum"]


def test_ineligible_or_unidentified_reward_is_never_payable():
    items = [{"day": "d", "slug": "a", "programId": "P", "period": "live",
              "usd": 5.0, "eligible": False},
             {"day": "d", "slug": "b", "programId": None, "period": "live",
              "usd": 5.0}]
    g = RA.payable_by_group(items, "program_period_day", 1)
    assert all(v["below_minimum"] for v in g.values())
    assert all(D(v["payable_if_paid_as_projected_usd"]) == 0
               for v in g.values())


# ------------------------------------------ d. reconciliation, exact-once
ROWS = [
    {"marketSlug": "aec-atp-a-b-2026-11-18", "date": "2026-11-18",
     "programType": "liquidityProgram", "status": "PAID", "reward": 0.30},
    {"marketSlug": "aec-atp-c-d-2026-11-18", "date": "2026-11-18",
     "programType": "liquidityProgram", "status": "SKIPPED", "reward": 0.10},
    {"marketSlug": "aec-atp-e-f-2026-11-19", "date": "2026-11-19",
     "programType": "liquidityProgram", "status": "PENDING", "reward": 0.50}]
PROJ = {"2026-11-18": {
    "aec-atp-a-b-2026-11-18": {"P|live|s": {"cons_usd": 0.60}},
    "aec-atp-c-d-2026-11-18": {"P|live|s": {"cons_usd": 0.40}}},
    "2026-11-19": {
    "aec-atp-e-f-2026-11-19": {"P|live|s": {"cons_usd": 0.70}},
    "aec-atp-g-h-2026-11-19": {"P|live|s": {"cons_usd": 0.25}}}}


def test_rows_are_counted_exactly_once_however_often_they_are_read():
    store = {}
    assert RC.merge_rows(store, ROWS, "t1")["new"] == 3
    for _ in range(5):
        n = RC.merge_rows(store, ROWS, "t2")
        assert n["new"] == 0 and n["changed"] == 0
    r = RC.ledger_reconcile(store, PROJ)
    assert (D(r["paid_usd"]), D(r["pending_usd"]), D(r["skipped_usd"])) == \
        (D("0.3"), D("0.5"), D("0.1"))
    assert D(r["money_usd"]) == D("0.3") and r["rows"] == 3


def test_pending_becomes_paid_once_and_paid_is_never_downgraded():
    store = {}
    RC.merge_rows(store, ROWS, "t1")
    paid = [dict(ROWS[2], status="PAID", reward=0.45)]
    assert RC.merge_rows(store, paid, "t2")["changed"] == 1
    r = RC.ledger_reconcile(store, PROJ)
    assert D(r["paid_usd"]) == D("0.75") and D(r["pending_usd"]) == 0
    # a later stale read still showing PENDING does not un-pay it
    RC.merge_rows(store, [ROWS[2]], "t3")
    assert D(RC.ledger_reconcile(store, PROJ)["paid_usd"]) == D("0.75")


def test_only_paid_is_money_and_pending_never_enters_the_ratio():
    store = {}
    RC.merge_rows(store, ROWS, "t1")
    r = RC.ledger_reconcile(store, PROJ, min_rows=2)
    cal = r["calibration"]
    # resolved market-days: a-b PAID 0.30 of 0.60, c-d SKIPPED 0 of 0.40
    assert cal["resolved_market_days"] == 2
    assert cal["ratio_paid_over_projected"] == pytest.approx(0.30)
    assert cal["calibrated"] and cal["applied"] == pytest.approx(0.30)
    assert r["market_days_no_row"] == 1
    assert float(r["projected_no_row_usd"]) == pytest.approx(0.25)
    g = r["by_program_period"]["2026-11-18|P|live|s"]
    assert float(g["paid_usd"]) == pytest.approx(0.30)
    assert float(g["projected_usd"]) == pytest.approx(1.00)
    g2 = r["by_program_period"]["2026-11-19|P|live|s"]
    assert float(g2["paid_usd"]) == 0 and float(g2["pending_usd"]) == \
        pytest.approx(0.50)
    assert "THEORETICAL" in r["label"]


def test_ratio_is_zero_until_calibrated_and_never_above_one():
    store = {}
    RC.merge_rows(store, ROWS, "t1")
    cal = RC.ledger_reconcile(store, PROJ, min_rows=5)["calibration"]
    assert not cal["calibrated"] and cal["applied"] == 0.0
    assert cal["ratio_paid_over_projected"] == pytest.approx(0.30)
    rich = [dict(ROWS[0], reward=9.0), ROWS[1]]
    store = {}
    RC.merge_rows(store, rich, "t1")
    cal = RC.ledger_reconcile(store, PROJ, min_rows=1)["calibration"]
    assert cal["ratio_paid_over_projected"] > 1 and cal["applied"] == 1.0
    assert RC.ledger_reconcile({}, PROJ)["calibration"]["applied"] == 0.0


def test_recorded_venue_rows_reconcile_and_show_the_scope_is_unverified():
    """Our recovered rows (15-25 Nov): no programme id on any row; PAID is
    the only money; a reward date whose account total was under $1 has both
    PAID and SKIPPED rows, so neither aggregation reading is verified."""
    p = os.path.join(os.path.dirname(M.__file__), "..", "analysis", "l5",
                     "sports", "reward_rows_recovered_20261127.json")
    rows = json.load(open(p))
    store = {}
    RC.merge_rows(store, rows, "a")
    RC.merge_rows(store, rows, "b")
    assert len(store) == len(rows) == 64
    assert all(r["programId"] is None for r in store.values())
    r = RC.ledger_reconcile(store, {})
    assert D(r["paid_usd"]) == D("11.81") and \
        D(r["skipped_usd"]) == D("0.53")
    assert float(r["pending_usd"]) == pytest.approx(0.86) and \
        D(r["money_usd"]) == D("11.81")
    assert r["calibration"]["applied"] == 0.0     # nothing measured: zero
    day = [x for x in store.values() if x["day"] == "2026-11-17"]
    tot = sum(D(x["usd"]) for x in day)
    assert tot < 1 and {x["bucket"] for x in day} == {"paid", "skipped"}


# ----------------------------------------------- stage 2: ranking report
def _mk(slug, **kw):
    base = {"slug": slug, "day": "d", "fills_per_hour": 2.0,
            "fill_basis": "t", "admitted": True, "edge_gross_usd": 0.05,
            "cost_usd": 0.01, "capital_usd": 2.0, "worst_loss_usd": 2.0,
            "rewards": []}
    base.update(kw)
    return base


def _rw(pid, usd_h, proj):
    return {"programId": pid, "period": "live", "usd_per_hour": usd_h,
            "projected_usd": proj}


def test_rank_uses_trading_edge_and_only_payable_calibrated_reward():
    mk = [_mk("a", rewards=[_rw("P", 0.50, 1.50)]),
          _mk("b", edge_gross_usd=0.06, rewards=[_rw("Q", 0.50, 0.30)]),
          _mk("c", edge_gross_usd=0.0, cost_usd=0.01,
              rewards=[_rw("P", 5.0, 1.50)])]
    r = RA.rank_report(mk, "program_period_day", 1, 0.4)
    by = {x["slug"]: x for x in r["ranked"]}
    # a: 2 fills/h x 0.05 edge - 2 x 0.01 cost + 0.50 x 0.4 payable
    assert by["a"]["trading_edge_usd_h"] == pytest.approx(0.10)
    assert by["a"]["execution_cost_usd_h"] == pytest.approx(0.02)
    assert by["a"]["reward_payable_usd_h"] == pytest.approx(0.20)
    assert by["a"]["total_usd_h"] == pytest.approx(0.28)
    # b: its programme is below the minimum -> reward 0
    assert by["b"]["reward_payable_usd_h"] == 0.0
    assert by["b"]["reward_theoretical_usd_h"] == pytest.approx(0.50)
    assert by["b"]["below_minimum_groups"] == ["Q|live|d"]
    assert by["b"]["total_usd_h"] == pytest.approx(0.10)
    # c: negative trading edge after costs -> a reward never rescues it
    assert by["c"]["trading_net_usd_h"] < 0
    assert by["c"]["reward_payable_usd_h"] == 0.0
    assert [x["slug"] for x in r["ranked"]] == ["a", "b", "c"]
    assert all(x["rebates_usd_h"] == 0.0 for x in r["ranked"])
    assert r["wired_into_selection"] is False
    assert r["rebates"] == "0_none_credited"


def test_rank_reward_is_zero_until_calibrated():
    mk = [_mk("a", rewards=[_rw("P", 0.50, 1.50)])]
    r = RA.rank_report(mk, "program_period_day", 1, 0.0)
    assert r["ranked"][0]["reward_payable_usd_h"] == 0.0
    assert r["ranked"][0]["reward_theoretical_usd_h"] == pytest.approx(0.5)
    assert r["ranked"][0]["total_usd_h"] == pytest.approx(0.08)
    assert RA.rank_report(mk, "program_period_day", 1, None)[
        "calibration_applied"] == 0.0
    # not admitted by best_bid_admit: no trade, no reward counted
    r = RA.rank_report([_mk("a", admitted=False,
                            rewards=[_rw("P", 0.5, 1.5)])],
                       "program_period_day", 1, 1.0)
    assert r["ranked"][0]["total_usd_h"] == 0.0


# ------------------------------------------------------------ engine
PROG = {"programs": [{"marketSlug": SLUG, "instrumentState": "OPEN",
                      "timePeriods": [{
                          "programType": "liquidityProgram",
                          "programId": "LP1", "rewardPool": "40",
                          "period": "daily", "discountFactor": "0.5",
                          "targetSize": "100", "maxSpread": "0.03",
                          "status": "active",
                          "start": "2026-01-01T00:00:00Z"}]}]}


@pytest.fixture
def bb(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "BEST_BID_MODE", True)
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1, 2, 3))
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0.01"))
    monkeypatch.setattr(M, "BEST_BID_MIN_EDGE_USD", D("0.01"))
    monkeypatch.setattr(M, "REWARD_LEDGER_MIN_GAP_S", 0.0)
    monkeypatch.setattr(R, "QTY", D("2"))
    e.guard = None
    box = {"prob": dict(PROB), "gets": [], "fail": False}
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: box["prob"])

    def book():
        own = {}
        for o in v.orders.values():
            if o["open"] and o["side"] == "YES":
                own[str(o["px"])] = own.get(str(o["px"]), 0) + int(o["qty"])
        bids = [(D("0.48") - k * D("0.01"),
                 150 + own.get(str(D("0.48") - k * D("0.01")), 0))
                for k in range(4)]
        return _book(bids, [(0.50, 300), (0.51, 500)])

    def gget(path):
        box["gets"].append(path)
        if box["fail"]:
            raise ConnectionError("down")
        if path.startswith("/v1/incentives"):
            return PROG
        return {"marketData": book()}

    def feed():
        """What Venue.top_depth does on the depth gate's own book read."""
        v.__dict__.setdefault("_depth_md", {})[SLUG] = book()
    v.gget = gget
    box["feed"] = feed
    box["book"] = book
    # the engine's own programme cache (select() fills it in production)
    e._prog[SLUG] = (time.monotonic(), SR.build_program_map(
        {SLUG: PROG["programs"][0]})[SLUG])
    return e, v, box


def _join(e):
    w = e._rl["worker"]
    if w is not None:
        w.join(5)
        assert not w.is_alive()


def _lines(capsys, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in
            capsys.readouterr().out.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def test_flag_off_the_ledger_is_never_reached(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", False)

    def boom(*a, **k):
        raise AssertionError("ledger reached with the flag off")
    monkeypatch.setattr(e, "reward_ledger_note", boom)
    monkeypatch.setattr(e, "reward_ledger_rows", boom)
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert resting(v) and not box["gets"]
    assert "reward_ledger" not in e.b.d
    e.report()


def _run(e, v, steps=4):
    out = []
    for _ in range(steps):
        e.step_market(SLUG)
        out.append(resting(v))
    return out, sorted((o["side"], str(o["px"]), str(o["qty"]),
                        bool(o["open"])) for o in v.orders.values())


def test_ledger_on_places_and_cancels_exactly_what_ledger_off_does(
        bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    off = _run(e, v)
    box["prob"] = dict(PROB, lo=D("0.49"))          # admission now fails
    off_c = _run(e, v, 2)
    # the same engine state replayed with the ledger on
    for o in v.orders.values():
        o["open"] = False
    e.b.d["markets"].pop(SLUG, None)
    e.b.d["own_order_ids"] = []
    v.orders.clear()
    v.n = 0
    box["prob"] = dict(PROB)
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    on = _run(e, v)
    box["prob"] = dict(PROB, lo=D("0.49"))
    on_c = _run(e, v, 2)
    assert on == off and on_c == off_c
    assert off[0][0] and "reward_ledger" in e.b.d


def test_a_failing_ledger_never_reaches_the_order_path(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    want = _run(e, v, 2)[0]
    for o in v.orders.values():
        o["open"] = False
    e.b.d["markets"].pop(SLUG, None)
    v.orders.clear()
    v.n = 0
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(e, "_reward_ledger_note", lambda *a, **k: 1 / 0)
    assert _run(e, v, 2)[0] == want
    assert e._rl["stats"]["errors"] >= 2
    # venue unreachable: measured as unmeasured, orders unchanged
    monkeypatch.undo()


def test_measures_actual_resting_ladder_and_projects_below_minimum(
        bb, monkeypatch, capsys):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_LOG_S", 1e9)
    e.step_market(SLUG)                      # YES ladder 0.48..0.45 x 2
    assert resting(v) == [("YES", "0.45", "2"), ("YES", "0.46", "2"),
                          ("YES", "0.47", "2"), ("YES", "0.48", "2")]
    mk = e.b.m(SLUG)
    bbo = {"bid": D("0.48"), "ask": D("0.50")}
    t0 = time.time() + 30                    # orders are in the public book
    prog_before = e._prog[SLUG]
    box["feed"]()
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0)
    box["feed"]()
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + 60)
    capsys.readouterr()
    rep = e.reward_ledger_report(t0 + 60)
    (ln,) = rep["periods"]
    assert ln["programId"] == "LP1" and ln["period"] == "daily"
    assert ln["status"] == "THEORETICAL"
    # 8 contracts rest for 60 s; Target Size 100 is met at the touch (152),
    # so only the touch level (2 contracts) is inside the walk
    assert ln["resting_contract_s"] == pytest.approx(480)
    assert ln["qualifying_contract_s"] == pytest.approx(120)
    tk = ln["by_ticks_from_best_rest_qual_contract_s"]
    assert tk["0"] == [pytest.approx(120), pytest.approx(120)]
    assert tk["1"] == [pytest.approx(120), 0.0]
    assert tk["3"] == [pytest.approx(120), 0.0]
    # share: bid side 2 / 152, offer side nothing of ours; competitor
    # denominator excludes our own 2 contracts (150 + 300)
    assert ln["avg_pool_share"] == pytest.approx(0.5 * 2 / 152, rel=1e-4)
    assert ln["avg_competing_depth_ex_own_both_sides"] == pytest.approx(450)
    raw = 40.0 / 86400.0 * 0.5 * 2 / 152 * 60
    assert ln["accrued_theoretical_usd"] == pytest.approx(raw, abs=1e-6)
    assert ln["accrued_conservative_usd"] == pytest.approx(
        raw * M.REWARD_LEDGER_CONS, abs=1e-6)
    assert ln["unmeasured_s"] == 0.0 and ln["measured_s"] == 60.0
    assert ln["below_minimum"] is True
    assert float(ln["minimum_shortfall_usd"]) > 0.99
    led, = _lines(capsys, "REWARD_LEDGER")
    assert led["min_scope_assumed"] == "program_period_day"
    assert "minimum_aggregation_scope" in led["unverified"]
    assert set(led["minimum_by_scope"]) == set(RA.MIN_SCOPES)
    assert D(led["venue_rows"]["paid_usd"]) == 0
    assert led["calibration"]["applied"] == 0.0
    # every book and the programme came from what the engine had already
    # read: the ledger made NO request of its own, public or signed
    assert box["gets"] == []
    st = led["stats"]
    assert st["book_cache_hits"] == 2 and st["prog_cache_hits"] == 1
    assert st["book_fetches"] == 0 and st["prog_fetches"] == 0
    assert st["public_requests_by_ledger"] == 0
    assert st["signed_requests_by_ledger"] == 0
    assert st["note_ms_max"] < M.REWARD_LEDGER_BUDGET_MS
    # the engine's own programme cache was not written by the ledger
    assert e._prog[SLUG] is prog_before


def test_book_unavailable_is_unmeasured_never_qualifying(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_LOG_S", 1e9)
    e.step_market(SLUG)
    mk = e.b.m(SLUG)
    bbo = {"bid": D("0.48"), "ask": D("0.50")}
    t0 = time.time() + 30
    box["fail"] = True
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0)
    _join(e)
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + 100)
    _join(e)
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + 200)
    _join(e)
    assert e._rl["stats"]["fetch_errors"] == 3
    (ln,) = e.reward_ledger_report(t0 + 200)["periods"]
    assert ln["qualifying_contract_s"] == 0.0
    assert ln["unmeasured_s"] == pytest.approx(200)
    assert ln["resting_contract_s"] == pytest.approx(1600)
    assert ln["accrued_theoretical_usd"] == 0.0


def test_rank_report_line_and_reward_rows_through_the_engine(
        bb, monkeypatch, capsys):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_LOG_S", 1e9)
    e.step_market(SLUG)
    mk = e.b.m(SLUG)
    bbo = {"bid": D("0.48"), "ask": D("0.50")}
    join = {"YES": M.Engine.best_bid_admit(PROB, "YES", D("0.48")),
            "NO": M.Engine.best_bid_admit(PROB, "NO", D("0.50"))}
    t0 = time.time() + 30
    box["feed"]()
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0, join)
    box["feed"]()
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + 60, join)
    before = resting(v)
    day = e._rl_day(t0 + 60)[0]
    rows = [{"marketSlug": SLUG, "date": day, "status": "PENDING",
             "programType": "liquidityProgram", "reward": 0.02}]
    capsys.readouterr()
    e.reward_ledger_rows(rows, t0 + 60)
    e.reward_ledger_rows(rows, t0 + 61)              # read twice: once
    e.reward_ledger_rows([dict(rows[0], status="PAID")], t0 + 62)
    out = capsys.readouterr().out
    led = [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
           if '"kind":"REWARD_LEDGER"' in ln]
    assert [D(x["venue_rows"]["pending_usd"]) for x in led] == \
        [D("0.02"), D("0.02"), D(0)]
    assert [D(x["venue_rows"]["paid_usd"]) for x in led] == \
        [D(0), D(0), D("0.02")]
    assert led[-1]["venue_rows"]["rows"] == 1
    rk = [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
          if '"kind":"REWARD_LEDGER_RANK"' in ln][-1]
    assert rk["wired_into_selection"] is False
    assert rk["select_flag_reserved"] is False
    (row,) = rk["ranked"]
    assert row["slug"] == SLUG and row["admitted"] is True
    assert row["reward_payable_usd_h"] == 0.0        # below minimum
    assert row["reward_theoretical_usd_h"] > 0
    assert row["rebates_usd_h"] == 0.0
    assert row["fill_basis"] in ("no_observation",
                                 "own_fills_per_resting_contract_hour:"
                                 "all_markets")
    assert "THEORETICAL" in rk["label"]
    assert resting(v) == before                      # a report, no orders
    # heartbeat carries the brief only with the flag on
    e.report()
    hb = [json.loads(ln.split(" ", 1)[1]) for ln in
          capsys.readouterr().out.splitlines()
          if '"kind":"heartbeat"' in ln][-1]
    assert D(hb["reward_ledger"]["paid_usd"]) == D("0.02")
    assert hb["reward_ledger"]["min_scope_assumed"] == "program_period_day"


def _reset(e, v):
    for o in v.orders.values():
        o["open"] = False
    e.b.d["markets"].pop(SLUG, None)
    e.b.d.pop("reward_ledger", None)
    e.__dict__.pop("_rl", None)
    v.orders.clear()
    v.n = 0


def _scenario(e, v, box):
    """Open the ladder, keep it, then admission fails (cancels)."""
    box["prob"] = dict(PROB)
    a = _run(e, v, 3)
    box["prob"] = dict(PROB, lo=D("0.44"))
    b = _run(e, v, 2)
    assert a[0][0] and b[0][-1] == []
    return a, b


def test_select_flag_with_incomplete_calibration_changes_no_order(
        bb, monkeypatch):
    """Reward-based decisions stay disabled: the reserved flag set, venue
    rows present, calibration NOT complete -> exactly the orders and
    cancels of a run with the ledger off."""
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    off = _scenario(e, v, box)
    _reset(e, v)
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_SELECT", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_LOG_S", 0.0)
    day = e._rl_day(time.time())[0]
    e.reward_ledger_rows([{"marketSlug": SLUG, "date": day,
                           "status": "PAID", "reward": 5.0,
                           "programType": "liquidityProgram"}], time.time())
    box["feed"]()
    assert _scenario(e, v, box) == off
    snap = e.reward_ledger_snapshot()
    assert snap["calibration"]["calibrated"] is False
    assert snap["calibration"]["applied"] == 0.0
    assert all(p["payable_usd"] == 0.0 for mk in snap["markets"].values()
               for p in mk["periods"])
    # and with a (hypothetically) complete calibration: still no change
    _reset(e, v)
    monkeypatch.setattr(M, "REWARD_LEDGER_CAL_MIN_ROWS", 0)
    assert _scenario(e, v, box) == off


# ------------------------------------ requests, non-blocking, time budget
def _venue_stub(md, calls, exc=None):
    from types import SimpleNamespace as NS

    def http_get_json(path, timeout=10.0):
        calls.append((path, timeout))
        if exc is not None:
            raise exc
        return {"marketData": md}
    budget = NS(n429=0, npub=0, ip_rps=1.0)
    budget.note_429 = lambda: setattr(budget, "n429", budget.n429 + 1)
    budget.note_public = lambda: setattr(budget, "npub", budget.npub + 1)
    stub = NS(gw=NS(http_get_json=http_get_json), t=NS(budget=budget))
    stub._gw_note = lambda table, path: M.Venue._gw_note(stub, table, path)
    stub._rl_keep_book = lambda path, r: M.Venue._rl_keep_book(
        stub, path, r)
    stub.gget_quiet = lambda path, timeout: M.Venue.gget_quiet(
        stub, path, timeout)
    return stub


def test_every_book_read_by_the_engine_is_kept_whatever_min_touch_is(
        monkeypatch):
    """Production runs with min_touch_qty 0 (the depth gate never reads a
    book). The ledger therefore reuses ANY /book read made through
    Venue.gget (selection ranking, marginal-EV book, reward share ...)."""
    md = _book([(0.48, 20)], [(0.50, 30)])
    calls = []
    monkeypatch.setattr(M, "MIN_TOUCH_QTY", D("0"))
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    stub = _venue_stub(md, calls)
    assert M.Venue.gget(stub, "/v1/markets/s-1/book") == {"marketData": md}
    assert "_depth_md" not in stub.__dict__          # flag off: nothing
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    stub = _venue_stub(md, calls)
    assert M.Venue.gget(stub, "/v1/markets/s-1/book") == {"marketData": md}
    assert M.Venue.gget(stub, "/v1/markets/s-1/bbo") == {"marketData": md}
    assert list(stub._depth_md) == ["s-1"] and stub._depth_md["s-1"] is md
    assert len(calls) == 3                           # no request added


def test_without_a_cached_book_one_background_read_fills_it(
        bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_LOG_S", 1e9)
    e.step_market(SLUG)
    _join(e)
    box["gets"].clear()
    e.__dict__.pop("_rl", None)
    mk = e.b.m(SLUG)
    bbo = {"bid": D("0.48"), "ask": D("0.50")}
    t0 = time.time() + 30
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0)     # asks, no wait
    _join(e)
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + 1)  # picks it up
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + 21)
    _join(e)
    assert box["gets"] == ["/v1/markets/%s/book" % SLUG]
    st = e._rl["stats"]
    assert st["book_fetches"] == 1 and st["book_cache_hits"] == 0
    (ln,) = e.reward_ledger_report(t0 + 21)["periods"]
    assert ln["measured_s"] == pytest.approx(20)
    assert ln["qualifying_contract_s"] == pytest.approx(40)
    # cache only (PMUS_REWARD_LEDGER_FETCH=0): never a request
    monkeypatch.setattr(M, "REWARD_LEDGER_FETCH", False)
    box["gets"].clear()
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + 500)
    assert box["gets"] == [] and e._rl["worker"] is not None
    assert not e._rl["worker"].is_alive()


def test_hanging_book_read_never_delays_orders_or_cancels(bb, monkeypatch):
    import threading
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    gate, started = threading.Event(), threading.Event()

    def hang(path):
        box["gets"].append(path)
        started.set()
        gate.wait(30)
        raise TimeoutError("venue never answered")
    v.gget = hang
    try:
        t = time.perf_counter()
        e.step_market(SLUG)                        # places the ladder
        assert len(resting(v)) == 4
        e.step_market(SLUG)                        # asks for a book: hangs
        e.step_market(SLUG)
        assert started.wait(5) and e._rl["worker"].is_alive()
        box["prob"] = dict(PROB, lo=D("0.44"))     # admission fails
        e.step_market(SLUG)                        # cancels go out
        took = time.perf_counter() - t
        assert resting(v) == []
        assert took < 1.0
        st = e._rl["stats"]
        assert st["note_ms_max"] < M.REWARD_LEDGER_BUDGET_MS
        # one read in flight at most; the others were skipped, not queued
        assert len(box["gets"]) == 1 and st["fetch_skipped"] >= 1
        import threading as th
        assert sum(1 for x in th.enumerate()
                   if x.name == "reward-ledger-read") == 1
    finally:
        gate.set()
    _join(e)
    assert e._rl["stats"]["fetch_errors"] == 1


def test_a_slow_ledger_pass_switches_itself_off(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    off = _scenario(e, v, box)
    _reset(e, v)
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_BUDGET_MS", 5.0)
    monkeypatch.setattr(M, "REWARD_LEDGER_BACKOFF_S", 3600.0)
    calls = []

    def slow(*a, **k):
        calls.append(1)
        time.sleep(0.03)
    monkeypatch.setattr(e, "_reward_ledger_note", slow)
    t = time.perf_counter()
    assert _scenario(e, v, box) == off
    took = time.perf_counter() - t
    st = e._rl["stats"]
    assert len(calls) == 1 and st["budget_overruns"] == 1
    assert st["budget_skips"] == 4 and took < 1.0


# ------------------------------------------------- the read-only accessor
def test_snapshot_is_read_only_and_empty_with_the_flag_off(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", False)
    e.step_market(SLUG)
    snap = e.reward_ledger_snapshot()
    assert snap["on"] is False and snap["markets"] == {} and snap["v"] == 1
    assert snap["calibration"]["applied"] == 0.0
    assert "reward_ledger" not in e.b.d and "_rl" not in e.__dict__


def test_snapshot_gives_the_brain_its_reward_input(bb, monkeypatch, capsys):
    import copy
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_LOG_S", 1e9)
    e.step_market(SLUG)
    mk = e.b.m(SLUG)
    bbo = {"bid": D("0.48"), "ask": D("0.50")}
    t0 = time.time() + 30
    for dt in (0, 60):
        box["feed"]()
        e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + dt)
    day = e._rl_day(t0)[0]
    e.reward_ledger_rows([{"marketSlug": SLUG, "date": day,
                           "status": "PENDING", "reward": 0.02,
                           "programType": "liquidityProgram"}], t0 + 60)
    capsys.readouterr()
    before = copy.deepcopy(e.b.d)
    gets = list(box["gets"])
    snap = e.reward_ledger_snapshot(t0 + 60)
    assert e.b.d == before and box["gets"] == gets
    assert "REWARD_LEDGER" not in capsys.readouterr().out
    assert snap["on"] and snap["v"] == 1 and snap["reward_day"] == day
    assert snap["min_scope_assumed"] == "program_period_day"
    m_ = snap["markets"][SLUG]
    assert D(m_["pending_usd"]) == D("0.02") and D(m_["paid_usd"]) == 0
    assert m_["payable_usd_per_hour"] == 0.0
    assert m_["theoretical_usd_per_hour"] > 0
    (p,) = m_["periods"]
    assert p["programId"] == "LP1" and p["period"] == "daily"
    assert p["qualifying_contract_s"] == pytest.approx(120)
    assert p["avg_pool_share"] == pytest.approx(0.5 * 2 / 152, rel=1e-4)
    assert p["projected_usd"] > 0 and p["below_minimum"] is True
    assert p["payable_usd"] == 0.0 and p["label"] == "THEORETICAL"
    assert "paid_usd" in snap["label"]


def test_reserved_select_flag_changes_no_order(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    a = _run(e, v, 3)
    for o in v.orders.values():
        o["open"] = False
    e.b.d["markets"].pop(SLUG, None)
    v.orders.clear()
    v.n = 0
    monkeypatch.setattr(M, "REWARD_LEDGER_SELECT", True)
    assert _run(e, v, 3) == a


# --------------------------- background reads: single flight, decoupled
def test_ledger_read_never_touches_the_signed_budget_even_on_429(
        bb, monkeypatch):
    """Venue.gget passes a public 429 to the signed budget (note_429) and
    draws the source-IP bucket (note_public). The ledger's own read does
    neither: a 429 only stops LEDGER reads."""
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)

    class E429(Exception):
        code = 429
    calls = []
    stub = _venue_stub({}, calls, exc=E429("too many"))
    e2v = e.v
    try:
        e.v = stub
        with pytest.raises(E429):
            e._rl_public_get("/v1/markets/x/book")
        assert stub.t.budget.n429 == 0 and stub.t.budget.npub == 0
        assert calls == [("/v1/markets/x/book",
                          M.REWARD_LEDGER_FETCH_TIMEOUT_S)]
        # the engine's own gget DOES couple them (unchanged behaviour)
        with pytest.raises(E429):
            M.Venue.gget(stub, "/v1/markets/x/book")
        assert stub.t.budget.n429 == 1 and stub.t.budget.npub == 1
        # through the ledger: counted, backs the LEDGER off, budget intact
        t0 = 1_000_000.0
        e._rl_fetch("book", "x", t0)
        _join(e)
        st = e._rl["stats"]
        assert st["fetch_429"] == 1 and stub.t.budget.n429 == 1
        e._rl_fetch("book", "x", t0 + 100)
        e._rl_fetch("book", "x", t0 + M.REWARD_LEDGER_429_BACKOFF_S - 1)
        assert st["book_fetches"] == 1 and st["fetch_skipped"] == 2
        assert len(calls) == 3
    finally:
        e.v = e2v


def test_no_ledger_read_while_the_signed_budget_is_cooling(bb, monkeypatch):
    from types import SimpleNamespace as NS
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    v.t = NS(budget=NS(cooling=lambda: True))
    e._rl_fetch("book", SLUG, 1_000_000.0)
    assert e._rl["worker"] is None and box["gets"] == []
    assert e._rl["stats"]["fetch_held_signed_pressure"] == 1
    v.t.budget.cooling = lambda: False
    e._rl_fetch("book", SLUG, 1_000_001.0)
    _join(e)
    assert len(box["gets"]) == 1


def test_hanging_reads_never_accumulate_threads_and_are_capped(
        bb, monkeypatch):
    import threading
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    gate = threading.Event()
    before = threading.active_count()

    def hang(path):
        box["gets"].append(path)
        gate.wait(30)
        return {}
    v.gget = hang
    t0 = 1_000_000.0
    try:
        for i in range(200):                 # 200 asks over 2000 s
            e._rl_fetch("book", SLUG, t0 + 10 * i)
            assert threading.active_count() <= before + 1
        st = e._rl["stats"]
        assert len(box["gets"]) == 1 and st["book_fetches"] == 1
        assert st["fetch_timeouts"] == 1 and st["fetch_skipped"] == 199
        assert sum(1 for x in threading.enumerate()
                   if x.name == "reward-ledger-read") == 1
    finally:
        gate.set()
    _join(e)
    assert ("book", SLUG) not in e._rl["inbox"]      # a late answer: dropped
    # answering venue: never more than 6 a minute, whatever MIN_GAP_S is
    v.gget = lambda path: box["gets"].append(path) or {}
    box["gets"].clear()
    t1 = t0 + 10_000
    for i in range(600):                     # an ask every 0.1 s for 60 s
        e._rl_fetch("book", SLUG, t1 + 0.1 * i)
        _join(e)
    assert len(box["gets"]) == M.REWARD_LEDGER_MAX_PER_MIN == 6
    assert e._rl["stats"]["fetch_capped"] > 0


def test_the_ledger_makes_no_signed_request_at_all(bb, monkeypatch):
    """Counted on the signed transport itself: measuring, a background
    read, the report, the snapshot and storing venue rows send nothing
    signed (the rows are handed over by the existing reward_check)."""
    from types import SimpleNamespace as NS
    e, v, box = bb
    monkeypatch.setattr(M, "REWARD_LEDGER", True)
    monkeypatch.setattr(M, "REWARD_LEDGER_LOG_S", 0.0)
    e.step_market(SLUG)
    signed = []
    v.t = NS(request=lambda *a, **k: signed.append(a) or {},
             budget=NS(cooling=lambda: False))
    mk = e.b.m(SLUG)
    bbo = {"bid": D("0.48"), "ask": D("0.50")}
    t0 = time.time() + 30
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0)       # asks a book
    _join(e)
    box["feed"]()
    e.reward_ledger_note(SLUG, mk, bbo, D("0.01"), t0 + 40)
    _join(e)
    e.reward_ledger_rows([{"marketSlug": SLUG, "date": e._rl_day(t0)[0],
                           "status": "PENDING", "reward": 0.01,
                           "programType": "liquidityProgram"}], t0 + 41)
    e.reward_ledger_snapshot(t0 + 42)
    assert signed == []
    assert e._rl["stats"]["book_fetches"] >= 1               # public only
