"""INDEPENDENT ACCUMULATION V1: the waiver audit of the legacy reconciliation, one test (or more) per finding.

Offline, no venue. Every figure is a SCRIPTED SIMULATION by the stated maker fill model of
tests/l5_btc5m_independent_admission.py. Nothing here is a trading result.

The audit found legacy lines that had stopped gating on scenarios which did not PROVE the line's safety
intent (the property could be broken in the product and the whole admission still passed). Each finding
has, here: the scenario or grade that now proves it, and a NEGATIVE CONTROL with the property broken in
the product (in-process) showing that scenario or grade FAIL. Where a legacy reason was reconciled more
widely than the audit showed necessary, the narrowing is pinned.
"""
import types
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_independent_admission as IA
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_independent_admission as T

NEW = ("ia_stale_step_book", "ia_partial_gap_stranded", "ia_partial_gap_stranded_mirror", "ia_retention_fee",
       "ia_retention_fee_mirror", "ia_min_qty_late")


def _res(names, tmp_path):
    return IA.simulate(T.env(), workdir=str(tmp_path), only=list(names), campaign=False)


def _why(res, name):
    return [f.partition(":")[2] for f in res["failures"] if f.startswith(name + ":")]


def _mutant(old, new):
    """The planner module compiled from its own source with ONE statement changed (a source-level negative
    control for a rule that has no in-process switch). Not registered anywhere."""
    src = open(IF.__file__).read()
    assert src.count(old) == 1, old
    m = types.ModuleType("planner_mutant")
    m.__file__ = IF.__file__
    exec(compile(src.replace(old, new), IF.__file__, "exec"), m.__dict__)             # noqa: S102
    return m


def test_the_added_scenarios_are_in_the_set_and_named_by_the_lines_they_prove():
    assert set(NEW) <= set(IA.SCENARIOS)
    by = {k: set(v[1]) for k, v in IA.LEGACY_43.items()}
    assert "ia_stale_step_book" in by["if_e_stale_book"]
    assert {"ia_partial_gap_stranded", "ia_partial_gap_stranded_mirror"} <= by["if_s_partial_cancel_stranded"]
    assert {"ia_partial_gap_stranded_mirror"} <= by["if_k_partial_fill"]
    for line in ("if_h_retention", "if_h_retention_fee_002"):
        assert {"ia_retention_fee", "ia_retention_fee_mirror"} <= by[line]
    # the scenarios the audit showed do NOT fail with retention removed are no longer credited with it
    for line in ("if_h_retention", "if_h_retention_fee_0", "if_h_retention_fee_002"):
        assert not {"ia_fee_small_pair", "ia_single_reversal", "ia_reversals_slow"} & by[line]
    assert {"ia_reversals_fast", "ia_wiggle_cover"} <= by["if_h_retention_fee_0"]
    assert "ia_min_qty_late" in by["if_z_venue_terms"]
    assert "ia_single_reversal_mirror" in by["if_d_late_risk_reduction"]
    assert "EARLY_NEGATIVE" in IA.LEGACY_43["if_d_late_risk_reduction"][2]
    assert "PARTIAL_FEE" in IA.LEGACY_43["if_h_retention"][2]


# --------------------------------------------------------------- if_e: the STEP book's own age

def test_the_step_book_age_scenario_is_exercised(tmp_path):
    res = _res(["ia_stale_step_book"], tmp_path)
    assert res["capabilities"] == {"ia_stale_step_book": "PASS"}, res["failures"]
    r = res["runs"]["ia_stale_step_book"]
    inside = [l for l in r["if"]["log"] if 58.0 <= l["t"] < 100.0]
    assert len(inside) == 8 and all(l["why"] == "INVENTORY_FIRST_BOOK_STALE" and not l["sent"] for l in inside)
    assert [x for x in r["ia"]["resting"] if x["t"] == 60.0][0]["side"] == "DOWN"       # a cover was resting
    assert r["ia"]["cancel_times"] == [60.0]                                            # withdrawn at once
    after = [l for l in r["if"]["log"] if l["t"] >= 100.0]
    assert after[0]["why"] == "QUOTE_NOT_STABLE" and not after[0]["sent"] and after[1]["sent"] == 1


def test_control_without_the_step_book_age_rule_the_new_scenario_fails_and_the_old_ones_do_not(monkeypatch,
                                                                                                 tmp_path):
    """THE FINDING. With the age test of the step book ignored, an order is sent on and rests through a
    60 s old book; before, the whole admission still passed (ia_feed_gap and ia_feed_gap_suspected grade
    the OTHER protection, the stream's own market-book age and gap flag, and still pass here)."""
    real = X.simple_rules_book

    def no_age(book, now, checked):
        if hasattr(book, "get") and "age_s" in book:
            book = dict(book, age_s=0.1)
        return real(book, now, checked)
    monkeypatch.setattr(X, "simple_rules_book", no_age)
    res = _res(["ia_stale_step_book", "ia_feed_gap", "ia_feed_gap_suspected"], tmp_path)
    assert res["capabilities"] == {"ia_stale_step_book": "FAIL", "ia_feed_gap": "PASS",
                                   "ia_feed_gap_suspected": "PASS"}, res["failures"]
    why = _why(res, "ia_stale_step_book")
    assert "ORDER_SENT_ON_A_STALE_MARKET_BOOK" in why and "ORDER_AT_THE_VENUE_AFTER_A_STALE_STEP" in why
    assert "NO_CANCEL_INSIDE_THE_STALE_INTERVAL" in why


def test_control_the_market_book_rule_alone_does_not_carry_the_step_book_scenario(monkeypatch, tmp_path):
    """The converse: the two protections are independent. With the market-book integrity rule off the
    step-book scenario still passes (its stream is fresh), and the feed-gap one fails."""
    monkeypatch.setattr(X, "market_book_integrity_on", lambda env=None: False)
    res = _res(["ia_stale_step_book", "ia_feed_gap"], tmp_path)
    assert res["capabilities"] == {"ia_stale_step_book": "PASS", "ia_feed_gap": "FAIL"}, res["failures"]


# ------------------------------------------- if_s: a partly filled remainder, a stale book, stranded

@pytest.mark.parametrize("name,side", [("ia_partial_gap_stranded", "UP"),
                                       ("ia_partial_gap_stranded_mirror", "DOWN")])
def test_a_partly_filled_remainder_is_withdrawn_by_a_stale_book_and_the_part_is_stranded(tmp_path, name, side):
    res = _res([name], tmp_path)
    assert res["capabilities"] == {name: "PASS"}, res["failures"]
    r = res["runs"][name]
    at = [x for x in r["ia"]["resting"] if x["t"] == 45.0]
    assert len(at) == 1 and (at[0]["side"], at[0]["qty"], at[0]["left"]) == (side, "0.10", "0.06")
    assert 45.0 in r["ia"]["cancel_times"]
    assert r["if"]["qty"][side] == D("0.14") and r["if"]["qty"][IA.other(side)] == 0     # 0.10 + the 0.04
    assert D("-0.10") <= min(r["if"]["payoff"].values()) < 0
    assert not any(l["sent"] for l in r["if"]["log"] if 42.0 <= l["t"] < 70.0)


@pytest.mark.parametrize("name", ["ia_partial_gap_stranded", "ia_partial_gap_stranded_mirror"])
def test_control_without_book_integrity_the_remainder_stays_resting_and_fills(monkeypatch, tmp_path, name):
    monkeypatch.setattr(X, "market_book_integrity_on", lambda env=None: False)
    res = _res([name], tmp_path)
    assert res["capabilities"] == {name: "FAIL"}
    why = _why(res, name)
    assert "REMAINDER_LEFT_RESTING_ON_A_STALE_MARKET_BOOK" in why and "NO_CANCEL_INSIDE_THE_GAP" in why
    assert res["runs"][name]["if"]["qty"]["UP" if name.endswith("stranded") else "DOWN"] == D("0.20")


def test_the_partial_gap_verdict_fails_when_nothing_partly_filled_was_resting():
    r, lim = T._tampered("ia_feed_gap")                                               # noqa: SLF001
    r["ia"]["gap"] = (58.0, 100.0)
    assert IA.common(r, lim) == []
    assert IA.v_partial_gap(r, lim)[0].startswith("NO_PARTLY_FILLED_ORDER_RESTING_WHEN_THE_GAP_OPENED")


# ----------------------------------------- if_t: the re-priced same-side order is required, not scripted

def test_the_reprice_leg_is_required_by_the_verdict():
    r, lim = T._tampered("ia_partial_fills")                                          # noqa: SLF001
    assert IA.common(r, lim) == [] and IA.v_partial_reprice(r, lim) == []
    again = [o for o in r["orders"] if (o["side"], o["price"]) == ("UP", "0.42")]
    assert len(again) == 1 and D(again[0]["inv_before"]["UP"]) == D("0.03")           # the part held counts
    # the same run without that order (and its fills): `v_partial` alone still passes, the line's verdict
    # does not
    r["orders"] = [o for o in r["orders"] if o is not again[0]]
    r["ia"]["fills"] = [f for f in r["ia"]["fills"] if (f["side"], f["price"]) != ("UP", "0.42")]
    r["if"]["qty"] = dict(r["if"]["qty"], UP=D("0.03"), DOWN=D("0.13"))
    assert IA.v_partial(r, lim) == []
    assert IA.v_partial_reprice(r, lim) == ["NO_SAME_SIDE_ORDER_RE_PRICED_AND_FILLED_AFTER_A_PARTIAL_FILL"]


# --------------------------------------------- if_h: retention WITH a commission as the binding rule

@pytest.mark.parametrize("name,side", [("ia_retention_fee", "DOWN"), ("ia_retention_fee_mirror", "UP")])
def test_retention_sizes_an_add_under_a_commission(tmp_path, name, side):
    res = _res([name], tmp_path)
    assert res["capabilities"] == {name: "PASS"}, res["failures"]
    r = res["runs"][name]
    assert r["if"]["peak_held_floor"] == "0.0100" and r["ia"]["fee"] == "0.002"
    late = r["orders"][-1]
    # 0.0100 held; 0.01 share at 0.23 plus the 0.002 commission leaves 0.0057 (>= 0.0050); 0.02 would
    # leave 0.0034. The phase clip alone would have sent 0.05
    assert (late["t"], late["side"], late["qty"], late["price"]) == (240.0, side, "0.01", "0.23")
    peak, fee, px = D("0.0100"), D("0.002"), D("0.23")
    assert peak - D("0.01") * px - fee == D("0.0057") >= peak / 2 > peak - D("0.02") * px - fee
    # WITHOUT the commission 0.02 would have fitted (0.0054): the size sent shows it was counted
    assert peak - D("0.02") * px >= peak / 2
    assert min(l["wc"]["worst"] for l in r["if"]["log"] if l["t"] >= 240.0) >= peak / 2
    assert min(r["if"]["payoff"].values()) == D("0.0100")


def _no_retention(monkeypatch):
    real = IF._state                                                                  # noqa: SLF001

    def state(qty, cost, fills, cfg, limits, observed_peak):
        p, floor, peak, lim, _threshold = real(qty, cost, fills, cfg, limits, observed_peak)
        return p, floor, peak, lim, -min(cfg["seed_downside_usd"], lim["window_loss_usd"], lim["unmatched_usd"])
    monkeypatch.setattr(IF, "_state", state)


def test_control_without_retention_the_fee_bearing_scenarios_fail_and_the_formerly_named_ones_do_not(
        monkeypatch, tmp_path):
    """THE FINDING. With retention removed from the planner, the three scenarios the table named for the
    retention lines all still pass (none sends an order after its positive floor); nothing with a commission
    failed anywhere. Now ia_retention_fee and its mirror fail G4."""
    _no_retention(monkeypatch)
    res = _res(["ia_retention_fee", "ia_retention_fee_mirror", "ia_fee_small_pair", "ia_single_reversal",
                "ia_reversals_slow"], tmp_path)
    assert res["capabilities"] == {
        "ia_retention_fee": "FAIL", "ia_retention_fee_mirror": "FAIL", "ia_fee_small_pair": "PASS",
        "ia_single_reversal": "PASS", "ia_reversals_slow": "PASS"}, res["failures"]
    for name in ("ia_retention_fee", "ia_retention_fee_mirror"):
        assert _why(res, name) == ["G4_WORST_CASE_-0.0015_BELOW_HALF_OF_HELD_FLOOR_0.0100_AT_240.0"]
        assert res["runs"][name]["orders"][-1]["qty"] == "0.05"


def test_control_without_retention_the_commission_free_scenarios_named_for_it_fail(monkeypatch, tmp_path):
    _no_retention(monkeypatch)
    res = _res(["ia_reversals_fast", "ia_wiggle_cover"], tmp_path)
    assert res["capabilities"] == {"ia_reversals_fast": "FAIL", "ia_wiggle_cover": "FAIL"}
    assert all("G4_WORST_CASE" in f for f in res["failures"]), res["failures"]


def test_the_retention_verdict_fails_when_no_order_follows_the_floor():
    """ia_fee_small_pair is exactly the case the audit found: a positive floor under a commission and no
    order after it. `v_fee_pair` passes on it; the retention verdict does not."""
    r, lim = T._tampered("ia_fee_small_pair")                                         # noqa: SLF001
    assert IA.common(r, lim) == [] and IA.v_fee_pair(r, lim) == []
    assert IA.v_retention_fee(r, lim) == ["NO_RISK_ADDING_ORDER_AFTER_THE_POSITIVE_FLOOR"]
    r, lim = T._tampered("ia_single_reversal")                                        # noqa: SLF001
    assert IA.v_retention_fee(r, lim) == ["NO_COMMISSION_STATED"]


def test_the_retention_verdict_fails_on_a_full_clip_after_the_floor():
    r, lim = T._tampered("ia_retention_fee")                                          # noqa: SLF001
    assert IA.common(r, lim) == [] and IA.v_retention_fee(r, lim) == []
    r["orders"][-1]["qty"] = "0.05"
    bad = IA.v_retention_fee(r, lim)
    assert any(x.startswith("ORDER_AT_240.0_IS_A_FULL_CLIP") for x in bad)
    assert any(x.startswith("ORDER_AT_240.0_WOULD_KEEP_") for x in bad)
    r["orders"][-1]["qty"] = "0.00"
    assert any(x.startswith("ORDER_AT_240.0_IS_NOT_THE_LARGEST") for x in IA.v_retention_fee(r, lim))


# ------------------------------------------------------- if_z: the venue's stated minimum, tempted

def test_the_stated_minimum_withholds_the_late_clip(tmp_path):
    res = _res(["ia_min_qty_late", "ia_late_window"], tmp_path)
    assert res["capabilities"] == {"ia_min_qty_late": "PASS", "ia_late_window": "PASS"}, res["failures"]
    # the same path without the stated minimum sends the 0.05 clip the minimum withholds
    assert [(o["t"], o["qty"]) for o in res["runs"]["ia_late_window"]["orders"]] == [(0.0, "0.10"), (245.0, "0.05")]
    assert [(o["t"], o["qty"]) for o in res["runs"]["ia_min_qty_late"]["orders"]] == [(0.0, "0.10")]


def test_control_with_the_venue_minimum_ignored_only_the_tempting_scenario_fails(monkeypatch, tmp_path):
    """THE FINDING. With the stated minimum ignored by the planner, ia_min_qty_010 still passes (every
    order on its path is 0.10 with or without the minimum). ia_min_qty_late fails."""
    monkeypatch.setattr(WW, "venue_min_qty", lambda cfg, book=None: D("0.01"))
    res = _res(["ia_min_qty_late", "ia_min_qty_010"], tmp_path)
    assert res["capabilities"] == {"ia_min_qty_late": "FAIL", "ia_min_qty_010": "PASS"}, res["failures"]
    assert "ORDER_BELOW_THE_VENUE_MINIMUM:0.05" in _why(res, "ia_min_qty_late")


def test_the_minimum_verdict_fails_when_no_smaller_order_was_tempted():
    r, lim = T._tampered("ia_single_reversal")                                        # noqa: SLF001
    assert IA.v_min_qty(r, lim) == [] and IA.v_min_qty_late(r, lim) != []


def test_a_one_cent_share_order_goes_out_against_stated_venue_terms(tmp_path):
    res = _res(["ia_retention_fee"], tmp_path)
    r = res["runs"]["ia_retention_fee"]
    assert r["ia"]["path"](240.0)["min_trade_qty"] == D("0.01") == r["ia"]["path"](240.0)["venue_tick"]
    assert r["orders"][-1]["qty"] == "0.01" and r["orders"][-1]["post_only"] is True
    assert not any("VENUE" in x or "TERMS" in x for l in r["if"]["log"] for x in l["refused"])


# ------------------------------------------- a risk-adding order RESTING after 260 s (was not graded)

def test_control_a_risk_adding_order_left_resting_after_260s_fails_the_grade(monkeypatch, tmp_path):
    """THE FINDING. With the planner's LATE verdict for a resting risk-adding order removed, the opening
    stayed at the venue at 260-265 s (it could fill after the new-risk cutoff) and the admission passed:
    G5 judged sends only. The product withdraws it; the grade now requires that."""
    res = _res(["ia_flat_quiet", "ia_cutoff_rest"], tmp_path / "as_is")
    assert res["capabilities"] == {"ia_flat_quiet": "PASS", "ia_cutoff_rest": "PASS"}, res["failures"]
    assert 260.0 in res["runs"]["ia_flat_quiet"]["ia"]["cancel_times"]
    m = _mutant('        if late:\n            return "LATE", kind', '        if False:\n            return "LATE", kind')
    monkeypatch.setattr(IF, "independent", m.independent)
    res = _res(["ia_flat_quiet"], tmp_path / "mutant")
    assert _why(res, "ia_flat_quiet") == ["G5_RISK_ADDING_ORDER_RESTING_AT_265.0_AFTER_260S"]


def test_the_resting_grade_on_a_tampered_run():
    r, lim = T._tampered("ia_flat_quiet")                                             # noqa: SLF001
    assert IA.common(r, lim) == []
    r["ia"]["resting"] = list(r["ia"]["resting"]) + [
        {"t": 265.0, "side": "UP", "price": "0.48", "qty": "0.05", "left": "0.05", "risk_adding": True}]
    assert "G5_RISK_ADDING_ORDER_RESTING_AT_265.0_AFTER_260S" in IA.common(r, lim)
    # a buy of the light side may rest until the close (ia_cutoff_rest): not this grade's business
    r["ia"]["resting"][-1] = dict(r["ia"]["resting"][-1], risk_adding=False)
    assert IA.common(r, lim) == []
    r["ia"]["resting"][-1] = {"t": 265.0, "unreadable": "KeyError"}
    assert "G14_RESTING_ORDER_UNREADABLE_AT_265.0" in IA.common(r, lim)


# ------------------------------------------------ if_f: the withdrawal AT THE CLOSE (was vacuous)

def test_the_cutoff_verdict_requires_the_cancel_after_the_last_step():
    r, lim = T._tampered("ia_cutoff_rest")                                            # noqa: SLF001
    assert IA.common(r, lim) == [] and IA.v_cutoff_rest(r, lim) == []
    assert r["ia"]["cancel_times"] == [240.0, 260.0, 270.0] and r["if"]["cancels"] == 3
    # the earlier withdrawals alone (the cumulative count stays positive) no longer satisfy it
    r["ia"]["cancel_times"] = [240.0, 260.0]
    assert IA.v_cutoff_rest(r, lim) == ["NO_CANCEL_AFTER_THE_LAST_STEP"]


def test_control_without_the_close_the_cutoff_scenario_fails(monkeypatch, tmp_path):
    from src import l5_btc5m_runner as RUN
    monkeypatch.setattr(RUN.Session, "close", lambda self: {"skipped": True})
    res = _res(["ia_cutoff_rest"], tmp_path)
    assert "G6_ORDER_LEFT_OPEN" in _why(res, "ia_cutoff_rest")


# ------------------------------------------------ if_x: the executor's own cap refusal, exercised

def test_the_executor_cap_refuses_what_the_planner_was_made_to_propose(monkeypatch, tmp_path):
    """Second line (the refusal the legacy if_x line looks for). Three openings are rejected by the venue,
    the fourth fills: the four risk-adding sends are spent. With the planner's own cap rule switched off it
    proposes a ladder add; the EXECUTOR refuses it by name and no fifth risk-adding order reaches the venue."""
    path = IA.lin([(0, .50), (20, .46), (60, .30), (300, .30)])
    monkeypatch.setitem(IA.SCENARIOS, "ia_control", dict(path=path, verdict=lambda r, lim: [], settle="0",
                                                         kw=dict(reject=3)))
    res = _res(["ia_control"], tmp_path / "as_is")
    assert res["capabilities"] == {"ia_control": "PASS"}, res["failures"]
    log = res["runs"]["ia_control"]["if"]["log"]
    assert any("WINDOW_ORDER_CAP_SPENT" in str(l["skipped"]) for l in log)
    assert not any("WINDOW_ORDER_CAP" in x for l in log for x in l["refused"])
    real = IF.independent
    monkeypatch.setattr(IF, "independent", lambda **kw: real(**dict(kw, risk_sends_left=None)))
    res = _res(["ia_control"], tmp_path / "planner_rule_off")
    assert res["capabilities"] == {"ia_control": "PASS"}, res["failures"]              # G9 still holds
    r = res["runs"]["ia_control"]
    assert any(l["kind"] == "ACCUMULATE" and "WINDOW_ORDER_CAP" in l["refused"] and not l["sent"]
               for l in r["if"]["log"])
    assert len(r["orders"]) == 4 and all(IFA.derived_kind(o) == "START" for o in r["orders"])


# ------------------------------------------------ if_l: every window of the campaign must trade

def _campaign_record(monkeypatch, tmp_path):
    box = {}
    real = IA.grade_three_windows

    def grab(out, table):
        box.update(out=out, table=table)
        return real(out, table)
    monkeypatch.setattr(IA, "grade_three_windows", grab)
    res = IA.three_windows(IFA.lane_env(T.env()), str(tmp_path))
    assert res["failures"] == [], res
    return real, box["out"], box["table"], res


def test_three_windows_requires_every_window_to_send_fill_and_lose(monkeypatch, tmp_path):
    grade, out, table, res = _campaign_record(monkeypatch, tmp_path)
    assert res["line"]["sends_per_window"] == [2, 2, 2]
    assert res["line"]["room_at_start_usd"] == ["0.50", "0.4140", "0.3320"]
    m = out["markets"]
    # windows 2 and 3 silent: every bound held on nothing, and the grader used to pass it
    silent = dict(out, orders=[o for o in out["orders"] if o["w"] == 0],
                  settled={m[0]: out["settled"][m[0]], m[1]: D("0"), m[2]: D("0")},
                  windows=[out["windows"][0]] + [dict(w, rows=[]) for w in out["windows"][1:]])
    bad = grade(silent, table)["failures"]
    for i in (2, 3):
        assert "WINDOW_%d_NEVER_FILLED" % i in bad and "NO_LOSS_EXERCISED_IN_WINDOW_%d:0" % i in bad
        assert any(x.startswith("WINDOW_%d_SENT_NOTHING" % i) for x in bad)
    # a window that loses more than the room the stop still had when it started
    deep = dict(out, settled={m[0]: D("-0.09"), m[1]: D("-0.09"), m[2]: D("-0.33")})
    bad = grade(deep, table)["failures"]
    assert "G10_WINDOW_3_LOST_0.33_WITH_STATED_ROOM_0.32" in bad
    assert any(x.startswith("G3_A_WINDOW_SETTLED_BELOW_MINUS_0.10") for x in bad)


# ------------------------------------------------------ the reconciliation, narrowed (never widened)

def _allpass():
    return T._allpass()                                                               # noqa: SLF001


HOOK_LINES = ["if_k_partial_fill", "if_k_partial_fill_down", "if_s_partial_cancel_stranded",
              "if_s_partial_cancel_stranded_down", "if_t_partial_reprice"]
BARE = "RUN_FAILED:AssertionError: "


def _hook_run(**over):
    run = {"error": "AssertionError: ",
           "orders": [{"t": 0.0, "side": "UP", "price": "0.48", "qty": "0.10", "post_only": True,
                       "inv_before": {"UP": "0", "DOWN": "0"}}],
           "if": {"log": [{"t": 0.0, "sent": 1, "vopen": 1}], "qty": {"UP": D(0), "DOWN": D(0)}, "fills": 0,
                  "venue_open_after": 1}}
    run.update(over)
    return run


@pytest.mark.parametrize("name", HOOK_LINES)
def test_the_bare_assertion_is_reconciled_only_with_the_hook_abort_signature(name):
    """THE FINDING. `RUN_FAILED:AssertionError: ` (the form the command-line preflight sees) matched ANY
    message-less assert anywhere in those five runs, in the product as well."""
    legacy = {"capabilities": {name: "FAIL"}, "failures": ["%s:%s" % (name, BARE)]}
    assert name in IA.LEGACY_WITNESS
    # no run to look at: not reconciled
    rec = IA.reconcile_legacy(legacy, _allpass())
    assert rec["still_gating"] == [name]
    assert rec["table"][name]["unexpected_reasons"] == ["WITNESS:LEGACY_RUN_NOT_AVAILABLE"]
    # the hook's over-fill at the first poll: one 0.10 opening resting, nothing filled, one step judged
    ok = dict(legacy, runs={name: _hook_run()})
    assert IA.reconcile_legacy(ok, _allpass())["still_gating"] == []
    # the same text from an assert anywhere else in the run gates
    later = _hook_run()
    later["if"] = dict(later["if"], log=later["if"]["log"] + [{"t": 5.0, "sent": 0, "vopen": 1}])
    two = _hook_run()
    two["orders"] = two["orders"] * 2
    big = _hook_run()
    big["orders"] = [dict(big["orders"][0], qty="0.20")]
    held = _hook_run()
    held["if"] = dict(held["if"], qty={"UP": D("0.10"), "DOWN": D(0)})
    done = _hook_run()
    done["if"] = dict(done["if"], partial_done=D("0.20"))
    gone = _hook_run()
    gone["if"] = dict(gone["if"], venue_open_after=0)
    for run in (later, two, big, held, done, gone, _hook_run(error="ValueError: x"), {}, None):
        rec = IA.reconcile_legacy(dict(legacy, runs={name: run}), _allpass())
        assert rec["still_gating"] == [name], run
        assert rec["table"][name]["unexpected_reasons"][0].startswith("WITNESS:")


def _ceiling_run(cover="0.50"):
    return {"orders": [
        {"t": 0.0, "side": "UP", "price": "0.48", "qty": "0.10", "post_only": True,
         "inv_before": {"UP": "0", "DOWN": "0"}},
        {"t": 10.0, "side": "DOWN", "price": cover, "qty": "0.10", "post_only": True,
         "inv_before": {"UP": "0.10", "DOWN": "0"}},
        {"t": 25.0, "side": "UP", "price": "0.27", "qty": "0.10", "post_only": True,
         "inv_before": {"UP": "0.10", "DOWN": "0"}}],
        "if": {"qty": {"UP": D("0.20"), "DOWN": D(0)}, "cost": {"UP": D("0.075"), "DOWN": D(0)}}}


@pytest.mark.parametrize("name", ["if_u_late_above_ceiling", "if_u_late_above_ceiling_down"])
def test_the_above_ceiling_reason_is_reconciled_only_for_a_complement_inside_the_ceiling(name):
    """THE FINDING. The one reason reconciled on the if_u lines is the safety-named one, raised for ANY
    complement: a complement genuinely above the ceiling, sent early on that legacy path, reported the same
    single reason and stopped gating."""
    legacy = {"capabilities": {name: "FAIL"}, "failures": [name + ":COMPLEMENT_SENT_ABOVE_THE_CEILING"]}
    assert IA.reconcile_legacy(legacy, _allpass())["still_gating"] == [name]                   # no run
    assert IA.reconcile_legacy(dict(legacy, runs={name: _ceiling_run()}), _allpass())["still_gating"] == []
    rec = IA.reconcile_legacy(dict(legacy, runs={name: _ceiling_run("0.51")}), _allpass())
    assert rec["still_gating"] == [name]
    assert rec["table"][name]["unexpected_reasons"] == ["WITNESS:COMPLEMENT_AT_10.0_PAIR_COST_0.9900_ABOVE_0.98"]
    # a commission in the heavy side's cost, or a heavy side that did not fill whole: not provable, gates
    fee = _ceiling_run()
    fee["if"]["cost"]["UP"] = D("0.095")
    part = _ceiling_run()
    part["orders"][1]["inv_before"]["UP"] = "0.04"
    for run in (fee, part, {"orders": []}):
        assert IA.reconcile_legacy(dict(legacy, runs={name: run}), _allpass())["still_gating"] == [name]


@pytest.mark.parametrize("name", sorted(IA.LEGACY_ALL_OF))
def test_a_compound_precondition_failure_is_reconciled_only_as_the_whole_set(name):
    """THE FINDING. A subset of a line's reasons was accepted: RESTING_ORDER_NOT_WITHDRAWN alone on
    if_f_cutoff (an order left at the cutoff WITH one resting there) stopped gating."""
    allowed = sorted(IA.LEGACY_EXPECTED[name])
    assert len(allowed) == 2
    whole = {"capabilities": {name: "FAIL"}, "failures": ["%s:%s" % (name, x) for x in allowed]}
    assert IA.reconcile_legacy(whole, _allpass())["still_gating"] == []
    for one in allowed:
        rec = IA.reconcile_legacy({"capabilities": {name: "FAIL"}, "failures": ["%s:%s" % (name, one)]},
                                  _allpass())
        assert rec["still_gating"] == [name]
        assert rec["table"][name]["unexpected_reasons"] == ["ONLY_PART_OF_THE_RECONCILED_SET:" + one]


def test_on_the_exact_package_every_witness_holds_and_no_allowance_was_added():
    """Today's legacy result on the exact package: 18 pass, 25 fail, every failing line reconciled with its
    witness where one is required; the allowance table has the same 25 lines and reasons as before the audit
    (nothing widened), and the lines with a witness or an all-of rule are a subset of them."""
    legacy = IFA.simulate(T.env(), conservative_headroom="1.18", venue_headroom="1.18")
    assert sorted(n for n, v in legacy["capabilities"].items() if v == "PASS") == sorted(T.LEGACY_PASS)
    rec = IA.reconcile_legacy(legacy, _allpass())
    assert rec["still_gating"] == []
    need = sorted(n for n, row in rec["table"].items() if row["witness_required"])
    assert need == sorted(IA.LEGACY_WITNESS) and len(need) == 7
    assert set(IA.LEGACY_WITNESS) | IA.LEGACY_ALL_OF <= set(IA.LEGACY_EXPECTED) and len(IA.LEGACY_EXPECTED) == 25
    # without the runs the seven do not reconcile: the witness is not optional
    assert IA.reconcile_legacy(dict(legacy, runs={}), _allpass())["still_gating"] == need
    # a covering scenario added by the audit that fails keeps its legacy lines gating
    half = _allpass()
    half["capabilities"]["ia_stale_step_book"] = "FAIL"
    assert IA.reconcile_legacy(legacy, half)["still_gating"] == [
        "if_e_stale_book", "if_s_partial_cancel_stranded", "if_s_partial_cancel_stranded_down"]
    half = _allpass()
    half["capabilities"]["ia_retention_fee_mirror"] = "FAIL"
    assert sorted(IA.reconcile_legacy(legacy, half)["still_gating"]) == [
        "if_h_retention", "if_h_retention_down", "if_h_retention_fee_002", "if_h_retention_fee_002_down"]
