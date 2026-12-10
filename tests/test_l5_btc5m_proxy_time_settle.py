"""Event-time index age, guard strictness, p_up invariance, and the
read-only venue settlement-price reconciliation."""
import math
import random

import pytest

from src import l5_btc_reference as BR
from src import l5_btc5m_settle_recon as SR

WS = 1794334500.0
WE = WS + 300.0
SLUG = "cpc-btc-updown-5m-2026-11-10-1815z"


def walk(n=1200, end=None, seed=7):
    rng = random.Random(seed)
    end = int(WS) + 120 if end is None else end
    raw, x = [], 73000.0
    for _ in range(n + 60):
        x += rng.gauss(0, 3.0)
        raw.append(x)
    t0 = end - n + 1
    return [(t0 + i, sum(raw[i:i + 60]) / 60.0) for i in range(n)]


def legacy_age(now, bucket):
    return now - (bucket + 1.0)


def legacy_verdict(now, bucket):
    """The guard as it was before the fix (MAX 3.0, SKEW 2.0, T+1)."""
    a = legacy_age(now, bucket)
    if a > 3.0:
        return "INDEX_STALE"
    if a < -2.0:
        return "CLOCK_MISALIGNED"
    return None


def est(s, now, **kw):
    return BR.probability_up(series=s, strike=73000.0, window_end=WS + 900,
                             now=now, **kw)


# ======================================================== timestamp meaning
def test_age_is_now_minus_event_time():
    s = walk()
    T = s[-1][0]
    e = est(s, now=T + 0.4, received_t=T + 0.25)
    assert e["ok"]
    assert e["bucket_t"] == T
    assert e["index_age_s"] == pytest.approx(0.4)
    assert e["receive_lag_s"] == pytest.approx(0.25)


def test_effective_margins_documented():
    # stale: now - T > 3.0 (was > 4.0); misaligned: now - T < -1.0 (same)
    assert BR.MAX_AGE_S == 3.0 and BR.CLOCK_SKEW_S == 1.0


@pytest.mark.parametrize("off", [x / 10.0 for x in range(-30, 61)])
def test_guard_never_looser_than_before(off):
    s = walk()
    T = s[-1][0]
    e = est(s, now=T + off)
    old = legacy_verdict(T + off, T)
    new = e["reason"] if e["reason"] in ("INDEX_STALE",
                                         "CLOCK_MISALIGNED") else None
    if old is not None:
        assert new == old            # anything refused before still is
    if new is not None and old is None:
        # only change: stale in (3, 4] seconds of event-time age
        assert new == "INDEX_STALE" and 3.0 < off <= 4.0


@pytest.mark.parametrize("off", [0.07, 0.4, 1.0, 2.5])
def test_p_up_and_seconds_left_unchanged(off):
    s = walk()
    T = s[-1][0]
    e = est(s, now=T + off)
    assert e["ok"]
    # seconds_left depends only on bucket and window_end, never on now
    assert e["seconds_left"] == (WS + 900 - 1.0) - T
    ref = est(s, now=T + 0.07)
    assert e["p_up"] == ref["p_up"] and e["z"] == ref["z"]
    assert math.isfinite(e["p_up"])


# ============================================================ settle recon
def market_doc(settle="50222.60", strike="50432.86", slug=SLUG):
    t = {"priceToBeat": {"value": strike, "currency": "USD"}}
    if settle is not None:
        t["settlementPrice"] = {"value": settle, "currency": "USD"}
    return {"market": {"slug": slug, "assetPriceTerms": t}}


def series(settle=50222.60, strike=50432.86):
    return [(int(WS) - 1, strike), (int(WS), 50432.37),
            (int(WE) - 1, settle), (int(WE), 50222.38)]


class Fetch:
    def __init__(self, docs):
        self.docs, self.calls = list(docs), []

    def __call__(self, url):
        self.calls.append(url)
        d = self.docs.pop(0) if len(self.docs) > 1 else self.docs[0]
        if isinstance(d, Exception):
            raise d
        return d


def run(fetch, s=None, now=WE + 5, **kw):
    logs = []
    r = SR.reconcile(SLUG, window_start=WS, window_end=WE,
                     series=series() if s is None else s, now=now,
                     fetch=fetch, log=lambda k, d: logs.append((k, d)), **kw)
    return r, logs


def test_recon_agree():
    f = Fetch([market_doc()])
    r, logs = run(f)
    assert r["agree"] is True and r["status"] == "AGREE"
    assert r["settlement_verification"] == "VERIFIED"
    assert r["outcome_venue"] == r["outcome_own"] == "DOWN"
    assert [k for k, _ in logs] == ["L5_BTC5M_SETTLE_RECON"]
    assert len(f.calls) == 1 and "/v1/market/slug/" + SLUG in f.calls[0]
    for k in ("market", "venue_settle", "own_settle", "venue_strike",
              "own_strike", "outcome_venue", "outcome_own", "agree"):
        assert k in r


def test_recon_disagree_is_loud_and_unverified():
    f = Fetch([market_doc(settle="50500.00")])
    r, logs = run(f)
    assert r["agree"] is False and r["status"] == "DISAGREE"
    assert r["settlement_verification"] == "UNVERIFIED"
    assert r["outcome_venue"] == "UP" and r["outcome_own"] == "DOWN"
    assert "L5_BTC5M_SETTLE_RECON_UNVERIFIED" in [k for k, _ in logs]


def test_recon_unreadable_is_bounded_and_unverified():
    sleeps = []
    f = Fetch([market_doc(settle=None)])
    r, logs = run(f, sleep=sleeps.append)
    assert r["status"] == "UNREADABLE" and r["agree"] is None
    assert r["settlement_verification"] == "UNVERIFIED"
    assert len(f.calls) == SR.MAX_ATTEMPTS
    assert len(sleeps) == SR.MAX_ATTEMPTS - 1
    assert "L5_BTC5M_SETTLE_RECON_UNVERIFIED" in [k for k, _ in logs]


def test_recon_fetch_error_never_raises():
    f = Fetch([OSError("boom")])
    r, _ = run(f)
    assert r["status"] == "UNREADABLE" and len(f.calls) == SR.MAX_ATTEMPTS


def test_recon_retries_until_published():
    f = Fetch([market_doc(settle=None), market_doc()])
    r, _ = run(f)
    assert r["agree"] is True and len(f.calls) == 2


def test_recon_other_market_is_unreadable():
    f = Fetch([market_doc(slug="cpc-btc-updown-5m-other")])
    r, _ = run(f)
    assert r["status"] == "UNREADABLE"


def test_recon_makes_no_call_before_close():
    f = Fetch([market_doc()])
    for now in (WS - 10, WS + 1, WE - 0.001):
        r, logs = run(f, now=now)
        assert r["status"] == "NOT_CLOSED" and r["attempts"] == 0
        assert logs == []
    assert f.calls == []


def test_session_hook_failure_is_unverified_not_raised():
    from src import l5_btc5m_runner as RN
    sess = RN.Session.__new__(RN.Session)
    sess.market = SLUG
    sess.settle_recon_fn = None
    assert RN.Session._settle_recon(sess) is None
    logs = []
    sess._log = lambda k, d: logs.append(k)

    def bad(m):
        raise RuntimeError("x")
    sess.settle_recon_fn = bad
    r = RN.Session._settle_recon(sess)
    assert r["settlement_verification"] == "UNVERIFIED"
    assert logs == ["L5_BTC5M_SETTLE_RECON_UNVERIFIED"]
