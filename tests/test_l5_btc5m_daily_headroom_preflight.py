"""The arming package refuses a daily ceiling already spent by today's
realized losses (the 2026-12-10 18:10Z WORST_CASE_DAILY_LOSS incident)."""
import datetime as dt
import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "arming_pkg", ROOT / "scripts" / "l5_btc5m_arming_package.py")
A = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(A)


def _pkg(cap="0.087", halt="0.087"):
    return {"L5_PERSISTENT_ENVELOPE": json.dumps({"max_daily_loss_usd": cap}),
            "L5_CAMPAIGN_APPROVAL_BTC5M": json.dumps(
                {"max_daily_loss_usd": cap}),
            "L5_BTC5M_CAMPAIGN_LOSS_HALT": json.dumps({"max_loss_usd": halt})}


def test_the_incident_fails():
    bad = A.daily_headroom_failures(_pkg(), "-0.1757")
    assert len(bad) == 2 and all("DAILY_CEILING_EXHAUSTED" in b[2]
                                 for b in bad)
    assert "0.2627" in bad[0][2]


def test_the_approved_ceiling_passes_exactly():
    assert A.daily_headroom_failures(_pkg(cap="0.2627"), "-0.1757") == []


def test_a_fresh_day_passes():
    assert A.daily_headroom_failures(_pkg(), "0") == []
    assert A.daily_headroom_failures(_pkg(), "0.05") == []


def test_one_cent_short_fails():
    assert A.daily_headroom_failures(_pkg(cap="0.2626"), "-0.1757")


def test_missing_or_garbage_day_fails_closed():
    for v in (None, "", "nan", "abc"):
        bad = A.daily_headroom_failures(_pkg(), v)
        assert bad and bad[0][2] == "DAY_REALIZED_NOT_SUPPLIED"


def test_the_cli_fails_without_the_day_figure(capsys):
    t0 = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=2)
          ).replace(minute=0, second=0, microsecond=0)
    rc = A.main(["--t0", t0.strftime("%Y-%m-%dT%H:%M:%SZ"),
                 "--campaign-id", "t", "--campaign-loss-usd", "0.087"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 2
    assert any(f[0] == "daily_headroom" for f in out["validation"]["failures"])
