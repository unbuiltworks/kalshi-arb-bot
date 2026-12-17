"""STALE-BOOK RECOVERY CORRECTION (L5_BTC5M_FB_REFRESH_AFTER_CANCEL=ON;
default off) -- the 2026-12-16 23:30Z sequence, SIMULATED.

Live: maker opening UP 0.33 / DOWN 0.56 (0.5 each); UP filled; after the
30 s patient wait the recovery step read YES 0.23/0.24 (DOWN ask 0.77),
cancelled the DOWN maker by exact id, the cancel was confirmed ~1.4 s
later (fast confirm), by which time the book was ~0.19/0.20 (DOWN ask
0.81); the taker was priced from the step-start book (0.77), rested
unfilled and the single attempt was spent.

Production runner + executor over the simulated venue, exact clock; the
cancel's venue time is modelled by advancing the clock inside the cancel
call. Mechanism evidence only -- never venue, latency or profit evidence.
"""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_open_candidate as OC
from tests import test_l5_btc5m_ww_open_taker as W
from tests.test_l5_btc5m_open_candidate import armed, clean  # noqa: F401

RF = MH.FB_REFRESH_AFTER_CANCEL_ENV
UP, DOWN = "UP", "DOWN"
#: the live integrated recovery switches of 23:30Z
LIVE = {OC.WAIT: "30", OC.MOVE: "ON", OC.FAST: "ON"}
ON = dict(LIVE, **{RF: "ON"})
FILL_T = 5.0


@pytest.fixture(autouse=True)
def _rf_clean(monkeypatch):
    monkeypatch.delenv(RF, raising=False)


def rows(after_cancel):
    """opening at 0.35/0.42 (-> UP 0.33 / DOWN 0.56); the recovery step's
    book 0.23/0.24 (DOWN ask 0.77); `after_cancel` = (bid, ask) once the
    cancel has taken its venue time."""
    out = [(0.0, "0.3500", "0.4200"), (34.0, "0.2300", "0.2400")]
    if after_cancel is not None:
        out.append((35.5, after_cancel[0], after_cancel[1]))
    return out


def run(tmp_path, mp, env, after_cancel=("0.1900", "0.2000"),
        cancel_s=1.4, fill_on_cancel=False, refresh=None):
    with mp.context() as m:
        real = P.IncidentSim.__init__

        def init(self, *a, **k):
            real(self, *a, **k)
            v, rc = self.venue, self.venue.cancel
            sim = self

            def cancel(oid, market_slug=None):
                it = v.by_oid[oid]
                if it["side"] == DOWN and it.get("post_only") is True:
                    if fill_on_cancel:
                        v.fill_on_cancel.add(oid)
                    out = rc(oid, market_slug)
                    #: the venue's cancel time (23:30Z: ~1.4 s)
                    sim.clock.t += cancel_s
                    return out
                return rc(oid, market_slug)
            v.cancel = cancel
        m.setattr(P.IncidentSim, "__init__", init)
        if refresh is not None:
            m.setattr(RUN.Session, "_fb_refresh_book", refresh)
        return OC.sim_run(tmp_path, m, rows(after_cancel), env, exact=True,
                          fill_at=(FILL_T, UP))


def fbs(sim):
    return [(s["t_in_window_s"], s["maker_hybrid"]["fallback"])
            for s in sim.steps()
            if ((s.get("maker_hybrid") or {}).get("fallback") or {}).get(
                "outcome") not in (None, "NO_OPENING", "FLAT")]


def crossing(sim):
    return [f for _t, f in fbs(sim) if "light_cancel" in f][0]


def no_taker_rows(sim):
    assert all(r_.get("reason") != X.TAKER_OPEN_COMPLETE_REASON
               for r_ in sim.ex.orders().values())


def no_resv_leak(tmp_path, mp, sim):
    """What stays reserved is exactly what the switch-off run (same
    one-sided UP inventory, its taker spent and cancelled) leaves: the
    held position, nothing for a refused leg."""
    got = X.RESV.aggregate()["usd"]
    assert D(str(sim.inv[DOWN]["qty"])) == 0
    run(tmp_path, mp, LIVE)
    assert got == X.RESV.aggregate()["usd"]


def test_opening_is_the_live_one(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, LIVE)
    assert sim.ev[0][2:5] == [UP, "0.33", "0.50"]
    assert sim.ev[1][2:5] == [DOWN, "0.56", "0.50"]
    assert sim.filled and sim.filled[0][1:] == (UP, "0.33")


def test_i_switch_off_reproduces_the_stale_price(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, LIVE)
    (tk,) = W.takers(sim)
    f = crossing(sim)
    assert tk["side"] == DOWN
    #: priced from the step-start book: touch 0.77
    assert D(f["plan"]["ask"]) == D("0.77")
    assert D(str(tk["price"])) < D("0.81")
    assert "refresh" not in f
    #: rests unfilled against the 0.81 offer: one-sided, attempt spent
    assert f["outcome"] == "NONE"
    assert D(str(sim.inv[DOWN]["qty"])) == 0
    assert D(str(sim.inv[UP]["qty"])) == D("0.5")


def test_ii_refreshed_081_is_refused_no_submission(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, ON)
    assert W.takers(sim) == []
    f = crossing(sim)
    r = f["refresh"]
    assert r["book"]["bid"] == "0.1900" and r["book"]["ask"] == "0.2000"
    assert r["elapsed_in_step_s"] >= 1.4
    #: recomputed on the fresh book: 0.81 with the actual UP cost 0.33 and
    #: the fee breaks the $0.08 allowance
    assert D(r["plan"]["ask"]) == D("0.81")
    assert r["plan"]["max_open_loss_usd"] == "0.08"
    assert D(r["plan"]["projected_loss_usd"]) > D("0.08")
    assert f["outcome"] == "REFRESH_REFUSED:%s" % r["plan"]["why"]
    no_taker_rows(sim)
    no_resv_leak(tmp_path, monkeypatch, sim)


def test_ii_b_refreshed_price_above_the_cap_price(tmp_path, monkeypatch):
    #: DOWN ask 0.84 > cap price floor(1.15 - 0.33) = 0.82
    sim = run(tmp_path, monkeypatch, ON, after_cancel=("0.1500", "0.1600"))
    assert W.takers(sim) == []
    f = crossing(sim)
    assert f["outcome"] == "REFRESH_REFUSED:LIGHT_ABOVE_CAP"
    assert f["refresh"]["plan"]["cap_px"] == "0.82"
    no_taker_rows(sim)
    no_resv_leak(tmp_path, monkeypatch, sim)


def test_iii_one_tick_move_submits_at_the_refreshed_touch(tmp_path,
                                                         monkeypatch):
    sim = run(tmp_path, monkeypatch, ON, after_cancel=("0.2200", "0.2300"))
    (tk,) = W.takers(sim)
    f = crossing(sim)
    assert D(f["refresh"]["plan"]["ask"]) == D("0.78")
    assert D(str(tk["price"])) >= D("0.78")
    assert f["refresh"]["age_at_send_s"] <= X.TAKER_BOOK_MAX_AGE_S
    assert f["outcome"] == "FILLED"
    assert D(str(sim.inv[DOWN]["qty"])) == D(str(sim.inv[UP]["qty"])) \
        == D("0.5")
    assert f["plan"]["pair_cap"] == "1.15"
    assert f["plan"]["max_open_loss_usd"] == "0.08"


def test_iv_fill_on_the_cancelled_leg_removes_the_recovery(tmp_path,
                                                          monkeypatch):
    sim = run(tmp_path, monkeypatch, ON, fill_on_cancel=True)
    assert W.takers(sim) == []
    assert D(str(sim.inv[DOWN]["qty"])) == D(str(sim.inv[UP]["qty"])) \
        == D("0.5")


def test_v_stale_refreshed_book_is_not_sent(tmp_path, monkeypatch):
    def stale(self):
        return {"bid": D("0.22"), "ask": D("0.23"), "age_s": 3.5,
                "bid_shares": D("100"), "ask_shares": D("100")}
    sim = run(tmp_path, monkeypatch, ON, after_cancel=("0.2200", "0.2300"),
              refresh=stale)
    assert W.takers(sim) == []
    assert crossing(sim)["outcome"] == "REFRESH_REFUSED:BOOK_STALE"


@pytest.mark.parametrize("bad,why", [
    ({"bid": None, "ask": None, "age_s": None}, "BOOK_STALE"),
    ({"bid": D("0.22"), "ask": D("0.23"), "age_s": 0.1,
      "bid_shares": None, "ask_shares": None}, "BOOK_UNREADABLE")])
def test_v_unreadable_refreshed_book_is_not_sent(tmp_path, monkeypatch,
                                                 bad, why):
    sim = run(tmp_path, monkeypatch, ON, after_cancel=("0.2200", "0.2300"),
              refresh=lambda self: dict(bad))
    assert W.takers(sim) == []
    assert crossing(sim)["outcome"] == "REFRESH_REFUSED:%s" % why


def test_v_failed_read_is_not_sent(tmp_path, monkeypatch):
    def boom(self):
        raise TimeoutError("read")
    sim = run(tmp_path, monkeypatch, ON, after_cancel=("0.2200", "0.2300"),
              refresh=boom)
    assert W.takers(sim) == []
    assert crossing(sim)["outcome"] == \
        "REFRESH_REFUSED:BOOK_READ_FAILED:TimeoutError"


def test_vi_deadline_passed_during_the_cancel(tmp_path, monkeypatch):
    base = run(tmp_path, monkeypatch, ON, after_cancel=("0.2200", "0.2300"))
    f0 = crossing(base)
    dl = D(f0["deadline_s"])
    t_step = D(str([t for t, f in fbs(base) if f is f0][0]))
    #: an (extreme) cancel that outlasts the recovery's deadline
    sim = run(tmp_path, monkeypatch, ON, after_cancel=("0.2200", "0.2300"),
              cancel_s=float(dl - t_step) + 1)
    assert W.takers(sim) == []
    f = crossing(sim)
    assert f["outcome"] == "REFRESH_REFUSED:PAST_DEADLINE"
    assert D(f["refresh"]["t_now"]) > dl


def test_vii_switch_off_or_misspelt_is_byte_identical(tmp_path,
                                                      monkeypatch):
    base = run(tmp_path, monkeypatch, LIVE)
    for v in ("on", "YES", " ON"):
        sim = run(tmp_path, monkeypatch, dict(LIVE, **{RF: v}))
        assert sim.ev == base.ev
        assert all("refresh" not in f for _t, f in fbs(sim))


@pytest.mark.parametrize("name", sorted(OC.GOLD))
def test_vii_unset_is_the_recorded_golden(tmp_path, monkeypatch, name):
    sim = P.run(tmp_path, monkeypatch, name)
    assert sim.ev == OC.GOLD[name]


def test_switch_spelling():
    assert not MH.fb_refresh_after_cancel_on({})
    for v in ("on", "On", "YES", "1", " ON", "ON "):
        assert not MH.fb_refresh_after_cancel_on({RF: v})
    assert MH.fb_refresh_after_cancel_on({RF: "ON"})
