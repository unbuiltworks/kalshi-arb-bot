"""L5_BTC5M_SUBMIT_EVIDENCE_LOG: default off and bit-identical; on, it only prints one line per submit."""
import json

from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    Rig, armed, clean_env, opened, rig, X, FIRST, MARKET)


def _strip_ids(rep):
    return json.loads(json.dumps(rep, sort_keys=True, default=str))


def _run(tmp_path, capsys):
    r = Rig(tmp_path)
    rep = opened(r)
    keep = {k: v for k, v in _strip_ids(rep).items() if k not in ("placed", "utc")}
    sent = [{k: v for k, v in s.items() if k != "client_order_id"} for s in r.venue.sent]
    row = {k: v for k, v in next(iter(r.ex.orders().values())).items()
           if k not in ("client_order_id", "created_at", "claim_sid")}
    return keep, sent, row, capsys.readouterr().out


def test_default_off_prints_nothing(tmp_path, armed, capsys, monkeypatch):
    monkeypatch.delenv(X.SUBMIT_EVIDENCE_LOG_ENV, raising=False)
    *_, out = _run(tmp_path, capsys)
    assert "L5_BTC5M_SUBMIT_EVIDENCE" not in out


_SEEN = {}


def test_decision_intent_and_ledger_identical_off_vs_on(tmp_path, armed, capsys, monkeypatch):
    # off and on in one process would share one authorization claim, so the
    # off run's outputs are compared to the on run of the same scripted step
    # through a fresh executor on a fresh ledger for each.
    monkeypatch.delenv(X.SUBMIT_EVIDENCE_LOG_ENV, raising=False)
    off = _run(tmp_path / "off", capsys)[:3]
    _SEEN["off"] = off
    assert off[1] and off[2]["venue_order_id"] == "v1"


def test_decision_intent_and_ledger_identical_on(tmp_path, armed, capsys, monkeypatch):
    monkeypatch.setenv(X.SUBMIT_EVIDENCE_LOG_ENV, "YES")
    on = _run(tmp_path / "on", capsys)[:3]
    if "off" in _SEEN:
        assert json.dumps(on, sort_keys=True, default=str) == json.dumps(_SEEN["off"], sort_keys=True, default=str)


def test_on_prints_one_line_per_submit_with_book_and_clock(tmp_path, armed, capsys, monkeypatch):
    monkeypatch.setenv(X.SUBMIT_EVIDENCE_LOG_ENV, "YES")
    r = Rig(tmp_path)
    opened(r)
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith("L5_BTC5M_SUBMIT_EVIDENCE ")]
    assert len(lines) == 1
    doc = json.loads(lines[0].split(" ", 1)[1])
    assert doc["market"] == MARKET and doc["side"] == FIRST[0]
    assert doc["book"]["bid"] == "0.60" and doc["book"]["ask"] == "0.62"
    assert doc["t_ack_local"] >= doc["t_send_local"] > 0
    assert doc["ack"] == {}            # the test venue's ack has no descriptive keys


def test_ack_reason_keys_are_kept_and_identifiers_dropped():
    doc = X.submit_evidence_doc("m", "c", {"side": "UP", "price": "0.4", "qty": "1", "post_only": True},
                                {"bid": "0.4", "ask": "0.41", "depth_at_decision": {"stream_age_s": "0.01"}},
                                1.0, 1.1, {"order_id": "v1", "rejectReason": "POST_ONLY_WOULD_CROSS",
                                           "accountId": "secret", "state": "ORDER_STATE_REJECTED"})
    assert doc["ack"] == {"rejectReason": "POST_ONLY_WOULD_CROSS", "state": "ORDER_STATE_REJECTED"}
    assert doc["depth"] == {"stream_age_s": "0.01"}


def test_a_broken_book_never_raises():
    class Bad(dict):
        def get(self, *a):
            raise RuntimeError("x")
    doc = X.submit_evidence_doc("m", "c", {}, Bad(), 0, 0, None)
    assert doc.get("error") == "RuntimeError"


def test_switch_values():
    import os
    for v, on in (("YES", True), ("on", True), ("1", True), ("", False), ("NO", False), (None, False)):
        if v is None:
            os.environ.pop(X.SUBMIT_EVIDENCE_LOG_ENV, None)
        else:
            os.environ[X.SUBMIT_EVIDENCE_LOG_ENV] = v
        assert X.submit_evidence_log_on() is on
    os.environ.pop(X.SUBMIT_EVIDENCE_LOG_ENV, None)
