import datetime as dt
import json
import os

from src import l5_btc5m_account_recon as R
from src import l5_btc5m_account_history as AH
from tests.test_l5_btc5m_account_history import (
    ROWS_NEWEST_FIRST, S0015, S2335, routes)

UTC = dt.timezone.utc
PREFIX = "cpc-btc-updown-5m-"
NOW = dt.datetime(2026, 12, 14, 1, 0, tzinfo=UTC)
LOSS_DOC = {"campaign_id": "camp-b", "started_utc": "2026-12-13T23:35:00Z",
            "max_loss_usd": "5"}
SNAP = {"verdict": "ARM_OK", "lifetime_headroom_usd": "40",
        "daily_headroom_usd": "10", "unresolved_reserve_usd": "0",
        "reconciliation_status": "RECONCILED", "binding": "daily_usd"}


def ledger(pnl2335="0.08", pnl0015="-0.25", settle0015=True):
    orders = {
        "c1": {"market": S2335, "side": "UP", "filled_qty": "2"},
        "c2": {"market": S2335, "side": "DOWN", "filled_qty": "2"},
        "c3": {"market": S0015, "side": "UP", "filled_qty": "1"},
    }
    settled = {S2335: {"settlement_pnl": pnl2335}}
    if settle0015:
        settled[S0015] = {"settlement_pnl": pnl0015}
    return {"orders": orders, "settled": settled}


def go(tmp_path, led=None, rs=None, snap=SNAP, now=NOW, cid="camp-b",
       transport="fixture", **kw):
    t = AH.FixtureTransport(rs or routes(ROWS_NEWEST_FIRST)) \
        if transport == "fixture" else transport
    lines = []
    doc = R.run(transport=t, ledger=led or ledger(), prefix=PREFIX,
                root=str(tmp_path), snapshot=snap, campaign_id=cid,
                loss_doc=LOSS_DOC, now=now, trigger="PREFLIGHT",
                emit=lambda k, d: lines.append((k, d)), **kw)
    return doc, lines, t


def test_flag_is_default_off():
    assert R.on({}) is False
    assert R.on({R.ENABLE_ENV: "true"}) is False
    assert R.on({R.ENABLE_ENV: "1"}) is True


def test_ok_when_account_matches_ledger(tmp_path):
    doc, lines, t = go(tmp_path)
    assert doc["status"] == R.OK, doc["reasons"]
    assert all(c.startswith("/v1/") for c in t.calls)   # GET paths only
    c = doc["campaigns"]["current"]
    assert c["settled_account_pnl"] == "-0.17"
    assert c["settled_ledger_pnl"] == "-0.17"
    assert {w["window"][-5:] for w in c["windows"]} == {"2335z", "0015z"}
    assert doc["balance_usd"] == "60.08"
    assert doc["headroom"]["campaign_conservative_usd"] == "4.75"  # 5 - 0.25 loss
    assert doc["headroom"]["daily_conservative_usd"] == "10"
    assert doc["reserves"]["unresolved_reserve_usd"] == "0"
    assert lines and lines[0][0] == "L5_BTC5M_ACCOUNT_RECON"
    assert R.gate(doc)["verdict"] == "ARM_OK"


def test_mismatch_refuses_and_reduces_daily_headroom(tmp_path):
    doc, _, _ = go(tmp_path, led=ledger(pnl2335="0.50"))
    assert doc["status"] == R.MISMATCH
    assert any("CURRENT_WINDOW_MISMATCH" in r for r in doc["reasons"])
    row = [w for w in doc["campaigns"]["current"]["windows"]
           if w["window"].endswith("2335z")][0]
    assert row["delta"] == "-0.42" and row["state"] == "MISMATCH"
    assert doc["headroom"]["daily_conservative_usd"] == "9.58"
    g = R.gate(doc)
    assert g["verdict"] == "REFUSE"
    assert g["reason"] == "ACCOUNT_RECON_REFUSED:MISMATCH"


def test_recent_unsettled_window_is_pending_old_one_is_mismatch(tmp_path):
    led = ledger(settle0015=False)
    doc, _, _ = go(tmp_path, led=led,
                   now=dt.datetime(2026, 12, 14, 0, 25, tzinfo=UTC))
    assert doc["status"] == R.OK, doc["reasons"]
    assert doc["campaigns"]["current"]["pending"] == ["2026-12-14-0015z"]
    assert doc["reserves"]["own_pending_markets"] == ["2026-12-14-0015z"]
    doc2, _, _ = go(tmp_path / "b", led=led)
    assert doc2["status"] == R.MISMATCH


def test_unavailable_on_transport_failure_and_missing_snapshot(tmp_path):
    class Boom:
        def _get(self, path):
            raise OSError("down")
    doc, _, _ = go(tmp_path, transport=Boom())
    assert doc["status"] == R.UNAVAILABLE
    assert "BALANCE_UNREADABLE" in doc["reasons"]
    assert R.gate(doc)["verdict"] == "REFUSE"
    doc, _, _ = go(tmp_path / "s", snap=None)
    assert doc["status"] == R.UNAVAILABLE
    doc, _, _ = go(tmp_path / "n", transport=None)
    assert doc["status"] == R.UNAVAILABLE


def test_truncated_walk_is_unavailable(tmp_path):
    doc, _, _ = go(tmp_path, rs=routes(ROWS_NEWEST_FIRST, page=2),
                   max_pages=1)
    assert doc["status"] == R.UNAVAILABLE
    assert any(r.startswith("ACTIVITY_WALK_INCOMPLETE") for r in
               doc["reasons"])


def test_persisted_and_redacted(tmp_path):
    doc, lines, _ = go(tmp_path)
    st = json.loads((tmp_path / R.STATE_FILE).read_text())
    assert st["last"]["status"] == R.OK
    assert st["current_campaign"] == "camp-b"
    hist = (tmp_path / R.HISTORY_FILE).read_text().splitlines()
    assert len(hist) == 1
    blob = json.dumps(lines) + (tmp_path / R.STATE_FILE).read_text()
    for bad in ("ord-", "order_id", "trade_id", "next_cursor", "accountId"):
        assert bad not in blob


def test_previous_campaign_from_registry(tmp_path):
    state = {"current_campaign": "camp-a",
             "campaigns": {"camp-a": {"started_utc": "2026-12-13T21:55:00Z"}}}
    (tmp_path / R.STATE_FILE).write_text(json.dumps(state))
    doc, _, _ = go(tmp_path)
    prev = doc["campaigns"]["previous"]
    assert prev["id"] == "camp-a"
    assert prev["end"] == "2026-12-13T23:35:00Z"
    st = json.loads((tmp_path / R.STATE_FILE).read_text())
    assert st["previous_campaign"] == "camp-a"
    assert st["current_campaign"] == "camp-b"


def test_unwritable_state_dir_is_not_ok(tmp_path):
    f = tmp_path / "file"
    f.write_text("x")
    doc, _, _ = go(f)
    assert doc["status"] == R.UNAVAILABLE
    assert doc["persisted"] is False


def test_runner_preflight_wires_the_gate():
    src = open(os.path.join(os.path.dirname(__file__), "..", "src",
                            "l5_btc5m_runner.py")).read()
    assert "RECON.gate(_rc)" in src
    assert "account_recon_after_window(ex, nxt[\"market\"])" in src
    df = open(os.path.join(os.path.dirname(__file__), "..", "deploy",
                           "l5_btc5m_live", "Dockerfile")).read()
    for m in ("l5_btc5m_account_recon", "l5_btc5m_account_history",
              "l5_cost_basis_audit"):
        assert "COPY src/%s.py" % m in df


def test_runner_account_recon_unreadable_ledger_is_unavailable(tmp_path,
                                                                monkeypatch):
    from src import l5_btc5m_runner as RUN
    monkeypatch.setenv(RUN.AUTH.LEDGER_ENV, str(tmp_path / "auth.jsonl"))

    class Ex:
        _ledger_ok = False
        _ledger = {}
    doc = RUN.account_recon(Ex(), trigger="PREFLIGHT", snapshot=SNAP,
                            transport=AH.FixtureTransport({}))
    assert doc["status"] == R.UNAVAILABLE
    assert R.gate(doc)["verdict"] == "REFUSE"
    assert (tmp_path / R.STATE_FILE).exists()


def test_runner_account_recon_ok_through_lane_helper(tmp_path, monkeypatch):
    from src import l5_btc5m_runner as RUN
    monkeypatch.setenv(RUN.AUTH.LEDGER_ENV, str(tmp_path / "auth.jsonl"))
    monkeypatch.setenv("L5_EXPERIMENT_ID", "camp-b")
    monkeypatch.setenv(RUN.X.CAMPAIGN_LOSS_HALT_ENV, json.dumps(LOSS_DOC))

    class Ex:
        _ledger_ok = True
        _ledger = ledger()
    doc = RUN.account_recon(Ex(), trigger="PREFLIGHT", snapshot=SNAP,
                            transport=AH.FixtureTransport(
                                routes(ROWS_NEWEST_FIRST)), now=NOW)
    if RUN.X.MARKET_PREFIX == PREFIX:
        assert doc["status"] == R.OK, doc["reasons"]
