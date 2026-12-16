"""SEED-CONTROLLER OPENING TAKER RECOVERY (L5_BTC5M_WW_OPEN_TAKER_RECOVERY,
default OFF): M's existing capped taker fallback (`_mh_fallback_step`) run
for a one-legged Win-Win SEED opening. The production runner + executor on
the simulated venue over the recorded 01:15Z / 01:40Z / 00:50Z books.
Offline, SIMULATED: a marketable limit is filled only when the recorded
offer of that step is at or under its limit, and then AT ITS LIMIT. The
behaviour-probe gate is stubbed ok where stated (the fixture carries no
campaign document); nothing here is evidence about the venue.
"""
from __future__ import annotations

import functools
from decimal import Decimal as D, ROUND_CEILING

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_winwin_live_fix2 as F

_BUILD = F.PKG.build
ON, CAP, LOSS = X.WW_OPEN_TAKER_ENV, X.WW_OPEN_TAKER_CAP_ENV, X.WW_OPEN_TAKER_LOSS_ENV
UP, DOWN = "UP", "DOWN"


def terms(cap, loss="0.10", **kw):
    return dict({ON: "ON", CAP: cap, LOSS: loss}, **kw)


_N = [0]


def run(tmp_path, mp, name, env=None, grant=True, probe=True):
    _N[0] += 1
    with mp.context() as m:
        if grant:
            #: an arming package whose envelope grants taker_allowed (built
            #: as the M fallback package is); M itself stays OFF
            m.setattr(F.PKG, "build", functools.partial(
                _BUILD, maker_hybrid=True, mh_fallback=True))
        e = {MH.ENV: "", MH.FALLBACK_ENV: ""}
        e.update(env or {})
        sim = P.IncidentSim(tmp_path / ("%s_%d" % (name, _N[0])), m, name, e)
        if probe:
            sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
        sim.limits = dict(sim.ex._winwin_limits())
        sim.session.run()
        sim.inv = sim.ex.inventory(F.M0)
        return sim


def takers(sim):
    return [s for s in sim.venue.sent if s.get("post_only") is not True]


def fb(sim):
    return [(s.get("maker_hybrid") or {}).get("fallback") for s in sim.steps()
            if (s.get("maker_hybrid") or {}).get("fallback")]


def crossed(sim):
    return [f for f in fb(sim) if f.get("attempt")]


# ------------------------------------------------------------------ params
def test_switch_and_terms_parse_fail_closed():
    assert X.ww_open_taker_cfg({}) is None
    for v in ("on", "YES", "1", " ON"):
        assert X.ww_open_taker_cfg(terms("1.10", **{ON: v})) is None
    #: the two terms have no default: missing or out of range = INVALID
    assert X.ww_open_taker_cfg({ON: "ON"}) == MH.INVALID
    assert X.ww_open_taker_cfg({ON: "ON", CAP: "1.10"}) == MH.INVALID
    assert X.ww_open_taker_cfg({ON: "ON", LOSS: "0.05"}) == MH.INVALID
    for cap, loss in (("1.21", "0.05"), ("0.79", "0.05"), ("1.105", "0.05"),
                      ("1.10", "0.11"), ("1.10", "0"), ("x", "0.05")):
        assert X.ww_open_taker_cfg(terms(cap, loss)) == MH.INVALID
    assert X.ww_open_taker_cfg(terms(
        "1.10", **{X.WW_OPEN_TAKER_ORDERS_ENV: "3"})) == MH.INVALID
    c = X.ww_open_taker_cfg(terms("1.10", "0.05"))
    assert c["open_recovery_pair_cap"] == D("1.10")
    assert c["open_recovery_max_loss_usd"] == D("0.05")
    assert (c["fb_wait_s"], c["fb_move_ticks"], c["fallback_deadline_s"],
            c["fallback_retries"]) == (20, 3, 120, 0)
    assert MH.fallback_cfg_for(c) == {
        "pair_cap": D("1.10"), "max_open_loss_usd": D("0.05"),
        "pair_ceiling_all_in": D("1.10")}
    #: M has its own fallback switch: this one is inert while M is on
    assert X.ww_open_taker_cfg(terms("1.10", **{MH.ENV: "YES"})) is None


# -------------------------------------------------------- switch unset / off
def test_switch_unset_never_sends_a_taker_and_decisions_are_unchanged(
        tmp_path, monkeypatch):
    for name in ("0115z", "0140z", "0050z"):
        #: even with the envelope grant and the probe ok
        sim = run(tmp_path, monkeypatch, name)
        assert takers(sim) == [] and fb(sim) == []
        if name in P.FX["golden_switch_unset_a6ab5825"]:
            assert sim.ev == P.FX["golden_switch_unset_a6ab5825"][name]
    for bad in ("on", "YES", "1"):
        sim = run(tmp_path, monkeypatch, "0115z", terms("1.20", **{ON: bad}))
        assert takers(sim) == [] and fb(sim) == []
        assert sim.ev == P.FX["golden_switch_unset_a6ab5825"]["0115z"]


def test_invalid_terms_send_no_taker_and_leave_the_maker_path_alone(
        tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, "0115z", {ON: "ON", CAP: "1.20"})
    assert takers(sim) == []
    assert {f["outcome"] for f in fb(sim)} == {"REFUSED:PARAMS_INVALID"}
    assert sim.ev == P.FX["golden_switch_unset_a6ab5825"]["0115z"]


# ------------------------------------------------------------------ gates
def test_envelope_without_taker_grant_refuses(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, "0115z", terms("1.20"), grant=False)
    assert takers(sim) == []
    assert {f["outcome"] for f in fb(sim)} == {"REFUSED:ENVELOPE_NO_TAKER_GRANT"}
    assert sim.ev == P.FX["golden_switch_unset_a6ab5825"]["0115z"]
    #: and the place gate itself refuses the crossing order
    order = {"op": "PLACE", "side": UP, "price": D("0.58"), "qty": D("0.5"),
             "post_only": False, "intent": "BUY",
             "reason": X.TAKER_OPEN_COMPLETE_REASON}
    monkeypatch.setenv(ON, "ON")
    monkeypatch.setenv(CAP, "1.20")
    monkeypatch.setenv(LOSS, "0.10")
    monkeypatch.setenv(MH.ENV, "")
    assert sim.ex._mh_fallback_place_fault(F.M0, order, None) == \
        "MH_FALLBACK_NO_ENVELOPE_GRANT"
    monkeypatch.delenv(ON)
    assert sim.ex._mh_fallback_place_fault(F.M0, order, None) == \
        "MH_FALLBACK_DISABLED"


def test_probe_not_ok_refuses(tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, "0115z", terms("1.20"), probe=False)
    assert takers(sim) == []
    assert {f["outcome"] for f in fb(sim)} == {"REFUSED:PROBE_NOT_OK"}


# ----------------------------------------------------------------- replays
#: (incident, cap, wait_s) -> None (no cross) or (sim t, side, limit, loss
#: incl. fee). Default trigger: 20 s after the heavy fill is first seen, or
#: the light bid 3 ticks above where it stood when the opening was placed.
W0 = X.WW_OPEN_TAKER_WAIT_ENV
WANT = {
    ("0115z", "1.05", "20"): None, ("0115z", "1.10", "20"): None,
    ("0115z", "1.15", "20"): (10.0, UP, "0.58", "0.06"),
    ("0115z", "1.20", "20"): (10.0, UP, "0.58", "0.06"),
    #: 01:40Z: the light bid ran away in the step after the opening was
    #: placed; the move is measured from the PLACEMENT book, so it crosses
    #: on first sight instead of 20 s later at 0.82
    ("0140z", "1.05", "20"): (10.0, DOWN, "0.72", "0.02"),
    ("0140z", "1.10", "20"): (5.0, DOWN, "0.74", "0.03"),
    ("0140z", "1.15", "20"): (5.0, DOWN, "0.74", "0.03"),
    ("0140z", "1.20", "20"): (5.0, DOWN, "0.74", "0.03"),
    #: wait 0 = cross as soon as the opening is seen one-legged
    ("0115z", "1.10", "0"): None,
    ("0115z", "1.15", "0"): (10.0, UP, "0.58", "0.06"),
    ("0140z", "1.05", "0"): (10.0, DOWN, "0.72", "0.02"),
    ("0140z", "1.10", "0"): (5.0, DOWN, "0.74", "0.03"),
    ("0140z", "1.20", "0"): (5.0, DOWN, "0.74", "0.03"),
    #: 00:50Z: the second maker leg fills 10 s later at +0.05; wait 0 pays
    #: for not waiting (a -0.01 pair), the default wait leaves it alone
    ("0050z", "1.10", "0"): (5.0, UP, "0.49", "0.01"),
}


@pytest.mark.parametrize("name,cap,wait", sorted(WANT))
def test_replay_one_legged_openings_SIMULATED(tmp_path, monkeypatch, name, cap,
                                              wait):
    sim = run(tmp_path, monkeypatch, name, terms(cap, **{W0: wait}))
    tk, want = takers(sim), WANT[(name, cap, wait)]
    heavy = UP if name == "0140z" else DOWN
    if want is None:
        assert tk == [] and crossed(sim) == []
        #: the opening stays one-legged, exactly as live
        assert sim.inv[UP if heavy == DOWN else DOWN]["qty"] == 0
        assert {f["outcome"].split(":")[0] for f in fb(sim)} <= {
            "NO_OPENING", "FLAT", "NO_CROSS", "HANDED_OVER", "WAITING_MAKER"}
        return
    t, side, lim, loss = want
    assert len(tk) == 1                               # one taker order, ever
    o = tk[0]
    assert (o["side"], D(str(o["price"])), D(str(o["qty"]))) == (
        side, D(lim), D("0.5"))
    assert o["reason"] == X.TAKER_OPEN_COMPLETE_REASON and o["action"] == "BUY"
    assert ["SEND", t, side, str(D(lim).normalize()), "0.50", False] in sim.ev
    f, = crossed(sim)
    plan = f["plan"]
    #: FEE ONCE, at 0.11 p(1-p) per share, rounded UP per order
    fee = D(plan["fee"])
    px = D(lim)
    assert fee >= (D("0.11") * D("0.5") * px * (1 - px)).quantize(
        D("0.01"), rounding=ROUND_CEILING)
    held = sim.inv[heavy]["cost"]
    assert D(plan["all_in_usd"]) == held + D("0.5") * px + fee
    assert D(plan["projected_loss_usd"]) == D(plan["all_in_usd"]) - D("0.5") \
        == D(loss)
    #: NEVER BEYOND THE CAP (all-in incl. fee) nor the loss allowance
    assert held / D("0.5") + px + fee / D("0.5") <= D(cap)
    assert D(plan["projected_loss_usd"]) <= D("0.10")
    #: the resting light leg was withdrawn before the cross, same step
    i = sim.ev.index(["SEND", t, side, str(D(lim).normalize()), "0.50", False])
    assert sim.ev[i - 1][0] == "CANCEL" and sim.ev[i - 1][2] == side
    #: core balanced -> handed over for good; everything after is maker
    assert sim.inv[UP]["qty"] >= D("0.5") and sim.inv[DOWN]["qty"] >= D("0.5")
    after = fb(sim)[fb(sim).index(f) + 1:]
    assert after and {x["outcome"] for x in after} == {
        "HANDED_OVER:OPENING_COMPLETE"}
    assert all(e[5] is True for e in sim.ev[i + 1:] if e[0] == "SEND")


def test_loss_allowance_binds_before_the_pair_cap(tmp_path, monkeypatch):
    #: 01:15Z at cap 1.20 would lose 0.06; an allowance of 0.05 refuses it
    sim = run(tmp_path, monkeypatch, "0115z", terms("1.20", "0.05"))
    assert takers(sim) == []
    assert "NO_CROSS:LOSS_ABOVE_MAX" in {f["outcome"] for f in fb(sim)}


def test_never_a_taker_once_the_core_is_balanced(tmp_path, monkeypatch):
    #: 00:50Z: both opening legs fill, later adds leave the inventory
    #: unbalanced -- accumulation and complements stay maker-only
    sim = run(tmp_path, monkeypatch, "0050z", terms("1.20"))
    assert takers(sim) == []
    assert sim.inv[UP]["qty"] > sim.inv[DOWN]["qty"] > 0
    oc = [f["outcome"] for f in fb(sim)]
    #: one-legged for one step (waiting on the maker leg), then balanced:
    #: latched, and never re-opened by the later 0.12 imbalance
    assert "WAITING_MAKER" in oc
    k = oc.index("HANDED_OVER:OPENING_COMPLETE")
    assert set(oc[k:]) == {"HANDED_OVER:OPENING_COMPLETE"}
    assert not any(f.get("attempt") for f in fb(sim))
    assert sim.ev == P.FX["golden_switch_unset_a6ab5825"]["0050z"]


def test_limits_are_unchanged_by_the_switch(tmp_path, monkeypatch):
    a = run(tmp_path, monkeypatch, "0140z")
    b = run(tmp_path, monkeypatch, "0140z", terms("1.20"))
    assert a.limits == b.limits and a.ex.max_live_orders == b.ex.max_live_orders
    assert X.WW_OPEN_TAKER_CAP_MAX == D("1.20")
    assert X.WW_OPEN_TAKER_LOSS_MAX == MH._DECS["fallback_max_loss_usd"][1]


def test_with_the_maker_payoff_completion_also_on(tmp_path, monkeypatch):
    #: both corrections together: the taker recovery still completes the
    #: 01:15Z opening once, inside its cap; with a cap that refuses it the
    #: maker payoff recovery (budget 0.05, never above 0.60) is what rests
    sim = run(tmp_path, monkeypatch, "0115z", terms("1.15", **{P.KEY: "ON"}))
    tk = takers(sim)
    assert len(tk) == 1 and D(str(tk[0]["price"])) == D("0.58")
    assert all(e[5] is True for e in sim.ev[sim.ev.index(
        ["SEND", 10.0, UP, "0.58", "0.50", False]) + 1:] if e[0] == "SEND")
    sim = run(tmp_path, monkeypatch, "0115z", terms("1.10", **{P.KEY: "ON"}))
    assert takers(sim) == []
    ups = [D(e[3]) for e in sim.ev if e[0] == "SEND" and e[2] == UP]
    assert max(ups) == D("0.6")
