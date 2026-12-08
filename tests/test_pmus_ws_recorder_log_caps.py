"""PMUS_WS_LADDER_LOG_CAP / PMUS_WS_TRADES_LOG / PMUS_WS_TRADES_LOG_MARKETS_PER_DOC.

Defaults must reproduce the historical output exactly; overrides are bounded.
"""
import json

import pytest

from src import pmus_ws_evidence_recorder as R


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for e in (R.LADDER_LOG_CAP_ENV, R.LADDER_MARKETS_ENV, R.LADDER_ROLLING_ENV,
              R.TRADES_LOG_ENV, R.TRADES_LOG_MARKETS_PER_DOC_ENV):
        monkeypatch.delenv(e, raising=False)
    R._LADDER_LOG_SEEN.clear()
    R._TRADES_LOG_SEEN.clear()


def _ladder_state(slug, n):
    return {slug: {"ladder_history": [
        {"t": 1000.0 + i, "bids": [[0.5, 10]], "asks": [[0.51, 10]],
         "rungs_cap": 16} for i in range(n)]}}


def _lines(capsys, prefix):
    return [json.loads(l[len(prefix) + 1:]) for l in
            capsys.readouterr().out.splitlines() if l.startswith(prefix + " ")]


def test_ladder_cap_default_is_40(monkeypatch, capsys):
    monkeypatch.setenv(R.LADDER_MARKETS_ENV, "m1")
    doc = R.emit_new_ladders(_ladder_state("m1", 100), now=1100.0)
    assert R.ladder_log_cap() == 40
    assert doc["cap_per_market"] == 40 and doc["rows"] == 40
    rows = doc["markets"]["m1"]
    assert rows[0]["t"] == 1060.0 and rows[-1]["t"] == 1099.0   # newest kept
    assert _lines(capsys, "PMUS_LADDER_ROWS")[0]["cap_per_market"] == 40


@pytest.mark.parametrize("bad", ["", "0", "-5", "abc", "1.5"])
def test_ladder_cap_unreadable_reads_as_default(monkeypatch, bad):
    monkeypatch.setenv(R.LADDER_LOG_CAP_ENV, bad)
    assert R.ladder_log_cap() == R.LADDER_LOG_CAP


def test_ladder_cap_override_and_ceiling(monkeypatch, capsys):
    monkeypatch.setenv(R.LADDER_MARKETS_ENV, "m1")
    monkeypatch.setenv(R.LADDER_LOG_CAP_ENV, "80")
    doc = R.emit_new_ladders(_ladder_state("m1", 100), now=1100.0)
    assert doc["cap_per_market"] == 80 and doc["rows"] == 80
    monkeypatch.setenv(R.LADDER_LOG_CAP_ENV, "999999")
    assert R.ladder_log_cap() == R.LADDER_LOG_CAP_MAX


def _trade_state(slugs, n):
    return {s: {"trades": [{"t": 1000.0 + i, "px": 0.5, "qty": 1,
                            "trade_time": i, "dir": "buy"} for i in range(n)]}
            for s in slugs}


def test_trade_cap_value_200_unchanged_and_ceiling_500(monkeypatch):
    monkeypatch.setenv(R.TRADES_LOG_ENV, "200")
    assert R.trades_log_cap() == 200
    monkeypatch.setenv(R.TRADES_LOG_ENV, "100000")
    assert R.trades_log_cap() == 500
    monkeypatch.delenv(R.TRADES_LOG_ENV)
    assert R.trades_log_cap() == 0


def test_trades_single_document_by_default(monkeypatch, capsys):
    monkeypatch.setenv(R.TRADES_LOG_ENV, "200")
    doc = R.emit_new_trades(_trade_state(["a", "b", "c"], 5))
    docs = _lines(capsys, "PMUS_TRADE_ROWS")
    assert len(docs) == 1 and set(docs[0]["markets"]) == {"a", "b", "c"}
    assert doc["rows"] == 15


def test_trades_split_per_doc_is_lossless(monkeypatch, capsys):
    monkeypatch.setenv(R.TRADES_LOG_ENV, "500")
    monkeypatch.setenv(R.TRADES_LOG_MARKETS_PER_DOC_ENV, "2")
    R.emit_new_trades(_trade_state(["a", "b", "c"], 300))
    docs = _lines(capsys, "PMUS_TRADE_ROWS")
    assert [len(d["markets"]) for d in docs] == [2, 1]
    assert sum(d["rows"] for d in docs) == 900
    assert all(d["cap_per_market"] == 500 for d in docs)
