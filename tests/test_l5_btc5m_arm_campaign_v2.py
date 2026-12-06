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
    v, d, slugs, starts, end, halt, dep = A.build(FIRST, n, "t1", now)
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
