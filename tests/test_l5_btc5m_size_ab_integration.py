"""SIZE A/B end to end: the production runner + controller + executor + Win-Win PAIR mode against the
simulated venue of tests/test_l5_btc5m_winwin_live_fix2.py, armed from a package generated WITH the S1
document field. S1 windows open 1.0 per side under the S1 limits with the probe ok and the accumulation arm
ON; S0 windows send exactly what the flag-off build sends. Offline; mechanism only, not venue evidence."""
from __future__ import annotations

import datetime as dt
import functools
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_runner as RUN
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_winwin_twosided as TS

T0 = F.T0


@pytest.fixture(autouse=True)
def _reset():
    WW.set_size_arm(None)
    yield
    WW.set_size_arm(None)


def _sim(tmp_path, mp, path, *, size_on, arm_t0=None, settle_px="1"):
    if size_on:
        mp.setattr(F.PKG, "build", functools.partial(F.PKG.build.__wrapped__
                                                       if hasattr(F.PKG.build, "__wrapped__")
                                                       else F.PKG.build, window_loss_usd_s1="0.80"))
    mp.setenv("L5_BTC5M_C6_INTEGRATED", "ON")          # the winwin_dyn engine, two-sided PAIR open
    from src import l5_btc5m_execution as X
    from src import l5_btc5m_controller as C
    #: the behaviour-probe preconditions as the live lane runs them (STRADDLE mode, book-relative,
    #: requote, leg age); placement is still owned by the Win-Win set step
    PROD = {X.ENTRY_MODE_ENV: C.STRADDLE, X.STRADDLE_BOOK_RELATIVE_ENV: "YES",
            X.STRADDLE_REQUOTE_TICKS_ENV: "2", X.STRADDLE_LEG_MAX_AGE_S_ENV: "240"}
    sim = F.Sim(tmp_path, mp, path, settle_px=settle_px, extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": TS.TWO, "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20", **PROD})
    #: the behaviour probe and the accumulation arm wired exactly as main() wires them
    from src import l5_behaviour_probe as PROBE
    sim.ex._ev_waiver_fn = PROBE.evaluate
    sim.ex._accum_arm_fn = PROBE.accumulation_arm
    if size_on:
        mp.setenv("L5_BTC5M_AB_T0", arm_t0.isoformat())
        WW.set_size_arm(RUN.size_arm_for_market(F.M0))
    return sim


def _opening(sim):
    sent = F.ww_orders(sim)
    return [(s["side"], D(str(s["qty"]))) for s in sent[:2]]


def _strip(sent):
    return [{k: v for k, v in s.items() if k not in ("client_order_id",)} for s in sent]


def test_s1_window_opens_one_contract_per_side_with_probe_and_accumulation_on(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, F.oscillating, size_on=True, arm_t0=T0 - dt.timedelta(seconds=300))
    assert (WW.SIZE_STATE["arm"], WW.SIZE_STATE["open_qty"]) == ("S1", D("1.0"))
    rep = sim.session.run()
    steps = sim.steps()
    assert sorted(_opening(sim)) == [("DOWN", D("1.0")), ("UP", D("1.0"))]
    probe = [s.get("behaviour_probe") for s in steps if s.get("behaviour_probe")]
    assert probe and all(p["ok"] is True for p in probe)
    arms = [s.get("accumulation_arm") for s in steps if s.get("accumulation_arm")]
    assert arms and all(a["arm"] == "ACCUMULATION" and a["on"] is True for a in arms)
    inv = sim.ex.inventory(F.M0)
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    cu, cd = D(str(inv["UP"]["cost"])), D(str(inv["DOWN"]["cost"]))
    assert cu <= D("1.20") and cd <= D("1.20") and cu + cd <= D("2.00")
    assert cu + cd - min(up, dn) <= D("0.80")
    assert rep.get("size_arm") == "S1" and rep.get("open_qty") == "1.0"
    assert rep["intended_open_qty"] == "1.0"
    assert sorted((l_["side"], D(l_["submitted_qty"])) for l_ in rep["open_legs"]) == [
        ("DOWN", D("1")), ("UP", D("1"))]
    assert all(l_["filled_qty"] is not None for l_ in rep["open_legs"])
    st0 = [s for s in steps if s.get("size_open")][0]
    assert st0["size_arm"] == "S1" and st0["size_open"]["intended_open_qty"] == "1.0"


def test_s1_one_way_loss_is_bounded_by_the_s1_window_loss(tmp_path, monkeypatch):
    sim = _sim(tmp_path, monkeypatch, F.one_way, size_on=True, arm_t0=T0 - dt.timedelta(seconds=300),
               settle_px="0")
    rep = sim.session.run()
    inv = sim.ex.inventory(F.M0)
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    cu, cd = D(str(inv["UP"]["cost"])), D(str(inv["DOWN"]["cost"]))
    assert cu + cd - min(up, dn) <= D("0.80")
    assert D(str(rep["settlement"]["settlement_pnl"])) >= D("-0.80")
    assert cu <= D("1.20") and cd <= D("1.20")


@pytest.mark.parametrize("path", [F.oscillating, F.one_way])
def test_s0_window_sends_exactly_what_flag_off_sends(tmp_path, monkeypatch, path):
    with monkeypatch.context() as mp:
        off = _sim(tmp_path / "off", mp, path, size_on=False)
        off.session.run()
        a = _strip(off.venue.sent)
    WW.set_size_arm(None)
    with monkeypatch.context() as mp:
        s0 = _sim(tmp_path / "s0", mp, path, size_on=True, arm_t0=T0)
        assert WW.SIZE_STATE["arm"] == "S0"
        s0.session.run()
        b = _strip(s0.venue.sent)
    assert a == b and len(a) > 0


# ------------------------------------------- campaign room across windows (real ledger, real executor caps)
def _prior(k):
    return F.PKG.slug(T0 - dt.timedelta(seconds=300 * k))


def _seed(sim, *, settled_pnl):
    """Three earlier windows on the executor's DURABLE ledger: M-3 settled (S1/S0 result `settled_pnl`),
    M-2 and M-1 S1 windows still unsettled, each holding ONE filled 1.0-contract leg (worst cases 0.80 and
    0.70: the S1 window-loss bound). pending_worst_case_usd / settled_history read these rows as written."""
    L = sim.ex._ledger
    t = (T0 - dt.timedelta(seconds=600)).isoformat()
    rows = [(_prior(3), "UP", "0.45"), (_prior(3), "DOWN", "0.50"),
            (_prior(2), "UP", "0.80"), (_prior(1), "DOWN", "0.70")]
    for i, (m, side, px) in enumerate(rows):
        L["orders"]["seed-%d" % i] = {
            "client_order_id": "seed-%d" % i, "market": m, "side": side, "price": px, "qty": "1",
            "venue_order_id": "vs-%d" % i, "state": "FILLED", "filled_qty": "1", "filled_cost": px,
            "created_at": t, "reason": WW.REASON, "slot": 0, "klass": "OPEN", "claim_sid": None,
            "strategy": "WINWIN", "post_only": True, "mode": "MAKER"}
        inv = L["inventory"].setdefault(m, {})
        inv[side] = {"qty": "1", "cost": px}
    L["settled"][_prior(3)] = {"settled_at": (T0 - dt.timedelta(seconds=300)).isoformat(),
                                "settlement_pnl": settled_pnl, "market": _prior(3)}
    sim.ex._save()
    #: the venue's position rows for the two unsettled windows agree with the ledger (verified, not assumed)
    _orig = sim.venue.positions
    extra = [{"marketSlug": _prior(2), "qtyBoughtDecimal": "1", "qtySoldDecimal": "0"},
             {"marketSlug": _prior(1), "qtyBoughtDecimal": "0", "qtySoldDecimal": "1"}]
    sim.venue.positions = lambda *a, **k: list(_orig(*a, **k) or ()) + extra


def _committed(sim):
    inv = sim.ex.inventory(F.M0)
    filled = sum(D(str(inv[s]["cost"])) for s in ("UP", "DOWN"))
    rest = sum((D(str(r["qty"])) - D(str(r.get("filled_qty") or "0"))) * D(str(r["price"]))
               for r in sim.ex._ledger["orders"].values()
               if r.get("market") == F.M0 and r.get("state") in ("NEW", "LIVE", "PARTIAL", "UNCERTAIN"))
    return filled + rest


@pytest.mark.parametrize("settled_pnl", ["0.05", "-0.30"])
def test_two_unsettled_one_legged_s1_windows_then_an_s1_window(tmp_path, monkeypatch, settled_pnl):
    monkeypatch.setenv(RUN.CAMPAIGN_OVERLAP_ENV, RUN.CAMPAIGN_OVERLAP_TOKEN)
    monkeypatch.setenv(RUN.MAX_UNSETTLED_ENV, "2")
    sim = _sim(tmp_path, monkeypatch, F.one_way, size_on=True, arm_t0=T0 - dt.timedelta(seconds=300),
               settle_px="0")
    _seed(sim, settled_pnl=settled_pnl)
    pend = sim.ex.pending_worst_case_usd(exclude=F.M0)
    assert pend == D("1.50") and sorted(sim.ex.pending_settlement()) == sorted([_prior(1), _prior(2)])
    lost = max(D("0"), -D(settled_pnl))
    peak = D("0")
    orig = sim.ex.step

    def step(**kw):
        nonlocal peak
        rep = orig(**kw)
        peak = max(peak, _committed(sim))
        # THE INVARIANT on every step: settled loss + unsettled worst cases + this window's commitment
        assert lost + pend + _committed(sim) <= D("2.00")
        assert _committed(sim) <= D("2.00")
        return rep
    sim.ex.step = step
    rep = sim.session.run()
    sent = F.ww_orders(sim)
    if lost == 0:
        # the 1.0 opening did not fit the 0.50 room left by the two unsettled windows: it was clipped
        # (ladder / reservation), and the clip is on the record
        assert sent and sum(D(str(s["qty"])) * D(str(s["price"])) for s in sent) <= D("0.50")
        assert rep["open_clips"] or rep["open_refusals"]
    else:
        reasons = [e.get("reason") for e in sim.session.events if e["kind"] != "L5_BTC5M_STEP"]
        assert "CAMPAIGN_PENDING_COULD_COMPLETE_LOSS_STOP" in reasons
    if lost > 0:
        # settled run 1 + two unsettled windows that can each lose >= 0.15 = K: nothing may be sent
        assert sent == []
    assert peak <= D("2.00") - lost - pend
    assert all(D(str(s["qty"])) * D(str(s["price"])) <= D("0.50") + D("0.0001") for s in sent)
