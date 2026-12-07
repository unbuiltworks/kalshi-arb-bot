"""The cash-rows audit must only read, stay inside 600 paced requests, print
every non-trade row once with nothing secret, and never call the identity
closed when it could not evaluate it. Fixtures only: no network."""
from __future__ import annotations

import ast
import json
import pathlib
from decimal import Decimal as D

import pytest

import scripts.pmus_account_reconcile_readonly as R
import scripts.pmus_cash_rows_audit_readonly as A
from src import pmus_auth as Q1
from tests.test_pmus_account_reconcile_readonly import (
    RISK_URL, FakeTransport, risk_doc, trade)

RUNNER = pathlib.Path("scripts/pmus_cash_rows_audit_readonly.py")
DOCKERFILE = pathlib.Path("deploy/pmus_cash_rows_audit/Dockerfile")
RAILWAY = pathlib.Path("deploy/pmus_cash_rows_audit/railway.json")


def chg(typ, amount, tid, at, **kw):
    return {"type": typ, "accountBalanceChange": dict(
        kw, amount={"value": amount}, transactionId=tid, createTime=at,
        status="COMPLETED")}


def acts():
    return [
        trade("aec-nba-x", "1.25", taker=True, commission="0.07"),
        chg("ACTIVITY_TYPE_TRANSFER", "20.10", "TR2", "2026-12-01T00:00:00Z"),
        chg("ACTIVITY_TYPE_TRANSFER", "5.00", "TR1", "2026-11-20T00:00:00Z"),
        chg("ACTIVITY_TYPE_TAKER_FEE_REBATE", "0.31", "RB1",
            "2026-11-18T00:00:00Z"),
        {"type": "ACTIVITY_TYPE_POSITION_RESOLUTION",
         "positionResolution": {"marketSlug": "aec-nba-x"}},
        chg("ACTIVITY_TYPE_REFERRAL_BONUS", "10", "BN1",
            "2026-11-10T00:00:00Z"),
        chg("ACTIVITY_TYPE_ACCOUNT_DEPOSIT", "100", "DP1",
            "2026-11-01T00:00:00Z",
            paymentMethod="bank acct ending 1234 J. Smith"),
    ]


def routes(rows=None, **over):
    out = {
        R.ROUTE_BALANCES: {"balances": [{
            "currency": "USD", "currentBalance": {"value": "293.4641"}}]},
        R.ROUTE_POSITIONS: {"positions": {}, "availablePositions": []},
        R.ROUTE_OPEN_ORDERS: {"orders": []},
        R.ROUTE_EARNINGS: {"earnings": [
            {"id": "E1", "status": "PAID", "reward": "20.10",
             "programType": "LIQ", "marketSlug": "aec-nba-x"},
            {"id": "E2", "status": "PAID", "reward": "5.00",
             "programType": "LIQ"},
            {"id": "E3", "status": "SKIPPED", "reward": "5.05",
             "programType": "LIQ"}]},
        R.ROUTE_ACTIVITIES: {"eof": True,
                             "activities": acts() if rows is None else rows}}
    out.update(over)
    return out


def run(rts=None, env=None, cap=50, internal=risk_doc):
    t = FakeTransport(rts or routes())
    rd = R.Reader(t, cap=cap, sleep=lambda s: None)
    lines = []
    e = {R.RISK_URL_ENV: RISK_URL} if env is None else env
    rep = A.run(reader=rd, env=e, out=lines.append,
                internal=None if internal is None else lambda u: internal())
    return rep, lines, t


def objs(lines, label):
    return [json.loads(l.split(" ", 1)[1]) for l in lines
            if l.split(" ", 1)[0] == label]


# --------------------------------------------------------------- read only

def test_every_request_is_a_get_to_a_listed_read_route():
    _rep, _lines, t = run()
    assert len(t.calls) == 5
    for method, path, body, base in t.calls:
        assert method == "GET" and body is None and base == Q1.API
        assert path.split("?", 1)[0] in R.VENUE_ROUTES


def test_the_runner_imports_nothing_but_the_readonly_modules():
    names = set()
    for node in ast.walk(ast.parse(RUNNER.read_text())):
        if isinstance(node, ast.ImportFrom):
            names |= {"%s.%s" % (node.module, a.name) for a in node.names}
        elif isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        if isinstance(node, ast.Attribute):
            assert node.attr not in ("submit", "cancel", "arm", "claim",
                                     "place_limit_buy"), node.attr
    mine = {n for n in names if n.startswith(("src.", "scripts."))}
    assert mine == {"src.pmus_auth",
                    "scripts.pmus_account_reconcile_readonly"}


def test_the_image_is_the_reconciliation_image_plus_this_one_file():
    def copies(p):
        return [l.split()[1] for l in p.read_text().splitlines()
                if l.strip().startswith("COPY ")]
    base = copies(pathlib.Path("deploy/pmus_account_reconcile/Dockerfile"))
    assert copies(DOCKERFILE) == base + [str(RUNNER)]
    assert not any("l5_pmus_transport" in c for c in copies(DOCKERFILE))


def test_the_service_definition_runs_once_and_never_restarts():
    d = json.loads(RAILWAY.read_text())
    assert d["deploy"]["restartPolicyType"] == "NEVER"
    assert d["deploy"]["startCommand"] == \
        "python3 -m scripts.pmus_cash_rows_audit_readonly"
    assert d["build"]["dockerfilePath"] == str(DOCKERFILE)


@pytest.mark.parametrize("raw, cap", [("", 600), ("100000", 600),
                                      ("40", 40), ("junk", 600)])
def test_no_environment_value_lifts_the_cap_above_600(raw, cap):
    assert A._cap({A.MAX_REQUESTS_ENV: raw}) == cap
    assert A.HARD_REQUEST_CEILING == 600 and R.MIN_GAP_S >= 1.1


def test_requests_are_never_closer_than_the_minimum_gap():
    clock, slept = [0.0], []

    def sleep(s):
        slept.append(s)
        clock[0] += s
    rd = R.Reader(FakeTransport(routes()), cap=50, min_gap_s=0.0,
                  sleep=sleep, clock=lambda: clock[0])
    A.run(reader=rd, env={}, out=lambda l: None)
    assert rd.min_gap_s == R.MIN_GAP_S
    assert len(slept) == rd.sent - 1
    assert all(s >= R.MIN_GAP_S - 1e-9 for s in slept)


def test_a_run_that_hits_the_cap_is_partial_and_closes_nothing():
    rep, lines, t = run(cap=3)
    assert len(t.calls) == 3
    assert rep["summary"]["activities_complete"] is False
    assert rep["identity"]["evaluated"] is False
    assert rep["identity"]["why"] == "FEED_NOT_COMPLETE"
    assert rep["match"]["explained"] is False


# ------------------------------------------------------------------- rows

def test_every_non_trade_row_is_printed_once_with_its_facts():
    rep, lines, _t = run()
    rows = objs(lines, "PMUS_CASH_AUDIT_ROW")
    assert [r["id"] for r in rows] == ["TR2", "TR1", "RB1", "BN1", "DP1"]
    assert [r["n"] for r in rows] == [1, 2, 3, 4, 5]
    assert rows[0] == dict(rows[0], type="ACTIVITY_TYPE_TRANSFER",
                           amount_as_served="20.10", status="COMPLETED",
                           time="2026-12-01T00:00:00Z", after_anchor=True)
    assert [r["after_anchor"] for r in rows] == [True, True, True, False,
                                                 False]
    assert objs(lines, "PMUS_CASH_AUDIT_FEED")[0]["non_trade_rows"] == 5


def test_the_four_classes_are_kept_apart():
    rep, _l, _t = run()
    assert [r["class"] for r in rep["cash"]] == [
        A.INTERNAL_TRANSFER, A.INTERNAL_TRANSFER, A.STRATEGY_INCENTIVE,
        A.PROMOTIONAL_BONUS, A.EXTERNAL_CAPITAL]
    assert len({A.EXTERNAL_CAPITAL, A.INTERNAL_TRANSFER,
                A.PROMOTIONAL_BONUS, A.STRATEGY_INCENTIVE}) == 4


def test_a_type_never_seen_is_printed_as_unclassified_not_dropped():
    rows = acts() + [{"type": "ACTIVITY_TYPE_SOMETHING_NEW", "x": 1}]
    rep, _l, _t = run(routes(rows))
    assert rep["cash"][-1]["class"] == A.UNCLASSIFIED
    assert rep["identity"]["evaluated"] is False
    assert rep["identity"]["why"] == "ROWS_UNREADABLE"


def test_free_text_and_secrets_never_reach_the_output(monkeypatch):
    monkeypatch.setenv(Q1.KEY_ENV, "key-0123456789")
    monkeypatch.setenv(Q1.SECRET_ENV, "secret-0123456789")
    rows = acts() + [chg("ACTIVITY_TYPE_TRANSFER", "1", "key-0123456789",
                         "2026-12-02T00:00:00Z", memo="secret-0123456789")]
    _rep, lines, _t = run(routes(rows))
    text = "\n".join(lines)
    assert "0123456789" not in text and "J. Smith" not in text
    assert "1234" not in text
    dep = objs(lines, "PMUS_CASH_AUDIT_ROW")[4]
    assert dep["payment_method"] == "[WITHHELD]"
    assert "paymentMethod" in dep["fields_present"]


def test_every_line_is_a_label_and_one_json_object():
    _rep, lines, _t = run()
    for l in lines:
        lab, body = l.split(" ", 1)
        assert lab.startswith("PMUS_CASH_AUDIT_")
        assert isinstance(json.loads(body), dict)


def test_earnings_rows_are_printed_with_their_status():
    _rep, lines, _t = run()
    e = objs(lines, "PMUS_CASH_AUDIT_EARNINGS")[0]
    assert [(r["id"], r["status"], r["amount"]) for r in e["rows"]] == [
        ("E1", "PAID", "20.10"), ("E2", "PAID", "5.00"),
        ("E3", "SKIPPED", "5.05")]


# ------------------------------------------------ transfers against rewards

def test_transfers_equal_to_the_paid_earnings_are_explained():
    rep, _l, _t = run()
    m = rep["match"]
    assert m["explained"] is True
    assert m["transfers_signed_sum_usd"] == m["paid_earnings_usd"] == "25.10"
    assert m["transfers_minus_paid_earnings_usd"] == "0.00"


def test_a_transfer_total_that_differs_stays_unexplained():
    """The offline position: 35.92 of transfers against 25.10 paid."""
    rows = acts() + [chg("ACTIVITY_TYPE_TRANSFER", "10.82", "TR3",
                         "2026-12-03T00:00:00Z")]
    m = run(routes(rows))[0]["match"]
    assert m["explained"] is False
    assert m["transfers_minus_paid_earnings_usd"] == "10.82"
    assert m["transfer_rows_equal_to_one_paid_earning"] == 2


# --------------------------------------------------------------- identity

def test_the_identity_is_stated_term_by_term():
    i = run()[0]["identity"]
    assert i["evaluated"] is True and i["closing_cash_field"] == \
        "currentBalance"
    assert i["opening_cash_usd"] == "338.3456"
    assert i["non_trade_flows_since_anchor_by_class"] == {
        A.INTERNAL_TRANSFER: "25.10", A.STRATEGY_INCENTIVE: "0.31"}
    assert D(i["non_trade_flows_since_anchor_usd"]) == D("25.41")
    #: 293.4641 - 338.3456 - 25.41
    assert D(i["implied_trading_cash_since_anchor_usd"]) == D("-70.2915")
    assert D(i["implied_minus_ledger_booked_usd"]) == D("9.1436")


def test_rows_before_the_anchor_are_not_in_the_identity():
    i = run()[0]["identity"]
    assert A.EXTERNAL_CAPITAL not in i["non_trade_flows_since_anchor_by_class"]
    assert A.PROMOTIONAL_BONUS not in \
        i["non_trade_flows_since_anchor_by_class"]


def test_a_row_without_a_time_or_amount_leaves_the_identity_open():
    rows = acts() + [{"type": "ACTIVITY_TYPE_TRANSFER",
                      "accountBalanceChange": {"amount": {"value": "3"}}}]
    i = run(routes(rows))[0]["identity"]
    assert i["evaluated"] is False and i["rows_without_a_time"] == 1
    assert "implied_trading_cash_since_anchor_usd" not in i


def test_an_unnamed_cash_field_leaves_the_identity_open():
    r = routes()
    r[R.ROUTE_BALANCES] = {"balances": [{"currency": "USD",
                                         "somethingElse": "5"}]}
    i = run(r)[0]["identity"]
    assert i["evaluated"] is False and i["why"] == "CLOSING_CASH_UNAVAILABLE"


def test_without_the_ledger_the_venue_side_is_still_evaluated():
    i = run(env={}, internal=None)[0]["identity"]
    assert i["evaluated"] is True
    assert i["ledger_booked_lifetime_usd"] is None
    assert "implied_minus_ledger_booked_usd" not in i


def test_the_anchor_can_be_restated_and_is_printed():
    _rep, lines, _t = run(env={A.ANCHOR_UTC_ENV: "2026-11-30T00:00:00Z",
                               A.ANCHOR_CASH_ENV: "300"})
    s = objs(lines, "PMUS_CASH_AUDIT_START")[0]
    assert s["anchor_cash_usd"] == "300"
    assert s["anchor_utc"].startswith("2026-11-30")
    assert s["max_venue_requests"] == 50 and s["methods"] == ["GET"]


# ------------------------------------------------------------------- main

def test_main_exits_zero_without_credentials_and_sends_nothing(
        monkeypatch, capsys):
    monkeypatch.delenv(Q1.KEY_ENV, raising=False)
    monkeypatch.delenv(Q1.SECRET_ENV, raising=False)
    assert A.main() == 0
    assert "NO_CREDENTIALS" in capsys.readouterr().out


def test_main_exits_zero_even_when_the_run_itself_fails(monkeypatch, capsys):
    monkeypatch.setattr(Q1, "has_credentials", lambda: True)
    monkeypatch.setattr(A, "run", lambda **k: 1 / 0)
    assert A.main() == 0
    assert "PMUS_CASH_AUDIT_ERROR" in capsys.readouterr().out
