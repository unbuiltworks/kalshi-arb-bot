"""Pre-arm lifetime headroom gate: refuses arming, writing nothing, unless
the canonical account snapshot is fresh, RECONCILED and has headroom."""
import datetime as dt
import inspect
import os

from src import l5_account_snapshot as SNAP
from src import l5_btc5m_runner as R
from src import l5_persistent_mode as P

NOW = dt.datetime(2026, 12, 11, 22, 0, 0, tzinfo=dt.timezone.utc)


def snap(*, realized="-70", reserve="-5", ceiling="85", daily="50",
         status="RECONCILED", age_s=2, seq=10):
    life = str(float(realized) + float(reserve))
    h_life = str(float(ceiling) + float(life))
    h_new = str(min(float(h_life), float(daily)))
    s = {"schema": SNAP.SCHEMA, "sequence": seq,
         "as_of_utc": (NOW - dt.timedelta(seconds=age_s)).isoformat(),
         "limits": {"cumulative_loss_ceiling_usd": ceiling},
         "trading": {"realized_trading_pnl_usd": realized},
         "reserve": {"unresolved_usd": reserve},
         "conservative": {"lifetime_usd": life},
         "headroom": {"lifetime_usd": h_life, "daily_usd": daily,
                      "new_exposure_usd": h_new},
         "reconciliation": {"status": status, "reasons": []}}
    return {"account_risk": {SNAP.BLOCK_KEY: SNAP.seal(s)}}


def gate(doc):
    def fetch(url):
        if isinstance(doc, BaseException):
            raise doc
        return doc
    return R.prearm_headroom_gate(url="http://x", now=NOW, fetch=fetch)


def _state(tmp_path, monkeypatch):
    p = str(tmp_path / "state.json")
    monkeypatch.setenv(P.STATE_PATH_ENV, p)
    return p


def test_positive_headroom_arms(tmp_path, monkeypatch):
    p = _state(tmp_path, monkeypatch)
    out = gate(snap())
    assert out["verdict"] == "ARM_OK" and out["reason"] is None
    assert not os.path.exists(p)


def test_negative_lifetime_headroom_refuses(tmp_path, monkeypatch):
    p = _state(tmp_path, monkeypatch)
    # the 2026-12-11 22:00Z shape: -79.7624 + -14.419 against 85
    out = gate(snap(realized="-79.7624", reserve="-14.419", status="RECONCILED"))
    assert out["verdict"] == "REFUSE"
    assert out["reason"] == "ACCOUNT_SNAPSHOT:NO_HEADROOM:LIFETIME"
    assert out["latch_written"] is False
    assert not os.path.exists(p)


def test_stale_refuses():
    out = gate(snap(age_s=R.RISK_MAX_AGE_S + 5))
    assert out["verdict"] == "REFUSE" and out["reason"] == "ACCOUNT_SNAPSHOT:STALE"


def test_missing_refuses():
    assert gate({"account_risk": {}})["reason"] == "ACCOUNT_SNAPSHOT:NOT_PUBLISHED"
    assert gate(OSError("down"))["reason"] == "ACCOUNT_SNAPSHOT:UNREADABLE:OSError"
    out = R.prearm_headroom_gate(url="", now=NOW, fetch=lambda u: snap())
    assert out["reason"] == "ACCOUNT_SNAPSHOT:URL_NOT_SET"


def test_unreconciled_and_reserved_refuse():
    out = gate(snap(status="UNRECONCILED"))
    assert out["reason"] == "ACCOUNT_SNAPSHOT:RECONCILIATION_UNRECONCILED"
    # the shared reader accepts RESERVED; this gate requires RECONCILED
    out = gate(snap(status="RESERVED"))
    assert out["verdict"] == "REFUSE"
    assert out["reason"] == "ACCOUNT_SNAPSHOT:RECONCILIATION_RESERVED"


def test_tampered_snapshot_refuses():
    d = snap()
    d["account_risk"][SNAP.BLOCK_KEY]["headroom"]["lifetime_usd"] = "50"
    assert gate(d)["reason"] == "ACCOUNT_SNAPSHOT:HASH_MISMATCH"


def test_restart_refused_boot_writes_nothing_next_boot_rechecks(tmp_path, monkeypatch):
    p = _state(tmp_path, monkeypatch)
    for _ in range(3):                      # repeated restarts keep refusing
        assert gate(snap(reserve="-20"))["verdict"] == "REFUSE"
        assert not os.path.exists(p)
    # no memory carried between boots: a later good snapshot arms
    assert gate(snap(seq=5))["verdict"] == "ARM_OK"
    assert not os.path.exists(p)


def test_default_on_and_only_zero_disables():
    assert R.prearm_headroom_gate_on({}) is True
    assert R.prearm_headroom_gate_on({R.PREARM_HEADROOM_ENV: "1"}) is True
    assert R.prearm_headroom_gate_on({R.PREARM_HEADROOM_ENV: "false"}) is True
    assert R.prearm_headroom_gate_on({R.PREARM_HEADROOM_ENV: "0"}) is False


def test_gate_runs_before_arming_and_returns():
    src = inspect.getsource(R)
    i_wd = src.index("_pre = prearm_watchdog_gate(")
    i_hd = src.index("_hd = prearm_headroom_gate(")
    i_arm = src.index("_armed = PMODE.enter_armed(")
    assert i_wd < i_hd < i_arm
    assert "return 0" in src[i_hd:i_arm]
