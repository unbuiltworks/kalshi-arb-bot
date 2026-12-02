"""Why the shared account-risk record is unreadable must reach the bot's
own log and heartbeat (reliability review 2026-12-02,
analysis/l5/ops/RELIABILITY_20261202.md).

Production 2 Dec 03:00Z: the bot logged ACCOUNT_RISK_SAYS_UNREADABLE and
nothing else for 20+ minutes. The publisher's reason was
UNRESOLVED_COST_BASIS:1, then :2, then :1 -- markets booked at the $1
bound awaiting their measured cost -- but `evaluate()` puts that in `why`,
which the ACCOUNT_RISK log line did not carry, and the line is written only
when the bot's own reason code changes. The verdict (blocked) is unchanged;
only what is reported about it."""
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_two_sided import (  # noqa: F401
    FakeVenue, _risk_doc, eng, risk_on)


def _unreadable(reason):
    d = _risk_doc()
    d["account_risk"] = dict(d["account_risk"], readable=False,
                             reason=reason)
    return d


def _risk_logs(monkeypatch):
    got = []
    real = M.log

    def cap(kind, **kw):
        if kind == "ACCOUNT_RISK":
            got.append(kw)
        return real(kind, **kw)
    monkeypatch.setattr(M, "log", cap)
    return got


def test_publisher_reason_is_logged_and_shown(eng, risk_on, monkeypatch):
    e, v = eng
    logs = _risk_logs(monkeypatch)
    risk_on["doc"] = _unreadable("UNRESOLVED_COST_BASIS:1")
    r = e.account_risk()
    assert r["ok"] is False
    assert r["reason"] == "ACCOUNT_RISK_SAYS_UNREADABLE"
    assert logs[-1]["reason"] == "ACCOUNT_RISK_SAYS_UNREADABLE"
    assert logs[-1]["why"] == "UNRESOLVED_COST_BASIS:1"
    s = e.account_limit_status()
    assert s["would_block_new"] == "ACCOUNT_RISK_SAYS_UNREADABLE"
    assert s["why"] == "UNRESOLVED_COST_BASIS:1"


def test_a_new_publisher_reason_is_logged_even_if_the_code_is_the_same(
        eng, risk_on, monkeypatch):
    e, v = eng
    logs = _risk_logs(monkeypatch)
    risk_on["doc"] = _unreadable("UNRESOLVED_COST_BASIS:1")
    e.account_risk()
    risk_on["doc"] = _unreadable("UNRESOLVED_COST_BASIS:2")
    e.account_risk()
    e.account_risk()                       # unchanged: no new line
    whys = [x.get("why") for x in logs]
    assert whys[-2:] == ["UNRESOLVED_COST_BASIS:1", "UNRESOLVED_COST_BASIS:2"]
    assert len(logs) == 2
    # and recovery is logged as before
    risk_on["doc"] = _risk_doc()
    assert e.account_risk()["ok"] is True
    assert logs[-1]["ok"] is True and logs[-1].get("why") is None


def test_blocking_is_unchanged(eng, risk_on):
    """Reporting only: an unreadable record still blocks new openings."""
    e, v = eng
    risk_on["doc"] = _unreadable("UNRESOLVED_COST_BASIS:1")
    e.select(v.account())
    e.step_market("aec-x")
    assert not [o for o in v.orders.values() if o["open"]]
    assert e.account_risk_blocks() == "ACCOUNT_RISK_SAYS_UNREADABLE"
