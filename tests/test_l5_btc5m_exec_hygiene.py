"""BTC5m executor hygiene (2026-12-10 live campaign on b2130c63).

1. A pre-send guard refusal spends no OPEN/COMPLETE/REPLACE ticket; a real
   POST still has a prior claim.
2. CAMPAIGN_LOSS_EXHAUSTED is terminal for the process: no resubmission,
   resting orders cancelled by exact id, one CAMPAIGN_TERMINAL line, no
   rearm.
3. Logging: loss basis and gross figures, book_reason on every
   BOOK_UNUSABLE, decision_utc before the send, p_age_s on every step.
"""
from __future__ import annotations

import inspect
import json

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests.test_l5_btc5m_campaign_loss_halt import (     # noqa: F401
    NOW, A, B, doc, hist)
from tests.test_l5_btc5m_hold_release import (          # noqa: F401
    T0, armed, live, rig, wander)

EXH = X.CAMPAIGN_TERMINAL_REFUSAL


@pytest.fixture
def claims(monkeypatch, rig):
    """Every authorization claim, with how many POSTs preceded it."""
    log = []
    real = X.AUTH.claim_btc5m_submission

    def wrapped(market, coid, *a, **k):
        log.append({"coid": coid, "sent_before": len(rig.venue.sent)})
        return real(market, coid, *a, **k)
    monkeypatch.setattr(X.AUTH, "claim_btc5m_submission", wrapped)
    return log


def _exhaust(monkeypatch):
    def verdict(doc_, history, now):
        return {"ok": False, "reason": "CAMPAIGN_LOSS_EXHAUSTED",
                "campaign_id": "hold-release-test", "max_loss_usd": "0.60",
                "lost_usd": "0.60", "room_usd": "0", "loss_basis":
                X.CAMPAIGN_LOSS_BASIS, "gross_lost_usd": "0.60",
                "gross_room_usd": "0"}
    monkeypatch.setattr(X, "campaign_loss_verdict", verdict)


# ------------------------------------------------ 1. budget not charged

def test_campaign_exhausted_refusal_claims_no_ticket(rig, claims,
                                                     monkeypatch):
    _exhaust(monkeypatch)
    steps = wander(rig, 6)
    assert rig.venue.sent == []
    assert any(EXH in s["refused"] for s in steps)
    assert claims == []


def test_other_pre_send_guards_claim_no_ticket(rig, claims, monkeypatch):
    d = X.campaign_loss_halt_doc()
    d["expires_utc"] = d["started_utc"]
    monkeypatch.setenv(X.CAMPAIGN_LOSS_HALT_ENV, json.dumps(d))
    wander(rig, 3)
    assert rig.venue.sent == [] and claims == []


def test_every_real_post_still_has_a_prior_claim(rig, claims):
    wander(rig, 8)
    assert rig.venue.sent
    claimed = {c["coid"] for c in claims}
    for s in rig.venue.sent:
        assert s["client_order_id"] in claimed
    #: and the claim came before that POST
    for i, s in enumerate(rig.venue.sent):
        c = next(c for c in claims if c["coid"] == s["client_order_id"])
        assert c["sent_before"] <= i


# ------------------------------------------------ 2. terminal state

def test_terminal_stops_resubmits_cancels_resting_and_logs_once(
        rig, claims, monkeypatch, capsys):
    wander(rig, 2)
    assert rig.working(), "precondition: something rests"
    resting = set(rig.working())
    n_sent, n_claims = len(rig.venue.sent), len(claims)
    _exhaust(monkeypatch)
    capsys.readouterr()
    reps = [rig.tick(5).go(t=20.0 + 5 * i, bid="0.%02d" % (44 + 6 * (i % 2)),
                           ask="0.%02d" % (45 + 6 * (i % 2)))
            for i in range(6)]
    out = capsys.readouterr().out
    assert out.count("L5_BTC5M_CAMPAIGN_TERMINAL ") == 1
    line = next(l for l in out.splitlines()
                if l.startswith("L5_BTC5M_CAMPAIGN_TERMINAL "))
    doc_ = json.loads(line.split(" ", 1)[1])
    assert doc_["loss_basis"] == "GROSS_LOSSES"
    assert doc_["can_submit"] is False
    assert "venue_order_id" not in line
    assert len(rig.venue.sent) == n_sent and len(claims) == n_claims
    assert resting <= set(rig.venue.cancelled_ids())
    assert rig.working() == []
    assert rig.ex.live_orders() == {}
    #: one step sees the refusal; every later one never decides
    first = next(i for i, r in enumerate(reps) if "campaign_terminal" in r)
    assert any(x["reason"] == EXH for x in reps[first]["refused"])
    assert reps[first + 1:]
    for r in reps[first + 1:]:
        assert r["action"] == "CAMPAIGN_TERMINAL" and r["refused"] == []
        assert r["campaign_terminal"]["can_submit"] is False


def test_terminal_never_rearms(rig, claims, monkeypatch):
    real = X.campaign_loss_verdict
    _exhaust(monkeypatch)
    wander(rig, 2)
    assert rig.ex._campaign_terminal is not None
    monkeypatch.setattr(X, "campaign_loss_verdict", real)   # room "returns"
    steps = wander(rig, 4, start=2)
    assert rig.venue.sent == [] and claims == []
    assert sum(s["placed"] for s in steps) == 0
    assert rig.ex._campaign_terminal is not None


def test_non_terminal_campaign_refusals_do_not_latch(rig, monkeypatch):
    d = X.campaign_loss_halt_doc()
    d["expires_utc"] = d["started_utc"]
    monkeypatch.setenv(X.CAMPAIGN_LOSS_HALT_ENV, json.dumps(d))
    wander(rig, 3)
    assert rig.ex._campaign_terminal is None


# ------------------------------------------------ 3. logging

def test_verdict_names_its_gross_basis_without_changing_it():
    r = X.campaign_loss_verdict(doc({A: "-0.20", B: "0.30"}),
                                hist(**{A: "-0.20", B: "0.30"}), NOW)
    assert r["loss_basis"] == "GROSS_LOSSES"
    assert r["gross_lost_usd"] == r["lost_usd"] and r["lost_usd"] in (
        "0.20", "0.2")
    assert r["gross_room_usd"] == r["room_usd"]
    r = X.campaign_loss_verdict(doc({A: "-0.40", B: "-0.20"}),
                                hist(**{A: "-0.40", B: "-0.20"}), NOW)
    assert r["reason"] == "CAMPAIGN_LOSS_EXHAUSTED"
    assert r["loss_basis"] == "GROSS_LOSSES" and "gross_room_usd" in r


def test_campaign_step_fields():
    assert RUN.campaign_step_fields({}) == {}
    assert RUN.campaign_step_fields(None) == {}
    f = RUN.campaign_step_fields({"exposure": {"campaign_loss_halt": {
        "ok": True, "reason": None, "loss_basis": "GROSS_LOSSES",
        "gross_lost_usd": "0.1", "gross_room_usd": "0.5"}}})
    assert f["campaign_loss"]["loss_basis"] == "GROSS_LOSSES"
    assert f["campaign_loss"]["gross_room_usd"] == "0.5"


@pytest.mark.parametrize("book,want", [
    ({"reason": "BOOK_READ_FAILED:TimeoutError"},
     "BOOK_READ_FAILED:TimeoutError"),
    ({"book_reason": "AUTH_STALE"}, "AUTH_STALE"),
    ({"bid": None, "ask": None}, "QUOTE_MISSING:BOTH"),
    ({"bid": "0.4", "ask": None}, "QUOTE_MISSING:ASK"),
    ({"bid": "0.4", "ask": "0.5", "age_s": None}, "BOOK_AGE_UNREADABLE"),
    ({"bid": "0", "ask": "0.5", "age_s": 1}, "BID_NOT_POSITIVE"),
    ({"bid": "0.5", "ask": "0.5", "age_s": 1}, "CROSSED_OR_LOCKED"),
    ({"bid": "0.5", "ask": "1", "age_s": 1}, "ASK_AT_OR_ABOVE_ONE"),
])
def test_book_reason_is_set_on_every_book_unusable(book, want):
    assert RUN.step_book_reason(book, {"why": "BOOK_UNUSABLE"}) == want


def test_book_reason_unchanged_off_book_unusable():
    assert RUN.step_book_reason({"bid": "0.4"}, {"why": "HOLD"}) is None
    assert RUN.step_book_reason({"reason": "X"}, {"why": "HOLD"}) == "X"


def test_step_line_carries_decision_utc_before_send_and_p_age():
    src = inspect.getsource(RUN.Session.trade) if hasattr(
        RUN, "Session") else inspect.getsource(RUN)
    i_dec = src.index("_decision_utc = dt.datetime.fromtimestamp(")
    i_step = src.index("rep = self.ex.step(")
    assert i_dec < i_step
    blk = src[src.index('self._log("L5_BTC5M_STEP"'):]
    assert '"decision_utc": _decision_utc' in blk
    assert '"p_age_s": est.get("index_age_s")' in blk
    assert '"book_reason": step_book_reason(book, rep)' in blk
    assert "**campaign_step_fields(rep)" in blk


# ------------------------------------------------ off-parity

def test_healthy_campaign_reports_no_terminal(rig):
    rep = rig.tick(5).go(t=5.0, bid="0.50", ask="0.51")
    assert "campaign_terminal" not in rep
    assert rep["action"] != "CAMPAIGN_TERMINAL"
    assert rig.ex._campaign_terminal is None
