"""The account reconciliation must only read, stay inside its budget, and
never present a figure it could not obtain. Fixtures only: no network."""
from __future__ import annotations

import ast
import json
import pathlib
from decimal import Decimal as D

import pytest

import scripts.pmus_account_reconcile_readonly as R
from src import pmus_auth as Q1

RUNNER = pathlib.Path("scripts/pmus_account_reconcile_readonly.py")
DOCKERFILE = pathlib.Path("deploy/pmus_account_reconcile/Dockerfile")
RAILWAY = pathlib.Path("deploy/pmus_account_reconcile/railway.json")
RISK_URL = "http://l5-pmus-live.railway.internal:8080/l5/live_orders.json"


class FakeTransport:
    """Serves canned bodies by path (query included) and records calls."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def request(self, method, path, body=None, base=Q1.API):
        self.calls.append((method, path, body, base))
        got = self.routes[path]
        if isinstance(got, Exception):
            raise got
        return got


def reader(routes, cap=50):
    t = FakeTransport(routes)
    return R.Reader(t, cap=cap, sleep=lambda s: None), t


def trade(slug, pnl, *, taker, commission, tid="T"):
    side = "aggressorExecution" if taker else "passiveExecution"
    other = "passiveExecution" if taker else "aggressorExecution"
    return {"type": "ACTIVITY_TYPE_TRADE", "trade": {
        "id": tid, "marketSlug": slug, "isAggressor": taker,
        "realizedPnl": None if pnl is None else {"value": pnl},
        "createTime": "2026-12-06T00:00:00Z",
        side: {"commissionNotionalCollected": {"value": commission}},
        other: {"commissionNotionalCollected": {"value": "9.99"}}}}


def risk_doc():
    return {"as_of_utc": "2026-12-06T22:36:00+00:00", "orders": [],
            "account_risk": {
                "readable": True, "utc_day": "2026-12-06",
                "utc_day_realized_usd": "-1.25", "daily_halt_usd": "50",
                "lifetime_realized_usd": "-79.4351",
                "cumulative_loss_ceiling_usd": "85",
                "retired_markets": ["a", "b"],
                "lifetime_basis": {"reconciled": True, "complete": True,
                                   "lifetime_realized_usd": "-79.4351",
                                   "results_since_rebase": {"a": "-1.5",
                                                            "b": "0.25"}},
                "venue_basis": {"state": "REPORT", "summary": {
                    "downward_adjustment_usd": "-8.0656"}},
                "portfolio_drawdown": {
                    "state": "ON", "drawdown_usd": "18.9461",
                    "max_drawdown_usd": "25", "room_usd": "6.0539",
                    "split": {"manual_orders": [{"id": "x"}]}},
                "equity_baseline": {"state": "OFF"}}}


def routes():
    return {
        R.ROUTE_BALANCES: {"balances": [{
            "currency": "USD", "buyingPower": "301.2500",
            "currentBalance": {"value": "310.00"}, "accountId": "acct"}]},
        R.ROUTE_POSITIONS: {"positions": {
            "cpc-btc-updown-5m-2026-12-06-2230z": {
                "netPosition": "3", "cost": {"value": "1.44"}}},
            "availablePositions": []},
        R.ROUTE_OPEN_ORDERS: {"orders": [
            {"id": "O1", "marketSlug": "aec-nba-x", "leavesQuantity": "10",
             "intent": "ORDER_INTENT_BUY_LONG", "price": {"value": "0.40"}},
            {"id": "O2", "marketSlug": "aec-nba-x", "leavesQuantity": "10",
             "intent": "ORDER_INTENT_BUY_SHORT", "price": {"value": "0.92"}},
            {"id": "O3", "marketSlug": "aec-nba-x", "leavesQuantity": "5",
             "intent": "ORDER_INTENT_SELL_LONG", "price": {"value": "0.5"}}]},
        R.ROUTE_EARNINGS: {"earnings": [
            {"status": "PAID", "reward": "25.10", "programType": "LIQ"},
            {"status": "SKIPPED", "reward": "5.05", "programType": "LIQ"}]},
        R.ROUTE_ACTIVITIES: {"eof": True, "activities": [
            trade("cpc-btc-updown-5m-2026-12-06-2230z", "-0.50", taker=False,
                  commission="-0.02"),
            trade("aec-nba-x", "1.25", taker=True, commission="0.07"),
            trade("aec-nba-x", None, taker=False, commission="0.01"),
            {"type": "ACTIVITY_TYPE_POSITION_RESOLUTION",
             "positionResolution": {"marketSlug": "aec-nba-x"}},
            {"type": "ACTIVITY_TYPE_ACCOUNT_DEPOSIT",
             "accountBalanceChange": {"amount": {"value": "100"}}}]},
    }


def run(rts=None, env=None, cap=50, internal=risk_doc):
    rd, t = reader(rts or routes(), cap)
    lines = []
    e = {R.RISK_URL_ENV: RISK_URL} if env is None else env
    rep = R.run(reader=rd, env=e, out=lines.append,
                internal=None if internal is None else lambda u: internal())
    return rep, lines, t


# ------------------------------------------------------------- GET only

@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "post"])
def test_any_method_but_get_raises_before_anything_is_sent(method):
    rd, t = reader(routes())
    with pytest.raises(PermissionError):
        rd.request(method, "/v1/orders")
    assert t.calls == [] and rd.sent == 0


def test_every_request_of_a_whole_run_is_a_get_to_a_listed_route():
    _rep, _lines, t = run()
    assert t.calls
    for method, path, body, base in t.calls:
        assert method == "GET" and body is None and base == Q1.API
        assert path.split("?", 1)[0] in R.VENUE_ROUTES


def test_the_runner_imports_no_order_capable_module():
    tree = ast.parse(RUNNER.read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names |= {"%s.%s" % (node.module, a.name) for a in node.names}
        elif isinstance(node, ast.Import):
            names |= {a.name for a in node.names}
        if isinstance(node, ast.Attribute):
            assert node.attr not in ("submit", "cancel", "arm", "claim",
                                     "place_limit_buy"), node.attr
    assert {n for n in names if n.startswith(("src.", "scripts."))} == {
        "src.pmus_auth", "src.l5_realized_bridge", "src.l5_series_registry",
        "scripts.pmus_readonly_recovery.redact"}
    assert "Request(url, data=None, method=\"GET\")" in RUNNER.read_text()


def test_the_image_ships_the_import_closure_and_nothing_that_can_post():
    copied = [l.split()[1] for l in DOCKERFILE.read_text().splitlines()
              if l.strip().startswith("COPY ")]
    assert set(copied) == {
        "src/__init__.py", "src/pmus_auth.py", "src/l5_realized_bridge.py",
        "src/l5_series_registry.py", "scripts/__init__.py",
        "scripts/pmus_readonly_recovery.py",
        "scripts/pmus_account_reconcile_readonly.py"}
    for f in copied:
        if f.endswith("__init__.py"):
            continue
        for node in ast.walk(ast.parse(pathlib.Path(f).read_text())):
            if isinstance(node, ast.ImportFrom) and node.module in (
                    "src", "scripts"):
                for a in node.names:
                    assert "%s/%s.py" % (node.module, a.name) in copied


def test_the_service_definition_runs_once_and_never_restarts():
    cfg = json.loads(RAILWAY.read_text())
    assert cfg["deploy"]["restartPolicyType"] == "NEVER"
    assert cfg["deploy"]["startCommand"] == \
        "python3 -m scripts.pmus_account_reconcile_readonly"
    assert cfg["build"]["dockerfilePath"] == str(DOCKERFILE)


def test_the_internal_read_refuses_any_host_off_the_private_network():
    for url in ("https://api.polymarket.us/v1/orders",
                "http://example.com/l5/live_orders.json",
                "https://l5-pmus-live.railway.internal/x", "nonsense"):
        got = R.internal_get(url, opener=lambda u: pytest.fail("sent"))
        assert got["ok"] is False
        assert got["error"] == "NOT_A_PRIVATE_NETWORK_URL"


# ------------------------------------------------------- pacing and cap

def test_the_request_cap_is_hard_and_reported_not_raised():
    rep, lines, t = run(cap=2)
    assert len(t.calls) == 2
    assert rep["summary"]["venue_requests_sent"] == 2
    assert rep["balances"]["kind"] == R.VENUE
    assert rep["open_orders"] == {
        "kind": R.UNAVAILABLE, "reason": "REQUEST_CAP_REACHED",
        "source_route": R.ROUTE_OPEN_ORDERS,
        "read_utc": rep["open_orders"]["read_utc"]}
    assert rep["summary"]["unavailable"]["activities"] == \
        "REQUEST_CAP_REACHED"


def test_no_environment_value_lifts_the_cap_above_the_ceiling():
    assert R.Reader(FakeTransport({}), cap=10 ** 9).cap == \
        R.HARD_REQUEST_CEILING


def test_requests_are_never_closer_than_the_minimum_gap():
    now, slept = [100.0], []

    def sleep(s):
        slept.append(s)
        now[0] += s
    rd = R.Reader(FakeTransport({"/a": {}}), cap=5, min_gap_s=0.0,
                  sleep=sleep, clock=lambda: now[0])
    assert rd.min_gap_s == R.MIN_GAP_S >= 1.0     # cannot be configured away
    for _ in range(3):
        rd.request("GET", "/a")
    assert slept == [pytest.approx(R.MIN_GAP_S)] * 2


# ----------------------------------------------------------- pagination

def paged():
    r = routes()
    a = R.ROUTE_ACTIVITIES
    r[a] = {"nextCursor": "c1", "activities": [
        trade("aec-nba-x", "1", taker=True, commission="0", tid="1")]}
    # the venue ignores an unknown parameter and serves page one again
    r[a + "?cursor=c1"] = r[a]
    r[a + "?nextCursor=c1"] = {"nextCursor": "c 2", "activities": [
        trade("aec-nba-x", "2", taker=True, commission="0", tid="2")]}
    r[a + "?nextCursor=c%202"] = {"eof": True, "activities": [
        trade("aec-nba-x", "4", taker=True, commission="0", tid="3")]}
    return r


def test_the_activity_walk_follows_the_cursor_to_the_end():
    rep, _lines, _t = run(paged())
    a = rep["activities"]
    assert (a["pages"], a["rows"], a["complete"], a["ended"]) == \
        (3, 3, True, "eof")
    assert a["settled_trading_pnl"]["trade_realized_pnl_usd"] == "7"


def test_a_walk_stopped_by_the_page_cap_says_it_is_partial():
    rd, _t = reader(paged())
    w = R.walk(rd, R.ROUTE_ACTIVITIES, ("activities",), 2)
    assert (w["pages"], w["complete"], w["ended"]) == (2, False, "max_pages")
    assert "PARTIAL" in R.activities_section(w)["coverage"]


def test_a_failed_page_ends_the_walk_as_an_error_not_as_complete():
    r = paged()
    r[R.ROUTE_ACTIVITIES + "?nextCursor=c%202"] = OSError("boom")
    rep, _lines, _t = run(r)
    a = rep["activities"]
    assert a["complete"] is False and a["walk_error"] == "OSError"
    assert "activities" in rep["summary"]["partial"]


def test_a_cursor_no_parameter_name_advances_is_not_followed_forever():
    r = routes()
    a = R.ROUTE_ACTIVITIES
    r[a] = {"nextCursor": "c1", "activities": [
        trade("aec-nba-x", "1", taker=True, commission="0")]}
    for name in R.CURSOR_PARAMS:
        r["%s?%s=c1" % (a, name)] = r[a]
    rd, t = reader(r)
    w = R.walk(rd, a, ("activities",), 50)
    assert (w["ended"], w["complete"]) == ("cursor_param_unknown", False)
    assert len(t.calls) == 1 + len(R.CURSOR_PARAMS)


# ------------------------------------------------------------ the report

def test_venue_sections_carry_their_route_and_time_and_keep_money_apart():
    rep, _lines, _t = run()
    for key, route in (("balances", R.ROUTE_BALANCES),
                       ("positions", R.ROUTE_POSITIONS),
                       ("open_orders", R.ROUTE_OPEN_ORDERS),
                       ("rewards", R.ROUTE_EARNINGS),
                       ("activities", R.ROUTE_ACTIVITIES)):
        assert rep[key]["kind"] == R.VENUE
        assert rep[key]["source_route"] == route and rep[key]["read_utc"]
    assert rep["balances"]["balances"] == [{
        "buyingPower": "301.2500", "currency": "USD",
        "currentBalance": "310.00"}]
    assert rep["positions"]["count"] == 1
    # long buy 10 x 0.40, short buy 10 x (1 - 0.92); the sell adds nothing
    assert D(rep["open_orders"]["resting_buy_notional_usd"]) == D("4.8")
    assert rep["open_orders"]["orders_without_a_buy_notional"] == 1
    assert rep["rewards"]["confirmed_credited_usd"] == "25.10"
    assert rep["rewards"]["not_credited_usd"] == "5.05"
    a = rep["activities"]
    assert a["fees"] == {"maker_rebates_credited_usd": "0.02",
                         "taker_rebates_credited_usd": "0",
                         "maker_fees_charged_usd": "0.01",
                         "taker_fees_charged_usd": "0.07"}
    p = a["settled_trading_pnl"]
    assert p["trade_realized_pnl_usd"] == "0.75"
    assert p["trades_without_realized_pnl"] == 1
    assert p["by_series"]["BTC5M"]["realized_pnl_usd"] == "-0.50"
    assert p["by_series"]["OTHER"]["trades"] == 2
    assert a["cash_movements"] == {
        "ACTIVITY_TYPE_ACCOUNT_DEPOSIT": {"n": 1, "usd": "100"}}


def test_our_side_commission_agrees_with_the_incentive_audit():
    from src import pmus_incentive_audit as IA
    rows = routes()[R.ROUTE_ACTIVITIES]["activities"]
    theirs = IA.credited_on_fills(rows)
    f = R.activities_section({"rows": rows, "error": None, "read_utc": "t",
                              "complete": True, "ended": "eof",
                              "pages": 1})["fees"]
    assert D(f["maker_rebates_credited_usd"]) + D(
        f["taker_rebates_credited_usd"]) == D(theirs["credited_to_us_usd"])
    assert D(f["maker_fees_charged_usd"]) + D(
        f["taker_fees_charged_usd"]) == D(theirs["charged_to_us_usd"])


def test_ledger_figures_are_labelled_as_ledger_and_never_as_venue():
    rep, _lines, _t = run()
    led = rep["ledger"]
    assert led["kind"] == R.LEDGER and R.RISK_URL_ENV in led["source"]
    assert led["lifetime_realized_usd"] == "-79.4351"
    assert led["lifetime_basis"]["results_since_rebase_markets"] == 2
    assert led["lifetime_basis"]["results_since_rebase_sum_usd"] == "-1.25"
    assert led["portfolio_drawdown"]["split"]["manual_orders_count"] == 1
    assert RISK_URL not in json.dumps(rep, default=str)


# ------------------------------------------------- the ceiling arithmetic

def test_the_ceiling_reconciliation_reproduces_the_lanes_logged_figures():
    got = R.ceiling_reconciliation(
        ledger_lifetime=D("-79.4351"), ceiling=D("85"),
        btc5m_add=D("-3.04"), venue_basis=D("-8.0656"))
    assert got["lifetime_realized_usd"] == "-90.5407"
    assert got["loss_room_usd"] == "-5.5407"
    assert got["blocked"] is True


def test_the_arithmetic_is_the_btc5m_runners_own():
    import datetime as dt
    from src import l5_btc5m_runner as RUN
    now = dt.datetime(2026, 12, 6, 22, 36, 5, tzinfo=dt.timezone.utc)
    doc = risk_doc()
    doc["account_risk"]["equity_baseline"] = {"state": "OFF"}
    doc["account_risk"]["portfolio_drawdown"] = {"state": "OFF"}
    v = RUN.account_risk(url="x", now=now, own_unaccounted=D("-3.04"),
                         fetch=lambda u: doc)
    mine = R.ceiling_reconciliation(
        ledger_lifetime=D("-79.4351"), ceiling=D("85"),
        btc5m_add=D(v["btc5m_lifetime_losses_added_usd"]),
        venue_basis=R.venue_basis_add(doc["account_risk"]["venue_basis"]))
    assert v["reason"] == "ACCOUNT_CUMULATIVE_LOSS_CEILING"
    assert v["venue_basis_losses_added_usd"] == "-8.0656"
    assert mine["lifetime_realized_usd"] == v["lifetime_realized_usd"]
    assert mine["loss_room_usd"] == v["loss_room_usd"] == "-5.5407"


def test_an_unknown_component_makes_the_total_unknown_never_zero():
    rep, _lines, _t = run()
    c = rep["ceiling"]
    assert c["kind"] == R.UNAVAILABLE
    assert c["unknown"] == ["btc5m_lifetime_losses_added_usd"]
    assert "lifetime_realized_usd" not in c and "blocked" not in c
    assert c["known_components_sum_usd"] == "-87.5007"
    assert c["room_before_unknown_components_usd"] == "-2.5007"
    assert c["btc5m_lifetime_losses_added_usd"]["kind"] == R.UNAVAILABLE
    assert rep["lanes"]["btc5m"]["cumulative_ceiling_blocked"] is None


def test_an_operator_supplied_component_is_labelled_as_not_read_here():
    rep, _lines, _t = run(env={
        R.RISK_URL_ENV: RISK_URL, R.BTC5M_ADD_ENV: "-3.04",
        R.BTC5M_ADD_AS_OF_ENV: "2026-12-06T22:36Z"})
    alt = rep["ceiling"]["with_operator_supplied_btc5m_component"]
    assert alt["kind"] == "OPERATOR_SUPPLIED_NOT_READ_BY_THIS_RUN"
    assert alt["loss_room_usd"] == "-5.5407" and alt["blocked"] is True
    assert rep["ceiling"]["kind"] == R.UNAVAILABLE      # the run's own answer
    assert rep["lanes"]["btc5m"]["cumulative_ceiling_room_usd"] == "-5.5407"


def test_a_venue_basis_that_is_not_a_report_adds_nothing_known():
    assert R.venue_basis_add(None) is None
    assert R.venue_basis_add({"state": "OFF"}) is None
    assert R.venue_basis_add({"state": "REPORT", "summary": {}}) is None
    assert R.venue_basis_add({"state": "REPORT", "summary": {
        "downward_adjustment_usd": "1.5"}}) == D(0)


def test_per_lane_headroom_uses_the_figures_each_lane_reads():
    rep, _lines, _t = run()
    s = rep["lanes"]["sports"]
    assert s["account_limit_ledger_figure_usd"] == "18.9461"
    assert s["account_limit_usd"] == "25"
    assert s["account_limit_capacity_before_resting_usd"] == "6.0539"
    assert D(s["account_limit_capacity_after_all_resting_usd"]) == \
        D("1.2539")
    assert s["cumulative_ceiling_room_as_sports_reads_it_usd"] == "5.5649"
    assert s["campaign_stop_and_own_daily_loss"]["kind"] == R.UNAVAILABLE
    b = rep["lanes"]["btc5m"]
    assert b["daily_room_before_own_unbooked_losses_usd"] == "48.75"
    assert b["portfolio_drawdown_room_usd"] == "6.0539"
    assert b["ceiling_allowance"]["kind"] == R.UNAVAILABLE


# ----------------------------------------------------------- UNAVAILABLE

def test_a_route_that_fails_is_unavailable_with_its_reason():
    import urllib.error
    r = routes()
    r[R.ROUTE_BALANCES] = urllib.error.HTTPError(
        "u", 401, "no", {}, None)
    r[R.ROUTE_EARNINGS] = {"unexpected": []}
    rep, _lines, _t = run(r)
    assert rep["balances"]["kind"] == R.UNAVAILABLE
    assert rep["balances"]["reason"] == "HTTP_401"
    assert rep["rewards"]["reason"] == "ROWS_KEY_NOT_FOUND"
    assert "confirmed_credited_usd" not in rep["rewards"]
    assert rep["summary"]["sections"]["positions"] == R.VENUE


@pytest.mark.parametrize("env,internal,reason", [
    ({}, risk_doc, "L5_ACCOUNT_RISK_URL_NOT_SET"),
    (None, lambda: {"orders": []}, "ACCOUNT_RISK_NOT_PUBLISHED"),
    (None, lambda: {"account_risk": {"readable": False, "reason": "X"}},
     "ACCOUNT_RISK_SAYS_UNREADABLE:X"),
    (None, lambda: (_ for _ in ()).throw(OSError("down")), "OSError"),
])
def test_without_the_ledger_every_ledger_figure_is_unavailable(
        env, internal, reason):
    rep, _lines, _t = run(env=env, internal=internal)
    assert rep["ledger"]["kind"] == R.UNAVAILABLE
    assert rep["ledger"]["reason"] == reason
    assert rep["ceiling"]["kind"] == R.UNAVAILABLE
    assert rep["ceiling"]["known_components_sum_usd"] is None
    assert rep["lanes"]["sports"]["kind"] == R.UNAVAILABLE
    assert rep["lanes"]["btc5m"]["kind"] == R.UNAVAILABLE
    assert rep["activities"]["kind"] == R.VENUE      # venue facts unaffected


# -------------------------------------------------------------- redaction

def test_nothing_secret_shaped_reaches_the_output(monkeypatch):
    key, secret = "kid-0123456789abcdef", "c2VjcmV0LXNlZWQtMDEyMzQ1Njc4OWFi"
    monkeypatch.setenv(Q1.KEY_ENV, key)
    monkeypatch.setenv(Q1.SECRET_ENV, secret)
    r = routes()
    r[R.ROUTE_BALANCES] = {"balances": [{
        "buyingPower": "1", "currency": key, "note": secret}]}
    r[R.ROUTE_OPEN_ORDERS] = {"orders": [{
        "id": secret, "marketSlug": "X-PM-Signature: abc123def",
        "intent": "Authorization: Bearer zzz999"}]}
    _rep, lines, _t = run(r)
    text = "\n".join(lines)
    assert key not in text and secret not in text and key[:8] not in text
    assert "abc123def" not in text and "zzz999" not in text
    for banned in ("X-PM-Access-Key", "X-PM-Timestamp"):
        assert banned not in text
    assert RISK_URL not in text


def test_every_line_is_a_label_and_one_json_object():
    _rep, lines, _t = run()
    labels = []
    for line in lines:
        label, body = line.split(" ", 1)
        assert label.startswith("PMUS_RECON_")
        assert isinstance(json.loads(body), dict)
        labels.append(label)
    assert labels[0] == "PMUS_RECON_START"
    assert labels[-1] == "PMUS_RECON_SUMMARY"
    assert {"PMUS_RECON_BALANCES", "PMUS_RECON_POSITIONS",
            "PMUS_RECON_OPEN_ORDERS", "PMUS_RECON_REWARDS",
            "PMUS_RECON_ACTIVITIES", "PMUS_RECON_LEDGER",
            "PMUS_RECON_CEILING", "PMUS_RECON_LANES"} <= set(labels)


def test_main_exits_zero_without_credentials_and_sends_nothing(
        monkeypatch, capsys):
    monkeypatch.delenv(Q1.KEY_ENV, raising=False)
    monkeypatch.delenv(Q1.SECRET_ENV, raising=False)
    monkeypatch.setattr(Q1.ReadOnlyTransport, "request",
                        lambda *a, **k: pytest.fail("sent"))
    assert R.main() == 0
    assert "NO_CREDENTIALS" in capsys.readouterr().out


def test_main_exits_zero_even_when_the_run_itself_fails(monkeypatch, capsys):
    monkeypatch.setenv(Q1.KEY_ENV, "k" * 12)
    monkeypatch.setenv(Q1.SECRET_ENV, "s" * 12)
    monkeypatch.setattr(R, "run", lambda **k: 1 / 0)
    assert R.main() == 0
    assert "PMUS_RECON_ERROR" in capsys.readouterr().out
