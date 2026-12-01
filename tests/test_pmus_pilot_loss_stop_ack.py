"""Owner acknowledgement of the campaign loss latch (owner 2026-12-01).

LIVE 2026-12-01 05:26:30Z: the Route B locked deployment set the campaign
stop to $3 while the lock was "1", so the campaign marker was still the
Configuration D window (2026-11-30T16:30Z). That campaign's realized -$7.15
latched `pilot_loss_stop`, a latch that survives restarts and window changes
and had no clearing mechanism. These tests replay that sequence and pin the
acknowledgement rules: exact latch + campaign, owner variable, plain lock
only, single use (persisted), the acknowledged campaign closed for good (no
budget replenished), nothing else reset, no clearing on a window change.
"""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_two_sided import FakeVenue

D_START = 1796056200.0                       # 2026-11-30T16:30:00Z (Config D)
D_WIN = "window:2026-11-30T16:30:00Z/2026-11-30T20:23:00Z"
B_START = 1796167800.0                       # 2026-12-01T23:30:00Z (Route B)
B_WIN = "window:2026-12-01T23:30:00Z/2026-12-02T05:30:00Z"
B2_START = 1796254200.0                      # 2026-12-02T23:30:00Z
B2_WIN = "window:2026-12-02T23:30:00Z/2026-12-03T05:30:00Z"
SLUG = "aec-nba-bos-dal-2026-12-01"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(R, "ON", True)
    monkeypatch.setattr(M, "PILOT_SINCE", None)
    monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING", False)
    for env in (M.SUBMISSION_LOCK_ENV, M.PILOT_LOSS_STOP_ACK_ENV,
                M.SAFETY_LATCH_ACK_ENV):
        monkeypatch.delenv(env, raising=False)


def boot(tmp_path, monkeypatch, lock, stop, now):
    """A process start: lock variable, campaign stop, wall clock."""
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, lock)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D(stop))
    monkeypatch.setattr(M.time, "time", lambda: now)
    v = FakeVenue()
    v.bid, v.ask = D("0.48"), D("0.50")
    return M.Engine(v, M.Book(tmp_path / "s.json"))


def meter(e, net):
    e._pilot = {"realized_net_usd": net, "open_residual_worst_usd": "0",
                "unconfirmed": []}
    e._pilot_at = time.monotonic()


def ack(monkeypatch, value):
    monkeypatch.setenv(M.PILOT_LOSS_STOP_ACK_ENV, value)


def logs(capsys, kind):
    out = []
    for ln in capsys.readouterr().out.splitlines():
        if ln.startswith("PMUS_TWO_SIDED "):
            try:
                j = json.loads(ln.split(" ", 1)[1])
            except ValueError:
                continue
            if j.get("kind") == kind:
                out.append(j)
    return out


def production_latch(tmp_path, monkeypatch, legacy=False):
    """Config D window, relock, then the $3 Route B deploy under lock=1:
    the old campaign's -7.15 latches. Returns the engine and the latch."""
    e = boot(tmp_path, monkeypatch, D_WIN, "15", D_START + 60)
    assert e.since == D_START
    meter(e, "-7.152400")
    assert e.pilot_block() is None                   # inside the $15 stop
    e = boot(tmp_path, monkeypatch, "1", "15", D_START + 14000)   # relock
    e = boot(tmp_path, monkeypatch, "1", "3", 1796103000.0)  # Route B deploy
    assert e.since == D_START                        # stale marker kept
    meter(e, "-7.152400")
    assert e.pilot_block() == "pilot_loss_stop"
    lt = e.b.d["pilot_loss_stop"]
    assert lt["net"] == "-7.152400" and lt["since"] == D_START
    if legacy:                                       # as written in prod
        lt = {"t": lt["t"], "net": lt["net"]}
        e.b.d["pilot_loss_stop"] = lt
        e.b.save()
    return e, lt


def good(lt, since=D_START):
    return "%s|%s" % (lt["t"], int(since))


# ----------------------------------------------- the deployment sequence
def test_blocker_reproduced_window_change_never_clears(tmp_path,
                                                       monkeypatch):
    e, lt = production_latch(tmp_path, monkeypatch)
    # arming the new window without an acknowledgement: latch persists
    e = boot(tmp_path, monkeypatch, B_WIN, "3", B_START + 60)
    assert e.since == B_START
    meter(e, "0")
    assert e.b.d["pilot_loss_stop"] == lt
    assert e.pilot_block() == "pilot_loss_stop"
    assert e.final_gate(SLUG, "YES", D("0.47"), D("2"), "rn1_open") == \
        "campaign_loss_stop:pilot_loss_stop"


@pytest.mark.parametrize("legacy", [False, True])
def test_full_sequence_with_acknowledgement(tmp_path, monkeypatch, capsys,
                                            legacy):
    e, lt = production_latch(tmp_path, monkeypatch, legacy=legacy)
    capsys.readouterr()
    ack(monkeypatch, good(lt))
    e = boot(tmp_path, monkeypatch, "1", "3", 1796104000.0)
    meter(e, "-7.152400")
    # cleared, but the old campaign is closed: still no opening, and the
    # -7.15 does NOT re-latch (which would block the next window)
    assert e.pilot_block() == "pilot_campaign_closed_by_ack"
    assert e.b.d["pilot_loss_stop"] is None
    rec = e.b.d["pilot_loss_stop_acks"][0]
    assert rec["latch"] == lt and rec["campaign_since"] == D_START
    assert rec["legacy_latch_without_campaign"] is legacy
    got = logs(capsys, "PILOT_LOSS_STOP_ACKNOWLEDGED")
    assert len(got) == 1 and got[0]["latch"]["net"] == "-7.152400"
    for _ in range(3):
        assert e.pilot_block() == "pilot_campaign_closed_by_ack"
    assert e.b.d["pilot_loss_stop"] is None
    # restart, still locked: still closed, ack not re-applied
    e = boot(tmp_path, monkeypatch, "1", "3", 1796105000.0)
    meter(e, "-7.152400")
    assert e.pilot_block() == "pilot_campaign_closed_by_ack"
    assert len(e.b.d["pilot_loss_stop_acks"]) == 1
    # the authorized window: new marker, fresh meter, the full $3 only
    e = boot(tmp_path, monkeypatch, B_WIN, "3", B_START + 60)
    assert e.since == B_START
    meter(e, "0")
    assert e.pilot_block() is None
    assert e.final_gate(SLUG, "YES", D("0.47"), D("2"), "rn1_open") is None
    assert e.b.d["pilot_loss_stop_acks"][0]["latch"] == lt   # record kept


def test_nothing_before_the_new_meter_exists(tmp_path, monkeypatch):
    e, lt = production_latch(tmp_path, monkeypatch)
    ack(monkeypatch, good(lt))
    e = boot(tmp_path, monkeypatch, "1", "3", 1796104000.0)
    meter(e, "-7.152400")
    e.pilot_block()
    e = boot(tmp_path, monkeypatch, B_WIN, "3", B_START + 60)
    assert e.pilot_block() == "pilot_meter_unavailable"
    assert e.final_gate(SLUG, "YES", D("0.47"), D("2"), "rn1_open") == \
        "campaign_loss_stop:pilot_meter_unavailable"


# ------------------------------------------------ invalid acknowledgements
@pytest.mark.parametrize("make,why", [
    (lambda lt: "", None),
    (lambda lt: lt["t"], "malformed"),
    (lambda lt: "%s|" % lt["t"], "malformed"),
    (lambda lt: "%s|abc" % lt["t"], "malformed"),
    (lambda lt: "%s|%s|x" % (lt["t"], int(D_START)), "malformed"),
    (lambda lt: "2026-12-01T05:26:30+00:00|%s" % int(D_START),
     "latch_timestamp_mismatch"),
    (lambda lt: "%s|%s" % (lt["t"], int(B_START)), "campaign_mismatch"),
    (lambda lt: "yes", "malformed"),
])
def test_wrong_acknowledgements_change_nothing(tmp_path, monkeypatch,
                                               capsys, make, why):
    e, lt = production_latch(tmp_path, monkeypatch)
    capsys.readouterr()
    v = make(lt)
    if v:
        ack(monkeypatch, v)
    e = boot(tmp_path, monkeypatch, "1", "3", 1796104000.0)
    meter(e, "-7.152400")
    assert e.pilot_block() == "pilot_loss_stop"
    assert e.b.d["pilot_loss_stop"] == lt
    assert not e.b.d.get("pilot_loss_stop_acks")
    rej = logs(capsys, "PILOT_LOSS_STOP_ACK_REJECTED")
    if why is None:
        assert rej == []
    else:
        assert [r["reason"] for r in rej] == [why]     # logged once


@pytest.mark.parametrize("lock,now", [
    (B_WIN, B_START - 3600),          # window not started (fully locked)
    (B_WIN, B_START + 60),            # inside the window
    (B_WIN, B_START + 86400),         # window ended
    ("0", 1796104000.0),              # unlocked
])
def test_only_a_plain_lock_clears(tmp_path, monkeypatch, capsys, lock, now):
    e, lt = production_latch(tmp_path, monkeypatch, legacy=False)
    capsys.readouterr()
    ack(monkeypatch, good(lt))
    e = boot(tmp_path, monkeypatch, lock, "3", now)
    meter(e, "0")
    e.pilot_block()
    assert e.b.d["pilot_loss_stop"] == lt
    assert [r["reason"] for r in logs(
        capsys, "PILOT_LOSS_STOP_ACK_REJECTED")] == ["submissions_not_locked"]


def test_consumed_ack_is_never_reused_after_restart(tmp_path, monkeypatch,
                                                    capsys):
    e, lt = production_latch(tmp_path, monkeypatch)
    ack(monkeypatch, good(lt))
    e = boot(tmp_path, monkeypatch, "1", "3", 1796104000.0)
    meter(e, "-7.152400")
    e.pilot_block()
    assert e.b.d["pilot_loss_stop"] is None
    # a second latch with the same text cannot be cleared by the old value
    e.b.d["pilot_loss_stop"] = dict(lt)
    e.b.save()
    capsys.readouterr()
    e = boot(tmp_path, monkeypatch, "1", "3", 1796105000.0)
    meter(e, "-7.152400")
    assert e.pilot_block() == "pilot_loss_stop"
    assert [r["reason"] for r in logs(
        capsys, "PILOT_LOSS_STOP_ACK_REJECTED")] == ["already_consumed"]
    assert len(e.b.d["pilot_loss_stop_acks"]) == 1


def test_stale_ack_cannot_preclear_a_later_latch(tmp_path, monkeypatch,
                                                 capsys):
    e, lt = production_latch(tmp_path, monkeypatch)
    ack(monkeypatch, good(lt))
    e = boot(tmp_path, monkeypatch, "1", "3", 1796104000.0)
    meter(e, "-7.152400")
    e.pilot_block()
    # Route B window: a genuine $3 loss latches under the new campaign
    e = boot(tmp_path, monkeypatch, B_WIN, "3", B_START + 600)
    meter(e, "-3.0100")
    assert e.pilot_block() == "pilot_loss_stop"
    lt2 = e.b.d["pilot_loss_stop"]
    assert lt2["since"] == B_START and lt2["net"] == "-3.0100"
    # the old (stale) value is still set: it does nothing
    e = boot(tmp_path, monkeypatch, "1", "3", B_START + 30000)
    meter(e, "-3.0100")
    assert e.pilot_block() == "pilot_loss_stop"
    assert e.b.d["pilot_loss_stop"] == lt2


# ------------------------------------- genuine loss, later windows, budget
def test_genuine_loss_persists_across_window_transitions(tmp_path,
                                                         monkeypatch,
                                                         capsys):
    e = boot(tmp_path, monkeypatch, B_WIN, "3", B_START + 60)
    meter(e, "-1.00")
    assert e.pilot_block() is None
    meter(e, "-3.00")
    assert e.pilot_block() == "pilot_loss_stop"
    lt = e.b.d["pilot_loss_stop"]
    # window 2 (any stop): still latched; restarts keep it
    for lock, now in ((B2_WIN, B2_START + 60), (B2_WIN, B2_START + 120),
                      ("1", B2_START + 90000)):
        e = boot(tmp_path, monkeypatch, lock, "3", now)
        meter(e, "0")
        assert e.pilot_block() == "pilot_loss_stop"
        assert e.b.d["pilot_loss_stop"] == lt
    # acknowledgement naming the Route B campaign, under a plain lock
    ack(monkeypatch, good(lt, B_START))
    e = boot(tmp_path, monkeypatch, "1", "3", B2_START + 90000)
    meter(e, "0")
    e.pilot_block()
    assert e.b.d["pilot_loss_stop"] is None


def test_acknowledged_campaign_is_never_replenished(tmp_path, monkeypatch):
    """Re-arming the SAME window after an acknowledgement keeps the same
    marker: the campaign stays closed, its loss is not forgiven."""
    e = boot(tmp_path, monkeypatch, B_WIN, "3", B_START + 60)
    meter(e, "-3.00")
    e.pilot_block()
    lt = e.b.d["pilot_loss_stop"]
    ack(monkeypatch, good(lt, B_START))
    e = boot(tmp_path, monkeypatch, "1", "3", B_START + 30000)
    meter(e, "-3.00")
    e.pilot_block()
    assert e.b.d["pilot_loss_stop"] is None
    e = boot(tmp_path, monkeypatch, B_WIN, "3", B_START + 600)
    assert e.since == B_START
    meter(e, "0")                                  # even a clean meter
    assert e.pilot_block() == "pilot_campaign_closed_by_ack"
    assert e.final_gate(SLUG, "YES", D("0.47"), D("2"), "rn1_open") == \
        "campaign_loss_stop:pilot_campaign_closed_by_ack"
    # a completion is never blocked by the campaign stop
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("2"), D("0.94")
    assert e.final_gate(SLUG, "NO", D("0.47"), D("2"),
                        "two_sided_complete") is None


# ------------------------------------------------ nothing else is touched
def test_other_latches_and_loss_records_are_untouched(tmp_path, monkeypatch):
    e, lt = production_latch(tmp_path, monkeypatch)
    safety = {"id": "2026-12-01T05:00:00+00:00", "why": "position_mismatch",
              "detail": {}}
    e.b.d["safety_latch"] = safety
    e.b.d["daily_loss"] = {"day": "2026-12-01", "stopped": True}
    e.b.save()
    before = json.loads(json.dumps(e.b.d, default=str))
    ack(monkeypatch, good(lt))
    e = boot(tmp_path, monkeypatch, "1", "3", 1796104000.0)
    meter(e, "-7.152400")
    e.pilot_block()
    after = e.b.d
    assert after["safety_latch"] == safety
    assert after["daily_loss"] == before["daily_loss"]
    changed = {k for k in set(before) | set(after)
               if json.dumps(before.get(k), default=str) !=
               json.dumps(after.get(k), default=str)}
    assert changed == {"pilot_loss_stop", "pilot_loss_stop_acks"}
    # the safety latch ack variable is a different key: ours never clears it
    assert e.safety_latch() == safety


def test_disabled_stop_ignores_the_variable(tmp_path, monkeypatch):
    e, lt = production_latch(tmp_path, monkeypatch)
    ack(monkeypatch, good(lt))
    e = boot(tmp_path, monkeypatch, "1", "0", 1796104000.0)
    e.pilot_block()
    assert e.b.d["pilot_loss_stop"] == lt
