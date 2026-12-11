"""BTC5m campaign hard expiry on the independent watchdog (ported from the
lane release e84ef9c2). Exact-id cancel first; the account-wide halt only
as a last resort, because it also stops the sports lanes."""
import datetime as dt

from src import l5_halt_gate as HG
from src import l5_watchdog as W

UTC = dt.timezone.utc
WEXP = dt.datetime(2026, 12, 11, 1, 0, 0, tzinfo=UTC)
WNOW = WEXP + dt.timedelta(seconds=10)            # inside the 30 s grace
LATE = WEXP + dt.timedelta(seconds=40)            # past the grace
B5 = "cpc-btc-updown-5m-2026-12-11-0100z"
SPORTS = "aec-nba-xyz"


def _row(oid, slug, created):
    return {"id": oid, "marketSlug": slug, "state": "ORDER_STATE_OPEN",
            "leavesQuantity": "1.00", "cumQuantity": "0",
            "createTime": created}


class _Venue:
    def __init__(self, rows, refuse=()):
        self.rows = {r["id"]: dict(r) for r in rows}
        self.cancelled, self.refuse = [], set(refuse)

    def open_orders(self):
        return [dict(r) for r in self.rows.values()]

    def order(self, oid):
        r = self.rows[oid]
        return dict(r, manualOrderIndicator=r.get("_ind", W.AUTOMATIC))

    def cancel(self, oid, market_slug=None):
        self.cancelled.append((oid, market_slug))
        if oid in self.refuse:
            raise RuntimeError("venue refused")
        self.rows[oid].update(state="ORDER_STATE_CANCELED",
                              leavesQuantity="0")


class _Oracle:
    def __init__(self, rows):
        self.rows = rows

    def claimed(self):
        return dict(self.rows)


CLAIMS = {"V1": {"market": B5}, "V2": {"market": B5}, "V3": {"market": B5},
          "S1": {"market": SPORTS}, "M1": {"market": B5}}


def _wd(tmp_path, venue, **kw):
    kw.setdefault("cancel_enabled", True)
    kw.setdefault("btc5m_hard_expiry", WEXP)
    return W.Watchdog(venue, HG.HaltAsserter(HG.FileStore(str(tmp_path)),
                                             who="t"),
                      max_order_age_s=300, oracle=_Oracle(CLAIMS), **kw)


def _permitted(tmp_path):
    return HG.HaltGate(HG.FileStore(str(tmp_path))).submissions_permitted()


def _halted(tmp_path):
    kind, rec = HG._classify(HG.FileStore(str(tmp_path)))
    return kind == "PRESENT" and rec is not None and rec.get("halt") is not False


def test_cancels_btc5m_by_exact_id_and_leaves_sports_alone(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T00:59:50Z"),
                _row("S1", SPORTS, "2026-12-11T00:59:50Z")])
    out = _wd(tmp_path, v).sweep(now=WNOW)
    assert v.cancelled == [("V1", B5)]
    info = out["btc5m_hard_expiry"]
    assert info["targets"] == 1 and info["remaining"] == []
    assert info["halt"] is None and out["halted"] is None
    assert not _halted(tmp_path)


def test_manual_btc5m_order_never_cancelled(tmp_path):
    r = _row("M1", B5, "2026-12-11T00:59:50Z")
    r["_ind"] = "MANUAL_ORDER_INDICATOR_MANUAL"
    v = _Venue([r])
    out = _wd(tmp_path, v).sweep(now=WNOW)
    assert v.cancelled == []
    assert any(n.get("why") == "VENUE_SAYS_MANUAL" for n in out["not_ours"])


def test_unclaimed_btc5m_order_never_cancelled(tmp_path):
    v = _Venue([_row("X9", B5, "2026-12-11T00:59:50Z")])
    out = _wd(tmp_path, v).sweep(now=WNOW)
    assert v.cancelled == []
    assert out["btc5m_hard_expiry"]["halt"] is None      # within grace


def test_one_late_submission_cancelled_cleanly_does_not_halt(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T01:00:05Z")])
    out = _wd(tmp_path, v).sweep(now=WNOW)
    assert out["btc5m_hard_expiry"]["submitted_after_expiry"] == ["V1"]
    assert v.cancelled == [("V1", B5)]
    assert not _halted(tmp_path)


def test_repeated_late_submissions_halt(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T01:00:05Z")])
    wd = _wd(tmp_path, v)
    wd.sweep(now=WNOW)
    assert not _halted(tmp_path)
    v.rows["V2"] = _row("V2", B5, "2026-12-11T01:00:20Z")
    out = wd.sweep(now=WNOW + dt.timedelta(seconds=15))
    assert ("V2", B5) in v.cancelled                     # still cancelled first
    assert out["btc5m_hard_expiry"]["halt"] == "REPEATED_LATE_SUBMISSIONS"
    assert _halted(tmp_path) and _permitted(tmp_path) is False


def test_late_submission_that_cannot_be_cancelled_halts(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T01:00:05Z")], refuse={"V1"})
    out = _wd(tmp_path, v).sweep(now=WNOW)
    assert out["btc5m_hard_expiry"]["halt"] == "LATE_SUBMISSION_NOT_CANCELLED"
    assert _halted(tmp_path)


def test_pre_expiry_order_failing_cancel_waits_for_grace(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T00:59:50Z")], refuse={"V1"})
    wd = _wd(tmp_path, v)
    assert wd.sweep(now=WNOW)["btc5m_hard_expiry"]["halt"] is None
    assert not _halted(tmp_path)
    out = wd.sweep(now=LATE)
    assert out["btc5m_hard_expiry"]["halt"] == "ORDER_STILL_OPEN_PAST_GRACE"
    assert _halted(tmp_path)


def test_no_cancel_power_halts_only_after_grace(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T00:59:50Z")])
    wd = _wd(tmp_path, v, cancel_enabled=False)
    assert wd.sweep(now=WNOW)["halted"] is None and not _halted(tmp_path)
    out = wd.sweep(now=LATE)
    assert v.cancelled == []
    assert out["btc5m_hard_expiry"]["halt"] == \
        "NO_CANCEL_POWER_ORDER_OPEN_PAST_GRACE"
    assert _halted(tmp_path)


def test_sports_only_book_past_expiry_never_halts(tmp_path):
    v = _Venue([_row("S1", SPORTS, "2026-12-11T01:00:30Z")])
    out = _wd(tmp_path, v).sweep(now=LATE)
    assert v.cancelled == [] and out["btc5m_hard_expiry"]["targets"] == 0
    assert not _halted(tmp_path)


def test_nothing_before_expiry_and_unset_is_inert(tmp_path):
    v = _Venue([_row("V1", B5, "2026-12-11T00:59:50Z")])
    out = _wd(tmp_path, v).sweep(now=WEXP - dt.timedelta(seconds=5))
    assert v.cancelled == [] and out["btc5m_hard_expiry"]["passed"] is False
    out = _wd(tmp_path, v, btc5m_hard_expiry=None).sweep(now=LATE)
    assert "btc5m_hard_expiry" not in out and v.cancelled == []


def test_env(monkeypatch):
    monkeypatch.delenv(W.BTC5M_HARD_EXPIRY_ENV, raising=False)
    assert W.btc5m_hard_expiry_from_env() is None
    monkeypatch.setenv(W.BTC5M_HARD_EXPIRY_ENV, "2026-12-11T01:00:00Z")
    assert W.btc5m_hard_expiry_from_env() == WEXP
    for bad in ("soon", "2026-12-11T01:00:00"):
        monkeypatch.setenv(W.BTC5M_HARD_EXPIRY_ENV, bad)
        assert W.btc5m_hard_expiry_from_env() == W.HARD_EXPIRY_UNREADABLE
    monkeypatch.setenv(W.BTC5M_HARD_EXPIRY_GRACE_ENV, "junk")
    assert W._hard_expiry_kw()["hard_expiry_grace_s"] == 30.0
    monkeypatch.setenv(W.BTC5M_HARD_EXPIRY_GRACE_ENV, "45")
    assert W._hard_expiry_kw()["hard_expiry_grace_s"] == 45.0
