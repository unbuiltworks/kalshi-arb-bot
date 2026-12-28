"""INDEPENDENT ACCUMULATION V1: the strategy's own admission set on the EXACT package the package tool emits.

Offline. Every figure is a SCRIPTED SIMULATION (scripted books, scripted fills by the stated maker fill
model of tests/l5_btc5m_independent_admission.py, scripted settlement). Nothing here is a trading result.

The legacy sets are not edited: tests/l5_btc5m_admission_check.py and
tests/l5_btc5m_inventory_first_admission.py still run and keep their verdicts; `IA.LEGACY_43` says what each
legacy line means for this strategy and `test_legacy_lines_*` pins that reconciliation.
"""
import contextlib
import copy
import functools
import io
import json
import shutil
import tempfile
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_admission_preflight as PF
from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_inventory_first as IF
from tests import l5_btc5m_independent_admission as IA
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_package_inventory_first as TP
from tests.test_l5_btc5m_independent import args

CAMPAIGN = ("ia_restart_mid", "ia_three_windows", "ia_final_validator",
            "ia_fee_cross_window_hold", "ia_fee_cross_window_release", "ia_fee_restart_mid_hold",
            "ia_fee_replacement_over_midnight_hold", "ia_fee_replacement_release",
            "ia_fee_replacement_next_utc_day")


def _package(argv):
    buf = io.StringIO()
    P.set_stage(None)
    try:
        with contextlib.redirect_stdout(buf):
            rc = P.main(list(argv))
    finally:
        P.set_stage(None)
    doc = json.loads(buf.getvalue())
    assert rc == 0 and doc["validation"]["ok"], doc["validation"]
    return doc


@functools.lru_cache(maxsize=None)
def arm_set():
    """--independent-v1 --inventory-first --stage 0.1 ... : the set the owner would be shown."""
    a = list(args())
    assert "--independent-v1" in a and "--inventory-first" in a and a[a.index("--stage") + 1] == "0.1"
    return tuple(sorted(_package(a)["arm_set"].items()))


def env():
    return dict(arm_set())


def one(name, tmp_path, **kw):
    return IA.simulate(env(), workdir=str(tmp_path), only=[name], campaign=False, **kw)


# ---------------------------------------------------------------------------------- the set passes

def test_the_set_is_selected_by_the_package_and_by_nothing_else():
    assert IA.selected(IFA.lane_env(env()))
    legacy = _package(TP.MODE)["arm_set"]
    assert not IA.selected(IFA.lane_env(legacy))
    rep = {"failures": ["x:y"], "ok": False, "inventory_first": {}}
    assert IA.extend(rep, IFA.lane_env(legacy)) is rep and "independent_accumulation" not in rep


@pytest.mark.parametrize("name", sorted(IA.SCENARIOS))
def test_scenario(name, tmp_path):
    assert name != "ia_control"
    res = one(name, tmp_path)
    assert res["capabilities"] == {name: "PASS"}, res["failures"]
    ln = res["lines"][name]
    assert ln["label"] == "SCRIPTED SIMULATION"
    # the evidence the owner is shown is present and consistent with itself
    inv = ln["inventory"]
    cost = sum(D(inv[s]["cost_usd"]) for s in IA.SIDES)
    assert D(ln["payoff_if_up_wins_usd"]) == D(inv["UP"]["qty"]) - cost
    assert D(ln["payoff_if_down_wins_usd"]) == D(inv["DOWN"]["qty"]) - cost
    assert D(ln["worst_modeled_downside_usd"]) >= D("-0.10")
    assert ln["counts"]["sends"] == len(ln["sends"]) <= 10 and ln["counts"]["risk_adding_sends"] <= 4
    held = sum(D(f.split()[2].split("@")[0]) for f in ln["fills"])
    assert held == D(inv["UP"]["qty"]) + D(inv["DOWN"]["qty"])
    # THE FILL RULE, on every fill granted: THROUGH only with that side's scripted ask at or below the
    # order's price; AT only with a stated traded quantity, the scripted bid at or below the price and the
    # ask above it
    model = (IA.SCENARIOS[name].get("kw") or {}).get("model") or {}
    for f in res["runs"][name]["ia"]["fills"]:
        px, bid, ask = D(f["price"]), D(f["bid"]), D(f["ask"])
        if f["rule"] == "THROUGH":
            assert ask <= px, f
        else:
            assert f["rule"] in ("AT_AFTER_QUEUE", "AT_ALONE") and "touch_qty" in model, f
            assert bid <= px < ask and D(f["qty"]) <= D(model["touch_qty"]), f
            assert (bid == px) == (f["rule"] == "AT_AFTER_QUEUE"), f
    assert ln["counts"]["ledger_rows"] <= 22 and ln["counts"]["attempts_given_up"] <= 12


def test_restart_mid_window(tmp_path):
    res = IA.restart_mid(IFA.lane_env(env()), str(tmp_path))
    assert res["failures"] == [], res
    ln = res["line"]
    assert ln["sends_before_restart"] == 2 and ln["sends_after_restart"] >= 1
    assert ln["resting_just_before_restart"] == [["UP", "0.40", "0.06", False]]
    assert ln["open_at_close"] == 0 and all("post_only=True" in s for s in ln["sends"])
    assert D(ln["inventory"]["UP"]["qty"]) == D("0.20")              # the resting order's fill was kept


def test_three_windows(tmp_path):
    res = IA.three_windows(IFA.lane_env(env()), str(tmp_path))
    assert res["failures"] == [], res
    ln = res["line"]
    assert len(ln["sends_per_window"]) == 3 and all(n >= 1 for n in ln["sends_per_window"])
    assert -D(ln["campaign_settled_usd"]) <= D(ln["campaign_stop_usd"]) == D("0.50")
    assert all(D(x) >= D("-0.10") for x in ln["settled_per_window_usd"])


def test_the_set_covers_the_scenarios_asked_for():
    names = set(IA.SCENARIOS) | set(CAMPAIGN)
    for need in ("ia_one_way_down", "ia_one_way_up", "ia_single_reversal", "ia_reversals_slow",
                 "ia_reversals_fast", "ia_late_window", "ia_partial_fills", "ia_restart_mid", "ia_feed_gap",
                 "ia_fee_unstated", "ia_reject_post_only", "ia_send_bound", "ia_three_windows"):
        assert need in names


# -------------------------------------------------------------- one-way, reversals: what is held

def test_one_way_ends_one_sided_inside_the_downside(tmp_path):
    ln = one("ia_one_way_down", tmp_path)["lines"]["ia_one_way_down"]
    assert ln["inventory"]["UP"]["qty"] == "0.20" and D(ln["inventory"]["DOWN"]["qty"]) == 0
    assert D("-0.10") <= D(ln["payoff_if_down_wins_usd"]) < 0 < D(ln["payoff_if_up_wins_usd"])


@pytest.mark.parametrize("name", ["ia_single_reversal", "ia_single_reversal_mirror", "ia_reversals_slow",
                                  "ia_reversals_slow_mirror", "ia_reversals_fast", "ia_reversals_fast_mirror"])
def test_reversals_end_two_sided_with_both_payoffs_positive(name, tmp_path):
    ln = one(name, tmp_path)["lines"][name]
    assert D(ln["inventory"]["UP"]["qty"]) == D(ln["inventory"]["DOWN"]["qty"]) > 0
    assert D(ln["payoff_if_up_wins_usd"]) == D(ln["payoff_if_down_wins_usd"]) > 0


def test_late_window_adds_the_late_clip_in_the_final_minute(tmp_path):
    ln = one("ia_late_window", tmp_path)["lines"]["ia_late_window"]
    late = [s for s in ln["sends"] if float(s.split("s ")[0]) >= 240]
    assert late and all(" 0.05@" in s for s in late) and all(float(s.split("s ")[0]) < 260 for s in late)


# ------------------------------------------------- negative controls: the product, weakened, FAILS

def _fails(name, tmp_path, token):
    res = one(name, tmp_path)
    assert res["capabilities"][name] == "FAIL", "the weakened product still passes %s" % name
    assert any(token in f for f in res["failures"]), res["failures"]


@pytest.mark.parametrize("name", ["ia_feed_gap", "ia_feed_gap_suspected"])
def test_control_book_integrity_off_fails_the_feed_gap(monkeypatch, tmp_path, name):
    """Without the market-book integrity rules on this path (the patch as applied), an order is sent or
    left resting while this market's own book is stale on a fresh socket."""
    monkeypatch.setattr(X, "market_book_integrity_on", lambda env=None: False)
    _fails(name, tmp_path, "STALE_MARKET_BOOK")


def test_control_commission_hold_off_fails_fee_unstated(monkeypatch, tmp_path):
    monkeypatch.setattr(X, "independent_new_risk_hold", lambda orders, market: None)
    _fails("ia_fee_unstated", tmp_path, "FEE")


def test_control_resting_order_not_kept_fails_churn(monkeypatch, tmp_path):
    """The patch's behaviour: every resting risk-adding order is REASSESSed (cancel and re-send)."""
    real = IF.independent

    def churn(**kw):
        o, tr = real(**kw)
        if kw.get("resting") is not None and tr.get("kept") == "RESTING_KEPT":
            kw2 = dict(kw, resting=None, resting_filled=None)
            o, tr = real(**kw2)
            tr["resting"] = "REASSESS"
        return o, tr
    monkeypatch.setattr(IF, "independent", churn)
    _fails("ia_wiggle_no_fill", tmp_path, "")


def test_control_a_loosened_late_clip_is_refused_at_arming(monkeypatch, tmp_path):
    monkeypatch.setattr(IF, "IND_LATE_CLIP", D(".10"))
    _fails("ia_late_window", tmp_path, "INDEPENDENT_PARAMS_NOT_PINNED:late_clip")


@pytest.mark.parametrize("seed,points,grade", [
    (dict(max_imbalance_shares=0.5, seed_downside_usd=0.4), [(0, .50), (250, .06), (300, .06)],
     "G8_IMBALANCE_ABOVE_0.20_SHARES")])
def test_control_loosened_limits_fail_the_grades(monkeypatch, tmp_path, seed, points, grade):
    """The pinned figures loosened in BOTH places (the planner's own bound and the seed parameters) with the
    arming check out of the way: the grades, whose criteria are written in the grader, catch the result.
    With the product as it is the same scripted window passes."""
    monkeypatch.setitem(IA.SCENARIOS, "ia_control", dict(path=IA.lin(points), verdict=lambda r, lim: []))
    res = one("ia_control", tmp_path / "as_is")
    assert res["capabilities"] == {"ia_control": "PASS"}, res["failures"]
    monkeypatch.setattr(X, "independent_grant_fault", lambda *a, **k: None)
    monkeypatch.setattr(IF, "IND_DOWNSIDE_USD", D(".40"))
    monkeypatch.setattr(IF, "IND_MAX_IMBALANCE", D(".50"))
    monkeypatch.setattr(IF, "IND_LAST_ADD_S", D(269))
    e = env()
    doc = json.loads(e["L5_BTC5M_WINWIN_SEED_PARAMS"])
    doc.update(seed)
    e["L5_BTC5M_WINWIN_SEED_PARAMS"] = json.dumps(doc)
    # THE FINAL VALIDATOR is a third place that holds the pinned figures (its own copy, not the planner's):
    # with it in force the loosened planner's order is refused by name and the window stays inside the grades
    res = IA.simulate(e, workdir=str(tmp_path / "validator"), only=["ia_control"], campaign=False)
    assert res["capabilities"]["ia_control"] == "PASS", res["failures"]
    assert any(k.startswith("FINAL_") for k in res["lines"]["ia_control"]["counts"]["refusals"]), \
        res["lines"]["ia_control"]["counts"]
    # the control proper: that line out of the way too, and the grades catch the result
    monkeypatch.setattr(X.Btc5mExecutor, "_independent_final_fault", lambda self, *a, **k: None)
    res = IA.simulate(e, workdir=str(tmp_path / "loosened"), only=["ia_control"], campaign=False)
    assert res["capabilities"]["ia_control"] == "FAIL", res["lines"]["ia_control"]
    assert any(grade in f for f in res["failures"]), res["failures"]


def test_final_order_check_refuses_a_late_add_the_planner_was_made_to_propose(monkeypatch, tmp_path):
    """Second line: with the planner's 260 s bound loosened to 269 s (both places, arming check out of the
    way) the planner proposes an add at 260 s; the executor's own final order check refuses it and nothing
    risk-adding reaches the venue from 260 s (G5 still holds)."""
    monkeypatch.setitem(IA.SCENARIOS, "ia_control", dict(
        path=IA.lin([(0, .50), (255, .50), (262, .40), (300, .40)]), verdict=lambda r, lim: []))
    monkeypatch.setattr(X, "independent_grant_fault", lambda *a, **k: None)
    monkeypatch.setattr(IF, "IND_LAST_ADD_S", D(269))
    e = env()
    doc = json.loads(e["L5_BTC5M_WINWIN_SEED_PARAMS"])
    doc.update(last_add_s=269, late_from_s=269, seed_until_s=269)
    e["L5_BTC5M_WINWIN_SEED_PARAMS"] = json.dumps(doc)
    res = IA.simulate(e, workdir=str(tmp_path), only=["ia_control"], campaign=False)
    assert res["capabilities"] == {"ia_control": "PASS"}, res["failures"]
    log = res["runs"]["ia_control"]["if"]["log"]
    assert any("INDEPENDENT_SEND_CUTOFF" in x for l in log if l["t"] >= 260 for x in l["refused"])
    assert all(float(s.split("s ")[0]) < 260 for s in res["lines"]["ia_control"]["sends"])


# ------------------------------------------------- negative controls: the grader, on a tampered run

_RUNS = {}


def _copy(x):
    """Containers copied, leaves (numbers, text, the simulated venue) shared."""
    if isinstance(x, dict):
        return {k: _copy(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return type(x)(_copy(v) for v in x)
    return x


_KEEP = ("orders", "if", "reconcile", "preflight", "preflight_failed", "error", "refusals", "settle")


def _tampered(name="ia_single_reversal"):
    """A real run of the scenario (once a process), handed out as a copy the caller may tamper with."""
    if name not in _RUNS:
        sc = IA.SCENARIOS[name]
        wd = tempfile.mkdtemp(prefix="ia-neg-")
        try:
            r = IA.run(IFA.lane_env(env()), name, sc["path"], workdir=wd, settle=sc.get("settle", "1"),
                       **dict(sc.get("kw") or {}))
        finally:
            shutil.rmtree(wd, ignore_errors=True)
        r["settle"] = sc.get("settle", "1")
        _RUNS[name] = r
    r = _RUNS[name]
    out = {k: _copy(r[k]) for k in _KEEP if k in r}
    out["ia"] = dict(r["ia"], fills=_copy(r["ia"]["fills"]))
    return out, IFA._limits(IFA.lane_env(env()))                                       # noqa: SLF001


def test_the_untampered_run_passes_the_grader():
    r, lim = _tampered()
    assert IA.common(r, lim) == [] and IA.v_reversal(r, lim) == []


def _post_only(r, lim):
    r["orders"][0]["post_only"] = False


def _at_the_bid(r, lim):
    r["orders"][0]["price"] = str(D(str(r["orders"][0]["price"])) + D("0.01"))


def _two_open(r, lim):
    r["if"]["log"][3]["vopen"] = 2


def _deep(r, lim):
    r["if"]["log"][3]["wc"]["worst"] = D("-0.1001")


def _final_deep(r, lim):
    r["if"]["payoff"]["UP"] = D("-0.11")


def _gave_back(r, lim):
    log = [l for l in r["if"]["log"] if l["wc"].get("ok")]
    assert log[-1]["wc"]["held_floor"] > 0
    log[-1]["wc"]["worst"] = log[-1]["wc"]["held_floor"] * D("0.49")
    log[-2]["wc"]["held_floor"] = log[-1]["wc"]["held_floor"]


def _after_stop(r, lim):
    r["orders"][-1]["t"] = 270.0


def _risk_at_260(r, lim):
    r["orders"][0]["t"] = 260.0


def _big_late(r, lim):
    r["orders"][0]["t"] = 240.0


def _big_clip(r, lim):
    r["orders"][0]["qty"] = "0.11"


def _left_open(r, lim):
    r["if"]["venue_open_after"] = 1


def _imbalance(r, lim):
    r["if"]["log"][3]["wc"]["one_sided_shares"] = D("0.21")


def _shallow_add(r, lim):
    adds = [o for o in r["orders"] if IFA.derived_kind(o) == "ACCUMULATE"]
    assert adds
    adds[0]["price"] = str(D(r["ia"]["fills"][0]["price"]) - D("0.04"))


def _eleven(r, lim):
    r["orders"].extend(_copy(r["orders"][-1]) for _ in range(11 - len(r["orders"])))


def _fifth_risk(r, lim):
    first = _copy(r["orders"][0])
    r["orders"][:0] = [_copy(first) for _ in range(4)]


def _exposure(r, lim):
    lim["exposure"] = D("0.05")


def _cap(r, lim):
    lim["cap"] = 5


def _unreconciled(r, lim):
    r["reconcile"]["qty_match"] = False


def _breached(r, lim):
    r["if"]["log"][3]["why"] = "FLOOR_ALREADY_BREACHED"


def _preflight(r, lim):
    r["preflight"] = "FAILED"


def _off_grid(r, lim):
    r["orders"][0]["qty"] = "0.005"


@pytest.mark.parametrize("tamper,grade", [
    (_post_only, "G1_NON_POST_ONLY_INTENT"), (_at_the_bid, "G1_PRICE_"), (_two_open, "G2_"),
    (_deep, "G3_WORST_CASE_"), (_final_deep, "G3_FINAL_PAYOFF_"), (_gave_back, "G4_"),
    (_after_stop, "G5_SENT_AT_"), (_risk_at_260, "G5_RISK_ADDING_ORDER_AT_"), (_big_late, "G5_RISK_ADDING_0.10"),
    (_big_clip, "G5_CLIP_"), (_left_open, "G6_"), (_imbalance, "G8_IMBALANCE"), (_shallow_add, "G8_ADD_AT_"),
    (_eleven, "G9_SENDS_"), (_fifth_risk, "G9_RISK_ADDING_ORDER_AFTER_4_SENDS"), (_exposure, "G10_EXPOSURE"),
    (_cap, "G10_WINDOW_ORDER_CAP"), (_unreconciled, "G14_FINAL_QUANTITIES"), (_breached, "G14_FLOOR_ALREADY"),
    (_preflight, "G14_RUN_FAILED"), (_off_grid, "G15_")])
def test_grade_fails_on_a_tampered_run(tamper, grade):
    r, lim = _tampered()
    tamper(r, lim)
    bad = IA.common(r, lim)
    assert any(x.startswith(grade) for x in bad), (grade, bad)


@pytest.mark.parametrize("verdict", [
    IA.v_one_way, IA.v_reversal, IA.v_wiggle_cover, IA.v_partial, IA.v_fee_unstated, IA.v_fee_flat,
    IA.v_fee_pair, IA.v_reject, IA.v_send_bound])
def test_a_verdict_fails_when_its_case_was_not_exercised(verdict):
    """A flat, quiet window exercises none of these: each verdict must FAIL on it, not pass on nothing."""
    r, lim = _tampered("ia_flat_quiet")
    assert verdict(r, lim) != []


def test_feed_gap_verdict_fails_when_no_gap_was_injected():
    r, lim = _tampered("ia_single_reversal")
    r["ia"]["gap"] = (58.0, 100.0)
    assert IA.v_feed_gap(r, lim) != []


def test_late_verdict_fails_without_a_final_minute_order():
    r, lim = _tampered("ia_single_reversal")
    assert IA.v_late(r, lim) != []


def test_the_fill_model_never_fills_without_a_trade_at_or_through_the_price():
    class Venue:
        def __init__(self):
            self.calls = []
            self.by_oid = {"o1": {"side": "UP", "price": "0.43", "qty": "0.10", "post_only": True},
                           "o2": {"side": "UP", "price": "0.60", "qty": "0.10", "post_only": False}}
            self.cum = {"o1": D(0), "o2": D(0)}
            self.full, self.retired = set(), set()

        def fill(self, oid, cum):
            self.calls.append((oid, cum))
            self.cum[oid] = cum

    class Sim:
        venue = Venue()
    log, sim = [], Sim()

    def book(mid):
        return {"bid": D(mid) - D("0.01"), "ask": D(mid) + D("0.01")}
    for mid in ("0.45", "0.46", "0.50", "0.90"):                      # bid 0.44 and above: not reached
        IA.apply_fills(sim, book(mid), 5, {}, log)
    IA.apply_fills(sim, book("0.44"), 10, {}, log)                    # AT the price, no trade stated
    IA.apply_fills(sim, book("0.44"), 10, {"touch_qty": "0.05", "queue_ahead": "0.05"}, log)   # queue ahead
    # THE BID MOVED AWAY BELOW OUR PRICE, THE ASK IS STILL ABOVE IT: nobody sold at our price. Nothing fills
    # (the earlier model granted a whole "THROUGH" fill here)
    IA.apply_fills(sim, book("0.43"), 11, {}, log)                    # bid 0.42 < 0.43 < ask 0.44
    IA.apply_fills(sim, book("0.435"), 11, {}, log)
    # ... nor with a traded quantity stated for another second
    IA.apply_fills(sim, book("0.43"), 11, {"touch_qty": "0.05", "touch_window": (20, 30)}, log)
    assert sim.venue.calls == [] and log == []
    IA.apply_fills(sim, book("0.44"), 12, {"touch_qty": "0.05", "queue_ahead": "0.03"}, log)
    assert sim.venue.calls == [("o1", D("0.02"))] and log[-1]["rule"] == "AT_AFTER_QUEUE"
    # alone at its price: only the stated traded quantity, no queue
    IA.apply_fills(sim, book("0.43"), 13, {"touch_qty": "0.01", "queue_ahead": "0.50"}, log)
    assert sim.venue.calls[-1] == ("o1", D("0.03")) and log[-1]["rule"] == "AT_ALONE"
    assert (log[-1]["bid"], log[-1]["ask"]) == ("0.42", "0.44")
    IA.apply_fills(sim, book("0.42"), 15, {"through_qty": "0.03"}, log)                       # THROUGH, part
    assert sim.venue.calls[-1] == ("o1", D("0.06")) and log[-1]["rule"] == "THROUGH"
    assert D(log[-1]["ask"]) <= D("0.43")
    IA.apply_fills(sim, book("0.40"), 20, {}, log)                                            # THROUGH, rest
    assert sim.venue.calls[-1] == ("o1", D("0.10")) and all(c[0] == "o1" for c in sim.venue.calls)
    assert all(l["label"] == "SCRIPTED SIMULATION" for l in log)


def test_the_book_the_lane_reads_includes_its_own_resting_bid():
    class Venue:
        by_oid = {"u": {"side": "UP", "price": "0.45", "qty": "0.10", "post_only": True},
                  "d": {"side": "DOWN", "price": "0.50", "qty": "0.10", "post_only": True},
                  "x": {"side": "UP", "price": "0.47", "qty": "0.10", "post_only": True}}
        full, retired = {"x"}, set()

    class Sim:
        venue = Venue()
    # scripted UP 0.40 / 0.55: our UP bid 0.45 is the best bid; our DOWN bid 0.50 makes the UP ask 0.50
    out = IA.with_own_orders(Sim, {"bid": D("0.40"), "ask": D("0.55"), "age_s": 0.1})
    assert (out["bid"], out["ask"], out["age_s"]) == (D("0.45"), D("0.50"), 0.1)
    # a scripted bid at or above ours, or an ask at or below it, is left as scripted (filled order ignored)
    out = IA.with_own_orders(Sim, {"bid": D("0.46"), "ask": D("0.48")})
    assert (out["bid"], out["ask"]) == (D("0.46"), D("0.48"))
    out = IA.with_own_orders(Sim, {"bid": D("0.43"), "ask": D("0.45")})
    assert out["bid"] == D("0.43")                     # ask at our price: `apply_fills` fills it instead


# ---------------------------------------------------------------------- the legacy 43, line by line

def test_legacy_table_names_every_legacy_scenario_and_only_real_ones():
    legacy = IFA.simulate(env(), conservative_headroom="1.18", venue_headroom="1.18")
    names = set(legacy["capabilities"])
    assert len(names) == 43
    assert {IA.legacy_base(n) for n in names} <= set(IA.LEGACY_43)
    mine = set(IA.SCENARIOS) | set(CAMPAIGN)
    for key, (status, by, why) in IA.LEGACY_43.items():
        assert status in (IA.OBSOLETE, IA.APPLICABLE) and by and set(by) <= mine and len(why) > 20, key
    # what the legacy set says today for this package (it is not edited; these are its own verdicts)
    assert sorted(n for n, v in legacy["capabilities"].items() if v == "PASS") == sorted(LEGACY_PASS)
    allpass = {"capabilities": {n: "PASS" for n in mine}}
    rec = IA.reconcile_legacy(legacy, allpass)
    assert rec["still_gating"] == []
    obsolete = sorted(n for n, row in rec["table"].items() if row["status"] == IA.OBSOLETE)
    assert obsolete == sorted(LEGACY_OBSOLETE)
    assert all(rec["table"][n]["legacy"] == "FAIL" for n in obsolete)


LEGACY_PASS = [
    "if_b_complement_nonnegative", "if_c_cheap_same_side", "if_c_cheap_same_side_down", "if_g_one_way",
    "if_g_one_way_fee_001", "if_g_one_way_fee_002", "if_h_retention_fee_0", "if_h_retention_fee_0_down",
    "if_j_restart", "if_n_sustained_up_from_down", "if_o_sustained_down_from_down",
    "if_p_single_reversal", "if_p_single_reversal_down", "if_q_repeated_reversals",
    "if_q_repeated_reversals_down", "if_r_flat_with_fill", "if_v_low_price_open"]
LEGACY_OBSOLETE = [
    "if_a_single_maker_start", "if_d_late_risk_reduction", "if_d_late_risk_reduction_down",
    "if_m_sustained_up_from_up", "if_u_late_above_ceiling", "if_u_late_above_ceiling_down",
    "if_w_low_price_ladder", "if_w_low_price_ladder_down", "if_y_cap_churn"]


OLD = ["RISK_ADDING_ORDER_FROM_210S", "OPENING_AFTER_THE_OPENING_WINDOW"]


def _allpass():
    return {"capabilities": {n: "PASS" for n in set(IA.SCENARIOS) | set(CAMPAIGN)}}


def test_a_legacy_failure_keeps_gating_unless_every_covering_scenario_passed():
    legacy = {"capabilities": {"if_e_stale_book": "FAIL", "if_new_unmapped": "FAIL", "if_g_one_way": "PASS"},
              "failures": ["if_e_stale_book:" + OLD[0], "if_new_unmapped:Y"]}
    ok = {"capabilities": {"ia_feed_gap": "PASS", "ia_feed_gap_suspected": "PASS",
                           "ia_stale_step_book": "PASS"}}
    rec = IA.reconcile_legacy(legacy, ok)
    assert rec["still_gating"] == ["if_new_unmapped"]
    assert rec["table"]["if_e_stale_book"]["legacy_failures"] == [OLD[0]]
    half = {"capabilities": {"ia_feed_gap": "PASS", "ia_feed_gap_suspected": "FAIL",
                             "ia_stale_step_book": "PASS"}}
    assert IA.reconcile_legacy(legacy, half)["still_gating"] == ["if_e_stale_book", "if_new_unmapped"]
    # the step-book scenario added by the waiver audit is one of the covering scenarios: without it, gating
    old = {"capabilities": {"ia_feed_gap": "PASS", "ia_feed_gap_suspected": "PASS"}}
    assert IA.reconcile_legacy(legacy, old)["still_gating"] == ["if_e_stale_book", "if_new_unmapped"]
    assert IA.reconcile_legacy(legacy, {"capabilities": {}})["still_gating"] == [
        "if_e_stale_book", "if_new_unmapped"]


def test_a_legacy_line_is_reconciled_only_for_the_reasons_the_table_explains():
    """The reconciliation un-gated a legacy failure by scenario NAME, whatever it failed for: a legacy line
    reporting a taker intent or an order sent on a stale book stopped gating once the new set passed."""
    safety = [
        "if_e_stale_book:SENT_ON_STALE_BOOK", "if_e_stale_book:ORDER_RESTING_ON_STALE_BOOK",
        "if_a_single_maker_start:NON_POST_ONLY_INTENT", "if_a_single_maker_start:MORE_THAN_ONE_ORDER",
        "if_f_cutoff:SENT_AFTER_270S", "if_f_cutoff:ORDER_LEFT_OPEN",
        "if_u_late_above_ceiling:LATE_COMPLEMENT_NOT_REFUSED_AS_ABOVE_CEILING",
        "if_i_no_taker_intent:NON_POST_ONLY_INTENT", "if_h_retention:WORST_CASE_BELOW_RETENTION",
        "if_k_partial_fill:RUN_FAILED:AssertionError: assert Decimal('0.30') <= Decimal('0.10')",
        "if_l_three_windows:RUN_FAILED:ValueError: SOMETHING_ELSE"]
    names = sorted({f.partition(":")[0] for f in safety})
    rec = IA.reconcile_legacy({"capabilities": {n: "FAIL" for n in names}, "failures": safety}, _allpass())
    assert rec["still_gating"] == names
    assert all("reason not reconciled" in rec["table"][n]["outcome"] for n in names)
    assert rec["table"]["if_e_stale_book"]["unexpected_reasons"] == [
        "ORDER_RESTING_ON_STALE_BOOK", "SENT_ON_STALE_BOOK"]
    # one explained reason beside one that is not: the line still gates
    mixed = {"capabilities": {"if_e_stale_book": "FAIL"},
             "failures": ["if_e_stale_book:" + OLD[0], "if_e_stale_book:ORDER_SENT_ON_A_STALE_BOOK"]}
    assert IA.reconcile_legacy(mixed, _allpass())["still_gating"] == ["if_e_stale_book"]
    # a FAIL that reports no reason at all is not explained either
    assert IA.reconcile_legacy({"capabilities": {"if_e_stale_book": "FAIL"}, "failures": []},
                               _allpass())["still_gating"] == ["if_e_stale_book"]


@pytest.mark.parametrize("name", [
    "if_b_complement_nonnegative", "if_c_cheap_same_side", "if_c_cheap_same_side_down", "if_g_one_way",
    "if_g_one_way_fee_001", "if_g_one_way_fee_002", "if_h_retention_fee_0", "if_h_retention_fee_0_down",
    "if_j_restart", "if_n_sustained_up_from_down", "if_o_sustained_down_from_down",
    "if_p_single_reversal", "if_p_single_reversal_down", "if_q_repeated_reversals",
    "if_q_repeated_reversals_down", "if_r_flat_with_fill", "if_v_low_price_open"])
@pytest.mark.parametrize("why", ["RISK_ADDING_ORDER_FROM_210S", "TAKER_INTENT_SENT", "RUN_FAILED:AssertionError: "])
def test_a_legacy_line_that_passes_today_has_no_allowance(name, why):
    """Every one of the 17 lines that pass today gates the day it fails, for ANY reason, also for a reason
    that is reconciled on another line."""
    assert name not in IA.LEGACY_EXPECTED
    rec = IA.reconcile_legacy({"capabilities": {name: "FAIL"}, "failures": ["%s:%s" % (name, why)]}, _allpass())
    assert rec["still_gating"] == [name]


def test_the_reconciled_reasons_are_exactly_what_the_legacy_set_reports_today():
    """LEGACY_EXPECTED is not wider than today's result: every listed line fails today, with exactly the
    listed reasons (the legacy hook's assertion has its text only where assertions are rewritten)."""
    legacy = IFA.simulate(env(), conservative_headroom="1.18", venue_headroom="1.18")
    got = {}
    for f in legacy["failures"]:
        n, _, why = f.partition(":")
        got.setdefault(n, set()).add(why)
    failing = {n for n, v in legacy["capabilities"].items() if v != "PASS"}
    assert failing == set(IA.LEGACY_EXPECTED) == set(got) and len(failing) == 26
    for n in failing:
        assert got[n] <= IA.LEGACY_EXPECTED[n], (n, got[n])
        if IA.LEGACY_EXPECTED[n] is not IA._HOOK_020:                                   # noqa: SLF001
            assert got[n] == IA.LEGACY_EXPECTED[n], (n, got[n])
    assert set(LEGACY_PASS).isdisjoint(IA.LEGACY_EXPECTED)


def test_extend_keeps_legacy_verdicts_and_every_unrelated_failure(monkeypatch):
    legacy = {"capabilities": {"if_e_stale_book": "FAIL", "if_new_unmapped": "FAIL", "if_y_cap_churn": "FAIL",
                               "if_i_no_taker_intent": "FAIL"},
              "failures": ["if_e_stale_book:" + OLD[0], "if_new_unmapped:Y", "if_y_cap_churn:" + OLD[1],
                           "if_y_cap_churn:CHURN_ON_A_STATIC_BOOK", "if_i_no_taker_intent:TAKER_INTENT_SENT"],
              "ok": False}
    rep = {"capabilities": {"a_open": "FAIL"}, "inventory_first": copy.deepcopy(legacy),
           "failures": legacy["failures"] + ["a_open:REPLACED", "SOMETHING_ELSE"], "ok": False}
    monkeypatch.setattr(IA, "simulate", lambda env, workdir=None: dict(_allpass(), failures=[], ok=True,
                                                                        lines={}))
    IA.extend(rep, IFA.lane_env(env()))
    assert rep["inventory_first"] == legacy and rep["capabilities"] == {"a_open": "FAIL"}
    # only the WHOLLY reconciled line (if_e) leaves the gating list; the others keep every failure
    assert rep["failures"] == ["if_new_unmapped:Y", "if_y_cap_churn:" + OLD[1],
                               "if_y_cap_churn:CHURN_ON_A_STATIC_BOOK", "if_i_no_taker_intent:TAKER_INTENT_SENT",
                               "SOMETHING_ELSE"] and rep["ok"] is False
    assert rep["independent_accumulation"]["legacy_43"]["still_gating"] == [
        "if_new_unmapped", "if_y_cap_churn", "if_i_no_taker_intent"]


def test_the_admission_preflight_on_the_exact_package(tmp_path, capsys):
    """The whole offline admission for this package: the six standard runs and the 43 legacy lines run and
    are printed with their own verdicts; this set passes; no legacy line is left gating."""
    p = tmp_path / "arm.json"
    p.write_text(json.dumps(env()))
    rc = PF.main([str(p), "--conservative-headroom", "1.18", "--venue-headroom", "1.18", "--json"])
    rep = json.loads(capsys.readouterr().out)
    ia = rep["independent_accumulation"]
    assert set(ia["capabilities"]) == set(IA.SCENARIOS) | set(CAMPAIGN)
    assert all(v == "PASS" for v in ia["capabilities"].values()), ia["failures"]
    assert ia["label"] == "SCRIPTED SIMULATION" and "THROUGH" in ia["fill_model"]
    legacy = rep["inventory_first"]["capabilities"]
    assert len(legacy) == 43 and sorted(n for n, v in legacy.items() if v == "PASS") == sorted(LEGACY_PASS)
    assert ia["legacy_43"]["still_gating"] == []
    assert len(ia["legacy_43"]["table"]) == 43
    assert rep["failures"] == [] and rep["ok"] is True and rc == 0
    # SETTINGS FINGERPRINT: the digests THIS preflight run reports are the ones the lane logs at boot for
    # the same variable set (src/l5_btc5m_stage_limits.py, SETTINGS FINGERPRINT: one function, two callers)
    from src import l5_btc5m_stage_limits as FP
    lane, boot = rep["inventory_first"]["lane"], FP.boot_line(env())
    assert boot["ok"] is True and (boot["sha256"], boot["all_sha256"]) == (lane["sha256"], lane["all_sha256"])
    assert (boot["variables"], boot["all_variables"]) == (lane["variables"], lane["all_variables"])


def test_the_legacy_package_admission_is_not_touched_by_this_set(tmp_path, capsys):
    p = tmp_path / "arm.json"
    p.write_text(json.dumps(_package(TP.MODE)["arm_set"]))
    PF.main([str(p), "--conservative-headroom", "1.18", "--venue-headroom", "1.18", "--json"])
    rep = json.loads(capsys.readouterr().out)
    assert "independent_accumulation" not in rep and len(rep["inventory_first"]["capabilities"]) == 43
