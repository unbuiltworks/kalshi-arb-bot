"""arm_campaign_v2: the approved 6 Dec terms validate with the service's own
parsers, and the builder refuses to drift from them."""
import datetime as dt
import importlib.util
import json
import pathlib

P = pathlib.Path(__file__).resolve().parents[1] / "analysis/l5/btc5m/arm_campaign_v2.py"
spec = importlib.util.spec_from_file_location("arm_v2", P)
A = importlib.util.module_from_spec(spec)
spec.loader.exec_module(A)
U = dt.timezone.utc
FIRST = dt.datetime(2026, 12, 7, 16, 30, tzinfo=U)
NOW = dt.datetime(2026, 12, 7, 16, 20, tzinfo=U)


def _run(n=12, now=NOW):
    v, d, slugs, starts, end, halt, dep, _r = A.build(FIRST, n, "t1", now)
    return v, d, A.validate(v, slugs, starts, end, halt, dep, FIRST, now)


def test_approved_terms_validate():
    v, _d, c = _run()
    assert all(c[k] == x for k, x in A.EXPECTED.items()), c
    assert c["open_offset_arms"] == "CTCTCTCTCTCT"


def test_loss_stop_and_taker_cap_are_the_approved_values():
    v, _d, _c = _run()
    assert json.loads(v["L5_BTC5M_CAMPAIGN_LOSS_HALT"])["max_loss_usd"] == "0.15"
    assert json.loads(v["L5_BTC5M_BEHAVIOUR_PROBE_CAMPAIGN"])[
        "max_campaign_loss_usd"] == "0.15"
    assert v["L5_BTC5M_TAKER_COMPLETION_MAX_USD"] == "0.10"
    env = json.loads(v["L5_PERSISTENT_ENVELOPE"])
    assert env["max_daily_loss_usd"] == "0.15"
    assert json.loads(v["L5_CAMPAIGN_APPROVAL_BTC5M"])["max_daily_loss_usd"] == "0.15"


def test_writes_no_cap_or_size_variable():
    v, _d, _c = _run()
    for k in v:
        assert not any(w in k for w in ("CLIP", "MAX_SIDE", "MAX_UNMATCHED",
                                        "PAIR_CEILING", "ACCOUNT_", "FEE",
                                        "SLIPPAGE", "MAX_COMPLETED"))


def test_stale_documents_are_refused_by_the_service():
    late = FIRST + dt.timedelta(hours=2)
    v, _d, c = _run(now=late)
    assert c["envelope"] is not True or c["campaign_approval"] is not True


def test_disarm_set_expires_the_envelope_and_turns_off_the_probe():
    _v, d, _c = _run()
    assert json.loads(d["L5_PERSISTENT_ENVELOPE"])["expires_utc"].startswith("2026-01-01")
    assert d["L5_BTC5M_LIVE"] == "" and d["L5_SHADOW_ONLY"] == "1"


def test_cli_exit_code(capsys):
    assert A.main([FIRST.isoformat(), "--now", NOW.isoformat()]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


# ---------------------------------------- review items (ChatGPT, 6 Dec)
from src import l5_live_authorization as AUTH        # noqa: E402
from src import l5_persistent_mode as PMODE          # noqa: E402
from src import l5_btc5m_execution as X              # noqa: E402


def test_envelope_refuses_any_order_past_the_015_authorization(tmp_path,
                                                               monkeypatch):
    """may_submit: realized + all cost at risk + the order > $0.15 -> no."""
    v, _d, _c = _run()
    monkeypatch.setenv(PMODE.STATE_PATH_ENV, str(tmp_path / "s.json"))
    monkeypatch.setenv(PMODE.ENVELOPE_ENV, v["L5_PERSISTENT_ENVELOPE"])
    monkeypatch.setenv(PMODE.DEPLOYMENT_ENV, v["L5_DEPLOYMENT_ID"])
    a = PMODE.enter_armed(raw_campaign=v["L5_CAMPAIGN_APPROVAL_BTC5M"],
                          first_window_utc=FIRST,
                          not_after_utc=FIRST + dt.timedelta(hours=1),
                          now=NOW)
    assert a["ok"], a
    t = FIRST + dt.timedelta(seconds=30)
    kw = dict(market="cpc-btc-updown-5m-2026-12-07-1630z",
              strategy="STRADDLE", post_only=True, now=t)
    import inspect
    params = inspect.signature(PMODE.may_submit).parameters
    def ask(at_risk, add):
        extra = {}
        for k, val in (("aggregate_exposure_usd", at_risk),
                       ("market_exposure_usd", at_risk),
                       ("notional_usd", add), ("day_realized_usd", "0")):
            if k in params:
                extra[k] = val
        return PMODE.may_submit(**kw, **extra)
    assert ask("0.10", "0.05")["ok"]
    r = ask("0.12", "0.05")
    assert not r["ok"] and r["reason"] in ("WORST_CASE_DAILY_LOSS",
                                           "AGGREGATE_EXPOSURE",
                                           "PER_MARKET_EXPOSURE")


def test_phase1_is_paused_and_authorization_refuses_every_order(monkeypatch):
    """Nothing can be sent before the frozen config is verified."""
    v, _d, _c = _run()
    assert v["L5_SUBMIT_PAUSE"] == "1"
    for k, x in v.items():
        monkeypatch.setenv(k, x)
    r = AUTH.btc5m_authorization("cpc-btc-updown-5m-2026-12-07-1630z",
                                 now=FIRST + dt.timedelta(seconds=30))
    assert r["ok"] is False and r["reason"] == "SUBMISSION_PAUSED_FOR_DEPLOY"


def test_release_lifts_only_the_pause(monkeypatch):
    _v, _d, _s, _st, _e, _h, _dep, rel = A.build(FIRST, 12, "t1", NOW)
    assert rel == {"L5_SUBMIT_PAUSE": "0"}


def test_halt_is_never_written_and_an_engaged_halt_still_refuses(monkeypatch):
    v, d, _c = _run()
    assert "L5_LIVE_HALT" not in v and "L5_LIVE_HALT" not in d
    for k, x in v.items():
        monkeypatch.setenv(k, x)
    monkeypatch.setenv("L5_SUBMIT_PAUSE", "0")
    monkeypatch.setenv("L5_LIVE_HALT", "owner-halt")
    r = AUTH.btc5m_authorization("cpc-btc-updown-5m-2026-12-07-1630z",
                                 now=FIRST + dt.timedelta(seconds=30))
    assert r["ok"] is False and r["reason"] == "OPERATOR_HALT"


def test_fresh_anchor_new_id_counts_from_zero_and_stops_at_015():
    ids = {json.loads(A.build(FIRST, 12, "c%d" % i, NOW)[0][
        "L5_BTC5M_CAMPAIGN_LOSS_HALT"])["campaign_id"] for i in range(3)}
    assert len(ids) == 3
    v, _d, _c = _run()
    halt = json.loads(v["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    assert halt["venue_results"] == {} and halt["started_utc"] == "2026-12-07T16:20:00Z"
    t = FIRST + dt.timedelta(seconds=5)
    assert X.campaign_loss_verdict(halt, {}, t)["ok"] is True
    lost = dict(halt, venue_results={"cpc-btc-updown-5m-2026-12-07-1625z": "-0.16"})
    assert X.campaign_loss_verdict(lost, {}, t)["ok"] is False


def test_cli_default_campaign_ids_are_unique(capsys):
    a = json.loads((A.main([FIRST.isoformat(), "--now", NOW.isoformat()]),
                    capsys.readouterr().out)[1])
    b = json.loads((A.main([FIRST.isoformat(), "--now", NOW.isoformat()]),
                    capsys.readouterr().out)[1])
    ka = json.loads(a["phase1_set_paused"]["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    kb = json.loads(b["phase1_set_paused"]["L5_BTC5M_CAMPAIGN_LOSS_HALT"])
    assert ka["campaign_id"] != kb["campaign_id"]


def test_deployment_label_is_read_only_by_the_envelope_binding():
    """Ledgers, registry, reconciliation and the watchdog never key on
    L5_DEPLOYMENT_ID: in the BTC5m image only l5_persistent_mode reads it."""
    root = pathlib.Path(__file__).resolve().parents[1]
    docker = (root / "deploy/l5_btc5m_live/Dockerfile").read_text()
    files = [ln.split()[1] for ln in docker.splitlines()
             if ln.startswith("COPY src/") and ln.split()[1].endswith(".py")]
    readers = [f for f in files
               if "L5_DEPLOYMENT_ID" in (root / f).read_text()
               or "DEPLOYMENT_ENV" in (root / f).read_text()]
    assert set(readers) <= {"src/l5_persistent_mode.py",
                            "src/l5_btc5m_runner.py"}, readers
    run = (root / "src/l5_btc5m_runner.py").read_text()
    assert "DEPLOYMENT_ENV" not in run and "L5_DEPLOYMENT_ID" not in run
    wd = (root / "scripts/l5_halt_watchdog.py").read_text()
    assert "L5_DEPLOYMENT_ID" not in wd
