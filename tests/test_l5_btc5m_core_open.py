"""CORE OPENING switch (default OFF): maker both sides, wait, then a price-protected taker for what is unfilled.

L5_BTC5M_MH_OPEN_CORE_TAKER (exact "ON"; needs L5_BTC5M_MH_OPEN_STATES=ON) + _OPEN_CORE_WAIT_S (default 20, 0..120)
+ _OPEN_CORE_PAIR_CAP (all-in, default 0.98, cent grid 0.80..1.31). Only two things change against the opening
state machine: the recovery taker waits wait_s from the opening placement instead of crossing on the fill, and its
all-in pair cap is the core cap. The per-order loss allowance, retries, deadline, exact-id cancel before the
cross, depth walk and every window/campaign limit are the existing ones.

Offline; synthetic books and ids; mechanism only, not venue evidence."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_maker_hybrid as MH
from tests import l5_btc5m_e2e_acceptance_harness as E
from tests import test_l5_btc5m_open_admission_v2 as OA

UP, DN = "UP", "DOWN"
STATES_ON = {MH.OPEN_STATES_ENV: "ON"}
CORE = {MH.OPEN_STATES_ENV: "ON", MH.OPEN_CORE_ENV: "ON"}


def _env(**kw):
    e = {MH.ENV: "YES", MH.PARAMS_ENV: E.MH_PARAMS}
    e.update(kw)
    return e


def _core(**kw):
    return dict(CORE, **kw)


# ------------------------------------------------------------------ config (pure)
@pytest.mark.parametrize("val", [None, "", "on", "YES", "1", "true", " ON", "ON "])
def test_switch_off_adds_nothing(val):
    for base in ({}, STATES_ON):
        extra = {MH.OPEN_CORE_WAIT_ENV: "5", MH.OPEN_CORE_CAP_ENV: "1.20"}
        if val is not None:
            extra[MH.OPEN_CORE_ENV] = val
        c = MH.config(_env(**base, **extra))
        assert c == MH.config(_env(**base)) and "open_core" not in c
        assert MH.fallback_cfg_for(c) == MH.fallback_cfg_for(MH.config(_env(**base)))


def test_switch_on_defaults_are_the_approved_cap_and_20_s():
    c = MH.config(_env(**CORE))
    assert c["open_core"] == {"wait_s": 20, "pair_cap": D("0.98")}
    ref = MH.config(_env(**STATES_ON))
    assert {k: v for k, v in c.items() if k != "open_core"} == ref
    assert MH.fallback_cfg_for(c) == MH.fallback_cfg_for(ref)


def test_switch_on_without_the_opening_state_machine_fails_closed():
    assert MH.config(_env(**{MH.OPEN_CORE_ENV: "ON"})) == MH.INVALID


@pytest.mark.parametrize("k,v", [(MH.OPEN_CORE_WAIT_ENV, "121"), (MH.OPEN_CORE_WAIT_ENV, "-1"),
                                 (MH.OPEN_CORE_WAIT_ENV, "20.5"), (MH.OPEN_CORE_WAIT_ENV, "x"),
                                 (MH.OPEN_CORE_CAP_ENV, "1.32"), (MH.OPEN_CORE_CAP_ENV, "0.79"),
                                 (MH.OPEN_CORE_CAP_ENV, "1.005"), (MH.OPEN_CORE_CAP_ENV, "x"),
                                 (MH.OPEN_CORE_CAP_ENV, "nan")])
def test_out_of_bound_values_fail_closed(k, v):
    assert MH.config(_env(**_core(**{k: v}))) == MH.INVALID


@pytest.mark.parametrize("cap", ["0.80", "1.00", "1.02", "1.05", "1.10", "1.20", "1.31"])
def test_cap_is_a_parameter_and_the_loss_allowance_is_unchanged(cap):
    c = MH.config(_env(**_core(**{MH.OPEN_CORE_CAP_ENV: cap, MH.OPEN_CORE_WAIT_ENV: "0"})))
    assert c["open_core"] == {"wait_s": 0, "pair_cap": D(cap)}
    fb, ref = MH.fallback_cfg_for(c), MH.fallback_cfg_for(MH.config(_env(**STATES_ON)))
    assert fb["pair_cap"] == fb["pair_ceiling_all_in"] == D(cap)
    assert fb["max_open_loss_usd"] == ref["max_open_loss_usd"] <= D("0.10")
    #: the recovery's own cap/bound is untouched (the core cap does not go through it)
    assert c["open_recovery_pair_cap"] == D("0.98") and MH.OPEN_RECOVERY_CAP_MAX == D("1.12")


# ------------------------------------------------------------------ e2e (harness)
def _slow(t):
    """Opening priced on UP 0.46/0.48 (UP 0.44 / DOWN 0.50); UP fills at 14.5; UP then falls 0.42 -> 0.30 over 60 s."""
    if t < 14.5:
        return E.q("0.46", "0.48")
    return E.mid_book(E.lin([(14.5, 0.42), (75, 0.30), (300, 0.30)])(t))


SLOW = dict(path=_slow, hooks=[(14.5, E.fill_open(UP))])


def _run(tmp_path, mp, spec, env):
    return E.run(tmp_path, mp, arm="ON", extra_env=env, **spec)


def _takers(res):
    return [o for o in res["orders"] if o["post_only"] is False and o["sent"]]


def _placed_t(res):
    return min(D(str(o["t"])) for o in res["orders"] if o["kind"] == MH.KIND_OPEN and o["sent"])


def _fb(res):
    return [(D(str(p["t"])), p["fb"]) for p in res["plans"] if p["fb"]]


def test_waits_then_crosses_under_the_cap(tmp_path, monkeypatch):
    """Without the switch the recovery (study cap 1.12) crosses on the fill (cross by t=20). With it the same cap
    waits 20 s from the opening placement: maker only until then, then the exact-id cancel and the capped taker."""
    rapid = _run(tmp_path / "rapid", monkeypatch, SLOW, dict(STATES_ON, **{MH.OPEN_RECOVERY_CAP_ENV: "1.12"}))
    core = _run(tmp_path / "core", monkeypatch, SLOW, _core(**{MH.OPEN_CORE_CAP_ENV: "1.12"}))
    t0 = _placed_t(core)
    assert t0 == _placed_t(rapid)
    tr, tc = _takers(rapid), _takers(core)
    assert len(tr) == 1 and len(tc) == 1 and tc[0]["side"] == DN and D(tc[0]["filled"]) == D("0.5")
    #: nothing but WAITING_MAKER before placement + 20 s; the DOWN opening leg rests through the wait
    early = [f for t, f in _fb(core) if D("14.5") <= t < t0 + 20]
    assert early and set(early) == {"WAITING_MAKER"}, early
    assert all(any(sd == DN for sd, _p in s["open"]) for s in core["steps"] if D("15") <= D(str(s["t"])) < t0 + 20)
    first = next(t for t, f in _fb(core) if f not in ("WAITING_MAKER", "NO_OPENING", "FLAT"))
    assert first >= t0 + 20
    #: the resting DOWN opening leg was withdrawn (exact-id cancel) before the cross: never both live
    dn_open = [o for o in core["orders"] if o["kind"] == MH.KIND_OPEN and o["side"] == DN][0]
    assert dn_open["state"] == "CANCELLED" and D(dn_open["filled"]) == 0
    assert D(str(tc[0]["t"])) >= t0 + 20 and D(str(tr[0]["t"])) < D(str(tc[0]["t"]))
    assert not any(sd == DN and px == dn_open["price"] for st in core["steps"]
                   if D(str(st["t"])) == D(str(tc[0]["t"])) for sd, px in st["open"])
    inv = core["inventory"]
    assert D(inv[UP]["qty"]) == D(inv[DN]["qty"]) == D("0.5")
    #: price protection: limit + heavy leg + worst taker fee per share inside the cap; loss inside 0.10
    px = D(tc[0]["price"])
    assert D("0.44") + px + D("0.02") / D("0.5") <= D("1.12")          # fee rounded up per order (0.02 on 0.5)
    assert -min(D(core["payoff"][UP]), D(core["payoff"][DN])) <= D("0.10")
    assert not core["resv_violations"] and not rapid["resv_violations"]


def test_cap_not_met_never_crosses(tmp_path, monkeypatch):
    """Same path, cap 1.00 / the default 0.98: the DOWN ask is ~0.61+ once the wait is over, so no taker order is
    ever sent, the inventory stays at the opening fill and the DOWN maker leg keeps resting."""
    for i, env in enumerate((_core(), _core(**{MH.OPEN_CORE_CAP_ENV: "1.00"}))):
        res = _run(tmp_path / str(i), monkeypatch, SLOW, env)
        assert _takers(res) == []
        assert D(res["inventory"][UP]["qty"]) == D("0.5") and D(res["inventory"][DN]["qty"]) == 0
        late = [f for t, f in _fb(res) if t >= _placed_t(res) + 20]
        assert late and late[0].startswith("NO_CROSS"), late[:3]
        assert not [o for o in res["orders"] if o["side"] == UP and o["sent"] and o["kind"] != MH.KIND_OPEN]
        assert not res["resv_violations"]


def test_loss_allowance_still_binds_above_the_cap(tmp_path, monkeypatch):
    """16:25Z path (UP 0.44 filled, DOWN running away). Cap 1.31, wait 20: the cross at t=25 (DOWN 0.72) is
    admitted only because its loss is exactly the unchanged 0.10 per-order allowance (0.5 x (0.44 + 0.72 - 1) +
    0.02 fee). Wait 40: DOWN is 0.8x, the cap 1.31 would still admit the pair, the loss allowance does not."""
    res = _run(tmp_path / "a", monkeypatch, OA._sc_1625(), _core(**{MH.OPEN_CORE_CAP_ENV: "1.31"}))
    tk = _takers(res)
    assert len(tk) == 1 and tk[0]["price"] == "0.72"
    assert -min(D(res["payoff"][UP]), D(res["payoff"][DN])) <= D("0.10")
    res = _run(tmp_path / "b", monkeypatch, OA._sc_1625(),
               _core(**{MH.OPEN_CORE_CAP_ENV: "1.31", MH.OPEN_CORE_WAIT_ENV: "40"}))
    assert _takers(res) == []
    assert D(res["inventory"][UP]["qty"]) == D("0.5") and D(res["inventory"][DN]["qty"]) == 0
    late = [f for t, f in _fb(res) if t >= _placed_t(res) + 40]
    assert late and late[0].startswith("NO_CROSS") and "ABOVE_CAP" not in late[0] and "CEILING" not in late[0], late[:3]
    assert not res["resv_violations"]


def test_maker_fill_during_the_wait_needs_no_taker(tmp_path, monkeypatch):
    """Both maker legs fill inside the wait: identical orders to the opening state machine alone; no taker."""
    spec = dict(path=_slow, hooks=[(14.5, E.fill_open(UP)), (22, E.fill_open(DN))])
    core = _run(tmp_path / "core", monkeypatch, spec, _core(**{MH.OPEN_CORE_CAP_ENV: "1.20", MH.OPEN_CORE_WAIT_ENV: "30"}))
    assert _takers(core) == []
    assert D(core["inventory"][UP]["qty"]) == D(core["inventory"][DN]["qty"]) == D("0.5")
    assert D(core["inventory"][UP]["cost"]) + D(core["inventory"][DN]["cost"]) == D("0.47")


def test_wait_zero_equals_the_rapid_recovery_at_the_same_cap(tmp_path, monkeypatch):
    a = _run(tmp_path / "a", monkeypatch, SLOW, dict(STATES_ON, **{MH.OPEN_RECOVERY_CAP_ENV: "1.12"}))
    b = _run(tmp_path / "b", monkeypatch, SLOW, _core(**{MH.OPEN_CORE_CAP_ENV: "1.12", MH.OPEN_CORE_WAIT_ENV: "0"}))
    for k in ("orders", "cancels", "payoff", "inventory", "fees_usd"):
        assert a[k] == b[k], k


# ------------------------------------------------------------------ the maker leg is never left absent
def _jump(t):
    """UP fills at 14.5 (0.44). DOWN is buyable inside a 1.05 cap until t=22 (ask ~0.56), then runs away (0.7x)."""
    if t < 14.5:
        return E.q("0.46", "0.48")
    if t < 22:
        return E.mid_book(0.45)
    return E.mid_book(0.30)


JUMP = dict(path=_jump, hooks=[(14.5, E.fill_open(UP))])


def _light_rests(res, t_from, t_to):
    return {D(str(s["t"])): [p for sd, p in s["open"] if sd == DN] for s in res["steps"]
            if t_from <= D(str(s["t"])) <= t_to}


def test_refused_before_the_cancel_keeps_the_maker_leg(tmp_path, monkeypatch):
    """The cap / depth / loss / risk checks run BEFORE the withdrawal: while the cross is refused the DOWN opening
    leg is never cancelled -- it rests at its own price on every step, all window."""
    res = _run(tmp_path, monkeypatch, SLOW, _core(**{MH.OPEN_CORE_CAP_ENV: "1.00"}))
    dn = [o for o in res["orders"] if o["kind"] == MH.KIND_OPEN and o["side"] == DN][0]
    assert not any(f == "CANCEL_PENDING" for _t, f in _fb(res))
    rests = _light_rests(res, D("15"), D("260"))
    assert rests and all(dn["price"] in v for v in rests.values()), rests
    assert _takers(res) == []


def test_refused_after_the_cancel_re_rests_through_the_planner(tmp_path, monkeypatch):
    """The cross is admitted at t=20 (the DOWN leg is withdrawn by exact id: CANCEL_PENDING), the book has run
    away by the re-price at t=25 (refused: no taker order). On that same step the existing completion planner
    re-rests the DOWN side as completion rungs at ITS prices (inside the pair ceilings, through risk_fn and the
    live-order bound) -- the light side is without a resting order for the cancel step only."""
    res = _run(tmp_path, monkeypatch, JUMP, _core(**{MH.OPEN_CORE_CAP_ENV: "1.05"}))
    fb = dict(_fb(res))
    assert fb[D("20")] == "CANCEL_PENDING" and fb[D("25")].startswith("NO_CROSS"), sorted(fb.items())[:8]
    assert _takers(res) == []
    dn_open = [o for o in res["orders"] if o["kind"] == MH.KIND_OPEN and o["side"] == DN][0]
    assert dn_open["state"] == "CANCELLED" and D(dn_open["filled"]) == 0
    rung = [o for o in res["orders"] if o["side"] == DN and o["sent"] and o["kind"] != MH.KIND_OPEN]
    assert rung and {o["kind"] for o in rung} == {MH.KIND_RUNG}
    assert min(D(str(o["t"])) for o in rung) == D("25")
    #: its price is the completion logic's (heavy 0.44 + rung <= the completion ceiling), never the opening's rule
    assert all(D("0.44") + D(o["price"]) <= D("0.98") for o in rung)
    rests = _light_rests(res, D("30"), D("120"))
    assert rests and all(v for v in rests.values()), rests
    #: nothing same-side was bought and no limit moved
    assert not [o for o in res["orders"] if o["side"] == UP and o["sent"] and o["kind"] != MH.KIND_OPEN]
    assert D(res["inventory"][UP]["qty"]) == D("0.5") and not res["resv_violations"]
