"""BTC5m stop: STORED STOPS SURVIVE CONFIGURATION CHANGES, and STOPPED_CLEAN
NEEDS THE VENUE (owner decisions, 2026-12-16).

Offline and deterministic, on the rig and the scripted watchdog record of
tests/test_l5_btc5m_stop_request.py. Proved here:

  (c) a stop that was stored keeps every new window closed across a restart
      with L5_BTC5M_BOUNDARY_STOP unset, under a new campaign id, with the
      watchdog silent, and with the state root re-pointed; only the explicit
      resume path removes it; and a lane that never stored a stop reads
      nothing but one lstat per candidate path, once;
  (d) STOPPED_CLEAN is reported only when the venue's open-order list holds
      none of our orders and every held market agrees with its position
      row under the campaign's own verification; otherwise
      STOPPED_UNRECONCILED (reasons given) or, for an own order still open
      at the venue, STOPPED_UNCLEAN through the existing halt path;
  (b) no payload reaching the lane can arm, un-pause, clear a latch or
      change a limit.

Nothing here is evidence about the hosting platform or the live venue.
"""
from __future__ import annotations

import datetime as dt
import json
import os

import pytest

from src import l5_btc5m_boundary_stop as BSTOP
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_stop_protocol as SP
from src import l5_btc5m_stop_reconcile as SRECON
from src import l5_btc5m_stop_request as SREQ
from src import l5_live_authorization as AUTH
from src import l5_persistent_mode as PMODE
from tests import test_l5_btc5m_boundary_stop as TB
from tests import test_l5_btc5m_stop_request as TS

UTC = dt.timezone.utc
M, WS, M2, WS2 = TS.M, TS.WS, TS.M2, TS.WS2
halt = TS.halt
NEW = TS.NEW
_clean = TS._clean                       # the same autouse reset


def prod_path():
    """Where the runner's main() keeps the record: beside the auth ledger."""
    return SREQ.default_path(os.path.dirname(os.environ[AUTH.LEDGER_ENV]))


@pytest.fixture
def lane(tmp_path, monkeypatch):
    """Switch ON, secret set; the durable path is configured per test with
    `at_prod_path` once the rig has set the authorization ledger."""
    monkeypatch.setenv(BSTOP.ENABLE_ENV, "ON")
    monkeypatch.setenv(SREQ.SECRET_ENV, TS.SECRET)
    monkeypatch.setattr(BSTOP, "DEFAULT_AUTH_LEDGER",
                        str(tmp_path / "default_root" / "auth.jsonl"))
    log = []
    return TS.Wd(monkeypatch), log


def at_prod_path(log):
    SREQ.configure(prod_path(), lambda k, d: log.append((k, d)))


def new_process(log, configure=True):
    BSTOP._reset_for_tests()
    SREQ._reset_for_tests()
    if configure:
        at_prod_path(log)


def stored_stop(tmp_path, monkeypatch, wd, log, finish=True):
    rig = TS.rig_for(tmp_path, monkeypatch)
    at_prod_path(log)
    wd.req = TS.stop_req()
    assert halt()["ok"] is True
    if finish:
        got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS,
                                     halt=halt)
        assert got["stop_state"] == SREQ.STOPPED_CLEAN
    assert os.path.exists(prod_path())
    return rig, SP.digest(wd.req)


def opens_nothing(rig, tmp_path, monkeypatch):
    n = len(rig.venue.sent)
    rep = TB.next_session(rig, tmp_path / "r", M2, WS2).run()
    assert rep["started"] is False and rep["reason"] == BSTOP.REASON
    monkeypatch.setenv(X.MARKET_ENV, M2)
    monkeypatch.setenv(X.NOT_AFTER_ENV, "2026-11-11T12:10:00Z")
    rig.venue.armed = True
    assert rig.ex.arming_refusal(M2, WS2 + dt.timedelta(seconds=5)) \
        == BSTOP.REASON
    rig.venue.armed = False
    assert len(rig.venue.sent) == n and rig.venue.armed is False


# ------------------------------------------------------------ pinned names
def test_the_record_location_is_the_runners():
    assert BSTOP.AUTH_LEDGER_ENV == AUTH.LEDGER_ENV
    assert BSTOP.DURABLE_NAME == SREQ.STATE_FILE
    assert BSTOP.SOURCE_DURABLE == SREQ.SOURCE_DURABLE
    assert BSTOP.SOURCE_DURABLE_UNREADABLE == SREQ.SOURCE_DURABLE_UNREADABLE
    src = open(RUN.__file__).read()
    assert 'os.getenv(AUTH.LEDGER_ENV) or "%s"' % BSTOP.DEFAULT_AUTH_LEDGER \
        in src
    assert "SREQ.configure(SREQ.default_path(root), emit)" in src
    assert BSTOP.durable_paths({}) == (
        "/state/btc5m/" + SREQ.STATE_FILE,)
    assert BSTOP.durable_paths({AUTH.LEDGER_ENV: "/vol/x/auth.jsonl"}) == (
        "/vol/x/" + SREQ.STATE_FILE, "/state/btc5m/" + SREQ.STATE_FILE)


# ------------------------------------------- (c) no stop was ever stored
def test_never_stored_switch_unset_is_one_lstat_per_path_and_silent(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(BSTOP, "DEFAULT_AUTH_LEDGER",
                        str(tmp_path / "default_root" / "auth.jsonl"))
    monkeypatch.setenv(AUTH.LEDGER_ENV, str(tmp_path / "a" / "auth.jsonl"))
    seen, real = [], os.lstat
    monkeypatch.setattr(BSTOP.os, "lstat",
                        lambda p: (seen.append(p), real(p))[1])
    opened = []
    monkeypatch.setattr(SREQ, "_load", lambda *a: opened.append(a))
    for _ in range(50):
        assert BSTOP.requested() is None
    assert seen == list(BSTOP.durable_paths())
    assert opened == [], "no record is opened when none exists"
    assert capsys.readouterr().out == ""
    assert SREQ.status()["state"] == SREQ.NONE and not SREQ.in_force()
    assert not os.listdir(tmp_path)


def test_never_stored_a_window_runs_identically(tmp_path, monkeypatch):
    """Switch unset, nothing stored: orders and fills equal the baseline
    (the same comparison the boundary-stop suite makes)."""
    monkeypatch.setattr(BSTOP, "DEFAULT_AUTH_LEDGER",
                        str(tmp_path / "default_root" / "auth.jsonl"))
    base = TS.TR.Rig(tmp_path / "a", monkeypatch, fill_at=dict(TB.FILL))
    base_rep = base.session.run()
    BSTOP._reset_for_tests()
    rig = TS.TR.Rig(tmp_path / "b", monkeypatch, fill_at=dict(TB.FILL))
    rep = rig.session.run()
    assert rig.venue.sent and TB.sent_shape(rig) == TB.sent_shape(base)
    assert rep["submitted"] == base_rep["submitted"]
    assert rep["fills_qty"] == base_rep["fills_qty"]
    assert not rig.kinds("L5_BTC5M_BOUNDARY_STOP")
    assert not os.path.exists(prod_path())
    assert RUN.boundary_stop_step(rig.ex, lambda *a: None,
                                  now=dt.datetime.now(UTC)) is None


# --------------------------------- (c) a stored stop, configuration changed
@pytest.mark.parametrize("finish", [True, False])
@pytest.mark.parametrize("change", [
    "SWITCH_UNSET", "SWITCH_OTHER_VALUE", "NEW_CAMPAIGN", "SECRET_REMOVED",
    "EVERYTHING"])
def test_a_stored_stop_survives_a_restart_with_changed_variables(
        tmp_path, monkeypatch, lane, change, finish, capsys):
    wd, log = lane
    rig, dig = stored_stop(tmp_path, monkeypatch, wd, log, finish=finish)
    before = open(prod_path(), "rb").read()
    # the new deployment: nothing in memory, the watchdog publishes nothing,
    # and the runner's main() does NOT configure or boot the stop module
    # when the switch is not ON
    wd.req = None
    if change in ("SWITCH_UNSET", "EVERYTHING"):
        monkeypatch.delenv(BSTOP.ENABLE_ENV)
    if change == "SWITCH_OTHER_VALUE":
        monkeypatch.setenv(BSTOP.ENABLE_ENV, "OFF")
    if change in ("NEW_CAMPAIGN", "EVERYTHING"):
        monkeypatch.setenv(SREQ.CAMPAIGN_ENV, NEW)
    if change in ("SECRET_REMOVED", "EVERYTHING"):
        monkeypatch.delenv(SREQ.SECRET_ENV)
    if change == "EVERYTHING":
        monkeypatch.delenv(BSTOP.STOP_FILE_ENV, raising=False)
    switch_on = BSTOP.enabled()
    new_process(log, configure=switch_on)
    if switch_on:
        b = SREQ.boot(lane_latched=False)
        assert b["stop_in_force"] is True and b["digest"] == dig
    got = BSTOP.requested()
    assert got is not None and got["source"] == SREQ.SOURCE_DURABLE
    assert SREQ.in_force()
    assert SREQ.status()["acknowledged_digest"] == dig
    if not switch_on:
        line = [ln for ln in capsys.readouterr().out.splitlines()
                if ln.startswith("L5_BTC5M_STOP_BOOT ")]
        assert len(line) == 1
        doc = json.loads(line[0].split(" ", 1)[1])
        assert doc["reason"] == "DURABLE_STOP_IN_FORCE_SWITCH_UNSET"
        assert doc["enabled"] is False and doc["stop_in_force"] is True
    opens_nothing(rig, tmp_path, monkeypatch)
    # the between-window step leaves the lane disarmed and the record a stop
    TB.armed_state(tmp_path, monkeypatch)
    step = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS2, halt=halt)
    assert step is not None and step["can_submit"] is False
    assert PMODE.read_state()["state"] == PMODE.MONITOR
    assert json.loads(open(prod_path()).read())["state"] in SREQ.TERMINAL
    if finish:
        assert open(prod_path(), "rb").read() == before
    # and the boot after that one, the same
    new_process(log, configure=switch_on)
    if switch_on:
        SREQ.boot(lane_latched=False)
    assert BSTOP.requested() is not None
    for _ in range(3):
        assert BSTOP.requested()["source"] == SREQ.SOURCE_DURABLE


def test_an_unreadable_record_is_a_stop_with_the_switch_unset(
        tmp_path, monkeypatch, lane, capsys):
    wd, log = lane
    rig = TS.rig_for(tmp_path, monkeypatch)
    os.makedirs(os.path.dirname(prod_path()), exist_ok=True)
    open(prod_path(), "w").write("{torn")
    monkeypatch.delenv(BSTOP.ENABLE_ENV)
    assert BSTOP.requested()["source"] == SREQ.SOURCE_DURABLE_UNREADABLE
    assert "STOP_RECORD_UNREADABLE" in capsys.readouterr().out
    opens_nothing(rig, tmp_path, monkeypatch)
    assert open(prod_path()).read() == "{torn"


def test_a_guard_that_fails_is_a_stop(tmp_path, monkeypatch, lane):
    wd, log = lane
    stored_stop(tmp_path, monkeypatch, wd, log)
    monkeypatch.delenv(BSTOP.ENABLE_ENV)
    new_process(log, configure=False)

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(SREQ, "guard", boom)
    assert BSTOP.requested()["source"] == BSTOP.SOURCE_DURABLE_UNREADABLE


def test_a_record_under_the_default_root_is_found_after_the_root_moves(
        tmp_path, monkeypatch, lane):
    """The stop was stored under the default state root; the authorization
    ledger is then pointed somewhere else."""
    wd, log = lane
    rig, dig = stored_stop(tmp_path, monkeypatch, wd, log)
    monkeypatch.setattr(BSTOP, "DEFAULT_AUTH_LEDGER",
                        os.environ[AUTH.LEDGER_ENV])
    stored_at = prod_path()
    monkeypatch.setenv(AUTH.LEDGER_ENV, str(tmp_path / "moved" / "auth.jsonl"))
    assert prod_path() != stored_at and not os.path.exists(prod_path())
    for on in (True, False):
        if on:
            new_process(log)                     # configured at the NEW root
            b = SREQ.boot(lane_latched=False)
            assert b["stop_in_force"] is True and b["digest"] == dig
            assert b["record_found_at_other_root"] is True
        else:
            monkeypatch.delenv(BSTOP.ENABLE_ENV)
            new_process(log, configure=False)
        assert BSTOP.requested()["source"] == SREQ.SOURCE_DURABLE
    assert not os.path.exists(prod_path())


# ------------------------------------------- (c) only the resume path ends it
def test_nothing_resumes_with_the_switch_unset_and_the_token_path_still_works(
        tmp_path, monkeypatch, lane, capsys):
    wd, log = lane
    rig, dig = stored_stop(tmp_path, monkeypatch, wd, log)
    wd.req = None
    TS.resume_env(monkeypatch, dig)              # a VALID token, new campaign
    monkeypatch.delenv(BSTOP.ENABLE_ENV)
    new_process(log, configure=False)
    assert BSTOP.requested()["source"] == SREQ.SOURCE_DURABLE
    assert '"resume": "RESUME_REQUIRES_THE_SWITCH_ON"' in \
        capsys.readouterr().out
    assert json.loads(open(prod_path()).read())["state"] == \
        SREQ.STOPPED_CLEAN
    # wrong token with the switch ON: still stopped
    monkeypatch.setenv(BSTOP.ENABLE_ENV, "ON")
    monkeypatch.setenv(SREQ.RESUME_TOKEN_ENV, "0" * 64)
    new_process(log)
    b = SREQ.boot(lane_latched=False)
    assert b["stop_in_force"] and b["resume"] == "RESUME_TOKEN_INVALID"
    # the explicit path: switch ON, the token for this digest and campaign
    TS.resume_env(monkeypatch, dig)
    new_process(log)
    PMODE_before = PMODE.read_state()
    b = SREQ.boot(lane_latched=False)
    assert b["stop_in_force"] is False and b["state"] == SREQ.RESUMED
    assert BSTOP.requested() is None
    assert PMODE.read_state() == PMODE_before, "a resume arms nothing"
    assert rig.venue.armed is False and rig.venue.sent == []
    # resumed stays resumed with the switch unset again (and is one read)
    monkeypatch.delenv(BSTOP.ENABLE_ENV)
    new_process(log, configure=False)
    for _ in range(3):
        assert BSTOP.requested() is None


# ------------------------------------------------ (c) the stop-file source
def test_a_stop_file_stop_is_stored_and_survives_its_variable_being_unset(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig = TS.rig_for(tmp_path, monkeypatch)
    at_prod_path(log)
    f = tmp_path / "STOP"
    f.write_text("")
    monkeypatch.setenv(BSTOP.STOP_FILE_ENV, str(f))
    b = SREQ.boot(lane_latched=False)
    assert b["stop_in_force"] and b["reason"] == "STOP_FILE_PRESENT"
    d = json.loads(open(prod_path()).read())
    assert d["source"] == BSTOP.SOURCE_FILE and d["stop_file"] == str(f)
    # variable and switch both removed; the file is still on the volume
    monkeypatch.delenv(BSTOP.STOP_FILE_ENV)
    monkeypatch.delenv(BSTOP.ENABLE_ENV)
    new_process(log, configure=False)
    assert BSTOP.requested()["source"] == SREQ.SOURCE_DURABLE
    opens_nothing(rig, tmp_path, monkeypatch)
    # a resume token does not end a stop-file stop
    monkeypatch.setenv(BSTOP.ENABLE_ENV, "ON")
    TS.resume_env(monkeypatch, "")
    new_process(log)
    b = SREQ.boot(lane_latched=False)
    assert b["stop_in_force"] and \
        b["resume"] == "RESUME_BY_REMOVING_THE_STOP_FILE"
    # the file removed, switch still unset: nothing resumes
    f.unlink()
    monkeypatch.delenv(BSTOP.ENABLE_ENV)
    new_process(log, configure=False)
    assert BSTOP.requested() is not None
    # removed, switch ON: the documented explicit action ends it
    monkeypatch.setenv(BSTOP.ENABLE_ENV, "ON")
    new_process(log)
    b = SREQ.boot(lane_latched=False)
    assert b["stop_in_force"] is False and b["resume"] == "STOP_FILE_REMOVED"
    assert BSTOP.requested() is None


def test_a_sigterm_is_never_stored(tmp_path, monkeypatch, lane):
    wd, log = lane
    rig = TS.rig_for(tmp_path, monkeypatch)
    at_prod_path(log)
    BSTOP.request(BSTOP.SOURCE_SIGTERM)
    SREQ.boot(lane_latched=False)
    RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS, halt=halt)
    assert not os.path.exists(prod_path())
    monkeypatch.delenv(BSTOP.ENABLE_ENV)
    new_process(log, configure=False)
    assert BSTOP.requested() is None


# ----------------------------------------- (d) STOPPED_CLEAN needs the venue
def held_then_stop(tmp_path, monkeypatch, wd, log):
    """The process dies mid-window holding a filled leg and working
    orders; the stop was acknowledged before it died."""
    rig = TS.rig_for(tmp_path, monkeypatch, fill_at=dict(TS.FILL))
    at_prod_path(log)
    arrive = TS.arrives_at(wd, 10.0)

    def book(t):
        if t >= 20.0:
            raise KeyboardInterrupt
        return arrive(t)
    rig.book = book
    BSTOP.set_active(True)
    with pytest.raises(KeyboardInterrupt):
        rig.session.run()
    BSTOP.set_active(False)
    assert rig.ex.pending_settlement() == [M]
    legs = rig.ex.inventory(M)
    assert any(v["qty"] > 0 for v in legs.values())
    TB.armed_state(tmp_path, monkeypatch)
    return rig, legs


def venue_row(legs, up=None, dn=None, market=M):
    return {"marketSlug": market,
            "qtyBoughtDecimal": str(legs["UP"]["qty"] if up is None else up),
            "qtySoldDecimal": str(legs["DOWN"]["qty"] if dn is None else dn)}


def step(rig, out=None):
    return RUN.boundary_stop_step(
        rig.ex, (lambda k, d: out.append((k, d))) if out is not None
        else (lambda *a: None), now=WS + dt.timedelta(seconds=40), halt=halt)


def test_clean_when_the_venue_agrees(tmp_path, monkeypatch, lane):
    wd, log = lane
    rig, legs = held_then_stop(tmp_path, monkeypatch, wd, log)
    rig.venue.positions = lambda: [venue_row(legs)]
    rig.venue.extra_open = [{"id": "someone-else", "clientOrderId": "manual",
                             "marketSlug": "another-market"}]
    got = step(rig)
    v = got["venue_reconciliation"]
    assert got["own_live_orders_before"] >= 1
    assert got["own_live_orders_after"] == 0
    assert v["read"] is True and v["own_open_at_venue"] == 0
    assert v["foreign_open_at_venue"] == 1, "not ours: reported, not judged"
    assert v["markets_checked"] == [M] and v["markets"][M] == {"agrees": True}
    assert v["unreconciled"] == [] and v["unclean"] == []
    assert got["stop_state"] == SREQ.STOPPED_CLEAN and not got["latched"]
    d = json.loads(open(prod_path()).read())
    assert d["state"] == SREQ.STOPPED_CLEAN
    assert d["final"]["venue_reconciliation"]["markets"][M]["agrees"] is True
    assert "unreconciled" not in d["final"]


@pytest.mark.parametrize("case,reason", [
    ("QTY_DIFFERS", "POSITION:%s:CAMPAIGN_PREVIOUS_WINDOW_DISAGREES_WITH_VENUE"
     % M),
    ("ONE_HUNDREDTH_OFF",
     "POSITION:%s:CAMPAIGN_PREVIOUS_WINDOW_DISAGREES_WITH_VENUE" % M),
    ("ROW_UNREADABLE",
     "POSITION:%s:CAMPAIGN_PREVIOUS_WINDOW_VENUE_ROW_UNREADABLE" % M),
    ("NO_ROW_NOT_SETTLED",
     "POSITION:%s:CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE" % M),
    ("TWO_ROWS", "POSITION:%s:CAMPAIGN_PREVIOUS_WINDOW_NOT_VERIFIABLE" % M),
    ("POSITIONS_RAISE",
     "POSITION:%s:CAMPAIGN_PREVIOUS_WINDOW_READ_FAILED" % M),
    ("UNEXPLAINED_ROW", "POSITION:%s:VENUE_POSITION_NOT_IN_LEDGER" % M2),
])
def test_unreconciled_when_the_venue_does_not_agree(
        tmp_path, monkeypatch, lane, case, reason):
    wd, log = lane
    rig, legs = held_then_stop(tmp_path, monkeypatch, wd, log)
    up = legs["UP"]["qty"]

    def raises():
        raise ConnectionError("venue read failed")
    rig.venue.positions = {
        "QTY_DIFFERS": lambda: [venue_row(legs, up=up * 2)],
        "ONE_HUNDREDTH_OFF": lambda: [venue_row(
            legs, up=up + X.D("0.01"))],
        "ROW_UNREADABLE": lambda: [{"marketSlug": M, "qtyBought": str(up)}],
        "NO_ROW_NOT_SETTLED": lambda: [],
        "TWO_ROWS": lambda: [venue_row(legs), venue_row(legs)],
        "POSITIONS_RAISE": raises,
        "UNEXPLAINED_ROW": lambda: [venue_row(legs), venue_row(
            legs, up="0.05", dn="0", market=M2)],
    }[case]
    out = []
    got = step(rig, out)
    assert reason in got["venue_reconciliation"]["unreconciled"]
    assert got["stop_state"] == SREQ.STOPPED_UNRECONCILED
    # stopped all the same: disarmed, own orders terminal, nothing sent, and
    # NOT the halt path (no latch written for a reconciliation gap)
    assert got["own_live_orders_after"] == 0 and got["disarmed"] is True
    assert got["unclean_reasons"] == [] and got["latched"] is False
    assert PMODE.read_state()["state"] == PMODE.MONITOR
    assert "L5_BTC5M_PERSISTENT_HALTED" not in [k for k, _d in out]
    d = json.loads(open(prod_path()).read())
    assert d["state"] == SREQ.STOPPED_UNRECONCILED
    assert reason in d["final"]["unreconciled"]
    st = SREQ.status()
    assert st["state"] == SREQ.STOPPED_UNRECONCILED
    assert reason in st["final"]["unreconciled"]
    opens_nothing(rig, tmp_path, monkeypatch)
    # never upgraded by a later step or a later boot
    assert SREQ.finalize(True, {}, WS2) == SREQ.STOPPED_UNRECONCILED
    new_process(log)
    assert SREQ.boot(lane_latched=False)["state"] == SREQ.STOPPED_UNRECONCILED


def test_unreconciled_when_the_open_order_list_cannot_be_read(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig, legs = held_then_stop(tmp_path, monkeypatch, wd, log)
    rig.venue.positions = lambda: [venue_row(legs)]
    got0 = rig.ex.end_of_window(M)           # the cancels are confirmed
    assert not got0.get("still_open") and not got0.get("unresolved")

    def raises():
        raise ConnectionError("venue read failed")
    rig.venue.open_orders = raises
    got = step(rig)
    v = got["venue_reconciliation"]
    assert v["read"] is False and v["own_open_at_venue"] is None
    assert "VENUE_OPEN_ORDERS_UNREADABLE:ConnectionError" in v["unreconciled"]
    assert got["stop_state"] == SREQ.STOPPED_UNRECONCILED


def test_unreconciled_without_a_venue_client(tmp_path, monkeypatch, lane):
    """A boot that never armed holds no transport: nothing can be read, so
    nothing is called clean."""
    wd, log = lane
    rig = TS.rig_for(tmp_path, monkeypatch)
    at_prod_path(log)
    wd.req = TS.stop_req()
    halt()
    rig.ex.transport = None
    got = RUN.boundary_stop_step(rig.ex, lambda *a: None, now=WS, halt=halt)
    assert got["venue_reconciliation"]["unreconciled"] == [
        "VENUE_NOT_READ:TRANSPORT_MISSING"]
    assert got["stop_state"] == SREQ.STOPPED_UNRECONCILED
    assert got["latched"] is False


def test_an_own_order_still_open_at_the_venue_is_unclean_and_latches(
        tmp_path, monkeypatch, lane):
    """The ledger read every order terminal, but the venue's open list
    still shows one of ours: cancellation is not venue-confirmed."""
    wd, log = lane
    rig, legs = held_then_stop(tmp_path, monkeypatch, wd, log)
    rig.venue.positions = lambda: [venue_row(legs)]
    mine = sorted(r["venue_order_id"] for r in rig.ex.orders().values()
                  if r.get("venue_order_id"))[0]
    rig.venue.extra_open = [{"id": mine, "marketSlug": M}]
    out = []
    got = step(rig, out)
    assert got["own_live_orders_after"] == 0, "the ledger thought it was done"
    assert got["venue_reconciliation"]["own_open_at_venue"] == 1
    assert got["unclean_reasons"] == ["OWN_ORDER_OPEN_AT_VENUE:1"]
    assert got["stop_state"] == SREQ.STOPPED_UNCLEAN and got["latched"]
    assert PMODE.read_state()["state"] in PMODE.LATCHED
    assert "L5_BTC5M_PERSISTENT_HALTED" in [k for k, _d in out]


def test_a_halt_still_wins_and_no_venue_read_stands_in_front_of_it(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig, legs = held_then_stop(tmp_path, monkeypatch, wd, log)
    reads = []
    rig.venue.positions = lambda: reads.append(1) or [venue_row(legs)]
    wd.mode = "halt"
    out = []
    got = step(rig, out)
    assert got["latched"] is True and got["clean"] is False
    assert got["stop_state"] == SREQ.STOPPED_UNCLEAN
    assert PMODE.read_state()["state"] in PMODE.LATCHED
    halted = [d for k, d in out if k == "L5_BTC5M_PERSISTENT_HALTED"]
    assert halted and halted[0]["source"] == "WATCHDOG"
    assert reads == [], "the halt path ran before any reconciliation read"


def test_resume_from_unreconciled_needs_the_same_token_and_arms_nothing(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig, legs = held_then_stop(tmp_path, monkeypatch, wd, log)
    rig.venue.positions = lambda: []
    assert step(rig)["stop_state"] == SREQ.STOPPED_UNRECONCILED
    dig = SP.digest(wd.req)
    wd.req = None
    new_process(log)
    assert SREQ.boot(lane_latched=False)["resume"] == "RESUME_NOT_REQUESTED"
    TS.resume_env(monkeypatch, dig)
    new_process(log)
    armed, sent = rig.venue.armed, len(rig.venue.sent)
    b = SREQ.boot(lane_latched=False)
    assert b["state"] == SREQ.RESUMED
    assert (rig.venue.armed, len(rig.venue.sent)) == (armed, sent)
    resumed = TS.kinds(log, "L5_BTC5M_STOP_RESUMED")[-1]
    assert resumed["from_state"] == SREQ.STOPPED_UNRECONCILED
    assert PMODE.read_state()["state"] == PMODE.MONITOR


def test_the_reconciliation_module_only_reads():
    code = open(SRECON.__file__).read().split('"""', 2)[2]
    for forbidden in ("write_state", "enter_armed", "clear_latch", ".arm(",
                      ".submit(", ".cancel(", "end_of_window", "urlopen",
                      "l5_persistent_mode", "l5_halt_gate", "os.environ",
                      "open(", ".settle(", ".stop("):
        assert forbidden not in code, forbidden
    calls = {ln.split("t.")[1].split("(")[0] for ln in code.splitlines()
             if " t." in ln and "(" in ln.split("t.")[1]}
    assert calls == {"open_orders_body", "positions_body"}
    src = open(RUN.__file__).read()
    assert "session_cls._verify_unsettled(shim, m)" in code
    assert "def _verify_unsettled(self, m: str)" in src
    df = open("deploy/l5_btc5m_live/Dockerfile").read()
    assert "COPY src/l5_btc5m_stop_reconcile.py" in df


# ------------------------------- (b) no payload arms, un-pauses or clears
EVIL = [
    {"action": "ARM"}, {"action": "RESUME_AFTER_STOP"},
    {"action": "CLEAR_HALT"}, {"action": "UNPAUSE"},
    {"action": SP.ACTION_STOP, "arm": True},
    {"action": SP.ACTION_STOP, "state": "ARMED"},
    {"action": SP.ACTION_STOP, "halt": False},
    {"action": SP.ACTION_STOP, "L5_BTC5M_MAX_USD": "1000"},
    {"action": SP.ACTION_STOP, "resume_token": "x" * 64},
]


@pytest.mark.parametrize("state", [PMODE.MONITOR, PMODE.HALTED,
                                   PMODE.STOPPED, PMODE.ARMED])
def test_no_signed_payload_can_arm_unpause_clear_or_change_anything(
        tmp_path, monkeypatch, lane, state):
    """Every payload below carries a VALID MAC from the right secret."""
    wd, log = lane
    rig = TS.rig_for(tmp_path, monkeypatch)
    at_prod_path(log)
    p = TB.armed_state(tmp_path, monkeypatch, state)
    before, env_before = p.read_bytes(), dict(os.environ)
    for n, extra in enumerate(EVIL):
        r = {"action": SP.ACTION_STOP, "campaign_id": TS.CAMPAIGN,
             "nonce": "nonce-%04d" % n, "reason": "x",
             "issued_utc": (TS.real_now()
                            - dt.timedelta(seconds=5)).isoformat()}
        r.update(extra)
        r["hmac"] = SP.sign(r, TS.SECRET)
        wd.req = r
        assert halt()["ok"] is True
        assert BSTOP.requested() is None, extra
    assert len(TS.kinds(log, "L5_BTC5M_STOP_REQUEST_IGNORED")) == len(EVIL)
    assert TS.kinds(log, "L5_BTC5M_STOP_ACK") == []
    # a genuine stop is then accepted -- and it changes none of this either
    wd.req = TS.stop_req()
    halt()
    assert BSTOP.requested() is not None
    assert p.read_bytes() == before, "the lane's state record is untouched"
    assert dict(os.environ) == env_before, "no variable or limit changed"
    assert rig.venue.armed is False and rig.venue.sent == []
    assert rig.venue.cancelled == []


def test_a_stop_request_cannot_resume_and_a_resume_token_is_not_a_stop(
        tmp_path, monkeypatch, lane):
    wd, log = lane
    rig, dig = stored_stop(tmp_path, monkeypatch, wd, log)
    token = SP.resume_token(dig, NEW, TS.SECRET)
    # the token presented as a request MAC, and as a request field
    for r in (dict(TS.stop_req(nonce="nonce-0002"), hmac=token),
              {"action": SP.ACTION_RESUME, "campaign_id": NEW,
               "stop_digest": dig, "hmac": token}):
        wd.req = r
        halt()
    assert SREQ.in_force() and BSTOP.requested() is not None
    assert json.loads(open(prod_path()).read())["state"] == SREQ.STOPPED_CLEAN
    # a stop MAC is not a resume token
    monkeypatch.setenv(SREQ.CAMPAIGN_ENV, NEW)
    monkeypatch.setenv(SREQ.RESUME_EXPECT_ENV, dig)
    monkeypatch.setenv(SREQ.RESUME_TOKEN_ENV, TS.stop_req()["hmac"])
    new_process(log)
    assert SREQ.boot(lane_latched=False)["resume"] == "RESUME_TOKEN_INVALID"
    # a lane latch is never cleared by a resume
    TS.resume_env(monkeypatch, dig)
    p = TB.armed_state(tmp_path, monkeypatch, PMODE.HALTED)
    before = p.read_bytes()
    new_process(log)
    b = SREQ.boot(lane_latched=True)
    assert b["stop_in_force"] and b["resume"] == \
        "RESUME_REFUSED_LANE_LATCHED_OR_UNREADABLE"
    assert p.read_bytes() == before


def test_the_stop_modules_name_no_arming_or_limit_surface():
    for mod in (BSTOP, SREQ, SP, SRECON):
        code = open(mod.__file__).read().split('"""', 2)[2]
        for forbidden in ("write_state", "enter_armed", "clear_latch",
                          ".arm(", ".submit(", ".cancel(", "urlopen",
                          "l5_persistent_mode", "l5_halt_gate",
                          "os.environ[", "putenv",
                          "MAX_USD", "LOSS_LIMIT"):
            assert forbidden not in code, (mod.__name__, forbidden)


def raw_replies(rig, orders, positions):
    """Real GET decoders, fake endpoint. No network or credentials."""
    from src.l5_pmus_transport import PmusTransport
    from types import SimpleNamespace

    def get(path):
        return {"/v1/orders/open": orders, "/v1/portfolio/positions": positions}[path]

    client = SimpleNamespace(_get=get)
    for name in ("positions", "positions_body", "open_orders", "open_orders_body"):
        setattr(rig.venue, name, getattr(PmusTransport, name).__get__(client))


_EMPTY_POS = {"positions": {}, "eof": True, "nextCursor": ""}
_EMPTY_ORDERS = {"orders": []}


@pytest.mark.parametrize("orders", [
    None, {}, {"orders": None}, {"orders": [], "nextCursor": "next"},
    {"orders": [], "eof": False}, {"orders": [], "openOrders": []},
    {"orders": [{"marketSlug": M}]}, {"orders": [{"marketSlug": M, "id": " "}]},
    {"orders": [{"marketSlug": M, "id": "other", "orderId": "another"}]},
    {"orders": [{"id": "other"}]}, {"orders": [{"marketSlug": M, "id": 42}]},
    {"orders": [{"id":"other", "marketSlug":M}, {"id":"other", "marketSlug":M}]},
    {"orders": [], "nextCursor": 0}])
def test_no_clean_stop_on_bad_open_list(tmp_path, monkeypatch, lane, orders):
    rig, _ = stored_stop(tmp_path, monkeypatch, *lane, finish=False)
    raw_replies(rig, orders, _EMPTY_POS)
    got = step(rig)
    assert got["ledger_orders_clear"] is True
    assert got["clean"] is False
    assert got["stop_state"] == SREQ.STOPPED_UNRECONCILED
    assert got["disarmed"] and not got["latched"]
    assert not got["venue_reconciliation"]["read"]
    assert got["venue_reconciliation"]["own_open_at_venue"] is None
    new_process(lane[1])
    SREQ.boot(lane_latched=False)
    assert SREQ.status()["state"] == SREQ.STOPPED_UNRECONCILED


@pytest.mark.parametrize("positions", [
    None, {}, {"positions": {}}, {"eof": True, "positions": None},
    {"positions": [], "eof": False}, {"positions": {}, "eof": True, "nextCursor": "more"},
    {"positions": [], "eof": True, "nextCursor": False},
    {"positions": {M: None}, "eof": True}, {"positions": [{}], "eof": True},
    {"positions": {M: {"marketSlug": "elsewhere"}}, "eof": True},
    {"positions": [{"slug": M, "qtyBoughtDecimal": ".1", "qtySoldDecimal": "0"}], "eof": True},
    {"positions": [{"market_slug": M, "qtyBoughtDecimal": ".1", "qtySoldDecimal": "0"}], "eof": True},
    {"positions": {M: {"qtyBoughtDecimal": "0", "qtySoldDecimal": "0", "netPositionDecimal": ".1"}}, "eof": True},
    {"positions": {M: {"qtyBoughtDecimal": "1e-500", "qtySoldDecimal": "0"}}, "eof": True}])
def test_no_clean_stop_on_bad_or_unexplained_positions(tmp_path, monkeypatch, lane, positions):
    rig, _ = stored_stop(tmp_path, monkeypatch, *lane, finish=False)
    raw_replies(rig, _EMPTY_ORDERS, positions)
    got = step(rig)
    assert got["ledger_orders_clear"] is True
    assert got["clean"] is False
    assert got["stop_state"] == SREQ.STOPPED_UNRECONCILED
    assert got["disarmed"] and not got["latched"]
    assert got["venue_reconciliation"]["unreconciled"]


@pytest.mark.parametrize("broken", ["cursor", "alias", "two_lists", "missing_market", "malformed_sibling"])
def test_known_open_order_still_latches_on_damaged_page(tmp_path, monkeypatch, lane, broken):
    rig, legs = held_then_stop(tmp_path, monkeypatch, *lane)
    mine = next(r["venue_order_id"] for r in rig.ex.orders().values() if r.get("venue_order_id"))
    row = {"id": mine, "marketSlug": M}
    body = {"orders": [row]}
    if broken == "cursor":
        body["nextCursor"] = "more"
    elif broken == "alias":
        row.update(id="not-ours", orderId=mine)
    elif broken == "two_lists":
        body = {"orders": [{"id": "other", "marketSlug": M}], "openOrders": [row]}
    elif broken == "missing_market":
        del row["marketSlug"]
    else:
        body["orders"].insert(0, None)
    raw_replies(rig, body, {"positions": [venue_row(legs)], "eof": True})
    got = step(rig)
    assert got["ledger_orders_clear"] is True
    assert got["clean"] is False
    assert got["stop_state"] == SREQ.STOPPED_UNCLEAN
    assert got["latched"] and got["disarmed"]
    assert got["venue_reconciliation"]["unreconciled"]
    assert not got["venue_reconciliation"]["read"]


@pytest.mark.parametrize("positions", [_EMPTY_POS, {"positions": [], "eof":True},
    {"positions": {M: {"qtyBoughtDecimal":"0", "qtySoldDecimal":"0", "netPositionDecimal":"0"}}, "eof":True}])
def test_whole_pages_and_foreign_order_clean(tmp_path, monkeypatch, lane, positions):
    rig, _ = stored_stop(tmp_path, monkeypatch, *lane, finish=False)
    raw_replies(rig, {"openOrders": [{"id": "other", "marketSlug": "foreign"}]}, positions)
    got = step(rig)
    assert got["ledger_orders_clear"] is True
    assert got["clean"] is True
    assert got["stop_state"] == SREQ.STOPPED_CLEAN
    assert got["venue_reconciliation"]["foreign_open_at_venue"] == 1
    assert not rig.venue.sent
