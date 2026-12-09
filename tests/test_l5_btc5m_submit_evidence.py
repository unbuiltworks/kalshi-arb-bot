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


# ---------------------------------------------------------------- outcomes
import socket

import pytest

from tests.test_l5_btc5m_execution import scripted, place, C, CA, AUTH  # noqa: F401
from tools import check_btc5m_log_continuity as CHK
from src import l5_btc5m_runner as RUN


def _ev(out):
    return [json.loads(l.split(" ", 1)[1]) for l in out.splitlines()
            if l.startswith("L5_BTC5M_SUBMIT_EVIDENCE ")]


def _outcome_run(tmp_path, capsys, monkeypatch, on, setup):
    if on:
        monkeypatch.setenv(X.SUBMIT_EVIDENCE_LOG_ENV, "YES")
    else:
        monkeypatch.delenv(X.SUBMIT_EVIDENCE_LOG_ENV, raising=False)
    # a fresh authorization root, ledger and reservation per run: off and
    # on must not share one claim (that would refuse the second run)
    monkeypatch.setenv(CA.ROOT_ENV, str(tmp_path / "auth_root"))
    monkeypatch.setenv(AUTH.LEDGER_ENV, str(tmp_path / "auth" / "auth.jsonl"))
    monkeypatch.setenv("L5_SHARED_RESERVATION", str(tmp_path / "shared_reservation.json"))
    r = Rig(tmp_path)
    setup(r, monkeypatch)
    rep = r.step()
    out = capsys.readouterr().out
    keep = _strip_ids(rep)
    for k in ("placed", "refused"):
        keep[k] = [{kk: vv for kk, vv in d.items() if kk != "client_order_id"}
                   for d in keep[k]]
    sent = [{k: v for k, v in s.items() if k != "client_order_id"} for s in r.venue.sent]
    rows = [{k: v for k, v in row.items() if k not in ("client_order_id", "created_at", "claim_sid")}
            for row in r.ex.orders().values()]
    return json.dumps([keep, sent, rows], sort_keys=True, default=str), _ev(out)


def _accept(r, mp):
    pass


def _reject(r, mp):
    r.venue.ack = {"status": "REJECTED", "rejectReason": "POST_ONLY_WOULD_CROSS",
                   "accountId": "acct-123456789", "walletAddress": "0x" + "ab" * 20}


def _exception(r, mp):
    r.venue.submit_error = RuntimeError(
        "boom Authorization: Bearer " + "FAKE" + "x" * 40 + " "
        "wallet 0x" + "cd" * 20 + " account 12345678901")


def _timeout(r, mp):
    r.venue.submit_error = socket.timeout("timed out")


def _guard(r, mp):
    scripted(mp, place(post_only=False))


OUTCOMES = {"ACCEPTED": _accept, "VENUE_REJECTED": _reject, "EXCEPTION": _exception,
            "TIMEOUT": _timeout, "GUARD_REFUSED": _guard}


@pytest.mark.parametrize("outcome", sorted(OUTCOMES))
def test_every_outcome_logs_one_line_and_is_bit_identical(outcome, tmp_path, armed, capsys, monkeypatch):
    off, ev_off = _outcome_run(tmp_path / "off", capsys, monkeypatch, False, OUTCOMES[outcome])
    on, ev_on = _outcome_run(tmp_path / "on", capsys, monkeypatch, True, OUTCOMES[outcome])
    assert ev_off == []
    assert on == off                                    # decision, intent, ledger
    assert [e["outcome"] for e in ev_on] == [outcome]
    e = ev_on[0]
    assert isinstance(e["seq"], int) and isinstance(e["step_id"], int) and e["proc"] == X.EVIDENCE_PROC
    text = json.dumps(e)
    for secret in ("FAKExxxx", "acct-123", "0xabab", "0xcdcd", "12345678901", "accountId", "walletAddress"):
        assert secret not in text, secret
    if outcome == "VENUE_REJECTED":
        assert e["ack"]["rejectReason"] == "POST_ONLY_WOULD_CROSS"
    if outcome in ("EXCEPTION", "TIMEOUT"):
        assert e["exc_type"] in ("RuntimeError", "timeout", "TimeoutError")
        assert "exc_message" in e
    if outcome == "GUARD_REFUSED":
        assert e["refusal"]
    if outcome == "ACCEPTED":
        assert e["venue_order_id"] == "v1"


def test_sequences_are_monotonic_across_steps(tmp_path, armed, capsys, monkeypatch):
    monkeypatch.setenv(X.SUBMIT_EVIDENCE_LOG_ENV, "YES")
    r = Rig(tmp_path)
    scripted(monkeypatch, place(post_only=False), place(post_only=False))
    r.step()
    r.tick().step()
    ev = _ev(capsys.readouterr().out)
    seqs = [e["seq"] for e in ev]
    assert len(ev) == 4 and seqs == list(range(seqs[0], seqs[0] + 4))
    sids = [e["step_id"] for e in ev]
    assert sids[0] == sids[1] and sids[2] == sids[3] == sids[0] + 1


def test_step_log_seq_is_monotonic():
    a = RUN.next_step_log_seq()
    assert RUN.next_step_log_seq() == a + 1


def test_safe_exception_text_redacts():
    t = X.safe_exception_text(RuntimeError(
        "x api_key=abc123 token: zzz 0x" + "ef" * 20 + " 123e4567-e89b-12d3-a456-426614174000"))
    for s in ("abc123", "zzz", "0xefef", "123e4567"):
        assert s not in t


# ---------------------------------------------------------------- checker
def _line(tag, doc, prefix="2026-12-08T12:00:00Z "):
    return prefix + tag + " " + json.dumps(doc)


def _clean_log():
    return [
        _line("L5_BTC5M_STEP", {"proc": "p", "step_seq": 1, "step_id": 1,
                                "placed": [["UP", "0.4", "1", "v1"]], "refused": []}),
        _line("L5_BTC5M_SUBMIT_EVIDENCE", {"proc": "p", "seq": 1, "step_id": 1,
                                           "outcome": "ACCEPTED", "venue_order_id": "v1",
                                           "client_order_id": "c1"}),
        _line("L5_BTC5M_SUBMIT_EVIDENCE", {"proc": "p", "seq": 2, "step_id": 2,
                                           "outcome": "GUARD_REFUSED", "refusal": "X"}),
        _line("L5_BTC5M_SUBMIT_EVIDENCE", {"proc": "p", "seq": 3, "step_id": 2,
                                           "outcome": "EXCEPTION", "client_order_id": "c2"}),
        _line("L5_BTC5M_STEP", {"proc": "p", "step_seq": 2, "step_id": 2, "placed": [],
                                "refused": ["X", "SUBMIT_UNCERTAIN"]}),
        "unrelated noise",
    ]


def test_checker_clean_log_is_ok():
    rep = CHK.check(_clean_log(), ["v1", "c2"])
    assert rep["ok"], rep


def test_checker_finds_gaps_missing_step_and_unlogged_orders():
    log = _clean_log()
    del log[2]                       # evidence seq 2 lost -> gap + refusal mismatch
    del log[0]                       # STEP 1 lost -> step gap + evidence without STEP
    log.append(_line("L5_BTC5M_STEP", {"proc": "p", "step_seq": 3, "step_id": 3,
                                       "placed": [["UP", "0.4", "1", "v9"]], "refused": []}))
    rep = CHK.check(log, ["v1", "v404"])
    p = rep["procs"]["p"]
    assert not rep["ok"]
    assert p["step_seq"]["missing"] == [1]
    assert p["evidence_seq"]["missing"] == [2]
    assert p["evidence_without_step_line"] == [1]
    assert [m["venue_order_id"] for m in p["placed_without_evidence"]] == ["v9"]
    assert p["refusals_without_evidence"][0]["step_id"] == 2
    assert rep["exported_orders_without_evidence"] == ["v404"]


def test_checker_separates_processes():
    log = [_line("L5_BTC5M_STEP", {"proc": "a", "step_seq": 1, "step_id": 1}),
           _line("L5_BTC5M_STEP", {"proc": "b", "step_seq": 1, "step_id": 1})]
    assert CHK.check(log)["ok"]


def _session_log(monkeypatch, capsys, on):
    import datetime as _dt
    import types
    if on:
        monkeypatch.setenv(X.SUBMIT_EVIDENCE_LOG_ENV, "YES")
    else:
        monkeypatch.delenv(X.SUBMIT_EVIDENCE_LOG_ENV, raising=False)
    s = RUN.Session.__new__(RUN.Session)
    s.market, s.events = "m", []
    s.ex = types.SimpleNamespace(_step_id=7)
    s._now = lambda: _dt.datetime(2026, 12, 8, tzinfo=_dt.timezone.utc)
    s._log("L5_BTC5M_STEP", {"action": "A"})
    s._log("L5_BTC5M_STEP", {"action": "B"})
    return [json.loads(l.split(" ", 1)[1]) for l in capsys.readouterr().out.splitlines()]


def test_step_line_carries_seq_only_when_on(monkeypatch, capsys):
    off = _session_log(monkeypatch, capsys, False)
    assert all("step_seq" not in d and "proc" not in d for d in off)
    on = _session_log(monkeypatch, capsys, True)
    assert on[1]["step_seq"] == on[0]["step_seq"] + 1
    assert on[0]["step_id"] == 7 and on[0]["proc"] == X.EVIDENCE_PROC
    assert CHK.check(["L5_BTC5M_STEP " + json.dumps(d) for d in on])["procs"][X.EVIDENCE_PROC]["step_seq"]["count"] == 2
