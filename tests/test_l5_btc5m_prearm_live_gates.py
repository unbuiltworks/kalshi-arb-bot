"""PRE-ARM LIVE-WINDOW GATES: the campaign ledger reconciliation, and every
other window-blocking check that can be known at boot, before arming.

Incident 2026-12-15 23:15Z: the lane armed cleanly, then every window of
the campaign sat out on ACCOUNT_RISK:CAMPAIGN_LEDGER_NOT_RECONCILED (own
-0.215 vs account -0.205 for one market settled earlier that UTC day). The
check ran only at a live window; nothing evaluated it before arming.

Pinned here:
  * the incident refuses arming, naming the market and both amounts;
  * rows that reconcile arm;
  * the offending row outside the first window's UTC day does not gate
    arming (both views are reported);
  * the same function, tolerance and accept-bound rule as the live check;
  * a disarmed lane is only told about its arming switches;
  * nothing is written, placed or reserved; the dry `account_risk` is the
    live one minus what it remembers; the live path is unchanged.

Synthetic names only.
"""
from __future__ import annotations

import datetime as dt
import inspect
import os
from decimal import Decimal as D

import pytest

from src import l5_behaviour_probe as PROBE
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as R
from src import l5_persistent_mode as P

from tests.test_l5_btc5m_runner import NOW, risk_doc

UTC = dt.timezone.utc
DAY = NOW.strftime("%Y-%m-%d")                       # 2026-11-12
PFX = X.MARKET_PREFIX


def slug(t: dt.datetime) -> str:
    return "%s-%s" % (PFX.rstrip("-"), t.strftime("%Y-%m-%d-%H%Mz"))


#: settled earlier today (the "19:10Z" of the incident, on this fixture day)
M_BAD = slug(NOW.replace(hour=11, minute=10, second=0))
M_OK = slug(NOW.replace(hour=10, minute=40, second=0))
#: the campaign's first authorized window: later today / after midnight
FIRST_TODAY = slug(NOW.replace(hour=15, minute=15, second=0))
FIRST_TOMORROW = slug((NOW + dt.timedelta(days=1)).replace(
    hour=0, minute=0, second=0))


class Params:
    max_exposure_usd = D("2.00")


class Ex:
    """This lane's durable settled ledger, read-only. Any writing or
    submitting method raises: the gate must call none."""
    halted_reason = None
    transport = None
    params = Params()

    def __init__(self, settled, pending=(), readable=True):
        self.settled, self.pending, self.readable = settled, pending, readable
        self.calls = []

    def day_settled_pnl(self, now=None):
        by = self.day_settled_by_market(now)
        return None if by is None else sum(by.values(), D(0))

    def day_settled_by_market(self, now=None):
        if not self.readable:
            return None
        return {m: r["pnl"] for m, r in self.settled.items()
                if r["at"].date() == now.date()}

    def settled_history(self):
        return {m: dict(r) for m, r in self.settled.items()}

    def pending_settlement(self):
        return list(self.pending)

    def inventory(self, market):
        raise RuntimeError("no inventory in the first window yet")

    #: what the executor's own `_reservation_cap` returns for the window
    cap = (D("5"), None)

    def _reservation_cap(self, market, now, exposure):
        self.calls.append(("_reservation_cap", market, now))
        return self.cap

    def __getattr__(self, name):
        if name.startswith(("place", "submit", "cancel", "reserve", "step",
                            "end_of_window", "sync_")):
            raise AssertionError("pre-arm gate called %s" % name)
        raise AttributeError(name)


def settled(pnl, at):
    return {"at": at, "pnl": D(pnl)}


def ex_incident():
    return Ex({M_BAD: settled("-0.215", NOW - dt.timedelta(hours=4)),
               M_OK: settled("0.045", NOW - dt.timedelta(hours=5))})


def doc(results, **over):
    kw = dict(utc_day=DAY, utc_day_realized_usd="-0.16", daily_halt_usd="5",
              retired_results_utc_day={"utc_day": DAY, "results": results})
    kw.update(over)
    return risk_doc(**kw)


def gates(ex, d, first=FIRST_TODAY, env=None):
    fetched = []

    def fetch(u):
        fetched.append(u)
        if isinstance(d, BaseException):
            raise d
        return d
    out = R.prearm_live_gates(ex=ex, url="http://x", now=NOW,
                              first_market=first, fetch=fetch)
    out["_fetches"] = len(fetched)
    return out


@pytest.fixture(autouse=True)
def campaign(monkeypatch, tmp_path):
    """A campaign document SET (which switches the check on), a state file
    that must stay absent, and a disarmed lane unless a test arms it."""
    for k in list(os.environ):
        if k.startswith(("L5_", "PMUS_")):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(PROBE.CAMPAIGN_DOC_ENV, "{}")
    monkeypatch.setenv(P.STATE_PATH_ENV, str(tmp_path / "state.json"))
    return str(tmp_path / "state.json")


# ------------------------------------------------------------ the incident

def test_the_incident_refuses_arming_and_names_the_row(campaign):
    out = gates(ex_incident(), doc({M_BAD: "-0.20500", M_OK: "0.04500"}))
    assert out["verdict"] == "REFUSE"
    assert out["reason"] == "CAMPAIGN_LEDGER_NOT_RECONCILED"
    assert out["latch_written"] is False
    rc = out["campaign_recon"]
    assert rc["verdict"] == "REFUSE" and rc["gating_view"] == "at_first_window"
    assert rc["at_first_window"]["failed"] == {
        M_BAD: "DIFFERS:own=-0.215,account=-0.20500"}
    assert rc["now"]["failed"] == rc["at_first_window"]["failed"]
    assert rc["tolerance_usd"] == "0.005"
    assert rc["rows_leaving_the_utc_day_before_the_first_window"] == []
    assert not os.path.exists(campaign)               # nothing written


def test_reconciled_rows_arm(campaign):
    """What the publisher correction produces: the per-market result
    carries the correction, -0.215 on both sides."""
    out = gates(ex_incident(), doc({M_BAD: "-0.215", M_OK: "0.04500"}))
    assert out["blockers"] == [], out
    assert out["verdict"] == "ARM_OK" and out["reason"] is None
    rc = out["campaign_recon"]
    assert rc["verdict"] == "ARM_OK"
    assert rc["at_first_window"]["ok"] is True
    assert rc["at_first_window"]["checked"] == sorted([M_BAD, M_OK])
    assert out["account_risk"]["ok"] is True
    assert out["session_gates"]["ok"] is True
    assert not os.path.exists(campaign)


def test_the_offending_row_outside_the_first_windows_day_does_not_gate(
        campaign):
    """Same unreconciled row, but the first authorized window is 00:00Z
    tomorrow: the check is UTC-day scoped, the row has left the day by
    then. Both views are reported; the first-window one gates."""
    out = gates(ex_incident(), doc({M_BAD: "-0.20500", M_OK: "0.04500"}),
                first=FIRST_TOMORROW)
    assert out["verdict"] == "ARM_OK", out
    rc = out["campaign_recon"]
    assert rc["now"]["ok"] is False                       # reported
    assert rc["now"]["failed"] == {
        M_BAD: "DIFFERS:own=-0.215,account=-0.20500"}
    assert rc["at_first_window"]["ok"] is True            # gates
    assert rc["at_first_window"]["checked"] == []
    assert rc["rows_leaving_the_utc_day_before_the_first_window"] == sorted(
        [M_BAD, M_OK])
    assert "later UTC day" in rc["note"]
    assert out["first_window_on_a_later_utc_day"] is True
    assert any("CAMPAIGN_LEDGER_NOT_RECONCILED now" in a
               for a in out["advisories"])


def test_a_row_not_yet_published_refuses(campaign):
    out = gates(ex_incident(), doc({M_OK: "0.04500"}))
    assert out["verdict"] == "REFUSE"
    assert out["campaign_recon"]["at_first_window"]["failed"] == {
        M_BAD: "NOT_IN_THE_ACCOUNT_LEDGER"}


def test_no_published_map_refuses(campaign):
    d = risk_doc(utc_day=DAY, utc_day_realized_usd="-0.16")
    out = gates(ex_incident(), d)
    assert out["verdict"] == "REFUSE"
    assert set(out["campaign_recon"]["at_first_window"]["failed"].values()) \
        == {"ACCOUNT_RESULTS_NOT_PUBLISHED"}


def test_it_is_the_live_check_same_function_tolerance_and_accept_rule(
        campaign, monkeypatch):
    """Whatever `campaign_reconciliation` says at the window is what the
    gate says: tolerance edge, and the owner's accept-bound variable."""
    ex = ex_incident()
    for booked, ok in (("-0.2100", True), ("-0.2099", False),
                       ("-0.2200", True), ("-0.2201", False)):
        d = doc({M_BAD: booked, M_OK: "0.045"})
        live = R.campaign_reconciliation(
            R.own_settled_as_of(ex, NOW), d["account_risk"], NOW)
        out = gates(ex, d)
        assert live["ok"] is ok, booked
        assert out["campaign_recon"]["now"] == live
        assert (out["campaign_recon"]["verdict"] == "ARM_OK") is ok
    #: accept-bound: only a MORE conservative account figure, only if named
    d = doc({M_BAD: "-0.9000", M_OK: "0.045"})
    assert gates(ex, d)["verdict"] == "REFUSE"
    monkeypatch.setenv(R.CAMPAIGN_RECON_ACCEPT_BOUND_ENV, M_BAD)
    out = gates(ex, d)
    assert out["campaign_recon"]["verdict"] == "ARM_OK"
    assert M_BAD in out["campaign_recon"]["at_first_window"][
        "accepted_conservative_bound"]
    d2 = doc({M_BAD: "-0.2050", M_OK: "0.045"})          # account BETTER
    assert gates(ex, d2)["verdict"] == "REFUSE"          # never accepted


def test_no_campaign_document_the_check_does_not_apply(monkeypatch):
    monkeypatch.delenv(PROBE.CAMPAIGN_DOC_ENV)
    out = gates(ex_incident(), doc({M_BAD: "-0.20500", M_OK: "0.045"}))
    assert out["campaign_recon"]["verdict"] == "NOT_APPLICABLE"
    assert "CAMPAIGN_LEDGER_NOT_RECONCILED" not in out["blockers"]


# --------------------------------------- the other window-blocking checks

OK_MAP = {M_BAD: "-0.215", M_OK: "0.045"}


@pytest.mark.parametrize("over,reason", [
    (dict(utc_day="2026-11-11"), "ACCOUNT_RISK:ACCOUNT_RISK_FOR_ANOTHER_DAY"),
    (dict(utc_day_realized_usd=None),
     "ACCOUNT_RISK:ACCOUNT_RISK_FIGURES_UNREADABLE"),
    (dict(readable=False), "ACCOUNT_RISK:ACCOUNT_RISK_SAYS_UNREADABLE"),
    (dict(venue_basis={"state": "REPORT", "applied": False,
                       "passes_completed": 0, "summary": None}),
     "ACCOUNT_RISK:VENUE_BASIS_NO_COMPLETED_PASS"),
    (dict(venue_basis=None), "ACCOUNT_RISK:VENUE_BASIS_NOT_PUBLISHED"),
    (dict(lifetime_realized_usd="-25"),
     "ACCOUNT_RISK:ACCOUNT_CUMULATIVE_LOSS_CEILING"),
    (dict(utc_day_realized_usd="-6"), "ACCOUNT_RISK:ACCOUNT_DAILY_LOSS_HALT"),
    (dict(portfolio_drawdown=None),
     "ACCOUNT_RISK:ACCOUNT_DRAWDOWN_NOT_PUBLISHED"),
])
def test_every_account_risk_refusal_is_a_prearm_refusal(over, reason):
    """Including the publisher-restart case: venue-basis report not ready."""
    d = doc(OK_MAP, **over)
    out = gates(ex_incident(), d)
    assert out["verdict"] == "REFUSE"
    assert reason in out["blockers"], out["blockers"]
    #: and it IS what the window's own gate would say
    live = R.account_risk(url="http://x", now=NOW, fetch=lambda u: d,
                          own_unaccounted=R.own_settled_as_of(
                              ex_incident(), NOW))
    assert "ACCOUNT_RISK:%s" % live["reason"] == reason


def test_an_unreadable_record_refuses():
    out = gates(ex_incident(), OSError("down"))
    assert out["verdict"] == "REFUSE"
    assert "ACCOUNT_RISK:ACCOUNT_RISK_UNREADABLE:OSError" in out["blockers"]


def test_a_stale_record_refuses():
    d = doc(OK_MAP)
    d["as_of_utc"] = (NOW - dt.timedelta(seconds=600)).isoformat()
    out = gates(ex_incident(), d)
    assert "ACCOUNT_RISK:ACCOUNT_RISK_STALE" in out["blockers"]


def test_a_day_scoped_halt_does_not_gate_a_window_on_a_later_day():
    d = doc(OK_MAP, utc_day_realized_usd="-6")
    out = gates(ex_incident(), d, first=FIRST_TOMORROW)
    assert "ACCOUNT_RISK:ACCOUNT_DAILY_LOSS_HALT" not in out["blockers"]
    assert any("ACCOUNT_DAILY_LOSS_HALT" in a for a in out["advisories"])
    #: the lifetime ceiling is not day scoped and still refuses
    d = doc(OK_MAP, lifetime_realized_usd="-25")
    out = gates(ex_incident(), d, first=FIRST_TOMORROW)
    assert "ACCOUNT_RISK:ACCOUNT_CUMULATIVE_LOSS_CEILING" in out["blockers"]


def test_own_ledger_unreadable_refuses():
    ex = ex_incident()
    ex.readable = False
    out = gates(ex, doc(OK_MAP))
    assert out["verdict"] == "REFUSE"
    assert out["blockers"] == ["OWN_SETTLED_RESULT_UNREADABLE"]
    assert out["_fetches"] == 0


def test_no_exposure_ceiling_left_refuses(monkeypatch):
    """`Session.gates` itself: the loss room against the ceiling."""
    monkeypatch.setattr(Params, "max_exposure_usd", D("0"))
    out = gates(ex_incident(), doc(OK_MAP))
    assert "LOSS_ROOM_EXHAUSTED" in out["blockers"]
    monkeypatch.setattr(Params, "max_exposure_usd", None)
    out = gates(ex_incident(), doc(OK_MAP))
    assert "LOSS_ROOM_UNREADABLE" in out["blockers"]


def test_an_earlier_window_awaiting_settlement_is_reported_not_gating():
    ex = ex_incident()
    ex.pending = [slug(NOW.replace(hour=14, minute=55, second=0))]
    out = gates(ex, doc(OK_MAP))
    assert out["verdict"] == "ARM_OK", out
    assert out["pending_settlement"] == ex.pending
    assert any("await settlement" in a for a in out["advisories"])


# ------------------------------ the arming switches: live intent decides

def test_a_disarmed_lane_is_told_about_its_switches_and_not_refused():
    """No arm token, shadow lock engaged (unset): the readiness blockers
    and the campaign loss halt are reported; a disarmed boot is not
    changed by them. The account checks above still refuse regardless."""
    out = gates(ex_incident(), doc(OK_MAP))
    assert out["lane_can_submit"] is False
    assert out["verdict"] == "ARM_OK"
    assert out["readiness_blockers"]                       # e.g. shadow lock
    assert any(a.startswith("READINESS:") for a in out["advisories"])
    ex = ex_incident()
    ex.cap = (None, ("CAMPAIGN_LOSS_HALT:CAMPAIGN_LOSS_HALT_NOT_SET", {}))
    out = gates(ex, doc(OK_MAP))
    assert out["verdict"] == "ARM_OK"
    assert any(a.startswith("CAMPAIGN_LOSS_HALT:") for a in out["advisories"])


def test_a_lane_that_can_submit_is_refused_on_a_readiness_blocker(
        monkeypatch):
    monkeypatch.setenv(X.LIVE_ENV, X.ARM_TOKEN)
    monkeypatch.setenv("L5_SHADOW_ONLY", "0")
    ex = ex_incident()
    ex.cap = (None, ("CAMPAIGN_LOSS_HALT:CAMPAIGN_LOSS_HALT_NOT_SET", {}))
    out = gates(ex, doc(OK_MAP))
    assert out["lane_can_submit"] is True
    assert out["verdict"] == "REFUSE"
    assert any(b.startswith("READINESS:") for b in out["blockers"])
    #: the executor's own per-order cap, asked for the first window at its
    #: start, by the one computation `_place` uses
    assert "CAMPAIGN_LOSS_HALT:CAMPAIGN_LOSS_HALT_NOT_SET" in out["blockers"]
    assert ex.calls == [("_reservation_cap", FIRST_TODAY,
                         R.window_start(FIRST_TODAY))]
    #: an unsettled earlier window's worst case clears by itself: reported
    ex.cap = (None, ("CAMPAIGN_LOSS_HALT:UNSETTLED_WORST_CASE_EXHAUSTS_ROOM",
                     {}))
    out = gates(ex, doc(OK_MAP))
    assert not any("UNSETTLED_WORST_CASE" in b for b in out["blockers"])
    assert any("UNSETTLED_WORST_CASE" in a for a in out["advisories"])
    #: the readiness blockers are the readiness module's own, for the
    #: first window at its start
    from src import l5_btc5m_readiness as READY
    want = READY.evaluate(market=FIRST_TODAY, now=R.window_start(FIRST_TODAY),
                          executor=ex_incident())["blockers"]
    assert out["readiness_blockers"] == want


def test_the_operator_halt_follows_the_same_rule(monkeypatch):
    monkeypatch.setenv("L5_LIVE_HALT", "1")
    out = gates(ex_incident(), doc(OK_MAP))
    assert "OPERATOR_HALT" not in out["blockers"]
    assert any(a.startswith("OPERATOR_HALT") for a in out["advisories"])
    monkeypatch.setenv(X.LIVE_ENV, X.ARM_TOKEN)
    monkeypatch.setenv("L5_SHADOW_ONLY", "0")
    assert "OPERATOR_HALT" in gates(ex_incident(), doc(OK_MAP))["blockers"]


# ------------------------------------------- read-only, and live unchanged

def test_dry_account_risk_is_the_live_one_minus_what_it_remembers(
        monkeypatch):
    d = doc(OK_MAP)
    own = R.own_settled_as_of(ex_incident(), NOW)
    monkeypatch.setitem(R._PUBLISHED_LOSSES, "losses", "SENTINEL")
    monkeypatch.setitem(R._PUBLISHED_LOSSES, "at", None)
    dry = R.account_risk(url="http://x", now=NOW, own_unaccounted=own,
                         fetch=lambda u: d, dry=True)
    assert R._PUBLISHED_LOSSES["losses"] == "SENTINEL"     # untouched
    live = R.account_risk(url="http://x", now=NOW, own_unaccounted=own,
                          fetch=lambda u: d)
    assert R._PUBLISHED_LOSSES["losses"] != "SENTINEL"     # live publishes
    assert dry == live                       # the same verdict and figures
    assert inspect.signature(R.account_risk).parameters["dry"].default \
        is False


def test_the_gate_touches_no_module_state(monkeypatch):
    monkeypatch.setitem(R._PUBLISHED_LOSSES, "losses", "SENTINEL")
    monkeypatch.setitem(R._VA_SEQ, "seq", 41)
    gates(ex_incident(), doc({M_BAD: "-0.20500", M_OK: "0.045"}))
    gates(ex_incident(), doc(OK_MAP))
    assert R._PUBLISHED_LOSSES["losses"] == "SENTINEL"
    assert R._VA_SEQ["seq"] == 41


def test_default_on_and_only_zero_disables():
    assert R.prearm_live_gates_on({}) is True
    assert R.prearm_live_gates_on({R.PREARM_LIVE_GATES_ENV: "1"}) is True
    assert R.prearm_live_gates_on({R.PREARM_LIVE_GATES_ENV: "off"}) is True
    assert R.prearm_live_gates_on({R.PREARM_LIVE_GATES_ENV: "0"}) is False


def test_it_runs_after_the_headroom_gate_before_arming_and_returns():
    src = inspect.getsource(R)
    i_hd = src.index("_hd = prearm_headroom_gate(")
    i_lg = src.index("_lg = prearm_live_gates(")
    i_arm = src.index("_armed = PMODE.enter_armed(")
    assert i_hd < i_lg < i_arm
    body = src[i_lg:i_arm]
    assert '"L5_BTC5M_PREARM_CAMPAIGN_RECON"' in body
    assert '"L5_BTC5M_PREARM_LIVE_GATES"' in body
    assert '"L5_BTC5M_NOT_ARMED"' in body
    assert "return 0" in body and "_prearm_refused = True" in body
    #: the ceremony still runs only when nothing pre-arm refused
    assert "and not _prearm_refused:" in src[i_lg:i_arm]


def test_the_live_window_gate_is_unchanged():
    """The window's own check is neither moved nor relaxed: `account_risk`
    still calls `campaign_reconciliation` and refuses on it, and
    `Session.gates` still sits the window out."""
    a = inspect.getsource(R.account_risk)
    assert "_recon = campaign_reconciliation(own_unaccounted, risk, now)" in a
    assert 'return no("CAMPAIGN_LEDGER_NOT_RECONCILED"' in a
    g = inspect.getsource(R.Session.gates)
    assert 'self._campaign_sat_out = "CAMPAIGN_LEDGER_NOT_RECONCILED"' in g
    assert R.CAMPAIGN_RECON_TOLERANCE_USD == D("0.005")
