"""Inventory-first: the owner's decisions of 25 Dec, as tests (offline; SCRIPTED SIMULATION throughout).

  1. ADMISSION   the standard capability lines, which presuppose a two-sided opening, a taker or an
                 add / complement while both sides are held, are REPLACED by gating scenarios of the mode's own set; nothing
                 safety-related is waived: `_common` is a set of hard limits that FAILS when violated.
  2. SEND CAP    L5_BTC5M_MAX_ORDERS_PER_WINDOW counts every order of the window and refuses only an
                 order that ADDS risk: risk-adding sends stop at the cap, a floor-improving complement
                 is still sent after it. The mode's package always carries the cap (default 4).
  3. CONFIG      SIMUL_OPEN and TAKER_SLIPPAGE_TICKS are refused by name by the lane check and by the
                 package tool alike; retention is the mode's 0.5; dynamic sizing ON or OFF sends the
                 same orders; the dollar bound holds at very low prices.

Nothing here is a trading result. The scripted venue, books, fills and settlement are test doubles.
"""
import contextlib
import copy
import io
import json
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_admission_preflight as PRE
from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_execution as X
from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_admission_check as A
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_package_inventory_first as TP

UP, DOWN = "UP", "DOWN"
CAP = X.WINDOW_ORDER_CAP_ENV
#: the owner's categories (25 Dec) -> the gating scenarios that cover each
OWNER_CATEGORIES = {
    "sustained movement in either direction": (
        "if_g_one_way", "if_g_one_way_fee_001", "if_g_one_way_fee_002", "if_m_sustained_up_from_up",
        "if_n_sustained_up_from_down", "if_o_sustained_down_from_down"),
    "single and repeated reversals": ("if_p_single_reversal", "if_p_single_reversal_down",
                                      "if_q_repeated_reversals", "if_q_repeated_reversals_down"),
    "flat markets": ("if_a_single_maker_start", "if_r_flat_with_fill"),
    "partial fills and stranded inventory": (
        "if_k_partial_fill", "if_k_partial_fill_down", "if_s_partial_cancel_stranded",
        "if_s_partial_cancel_stranded_down", "if_t_partial_reprice", "if_g_one_way"),
    "late-window rebalancing": ("if_d_late_risk_reduction", "if_d_late_risk_reduction_down",
                                "if_u_late_above_ceiling", "if_u_late_above_ceiling_down", "if_f_cutoff"),
    "fee-inclusive profit retention": (
        "if_h_retention_fee_0", "if_h_retention", "if_h_retention_fee_002", "if_h_retention_fee_0_down",
        "if_h_retention_down", "if_h_retention_fee_002_down", "if_h_dust_fill_fee_001",
        "if_h_dust_fill_fee_002"),
    "exposure limits": ("if_w_low_price_ladder", "if_w_low_price_ladder_down", "if_v_low_price_open",
                        "if_l_three_windows"),
    "send cap": ("if_x_send_cap", "if_y_cap_churn"),
}
#: every category that can be opened on either side gates on a DOWN-opened run as well as an UP-opened one
BOTH_SIDES = ("if_c_cheap_same_side", "if_d_late_risk_reduction", "if_h_retention", "if_h_retention_fee_0",
              "if_h_retention_fee_002", "if_k_partial_fill", "if_p_single_reversal", "if_q_repeated_reversals",
              "if_s_partial_cancel_stranded", "if_u_late_above_ceiling", "if_w_low_price_ladder")


def _package(args):
    P.set_stage(None)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            rc = P.main(list(args))
    finally:
        P.set_stage(None)
    assert rc == 0
    return json.loads(buf.getvalue())


@pytest.fixture(scope="module")
def mode():
    return _package(TP.MODE)


@pytest.fixture(scope="module")
def report(mode, tmp_path_factory):
    """ONE admission run of the mode's own package (six standard runs + the mode's set)."""
    env = IFA.lane_env(mode["arm_set"])
    wd = tmp_path_factory.mktemp("adm")
    rep = A.simulate_admission(env, conservative_headroom="0.7604", workdir=str(wd / "six"))
    IFA.extend(rep, env, conservative_headroom="0.7604", workdir=str(wd / "set"))
    return rep


def _preflight_text(monkeypatch, tmp_path, lane, rep):
    """The preflight's own printing of `rep` (the simulation is not run again)."""
    p = tmp_path / "lane.json"
    p.write_text(json.dumps(lane))
    monkeypatch.setattr(A, "simulate_admission", lambda *a, **k: copy.copy(rep))
    monkeypatch.setattr(IFA, "extend", lambda rep_, *a, **k: rep_)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = PRE.main([str(p), "--conservative-headroom", "0.7604"])
    return rc, buf.getvalue().splitlines()


# ============================================================================ 1. admission
def test_the_preflight_prints_what_lane_it_admitted(report, mode, monkeypatch, tmp_path):
    """A PASS line is tied to the variables simulated and the limits judged: a sha256 of their canonical
    JSON, and one over every variable handed in."""
    env = IFA.lane_env(mode["arm_set"])
    dg = report["inventory_first"]["lane"]
    assert dg == IFA.lane_digest(mode["arm_set"]) == IFA.lane_digest(env)
    assert len(dg["sha256"]) == len(dg["all_sha256"]) == 64 and dg["sha256"] != dg["all_sha256"]
    assert dg["limits"] == {"unmatched": "0.40", "window_loss": "0.50", "side": "1.00", "exposure": "1.00",
                            "cap": "4", "campaign": "0.50"}
    assert dg["variables"] < dg["all_variables"] == len(env)
    rc, lines = _preflight_text(monkeypatch, tmp_path, mode["arm_set"], report)
    one = [l for l in lines if l.startswith("INVENTORY_FIRST_LANE_SHA256=")]
    assert rc == 0 and len(one) == 1 and one[0].split("=", 1)[1].split()[0] == dg["sha256"]
    assert "campaign=0.50 cap=4 exposure=1.00 side=1.00 unmatched=0.40 window_loss=0.50" in one[0]
    assert [l for l in lines if l.startswith("INVENTORY_FIRST_LANE_ALL_SHA256=" + dg["all_sha256"])]
    #: a variable the simulation takes, a judged limit, and a document each move the digest they belong to
    for key, value, moves_sim in (("L5_BTC5M_KEEP_VALID_RESTING", "2", True), (CAP, "3", True),
                                  ("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD", "0.30", True),
                                  ("L5_DEPLOYMENT_ID", "another", False)):
        other = IFA.lane_digest(dict(env, **{key: value}))
        assert (other["sha256"] != dg["sha256"]) is moves_sim, key
        assert other["all_sha256"] != dg["all_sha256"], key


def test_the_preflight_reads_a_package_document_and_the_standing_service_variables(mode, tmp_path, capsys):
    """The exact set to be staged: the package tool's output as it is, with the service's standing variables
    underneath (the package's value wins)."""
    pkg = tmp_path / "package.json"
    pkg.write_text(json.dumps(mode))
    svc = tmp_path / "service.json"
    svc.write_text(json.dumps({"L5_BTC5M_KEEP_VALID_RESTING": "1", CAP: "9", "L5_STANDING_ONLY": "x"}))
    assert PRE._load(str(pkg)) == {k: str(v) for k, v in mode["arm_set"].items()}       # noqa: SLF001
    merged = PRE._load(str(pkg), str(svc))                                              # noqa: SLF001
    assert merged[CAP] == "4" and merged["L5_STANDING_ONLY"] == "x"
    assert merged["L5_BTC5M_KEEP_VALID_RESTING"] == "1" and merged[IF.ENV] == "ON"
    #: a flat file is read exactly as before; the new forms are for this selector only
    flat = tmp_path / "flat.json"
    flat.write_text(json.dumps({"A": 1, "B": None}))
    assert PRE._load(str(flat)) == A.load_lane(str(flat)) == {"A": "1", "B": ""}        # noqa: SLF001
    with pytest.raises(ValueError):
        PRE._load(str(flat), str(svc))                                                  # noqa: SLF001
    assert PRE.main([str(flat), "--conservative-headroom", "0.7604", "--service-vars", str(svc)]) == 2
    capsys.readouterr()


def test_a_lane_the_mode_refuses_fails_the_admission_by_name(report, mode, monkeypatch):
    """The set handed in is put to the mode's own arming check: a standing variable it refuses (here a taker
    number left at 0, and a cap of 5) fails the admission with that name, whatever the scenarios did."""
    res = {k: v for k, v in report["inventory_first"].items() if k != "runs"}
    monkeypatch.setattr(IFA, "simulate", lambda *a, **k: copy.deepcopy(dict(res, failures=[])))
    for extra, name in (({"L5_BTC5M_TAKER_SLIPPAGE_TICKS": "0"}, "NOT_HONOURED:L5_BTC5M_TAKER_SLIPPAGE_TICKS"),
                        ({CAP: "5"}, "WINDOW_ORDER_CAP_NOT_1_TO_4"),
                        ({"L5_LIVE_AUTH_MAX_COMPLETE": "6"}, "L5_LIVE_AUTH_MAX_COMPLETE_BELOW_162")):
        rep = {"failures": [], "capabilities": {}, "runs": {}}
        IFA.extend(rep, dict(mode["arm_set"], **extra), conservative_headroom="0.7604")
        assert rep["failures"] == ["LANE_REFUSED_BY_THE_MODE:" + X.INVENTORY_FIRST_INVALID + ":" + name]
        assert not rep["ok"]
    rep = {"failures": [], "capabilities": {}, "runs": {}}
    IFA.extend(rep, mode["arm_set"], conservative_headroom="0.7604")
    assert rep["ok"] and rep["inventory_first"]["lane"]["sha256"] == report["inventory_first"]["lane"]["sha256"]


def test_the_mode_package_is_admitted_and_every_replacement_is_named(report, mode, monkeypatch, tmp_path):
    fi = report["inventory_first"]
    assert report["ok"] and fi["ok"] and not report["failures"], report["failures"]
    assert set(fi["replaces"]) == set(A.CAPS)
    for cap, row in fi["replaces"].items():
        assert row["verdict"] == "PASS" and row["why"] and row["replaced_by"]
        assert all(fi["capabilities"][s] == "PASS" for s in row["replaced_by"])
        assert report["capabilities"][cap] == "REPLACED"
    rc, lines = _preflight_text(monkeypatch, tmp_path, mode["arm_set"], report)
    assert rc == 0 and lines[-1] == "ADMISSION_PREFLIGHT=PASS"
    assert not [l for l in lines if "NOT GATING" in l or " FAIL" in l]
    six = {l.split()[0]: l for l in lines if l.split() and l.split()[0] in A.CAPS}
    assert set(six) == set(A.CAPS)
    for cap, row in fi["replaces"].items():
        assert "REPLACED by %s: %s" % ("+".join(row["replaced_by"]), row["why"]) in six[cap]
    assert any(l.startswith("SIMULATED_STRANDED_RECOVERY_FILL=NOT_APPLICABLE") for l in lines)
    mine = [l for l in lines if l.strip().startswith("if_")]
    assert len(mine) == len(fi["capabilities"]) == 43
    assert all(l.rstrip().endswith("[SCRIPTED SIMULATION]") and " sends=" in l and " cancels=" in l
               and " fills=" in l and " payoff=UP:" in l and " worst=" in l for l in mine)


def test_every_owner_category_has_gating_scenarios_that_passed(report):
    caps = report["inventory_first"]["capabilities"]
    for what, names in OWNER_CATEGORIES.items():
        assert all(caps.get(n) == "PASS" for n in names), what
    covered = {n for names in OWNER_CATEGORIES.values() for n in names}
    assert {n for by, _why in IFA.REPLACES.values() for n in by} <= set(caps)
    #: the rest of the set: opening / complement / accumulation mechanics, stale book, no taker, restart
    assert set(caps) - covered == {"if_b_complement_nonnegative", "if_c_cheap_same_side",
                                   "if_c_cheap_same_side_down", "if_e_stale_book", "if_i_no_taker_intent",
                                   "if_j_restart", "if_z_venue_terms"}


def test_every_two_sided_category_gates_from_an_up_and_from_a_down_opening(report):
    fi = report["inventory_first"]
    replaced = {n for by, _why in IFA.REPLACES.values() for n in by}
    for name in BOTH_SIDES:
        up, down = fi["runs"][name], fi["runs"][name + "_down"]
        assert (up["if"]["sides"][0], down["if"]["sides"][0]) == (UP, DOWN), name
        assert fi["capabilities"][name] == fi["capabilities"][name + "_down"] == "PASS", name
        assert up["if"]["fills"] and down["if"]["fills"], name
        if name in replaced:
            assert name + "_down" in replaced, name


def test_a_reversal_line_needs_a_complement_after_the_reversal(report):
    """Was: `fills >= 1 and sent >= 2`, satisfied before the reversal. Now a complement must be SENT after
    it; for the single reversal it must also fill and raise the worst settlement."""
    fi = report["inventory_first"]
    for name, rev in (("if_p_single_reversal", 120.0), ("if_p_single_reversal_down", 120.0),
                      ("if_q_repeated_reversals", 60.0), ("if_q_repeated_reversals_down", 60.0)):
        r = fi["runs"][name]
        comp = [l for l in r["if"]["log"] if l["sent"] and l["kind"] == "IMPROVE_FLOOR"]
        assert comp and comp[0]["t"] >= rev, name
        assert IFA.v_reversals(r, LIM, rev, "single" in name) == []
        #: the run as the OLD verdict accepted it: the same orders with no complement after the reversal
        old = _lite(r)
        for l in old["if"]["log"]:
            if l["kind"] == "IMPROVE_FLOOR":
                l["sent"] = 0
        assert old["if"]["fills"] >= 1 and old["sent"] >= 2
        assert IFA.v_reversals(old, LIM, rev, False) == ["NO_COMPLEMENT_SENT_AFTER_THE_REVERSAL_AT_%s" % rev]
    r = _lite(fi["runs"]["if_p_single_reversal"])
    r["if"]["qty"] = dict(r["if"]["qty"], DOWN=D("0"))
    assert "COMPLEMENT_AFTER_THE_REVERSAL_NEVER_FILLED" in IFA.v_reversals(r, LIM, 120.0, True)
    r = _lite(fi["runs"]["if_p_single_reversal"])
    r["if"]["payoff"] = {UP: D("-0.39"), DOWN: D("-0.39")}
    assert "WORST_CASE_NOT_IMPROVED_AFTER_THE_REVERSAL" in IFA.v_reversals(r, LIM, 120.0, True)


def test_the_kind_of_every_order_is_derived_from_the_inventory_not_reported(report):
    fi = report["inventory_first"]
    seen = set()
    for name, r in fi["runs"].items():
        for l in r["if"]["log"]:
            if l["sent"]:
                o = next(x for x in r["orders"] if x["t"] == l["t"])
                assert IFA.derived_kind(o) == l["kind"], name
                seen.add(l["kind"])
    assert seen == {"START", "ACCUMULATE", "IMPROVE_FLOOR"}
    #: a risk-adding order reported as a complement (which the cap and the 210 s rule would then not count)
    r = _lite(fi["runs"]["if_c_cheap_same_side"])
    assert IFA._common(r, LIM) == []                                                # noqa: SLF001
    next(l for l in r["if"]["log"] if l["kind"] == "ACCUMULATE")["kind"] = "IMPROVE_FLOOR"
    bad = IFA._common(r, LIM)                                                       # noqa: SLF001
    assert [b for b in bad if b.startswith("ORDER_KIND_IMPROVE_FLOOR_AT_")
            and b.endswith("IS_NOT_WHAT_THE_INVENTORY_SAYS_ACCUMULATE")], bad


def test_the_set_fails_on_a_cap_above_4(report):
    r = report["inventory_first"]["runs"]["if_a_single_maker_start"]
    assert IFA._common(r, LIM) == []                                                # noqa: SLF001
    assert IFA._common(r, dict(LIM, cap=5)) == ["WINDOW_ORDER_CAP_5_ABOVE_4"]       # noqa: SLF001
    assert IFA._common(r, dict(LIM, cap=None)) == ["NO_WINDOW_ORDER_CAP_IN_LANE"]   # noqa: SLF001


def test_the_three_window_run_reaches_the_room_check(report):
    """Was: windows 2 and 3 each sent one order that never filled, so 'a window may not lose more than the
    room it started with' was never reached. Now both fill and settle a loss inside their room."""
    ln = report["inventory_first"]["lines"]["if_l_three_windows"]
    assert ln["settled_per_window"] == ["-0.3850", "-0.0500", "-0.0500"]
    room = [D(x) for x in ln["room_at_start"]]
    assert room == [D("0.50"), D("0.1150"), D("0.0650")]
    assert all(-D(x) <= r_ for x, r_ in zip(ln["settled_per_window"], room))
    assert D(ln["campaign_settled"]) == D("-0.4850") and D(ln["campaign_stop"]) == D("0.50")
    assert ln["fills"] == 4 and ln["sends_per_window"] == [3, 1, 1]


def test_a_dust_fill_of_a_complement_with_the_whole_commission_keeps_retention(report):
    fi = report["inventory_first"]
    for name, fee in (("if_h_dust_fill_fee_001", D("0.01")), ("if_h_dust_fill_fee_002", D("0.02"))):
        r = fi["runs"][name]
        assert r["if"]["partial_done"] == D("0.01") and D(r["if"]["dust_peak_before"]) > 0
        peak = D(fi["lines"][name]["peak_held_floor"])
        assert min(r["if"]["payoff"].values()) >= peak / 2 > 0, name
        assert all(l["why"] != "FLOOR_ALREADY_BREACHED" for l in r["if"]["log"])
        #: the commission was charged on the 0.01 fill: the venue's fee is on that order's row
        assert float(r["if"]["qty"][DOWN]) % 0.5 != 0 or r["if"]["fills"] >= 4


def test_the_venue_terms_path_runs_with_the_fallback_on(report):
    r = report["inventory_first"]["runs"]["if_z_venue_terms"]
    assert [o["qty"] for o in r["orders"]][-1] == "0.01"
    assert not [x for l in r["if"]["log"] for x in l["refused"] if "VENUE" in x]
    assert IFA.v_venue_terms(r, LIM) == []
    #: the same path with the fallback ON and a book that states NO terms: the 0.01 order is refused
    #: (this is what the standing lane's scripted runs did, and why the path above was added)
    src = __import__("inspect").getsource(IFA.simulate)
    assert '("if_z_venue_terms", terms(plateau(P_G)), {"settle": "0", "env": {FIRST_RUNG_ENV: "ON"}}' in src


def test_a_replaced_line_fails_when_one_of_its_scenarios_fails(report, mode, monkeypatch):
    """REPLACED is not waived: a failing replacement fails the capability line and the report."""
    env = IFA.lane_env(mode["arm_set"])
    res = copy.deepcopy({k: v for k, v in report["inventory_first"].items() if k != "runs"})
    res["capabilities"]["if_n_sustained_up_from_down"] = "FAIL"
    res["failures"] = ["if_n_sustained_up_from_down:ONE_SIDED_LOSS_0.41_OUTSIDE_LIMITS"]
    monkeypatch.setattr(IFA, "simulate", lambda *a, **k: res)
    rep = {"capabilities": {c: "FAIL" for c in A.CAPS}, "failures": list(IFA.REPLACES), "runs": {}}
    IFA.extend(rep, env, conservative_headroom="0.7604")
    assert rep["ok"] is False
    assert rep["inventory_first"]["replaces"]["b_stranded_recovery"]["verdict"] == "FAIL"
    assert rep["inventory_first"]["replaces"]["a_open"]["verdict"] == "PASS"
    #: and a standard failure that is NOT replaced still fails (nothing else is dropped)
    res["capabilities"]["if_n_sustained_up_from_down"], res["failures"] = "PASS", []
    for kept in ("SHARED_RESERVATION_REFUSALS", "SEED_ORDER_NOT_POST_ONLY",
                 "CAMPAIGN_CAP_EXCEEDS_CONSERVATIVE_HEADROOM", "RUN_FAILED:oscillating:x"):
        rep = {"capabilities": {c: "FAIL" for c in A.CAPS}, "failures": list(IFA.REPLACES) + [kept],
               "runs": {}}
        IFA.extend(rep, env, conservative_headroom="0.7604")
        assert rep["failures"] == [kept] and rep["ok"] is False
    #: added for this selector: a standard run whose own worst case passes the window-loss limit
    rep = {"capabilities": {}, "failures": [], "runs": {"oscillating": {"peak_worst_case_loss_usd": "0.51"}}}
    IFA.extend(rep, env, conservative_headroom="0.7604")
    assert rep["failures"] == ["STANDARD_RUN_WORST_CASE_ABOVE_WINDOW_LOSS:oscillating"]


LIM = {"unmatched": D("0.40"), "window_loss": D("0.50"), "side": D("1.00"), "exposure": D("1.00"), "cap": 4,
       "campaign": D("0.50")}


def _clean_run():
    wc = {"ok": True, "held_floor": D("0"), "total": D("0.245"), "side": D("0.245"), "worst": D("-0.245"),
          "one_sided_shares": D("0")}
    step = {"t": 0.0, "sent": 1, "vopen": 1, "lopen": 1, "why": None, "kind": "START", "floor": "0",
            "wc": wc, "refused": [], "skipped": {}, "reserved_floor": None}
    return {"preflight": "PASSED", "sent": 1, "refusals": {}, "reconcile": {"qty_match": True},
            "orders": [{"t": 0.0, "side": UP, "price": "0.49", "qty": "0.50", "post_only": True,
                        "inv_before": {UP: "0", DOWN: "0"}}],
            "if": {"intents": [True], "log": [step], "open_after": 0, "venue_open_after": 0,
                   "payoff": {UP: D("0"), DOWN: D("0")}}}


def _lite(r):
    """A copy of a run's judged record (the run itself holds the simulated venue)."""
    out = {k: copy.deepcopy(v) for k, v in r.items() if k in (
        "preflight", "sent", "refusals", "reconcile", "orders", "error", "preflight_failed")}
    out["if"] = {k: copy.deepcopy(v) for k, v in r["if"].items() if k != "state"}
    return out


def _step(r, **over):
    s = copy.deepcopy(r["if"]["log"][0])
    wc = over.pop("wc", {})
    s.update(over)
    s["wc"].update(wc)
    r["if"]["log"].append(s)
    return r


@pytest.mark.parametrize("name,mutate,expect", [
    ("preflight", lambda r: r.update(preflight="FAILED"), "RUN_FAILED"),
    ("error", lambda r: r.update(error="boom"), "RUN_FAILED"),
    ("taker intent", lambda r: r["if"].update(intents=[True, False]), "NON_POST_ONLY_INTENT"),
    ("taker order", lambda r: r["orders"][0].update(post_only=False), "NON_POST_ONLY_INTENT"),
    ("two at the venue", lambda r: _step(r, vopen=2), "MORE_THAN_ONE_ORDER"),
    ("two in the ledger", lambda r: _step(r, lopen=2), "MORE_THAN_ONE_ORDER"),
    ("sent at 270", lambda r: r["orders"].append(dict(r["orders"][0], t=270.0)), "SENT_AFTER_270S"),
    ("add at 210", lambda r: _step(r, t=210.0, kind="ACCUMULATE"), "RISK_ADDING_ORDER_FROM_210S"),
    ("opening at 90", lambda r: _step(r, t=90.0), "OPENING_AFTER_THE_OPENING_WINDOW"),
    ("left open", lambda r: r["if"].update(open_after=1), "ORDER_LEFT_OPEN"),
    ("left open at the venue", lambda r: r["if"].update(venue_open_after=1), "ORDER_LEFT_OPEN"),
    ("unreadable", lambda r: _step(r, wc={"ok": False}), "LEDGER_STATE_UNREADABLE_AFTER_A_STEP"),
    ("not reconciled", lambda r: r.update(reconcile={"qty_match": False}),
     "FINAL_QUANTITIES_NOT_RECONCILED"),
    ("exposure", lambda r: _step(r, sent=0, wc={"total": D("1.01")}), "EXPOSURE_1.01_ABOVE_LIMIT"),
    ("side", lambda r: _step(r, sent=0, wc={"side": D("1.01")}), "SIDE_1.01_ABOVE_LIMIT"),
    ("unmatched", lambda r: _step(r, sent=0, wc={"worst": D("-0.41")}),
     "WORST_CASE_-0.41_BELOW_UNMATCHED_LIMIT"),
    ("window loss", lambda r: r["if"].update(payoff={UP: D("0.2"), DOWN: D("-0.51")}),
     "WORST_CASE_BELOW_WINDOW_LOSS"),
    ("retention", lambda r: _step(_step(r, sent=0, wc={"held_floor": D("0.04"), "worst": D("0.04")}),
                                  wc={"worst": D("0.019")}), "BELOW_HALF_OF_HELD_FLOOR_0.04"),
    ("cap", lambda r: [_step(r, kind="ACCUMULATE", t=10.0) for _ in range(4)],
     "RISK_ADDING_SENDS_5_ABOVE_CAP_4"),
    ("unknown kind", lambda r: _step(r, kind="TAKER_OPEN_COMPLETE"), "ORDER_OF_UNKNOWN_KIND"),
    ("an add reported as an opening", lambda r: r["orders"][0].update(inv_before={UP: "0.50", DOWN: "0"}),
     "ORDER_KIND_START_AT_0.0_IS_NOT_WHAT_THE_INVENTORY_SAYS_ACCUMULATE"),
    ("an add reported as a complement", lambda r: (r["orders"][0].update(inv_before={UP: "0.5", DOWN: "0.5"}),
                                                   r["if"]["log"][0].update(kind="IMPROVE_FLOOR")),
     "ORDER_KIND_IMPROVE_FLOOR_AT_0.0_IS_NOT_WHAT_THE_INVENTORY_SAYS_ACCUMULATE"),
    ("a sent order with no record", lambda r: _step(r, t=20.0, kind="ACCUMULATE"),
     "ORDER_KIND_ACCUMULATE_AT_20.0_IS_NOT_WHAT_THE_INVENTORY_SAYS_None"),
    ("breach", lambda r: _step(r, sent=0, why="FLOOR_ALREADY_BREACHED"), "FLOOR_ALREADY_BREACHED"),
    ("reservation", lambda r: r.update(refusals={"SHARED_RESERVATION:X": 1}), "SHARED_RESERVATION_REFUSAL"),
])
def test_the_hard_limits_fail_when_violated(name, mutate, expect):
    assert IFA._common(_clean_run(), LIM) == []                             # noqa: SLF001
    r = _clean_run()
    mutate(r)
    bad = IFA._common(r, LIM)                                               # noqa: SLF001
    assert any(expect in b for b in bad), (name, bad)


def test_retention_at_exactly_half_passes_and_a_lane_without_cap_or_exposure_fails():
    r = _step(_step(_clean_run(), sent=0, wc={"held_floor": D("0.04"), "worst": D("0.04")}),
              kind="ACCUMULATE", t=20.0, wc={"worst": D("0.02")})
    r["orders"].append(dict(r["orders"][0], t=20.0, inv_before={UP: "0.50", DOWN: "0"}))
    assert IFA._common(r, LIM) == []                                        # noqa: SLF001
    assert "NO_WINDOW_ORDER_CAP_IN_LANE" in IFA._common(_clean_run(), dict(LIM, cap=None))   # noqa: SLF001
    assert "NO_EXPOSURE_LIMIT_IN_LANE" in IFA._common(_clean_run(), dict(LIM, exposure=None))  # noqa: SLF001


def test_the_limits_judged_are_the_packages_own(mode):
    lim = IFA._limits(mode["arm_set"])                                      # noqa: SLF001
    assert lim == {"unmatched": D("0.40"), "window_loss": D("0.50"), "side": D("1.00"),
                   "exposure": D("1.00"), "cap": 4, "campaign": D("0.50")}
    assert IFA._limits({k: v for k, v in mode["arm_set"].items() if k != CAP})["cap"] is None   # noqa: SLF001


def test_scripted_outcomes_stay_inside_every_limit(report):
    """The whole set at the package's settings: worst case of everything outstanding, after every step."""
    fi = report["inventory_first"]
    for name, r in fi["runs"].items():
        steps = [l["wc"] for l in r["if"]["log"]]
        assert all(w["ok"] for w in steps), name
        assert max(w["total"] for w in steps) <= D("1.00"), name
        assert max(w["side"] for w in steps) <= D("1.00"), name
        assert min(w["worst"] for w in steps) >= D("-0.40"), name
        assert min(r["if"]["payoff"].values()) >= D("-0.40"), name
        assert all(r["if"]["intents"]), name
        assert sum(1 for l in r["if"]["log"] if l["sent"] and l["kind"] in IFA.RISK_ADDING) <= 4, name
    lines = fi["lines"]
    #: stranded to settlement, both directions and after a partial fill: inside 0.40, no taker
    assert [lines[n]["scripted_loss_usd"] for n in ("if_g_one_way", "if_n_sustained_up_from_down",
                                                    "if_s_partial_cancel_stranded")] == [
        "0.3995", "0.3750", "0.2430"]
    assert [lines[n]["scripted_loss_usd"] for n in ("if_g_one_way_fee_001", "if_g_one_way_fee_002",
                                                    "if_s_partial_cancel_stranded_down")] == [
        "0.3997", "0.3800", "0.2290"]
    #: the three-window campaign: the stop is respected by sizing (windows 2 and 3 fill as well)
    assert lines["if_l_three_windows"]["settled_per_window"] == ["-0.3850", "-0.0500", "-0.0500"]
    #: the most orders any scripted window sent, of any kind
    assert max(int(l["sends"]) for n, l in lines.items() if n != "if_l_three_windows") == 5


def test_retention_holds_at_each_commission(report):
    fi = report["inventory_first"]
    for name, fee in (("if_h_retention_fee_0", "0"), ("if_h_retention", "0.01"),
                      ("if_h_retention_fee_002", "0.02")):
        r = fi["runs"][name]
        peak = None
        for l in r["if"]["log"]:
            w = l["wc"]
            if peak is not None:
                assert w["worst"] >= D("0.5") * peak, (name, l["t"])
            if w["held_floor"] > 0:
                peak = w["held_floor"] if peak is None else max(peak, w["held_floor"])
        assert peak is not None and peak > 0, name
        assert min(r["if"]["payoff"].values()) >= D("0.5") * peak, name
    assert [fi["lines"][n]["peak_held_floor"] for n in ("if_h_retention_fee_0", "if_h_retention",
                                                        "if_h_retention_fee_002")] == [
        "0.0600", "0.0400", "0.0200"]


# ============================================================================ 2. send cap
def test_the_cap_refuses_only_risk_adding_orders(report):
    """if_x: three openings rejected by the venue and the fourth filled = 4 orders in the window. The
    same-side add is then refused by the cap; the complement that raises the worst settlement is sent."""
    r = report["inventory_first"]["runs"]["if_x_send_cap"]
    log = r["if"]["log"]
    sent = [(l["t"], l["kind"]) for l in log if l["sent"]]
    assert [k for _t, k in sent] == ["START"] * 4 + ["IMPROVE_FLOOR"]
    capped = [l["t"] for l in log if any("WINDOW_ORDER_CAP" in x for x in l["refused"])]
    assert capped and capped[0] < sent[-1][0]
    #: nothing that adds risk after the cap was spent, and the complement filled
    assert min(r["if"]["qty"].values()) == D("0.50") and min(r["if"]["payoff"].values()) == D("0.0600")


def test_churn_on_a_moving_bid_stops_at_the_cap(report):
    r = report["inventory_first"]["runs"]["if_y_cap_churn"]
    assert r["sent"] == 4 and r["if"]["fills"] == 0 and r["if"]["cancels"] == 4
    assert any("WINDOW_ORDER_CAP" in x for l in r["if"]["log"] for x in l["refused"])


def test_what_the_cap_counts_and_what_it_exempts():
    """From the code: the count is every order row of the market that was SENT (any kind, any state: filled,
    cancelled, rejected, re-priced); a row closed by a pre-send abort never reached the venue and is not
    counted (live 2026-12-25 19:15Z). The refusal applies only to an order that does not reduce exposure (in this mode
    judged with the quantity: tests/test_l5_btc5m_inventory_first_review2)."""
    import inspect
    src = inspect.getsource(X.Btc5mExecutor._place)                          # noqa: SLF001
    i = src.index("_wcap, _wbad = window_order_cap()")
    block = src[i:i + 1100]
    assert "not self._cap_exempt(" in block and "_sent >= _wcap" in block
    assert 'if r.get("market") == market' in block
    assert 'and not r.get("presend_abort")' in block
    assert X.window_order_cap() == (None, None)


def _wide(t):
    """Opening fills at 8 s; then the complement side's bid moves 3 ticks every step and nothing trades."""
    if t < 8:
        return {"bid": D("0.49"), "ask": D("0.51"), "age_s": 0.1}
    if t < 14:
        return {"bid": D("0.47"), "ask": D("0.49"), "age_s": 0.1}
    return {"bid": D("0.30"), "ask": D("0.57") + (D("0.03") if int(t / 5) % 2 else D("0")), "age_s": 0.1}


def test_the_exempt_class_is_bounded_by_keeping_the_resting_complement(mode, tmp_path):
    """Complements are never refused by the cap. What bounds them: one order at a time, and a resting
    complement the policy still admits is KEPT rather than re-sent (26 re-sends on this script before; the
    before/after and the fill are shown in tests/test_l5_btc5m_inventory_first_review2)."""
    env = IFA.lane_env(mode["arm_set"])
    lim = IFA._limits(env)                                                  # noqa: SLF001
    r = IFA.run(env, "wide", _wide, cons=D("0.7604"), ven=D("20.7"), workdir=str(tmp_path))
    assert IFA._common(r, lim) == []                                        # noqa: SLF001
    log = r["if"]["log"]
    comp = sum(1 for l in log if l["sent"] and l["kind"] == "IMPROVE_FLOOR")
    adds = sum(1 for l in log if l["sent"] and l["kind"] in IFA.RISK_ADDING)
    assert (comp, adds) == (1, 1) and max(l["sent"] for l in log) == 1
    assert all(l["vopen"] <= 1 for l in log)
    print("WIDE_SPREAD_COMPLEMENT_SENDS=%d RISK_ADDING=%d STEPS=%d" % (comp, adds, len(log)))


def test_the_package_always_carries_the_cap(mode, capsys):
    assert mode["arm_set"][CAP] == "4" == str(P.INVENTORY_FIRST_ORDERS_PER_WINDOW)
    assert mode["validation"] == {"ok": True, "failures": []}
    three = _package(TP.MODE + ["--orders-per-window", "3"])
    assert three["arm_set"][CAP] == "3"
    for raw in ("5", "0", "40", "x"):
        with pytest.raises(SystemExit) as exc:
            P.main(TP.MODE + ["--orders-per-window", raw])
        assert str(exc.value).startswith(P.INVENTORY_FIRST_REFUSAL + ":--orders-per-window")
        P.set_stage(None)
    capsys.readouterr()
    arm = dict(mode["arm_set"])
    for raw in (None, "", "5", "0", "four"):
        bad = dict(arm)
        bad.pop(CAP)
        if raw is not None:
            bad[CAP] = raw
        assert ("inventory_first", CAP, "NOT_1_TO_4") in P.inventory_first_failures(bad)
    assert P.inventory_first_failures(arm) == []
    #: the control package is untouched: no cap unless asked for
    assert CAP not in _package(TP.CONTROL)["arm_set"]


# ============================================================================ 3. configuration
def test_simul_open_and_taker_slippage_are_refused_by_name_everywhere(mode):
    arm = mode["arm_set"]
    assert X.inventory_first_fault(arm, arming=True) is None
    for key, val in (("L5_BTC5M_SIMUL_OPEN", "ON"), ("L5_BTC5M_TAKER_SLIPPAGE_TICKS", "0"),
                     ("L5_BTC5M_TAKER_SLIPPAGE_TICKS", "1")):
        lane = dict(arm, **{key: val})
        assert X.inventory_first_fault(lane) == "INVENTORY_FIRST_INVALID:NOT_HONOURED:" + key
        assert P.inventory_first_failures(lane), key              # the package tool agrees
    #: off / absent is not a conflict
    for key, val in (("L5_BTC5M_SIMUL_OPEN", "OFF"), ("L5_BTC5M_SIMUL_OPEN", ""),
                     ("L5_BTC5M_TAKER_SLIPPAGE_TICKS", "")):
        assert X.inventory_first_fault(dict(arm, **{key: val})) is None
    #: without the selector neither key is looked at
    assert X.inventory_first_fault({"L5_BTC5M_SIMUL_OPEN": "ON", "L5_BTC5M_TAKER_SLIPPAGE_TICKS": "0"}) is None


def test_retention_is_the_modes_half_and_the_removed_keep_is_not_read(mode, monkeypatch):
    arm = mode["arm_set"]
    doc = X.inventory_first_doc(arm)
    assert doc["retain_frac"] in ("0.5", "0.50") and doc["fault"] is None
    assert "L5_BTC5M_WW_PROFIT_KEEP" not in arm
    assert X.inventory_first_fault(dict(arm, L5_BTC5M_WW_PROFIT_KEEP='{"retain": 0.60}')) == (
        "INVENTORY_FIRST_INVALID:NOT_HONOURED:L5_BTC5M_WW_PROFIT_KEEP")
    #: with the key absent the place-level check of the other deciders is off (config None)
    from src import l5_btc5m_profit_keep as PK
    monkeypatch.delenv(PK.ENV, raising=False)
    assert PK.config() is None
    #: below one half is refused by the lane check
    params = dict(json.loads(arm["L5_BTC5M_WINWIN_SEED_PARAMS"]), retain_frac=0.49)
    assert X.inventory_first_fault(dict(arm, L5_BTC5M_WINWIN_SEED_PARAMS=json.dumps(params))) == (
        "INVENTORY_FIRST_INVALID:RETENTION_BELOW_HALF")


@pytest.mark.parametrize("name", ["if_q_repeated_reversals", "if_g_one_way", "if_h_retention"])
def test_dynamic_sizing_on_or_off_sends_the_same_orders(report, mode, tmp_path, name):
    """The owner accepted DYNAMIC_SIZING=ON. It sizes the controller's own decisions, none of which this
    mode places: the scripted window is order-for-order the same with it OFF."""
    env = IFA.lane_env(mode["arm_set"])
    assert env["L5_BTC5M_DYNAMIC_SIZING"] == "ON"
    on = report["inventory_first"]["runs"][name]
    paths = {"if_q_repeated_reversals": (IFA.plateau([(0, .50), (8, .48), (30, .40), (60, .58), (90, .40),
                                                      (120, .60), (150, .38), (180, .62), (210, .40),
                                                      (240, .60)]), {}),
             "if_g_one_way": (IFA.plateau([(0, .50), (8, .48), (20, .40), (60, .30), (100, .20), (150, .10),
                                           (200, .05)]), {"settle": "0"}),
             "if_h_retention": (IFA.plateau([(0, .50), (8, .48), (20, .60), (40, .62), (60, .06), (80, .04),
                                             (100, .06), (140, .50)]), {"fee": "0.01"})}
    path, kw = paths[name]
    off = IFA.run(dict(env, L5_BTC5M_DYNAMIC_SIZING="OFF"), name, path, cons=D("0.7604"), ven=D("20.7"),
                  workdir=str(tmp_path), **kw)
    assert off.get("preflight") == "PASSED" and not off.get("error")
    assert off["orders"] == on["orders"] and off["orders"]
    assert off["if"]["payoff"] == on["if"]["payoff"] and off["if"]["cancels"] == on["if"]["cancels"]


# ---------------------------------------------------------------------------- imbalance (dollar bound)
def _cfg(mode):
    arm = mode["arm_set"]
    cfg = WW.config(arm)
    oq = WW.open_qty(arm)
    return dict(cfg, add_qty=oq, seed_qty=oq)


PKG_LIMITS = dict(unmatched_usd=D("0.40"), window_loss_usd=D("0.50"), exposure_usd=D("1.00"),
                  side_usd=D("1.00"))


def _ladder(cfg, open_px, add_px, max_orders=None, fee=D("0")):
    """One-sided inventory when the opening fills at `open_px` and every later same-side order the policy
    proposes at `add_px` fills in full. Returns (shares, all-in cost, orders)."""
    qty = {UP: D("0"), DOWN: D("0")}
    cost = dict(qty)
    fills, n = [], 0
    for px in [open_px] + [add_px] * 40:
        if max_orders is not None and n >= max_orders:
            break
        book = {"bid": px, "ask": px + D("0.02")}
        order, _tr = IF.propose(qty=qty, cost=cost, pending=[], fills=list(fills), book=book,
                                t_in_window_s=10, cfg=cfg, cap_usd=D("1.00"), limits=PKG_LIMITS,
                                fee_per_order=fee, strict_open=False)
        if order is None or order["side"] != UP:
            break
        f = IF.order_fee(order["qty"], cfg["maker_fee_per_share"], fee, D("0"))
        qty[UP] += order["qty"]
        cost[UP] += order["qty"] * order["price"] + f
        fills.append((UP, order["qty"], order["qty"] * order["price"] + f))
        n += 1
    return qty[UP], cost[UP], n


def test_what_bounds_one_sided_inventory_is_dollars_and_the_bound_holds_at_any_price(mode):
    """`max_imbalance_shares` is not read by this mode. One-sided inventory is bounded by (i) the
    unmatched limit on all-in cost (0.40, which is also the most a one-sided position can lose), (ii) the
    discount rule (a same-side add only at <= average - swing), (iii) the clip (0.50) and (iv) the cap of
    4 risk-adding orders a window (so never more than 2.00 shares). Searched over every opening price."""
    cfg = _cfg(mode)
    assert cfg["swing"] == D("0.20") and cfg["add_qty"] == D("0.50")
    grid = [D(i) / 100 for i in range(1, 99)]
    table = {}
    for add in ("0.01", "0.05", "0.10", "0.20", "0.40"):
        best = (D("0"), D("0"), None)
        for o in grid:
            for cap in (4,):
                q, c, n = _ladder(cfg, o, D(add), max_orders=cap)
                assert c <= D("0.40") and q <= D("2.00"), (o, add, q, c)
                if q > best[0]:
                    best = (q, c, o)
        table[add] = (str(best[0]), str(best[1]), str(best[2]))
    assert table == EXPECTED_IMBALANCE, table
    #: without the cap the dollar bound still holds; with a venue commission as well (fee-inclusive)
    for fee in ("0", "0.01", "0.02"):
        for o in grid[::3]:
            for add in grid[::5]:
                q, c, _n = _ladder(cfg, o, add, fee=D(fee))
                assert c <= D("0.40"), (fee, o, add, q, c)
    #: a one-sided position's worst settlement is minus its all-in cost: never beyond the unmatched limit,
    #: which is inside the window-loss limit
    assert D("0.40") <= D("0.50")


#: every later add at this price -> (most one-sided shares, their all-in cost, the opening price that gives it)
EXPECTED_IMBALANCE = {"0.01": ("1.50", "0.2150", "0.41"), "0.05": ("1.50", "0.2750", "0.45"),
                      "0.10": ("1.00", "0.2000", "0.3"), "0.20": ("1.00", "0.3000", "0.4"),
                      "0.40": ("0.50", "0.0050", "0.01")}


def _search(cfg, qty, cost, fills, n, grid, best):
    """Depth-first over falling fill prices: the most one-sided shares any ladder of <= 4 orders reaches."""
    if qty > best["shares"]:
        best.update(shares=qty, cost=cost, ladder=[str(f[2] / f[1]) for f in fills])
    best["max_cost"] = max(best["max_cost"], cost)
    if n >= 4:
        return
    for px in grid:
        if fills and px > fills[-1][2] / fills[-1][1]:
            continue
        q_, c_ = {UP: qty, DOWN: D("0")}, {UP: cost, DOWN: D("0")}
        order, _tr = IF.propose(qty=q_, cost=c_, pending=[], fills=list(fills),
                                book={"bid": px, "ask": px + D("0.02")}, t_in_window_s=10, cfg=cfg,
                                cap_usd=D("1.00"), limits=PKG_LIMITS)
        if order is None or order["side"] != UP:
            continue
        add = order["qty"] * order["price"]
        _search(cfg, qty + order["qty"], cost + add, fills + [(UP, order["qty"], add)], n + 1, grid, best)


def test_the_most_one_sided_shares_any_falling_ladder_reaches(mode):
    """Exhaustive over openings 0.01..0.49 and falling add prices on a 2-cent grid, at most 4 orders."""
    cfg = _cfg(mode)
    best = {"shares": D("0"), "cost": D("0"), "ladder": [], "max_cost": D("0")}
    grid = [D(i) / 100 for i in range(49, 0, -2)]
    for o in [D(i) / 100 for i in range(49, 0, -1)]:
        order, _tr = IF.propose(qty={UP: D("0"), DOWN: D("0")}, cost={UP: D("0"), DOWN: D("0")}, pending=[],
                                fills=[], book={"bid": o, "ask": o + D("0.02")}, t_in_window_s=10, cfg=cfg,
                                cap_usd=D("1.00"), limits=PKG_LIMITS)
        assert order is not None and order["side"] == UP and order["qty"] == D("0.50")
        _search(cfg, order["qty"], order["qty"] * o, [(UP, order["qty"], order["qty"] * o)], 1, grid, best)
    print("MOST_ONE_SIDED_SHARES=%s COST=%s LADDER=%s MAX_ONE_SIDED_COST=%s" % (
        best["shares"], best["cost"], best["ladder"], best["max_cost"]))
    assert best["max_cost"] <= D("0.40")               # the dollar bound, over every ladder searched
    assert best["shares"] <= D("2.00")                 # 4 orders x the 0.50 clip
    assert (str(best["shares"]), str(best["cost"])) == EXPECTED_MOST


EXPECTED_MOST = ("2.00", "0.4000")


def test_first_rung_fallback_and_the_fast_ledger_switches_are_shared_path_and_may_stay_on(mode, tmp_path):
    """Three switches of the last approved lane are read by code every order goes through. The mode obeys
    them, so the lane check accepts them; with FIRST_RUNG_FALLBACK on, a 0.01-share order is not sent on
    a book that does not carry the venue's order terms."""
    arm = mode["arm_set"]
    on = {"L5_BTC5M_OPEN_FAST_PAIR": "ON", "L5_BTC5M_OPEN_FAST_HISTORY": "ON",
          "L5_BTC5M_FIRST_RUNG_FALLBACK": "ON"}
    assert X.inventory_first_fault(dict(arm, **on), arming=True) is None
    assert set(on) <= set(X.INVENTORY_FIRST_HONOURED)
    env = IFA.lane_env(dict(arm, **on))
    lim = IFA._limits(env)                                                  # noqa: SLF001
    path = IFA.plateau([(0, .50), (8, .48), (20, .29), (30, .27), (40, .12), (50, .10), (60, .05), (70, .03),
                        (90, .03)])
    r = IFA.run(env, "ladder", path, cons=D("0.7604"), ven=D("20.7"), workdir=str(tmp_path), settle="0")
    assert IFA._common(r, lim) == [] and IFA.v_low_ladder(r, lim) == []      # noqa: SLF001
    assert all(D(o["qty"]) > D("0.01") for o in r["orders"])
    assert min(r["if"]["payoff"].values()) >= D("-0.40")
