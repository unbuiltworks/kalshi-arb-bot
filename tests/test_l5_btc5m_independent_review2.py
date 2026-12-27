"""INDEPENDENT ACCUMULATION V1: the second review round, one test (or more) per finding. Offline, no venue.

Fills are SCRIPTED by the stated maker fill model of tests/l5_btc5m_independent_admission.py (a resting bid
fills only when the scripted ask of its side is at or below its price, or by a stated traded quantity at its
price). Nothing here is a trading result.

Where a fix can be switched off in-process, a CONTROL shows the same scenario failing without it.
"""
import contextlib
import io
import json
from decimal import Decimal as D

import pytest

from scripts import l5_btc5m_arming_package as PK
from src import l5_btc5m_execution as X
from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from tests import l5_btc5m_independent_admission as IA
from tests import l5_btc5m_inventory_first_lane as L
from tests import test_l5_btc5m_independent_admission as T
from tests import test_l5_btc5m_package_inventory_first as P
from tests.test_l5_btc5m_independent import PARAMS, PROFILE, args, book
from tests.test_l5_btc5m_independent_review import legacy_package, package
from tests.test_l5_btc5m_inventory_first import propose

UP, DOWN = "UP", "DOWN"


def _run(name, tmp_path):
    res = T.one(name, tmp_path)
    return res, res["runs"][name]


# ---------------------------------------------------- BLOCKER: attempts given up before the POST

def test_cover_attempts_given_up_before_the_post_are_bounded(tmp_path):
    """The read made just before each send keeps differing from the decision book. Before: a new ledger row
    and a pre-send read on EVERY step for the buy of the light side (48 in one window), with no bound. Now:
    6, then refused by name; the count is read from the durable rows."""
    res, r = _run("ia_presend_flicker", tmp_path)
    assert res["capabilities"] == {"ia_presend_flicker": "PASS"}, res["failures"]
    rows = r["ia"]["rows"]
    covers = [x for x in rows if x["aborted"]]
    assert len(covers) == 6 and all(x["class"] == "REDUCING" and x["side"] == DOWN for x in covers)
    assert len(rows) == 7 and len(r["orders"]) == 1                    # one order reached the venue
    refused = [x for l in r["if"]["log"] for x in l["refused"]]
    assert refused.count("PRESEND_BOOK_STALE") == 6 and "WINDOW_PRESEND_ABORT_CAP" in refused
    assert r["ia"]["presend_shifted"] == 6                             # no pre-send read after the bound
    ln = res["lines"]["ia_presend_flicker"]
    assert ln["counts"]["ledger_rows"] == 7 and ln["counts"]["attempts_given_up"] == 6


def test_control_without_the_bound_the_attempts_are_not_bounded(monkeypatch, tmp_path):
    monkeypatch.setattr(X, "WINDOW_ABORT_LIMIT", 10 ** 6)
    monkeypatch.setattr(X, "independent_grant_fault", lambda *a, **k: None)
    res, r = _run("ia_presend_flicker", tmp_path)
    assert any("G9_COVER_ATTEMPTS_GIVEN_UP" in f for f in res["failures"]), res["failures"]
    assert sum(1 for x in r["ia"]["rows"] if x["aborted"]) > 30


def test_the_attempt_bound_counts_durable_rows_per_class():
    """A restart cannot reset the count: it is derived from the ledger rows, whose class is on the row."""
    def row(cls, aborted, market="m"):
        base = {"market": market, "post_only": True, "state": X.CANCELLED if aborted else "FILLED",
                "venue_order_id": None if aborted else "v", "filled_qty": "0", "filled_cost": "0",
                X.CYCLE_CLASS_KEY: cls}
        if aborted:
            base["presend_abort"] = {"why": "PRESEND_TOUCH_MOVED"}
        return base
    rows = {i: row(X.CYCLE_REDUCE, True) for i in range(6)}
    rows.update({"r%d" % i: row(X.CYCLE_RISK, True) for i in range(2)})
    rows.update({"s": row(X.CYCLE_RISK, False), "o": row(X.CYCLE_REDUCE, True, market="other")})
    n = X.cycle_window_counts(rows, "m")
    assert (n["aborted_reducing"], n["aborted"], n["sent"]) == (6, 2, 1)
    assert n["aborted_reducing"] >= X.WINDOW_ABORT_LIMIT == 6


def test_the_attempt_bound_is_pinned_and_stated():
    doc = package()
    assert X.INDEPENDENT_BOUNDS["presend_aborts_per_class_per_window"] == X.WINDOW_ABORT_LIMIT == 6
    for key in X.FIRST_CHECK_DOCS:
        assert json.loads(doc["arm_set"][key])[X.INDEPENDENT_FIELD]["presend_aborts_per_class_per_window"] == 6
    text = "\n".join(doc["approval_summary"])
    assert "attempts given up before the order is posted" in text and "at most 22 order records" in text


def test_every_row_of_the_mode_carries_its_class(tmp_path):
    _res, r = _run("ia_single_reversal", tmp_path)
    kinds = [IA.IFA.derived_kind(o) for o in r["orders"]]
    assert [x["class"] for x in r["ia"]["rows"]] == [
        "REDUCING" if k == "IMPROVE_FLOOR" else "NEW_RISK" for k in kinds]
    assert "REDUCING" in [x["class"] for x in r["ia"]["rows"]]


# ---------------------------------------------------------------- the grant pins the decider

def _legacy_arm_with_the_mode(**over):
    arm = dict(legacy_package()["arm_set"])
    assert json.loads(arm["L5_BTC5M_STAGE_LIMITS"])["stage"] == "0.5x3"
    assert all(X.INDEPENDENT_FIELD not in json.loads(arm[k]) for k in X.FIRST_CHECK_DOCS)
    arm[WW.PARAMS_ENV] = package()["arm_set"][WW.PARAMS_ENV]
    arm.update(over)
    return arm


@pytest.mark.parametrize("over", [{"L5_BTC5M_OPEN_QTY": "0.10"}, {"L5_BTC5M_OPEN_QTY_STRICT": ""},
                                  {"L5_BTC5M_OPEN_QTY": "0.10", "L5_BTC5M_OPEN_QTY_STRICT": "ON"}])
def test_a_legacy_inventory_first_approval_does_not_arm_the_mode(over):
    """A legacy approval (stage 0.5x3, documents silent on this mode) armed and ran INDEPENDENT_V1 after the
    seed parameters and one more service variable were changed."""
    arm = _legacy_arm_with_the_mode(**over)
    cfg = WW.config(arm)
    assert isinstance(cfg, dict) and cfg.get("independent_v1") is True and X.independent_v1_on(arm)
    fault = X.inventory_first_fault(arm, arming=True)
    assert fault is not None and fault.startswith(X.INVENTORY_FIRST_INVALID + ":INDEPENDENT_"), fault
    assert X.independent_grant_fault(arm, cfg) == "INDEPENDENT_PARAMS_NOT_PINNED:stage"


@pytest.mark.parametrize("stage", ["0.5x3", "0.5x1", "anything"])
def test_the_pin_is_required_under_any_stage_table(stage):
    arm = dict(package()["arm_set"])
    table = dict(json.loads(arm["L5_BTC5M_STAGE_LIMITS"]), stage=stage)
    arm["L5_BTC5M_STAGE_LIMITS"] = json.dumps(table)
    for key in X.FIRST_CHECK_DOCS:
        doc = json.loads(arm[key])
        doc.pop(X.INDEPENDENT_FIELD)
        arm[key] = json.dumps(doc)
    assert X.independent_grant_fault(arm, WW.config(arm)) is not None


def test_the_one_set_left_as_it_was_is_the_bare_set_without_any_stage_table():
    """NOT CLOSED, stated: the owner-supplied tests/test_l5_btc5m_independent.py::test_session arms a set
    with the mode selected, NO stage table and no pin. That one combination still returns no fault at the
    lane's arming; with a stage table of any kind, or the field in a document, the pin is required. The
    package tool (`require`) refuses the bare set too."""
    bare = L.env(**{WW.PARAMS_ENV: json.dumps(PARAMS)})
    assert "L5_BTC5M_STAGE_LIMITS" not in bare
    cfg = WW.config(bare)
    assert X.independent_grant_fault(bare, cfg) is None
    assert X.independent_grant_fault(bare, cfg, require=True) is not None
    assert X.independent_grant_fault(dict(bare, L5_BTC5M_STAGE_LIMITS='{"stage":"0.5x3"}'), cfg) is not None


@pytest.mark.parametrize("extra", [{"seed_max_pair": 0.9}, {"maker_fee_per_share": 0.01}, {"min_qty": 0.05},
                                   {"min_qty": 1}])
def test_a_seed_parameter_outside_the_package_set_is_refused(extra):
    """`seed_max_pair` 0.9, a per-share fee or a minimum quantity changed what the lane does under the same
    approval (each only tighter) and passed arming."""
    arm = dict(package()["arm_set"])
    seed = json.loads(arm[WW.PARAMS_ENV])
    assert set(seed) == X.INDEPENDENT_SEED_KEYS
    arm[WW.PARAMS_ENV] = json.dumps(dict(seed, **extra))
    assert X.inventory_first_fault(arm, arming=True) == (
        X.INVENTORY_FIRST_INVALID + ":INDEPENDENT_PARAMS_NOT_PINNED:seed_key:" + next(iter(extra)))


def test_a_missing_or_altered_seed_key_is_refused():
    arm = dict(package()["arm_set"])
    seed = json.loads(arm[WW.PARAMS_ENV])
    less = {k: v for k, v in seed.items() if k != "phased"}
    assert "seed_key:phased" in (X.independent_grant_fault(
        dict(arm, **{WW.PARAMS_ENV: json.dumps(less)}), WW.config(arm)) or "")
    assert X.inventory_first_fault(arm, arming=True) is None


# ------------------------------------------------------------------------- the package tool

def _main(extra):
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            return P.P.main(list(args()) + list(extra)), buf.getvalue()
    finally:
        P.P.set_stage(None)


@pytest.mark.parametrize("n", ["1", "2", "3"])
def test_orders_per_window_other_than_four_is_refused_by_name(n):
    """Ended in an uncaught ValueError traceback from `arm_set`."""
    with pytest.raises(SystemExit) as e:
        _main(["--orders-per-window", n])
    assert "INVENTORY_FIRST_PACKAGE_REFUSED:--orders-per-window must be 4 with --independent-v1" in str(e.value)
    rc, out = _main(["--orders-per-window", "4"])
    assert rc == 0 and json.loads(out)["validation"]["ok"]


def _current(doc, **over):
    arm = doc["arm_set"]
    cur = dict(arm)
    cur.update(PK.CLOSEOUT_VARS)
    cur.update(RAILWAY_SERVICE_NAME="l5-btc5m-live",
               L5_DEPLOYMENT_ID=json.loads(arm["L5_PERSISTENT_ENVELOPE"])["deployment"],
               RAILWAY_GIT_COMMIT_SHA=json.loads(arm["L5_CAMPAIGN_APPROVAL_BTC5M"])["release_sha"])
    cur.update(over)
    return cur


def test_the_closeout_set_only_disarms_and_is_safe_on_any_service():
    """The close-out set blanked six settings unconditionally (also on a service whose envelope belongs to
    another campaign) and left the seed selector ON with its parameters gone."""
    doc = package()
    assert doc["closeout_set"] == PK.CLOSEOUT_VARS == {
        "L5_BTC5M_LIVE": "", "PMUS_Q1_ARM": "", "L5_SHADOW_ONLY": "1", "L5_SUBMIT_PAUSE": "1"}
    after = dict(doc["arm_set"], **doc["closeout_set"])
    cfg = WW.config(after)
    assert isinstance(cfg, dict) and cfg["independent_v1"] is True          # nothing half-blanked
    assert cfg["seed_downside_usd"] == D("0.1") and cfg["max_imbalance_shares"] == D("0.2")
    assert "retirement" in doc["independent_accumulation"]
    assert any(l.startswith("Retirement:") for l in doc["approval_summary"])


def test_retirement_blanks_what_the_package_set_only_for_its_owner():
    doc = package()
    own = doc["ownership"]
    assert own == PK.independent_ownership_record(doc["campaign_id"], doc["arm_set"])
    assert own["schema"] == PK.INDEPENDENT_OWNERSHIP_SCHEMA
    out = PK.independent_retirement(doc, _current(doc), reconciled=True, provenance=own)
    assert set(out) == set(own["keys"]) and set(out.values()) == {""}
    for k in (*PK.STAGE.AUTHORIZING_DOCS, X.INVENTORY_FIRST_ENV, "L5_BTC5M_WINWIN_SEED", WW.PARAMS_ENV,
              "L5_BTC5M_OPEN_QTY", "L5_BTC5M_OPEN_QTY_STRICT", X.WINDOW_ORDER_CAP_ENV, "L5_BTC5M_STAGE_LIMITS",
              "L5_BTC5M_CAMPAIGN", "L5_BTC5M_ACCUMULATION", "L5_BTC5M_ACCUMULATION_DOC_SHA256"):
        assert out[k] == "", k
    # what only restricts is left in place
    for k in ("L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD", "L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD",
              "L5_BTC5M_STRADDLE_MAX_SIDE_USD", "L5_BTC5M_HARD_EXPIRY_UTC", "L5_BTC5M_PRESEND_BOOK_REFRESH"):
        assert k not in out and doc["arm_set"][k]
    after = dict(_current(doc), **out)
    assert not X.inventory_first_on(after) and not X.independent_v1_on(after)
    assert after["L5_BTC5M_WINWIN_SEED"] == "" and after["L5_PERSISTENT_ENVELOPE"] == ""


def test_retirement_refuses_whole_without_ownership():
    doc = package()
    own = doc["ownership"]
    cur = _current(doc)
    with pytest.raises(ValueError, match="INDEPENDENT_PROVENANCE_REQUIRED"):
        PK.independent_retirement(doc, cur, reconciled=True)
    with pytest.raises(ValueError, match="INDEPENDENT_DISARM_AND_RECONCILE"):
        PK.independent_retirement(doc, cur, reconciled=False, provenance=own)
    with pytest.raises(ValueError, match="INDEPENDENT_DISARM_AND_RECONCILE"):
        PK.independent_retirement(doc, dict(cur, L5_BTC5M_LIVE="ARMED_BY_OWNER"), reconciled=True, provenance=own)
    # a service whose envelope belongs to ANOTHER campaign (another nonce): nothing is blanked
    env_doc = json.loads(cur["L5_PERSISTENT_ENVELOPE"])
    foreign = dict(cur, L5_PERSISTENT_ENVELOPE=json.dumps(dict(env_doc, nonce="another-campaign"),
                                                           separators=(",", ":")))
    with pytest.raises(ValueError, match="INDEPENDENT_GRANT_CONFLICT:L5_PERSISTENT_ENVELOPE"):
        PK.independent_retirement(doc, foreign, reconciled=True, provenance=own)
    # another package's ownership record, or a record with one digest changed
    other = PK.independent_ownership_record("another", doc["arm_set"])
    with pytest.raises(ValueError, match="INDEPENDENT_NOT_OWNER"):
        PK.independent_retirement(doc, cur, reconciled=True, provenance=other)
    bent = json.loads(json.dumps(own))
    bent["keys"]["L5_BTC5M_STAGE_LIMITS"] = "0" * 64
    with pytest.raises(ValueError, match="INDEPENDENT_NOT_OWNER:L5_BTC5M_STAGE_LIMITS"):
        PK.independent_retirement(doc, cur, reconciled=True, provenance=bent)
    # one setting changed on the service since: the whole retirement is refused
    with pytest.raises(ValueError, match="INDEPENDENT_GRANT_CONFLICT:L5_BTC5M_OPEN_QTY"):
        PK.independent_retirement(doc, dict(cur, L5_BTC5M_OPEN_QTY="0.50"), reconciled=True, provenance=own)
    with pytest.raises(ValueError, match="INDEPENDENT_IDENTITY"):
        PK.independent_retirement(doc, dict(cur, RAILWAY_GIT_COMMIT_SHA="f" * 40), reconciled=True, provenance=own)
    with pytest.raises(ValueError, match="INDEPENDENT_SCOPE"):
        PK.independent_retirement(doc, dict(cur, RAILWAY_SERVICE_NAME="other"), reconciled=True, provenance=own)
    with pytest.raises(ValueError, match="FIRST_CHECK_SHARED_SERVICE"):
        PK.independent_retirement(doc, dict(cur, L5_CAMPAIGN_APPROVAL_ETH5M="{}"), reconciled=True, provenance=own)
    # a legacy inventory-first package is not retired by this function
    with pytest.raises(ValueError, match="INDEPENDENT_SCOPE"):
        leg = legacy_package()
        PK.independent_retirement(leg, _current(leg), reconciled=True, provenance=own)


def test_the_legacy_package_carries_no_ownership_record_of_this_mode():
    leg = legacy_package()
    assert "ownership" not in leg and "independent_accumulation" not in leg


# --------------------------------------------------------- FEE_UNSTATED and the resting cover

HELD = [(UP, D(".10"), D(".048"))]


def test_a_resting_cover_is_not_given_up_for_an_add_the_hold_withholds():
    """UP 0.10 @0.48 held, a cover DOWN 0.10 @0.50 resting, the market falls so an add is admissible. The
    planner gave the slot to the add (SLOT_FOR_ADD), the executor then withheld the add (FEE_UNSTATED) and
    cancelled the cover: nothing rested and the position stayed unhedged."""
    rest = (DOWN, D(".10"), D(".50"))
    o, tr = propose(HELD, book(".42"), 30, cfg=PROFILE, resting=rest)
    assert (o["side"], o["kind"]) == (UP, "ACCUMULATE") and tr["resting"] == "SLOT_FOR_ADD"
    o, tr = propose(HELD, book(".42"), 30, cfg=PROFILE, resting=rest, new_risk_hold="FEE_UNSTATED")
    assert (o["side"], o["qty"], o["price"], o["kind"]) == (DOWN, D(".10"), D(".50"), "IMPROVE_FLOOR")
    assert tr["resting"] is None and tr["kept"] == "RESTING_COMPLEMENT_KEPT"
    assert tr["skipped"][UP] == "FEE_UNSTATED"
    # nothing risk-adding is proposed or kept resting under the hold
    o, tr = propose(HELD, book(".42"), 30, cfg=PROFILE, new_risk_hold="FEE_UNSTATED")
    assert o is None and tr["skipped"][UP] == "FEE_UNSTATED"
    o, tr = propose(HELD, book(".42"), 30, cfg=PROFILE, resting=(UP, D(".10"), D(".40")),
                    new_risk_hold="FEE_UNSTATED")
    assert o is None and tr["resting"] == "FEE_UNSTATED"
    # a cover that is admissible now is still proposed under the hold
    o, tr = propose(HELD, book(".52"), 30, cfg=PROFILE, new_risk_hold="FEE_UNSTATED")
    assert (o["side"], o["kind"]) == (DOWN, "IMPROVE_FLOOR")


def test_the_cover_stays_resting_under_the_hold_end_to_end(tmp_path):
    res, r = _run("ia_fee_unstated_cover", tmp_path)
    assert res["capabilities"] == {"ia_fee_unstated_cover": "PASS"}, res["failures"]
    ln = res["lines"]["ia_fee_unstated_cover"]
    assert ln["counts"]["cancels"] == 0 and len(ln["sends"]) == 2
    assert ln["inventory"]["UP"]["qty"] == ln["inventory"]["DOWN"]["qty"] == "0.10"
    assert any(l["why"] == "FEE_UNSTATED" for l in r["if"]["log"])


def test_control_planner_not_told_about_the_hold_gives_the_cover_up(monkeypatch, tmp_path):
    real = IF.independent
    monkeypatch.setattr(IF, "independent", lambda **k: real(**dict(k, new_risk_hold=None)))
    res, _r = _run("ia_fee_unstated_cover", tmp_path)
    assert any("RESTING_COVER_GIVEN_UP_UNDER_THE_HOLD" in f for f in res["failures"]), res["failures"]


# ------------------------------------------------------------------- the ceiling is graded

def test_control_a_loosened_ceiling_fails_the_ceiling_grade(monkeypatch, tmp_path):
    """With covers admitted up to 0.04 above the ceiling the earlier set still passed 22 of 23, with covers
    filled at a locked loss (pair cost 1.02)."""
    real = IF.complement_verdict
    monkeypatch.setattr(IF, "complement_verdict", lambda **k: real(**dict(
        k, ceiling=None if k["ceiling"] is None else k["ceiling"] + D("0.04"))))
    for name in ("ia_single_reversal", "ia_feed_gap", "ia_partial_fills", "ia_one_way_down"):
        res = T.one(name, tmp_path / name)
        assert any(":G7_COVER_" in f and "ABOVE_0.98" in f for f in res["failures"]), (name, res["failures"])


def test_the_ceiling_grade_on_a_tampered_run():
    r, lim = T._tampered()                                              # noqa: SLF001
    cover = next(o for o in r["orders"] if IA.IFA.derived_kind(o) == "IMPROVE_FLOOR")
    cover["price"] = D(str(cover["price"])) + D("0.04")
    assert any(x.startswith("G7_COVER_") for x in IA.common(r, lim))
    r, lim = T._tampered()                                              # noqa: SLF001
    r["ia"]["fee"] = "0.02"                                             # 20c a share at this clip
    assert any(x.startswith("G7_COVER_") for x in IA.common(r, lim))


def test_one_way_requires_the_late_cover_refused_by_name(tmp_path):
    res, r = _run("ia_one_way_down", tmp_path)
    assert res["capabilities"] == {"ia_one_way_down": "PASS"}
    late = [l for l in r["if"]["log"] if l["t"] >= 200]
    assert late and all(l["skipped"].get(DOWN) == "ABOVE_CEILING" for l in late)
    for l in late:
        l["skipped"] = dict(l["skipped"], DOWN="SOMETHING_ELSE")
    assert "LATE_COVER_NOT_REFUSED_AS_ABOVE_CEILING" in IA.v_one_way(r, {})


# -------------------------------------------------------------- the imbalance cap binds, by name

def test_the_imbalance_cap_is_named_where_it_is_the_binding_rule(tmp_path):
    two = [(UP, D(".10"), D(".020")), (UP, D(".10"), D(".015"))]
    o, tr = propose(two, book(".08"), 150, cfg=PROFILE)
    assert o is None and tr["skipped"][UP] == "IMBALANCE"
    res, r = _run("ia_low_price_cap", tmp_path)
    assert res["capabilities"] == {"ia_low_price_cap": "PASS"}, res["failures"]
    ln = res["lines"]["ia_low_price_cap"]
    assert ln["inventory"]["UP"]["qty"] == "0.20" and ln["max_one_sided_shares"] == "0.20"
    assert ln["counts"]["sends"] == 2                                   # sends to spare: the cap is what binds


def test_control_a_loosened_imbalance_fails_on_the_order_not_only_on_what_filled(monkeypatch, tmp_path):
    """G8 measured held shares only: a third clip that was SENT and did not fill passed."""
    monkeypatch.setattr(IF, "IND_MAX_IMBALANCE", D("0.40"))
    monkeypatch.setattr(X, "independent_grant_fault", lambda *a, **k: None)
    env = T.env()
    seed = json.loads(env[WW.PARAMS_ENV])
    env[WW.PARAMS_ENV] = json.dumps(dict(seed, max_imbalance_shares=0.4))
    res = IA.simulate(env, workdir=str(tmp_path), only=["ia_low_price_cap", "ia_one_way_up"], campaign=False)
    assert any("ia_low_price_cap:G8_ORDER_AT_" in f for f in res["failures"]), res["failures"]
    # here the third clip is sent and never fills: only the order-based grade sees it
    up = [f for f in res["failures"] if f.startswith("ia_one_way_up:G8")]
    assert up and all("WOULD_HOLD" in f for f in up), res["failures"]


def test_the_imbalance_grade_counts_the_order_being_sent():
    r, lim = T._tampered()                                              # noqa: SLF001
    add = next(o for o in r["orders"] if IA.IFA.derived_kind(o) == "ACCUMULATE")
    add["inv_before"] = dict(add["inv_before"], **{add["side"]: "0.15"})
    assert any(x.startswith("G8_ORDER_AT_") for x in IA.common(r, lim))


# ----------------------------------------------------------------- 260-269 s and the 270 s cutoff

def test_a_cover_sent_after_260s_rests_at_the_last_step_and_is_withdrawn(tmp_path):
    res, r = _run("ia_cutoff_rest", tmp_path)
    assert res["capabilities"] == {"ia_cutoff_rest": "PASS"}, res["failures"]
    last = r["orders"][-1]
    assert IA.IFA.derived_kind(last) == "IMPROVE_FLOOR" and 260 <= last["t"] < 270
    assert r["if"]["log"][-1]["vopen"] == 1 and not r["if"]["open_after"] and not r["if"]["venue_open_after"]
    assert IA.v_cutoff_rest(T._tampered()[0], {}) != []                 # noqa: SLF001 (not exercised there)


def test_a_send_attempted_at_270s_is_refused_by_name(tmp_path):
    res, r = _run("ia_cutoff_270", tmp_path)
    assert res["capabilities"] == {"ia_cutoff_270": "PASS"}, res["failures"]
    assert r["ia"]["jumped"] == 265.0
    assert "ORDER_CHECK:INDEPENDENT_SEND_CUTOFF" in [x for l in r["if"]["log"] for x in l["refused"]]
    assert all(o["t"] < 270 for o in r["orders"])
    # the same window without the slow step sends that cover (so the refusal is the cutoff's doing)
    res2, r2 = _run("ia_cutoff_rest", tmp_path / "b")
    assert len(r2["orders"]) == len(r["orders"]) + 1
    assert IA.v_cutoff_270(r2, {}) == ["NO_SLOW_STEP_EXERCISED"]


def test_feed_gap_grades_the_first_fresh_book(tmp_path):
    res, r = _run("ia_feed_gap", tmp_path)
    assert res["capabilities"] == {"ia_feed_gap": "PASS"}, res["failures"]
    t1 = r["ia"]["gap"][1]
    first = next(l for l in r["if"]["log"] if l["t"] >= t1)
    assert first["sent"] == 0 and first["why"] == "QUOTE_NOT_STABLE"
    first["sent"] = 1
    assert any(x.startswith("ORDER_SENT_ON_THE_FIRST_FRESH_BOOK") for x in IA.v_feed_gap(r, {}))


# -------------------------------------------------------------- a dust fill of a cover, with a fee

def test_a_dust_fill_of_a_cover_with_a_commission_end_to_end(tmp_path):
    res, r = _run("ia_dust_cover_fee", tmp_path)
    assert res["capabilities"] == {"ia_dust_cover_fee": "PASS"}, res["failures"]
    cover = next(o for o in r["orders"] if IA.IFA.derived_kind(o) == "IMPROVE_FLOOR")
    assert D(str(cover["price"])) == D("0.80")                          # 0.01 x 0.20 = the 0.002 commission
    named = [l["t"] for l in r["if"]["log"] if "PARTIAL_FEE" in l["skipped"].values()]
    assert named and max(named) < cover["t"]
    dust = [f for f in r["ia"]["fills"] if f["side"] == DOWN]
    assert [f["qty"] for f in dust] == ["0.01"] and dust[0]["rule"] == "AT_AFTER_QUEUE"
    assert r["if"]["cost"][DOWN] == D("0.008") + D("0.002")             # the whole commission on the dust


def test_control_without_the_dust_fill_rule_the_cover_is_sent_too_dear(monkeypatch, tmp_path):
    monkeypatch.setattr(IF, "least_fill_payoff", lambda *a, **k: D(10))
    res, _r = _run("ia_dust_cover_fee", tmp_path)
    assert any("G16_COVER_AT_0.81" in f for f in res["failures"]), res["failures"]


def test_the_table_says_what_is_not_covered_end_to_end():
    why = IA.LEGACY_43["if_h_dust_fill"][2]
    assert "NOT COVERED END TO END at 0.01-0.02" in why and "ia_dust_cover_fee" in IA.LEGACY_43["if_h_dust_fill"][1]
    assert "ia_cutoff_rest" in IA.LEGACY_43["if_f_cutoff"][1]
    assert IA.LEGACY_43["if_w_low_price_ladder"][1] == ("ia_low_price_cap",)


# ----------------------------------------------------------------------- campaign fill rule

def test_the_campaign_runs_state_their_fill_rule(tmp_path):
    env = IA.IFA.lane_env(T.env())
    ln = IA.restart_mid(env, str(tmp_path / "r"))["line"]
    assert "WHOLE fill when that side's scripted ask is at or below" in ln["fill_rule"]
    assert "0.04 of the 0.10 add filled at 45 s" in ln["fill_rule"]
    assert ln["resting_just_before_restart"] == [["UP", "0.40", "0.06", False]]      # 0.04 filled, 0.06 resting
    assert "legacy multi-window driver" in IA.three_windows(env, str(tmp_path / "t"))["line"]["fill_rule"]
    assert "THE TWO CAMPAIGN RUNS" in IA.__doc__ and "AT_ALONE" in IA.__doc__
