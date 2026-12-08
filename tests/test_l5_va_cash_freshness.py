"""VA cash freshness: pass-start cash pairing, start-based cadence, ring."""
import datetime as dt
from types import SimpleNamespace

from src import l5_account_journal as AJ
from src import l5_venue_authoritative as VA
from src import l5_venue_authoritative_publish as VAP

T0 = dt.datetime(2026, 12, 8, 7, 0, tzinfo=dt.timezone.utc)


def _journal():
    return SimpleNamespace(corrupt=None, cursor={"full_pass_utc": "x"},
                           ingest=lambda rows, now: {"appended": 0,
                                                     "revisions": 0},
                           note_pass=lambda **kw: None, events=[])


def _walk(monkeypatch):
    monkeypatch.setattr(AJ.CBA, "walk_activities", lambda *a, **k: {
        "ended": "no_cursor", "rows": [], "pages": 1})


def test_ring_keeps_reading_paired_with_long_pass():
    st = VAP.State()
    for i in range(30):                      # 30 readings, 60 s apart
        st.note_cash(T0 + dt.timedelta(minutes=i), "100", key=float(i))
    cash, t = st.cash_before(T0 + dt.timedelta(minutes=2, seconds=30))
    assert cash == "100" and t == T0 + dt.timedelta(minutes=2)


def test_bounds_unchanged():
    assert VA.CASH_MAX_AGE_S == 300.0
    assert VA.JOURNAL_PASS_MAX_AGE_S == 1800.0


def test_stale_cash_still_refused():
    out = VA.compute(now=T0 + dt.timedelta(seconds=301), sequence=1,
                     ceiling="85", cash_usd="100", cash_read_utc=VA.iso(T0),
                     flows=[], unreadable_keys=[], paid_earnings_usd="0",
                     journal={"full_pass_utc": VA.iso(T0),
                              "last_pass_utc": VA.iso(T0 + dt.timedelta(
                                  seconds=1))}, register=None)
    assert out["status"] == "REFUSED" and out["reason"] == "CASH_STALE"


def test_pass_start_hook_and_start_based_cadence(monkeypatch):
    _walk(monkeypatch)
    calls = []
    ing = AJ.Ingest()
    ing.on_pass_start = calls.append
    ing.last_full_mono = 0.0
    j = _journal()
    assert "pass" in ing.step(j, object(), 1000.0)
    assert calls == [1000.0] and ing.last_pass_start_mono == 1000.0
    # idle is measured from the pass START, not its end
    assert ing.step(j, object(), 1000.0 + AJ.INCREMENTAL_REFRESH_S - 1
                    )["idle"] == "FRESH"
    ing.last_pass_mono = 1000.0 + AJ.INCREMENTAL_REFRESH_S   # long walk end
    assert "pass" in ing.step(j, object(),
                              1000.0 + AJ.INCREMENTAL_REFRESH_S + 10)
    assert len(calls) == 2


def test_hook_failure_does_not_stop_pass(monkeypatch):
    _walk(monkeypatch)
    ing = AJ.Ingest()

    def boom(m):
        raise RuntimeError("x")
    ing.on_pass_start = boom
    ing.last_full_mono = 0.0
    assert "pass" in ing.step(_journal(), object(), 50.0)


def test_publish_prefers_pre_request_wall(monkeypatch):
    monkeypatch.setattr(VAP, "publish_on", lambda env=None: True)
    pre = T0 - dt.timedelta(seconds=3)
    r = SimpleNamespace(available_cash_t=10.0, available_cash_usd="5",
                        available_cash_wall=pre, _account_journal=None)
    VAP.step(r, 10.5, wall=T0)
    assert r._venue_auth.cash[-1][0] == pre
