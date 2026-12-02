"""Freshness changes (2 Dec 2026), both default OFF.

1. PMUS_BEST_BID_INTL_RECHECK: when the international book moves between
   engine steps, the favourite simple profile's resting best-bid / ladder
   bids are re-judged at once against the fair recomputed from memory; a
   bid whose admission now fails is CANCELLED (never replaced, never a
   taker). A bid pairing held inventory inside the pair cap is kept.
2. Kalshi age since the price last CHANGED (chg_age_s, always exposed) and
   PMUS_LIVE_FAIR_KALSHI_STALE_S: a Kalshi reading unchanged for N s while
   the intl book moved is not allowed to refuse / widen the intl fair.

No network, no orders, no money."""
from decimal import Decimal as D

import pytest

from src import pmus_sports_live_fair as LF
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import _fill, bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder, _levels, _fill_at
from tests.test_pmus_best_bid_acq_simple import WIDE_YES, _G
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)


# ------------------------------------------------------------- task 1
def _setup(e, v, box, monkeypatch):
    _ladder(monkeypatch, v, n=3)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert _levels(v) == {D("0.55"): D("0.20"), D("0.54"): D("0.20"),
                          D("0.53"): D("0.20")}
    e.guard = _G(None)                   # intl guard verdict: ok


def _no_net(v, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network call in the intl hook")
    monkeypatch.setattr(v, "gget", boom, raising=False)


def test_default_off():
    import os
    if os.getenv("PMUS_BEST_BID_INTL_RECHECK") is None:
        assert M.BEST_BID_INTL_RECHECK is False


def test_flag_off_intl_move_leaves_ladder_resting(bb, monkeypatch):
    e, v, box = bb
    _setup(e, v, box, monkeypatch)
    box["prob"] = dict(WIDE_YES, p=D("0.535"), lo=D("0.50"), hi=D("0.57"))
    e._intl_check(SLUG, 0.0)
    assert len(_levels(v)) == 3          # unchanged: waits for next step


def test_intl_move_cancels_failing_ladder_bids_flat(bb, monkeypatch, capsys):
    e, v, box = bb
    _setup(e, v, box, monkeypatch)
    monkeypatch.setattr(M, "BEST_BID_INTL_RECHECK", True)
    _no_net(v, monkeypatch)
    n_orders = len(v.orders)
    # fresh fair falls to 0.535: 0.55 and 0.54 now fail admission
    box["prob"] = dict(WIDE_YES, p=D("0.535"), lo=D("0.50"), hi=D("0.57"))
    e._intl_check(SLUG, 0.0)
    assert _levels(v) == {D("0.53"): D("0.20")}
    assert len(v.orders) == n_orders     # cancel only: nothing placed
    out = capsys.readouterr().out
    assert out.count("BEST_BID_INTL_RECHECK_CANCEL") == 2
    assert e._bb_irc_stats["cancelled"] == 2


def test_intl_move_cancels_when_unbalanced(bb, monkeypatch):
    """The old hook covered only two_sided_extend when unbalanced; the
    ladder's bids (rn1 stages) are now covered too."""
    e, v, box = bb
    _setup(e, v, box, monkeypatch)
    _fill_at(v, "0.55")
    e.step_market(SLUG)
    mk = e.b.m(SLUG)
    assert D(str(mk["pos"]["YES"])) > D(str(mk["pos"]["NO"]))
    before = _levels(v)
    box["prob"] = dict(WIDE_YES, p=D("0.535"), lo=D("0.50"), hi=D("0.57"))
    e._intl_check(SLUG, 0.0)             # flag off: unchanged
    assert _levels(v) == before
    monkeypatch.setattr(M, "BEST_BID_INTL_RECHECK", True)
    e._intl_check(SLUG, 0.0)
    assert all(px <= D("0.53") for px in _levels(v))


def test_no_cancel_when_admission_still_passes(bb, monkeypatch):
    e, v, box = bb
    _setup(e, v, box, monkeypatch)
    monkeypatch.setattr(M, "BEST_BID_INTL_RECHECK", True)
    box["prob"] = dict(WIDE_YES, p=D("0.58"), hi=D("0.62"))
    e._intl_check(SLUG, 0.0)
    assert len(_levels(v)) == 3


def test_no_fair_does_not_act_between_steps(bb, monkeypatch):
    """No fair now: the hook does nothing (the next step's fail-closed
    reconcile handles it), and nothing new is ever placed."""
    e, v, box = bb
    _setup(e, v, box, monkeypatch)
    monkeypatch.setattr(M, "BEST_BID_INTL_RECHECK", True)
    box["prob"] = None
    n_orders = len(v.orders)
    e._intl_check(SLUG, 0.0)
    assert len(_levels(v)) == 3 and len(v.orders) == n_orders
    assert e._bb_irc_stats["no_fair"] == 1


def test_pairing_bid_is_kept(bb, monkeypatch):
    """A NO bid pairing held YES inside the pair cap is risk-reducing and
    is never cancelled by the hook, even when its own admission fails."""
    e, v, box = bb
    _setup(e, v, box, monkeypatch)
    monkeypatch.setattr(M, "BEST_BID_INTL_RECHECK", True)
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = "1", "0.50"
    oid = "pairNO"
    o = {"side": "NO", "px": "0.40", "qty": "1", "filled": "0",
         "open": True, "stage": "rn1_open"}
    mk["orders"][oid] = dict(o)
    v.orders[oid] = dict(o, id=oid, slug=SLUG)
    box["prob"] = dict(WIDE_YES, p=D("0.70"), lo=D("0.65"), hi=D("0.75"))
    assert not e._bb_admit(SLUG, box["prob"], "NO", D("0.40"))["ok"]
    assert e._bb_pairing(mk, "NO", D("0.40"), M.ONE)
    e._intl_check(SLUG, 0.0)
    assert mk["orders"][oid]["open"]


def test_not_simple_profile_is_untouched(bb, monkeypatch):
    e, v, box = bb
    _setup(e, v, box, monkeypatch)
    monkeypatch.setattr(M, "BEST_BID_INTL_RECHECK", True)
    monkeypatch.setattr(M, "BEST_BID_ACQ_SIMPLE", False)
    box["prob"] = dict(WIDE_YES, p=D("0.535"), lo=D("0.50"), hi=D("0.57"))
    e._intl_check(SLUG, 0.0)
    assert len(_levels(v)) == 3


# ------------------------------------------------------------- task 2
def _kalshi_get(price):
    def get(path):
        return {"markets": [{"ticker": "T", "status": "active",
                             "yes_bid_dollars": price[0],
                             "yes_ask_dollars": price[1]}]}
    return get


def test_kalshi_change_time_is_tracked():
    from src import pmus_sports_kalshi as KS
    clock = [1000.0]
    price = ["0.50", "0.52"]
    kf = KS.KalshiFair(_kalshi_get(price), clock=lambda: clock[0])
    kf.set_want(["T"])
    kf.poll_once()
    assert kf.chg["T"] == 1000.0
    clock[0] = 1010.0
    kf.poll_once()                               # same price
    assert kf.chg["T"] == 1000.0 and kf.top["T"]["t"] == 1010.0
    price[0] = "0.51"
    clock[0] = 1012.0
    kf.poll_once()
    assert kf.chg["T"] == 1012.0
    # the top entry's shape is unchanged
    assert set(kf.top["T"]) == {"bid", "ask", "t"}


def test_kalshi_ref_exposes_age_since_change():
    clock = [1000.0]
    kr = LF.KalshiRef(get_json=_kalshi_get(["0.50", "0.52"]),
                      clock=lambda: clock[0])
    kr.map["s"] = {"ticker": "T"}
    kr.kf.set_want(["T"])
    kr.poll_once()
    clock[0] = 1020.0
    kr.poll_once()
    clock[0] = 1021.0
    rd = kr.reading("s")
    assert rd["age_s"] == 1.0 and rd["chg_age_s"] == 21.0


C = {"max_age_s": 15.0, "max_spread": D("0.06"), "max_disagree": D("0.04"),
     "base_half": D("0.005"), "drift_per_s": D("0.001"),
     "require_confirm": False}


def test_combine_stale_param_default_identical():
    rd = {"intl": {"bid": 0.60, "ask": 0.61, "age_s": 0.1},
          "kalshi": {"bid": 0.54, "ask": 0.55, "age_s": 1.0,
                     "chg_age_s": 40.0}}
    a = LF.combine(rd, ["intl", "kalshi"], C)
    assert a["why"] == "live_fair_disagree"          # fail closed default
    assert a["by_source"]["kalshi"]["chg_age_s"] == 40.0
    b = LF.combine(rd, ["intl", "kalshi"], C, stale={"kalshi"})
    assert b["ok"] and b["confirmed_by"] == [] and b["disagree"] == "0"
    assert b["by_source"]["kalshi"]["stale_ignored"] is True
    # a stale PRIMARY is never dropped (only a confirming source)
    c = LF.combine({"kalshi": rd["kalshi"]}, ["intl", "kalshi"], C,
                   stale={"kalshi"})
    assert c["ok"] and c["source"] == "live:kalshi"


class _IG:
    def __init__(self):
        self.intl = type("B", (), {})()
        self.intl.top = {"tok": {"bid": 0.60, "ask": 0.61, "t": 0.0}}
        self.now = 0.0
        self.intl.clock = lambda: self.now

    def token(self, slug):
        return "tok"


class _KR:
    def __init__(self):
        self.r = {"bid": 0.54, "ask": 0.55, "age_s": 1.0, "chg_age_s": 40.0}

    def note(self, slug):
        pass

    def reading(self, slug):
        return dict(self.r)


def _lf_run(monkeypatch, stale_s):
    """intl moves 0.565 -> 0.605 over 30 s while Kalshi sits at 0.545."""
    import time as _t
    monkeypatch.setenv("PMUS_LIVE_FAIR_SOURCES", "intl,kalshi")
    if stale_s is None:
        monkeypatch.delenv("PMUS_LIVE_FAIR_KALSHI_STALE_S", raising=False)
    else:
        monkeypatch.setenv("PMUS_LIVE_FAIR_KALSHI_STALE_S", stale_s)
    g, k = _IG(), _KR()
    lf = LF.LiveFair(g, k, log=None)
    wall = [10000.0]
    monkeypatch.setattr(_t, "time", lambda: wall[0])
    outs = []
    for i, mid in enumerate((0.565, 0.575, 0.585, 0.595, 0.605)):
        wall[0] = 10000.0 + 7.5 * i
        g.now = wall[0]
        g.intl.top["tok"] = {"bid": mid - 0.005, "ask": mid + 0.005,
                             "t": wall[0]}
        outs.append(lf.band("s"))
    return lf, outs


def test_live_fair_kalshi_stale_flag_off_parity(monkeypatch):
    lf, outs = _lf_run(monkeypatch, None)
    assert outs[-1] is None                         # disagree refuses
    assert lf.last["s"]["why"] == "live_fair_disagree"
    assert lf.stats.get("kalshi_stale_ignored", 0) == 0


def test_live_fair_kalshi_stale_flag_on(monkeypatch):
    lf, outs = _lf_run(monkeypatch, "20")
    assert outs[0] is not None                      # agrees at the start
    assert outs[-1] is not None and outs[-1]["source"] == "live:intl"
    assert lf.last["s"]["by_source"]["kalshi"]["stale_ignored"] is True
    assert lf.stats["kalshi_stale_ignored"] >= 1


def test_live_fair_kalshi_stale_needs_intl_move(monkeypatch):
    """Kalshi unchanged but intl ALSO flat: a disagreement still refuses
    (the stale exemption needs evidence that intl moved)."""
    import time as _t
    monkeypatch.setenv("PMUS_LIVE_FAIR_SOURCES", "intl,kalshi")
    monkeypatch.setenv("PMUS_LIVE_FAIR_KALSHI_STALE_S", "20")
    g, k = _IG(), _KR()
    lf = LF.LiveFair(g, k, log=None)
    wall = [10000.0]
    monkeypatch.setattr(_t, "time", lambda: wall[0])
    for i in range(5):
        wall[0] = 10000.0 + 7.5 * i
        g.now = wall[0]
        g.intl.top["tok"] = {"bid": 0.60, "ask": 0.61, "t": wall[0]}
        out = lf.band("s")
    assert out is None and lf.last["s"]["why"] == "live_fair_disagree"


def test_live_fair_kalshi_recent_change_still_refuses(monkeypatch):
    lf_k = _KR()
    lf_k.r["chg_age_s"] = 3.0
    import time as _t
    monkeypatch.setenv("PMUS_LIVE_FAIR_SOURCES", "intl,kalshi")
    monkeypatch.setenv("PMUS_LIVE_FAIR_KALSHI_STALE_S", "20")
    g = _IG()
    lf = LF.LiveFair(g, lf_k, log=None)
    wall = [10000.0]
    monkeypatch.setattr(_t, "time", lambda: wall[0])
    for i, mid in enumerate((0.565, 0.585, 0.605)):
        wall[0] = 10000.0 + 10 * i
        g.now = wall[0]
        g.intl.top["tok"] = {"bid": mid - 0.005, "ask": mid + 0.005,
                             "t": wall[0]}
        out = lf.band("s")
    assert out is None and lf.last["s"]["why"] == "live_fair_disagree"
