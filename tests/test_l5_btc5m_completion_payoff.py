"""COMPLETION PAYOFF (L5_BTC5M_WW_COMPLETION_PAYOFF, default OFF).

The production runner + executor + Win-Win engine driven END TO END (the
fix2 simulated-venue rig) over the two reference-campaign incidents of
2026-12-16 (00:50Z and 01:15Z), with the reference lane's strategy
configuration. Offline, deterministic, SIMULATED: decisions only. Nothing
here is evidence about fills, the venue or economics. The fixture holds
market data and decision times only (no order ids, no account data).
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests.btc5m_opening_trace import opening_trace

FX = json.load(open(os.path.join(
    os.path.dirname(__file__), "..", "analysis", "l5", "btc5m",
    "completion_payoff", "incident_fixtures.json")))
ENV = FX["reference_strategy_env"]
KEY = WW.COMPLETION_PAYOFF_ENV
UP, DOWN = "UP", "DOWN"


def _q(mid):
    mid = min(D("0.97"), max(D("0.03"), D(str(round(mid, 2)))))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


#: the nine synthetic parity paths of the reference parity driver
PATHS = {
    "oscillating": F.oscillating, "one_way": F.one_way,
    "flat50": lambda t: _q(0.50 + 0.03 * math.sin(t / 9.0)),
    "low_osc": lambda t: _q(0.27 + 0.08 * math.sin(t / 20.0)),
    "high_osc": lambda t: _q(0.78 + 0.07 * math.sin(t / 17.0)),
    "up_trend": lambda t: _q(0.45 + 0.0015 * t + 0.04 * math.sin(t / 11.0)),
    "reversal": lambda t: _q(0.60 - 0.20 * math.sin(t / 60.0)
                             * (1 if t < 190 else -1)),
    "fast_osc": lambda t: _q(0.52 + 0.12 * math.sin(t / 6.0)),
    "drop_recover": lambda t: _q(0.55 - (0.25 if 40 < t < 120 else 0.0)
                                 + 0.03 * math.sin(t / 7.0)),
}


class IncidentSim(F.Sim):
    """fix2 Sim whose book / p_up follow the recorded steps and whose fills
    are ONLY the recorded live fills (side, price, time). With
    `through=True` a resting bid also fills when the recorded ask reaches
    it (a SIMULATED what-if, never a claim)."""

    def __init__(self, tmp_path, mp, name, extra, through=False):
        self.fx, self.done, self.through = FX["incidents"][name], set(), through
        self.ts = [s[0] for s in self.fx["steps"]]
        env = dict(ENV)
        env.update(extra)
        super().__init__(tmp_path, mp, self._path, extra_env=env)
        self.session.p_fn = lambda m, ws, now: {
            "ok": True, "p_up": str(self._row(self._t())[3])}
        self.ev = []
        v = self.venue
        rs, rc = v.submit, v.cancel

        def submit(intent):
            q = self._path(self._t())
            self.ev.append(["SEND", round(self._t(), 1), intent.get("side"),
                            str(D(str(intent.get("price"))).normalize()),
                            str(intent.get("qty")),
                            bool(intent.get("post_only"))])
            self.books.append((intent.get("side"), D(str(intent["price"])), q))
            ack = rs(intent)
            if intent.get("post_only") is False and q["bid"] is not None:
                #: a marketable limit fills (SIMULATED) only when the
                #: recorded offer of that step is at or under its limit
                ask = q["ask"] if intent["side"] == UP else 1 - q["bid"]
                if ask <= D(str(intent["price"])):
                    v.fill(ack["order_id"])
            return ack

        def cancel(oid, market_slug=None):
            it = v.by_oid.get(oid, {})
            self.ev.append(["CANCEL", round(self._t(), 1), it.get("side"),
                            str(D(str(it.get("price"))).normalize()),
                            str(it.get("qty"))])
            return rc(oid, market_slug)
        self.books = []
        v.submit, v.cancel = submit, cancel

    def _t(self):
        return self.clock() - F.T0.timestamp()

    def _row(self, t):
        return self.fx["steps"][max(0, bisect.bisect_right(self.ts, t) - 1)]

    def _path(self, t):
        r = self._row(t)
        if r[1] is None:
            return {"bid": None, "ask": None, "age_s": 0.1}
        return {"bid": D(r[1]), "ask": D(r[2]), "age_s": 0.1}

    def _book(self, market):
        t, v = self._t(), self.venue
        q = self._path(t)
        for oid, it in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired:
                continue
            px = D(str(it["price"]))
            for fl in self.fx["fills"]:
                if t >= fl[0] - 0.01 and it["side"] == fl[1] \
                        and px == D(fl[2]) and tuple(fl) not in self.done:
                    self.done.add(tuple(fl))
                    v.fill(oid)
                    break
            else:
                if self.through and q["bid"] is not None:
                    ask = q["ask"] if it["side"] == UP else 1 - q["bid"]
                    if ask <= px:
                        v.fill(oid)
        return q

    def cp(self):
        """[(sim t, completion_payoff trace)] of the steps where the rule priced"""
        out = []
        for s in self.steps():
            c = (s.get("winwin_dyn") or {}).get("completion_payoff")
            if isinstance(c, dict) and c.get("price") is not None:
                out.append((s.get("t_in_window_s"), c))
        return out


def run(tmp_path, mp, name, value=None, through=False, extra=None):
    with mp.context() as m:
        e = dict(extra or {})
        if value is not None:
            e[KEY] = value
        sim = IncidentSim(tmp_path / ("%s_%s_%s" % (name, value, through)),
                          m, name, e, through)
        sim.session.run()
        return sim


def run_paths(tmp_path, mp, value=None):
    out = {}
    for name, path in PATHS.items():
        with mp.context() as m:
            env = dict(ENV)
            if value is not None:
                env[KEY] = value
            sim = F.Sim(tmp_path / ("p_%s_%s" % (name, value)), m, path,
                        extra_env=env)
            ev, v = [], sim.venue
            rs, rc, rf = v.submit, v.cancel, v.fill

            def submit(intent, rs=rs, sim=sim, ev=ev):
                ev.append(["SEND", round(sim.clock() - F.T0.timestamp(), 1),
                           intent.get("side"),
                           str(D(str(intent.get("price"))).normalize()),
                           str(intent.get("qty")),
                           bool(intent.get("post_only"))])
                return rs(intent)

            def cancel(oid, market_slug=None, rc=rc, sim=sim, ev=ev, v=v):
                it = v.by_oid.get(oid, {})
                ev.append(["CANCEL", round(sim.clock() - F.T0.timestamp(), 1),
                           it.get("side"),
                           str(D(str(it.get("price"))).normalize()),
                           str(it.get("qty"))])
                return rc(oid, market_slug)

            def fill(oid, qty=None, rf=rf, sim=sim, ev=ev, v=v):
                if oid not in v.full:
                    it = v.by_oid.get(oid, {})
                    ev.append(["FILL", round(sim.clock() - F.T0.timestamp(), 1),
                               it.get("side"),
                               str(D(str(it.get("price"))).normalize()),
                               str(it.get("qty"))])
                return rf(oid, qty)
            v.submit, v.cancel, v.fill = submit, cancel, fill
            sim.session.run()
            out[name] = ev
    return out


def sends(sim, side):
    return [e for e in sim.ev if e[0] == "SEND" and e[2] == side]


# ------------------------------------------------- switch off = unchanged
@pytest.mark.parametrize("value", [None, "", "on", "YES", "1", "RECOVERY"])
def test_switch_not_exactly_on_reproduces_base_orders_on_both_incidents(
        tmp_path, monkeypatch, value):
    """Golden = the order events of base a6ab5825 on the same inputs."""
    for name in ("0050z", "0115z"):
        sim = run(tmp_path, monkeypatch, name, value)
        assert sim.ev == FX["golden_switch_unset_a6ab5825"][name], name
        assert sim.cp() == []
        assert all("completion_payoff" not in (s.get("winwin_dyn") or {})
                   for s in sim.steps())


def test_switch_unset_reproduces_base_orders_on_the_parity_paths(
        tmp_path, monkeypatch):
    ev = run_paths(tmp_path, monkeypatch)
    h = hashlib.sha256(json.dumps({k: opening_trace(ev[k]) for k in sorted(ev)},
                                  sort_keys=True).encode()).hexdigest()
    assert h == FX["parity_paths_switch_unset_a6ab5825_sha256"]


def test_accumulation_mode_changes_nothing_on_the_parity_paths(
        tmp_path, monkeypatch):
    """the profitable class only ever acts where the whole-inventory payoff
    cap exceeds the pair-cost cap: on these paths, never."""
    ev = run_paths(tmp_path, monkeypatch, "ACCUMULATION")
    h = hashlib.sha256(json.dumps({k: opening_trace(ev[k]) for k in sorted(ev)},
                                  sort_keys=True).encode()).hexdigest()
    assert h == FX["parity_paths_switch_unset_a6ab5825_sha256"]


# ------------------------------------------------------ incident 00:50Z
def test_0050z_base_complement_is_capped_by_the_heavy_average(tmp_path,
                                                              monkeypatch):
    sim = run(tmp_path, monkeypatch, "0050z")
    # opening pair and the small falling-side add, as live
    assert sim.ev[:3] == [["SEND", 0.0, UP, "0.41", "0.50", True],
                          ["SEND", 0.0, DOWN, "0.49", "0.50", True],
                          ["SEND", 45.0, UP, "0.13", "0.12", True]]
    later = [e for e in sends(sim, DOWN) if e[1] > 0]
    assert later and all(D(e[3]) <= D("0.62") for e in later)   # DOWN bid 0.88+


@pytest.mark.parametrize("value", ["ON", "ACCUMULATION"])
def test_0050z_corrected_complement_reaches_the_market(tmp_path, monkeypatch,
                                                       value):
    sim = run(tmp_path, monkeypatch, "0050z", value)
    # opening behaviour and the small add are untouched
    assert sim.ev[:3] == FX["golden_switch_unset_a6ab5825"]["0050z"][:3]
    # live 85.7 s (sim 70 s): UP 0.62 / DOWN 0.50 held, DOWN bid 0.88
    first = [e for e in sends(sim, DOWN) if e[1] > 0][0]
    # 0.87 = one tick behind the bid: the price at which the completed
    # inventory keeps the +0.05 the opening pair had already locked
    assert first == ["SEND", 70.0, DOWN, "0.87", "0.12", True]
    t, c = sim.cp()[0]
    assert c["class"] == "ACCUMULATION" and c["why"] == "PLACE"
    assert {k: D(v) for k, v in c["payoff_now"].items()} == \
        {UP: D("0.1544"), DOWN: D("0.0344")}
    assert {k: D(v) for k, v in c["payoff_if_filled"].items()} == \
        {UP: D("0.05"), DOWN: D("0.05")}
    assert D(c["locked_high_water"]) == D("0.05")
    for _t, c in sim.cp():
        # never a loss, the minimum payoff always rises, never above T - fee
        assert c["class"] == "ACCUMULATION"
        assert min(D(v) for v in c["payoff_if_filled"].values()) > \
            D(c["worst_now"]) > 0
        assert min(D(v) for v in c["payoff_if_filled"].values()) >= D("0.05")
        assert D(c["price"]) <= D("0.87")


def test_0050z_no_churn_and_maker_only(tmp_path, monkeypatch):
    base = run(tmp_path, monkeypatch, "0050z")
    sim = run(tmp_path, monkeypatch, "0050z", "ON")
    comp = [e for e in sends(sim, DOWN) if e[1] > 0]
    assert len(comp) <= 5
    assert len(sim.ev) <= len(base.ev)          # fewer orders than the base
    # a completion is re-priced no more often than the 20 s dwell + 1 step
    assert all(b[1] - a[1] >= 20 for a, b in zip(comp, comp[1:]))
    for side, px, q in sim.books:               # post-only, never at the ask
        ask = q["ask"] if side == UP else 1 - q["bid"]
        assert px < ask
    assert all(e[5] is True for e in sim.ev if e[0] == "SEND")
    assert all(s.get("post_only") for s in sim.venue.sent)


# ------------------------------------------------------ incident 01:15Z
def test_0115z_base_opening_leg_is_never_moved_before_the_late_phase(
        tmp_path, monkeypatch):
    sim = run(tmp_path, monkeypatch, "0115z")
    assert sim.ev == [["SEND", 0.0, UP, "0.39", "0.50", True],
                      ["SEND", 0.0, DOWN, "0.5", "0.50", True],
                      ["CANCEL", 210.0, UP, "0.39", "0.50"],
                      ["SEND", 215.0, UP, "0.48", "0.50", True],
                      ["CANCEL", 270.0, UP, "0.48", "0.50"]]


def test_0115z_recovery_rests_at_the_budget_cap_and_never_above(tmp_path,
                                                                monkeypatch):
    sim = run(tmp_path, monkeypatch, "0115z", "ON")
    assert sim.ev[:2] == FX["golden_switch_unset_a6ab5825"]["0115z"][:2]
    # DOWN 0.5 @ 0.50 filled (sim 10 s, UP bid 0.56): the 0.39 leg has rested
    # < 20 s -> KEEP_DWELL at 10 s and 15 s; withdrawn at 20 s (UP bid 0.66);
    # re-placed at 25 s (UP bid 0.71): the bid rests at the budget cap 0.60,
    # NOT at the market.
    why = {round(s["t_in_window_s"]): ((s.get("winwin_dyn") or {}).get(
        "completion_payoff") or {}).get("why") for s in sim.steps()
        if s.get("t_in_window_s") is not None}
    assert (why[10], why[15], why[20], why[25], why[30]) == (
        "KEEP_DWELL", "KEEP_DWELL", "REPRICE_TARGET_MOVED", "PLACE",
        "KEEP_HYSTERESIS")
    assert sim.ev[2:4] == [["CANCEL", 20.0, UP, "0.39", "0.50"],
                           ["SEND", 25.0, UP, "0.6", "0.50", True]]
    ups = [e for e in sends(sim, UP) if e[1] > 0]
    assert len(ups) == 1 and len(sim.ev) == 5   # one re-price, no churn
    for _t, c in sim.cp():
        assert c["class"] == "RECOVERY"
        assert D(c["price"]) <= D("0.60")
        assert min(D(v) for v in c["payoff_if_filled"].values()) >= D("-0.05")
        assert D(c["budget_usd"]) == D("0.05")
    for side, px, q in sim.books:
        ask = q["ask"] if side == UP else 1 - q["bid"]
        assert px < ask
    assert all(s.get("post_only") for s in sim.venue.sent)


def test_0115z_accumulation_mode_and_no_ac_budget_lock_no_loss(tmp_path,
                                                               monkeypatch):
    gold = FX["golden_switch_unset_a6ab5825"]["0115z"]
    assert run(tmp_path, monkeypatch, "0115z", "ACCUMULATION").ev == gold
    # the budget is the EXISTING adaptive-completion budget: without that
    # arm ON there is no budget and the opening leg is exactly as before
    sim = run(tmp_path, monkeypatch, "0115z", "ON",
              extra={"L5_BTC5M_ADAPTIVE_COMPLETION": ""})
    assert sim.ev == gold


def test_0115z_what_if_the_ask_reaches_the_resting_bid_SIMULATED(tmp_path,
                                                                 monkeypatch):
    """NOT a claim about the venue: if the recorded ask reaching 0.58
    (live 122 s) had filled the resting 0.60 bid, the pair locks -0.05."""
    sim = run(tmp_path, monkeypatch, "0115z", "ON", through=True)
    v = sim.venue
    assert any(it["side"] == UP and D(str(it["price"])) == D("0.60")
               and oid in v.full for oid, it in v.by_oid.items())
    assert all(s.get("post_only") for s in sim.venue.sent)


# ----------------------------------------------- the existing switches
@pytest.mark.parametrize("extra", [
    {"L5_BTC5M_WINWIN_COMPLETION_REPRICE": ""},          # C4
    {"L5_BTC5M_WINWIN_COMPLETION_REPRICE": "DYNAMIC"},
    {"L5_BTC5M_WW_COMPLETION_CONTINUOUS": "ON"}])
def test_existing_switches_do_not_address_either_incident(tmp_path,
                                                          monkeypatch, extra):
    a = run(tmp_path, monkeypatch, "0050z", extra=extra)
    # post-pair: both switches skip an established initial pair entirely
    assert a.ev == FX["golden_switch_unset_a6ab5825"]["0050z"]
    b = run(tmp_path, monkeypatch, "0115z", extra=extra)
    ups = [D(e[3]) for e in sends(b, UP)]
    # pre-pair: the leg only tracks T(t) - heavy average (0.41 .. 0.48)
    assert max(ups) <= D("0.48") and len(ups) >= 5


# --------------------------------------------------------- the rule, pure
def _cap(**kw):
    a = dict(side=DOWN, qty={UP: D("0.62"), DOWN: D("0.5")},
             cost={UP: D("0.2206"), DOWN: D("0.245")}, g=D("0.12"),
             fee=D("0"), T=D("0.93"), budget=D("0"))
    a.update(kw)
    return WW.payoff_completion_cap(**a)


def test_accumulation_cap_is_the_whole_inventory_pair_target():
    cap, tr = _cap()
    assert cap == D("0.92")       # floor((0.62 * 0.93 - 0.4656) / 0.12 = 0.925)
    # the completion itself is never bought above T - fee (near-$1 locked)
    for T in ("0.90", "0.93", "0.96", "0.98"):
        cap, _ = _cap(T=D(T))
        assert cap <= D(T)
    # never locks a loss, whatever the budget, once the pair is established
    cap, tr = _cap(budget=D("0.05"))
    assert "cap_recovery" not in tr and cap == D("0.92")


def test_recovery_cap_never_exceeds_the_budget():
    one = dict(side=UP, qty={UP: D("0"), DOWN: D("0.5")},
               cost={UP: D("0"), DOWN: D("0.25")}, g=D("0.5"), T=D("0.90"))
    for bid in ("0.45", "0.50", "0.51", "0.56", "0.60", "0.66", "0.93"):
        for budget in ("0", "0.02", "0.05"):
            px, cls, tr = WW.payoff_completion_quote(
                fee=D("0"), budget=D(budget), bid=D(bid), base_px=D("0.39"),
                base_cap=D("0.40"), rest_px=None, rest_age_s=None, **one)
            if px is None:
                continue
            worst = min(D(v) for v in tr["payoff_if_filled"].values())
            assert px <= D(bid)                       # never above the bid
            assert worst >= -D(budget)                # never beyond budget
            assert worst > D("-0.25")                 # always loss-reducing
            assert (cls == "RECOVERY") == (worst < 0)
    # no budget -> never engaged; at or inside break-even -> patience
    for bid, budget in (("0.56", "0"), ("0.50", "0.05"), ("0.45", "0.05")):
        px, _, tr = WW.payoff_completion_quote(
            fee=D("0"), budget=D(budget), bid=D(bid), base_px=D("0.39"),
            base_cap=D("0.40"), rest_px=None, rest_age_s=None, **one)
        assert px is None and tr["why"] == "NOT_ABOVE_EXISTING_RULE"
    # gapped beyond the budget: rests AT the cap (0.60), not at the market
    px, cls, tr = WW.payoff_completion_quote(
        fee=D("0"), budget=D("0.05"), bid=D("0.93"), base_px=D("0.39"),
        base_cap=D("0.40"), rest_px=None, rest_age_s=None, **one)
    assert (px, cls) == (D("0.60"), "RECOVERY")
    assert set(tr["payoff_if_filled"].values()) == {"-0.0500"} or \
        {D(v) for v in tr["payoff_if_filled"].values()} == {D("-0.05")}


def test_hysteresis_dwell_and_withdrawal_above_the_cap(monkeypatch):
    monkeypatch.delenv("L5_BTC5M_AC_MIN_DWELL_S", raising=False)
    one = dict(side=UP, qty={UP: D("0"), DOWN: D("0.5")},
               cost={UP: D("0"), DOWN: D("0.25")}, g=D("0.5"), T=D("0.90"),
               fee=D("0"), budget=D("0.05"), base_px=D("0.39"),
               base_cap=D("0.40"))

    def q(bid, rest, age):
        px, _, tr = WW.payoff_completion_quote(
            bid=D(bid), rest_px=D(rest), rest_age_s=age, **one)
        return px, tr["why"]
    assert q("0.56", "0.55", 100) == (D("0.55"), "KEEP_HYSTERESIS")
    assert q("0.58", "0.56", 5) == (D("0.56"), "KEEP_DWELL")
    assert q("0.58", "0.56", None) == (D("0.56"), "KEEP_DWELL")   # unknown age
    assert q("0.58", "0.56", 20) == (D("0.58"), "REPRICE_TARGET_MOVED")
    assert q("0.52", "0.56", 0) == (D("0.56"), "KEEP_HYSTERESIS")  # we lead
    assert q("0.70", "0.63", 0) == (D("0.60"), "REST_ABOVE_CAP")  # at once


def test_budget_is_the_existing_adaptive_completion_budget(monkeypatch):
    for k in (KEY, "L5_BTC5M_ADAPTIVE_COMPLETION",
              "L5_BTC5M_AC_LOSS_BUDGET_USD"):
        monkeypatch.delenv(k, raising=False)
    assert WW.completion_payoff_mode() is None
    assert WW.completion_payoff_budget() == 0
    monkeypatch.setenv(KEY, "ON")
    assert WW.completion_payoff_budget() == 0           # AC arm not ON
    monkeypatch.setenv("L5_BTC5M_ADAPTIVE_COMPLETION", "ON")
    assert WW.completion_payoff_budget() == D("0.05")   # its default
    monkeypatch.setenv("L5_BTC5M_AC_LOSS_BUDGET_USD", "0.03")
    assert WW.completion_payoff_budget() == D("0.03")
    for bad in ("0.51", "-1", "x"):                     # unreadable -> 0
        monkeypatch.setenv("L5_BTC5M_AC_LOSS_BUDGET_USD", bad)
        assert WW.completion_payoff_budget() == 0
    monkeypatch.setenv("L5_BTC5M_AC_LOSS_BUDGET_USD", "0.05")
    monkeypatch.setenv(KEY, "ACCUMULATION")
    assert WW.completion_payoff_budget() == 0


# ------------------------------------------------- 01:35Z: locked profit
def test_0135z_complement_never_surrenders_locked_profit():
    """Lane ledger at 01:35Z 195 s: after two add+complement cycles the floor
    was +0.1028 (UP 0.74 / DOWN 0.74); a third DOWN add 0.12 @ 0.30 was
    booked filled; UP bid 0.82. The complement may restore the locked
    +0.1028 (UP <= 0.70) but never less, however far the market is."""
    fills = [(UP, D("0.5"), D("0.225")), (DOWN, D("0.5"), D("0.225")),
             (DOWN, D("0.12"), D("0.0204")), (UP, D("0.12"), D("0.0648")),
             (DOWN, D("0.12"), D("0.0336")), (UP, D("0.12"), D("0.0684")),
             (DOWN, D("0.12"), D("0.036"))]
    hw = WW.high_water(fills)
    assert hw == D("0.1028")
    kw = dict(side=UP, qty={UP: D("0.74"), DOWN: D("0.86")},
              cost={UP: D("0.3582"), DOWN: D("0.315")}, g=D("0.12"),
              fee=D("0"), T=D("0.974"), budget=D("0"), base_px=D("0.60"),
              base_cap=D("0.60"), rest_px=None, rest_age_s=None)
    for bid in ("0.62", "0.70", "0.82", "0.97"):
        px, cls, tr = WW.payoff_completion_quote(bid=D(bid), locked=hw, **kw)
        assert cls == "ACCUMULATION" and px == min(D(bid), D("0.70"))
        assert min(D(v) for v in tr["payoff_if_filled"].values()) >= hw
    # without the protection the same state would chase the bid to 0.82 and
    # lock only +0.0884
    px, _, tr = WW.payoff_completion_quote(bid=D("0.82"), locked=None, **kw)
    assert px == D("0.82")
    assert min(D(v) for v in tr["payoff_if_filled"].values()) < hw
    # a balanced, locked inventory is never touched by the rule: the small
    # falling-side add itself stays with the unchanged accumulation policy
    cap, tr = WW.payoff_completion_cap(
        side=UP, qty={UP: D("0.74"), DOWN: D("0.74")},
        cost={UP: D("0.3582"), DOWN: D("0.279")}, g=D("0.12"), fee=D("0"),
        T=D("0.974"), budget=D("0"), locked=hw)
    assert cap is None and tr["why"] == "GAP_NOT_FILLED_INVENTORY"


# ------------------------------------------- resting-order fill probability
def test_fill_probability_falls_with_distance_from_the_touch():
    for t_left in (60, 120, 214, 281):
        prev = None
        for ticks in range(0, 100):
            off = D(ticks) / 100
            p, step = DI.fill_prob_distance(off, D(t_left)), \
                DI.fill_prob(off, D(t_left))
            assert 0 <= p <= D("0.75")
            assert prev is None or p <= prev            # never rises
            if step > 0:
                assert p >= step                        # step = lower bound
            prev = p
    # the two incident orders: flat 0.25 before, distance-dependent now
    assert DI.fill_prob(D("0.31"), D("214")) == \
        DI.fill_prob(D("0.22"), D("214")) == D("0.25")
    assert DI.fill_prob_distance(D("0.31"), D("214")) < \
        DI.fill_prob_distance(D("0.22"), D("214"))


def test_rest_value_and_its_cancel_threshold_are_unchanged(monkeypatch):
    """the distance-continuous probability is a TRACE field; the hold value
    rest scoring acts on is the deployed one in every mode."""
    dcfg = dict(DI.ENGINE_DEFAULTS, adverse_haircut=D("0.01"), estimator="mid")
    book = {"bid": D("0.11"), "ask": D("0.12")}
    args = [(DOWN, D("0.57"), D("0.12")), (DOWN, D("0.88"), D("0.5")),
            (UP, D("0.07"), D("0.12"))]
    monkeypatch.delenv(KEY, raising=False)
    off = [DI.rest_value(s, p, q, book, D("86"), D("0"), dcfg) for s, p, q in args]
    assert all("p_fill_distance" not in d for _, d in off)
    monkeypatch.setenv(KEY, "ON")
    on = [DI.rest_value(s, p, q, book, D("86"), D("0"), dcfg) for s, p, q in args]
    for (hv0, d0), (hv1, d1) in zip(off, on):
        assert hv0 == hv1 and d0["p_fill"] == d1["p_fill"]
        assert d0["hold_value"] == d1["hold_value"]
        assert "p_fill_distance" in d1
