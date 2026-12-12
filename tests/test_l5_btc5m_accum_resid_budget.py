"""ACCUM_CTRL offline ablation switches and the inventory-aware RESIDUAL
BUDGET candidate (both default OFF / behaviour-preserving)."""
from __future__ import annotations

import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_accum_ctrl as AX
from src import l5_btc5m_controller as C
from tests.test_l5_btc5m_accum_ctrl import (BOOK, NOOP, ON, cancels, inv,
                                            params, places, rest, run)


def env(p):
    return {"L5_BTC5M_ACCUM_CTRL": "ON", "L5_BTC5M_ACCUM_CTRL_PARAMS": p}


def leg(side, px, qty, oid="c1"):
    return {"op": "PLACE", "side": side, "price": D(px), "qty": D(qty),
            "post_only": True, "intent": "BUY", "reason": "STRADDLE_LEG",
            "slot": 0, "_oid": oid}


def unmatched_after(side, px, qty, i, base):
    rd = [{"side": s, "price": p, "qty": q} for s, p, q in base]
    return C._prospective_unmatched_usd(side, px, qty, C._read_inventory(i), rd)  # noqa: SLF001


def test_new_keys_default_behaviour_preserving_and_bounded():
    cfg = AX.config(ON)
    assert cfg["refresh"] == cfg["replenish"] == cfg["dynsize"] == 1
    assert cfg["resid_budget"] == 0
    assert AX.resid_budget_usd(D("100"), cfg) is None
    for bad in ("resid_budget=0.5", "resid_budget=-0.1", "refresh=2",
                "replenish=-1", "dynsize=1.5", "resid_taper=2"):
        assert AX.config(env(bad)) is None
        out, tr = run(NOOP, book=BOOK, inventory=inv(), env=env(bad))
        assert out is NOOP and tr["why"] == "PARAMS_INVALID_UNCHANGED"


def test_explicit_defaults_identical_to_unset():
    i = inv((D("0.3"), D("0.12")), (D("0.1"), D("0.05")))
    r = [rest("a", "UP", "0.39", "0.2", age=30)]
    d = {"action": "X", "orders": [leg("DOWN", "0.55", "0.1")]}
    a, _ = run(d, book=BOOK, inventory=i, resting=r)
    b, _ = run(d, book=BOOK, inventory=i, resting=r,
               env=env("refresh=1,replenish=1,dynsize=1,resid_budget=0"))
    assert a == b


def test_budget_tapers_with_time_left():
    cfg = AX.config(env("resid_budget=0.20,resid_taper=0.25"))
    assert AX.resid_budget_usd(D("0"), cfg) == D("0.20")
    assert AX.resid_budget_usd(D("150"), cfg) == D("0.10")
    assert AX.resid_budget_usd(D("290"), cfg) == D("0.05")      # floor 0.25x
    assert AX.resid_budget_usd(D("400"), cfg) == D("0.05")


def test_heavy_controller_order_shrunk_never_dropped():
    i = inv((D("0.5"), D("0.20")), (D("0"), D("0")))            # 0.20 unmatched UP
    d = {"action": "X", "orders": [leg("UP", "0.40", "0.5")]}
    out, tr = run(d, book=BOOK, inventory=i, t=D("0"),
                  env=env("resid_budget=0.10,replenish=0"))
    ups = [p for p in places(out) if p["side"] == "UP"]
    assert len(ups) == 1                                        # never dropped
    assert D(str(ups[0]["qty"])) <= D("0.01") + D("0")          # shrunk to the minimum
    # without the budget the same order is materially larger
    out2, _ = run(d, book=BOOK, inventory=i, t=D("0"), env=env("replenish=0"))
    assert D(str([p for p in places(out2) if p["side"] == "UP"][0]["qty"])) >= D("0.2")


def test_light_side_completion_not_limited_by_budget():
    i = inv((D("0.5"), D("0.15")), (D("0"), D("0")))            # UP heavy, cheap lots
    d = {"action": "X", "orders": [leg("DOWN", "0.57", "0.5")]}
    a, _ = run(d, book=BOOK, inventory=i, t=D("0"), env=env("resid_budget=0.01,replenish=0"))
    b, _ = run(d, book=BOOK, inventory=i, t=D("0"), env=env("replenish=0"))
    qa = [p for p in places(a) if p["side"] == "DOWN"]
    qb = [p for p in places(b) if p["side"] == "DOWN"]
    assert qa and qa == qb


def test_side_specific_replenishment_heavy_blocked_light_allowed():
    # UP heavy beyond the budget, DOWN hedgeable: the layer still works the
    # DOWN completion and does not add to UP
    i = inv((D("0.6"), D("0.18")), (D("0.1"), D("0.05")))
    out, tr = run(NOOP, book=BOOK, inventory=i, t=D("100"), p=D("0.5"),
                  env=env("lot_completion=1,resid_budget=0.05"))
    sides = [p["side"] for p in places(out)]
    assert "UP" not in sides
    acts = {(a["side"], a["act"]) for a in tr["adds"]}
    assert ("UP", "RESID_BUDGET") in acts or ("UP", "NO_POSITIVE_SCORE") in acts
    # it is not a blanket suppression: balanced inventory still gets adds
    i2 = inv((D("0.2"), D("0.08")), (D("0.2"), D("0.10")))
    out2, _ = run(NOOP, book=BOOK, inventory=i2, t=D("100"), p=D("0.5"),
                  env=env("lot_completion=1,resid_budget=0.10"))
    assert places(out2)


def test_layer_adds_within_budget_fuzz():
    rnd = random.Random(7)
    for _ in range(300):
        qu, qd = D(rnd.randint(0, 60)) / 100, D(rnd.randint(0, 60)) / 100
        i = inv((qu, qu * D("0.4")), (qd, qd * D("0.55")))
        t = D(rnd.randint(0, 280))
        b = D(rnd.choice(["0.05", "0.10", "0.20"]))
        bk = dict(BOOK, bid=str(D(rnd.randint(20, 70)) / 100))
        bk["ask"] = str(D(bk["bid"]) + D("0.02"))
        out, tr = run(NOOP, book=bk, inventory=i, t=t, p=D("0.5"),
                      env=env(f"lot_completion=1,resid_budget={b}"))
        budget = AX.resid_budget_usd(t, AX.config(env(f"resid_budget={b}")))
        base = []
        iv = C._read_inventory(i)                               # noqa: SLF001
        for p in places(out):
            px, q = D(str(p["price"])), D(str(p["qty"]))
            if AX.adds_residual(p["side"], iv):
                assert unmatched_after(p["side"], px, q, i, base) <= budget + D("1e-9"), (i, t, out)
            # hard caps still hold
            assert unmatched_after(p["side"], px, q, i, base) <= D("0.40")
            base.append((p["side"], px, q))


@pytest.mark.parametrize("flag", ["refresh=0", "replenish=0", "dynsize=0"])
def test_ablation_switches(flag):
    i = inv((D("0.2"), D("0.08")), (D("0.2"), D("0.10")))
    r = [rest("a", "UP", "0.35", "0.2", age=60)]
    out, tr = run(NOOP, book=BOOK, inventory=i, resting=r, p=D("0.5"), env=env(flag))
    if flag == "refresh=0":
        assert not cancels(out)
        assert not tr["reprice"]
    if flag == "replenish=0":
        assert not places(out)
        assert all(a.get("act") != "ADD" for a in tr["adds"])
    if flag == "dynsize=0":
        d = {"action": "X", "orders": [leg("DOWN", "0.57", "0.1")]}
        o2, _ = run(d, book=BOOK, inventory=i, p=D("0.5"), env=env("dynsize=0,replenish=0"))
        assert all(D(str(p["qty"])) <= D("0.1") for p in places(o2))
