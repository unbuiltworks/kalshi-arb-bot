"""C2-restoration gates (C2_VS_LATER audit, 2026-12-13). Each gate's default keeps today's behaviour."""
from __future__ import annotations

import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_winwin_seed as WW
from tests.test_l5_btc5m_winwin_twosided import LIM, TWO, Z

GATES = (WW.ATOMIC_SET_ENV, WW.COMPLETION_REPRICE_ENV, WW.POSTPAIR_SIZING_ENV, WW.COMPLETION_CAP_ENV,
         WW.COMPLETION_RISK_ENV)
C2_OFF = {WW.ATOMIC_SET_ENV: "OFF", WW.COMPLETION_REPRICE_ENV: "OFF", WW.POSTPAIR_SIZING_ENV: "LADDER"}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in GATES:
        monkeypatch.delenv(k, raising=False)


def cfg():
    return WW.config({WW.PARAMS_ENV: TWO})


def ps(**kw):
    a = dict(pending=[], fills=[], cfg=cfg(), cap_usd=D("2"), limits=LIM)
    a.update(kw)
    return WW.propose_set(**a)


def test_defaults_are_todays_behaviour():
    assert WW.atomic_set_on() and WW.completion_reprice_mode() == "C4" and not WW.postpair_ladder()
    assert WW.completion_cap(D("0.9")) == D("0.9")


def test_parsing_and_cap_clamp(monkeypatch):
    for k, v in C2_OFF.items():
        monkeypatch.setenv(k, v)
    assert not WW.atomic_set_on() and WW.completion_reprice_mode() == "OFF" and WW.postpair_ladder()
    monkeypatch.setenv(WW.COMPLETION_CAP_ENV, "1.00")
    assert WW.completion_cap(D("0.9")) == D("0.98")        # near-$1 completion stays locked
    monkeypatch.setenv(WW.COMPLETION_CAP_ENV, "0.40")
    assert WW.completion_cap(D("0.9")) == D("0.9")         # nonsense ignored


ONE_SIDED = dict(qty={"UP": Z["UP"], "DOWN": D("0.5")}, cost={"UP": Z["UP"], "DOWN": D("0.26")})


def test_reprice_off_keeps_the_resting_complement(monkeypatch):
    """C4 moves a resting complement up to min(bid, T - fee - avg) (cancel/replace); OFF (C2) keeps it."""
    kw = dict(ONE_SIDED, book={"bid": "0.45", "ask": "0.47"}, t_in_window_s=40,
              own=[("UP", D("0.5"), D("0.35"))])
    out, tr = ps(**kw)
    assert tr["completion_reprice"]["reason"] == "BETTER_ADMISSIBLE_MAKER"
    assert [o["price"] for o in out if o["side"] == "UP"] != [D("0.35")]
    monkeypatch.setenv(WW.COMPLETION_REPRICE_ENV, "OFF")
    out, tr = ps(**kw)
    assert "completion_reprice" not in tr
    assert [o["price"] for o in out if o["side"] == "UP"] == [D("0.35")]


def test_dynamic_completion_joins_bid_within_cap_1610z(monkeypatch):
    """C5 16:10z: DOWN filled ~0.52; UP bid 0.43-0.49 for ~20 s; T(t)-capped complement sat at 0.38-0.41.
    DYNAMIC with cap 0.98 may join the bid (pair 0.97 <= 0.98) when the expected net says so."""
    kw = dict(qty={"UP": Z["UP"], "DOWN": D("0.5")}, cost={"UP": Z["UP"], "DOWN": D("0.26")},
              book={"bid": "0.45", "ask": "0.46"}, t_in_window_s=120)
    base, _ = ps(**kw)
    up0 = [o["price"] for o in base if o["side"] == "UP"]
    assert up0 and up0[0] <= D("0.42")                          # today: T(120 s) = 0.946 caps the pair
    monkeypatch.setenv(WW.COMPLETION_REPRICE_ENV, "DYNAMIC")
    monkeypatch.setenv(WW.COMPLETION_CAP_ENV, "0.98")
    out, tr = ps(**kw)
    up = [o["price"] for o in out if o["side"] == "UP"]
    d = tr["completion_dynamic"]
    assert up and up[0] > up0[0] and up[0] + D("0.52") <= D("0.98")
    assert up[0] <= D("0.45")                                   # never crosses
    monkeypatch.setenv(WW.COMPLETION_CAP_ENV, "0.96")
    out, _ = ps(**kw)
    assert all(o["price"] + D("0.52") <= D("0.96") for o in out if o["side"] == "UP")
    assert d["why"] in ("OK", "KEEP_RESTING")


def test_dynamic_keeps_resting_unless_strictly_better_and_more_likely(monkeypatch):
    monkeypatch.setenv(WW.COMPLETION_REPRICE_ENV, "DYNAMIC")
    monkeypatch.setenv(WW.COMPLETION_CAP_ENV, "0.98")
    kw = dict(ONE_SIDED, book={"bid": "0.45", "ask": "0.46"}, t_in_window_s=40)
    p, tr = WW.dynamic_completion_price(side="UP", book=kw["book"], heavy_avg=D("0.52"), fee=D("0"),
                                        cap=D("0.98"), t=D("40"), rest=D("0.45"))
    assert p == D("0.45") and tr["why"] == "KEEP_RESTING"      # at the bid already: queue kept
    p2, tr2 = WW.dynamic_completion_price(side="UP", book=kw["book"], heavy_avg=D("0.52"), fee=D("0"),
                                          cap=D("0.98"), t=D("200"), rest=D("0.30"))
    assert p2 > D("0.30") and tr2["why"] != "KEEP_RESTING"


def test_postpair_ladder_sizes(monkeypatch):
    kw = dict(qty={"UP": D("0.5"), "DOWN": D("0.5")}, cost={"UP": D("0.22"), "DOWN": D("0.22")},
              book={"bid": "0.49", "ask": "0.51"}, t_in_window_s=60)
    monkeypatch.setenv(WW.POSTPAIR_SIZING_ENV, "LADDER")
    out, tr = ps(**kw)
    assert tr.get("postpair_sizing") == "LADDER"
    assert all(o["qty"] in (D("0.5"), D("0.25"), D("0.12"), D("0.13")) for o in out)
    assert not any(x.get("why") == "LARGEST_ADMISSIBLE" for x in tr.get("tries", []))


C2STEPS = Path("/tmp/claude-0/s/528723647497/scratchpad/trendfail/c2steps.json")


@pytest.mark.skipif(not C2STEPS.exists(), reason="C2 STEP sample not present")
def test_c2_gates_off_reproduce_c2_opening_decision(monkeypatch):
    """where comparable: the flat opening step of the C2 sample (window 0100z, t=8.2 s, book 0.58/0.59):
    C2 placed UP 0.53 x 0.5 + DOWN 0.36 x 0.5. Later steps depend on resting-order state the sample does not
    carry, so only the flat decision is compared."""
    for k, v in C2_OFF.items():
        monkeypatch.setenv(k, v)
    st = next(s for s in json.loads(C2STEPS.read_text()) if s.get("placed"))
    out, _ = ps(qty=dict(Z), cost=dict(Z), book={"bid": st["bid"], "ask": st["ask"]},
                t_in_window_s=D(str(st["t_in_window_s"])))
    got = sorted((o["side"], o["price"], o["qty"]) for o in out)
    want = sorted((s, D(p), D(q)) for s, p, q, _ in st["placed"])
    assert got == want
