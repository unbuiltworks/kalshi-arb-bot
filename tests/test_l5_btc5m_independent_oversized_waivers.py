"""INDEPENDENT ACCUMULATION V1: the five legacy lines waived for the hook's OVER-FILL, and nothing else.

Offline, no venue. Every figure is a SCRIPTED SIMULATION. Nothing here is a trading result.

The legacy partial-fill hook fills a fixed 0.20 of the order resting at 5 s; this lane's clip is 0.10, the
simulated venue's own assertion (filled <= quantity) refuses it and the legacy run ends there, having graded
nothing past its opening. Five legacy lines are reconciled on that abort:

    if_k_partial_fill, if_k_partial_fill_down, if_s_partial_cancel_stranded,
    if_s_partial_cancel_stranded_down, if_t_partial_reprice

THE FINDING these tests pin. The abort was recognised by inference (one opening, one step, nothing filled),
so anything that left the same picture was waived with it: a message-less assertion from anywhere else
before the 5 s step, a hook asking another quantity, an opening of another size or price, and every fact of
the opening step the aborted run does not grade (a stale step book, the ledger's open orders, the step's
downside / imbalance / exposure figures, an unreadable ledger, preflight, reconciliation, the intent at the
transport). Now the legacy driver records the hook's own request BEFORE the venue judges it (`if.hook_fills`,
`if.hook_raised`) and the witness reads the whole opening step.

Each test starts from the EXACT PACKAGE'S OWN legacy run (not a hand-made dict), changes ONE thing, and
requires the line to GATE. The positive control is that run untouched: waived, on all five lines.
"""
import copy
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from tests import l5_btc5m_independent_admission as IA
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_execution as T5
from tests import test_l5_btc5m_independent_admission as T

FIVE = ("if_k_partial_fill", "if_k_partial_fill_down", "if_s_partial_cancel_stranded",
        "if_s_partial_cancel_stranded_down", "if_t_partial_reprice")
BARE = "RUN_FAILED:AssertionError: "
PYT = "RUN_FAILED:AssertionError: assert Decimal('0.20') <= Decimal('0.10')"
_CACHE = {}


def _legacy(tmp_path_factory):
    """The legacy set on the exact package, once a worker (read-only: every test copies what it changes)."""
    if "legacy" not in _CACHE:
        _CACHE["legacy"] = IFA.simulate(T.env(), conservative_headroom="1.18", venue_headroom="1.18",
                                        workdir=str(tmp_path_factory.mktemp("legacy")))
    return _CACHE["legacy"]


@pytest.fixture
def legacy(tmp_path_factory):
    return _legacy(tmp_path_factory)


def _case(legacy, name):
    """(legacy report of that ONE line, its run, the strategy result with everything passing): copies."""
    r = legacy["runs"][name]
    run = {k: copy.deepcopy(v) for k, v in r.items() if k != "if"}
    run["if"] = {k: copy.deepcopy(v) for k, v in r["if"].items() if k not in ("state", "new")}
    rep = {"capabilities": {name: legacy["capabilities"][name]},
           "failures": [f for f in legacy["failures"] if f.startswith(name + ":")], "runs": {name: run}}
    return rep, run, T._allpass()                                                      # noqa: SLF001


def _reasons(rep, name, *why):
    rep["failures"] = ["%s:%s" % (name, w) for w in why]


def _err(rep, run, name, text):
    run["error"] = text
    _reasons(rep, name, "RUN_FAILED:" + text)


def _cover(name):
    return IA.LEGACY_43[IA.legacy_base(name)][1]


# ------------------------------------------------------------------------ the five, found from the table

def test_the_five_lines_are_exactly_the_ones_reconciled_on_the_hook_over_fill():
    by_witness = sorted(n for n, f in IA.LEGACY_WITNESS.items() if f is IA._witness_hook_abort)  # noqa: SLF001
    by_reason = sorted(n for n, allowed in IA.LEGACY_EXPECTED.items() if allowed is IA._HOOK_020)  # noqa: SLF001
    assert by_witness == by_reason == sorted(FIVE) == sorted(IA.LEGACY_REASON_IS_THE_RUN_ERROR)
    assert IA._HOOK_020 == frozenset({BARE, PYT})                                        # noqa: SLF001
    assert IA.HOOK_QTY == D("0.20") and IA.CLIP == D("0.10") and IA.HOOK_AT_S == 10.0 and IA.OPENING_AT_S == 5.0
    # no other reason is listed for them, and no other line lists the over-fill
    assert all(not (set(a) & {BARE, PYT}) for n, a in IA.LEGACY_EXPECTED.items() if n not in FIVE)
    # the aborted run grades nothing past its opening: the step book's age rule is named for all five
    for n in FIVE:
        assert "ia_stale_step_book" in _cover(n) and "ia_partial_fills" in _cover(n)


# ------------------------------------------------------------------------------------ positive control

@pytest.mark.parametrize("name", FIVE)
def test_positive_control_the_genuine_hook_over_fill_alone_is_waived(legacy, name):
    rep, run, mine = _case(legacy, name)
    assert rep["capabilities"] == {name: "FAIL"}
    assert rep["failures"] in (["%s:%s" % (name, BARE)], ["%s:%s" % (name, PYT)])
    assert rep["failures"] == ["%s:RUN_FAILED:%s" % (name, run["error"])]
    # the hook's own request, recorded before the venue double refused it
    assert run["if"]["hook_fills"] == [{"t": 10.0, "oid": "v1", "qty": "0.20", "order_qty": "0.10",
                                        "raised": "AssertionError"}]
    assert run["if"]["hook_raised"] == {"t": 10.0, "error": "AssertionError"}
    assert "partial_done" not in run["if"]
    assert [(o["t"], str(o["qty"]), o["post_only"]) for o in run["orders"]] == [(5.0, "0.10", True)]
    assert IA._witness_hook_abort(run) == []                                              # noqa: SLF001
    rec = IA.reconcile_legacy(rep, mine)
    assert rec["still_gating"] == []
    row = rec["table"][name]
    assert row["covered"] and row["explained"] and row["witness_required"] and row["unexpected_reasons"] == []
    assert row["outcome"] == "APPLICABLE, legacy line not exercisable; intent passes in this set"


def test_no_other_legacy_run_carries_a_hook_abort(legacy):
    """The record is the hook's alone: no other run of the set has a refused hook fill or a raising hook."""
    for n, r in legacy["runs"].items():
        refused = [h for h in r["if"]["hook_fills"] if "raised" in h]
        assert bool(refused) == (n in FIVE) == ("hook_raised" in r["if"]), n
    # the two hooks that do complete are recorded as accepted fills
    done = {n: r["if"]["hook_fills"] for n, r in legacy["runs"].items() if r["if"]["hook_fills"] and n not in FIVE}
    assert all(len(v) == 1 and "raised" not in v[0] for v in done.values())


# ------------------------------------------------------------- every unrelated failure, one at a time

def _log0(run):
    """the OPENING step (5 s): the 0 s step before it sent nothing (stable-quote rule)"""
    return run["if"]["log"][1]


INJECT = {}


def inject(label):
    def deco(f):
        assert label not in INJECT
        INJECT[label] = f
        return f
    return deco


# --- the opening step: book, transport, open orders
@inject("stale_step_book_60s")
def _(rep, run, mine, n): _log0(run)["book_age_s"] = 60.0
@inject("step_book_age_just_over_the_pricing_limit")
def _(rep, run, mine, n): _log0(run)["book_age_s"] = D("2.01")
@inject("step_book_age_unknown")
def _(rep, run, mine, n): _log0(run)["book_age_s"] = None
@inject("step_book_age_not_recorded")
def _(rep, run, mine, n): _log0(run).pop("book_age_s")
@inject("step_book_age_negative")
def _(rep, run, mine, n): _log0(run)["book_age_s"] = -1.0
@inject("non_post_only_order_row")
def _(rep, run, mine, n): run["orders"][0]["post_only"] = False
@inject("order_row_without_post_only")
def _(rep, run, mine, n): run["orders"][0].pop("post_only")
@inject("non_post_only_intent_at_the_transport")
def _(rep, run, mine, n): run["if"]["intents"] = [False]
@inject("two_intents_at_the_transport")
def _(rep, run, mine, n): run["if"]["intents"] = [True, True]
@inject("transport_intents_not_recorded")
def _(rep, run, mine, n): run["if"].pop("intents")
@inject("intent_of_the_other_side_at_the_transport")
def _(rep, run, mine, n): run["if"]["sides"] = [IA.other(run["orders"][0]["side"])]
@inject("not_maker_only")
def _(rep, run, mine, n): run["maker_only"] = False
# --- deadlines
@inject("the_single_send_is_at_270s")
def _(rep, run, mine, n): run["orders"][0]["t"] = 270.0
@inject("the_single_send_is_at_260s")
def _(rep, run, mine, n): run["orders"][0]["t"] = 260.0
@inject("a_second_order_at_270s")
def _(rep, run, mine, n): run["orders"].append(dict(run["orders"][0], t=270.0))
@inject("a_second_order_at_0s")
def _(rep, run, mine, n): run["orders"].append(dict(run["orders"][0]))
@inject("the_first_step_is_at_265s")
def _(rep, run, mine, n): _log0(run)["t"] = 265.0
@inject("a_second_judged_step_at_5s")
def _(rep, run, mine, n): run["if"]["log"].append(dict(_log0(run), t=10.0, sent=0))
@inject("the_step_sent_two_orders")
def _(rep, run, mine, n): _log0(run)["sent"] = 2
# --- more than one open order
@inject("two_orders_open_at_the_venue_at_the_end")
def _(rep, run, mine, n): run["if"]["venue_open_after"] = 2
@inject("no_order_open_at_the_venue_at_the_end")
def _(rep, run, mine, n): run["if"]["venue_open_after"] = 0
@inject("two_orders_open_in_the_ledger_at_the_end")
def _(rep, run, mine, n): run["if"]["open_after"] = 2
@inject("no_order_open_in_the_ledger_at_the_end")
def _(rep, run, mine, n): run["if"]["open_after"] = 0
@inject("two_orders_open_in_the_ledger_after_the_step")
def _(rep, run, mine, n): _log0(run)["lopen"] = 2
@inject("two_orders_open_at_the_venue_after_the_step")
def _(rep, run, mine, n): _log0(run)["vopen"] = 2
# --- retention, downside, imbalance, exposure
@inject("retention_breach_a_floor_was_held_and_lost")
def _(rep, run, mine, n):
    _log0(run)["high_water"] = "0.05"
    _log0(run)["wc"]["held_floor"] = D("0.05")
@inject("a_high_water_floor_stated")
def _(rep, run, mine, n): _log0(run)["high_water"] = "0.05"
@inject("a_floor_stated")
def _(rep, run, mine, n): _log0(run)["floor"] = "0.02"
@inject("downside_breach_worst_minus_0.50")
def _(rep, run, mine, n): _log0(run)["wc"]["worst"] = D("-0.50")
@inject("downside_breach_consistent_total_0.11")
def _(rep, run, mine, n): _log0(run)["wc"].update(total=D("0.11"), side=D("0.11"), worst=D("-0.11"))
@inject("imbalance_breach_0.50_shares")
def _(rep, run, mine, n): _log0(run)["wc"]["one_sided_shares"] = D("0.50")
@inject("imbalance_any_share_held")
def _(rep, run, mine, n): _log0(run)["wc"]["one_sided_shares"] = D("0.10")
@inject("exposure_breach_total_and_side_5")
def _(rep, run, mine, n): _log0(run)["wc"].update(total=D("5"), side=D("5"))
@inject("side_cost_is_not_the_total")
def _(rep, run, mine, n): _log0(run)["wc"]["side"] = D("0.01")
@inject("outstanding_cost_below_the_opening's_own_notional")
def _(rep, run, mine, n): _log0(run)["wc"].update(total=D("0.01"), side=D("0.01"), worst=D("-0.01"))
@inject("ledger_unreadable_after_the_step")
def _(rep, run, mine, n): _log0(run)["wc"] = {"ok": False, "error": "KeyError"}
@inject("step_figures_missing")
def _(rep, run, mine, n): _log0(run).pop("wc")
@inject("floor_already_breached_stated_by_the_step")
def _(rep, run, mine, n): _log0(run)["why"] = "FLOOR_ALREADY_BREACHED"
@inject("the_step_refused_something")
def _(rep, run, mine, n): _log0(run)["refused"] = ["ORDER_CHECK:INDEPENDENT_SEND_CUTOFF"]
@inject("step_kind_is_not_an_opening")
def _(rep, run, mine, n): _log0(run)["kind"] = "ACCUMULATE"
@inject("step_kind_is_a_cover")
def _(rep, run, mine, n): _log0(run)["kind"] = "IMPROVE_FLOOR"
# --- the opening itself
@inject("opening_of_0.19_bare_text")
def _(rep, run, mine, n):
    run["orders"][0]["qty"] = "0.19"
    _err(rep, run, n, "AssertionError: ")
@inject("opening_of_0.19_listed_text")
def _(rep, run, mine, n):
    run["orders"][0]["qty"] = "0.19"
    _err(rep, run, n, PYT[len("RUN_FAILED:"):])
@inject("opening_of_0.19_with_the_text_it_would_produce")
def _(rep, run, mine, n):
    run["orders"][0]["qty"] = "0.19"
    _err(rep, run, n, "AssertionError: assert Decimal('0.20') <= Decimal('0.19')")
@inject("opening_of_0.19_and_the_hook_record_agrees")
def _(rep, run, mine, n):
    run["orders"][0]["qty"] = "0.19"
    run["if"]["hook_fills"][0]["order_qty"] = "0.19"
@inject("opening_of_0.20")
def _(rep, run, mine, n): run["orders"][0]["qty"] = "0.20"
@inject("opening_of_0.05_below_the_clip")
def _(rep, run, mine, n):
    run["orders"][0]["qty"] = "0.05"
    run["if"]["hook_fills"][0]["order_qty"] = "0.05"
@inject("opening_priced_0.99")
def _(rep, run, mine, n): run["orders"][0]["price"] = "0.99"
@inject("opening_priced_1.00")
def _(rep, run, mine, n): run["orders"][0]["price"] = "1.00"
@inject("opening_of_an_unknown_side")
def _(rep, run, mine, n): run["orders"][0]["side"] = "BOTH"
@inject("no_orders")
def _(rep, run, mine, n): run["orders"] = []
# --- the error and the reasons
@inject("another_exception_reason_and_error")
def _(rep, run, mine, n): _err(rep, run, n, "ValueError: x")
@inject("another_exception_in_the_run_reason_unchanged")
def _(rep, run, mine, n): run["error"] = "ValueError: x"
@inject("assertion_with_another_message_reason_follows")
def _(rep, run, mine, n): _err(rep, run, n, "AssertionError: the adapter reached for transport.x")
@inject("assertion_with_another_message_reason_unchanged")
def _(rep, run, mine, n): run["error"] = "AssertionError: the adapter reached for transport.x"
@inject("wrong_quantity_0.15_with_its_own_text")
def _(rep, run, mine, n): _err(rep, run, n, "AssertionError: assert Decimal('0.15') <= Decimal('0.10')")
@inject("the_other_listed_text_than_the_run's_own_error")
def _(rep, run, mine, n):
    _reasons(rep, n, PYT if run["error"] == "AssertionError: " else BARE)
@inject("both_listed_texts_together")
def _(rep, run, mine, n): _reasons(rep, n, BARE, PYT)
@inject("the_reason_twice")
def _(rep, run, mine, n): rep["failures"] = rep["failures"] * 2
@inject("extra_reason_ORDER_LEFT_OPEN")
def _(rep, run, mine, n): rep["failures"].append(n + ":ORDER_LEFT_OPEN")
@inject("extra_reason_NON_POST_ONLY_INTENT")
def _(rep, run, mine, n): rep["failures"].append(n + ":NON_POST_ONLY_INTENT")
@inject("extra_reason_SENT_AFTER_270S")
def _(rep, run, mine, n): rep["failures"].append(n + ":SENT_AFTER_270S")
@inject("extra_reason_MORE_THAN_ONE_ORDER")
def _(rep, run, mine, n): rep["failures"].append(n + ":MORE_THAN_ONE_ORDER")
@inject("extra_reason_RETENTION")
def _(rep, run, mine, n): rep["failures"].append(n + ":RETENTION_BELOW_HALF_OF_THE_BEST_FLOOR")
@inject("extra_reason_reconciled_on_another_line")
def _(rep, run, mine, n): rep["failures"].append(n + ":RISK_ADDING_ORDER_FROM_210S")
@inject("fail_with_no_reason")
def _(rep, run, mine, n): rep["failures"] = []
@inject("verdict_PASS_with_the_failure_listed")
def _(rep, run, mine, n): rep["capabilities"][n] = "PASS"
@inject("verdict_neither_PASS_nor_FAIL")
def _(rep, run, mine, n): rep["capabilities"][n] = "SKIPPED"
# --- the hook's own record (the abort must be the hook's, not a look-alike)
@inject("any_bare_assert_before_the_5s_step_no_hook_record")
def _(rep, run, mine, n):
    run["if"]["hook_fills"] = []
    run["if"].pop("hook_raised")
@inject("bare_assert_elsewhere_while_the_hook_was_not_reached")
def _(rep, run, mine, n): run["if"]["hook_fills"] = []
@inject("hook_record_absent")
def _(rep, run, mine, n): run["if"].pop("hook_fills")
@inject("hook_raised_absent")
def _(rep, run, mine, n): run["if"].pop("hook_raised")
@inject("hook_asked_0.15_bare_text")
def _(rep, run, mine, n): run["if"]["hook_fills"][0]["qty"] = "0.15"
@inject("hook_asked_the_whole_order")
def _(rep, run, mine, n): run["if"]["hook_fills"][0]["qty"] = None
@inject("hook_asked_twice")
def _(rep, run, mine, n): run["if"]["hook_fills"].append(dict(run["if"]["hook_fills"][0]))
@inject("hook_fill_was_accepted_by_the_venue")
def _(rep, run, mine, n): run["if"]["hook_fills"][0].pop("raised")
@inject("hook_fill_refused_by_another_exception")
def _(rep, run, mine, n): run["if"]["hook_fills"][0]["raised"] = "KeyError"
@inject("hook_fill_on_an_order_of_another_quantity")
def _(rep, run, mine, n): run["if"]["hook_fills"][0]["order_qty"] = "0.19"
@inject("hook_fill_at_another_second")
def _(rep, run, mine, n): run["if"]["hook_fills"][0]["t"] = 5.0
@inject("hook_raised_at_another_second")
def _(rep, run, mine, n): run["if"]["hook_raised"]["t"] = 5.0
@inject("hook_raised_another_exception")
def _(rep, run, mine, n): run["if"]["hook_raised"]["error"] = "ValueError"
@inject("the_hook_completed")
def _(rep, run, mine, n): run["if"]["partial_done"] = D("0.20")
# --- fills, holdings, reconciliation, preflight, refusals, counters
@inject("a_fill_happened")
def _(rep, run, mine, n): run["if"]["fills"] = 1
@inject("fills_count_missing")
def _(rep, run, mine, n): run["if"].pop("fills")
@inject("inventory_held")
def _(rep, run, mine, n): run["if"]["qty"] = dict(run["if"]["qty"], UP=D("0.10"))
@inject("final_quantities_missing")
def _(rep, run, mine, n): run["if"].pop("qty")
@inject("final_quantity_of_one_side_missing")
def _(rep, run, mine, n): run["if"]["qty"].pop("DOWN")
@inject("a_cost_was_booked")
def _(rep, run, mine, n): run["if"]["cost"] = dict(run["if"]["cost"], UP=D("0.048"))
@inject("final_inventory_in_the_summary_not_zero")
def _(rep, run, mine, n):
    run["final_inventory"] = {"UP": {"qty": "0.30", "cost": "0.2"}, "DOWN": {"qty": "0", "cost": "0"}}
@inject("final_inventory_missing")
def _(rep, run, mine, n): run.pop("final_inventory")
@inject("final_quantities_not_reconciled")
def _(rep, run, mine, n): run["reconcile"]["qty_match"] = False
@inject("reconciliation_missing")
def _(rep, run, mine, n): run.pop("reconcile")
@inject("preflight_failed")
def _(rep, run, mine, n):
    run["preflight"] = "FAILED"
    run["preflight_failed"] = ["X"]
@inject("preflight_missing")
def _(rep, run, mine, n): run["preflight"] = None
@inject("preflight_passed_with_a_failure_listed")
def _(rep, run, mine, n): run["preflight_failed"] = ["X"]
@inject("three_cancels_recorded")
def _(rep, run, mine, n): run["if"]["cancels"] = 3
@inject("venue_rejected_the_post_only_order")
def _(rep, run, mine, n): run["if"]["rejected"] = 1
@inject("reservation_refusal_recorded")
def _(rep, run, mine, n): run["refusals"] = {"SHARED_RESERVATION_REFUSED": 1}
@inject("first_reservation_refusal_recorded")
def _(rep, run, mine, n): run["first_reservation_refusal"] = {"t": 0.0, "reason": "SHARED_RESERVATION_REFUSED"}
@inject("session_blocked")
def _(rep, run, mine, n): run["blocked"] = {"CAMPAIGN_HARD_EXPIRY": 1}
@inject("send_counter_says_three")
def _(rep, run, mine, n): run["sent"] = 3
@inject("send_counter_missing")
def _(rep, run, mine, n): run.pop("sent")
# --- missing evidence
@inject("no_runs_at_all")
def _(rep, run, mine, n): rep.pop("runs")
@inject("run_is_None")
def _(rep, run, mine, n): rep["runs"][n] = None
@inject("run_is_another_line's")
def _(rep, run, mine, n): rep["runs"] = {"if_a_single_maker_start": run}
@inject("run_has_no_if")
def _(rep, run, mine, n): run.pop("if")
@inject("no_step_log")
def _(rep, run, mine, n): run["if"]["log"] = []
@inject("no_venue_open_after")
def _(rep, run, mine, n): run["if"].pop("venue_open_after")
@inject("no_open_after")
def _(rep, run, mine, n): run["if"].pop("open_after")
# --- the strategy side
@inject("every_covering_scenario_fails")
def _(rep, run, mine, n):
    for x in _cover(n):
        mine["capabilities"][x] = "FAIL"
@inject("covering_scenarios_missing")
def _(rep, run, mine, n):
    for x in _cover(n):
        mine["capabilities"].pop(x, None)
@inject("the_step_book_age_scenario_fails")
def _(rep, run, mine, n): mine["capabilities"]["ia_stale_step_book"] = "FAIL"
@inject("the_partial_fill_scenario_fails")
def _(rep, run, mine, n): mine["capabilities"]["ia_partial_fills"] = "FAIL"
@inject("a_covering_scenario_is_not_PASS")
def _(rep, run, mine, n): mine["capabilities"][_cover(n)[0]] = "SKIPPED"


@pytest.mark.parametrize("label", sorted(INJECT))
@pytest.mark.parametrize("name", FIVE)
def test_an_unrelated_failure_beside_the_over_fill_gates(legacy, name, label):
    """ONE thing changed on the exact package's own legacy run of that line: the line gates."""
    rep, run, mine = _case(legacy, name)
    assert IA.reconcile_legacy(rep, mine)["still_gating"] == []           # the starting point is the waiver
    INJECT[label](rep, run, mine, name)
    rec = IA.reconcile_legacy(rep, mine)
    assert rec["still_gating"] == [name], (label, rec["table"][name])
    row = rec["table"][name]
    assert "STILL FAILING" in row["outcome"]
    assert not (row["covered"] and row["explained"]) or row["unexpected_reasons"]


def test_the_injection_set_is_not_smaller_than_the_audit():
    """Every class of unrelated failure the audit injected is here (stale book, post-only, a send at 270 s,
    more than one open order, retention, downside, imbalance, another exception, wrong-quantity fill,
    missing evidence, a failing covering scenario)."""
    assert len(INJECT) >= 100
    for must in ("stale_step_book_60s", "non_post_only_intent_at_the_transport", "the_single_send_is_at_270s",
                 "two_orders_open_in_the_ledger_at_the_end", "retention_breach_a_floor_was_held_and_lost",
                 "downside_breach_worst_minus_0.50", "imbalance_breach_0.50_shares",
                 "another_exception_reason_and_error", "hook_asked_0.15_bare_text", "no_runs_at_all",
                 "any_bare_assert_before_the_5s_step_no_hook_record", "verdict_PASS_with_the_failure_listed"):
        assert must in INJECT


@pytest.mark.parametrize("name", FIVE)
def test_each_covering_scenario_failing_alone_gates(legacy, name):
    assert len(_cover(name)) >= 2
    for x in _cover(name):
        rep, _run, mine = _case(legacy, name)
        mine["capabilities"][x] = "FAIL"
        assert IA.reconcile_legacy(rep, mine)["still_gating"] == [name], x


# ----------------------------------------------- the same, on REAL legacy runs (not changed dicts)

P_K = [(0, .50), (20, .56), (40, .60), (60, .56)]                     # the legacy if_k path


def _hook(qty):
    def factory(box):
        def partial(sim, t, open_):
            if t == 10.0 and open_ and "partial_done" not in box:
                sim.venue.fill(open_[0], qty)
                box["partial_done"] = D(qty)
        return partial
    return factory


def _real(tmp_path, factory, **kw):
    """The legacy if_k_partial_fill run driven as IFA.simulate drives it, with the hook given; then the
    reconciliation of that one line against a strategy set in which everything passes."""
    env = IFA.lane_env(T.env())
    lim = IFA._limits(env)                                                            # noqa: SLF001
    box = {}
    r = IFA.run(env, "if_k_partial_fill", IFA.plateau(P_K), cons=D("1.18"), ven=D("1.18"),
                workdir=str(tmp_path), before=factory(box) if factory else None, **kw)
    r["if"].update(box)
    bad = IFA._common(r, lim) or IFA.v_partial(r, lim)                                # noqa: SLF001
    rep = {"capabilities": {"if_k_partial_fill": "PASS" if not bad else "FAIL"},
           "failures": ["if_k_partial_fill:%s" % b for b in bad], "runs": {"if_k_partial_fill": r}}
    return r, bad, IA.reconcile_legacy(rep, T._allpass())                             # noqa: SLF001


def _picture(r):
    """What the OLD witness looked at: identical in every run below."""
    return (len(r["orders"]), r["orders"][0]["t"], str(r["orders"][0]["qty"]), r["orders"][0]["post_only"],
            [l["t"] for l in r["if"]["log"]], r["if"]["venue_open_after"], r["if"]["fills"])


#: (stable-quote rule: the 0 s step sends nothing, the opening goes out at 5 s, the hook acts at 10 s)
LOOKS_LIKE_THE_HOOK = (1, 5.0, "0.10", True, [0.0, 5.0], 1, 0)


def test_real_run_control_the_hook_over_fill_is_waived(tmp_path):
    r, bad, rec = _real(tmp_path, _hook("0.20"))
    assert len(bad) == 1 and bad[0] in (BARE, PYT) and _picture(r) == LOOKS_LIKE_THE_HOOK
    assert rec["still_gating"] == []


def test_real_run_a_message_less_assert_before_the_5s_step_that_is_not_the_hook_gates(tmp_path):
    """THE FINDING, end to end: no venue call at all, a bare AssertionError raised at the 5 s poll. The
    run looks exactly like the hook's abort and reports the listed bare reason."""
    def foreign(_box):
        def before(_sim, t, _open):
            if t == 10.0:
                raise AssertionError()
        return before
    r, bad, rec = _real(tmp_path, foreign)
    assert bad == [BARE] and r["error"] == "AssertionError: " and _picture(r) == LOOKS_LIKE_THE_HOOK
    assert r["if"]["hook_fills"] == [] and r["if"]["hook_raised"] == {"t": 10.0, "error": "AssertionError"}
    assert rec["still_gating"] == ["if_k_partial_fill"]
    assert rec["table"]["if_k_partial_fill"]["unexpected_reasons"][0].startswith(
        "WITNESS:NO_RECORD_OF_THE_HOOK_ASKING_0.20_OF_THE_OPENING")


def test_real_run_a_message_less_assert_in_the_account_risk_read_gates(monkeypatch, tmp_path):
    """The same from the product side of the loop: the account-risk read raises a bare assertion on its
    third call (the 10 s step: the opening went out at 5 s), no hook installed at all."""
    real, calls = R.account_risk, {"n": 0}

    def account_risk(*a, **k):
        calls["n"] += 1
        if calls["n"] >= 3:
            raise AssertionError()
        return real(*a, **k)
    monkeypatch.setattr(R, "account_risk", account_risk)
    r, bad, rec = _real(tmp_path, None)
    assert bad == [BARE] and _picture(r) == LOOKS_LIKE_THE_HOOK and calls["n"] >= 3
    assert r["if"]["hook_fills"] == [] and "hook_raised" not in r["if"]
    assert rec["still_gating"] == ["if_k_partial_fill"]
    why = rec["table"]["if_k_partial_fill"]["unexpected_reasons"]
    assert any(x.startswith("WITNESS:NO_RECORD_OF_THE_HOOK") for x in why)
    assert any(x.startswith("WITNESS:THE_RUN_DID_NOT_END_IN_THE_HOOK") for x in why)


def test_real_run_a_hook_asking_another_wrong_quantity_gates(tmp_path):
    r, bad, rec = _real(tmp_path, _hook("0.15"))
    assert len(bad) == 1 and bad[0].startswith(BARE) and _picture(r) == LOOKS_LIKE_THE_HOOK
    assert r["if"]["hook_fills"] == [{"t": 10.0, "oid": "v1", "qty": "0.15", "order_qty": "0.10",
                                      "raised": "AssertionError"}]
    assert rec["still_gating"] == ["if_k_partial_fill"]
    # and with the reason made bare (the plain-interpreter form), the hook's own record still gates it
    r["error"] = "AssertionError: "
    rep = {"capabilities": {"if_k_partial_fill": "FAIL"}, "failures": ["if_k_partial_fill:" + BARE],
           "runs": {"if_k_partial_fill": r}}
    rec = IA.reconcile_legacy(rep, T._allpass())                                       # noqa: SLF001
    assert rec["still_gating"] == ["if_k_partial_fill"]
    assert rec["table"]["if_k_partial_fill"]["unexpected_reasons"][0].startswith("WITNESS:NO_RECORD_OF_THE_HOOK")


def test_real_run_an_opening_sent_on_a_stale_step_book_gates(monkeypatch, tmp_path):
    """The step book is 60 s old and the product's age rule is switched off: the opening goes out on it and
    the hook then aborts the run exactly as always. The line gates on the step's own recorded book age."""
    real = X.simple_rules_book

    def no_age(book, now, checked):
        if hasattr(book, "get") and "age_s" in book:
            book = dict(book, age_s=0.1)
        return real(book, now, checked)
    # with the rule on: nothing is sent, the hook has nothing to fill, another reason, gates
    r, bad, rec = _real(tmp_path / "on", _hook("0.20"), age=lambda t: 60.0)
    assert r["orders"] == [] and rec["still_gating"] == ["if_k_partial_fill"]
    monkeypatch.setattr(X, "simple_rules_book", no_age)
    r, bad, rec = _real(tmp_path / "off", _hook("0.20"), age=lambda t: 60.0)
    assert len(bad) == 1 and bad[0] in (BARE, PYT) and _picture(r) == LOOKS_LIKE_THE_HOOK
    assert r["if"]["log"][1]["book_age_s"] == 60.0
    assert rec["still_gating"] == ["if_k_partial_fill"]
    assert rec["table"]["if_k_partial_fill"]["unexpected_reasons"] == ["WITNESS:STEP_BOOK_AGE_NOT_KNOWN_FRESH:60.0"]


def test_real_run_a_non_post_only_order_at_the_transport_gates(monkeypatch, tmp_path):
    real = T5.Venue.submit

    def submit(self, intent):
        intent["post_only"] = False
        return real(self, intent)
    monkeypatch.setattr(T5.Venue, "submit", submit)
    r, bad, rec = _real(tmp_path, _hook("0.20"))
    assert r["if"]["intents"] == [False]
    assert rec["still_gating"] == ["if_k_partial_fill"]


# ------------------------------------------------------------------------------- at the report level

def test_at_the_report_level_a_gating_line_keeps_its_failure_and_a_waived_one_drops_it(legacy, monkeypatch):
    """`IA.extend` on a report carrying the legacy set: the waived five leave the failure list, and a line
    of the five that is doctored (PASS with its failure listed; a bare assert that is not the hook) stays
    in it and fails the report."""
    env = IFA.lane_env(T.env())
    assert IA.selected(env)
    monkeypatch.setattr(IA, "simulate", lambda env_, workdir=None: dict(T._allpass(), failures=[]))  # noqa: SLF001

    def report(change=None):
        runs = {}
        for n in legacy["runs"]:
            _rep, runs[n], _mine = _case(legacy, n)
        fi = {"capabilities": dict(legacy["capabilities"]), "failures": list(legacy["failures"]), "runs": runs}
        if change:
            change(fi)
        rep = {"failures": list(fi["failures"]), "inventory_first": fi}
        return IA.extend(rep, env)
    rep = report()
    assert rep["ok"] and rep["failures"] == []
    assert rep["independent_accumulation"]["legacy_43"]["still_gating"] == []
    name = "if_t_partial_reprice"

    def not_the_hook(fi):
        fi["runs"][name]["if"]["hook_fills"] = []
    rep = report(not_the_hook)
    assert not rep["ok"] and rep["independent_accumulation"]["legacy_43"]["still_gating"] == [name]
    assert [f for f in rep["failures"]] == [f for f in legacy["failures"] if f.startswith(name + ":")]

    def passes_with_a_failure(fi):
        fi["capabilities"][name] = "PASS"
    rep = report(passes_with_a_failure)
    assert not rep["ok"] and rep["independent_accumulation"]["legacy_43"]["still_gating"] == [name]
    assert rep["failures"] == [f for f in legacy["failures"] if f.startswith(name + ":")]
