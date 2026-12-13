"""A LATCHED lane may stay resident, disarmed, serving a fresh registry.

Opt-in: L5_BTC5M_RESIDENT_WHEN_LATCHED=YES. Off, every latch site returns 0
as before. The owner's four requirements are each held here:
  1. the latch is preserved -- nothing writes the state, the files are
     byte-identical;
  2. nothing can be submitted -- no place call even with arming variables
     set, and submission_disabled is true;
  3. nothing self-arms -- a cleared latch EXITS, it never resumes;
  4. stale or uncertain evidence never reads as fresh-and-empty, and the
     halt reset's gate 4(c) agrees.
"""
import datetime as dt
import hashlib
import json
import os
import pathlib
import urllib.request

import pytest

from scripts import l5_halt_reset as R
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_order_registry_server as REG
from src import l5_persistent_mode as PMODE

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)
ARMING_VARS = {"L5_SHADOW_ONLY": "0", "L5_LIVE_ARMED": "YES",
               "L5_BTC5M_ARM": "YES", "L5_PERSISTENT_ENVELOPE": "{}"}


class T:
    """A transport: disarm is the only verb the loop may use."""

    def __init__(self, armed=True, sticky=False):
        self.armed, self.sticky, self.calls = armed, sticky, []

    def disarm(self, reason=""):
        self.calls.append(("disarm", reason))
        if not self.sticky:
            self.armed = False

    def place(self, *a, **k):
        self.calls.append(("place", a, k))
        raise AssertionError("place called while latched")

    def __getattr__(self, name):
        raise AssertionError("latched loop touched transport.%s" % name)


class Ex:
    def __init__(self, t=None, rows=None, ledger_ok=True, halted=None):
        self.transport = t
        self.rows = rows or {}
        self._ledger_ok = ledger_ok
        self.halted_reason = halted

    def live_orders(self):
        return {k: dict(v) for k, v in self.rows.items()}

    def owns_venue_order_id(self, vid):
        return vid in {r.get("venue_order_id") for r in self.rows.values()} \
            or vid.startswith("OURS")

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        raise AssertionError("latched loop touched executor.%s" % name)


@pytest.fixture
def latched(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    monkeypatch.setenv(PMODE.STATE_PATH_ENV, str(p))
    assert PMODE.write_state(PMODE.HALTED, why="WATCHDOG:TEST",
                             now=NOW)["ok"]
    monkeypatch.setenv(RUN.RESIDENT_WHEN_LATCHED_ENV, "YES")
    RUN._LATCHED_RESIDENT.clear()
    yield p
    RUN._LATCHED_RESIDENT.clear()


def _snapshot(folder):
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted(pathlib.Path(folder).iterdir())}


def _no_arm_paths(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("arming / trading path reached")
    for name in ("one_window", "enter_armed", "lifecycle_step"):
        if hasattr(RUN, name):
            monkeypatch.setattr(RUN, name, boom)
    monkeypatch.setattr(PMODE, "write_state", boom)


# ---------------------------------------------------------------- flag off
def test_flag_off_latched_exit_is_plain_zero(monkeypatch):
    monkeypatch.delenv(RUN.RESIDENT_WHEN_LATCHED_ENV, raising=False)
    monkeypatch.setattr(RUN, "resident_while_latched",
                        lambda *a, **k: pytest.fail("entered resident"))
    assert RUN.latched_exit(Ex(), lambda *a: None) == 0


def test_flag_off_registry_document_is_unchanged():
    RUN._LATCHED_RESIDENT.clear()
    base = {"readable": True, "orders": [], "submission_disabled": False,
            "as_of_utc": NOW.isoformat()}
    assert RUN.latched_registry_document(
        Ex(rows={"c": {"state": X.UNCERTAIN}}), base) == base


def test_flag_off_resident_after_campaign_still_exits_on_latch(
        latched, monkeypatch):
    monkeypatch.delenv(RUN.RESIDENT_WHEN_LATCHED_ENV)
    ev = []
    assert RUN.resident_after_campaign(
        Ex(), lambda k, d: ev.append(k), sleep=lambda s: None,
        now=lambda: NOW, max_passes=3) == 0
    assert "L5_BTC5M_RESIDENT_LATCHED" not in ev


def test_flag_requires_exact_yes(monkeypatch):
    for v in ("", "1", "yes", "true"):
        monkeypatch.setenv(RUN.RESIDENT_WHEN_LATCHED_ENV, v)
        assert RUN.resident_when_latched() is False
    monkeypatch.setenv(RUN.RESIDENT_WHEN_LATCHED_ENV, "YES")
    assert RUN.resident_when_latched() is True


# ------------------------------------------- 1. the latch is preserved
@pytest.mark.parametrize("state", [PMODE.HALTED, PMODE.STOPPED])
def test_latch_and_latch_files_are_untouched(latched, monkeypatch, state):
    os.remove(latched)
    PMODE.write_state(state, why="X", now=NOW)
    before = _snapshot(latched.parent)
    rep_before = PMODE.stored_state_report()
    _no_arm_paths(monkeypatch)
    ev = []
    assert RUN.resident_while_latched(
        Ex(), lambda k, d: ev.append((k, d)), sleep=lambda s: None,
        now=lambda: NOW, max_passes=5) == 0
    assert _snapshot(latched.parent) == before
    assert PMODE.read_state()["state"] == state
    assert PMODE.stored_state_report().get("latch_sha256") == \
        rep_before.get("latch_sha256")
    kinds = [k for k, _ in ev]
    assert kinds.count("L5_BTC5M_RESIDENT_LATCHED") == 5
    assert all(d["can_submit"] is False for k, d in ev
               if k == "L5_BTC5M_RESIDENT_LATCHED")


def test_gate_reports_the_latched_state_for_routing(latched, monkeypatch):
    monkeypatch.setattr(PMODE, "envelope",
                        lambda now: {"ok": True, "scope": {}})
    g = RUN.persistent_gate(now=NOW)
    assert g["exit"] and g["state"] in PMODE.LATCHED
    assert not RUN.stay_resident(g)       # disarmed-resident never applies


def test_unreadable_state_still_exits(latched, monkeypatch):
    latched.write_text("{not json")
    ev = []
    assert RUN.resident_while_latched(
        Ex(), lambda k, d: ev.append(k), sleep=lambda s: None,
        now=lambda: NOW, max_passes=5) == 0
    assert ev == ["L5_BTC5M_RESIDENT_EXIT"]
    assert not RUN._LATCHED_RESIDENT


# ------------------------------------------- 2. nothing can be submitted
def test_no_place_call_even_with_arming_variables(latched, monkeypatch):
    for k, v in ARMING_VARS.items():
        monkeypatch.setenv(k, v)
    _no_arm_paths(monkeypatch)
    t = T(armed=True)
    ex = Ex(t)
    seen = []

    def sleep(_):
        seen.append(RUN.latched_registry_document(
            ex, REG.registry(ex), now=NOW))
    assert RUN.resident_while_latched(
        ex, lambda *a: None, sleep=sleep, now=lambda: NOW,
        max_passes=4) == 0
    assert [c[0] for c in t.calls] == ["disarm"]
    assert ex.transport is None
    # Strict rule: with arming variables still set the registry publishes
    # submission_disabled False, so the halt reset keeps refusing.
    assert seen and all(d["submission_disabled"] is False for d in seen)
    assert REG.submission_disabled() is False


def test_transport_that_stays_armed_refuses_to_stay(latched):
    t = T(armed=True, sticky=True)
    ev = []
    assert RUN.resident_while_latched(
        Ex(t), lambda k, d: ev.append((k, d)), sleep=lambda s: None,
        now=lambda: NOW, max_passes=3) == 0
    assert ev[0][1]["reason"] == "TRANSPORT_STILL_ARMED"
    assert "place" not in [c[0] for c in t.calls]


def test_transport_reappearing_mid_loop_exits(latched):
    ex = Ex()
    ev = []

    def sleep(_):
        ex.transport = T(armed=False)
    assert RUN.resident_while_latched(
        ex, lambda k, d: ev.append((k, d)), sleep=sleep, now=lambda: NOW,
        max_passes=5) == 0
    assert ev[-1][1]["reason"] == "TRANSPORT_REAPPEARED"


# ---------------------------------------------- 3. nothing self-arms
@pytest.mark.parametrize("after", [PMODE.MONITOR, PMODE.ARMED])
def test_cleared_latch_exits_and_never_resumes(latched, monkeypatch, after):
    for k, v in ARMING_VARS.items():
        monkeypatch.setenv(k, v)
    real_write = PMODE.write_state
    _no_arm_paths(monkeypatch)
    passes = []

    def sleep(_):
        passes.append(1)
        if len(passes) == 2:              # an outside clear procedure
            real_write(after, why="OUTSIDE", now=NOW)
    ev = []
    assert RUN.resident_while_latched(
        Ex(T()), lambda k, d: ev.append((k, d)), sleep=sleep,
        now=lambda: NOW, max_passes=50) == 0
    assert ev[-1][0] == "L5_BTC5M_RESIDENT_EXIT"
    assert ev[-1][1]["reason"] == "LATCH_GONE:%s" % after
    assert len(passes) == 2
    assert not RUN._LATCHED_RESIDENT


def test_resident_after_campaign_routes_a_latch_with_the_flag(
        latched, monkeypatch):
    got = []
    monkeypatch.setattr(RUN, "resident_while_latched",
                        lambda ex, emit, **k: got.append(ex) or 0)
    ex = Ex()
    assert RUN.resident_after_campaign(
        ex, lambda *a: None, sleep=lambda s: None, now=lambda: NOW,
        max_passes=3) == 0
    assert got == [ex]


# ---------------------- 4. never misrepresent uncertain as fresh-and-empty
def _active(venue=None, configured=False):
    RUN._LATCHED_RESIDENT.clear()
    RUN._LATCHED_RESIDENT.update(active=True, state=PMODE.HALTED,
                                 venue_configured=configured)
    if venue is not None:
        RUN._LATCHED_RESIDENT["venue"] = venue


def _opener_for(doc):
    return lambda url, timeout: json.dumps(doc).encode()


def _reset_gate(doc):
    return R.registry_evidence("http://lane", opener=_opener_for(doc))


def test_armed_vars_make_reset_gate_refuse(latched, monkeypatch):
    monkeypatch.setenv("L5_SHADOW_ONLY", "0")
    monkeypatch.setenv("L5_BTC5M_LIVE", "ARMED_BY_OWNER")
    _active()
    doc = RUN.latched_registry_document(Ex(), REG.registry(Ex()))
    assert doc["submission_disabled"] is False
    with pytest.raises(Exception):
        _reset_gate(doc)


def test_clean_latched_document_passes_reset_gate(latched, monkeypatch):
    monkeypatch.setenv("L5_SHADOW_ONLY", "1")
    monkeypatch.delenv("L5_BTC5M_LIVE", raising=False)
    _active()
    doc = RUN.latched_registry_document(Ex(), REG.registry(Ex()))
    assert doc["readable"] is True and doc["orders"] == []
    assert doc["submission_disabled"] is True and doc["latched_resident"]
    assert _reset_gate(doc)["registry_live_orders"] == 0


def test_known_live_order_is_listed_and_refused(latched):
    _active()
    ex = Ex(rows={"c1": {"state": X.LIVE, "venue_order_id": "V1",
                         "market": "m", "side": "yes"}})
    doc = RUN.latched_registry_document(ex, REG.registry(ex))
    assert doc["readable"] is True and len(doc["orders"]) == 1
    with pytest.raises(R.ResetRefused, match="STILL_CLAIMS"):
        _reset_gate(doc)


@pytest.mark.parametrize("ex,why", [
    (Ex(ledger_ok=False), "LEDGER_UNREADABLE"),
    (Ex(halted="ORDER_UNCERTAIN"), "EXECUTOR_HALTED:ORDER_UNCERTAIN"),
    (Ex(rows={"c": {"state": X.UNCERTAIN, "venue_order_id": ""}}),
     "ORDER_UNCERTAIN"),
    (Ex(rows={"c": {"state": X.NEW, "venue_order_id": ""}}),
     "LIVE_ROW_WITHOUT_VENUE_ID"),
    (Ex(rows={"c": {"state": X.LIVE, "venue_order_id": "V",
                    "cancel_requested": True}}), "CANCEL_IN_FLIGHT"),
])
def test_uncertain_ledger_reads_unreadable(latched, ex, why):
    _active()
    doc = RUN.latched_registry_document(ex, REG.registry(ex))
    assert doc["readable"] is False and why in doc["unreadable_reasons"]
    assert "as_of_utc" not in doc
    with pytest.raises(R.ResetRefused, match="REGISTRY_UNREADABLE"):
        _reset_gate(doc)


@pytest.mark.parametrize("venue,why", [
    (None, "VENUE_NOT_YET_READ"),
    ({"ok": False, "at": NOW}, "VENUE_UNREADABLE"),
    ({"ok": True, "at": NOW - dt.timedelta(seconds=61), "own_open": 0},
     "VENUE_STALE"),
    ({"ok": True, "at": None, "own_open": 0}, "VENUE_STALE"),
    ({"ok": True, "at": NOW, "own_open": 0, "uncertain": True},
     "VENUE_UNCERTAIN_ROWS"),
    ({"ok": True, "at": NOW, "own_open": 1}, "VENUE_SHOWS_OWN_OPEN_ORDERS"),
])
def test_stale_or_uncertain_venue_reads_unreadable(latched, venue, why):
    _active(venue, configured=True)
    doc = RUN.latched_registry_document(Ex(), REG.registry(Ex()), now=NOW)
    assert doc["readable"] is False and why in doc["unreadable_reasons"]
    with pytest.raises(R.ResetRefused):
        _reset_gate(doc)


def test_venue_poll_failure_is_recorded_unreadable_never_empty(latched):
    ex = Ex()

    def bad():
        raise OSError("down")
    docs = []
    RUN.resident_while_latched(
        ex, lambda *a: None,
        sleep=lambda s: docs.append(RUN.latched_registry_document(
            ex, REG.registry(ex), now=NOW)),
        now=lambda: NOW, venue_read=bad, max_passes=2)
    assert docs and all(d["readable"] is False for d in docs)


def test_venue_poll_clean_and_fresh_reads_empty(latched):
    ex = Ex()
    docs = []
    RUN.resident_while_latched(
        ex, lambda *a: None,
        sleep=lambda s: docs.append(RUN.latched_registry_document(
            ex, REG.registry(ex), now=NOW)),
        now=lambda: NOW,
        venue_read=lambda: {"ok": True, "orders": [{"id": "OWNER_MANUAL"}]},
        max_passes=2)
    assert docs and all(d["readable"] is True and d["orders"] == []
                        for d in docs)


def test_venue_poll_own_order_reads_unreadable(latched):
    ex = Ex()
    docs = []
    RUN.resident_while_latched(
        ex, lambda *a: None,
        sleep=lambda s: docs.append(RUN.latched_registry_document(
            ex, REG.registry(ex), now=NOW)),
        now=lambda: NOW,
        venue_read=lambda: {"ok": True, "orders": [{"id": "OURS-1"}]},
        max_passes=2)
    assert docs and all("VENUE_SHOWS_OWN_OPEN_ORDERS"
                        in d["unreadable_reasons"] for d in docs)


def test_served_registry_over_http_is_fresh_while_latched(latched,
                                                          monkeypatch):
    monkeypatch.setattr(RUN, "account_lane_block", lambda ex, now: {})
    ex = Ex()
    httpd = RUN.serve_fills(ex, 0)
    try:
        url = "http://127.0.0.1:%d/%s" % (httpd.server_address[1],
                                          REG.REGISTRY_KEY)
        got = []

        def sleep(_):
            with urllib.request.urlopen(url, timeout=3) as r:
                got.append(json.loads(r.read()))
        RUN.resident_while_latched(ex, lambda *a: None, sleep=sleep,
                                   now=lambda: NOW, max_passes=3)
        assert len(got) == 2
        for d in got:
            assert d["readable"] is True and d["orders"] == []
            assert d["submission_disabled"] is True
            assert d["latched_resident"] is True
        assert _reset_gate(got[-1])["registry_live_orders"] == 0
    finally:
        httpd.shutdown()
