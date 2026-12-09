"""The proposed bounded-validation profile: averaging-down gate + trend
block + taker shadow, all ON together on the favourite simple profile.
Engine passes run without error, every send is post-only (maker), the
shadow logs and never executes, and a deteriorating history still blocks
adds while held inventory is never sold. No network, no orders, no money."""
import json
import time
from decimal import Decimal as D

from src import pmus_sports_two_sided as M
from src import pmus_taker_shadow as TS
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder, _levels
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)


def _profile(bb, monkeypatch):  # noqa: F811
    e, v, box = bb
    _ladder(monkeypatch, v, n=3, edge="0")
    monkeypatch.setattr(M, "BEST_BID_ACQ_FRESH_FAIR", False)
    monkeypatch.setattr(M, "BEST_BID_AS_USD", D("0"))
    monkeypatch.setattr(M, "BEST_BID_ACQ_TREND", True)
    monkeypatch.setattr(M, "BEST_BID_ACQ_AVGDOWN_EDGE", D("0.01"))
    monkeypatch.setattr(M, "BEST_BID_ACQ_AVGDOWN_MAX_AGE_S", D("5"))
    monkeypatch.setattr(TS, "ON", True)
    v.bid, v.ask = D("0.40"), D("0.41")
    box["prob"] = {"p": D("0.40"), "lo": D("0.39"), "hi": D("0.41"),
                   "source": "live", "age_s": "1"}
    v.__dict__["_depth"] = {SLUG: (time.monotonic(), {
        "bid": D("0.40"), "bid_qty": D("4"), "ask": D("0.41"),
        "ask_qty": D("3")})}
    sent = []
    real = v.place

    def spy(slug, side, px, qty, stage, post_only=True):
        sent.append(post_only)
        return real(slug, side, px, qty, stage, post_only=post_only)
    monkeypatch.setattr(v, "place", spy)
    return e, v, box, sent


def _prime(e, fair, book, secs=180, dt=5.0):
    now = time.time()
    for i in range(int(secs / dt) + 1):
        b = D(str(book(i)))
        e._bb_trend_note(SLUG, now - secs + i * dt, {"p": D(str(fair(i)))},
                         b - D("0.005"), b + D("0.005"))


def test_all_three_on_maker_only_shadow_logged(bb, monkeypatch, capsys):  # noqa
    e, v, box, sent = _profile(bb, monkeypatch)
    for i in range(8):
        e.step_market(SLUG)
        if i == 2:
            op = [o for o in v.orders.values() if o["open"]]
            if op:
                op[0].update(filled=op[0]["qty"], open=False)
    out = capsys.readouterr().out
    assert sent and all(p is True for p in sent)
    assert getattr(v, "taker", []) == []
    rows = [json.loads(l.split(" ", 1)[1]) for l in out.splitlines()
            if l.startswith("PMUS_TWO_SIDED ") and '"TAKER_SHADOW"' in l]
    assert rows and all(r["executed"] is False for r in rows)
    assert "Traceback" not in out and "_error" not in out


def test_all_three_on_deteriorating_blocks_adds_never_sells(
        bb, monkeypatch, capsys):  # noqa: F811
    e, v, box, sent = _profile(bb, monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"]["NO"], mk["cost"]["NO"] = D("0.4"), D("0.252")   # avg 0.63
    f = lambda i: 0.33 + 0.002 * i                              # noqa: E731
    _prime(e, f, f)
    e.step_market(SLUG)
    assert not _levels(v, "NO")
    assert mk["pos"]["NO"] == D("0.4")
    assert all(p is True for p in sent)
    a = e._bb_admit(SLUG, box["prob"], "NO", D("0.58"))
    assert not a["ok"] and a["why"].startswith("acq_trend:"), a
