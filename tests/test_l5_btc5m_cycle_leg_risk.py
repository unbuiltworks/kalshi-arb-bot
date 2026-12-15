"""POST-OPENING CYCLE LEG RISK: regression tests on the EXISTING late-cycle profit guard switches, and the
default-OFF first-leg fill log (SIMULATED; mechanism only; not venue evidence; no economic edge asserted).

Live reference sequences (campaign C103; prices only, no account data):
  18:30Z  opening pair 0.95 (+0.025 locked); a second cycle UP 0.36 / DOWN 0.59 x 0.5 with 252 s left; UP filled,
          DOWN 0.59 then 0.62 never filled, cycle taker refused (dwell, then pair above the all-in ceiling);
          settled -0.155. LATE 150 did not apply.
  18:40Z  opening 0.44 / 0.51 (+0.025), two further cycles completed, +0.045 locked; LATE 150 refused new cycles
          from 152 s.

What the tests pin down:
  * MODE=SINGLE_LEG (or BOTH), RETAIN=0 is exactly "a new cycle only while one of its legs filling ALONE keeps the
    window's worst case >= 0" (while a profit is locked) -- it refuses the 18:30Z second cycle at any time;
  * with 0.5-share legs it is, in practice, "no cycle after a profitable opening": one leg costs 0.5 x price,
    a 0.95 pair locks 0.025, so it also refuses the profitable 18:40Z cycles (the trade-off, documented);
  * the guard only removes MH_INIT legs: an existing one-legged cycle's completion orders are never touched;
  * L5_BTC5M_MH_LEG_FILL_LOG changes no order, cancel, step or payoff."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_cycle_profit_guard as CG
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from tests import l5_btc5m_e2e_acceptance_harness as E
from tests.test_l5_btc5m_open_admission_v2 import _fill_kind

UP, DN = "UP", "DOWN"
Z = D("0")
BASE = {MH.OPEN_STATES_ENV: "ON", CG.GUARD_ENV: "ON"}
#: as live at c2c8bb95
LIVE = dict(BASE, **{CG.MODE_ENV: "LATE", CG.LATE_ENV: "150"})
SINGLE0 = dict(BASE, **{CG.MODE_ENV: "SINGLE_LEG", CG.RETAIN_ENV: "0"})
SINGLE05 = dict(BASE, **{CG.MODE_ENV: "SINGLE_LEG", CG.RETAIN_ENV: "0.5"})
BOTH150 = dict(BASE, **{CG.MODE_ENV: "BOTH", CG.RETAIN_ENV: "0", CG.LATE_ENV: "150"})
PROTECT = {"SINGLE0": SINGLE0, "SINGLE05": SINGLE05, "BOTH150": BOTH150}


def _cfg(env):
    return CG.settings(env)


def _legs(up, dn, q="0.5"):
    return [(UP, D(q), D(up), Z), (DN, D(q), D(dn), Z)]


#: 0.5 pairs at 0.95: +0.025 either way
OPEN_095 = dict(qty={UP: D("0.5"), DN: D("0.5")}, cost={UP: D("0.235"), DN: D("0.24")}, pending=[])


# ------------------------------------------------------------------ pure: the guard's tests on the live numbers
def test_1830z_second_cycle_live_setting_allows_it():
    v = CG.verdict(legs=_legs("0.36", "0.59"), remaining_s=D("252"), cfg=_cfg(LIVE), **OPEN_095)
    assert v["ok"] and v["detail"]["locked_worst"] == "0.025"
    #: ... although the single-leg test, always evaluated, already says what happened next
    sl = v["detail"]["single_leg"]
    assert sl["would_refuse"] and sl["legs"][0]["worst_if_alone"] == "-0.155"
    assert sl["legs"][1]["worst_if_alone"] == "-0.270"


@pytest.mark.parametrize("name", list(PROTECT))
@pytest.mark.parametrize("remaining", ["299", "252", "151", "20"])
def test_1830z_second_cycle_refused_at_any_time(name, remaining):
    v = CG.verdict(legs=_legs("0.36", "0.59"), remaining_s=D(remaining), cfg=_cfg(PROTECT[name]), **OPEN_095)
    assert not v["ok"] and v["reason"] == CG.REFUSE_SINGLE


def test_single_leg_retain_0_is_exactly_one_leg_alone_keeps_worst_case_non_negative():
    """Sweep: refused <=> some leg alone leaves min-outcome payoff < 0 (while locked > 0); time plays no part."""
    for cents in range(1, 60):
        locked = D(cents) / 100
        st = dict(qty={UP: D("1"), DN: D("1")}, cost={UP: D("1") - locked, DN: Z}, pending=[])
        for up in ("0.20", "0.36", "0.45", "0.59", "0.76"):
            dn = str(D("0.95") - D(up))
            for q in ("0.5", "0.25", "0.05"):
                want_ok = all(locked - D(q) * D(p) >= 0 for p in (up, dn))
                for m in ("SINGLE_LEG", "BOTH"):
                    cfg = _cfg(dict(BASE, **{CG.MODE_ENV: m, CG.RETAIN_ENV: "0", CG.LATE_ENV: "0"}))
                    v = CG.verdict(legs=_legs(up, dn, q), remaining_s=D("1"), cfg=cfg, **st)
                    assert v["ok"] is want_ok, (locked, up, q, m)


def test_single_leg_needs_locked_profit_of_half_the_dearer_leg_price():
    """With 0.5-share legs the test admits a cycle only once locked >= 0.5 x the dearer leg: 0.295 for the
    18:30Z pair = twelve 0.95 pairs. In practice: no cycle after a profitable opening."""
    cfg = _cfg(SINGLE0)
    for pairs in range(1, 12):
        q = D("0.5") * pairs
        st = dict(qty={UP: q, DN: q}, cost={UP: q * D("0.95"), DN: Z}, pending=[])
        assert not CG.verdict(legs=_legs("0.36", "0.59"), remaining_s=D("252"), cfg=cfg, **st)["ok"], pairs
    q = D("6")
    st = dict(qty={UP: q, DN: q}, cost={UP: q * D("0.95"), DN: Z}, pending=[])
    assert CG.verdict(legs=_legs("0.36", "0.59"), remaining_s=D("252"), cfg=cfg, **st)["ok"]


def test_guard_does_not_apply_without_a_locked_profit():
    """Not covered by ANY mode: locked <= 0 (e.g. a one-legged or break-even window). The hard limits gate."""
    st = dict(qty={UP: D("0.5"), DN: D("0.5")}, cost={UP: D("0.25"), DN: D("0.25")}, pending=[])
    for env in (LIVE, SINGLE0, SINGLE05, BOTH150):
        v = CG.verdict(legs=_legs("0.36", "0.59"), remaining_s=D("10"), cfg=_cfg(env), **st)
        assert v["ok"] and v["detail"]["locked"] is False


def test_1840z_cycles_pure():
    """18:40Z: opening 0.44/0.51 (+0.025). The next cycle (a 0.95 initiating pair near the then book) is allowed
    by LATE 150 before 150 s remain and refused by every single-leg setting: the profitable cycles go too."""
    st = dict(qty={UP: D("0.5"), DN: D("0.5")}, cost={UP: D("0.22"), DN: D("0.255")}, pending=[])
    legs = _legs("0.48", "0.47")
    assert CG.verdict(legs=legs, remaining_s=D("270"), cfg=_cfg(LIVE), **st)["ok"]
    for env in PROTECT.values():
        assert not CG.verdict(legs=legs, remaining_s=D("270"), cfg=_cfg(env), **st)["ok"]
    #: after two more 0.98 pairs (+0.045 locked) and 148 s left: LATE refuses (live: from 152 s), single-leg too
    st2 = dict(qty={UP: D("1.5"), DN: D("1.5")}, cost={UP: D("1.455"), DN: Z}, pending=[])
    v = CG.verdict(legs=legs, remaining_s=D("148"), cfg=_cfg(LIVE), **st2)
    assert not v["ok"] and v["reason"] == CG.REFUSE_LATE and v["detail"]["locked_worst"] == "0.045"
    assert CG.verdict(legs=legs, remaining_s=D("149"), cfg=_cfg(SINGLE0), **st2)["reason"] == CG.REFUSE_SINGLE


# ------------------------------------------------------------------ e2e (harness; SIMULATED)
def _sc_1830():
    """18:30Z on the harness's 5 s wake grid: no valid opening before t=20; opening UP 0.47 / DOWN 0.48 (0.95)
    on UP 0.49/0.50, both fill; the book is UP 0.38/0.39 when the next cycle is priced (UP 0.36 / DOWN 0.59);
    UP fills and keeps falling; DOWN never fills."""
    def path(t):
        if t < 20:
            return E.q("0.01", "0.99")
        if t < 24:
            return E.q("0.49", "0.50")
        if t < 27:
            return E.q("0.38", "0.39")
        return E.mid_book(E.lin([(27, 0.37), (60, 0.20), (300, 0.12)])(t))
    return dict(path=path, hooks=[(20.4, E.fill_open(UP)), (20.4, E.fill_open(DN)),
                                  (26, _fill_kind(UP, MH.KIND_INIT))])


def _sc_1840():
    """18:40Z: opening UP 0.44 / DOWN 0.51 on UP 0.46/0.47, both fill; then two cycles whose legs both fill a
    few seconds after they are placed; later initiating pairs rest unfilled. (The harness completes these cycles
    as 0.95 initiating pairs, +0.025 each; live they completed nearer 0.98, +0.01 each.)"""
    def path(t):
        if t < 20:
            return E.q("0.01", "0.99")
        if t < 24:
            return E.q("0.46", "0.47")
        return E.q("0.50", "0.51")
    return dict(path=path, hooks=[(20.4, E.fill_open(UP)), (20.4, E.fill_open(DN)),
                                  (26, _fill_kind(UP, MH.KIND_INIT)), (26, _fill_kind(DN, MH.KIND_INIT)),
                                  (31, _fill_kind(UP, MH.KIND_INIT)), (31, _fill_kind(DN, MH.KIND_INIT))])


def _run(tmp_path, mp, spec, env, keep=None):
    pace = None if keep is None else (lambda sim: keep.setdefault("sim", sim))
    return E.run(tmp_path, mp, arm="ON", extra_env=env, pace=pace, **spec)


def _filled(res):
    return [(o["kind"], o["side"], o["price"]) for o in res["orders"] if D(o["filled"] or 0) > 0]


def _inits(res):
    return [o for o in res["orders"] if o["kind"] == MH.KIND_INIT and o["sent"]]


def _guard_refusals(res):
    return [(p["t"], why) for p in res["plans"] for act, why in p["refused"]
            if act == "INIT" and str(why).startswith("CYCLE_PROFIT_GUARD")]


def test_1830z_live_setting_reproduces_the_one_legged_cycle(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, _sc_1830(), dict(LIVE))
    assert _filled(res) == [(MH.KIND_OPEN, UP, "0.47"), (MH.KIND_OPEN, DN, "0.48"), (MH.KIND_INIT, UP, "0.36")]
    #: the DOWN side was worked at 0.59 and then 0.62 and never filled; the cycle taker never crossed
    dn = [o["price"] for o in res["orders"] if o["side"] == DN and o["sent"] and o["kind"] != MH.KIND_OPEN]
    assert dn[:2] == ["0.59", "0.62"], dn
    assert not [o for o in res["orders"] if o["post_only"] is False and o["sent"]]
    cts = {p["ct"] for p in res["plans"] if p["ct"]}
    assert {"CT_REFUSED:MAKER_DWELL", "CT_REFUSED:PAIR_ABOVE_CEILING_ALL_IN"} <= cts, cts
    assert D(res["payoff"][DN]) == D("-0.155") and D(res["payoff"][UP]) == D("0.345")
    assert not _guard_refusals(res)[:1] or _guard_refusals(res)[0][0] > 30   # LATE never refused that cycle


@pytest.mark.parametrize("name", list(PROTECT))
def test_1830z_single_leg_setting_never_places_the_second_cycle(tmp_path, monkeypatch, name):
    res = _run(tmp_path, monkeypatch, _sc_1830(), dict(PROTECT[name]))
    assert _filled(res) == [(MH.KIND_OPEN, UP, "0.47"), (MH.KIND_OPEN, DN, "0.48")]
    assert _inits(res) == []
    assert [o for o in res["orders"] if o["sent"]] == [o for o in res["orders"] if o["kind"] == MH.KIND_OPEN]
    assert D(res["payoff"][UP]) == D(res["payoff"][DN]) == D("0.025")
    ref = _guard_refusals(res)
    assert ref and ref[0][0] <= 30 and all(w == CG.REFUSE_SINGLE for _t, w in ref), ref[:3]
    assert not res["resv_violations"]


def test_1840z_live_setting_runs_the_cycles_then_late_refuses(tmp_path, monkeypatch):
    res = _run(tmp_path, monkeypatch, _sc_1840(), dict(LIVE))
    assert _filled(res)[:2] == [(MH.KIND_OPEN, UP, "0.44"), (MH.KIND_OPEN, DN, "0.51")]
    done = [c for c in res["cycles"] if c["status"] == "COMPLETED"]
    assert len(done) == 3, res["cycles"]
    assert D(res["payoff"][UP]) == D(res["payoff"][DN]) == D("0.075")
    ref = _guard_refusals(res)
    assert ref and all(w == CG.REFUSE_LATE and t > 150 for t, w in ref), ref[:3]
    #: no initiating order is sent, and none rests, once < 150 s remain
    assert not [o for o in _inits(res) if D(str(o["t"])) > 150]
    late_open = [s for s in res["steps"] if s["t"] >= 165 and s["open"]]
    assert not late_open, late_open[:2]


@pytest.mark.parametrize("name", list(PROTECT))
def test_1840z_single_leg_setting_blocks_the_profitable_cycles_too(tmp_path, monkeypatch, name):
    """THE TRADE-OFF: the setting that prevents 18:30Z also gives up 18:40Z's two further cycles: the window
    keeps the opening's +0.025 (harness base: +0.075; live: +0.045)."""
    res = _run(tmp_path, monkeypatch, _sc_1840(), dict(PROTECT[name]))
    assert _filled(res) == [(MH.KIND_OPEN, UP, "0.44"), (MH.KIND_OPEN, DN, "0.51")]
    assert _inits(res) == []
    assert D(res["payoff"][UP]) == D(res["payoff"][DN]) == D("0.025")


def test_stopping_cycles_never_stops_completion_of_existing_inventory(tmp_path, monkeypatch):
    """Owner constraint. A cycle that is already one-legged when the protective setting is in force keeps its
    completion orders: the guard is called only for MH_INIT legs, and with unmatched inventory there is no locked
    profit for it to protect. Same 18:30Z path under SINGLE_LEG, with the opening left one-legged (UP only)."""
    sc = _sc_1830()
    sc["hooks"] = [(20.4, E.fill_open(UP))]
    with monkeypatch.context() as mp:
        live = _run(tmp_path / "a", mp, sc, dict(LIVE))
    with monkeypatch.context() as mp:
        prot = _run(tmp_path / "b", mp, sc, dict(SINGLE0))
    for k in ("orders", "places", "cancels", "steps", "payoff"):
        assert json.dumps(live[k], default=str, sort_keys=True) == json.dumps(prot[k], default=str,
                                                                              sort_keys=True), k
    assert [o for o in prot["orders"] if o["side"] == DN and o["sent"]]         # the light side is still worked
    assert not _guard_refusals(prot)


# ------------------------------------------------------------------ first-leg fill log (LOGGING ONLY)
LOG = X.MH_LEG_FILL_LOG_ENV
KEYS = ("orders", "places", "cancels", "steps", "payoff", "inventory", "cycles", "fees_usd", "plans", "aborts",
        "fallback")


def _logs(sim):
    out = []
    for s in sim.steps():
        for r in ((s.get("maker_hybrid") or {}).get("leg_fill_log") or ()):
            out.append((s.get("t_in_window_s"), r))
    return out


def _norm(x, drop=("document_sha256",)):
    """JSON form without the per-run arm-document hash (it depends on the run's tmp path)."""
    def walk(v):
        if isinstance(v, dict):
            return {k: walk(w) for k, w in v.items() if k not in drop}
        if isinstance(v, list):
            return [walk(w) for w in v]
        return v
    return walk(json.loads(json.dumps(x, default=str, sort_keys=True)))


def _same(a, b, **kw):
    return _norm(a, **kw) == _norm(b, **kw)          # a bool: no multi-megabyte assertion diff


def test_leg_fill_log_switch_reads_exact_on_only():
    assert X.mh_leg_fill_log_on({LOG: "ON"})
    for v in ("on", "On", "1", "YES", "true", " ON", "ON ", ""):
        assert not X.mh_leg_fill_log_on({LOG: v}), v
    assert not X.mh_leg_fill_log_on({})


@pytest.mark.parametrize("sc", [_sc_1830, _sc_1840], ids=["1830z", "1840z"])
@pytest.mark.parametrize("env", [LIVE, SINGLE0, {MH.OPEN_STATES_ENV: "ON"}, {}], ids=["live", "single", "states",
                                                                                      "bare"])
def test_leg_fill_log_changes_no_order_or_decision(tmp_path, monkeypatch, sc, env):
    runs = {}
    for name, extra in (("unset", {}), ("non_enabling", {LOG: "on"}), ("on", {LOG: "ON"})):
        keep = {}
        with monkeypatch.context() as mp:
            mp.delenv(LOG, raising=False)
            res = _run(tmp_path / name, mp, sc(), dict(env, **extra), keep)
            runs[name] = (res, keep["sim"].steps(), [dict(s, client_order_id=None) for s in keep["sim"].venue.sent],
                          keep["sim"].venue.cancelled_ids())
    off = runs["unset"]
    assert not _logs_from(off[1]) and not _logs_from(runs["non_enabling"][1])
    #: unset == non-enabling value: the whole step report, every key
    assert _same(off[1], runs["non_enabling"][1])
    assert _same(off[2], runs["non_enabling"][2]) and off[3] == runs["non_enabling"][3]
    on = runs["on"]
    for k in KEYS:
        assert _same(off[0][k], on[0][k]), k
    #: identical venue sends and exact-id cancels
    assert _same(off[2], on[2]) and off[3] == on[3]
    #: every step report is identical apart from the log's own key
    assert _same(off[1], on[1], drop=("document_sha256", "leg_fill_log"))
    assert not _same(off[1], on[1]) and _logs_from(on[1])


def _logs_from(steps):
    return [r for s in steps for r in ((s.get("maker_hybrid") or {}).get("leg_fill_log") or ())]


def test_leg_fill_log_records_delay_and_other_side_ask(tmp_path, monkeypatch):
    keep = {}
    _run(tmp_path, monkeypatch, _sc_1830(), dict(LIVE, **{LOG: "ON"}), keep)
    logs = _logs(keep["sim"])
    final = {}
    for _t, r in logs:
        final[r["cycle"]] = r
    assert set(final) == {1, 2}
    o, c = final[1], final[2]
    assert o["kind"] == MH.KIND_OPEN and o["both_sides_same_step"] is True
    assert c["kind"] == MH.KIND_INIT and c["side"] == UP and c["price"] == "0.36" and c["other_side"] == DN
    assert c["both_sides_same_step"] is False
    #: times are step stamps: placed at the t=25 step, fill first seen at the t=30 step
    assert (c["placed_t_s"], c["first_fill_seen_t_s"], c["placed_to_fill_s"]) == ("25.0", "30.0", "5.0")
    #: the other side's ask at the fill step and at the first steps >= 1 s / >= 5 s later, with the true offset
    assert c["other_ask_at_fill"] is not None and D(c["other_ask_at_fill_dt_s"]) == 0
    assert D(c["other_ask_1s_dt_s"]) >= 1 and D(c["other_ask_5s_dt_s"]) >= 5
    assert D(c["other_ask_5s"]) >= D(c["other_ask_at_fill"]) > D("0.59")       # DOWN ran away from our 0.59 bid
    #: a record is emitted only on the steps that touch it
    assert len([1 for _t, r in logs if r["cycle"] == 2]) <= 3


def test_leg_fill_log_error_never_reaches_the_step(tmp_path, monkeypatch):
    def boom(self, market, t, mh):
        raise RuntimeError("x")
    keep = {}
    with monkeypatch.context() as mp:
        mp.setattr(X.Btc5mExecutor, "_mh_leg_fill_log", boom)
        a = _run(tmp_path / "a", mp, _sc_1830(), dict(LIVE, **{LOG: "ON"}), keep)
    assert any((s.get("maker_hybrid") or {}).get("leg_fill_log_error") == "RuntimeError"
               for s in keep["sim"].steps())
    with monkeypatch.context() as mp:
        mp.delenv(LOG, raising=False)
        b = _run(tmp_path / "b", mp, _sc_1830(), dict(LIVE))
    for k in KEYS:
        assert json.dumps(a[k], default=str, sort_keys=True) == json.dumps(b[k], default=str, sort_keys=True), k
