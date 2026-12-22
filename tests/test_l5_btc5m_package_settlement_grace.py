"""Offline package-boundary tests. No service, account or signing keys."""
import datetime as dt
import json
from unittest.mock import patch

import pytest
from scripts import l5_btc5m_arming_package as P
from src import l5_btc5m_hard_expiry as HX

START = dt.datetime(2026, 12, 22, 23, 30, tzinfo=dt.timezone.utc)
SLOTS = [START + i * P.WINDOW for i in range(12)]
END = START + dt.timedelta(hours=1)
ISSUED = START - dt.timedelta(minutes=30)
LATE = END + dt.timedelta(minutes=15)
SHA = "1234abcd" * 5
ENV = "L5_PERSISTENT_ENVELOPE"
APPR = "L5_CAMPAIGN_APPROVAL_BTC5M"
HALT = "L5_BTC5M_CAMPAIGN_LOSS_HALT"
PROBE = "L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"
BASE = dict(t0=START, deployment="offline", issued=ISSUED, n=12, loss_usd="0.25")
GRACE = dict(hard_expiry=END, grace_watchdog_expiry=P._z(END), release_sha=SHA,
             settlement_grace_minutes=15)


@pytest.fixture(autouse=True)
def isolate():
    with patch.object(P, "STAGE_TABLE", None):
        yield


def build(**kw):
    return P.build(campaign_id="test", **BASE, **dict(GRACE, **kw))


def validate(pkg, **kw):
    return P.validate(pkg, **BASE, **dict(GRACE, **kw))


def edit(pkg, key, field, value):
    doc = json.loads(pkg[key])
    if value is None:
        del doc[field]
    else:
        doc[field] = value
    pkg[key] = json.dumps(doc)


def test_envelope_only_and_no_implicit_exception():
    with patch.object(P.secrets, "token_hex", return_value="fixture"):
        normal = P.build(campaign_id="test", hard_expiry=END, release_sha=SHA, **BASE)
        split = build()
    assert P.validate(normal, **BASE) == []
    assert HX.package_failures(normal) == []
    assert HX.package_failures(split) and P.validate(split, **BASE)
    assert validate(normal)
    assert validate(split) == []
    assert HX.effective(split)["expiry"] == END
    assert json.loads(split[ENV])["expires_utc"] == P._z(LATE)
    before, after = json.loads(normal.pop(ENV)), json.loads(split.pop(ENV))
    assert split == normal
    assert after == dict(before, expires_utc=P._z(LATE))


@pytest.mark.parametrize("minutes", [None, False, True, 15.0, "15", -1, 1, 14, 16, 60])
def test_no_other_grace(minutes):
    with pytest.raises(SystemExit):
        build(settlement_grace_minutes=minutes)
    assert validate(build(), settlement_grace_minutes=minutes)


@pytest.mark.parametrize("override", [
    {"hard_expiry": None}, {"hard_expiry": LATE}, {"grace_watchdog_expiry": None},
    {"grace_watchdog_expiry": P._z(START)}, {"grace_watchdog_expiry": P._z(LATE)},
    {"grace_watchdog_expiry": "2026-12-23T00:30:00"}, {"release_sha": None},
    {"release_sha": SHA[:9]}, {"release_sha": "0"*40}, {"release_sha": "x"*40},
    {"settlement_grace_minutes": 0}])
def test_must_be_explicit(override):
    with pytest.raises(SystemExit):
        build(**override)
    assert validate(build(), **override)


@pytest.mark.parametrize("key", [HX.HARD_EXPIRY_ENV, "L5_LIVE_AUTH_NOT_AFTER", "L5_BTC5M_NOT_AFTER"])
@pytest.mark.parametrize("off", [-1, 1, 900])
def test_trading_time_never_changes(key, off):
    pkg = build()
    pkg[key] = P._z(END + dt.timedelta(seconds=off))
    assert validate(pkg)


@pytest.mark.parametrize("key", [HX.HARD_EXPIRY_ENV, "L5_LIVE_AUTH_NOT_AFTER", "L5_BTC5M_NOT_AFTER"])
def test_required_sources(key):
    pkg = build()
    del pkg[key]
    assert validate(pkg)


@pytest.mark.parametrize("key,field", [(APPR, "expires_utc"), (APPR, "hard_expiry_utc"),
                                        (HALT, "expires_utc"), (PROBE, "expires_utc"),
                                        (APPR, "last_open_utc")])
@pytest.mark.parametrize("val", [None, P._z(LATE), P._z(START), "broken"])
def test_only_the_envelope_can_change(key, field, val):
    pkg = build()
    edit(pkg, key, field, val)
    assert validate(pkg)


@pytest.mark.parametrize("seconds", [-1, 0, 1, 899, 901, 3600])
def test_grace_must_be_exact(seconds):
    pkg = build()
    edit(pkg, ENV, "expires_utc", P._z(END + dt.timedelta(seconds=seconds)))
    assert validate(pkg)


@pytest.mark.parametrize("field", ["window_starts", "markets", "release_sha", "alias"])
def test_same_last_clock_insufficient(field):
    pkg = build()
    if field == "alias":
        pkg["L5_CAMPAIGN_APPROVAL"] = "{}"
    elif field == "release_sha":
        edit(pkg, APPR, field, "a" * 40)
    else:
        key = APPR if field == "window_starts" else PROBE
        values = json.loads(pkg[key])[field]
        values[3] = values[2]
        edit(pkg, key, field, values)
    assert validate(pkg)


@pytest.mark.parametrize("key", [APPR, HALT, PROBE, ENV])
@pytest.mark.parametrize("value", [None, "bad json", "[]"])
def test_bad_or_missing_document(key, value):
    pkg = build()
    if value is None:
        del pkg[key]
    else:
        pkg[key] = value
    assert validate(pkg)


def test_does_not_rescue_a_shifted_campaign():
    shifted = P.build(campaign_id="moved", **dict(BASE, t0=START+P.WINDOW),
                      **dict(GRACE, hard_expiry=END+P.WINDOW, grace_watchdog_expiry=END+P.WINDOW))
    assert validate(shifted)


def test_watchdog_and_envelope_reported_separately(capsys):
    argv = ["--t0", P._z(START), "--issued", P._z(ISSUED), "--deployment", "offline",
            "--campaign-id", "test", "--campaign-loss-usd", "0.25",
            "--release-sha", SHA, "--hard-expiry", P._z(END), "--grace-watchdog-expiry",
            P._z(END), "--settlement-grace-minutes", "15", "--day-realized-usd", "0"]
    result = P.main(argv)
    out = json.loads(capsys.readouterr().out)
    assert result == 0 and out["validation"]["ok"]
    assert out["hard_expiry_utc"] == out["watchdog_expiry_expected_utc"] == P._z(END)
    assert out["watchdog_verified"] is False
    assert out["settlement_envelope_end_utc"] == P._z(LATE)
