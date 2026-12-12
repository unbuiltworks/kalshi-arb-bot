"""BTC5m live A/B/C profit rotation (L5_BTC5M_PROFIT_ABC=ROTATE, default OFF).

A = baseline (no veto, no accumulation), B = veto at retain 1.0, C = veto at retain 1.0 + accumulation with
upside_spend 0. The arm is a pure function of the window slot (index % 3). Covers determinism, per-arm behaviour,
flag-off parity, restart (arm recovered from the slot), the arm on every STEP line, and UPSIDE_SPEND never
firing in any arm (enforced in code, not only through params).
"""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_profit_accum as PA
from src import l5_btc5m_profit_lock as PL
from tests.test_l5_btc5m_execution import (  # noqa: F401  (fixtures)
    MARKET, armed, clean_env, place, rig, scripted)
from tests.test_l5_btc5m_profit_lock import BOOK_KW, _fresh_rig, _lock, _norm

ROT = {PL.ABC_ENV: "ROTATE"}
WIDE = dict(bid="0.50", ask="0.60")


# ------------------------------------------------------------------ pure
def test_arm_is_deterministic_from_the_slot():
    for i in range(0, 288):
        a = PL.abc_arm(i, ROT)
        assert a == PL.abc_arm(i, ROT)
        assert a["arm"] == "ABC"[i % 3] and a["window_index"] == i
        assert a["lock"] is (a["arm"] in "BC") and a["accum"] is (a["arm"] == "C")
        assert a["retain_frac"] == "1" and a["upside_spend"] == "0"
    # the slot comes from the slug alone
    assert X._slug_window_index(MARKET) == 144
    assert PL.abc_arm(X._slug_window_index("cpc-btc-updown-5m-2026-11-11-1205z"), ROT)["arm"] == "B"
    assert PL.abc_arm(X._slug_window_index("cpc-btc-updown-5m-2026-11-11-1210z"), ROT)["arm"] == "C"


def test_arm_off_and_unparseable():
    for env in ({}, {PL.ABC_ENV: "rotate"}, {PL.ABC_ENV: "ON"}, {PL.ABC_ENV: "ALTERNATE"}):
        assert PL.abc_arm(5, env) == {"mode": "OFF", "arm": None, "lock": False, "accum": False}
    for bad in (None, -1, True, "7"):
        a = PL.abc_arm(bad, ROT)
        assert a["arm"] == "A" and not a["lock"] and not a["accum"] and a["why"] == "SLUG_UNPARSEABLE"


def test_lock_cfg_forces_retain_one_and_keeps_invalid():
    cfg = PL.config({PL.PARAMS_ENV: '{"retain_frac": 0.5}'})
    assert PL.abc_lock_cfg(cfg)["retain_frac"] == D(1)
    assert PL.abc_lock_cfg(PL.INVALID) == PL.INVALID


# -------------------------------------------------------------- executor
def _rot(monkeypatch, idx, *, lock_env="ON", accum_env="ON"):
    """ROTATE with the window slot pinned to `idx`; the other flags set as loosely as possible to show that the
    arm alone decides (retain 0.5 and upside_spend 1 in params are overridden)."""
    monkeypatch.setenv(PL.ABC_ENV, "ROTATE")
    monkeypatch.setenv(PL.ENV, lock_env)
    monkeypatch.setenv(PL.PARAMS_ENV, '{"retain_frac": 0.5}')
    monkeypatch.setenv(PA.ENV, accum_env)
    monkeypatch.setenv(PA.PARAMS_ENV, '{"upside_spend": 1}')
    monkeypatch.setattr(X, "_slug_window_index", lambda m: idx)


def _accum_rows(rig):
    return [r for r in rig.ex._ledger["orders"].values() if r.get("reason") == PA.REASON]


def test_arm_a_is_baseline_even_with_lock_and_accum_flags_on(rig, armed, monkeypatch):
    _rot(monkeypatch, 144)
    _lock(rig, monkeypatch)
    scripted(monkeypatch, place("UP", "0.55", "0.05"))      # lowers the locked floor: B/C would refuse
    rep = rig.step(**BOOK_KW)
    assert rep["profit_abc_arm"]["arm"] == "A"
    assert "profit_lock" not in rep and "profit_accum" not in rep
    assert rep["placed"] and not _accum_rows(rig)


def test_arm_b_vetoes_at_retain_one_and_never_accumulates(rig, armed, monkeypatch):
    _rot(monkeypatch, 145)
    _lock(rig, monkeypatch)                                  # hw 0.068
    scripted(monkeypatch, place("UP", "0.55", "0.05"))      # allowed at 0.5 (see profit_accum tests), not at 1.0
    rep = rig.step(**BOOK_KW)
    assert rep["profit_abc_arm"]["arm"] == "B"
    assert not rep["placed"]
    assert [r["reason"] for r in rep["refused"]] == [PL.R_FLOOR]
    assert rep["profit_lock"][0]["detail"]["retain_frac"] == "1"
    assert "profit_accum" not in rep and not _accum_rows(rig)


def test_arm_c_vetoes_at_retain_one_and_upside_spend_never_fires(rig, armed, monkeypatch):
    _rot(monkeypatch, 146)
    _lock(rig, monkeypatch)                                  # balanced lock: only a SWING (upside) could exist
    scripted(monkeypatch)
    rep = rig.step(**WIDE)
    assert rep["profit_abc_arm"]["arm"] == "C"
    tr = rep["profit_accum"]
    assert tr.get("placed_class") != PA.UPSIDE_SPEND and not tr.get("placed")
    assert any(s.get("reason") == "UPSIDE_SPEND_DISABLED" for s in tr.get("skipped", [])) \
        or tr["why"] in ("NO_OPPORTUNITY", "UPSIDE_SPEND_FORBIDDEN"), tr
    assert not _accum_rows(rig)
    # the same state with ACCUM=ON and no ROTATE (upside_spend 1) does place an UPSIDE order: the arm is what stops it
    monkeypatch.delenv(PL.ABC_ENV)
    rig.tick(1)
    rep2 = rig.step(**WIDE)
    assert rep2["profit_accum"].get("placed_class") == PA.UPSIDE_SPEND


def test_arm_c_places_a_floor_raising_complement(rig, armed, monkeypatch):
    _rot(monkeypatch, 146)
    scripted(monkeypatch, place("UP", "0.30", "0.17"))
    rig.step(**BOOK_KW); rig.venue.fill("v1"); rig.tick(1)
    scripted(monkeypatch, place("DOWN", "0.30", "0.10"))
    rig.step(**BOOK_KW); rig.venue.fill("v2"); rig.tick(1); rig.ex.poll()
    scripted(monkeypatch)                                    # floor 0.019 > 0, DOWN is the light side
    rep = rig.step(bid="0.70", ask="0.72")                   # DOWN bid 0.28
    tr = rep["profit_accum"]
    assert tr.get("placed") and tr["placed_class"] == PA.FLOOR_RAISING, (tr, rep["refused"])
    (row,) = _accum_rows(rig)
    assert row["side"] == "DOWN" and row["post_only"] is True


@pytest.mark.parametrize("label", [PA.UPSIDE_SPEND, PA.FLOOR_RAISING])
def test_upside_spend_refused_in_code_even_if_proposed(rig, armed, monkeypatch, label):
    """A proposal that would lower the floor is refused under ROTATE whatever its label says."""
    _rot(monkeypatch, 146)
    _lock(rig, monkeypatch)
    scripted(monkeypatch)
    fake = {"side": "UP", "price": D("0.50"), "qty": D("0.05"), "post_only": True, "kind": "SWING",
            "class": label, "floor_before": "0", "floor_after": "0", "ev": "0", "deployed_usd": "0"}
    monkeypatch.setattr(PA, "propose", lambda **kw: (fake, {"why": "OK", "class": label}))
    n = len(rig.venue.sent)
    rep = rig.step(**WIDE)
    assert rep["profit_accum"]["why"] == "UPSIDE_SPEND_FORBIDDEN"
    assert len(rig.venue.sent) == n and not _accum_rows(rig)


def test_upside_spend_never_fires_in_any_arm(rig, armed, monkeypatch):
    for idx in (144, 145, 146, 147, 148, 149):
        _rot(monkeypatch, idx)
        if idx == 144:
            _lock(rig, monkeypatch)
        scripted(monkeypatch)
        rig.tick(1)
        rep = rig.step(**WIDE)
        assert (rep.get("profit_accum") or {}).get("placed_class") != PA.UPSIDE_SPEND
    assert not _accum_rows(rig)


def test_flag_off_parity(tmp_path, monkeypatch):
    out = {}
    for mode in (None, "OFF", "rotate"):
        if mode is None:
            monkeypatch.delenv(PL.ABC_ENV, raising=False)
        else:
            monkeypatch.setenv(PL.ABC_ENV, mode)
        r = _fresh_rig(tmp_path, monkeypatch, "z" + str(mode))
        reps = [r.step()]
        r.venue.fill("v1"); r.tick(2)
        reps.append(r.step(bid="0.55", ask="0.57", t=60.0))
        assert all("profit_abc_arm" not in x and "profit_lock" not in x for x in reps)
        out[mode] = (_norm(reps, tmp_path), r.sent())
    assert out[None] == out["OFF"] == out["rotate"]


def test_arm_a_equals_unset_except_the_arm_key(tmp_path, monkeypatch):
    out = {}
    for mode in (None, "ROTATE"):
        if mode is None:
            monkeypatch.delenv(PL.ABC_ENV, raising=False)
        else:
            monkeypatch.setenv(PL.ABC_ENV, mode)
        r = _fresh_rig(tmp_path, monkeypatch, "y" + str(mode))      # MARKET 1200z: slot 144 -> A
        reps = [r.step()]
        r.venue.fill("v1"); r.tick(2)
        reps.append(r.step(bid="0.55", ask="0.57", t=60.0))
        if mode:
            assert all(x["profit_abc_arm"]["arm"] == "A" for x in reps)
        for x in reps:
            x.pop("profit_abc_arm", None)
        out[mode] = (_norm(reps, tmp_path), r.sent())
    assert out[None] == out["ROTATE"]


def test_restart_recovers_the_arm_from_the_slot(rig, armed, monkeypatch):
    monkeypatch.setenv(PL.ABC_ENV, "ROTATE")
    monkeypatch.setattr(X, "_slug_window_index", lambda m: 146)
    a1 = rig.step(**WIDE)["profit_abc_arm"]
    rig.restart(); rig.tick(1)
    a2 = rig.step(**WIDE)["profit_abc_arm"]
    assert a1 == a2 and a1["arm"] == "C"


# ----------------------------------------------------- the arm on every STEP line
@pytest.mark.parametrize("hhmm,arm,idx", [("1200", "A", 144), ("1205", "B", 145), ("1210", "C", 146)])
def test_arm_on_every_step_line(tmp_path, monkeypatch, capsys, hhmm, arm, idx):
    from tests import test_l5_btc5m_ac_steplog as SL
    from tests.test_l5_btc5m_ac_steplog import printed, run_session
    capsys.readouterr(); SL._SEEN.clear()
    monkeypatch.setenv(PL.ABC_ENV, "ROTATE")
    run_session(tmp_path, monkeypatch, hhmm=hhmm)
    steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps
    for s in steps:
        assert s["profit_abc_arm"]["arm"] == arm and s["profit_abc_arm"]["window_index"] == idx


def test_unset_adds_no_step_key(tmp_path, monkeypatch, capsys):
    from tests import test_l5_btc5m_ac_steplog as SL
    from tests.test_l5_btc5m_ac_steplog import printed, run_session
    capsys.readouterr(); SL._SEEN.clear()
    run_session(tmp_path, monkeypatch, hhmm="1210")
    for s in printed(capsys, "L5_BTC5M_STEP"):
        assert "profit_abc_arm" not in s
