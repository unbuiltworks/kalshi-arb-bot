"""Dynamic accumulation capability (L5_BTC5M_DYNAMIC_ACCUM, default off).

Positive-edge fixtures use a FIXED (synthetic) valuation: they prove the
mechanics only and say nothing about real economics. The default
CONSERVATIVE valuation refuses on ordinary books.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_accum as DA
from tests import fixtures_btc5m_accum_golden_gen as G
from tests.test_l5_btc5m_execution import armed  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]
BASE_SHA = "9e8d0074ff1d8c75080568627220c1baa3a10c9c"
REC = {"ok": True, "gate": "ON", "age_s": 2.0}
ARM = {"mode": "ALTERNATE", "arm": "ACCUMULATION", "on": True,
       "recorder": REC}
BOOK = {"bid": "0.60", "ask": "0.62", "age_s": 0.1}
ROOMY = C.Params(**dict(G.STRADDLE, clip_usd=D("0.50"),
                        straddle_max_side_usd=D("3.00"),
                        straddle_max_unmatched_usd=D("2.00"),
                        straddle_max_window_loss_usd=D("2.00"),
                        max_exposure_usd=D("5.00")))
UPV = DA.FixedValuation({"UP": "0.70", "DOWN": "0.30"})   # UP edge +0.10
NEG = DA.FixedValuation({"UP": "0.55", "DOWN": "0.30"})   # both < price


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in (DA.ENV, DA.VALUATION_ENV, DA.GROSS_ENV, DA.CLIP_ENV,
              C.WINWIN_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(DA.ENV, "ON")
    yield


def run(inv=None, rest=(), book=BOOK, val=UPV, p="0.60", age=1.0, t=60.0,
        room="5.00", params=ROOMY, arm=ARM, cfg=None, orders=()):
    res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": list(orders),
           "evaluation": {}}
    return DA.accumulate(res, book=book, t_in_window_s=t,
                         inventory=dict(inv or {}), resting=list(rest),
                         params=params, p_up=p, p_age_s=age,
                         loss_room_usd=room, accumulation=arm, valuation=val,
                         cfg=cfg)


def places(r):
    return [o for o in r["orders"] if o["op"] == "PLACE"]


def tr(r):
    return r["evaluation"]["accumulation"]


def fill(inv, o):
    inv = json.loads(json.dumps(inv or {}))
    leg = inv.setdefault(o["side"], {"qty": "0", "cost": "0"})
    leg["qty"] = str(D(leg["qty"]) + o["qty"])
    leg["cost"] = str(D(leg["cost"]) + o["qty"] * o["price"])
    return inv


# -------------------------------------------------- positive (synthetic)

def test_open_then_multiple_same_side_adds_and_replenishment():
    inv, sent = {}, []
    for _ in range(4):
        (o,) = places(run(inv=inv))
        assert o["post_only"] is True and o["reason"] == C.ACCUM_REASON
        assert o["strategy"] == C.ACCUM_STRATEGY
        sent.append(o)
        inv = fill(inv, o)                 # the rung filled -> replenish
    assert [o["side"] for o in sent] == [C.UP] * 4
    assert tr(run(inv={})).get("role") == "OPEN"
    assert tr(run(inv=inv))["role"] == "EXTEND"


def test_one_order_rests_at_a_time_then_replenishes_after_fill():
    (o,) = places(run())
    mine = {"id": "a1", "side": o["side"], "price": str(o["price"]),
            "qty": str(o["qty"]), "age_s": 1, "reason": C.ACCUM_REASON}
    r = run(rest=[mine])
    assert places(r) == [] and tr(r)["why"] == "DACC_NO_CANDIDATE"
    r2 = run(inv=fill({}, o))              # filled: next rung placed
    assert len(places(r2)) == 1


def test_variable_size_scales_with_edge():
    sizes = []
    for v in ("0.62", "0.63", "0.64", "0.66"):
        (o,) = places(run(val=DA.FixedValuation({"UP": v, "DOWN": "0"})))
        sizes.append(o["qty"])
    assert sizes == sorted(sizes) and len(set(sizes)) == 4


def test_asymmetric_inventory_allowed_no_forced_pairing():
    inv = {"UP": {"qty": "1.00", "cost": "0.60"},
           "DOWN": {"qty": "0.10", "cost": "0.04"}}
    (o,) = places(run(inv=inv))
    assert o["side"] == C.UP                # heavy side again, not paired
    assert tr(run(inv=inv))["role"] == "EXTEND"


def test_direction_change_when_ev_flips():
    inv = {"UP": {"qty": "0.30", "cost": "0.18"}}
    dn = DA.FixedValuation({"UP": "0.40", "DOWN": "0.60"})   # DOWN +0.22
    r = run(inv=inv, val=dn)
    (o,) = places(r)
    assert o["side"] == C.DOWN and tr(r)["role"] in ("SWITCH", "COMPLETE")
    inv2 = fill(inv, o)
    for _ in range(6):
        r = run(inv=inv2, val=dn)
        if not places(r):
            break
        inv2 = fill(inv2, places(r)[0])
    assert D(inv2["DOWN"]["qty"]) > D(inv2["UP"]["qty"])     # heavy flipped


def test_gross_ceiling_counts_resting_commitments():
    cfg = DA.DynAccumConfig(gross_ceiling_usd=D("0.40"))
    inv = {"UP": {"qty": "0.30", "cost": "0.18"}}
    other = {"id": "r1", "side": "DOWN", "price": "0.30", "qty": "0.40",
             "age_s": 1, "reason": "STRADDLE_LEG"}         # $0.12 resting
    r = run(inv=inv, rest=[other], cfg=cfg)
    (o,) = places(r)
    assert D(tr(r)["spend_usd"]) == D("0.30")
    assert D(tr(r)["spend_after_usd"]) <= D("0.40")
    assert tr(r)["binding"] == "DACC_GROSS_CEILING"
    full = run(inv={"UP": {"qty": "0.50", "cost": "0.28"}}, rest=[other],
               cfg=cfg)
    assert places(full) == [] and tr(full)["why"] == "DACC_GROSS_CEILING"


@pytest.mark.parametrize("over,bind", [
    (dict(clip_usd=D("0.06")), "DACC_CLIP"),
    (dict(straddle_max_side_usd=D("0.25")), "DACC_SIDE_CAP"),
    (dict(straddle_max_unmatched_usd=D("0.25")), "DACC_UNMATCHED_CAP"),
    (dict(straddle_max_window_loss_usd=D("0.25")), "DACC_WINDOW_WORST_CASE"),
    (dict(max_exposure_usd=D("0.25")), "DACC_EXPOSURE_CAP")])
def test_each_hard_cap_binds(over, bind):
    kw = dict(G.STRADDLE, clip_usd=D("0.50"),
              straddle_max_side_usd=D("3.00"),
              straddle_max_unmatched_usd=D("2.00"),
              straddle_max_window_loss_usd=D("2.00"),
              max_exposure_usd=D("5.00"))
    kw.update(over)
    p = C.Params(**kw)
    inv = {"UP": {"qty": "0.20", "cost": "0.12"}}
    r = run(inv=inv, params=p)
    assert tr(r).get("binding") == bind or tr(r)["why"] == bind


def test_campaign_loss_room_binds_worst_case():
    inv = {"UP": {"qty": "0.20", "cost": "0.12"}}
    r = run(inv=inv, room="0.20")
    assert tr(r).get("binding") == "DACC_WINDOW_WORST_CASE"
    assert D(tr(r)["worst_after"]) <= D("0.20")


def test_module_overrides_can_only_tighten():
    cfg = DA.DynAccumConfig(clip_usd=D("99"), unmatched_usd=D("99"))
    p = C.Params(**dict(G.STRADDLE))          # clip 0.05, unmatched 0.10
    (o,) = places(run(inv={"UP": {"qty": "0.05", "cost": "0.03"}},
                      params=p, cfg=cfg))
    assert o["price"] * o["qty"] <= D("0.05")


def test_taker_never():
    r = run(val=DA.FixedValuation({"UP": "0.99", "DOWN": "0.99"}))
    assert all(o["post_only"] and o["price"] < D(BOOK["ask"])
               for o in places(r))


# ------------------------------------------------------- negative edge

def test_negative_edge_refused():
    r = run(inv={"UP": {"qty": "0.20", "cost": "0.12"}}, val=NEG)
    assert places(r) == []
    assert {c["why"] for c in tr(r)["candidates"]} == {"DACC_EV_NOT_POSITIVE"}


def test_zero_edge_refused():
    r = run(val=DA.FixedValuation({"UP": "0.60", "DOWN": "0.38"}))
    assert places(r) == []


def test_default_conservative_valuation_refuses_on_ordinary_book():
    r = run(inv={"UP": {"qty": "0.20", "cost": "0.12"}}, val=None, p="0.80")
    assert places(r) == [] and tr(r)["valuation"] == "CONSERVATIVE"


def test_calibrated_without_calibrator_is_unavailable():
    r = run(val=DA.CalibratedValuation())
    assert places(r) == [] and {c["why"] for c in tr(r)["candidates"]} \
        == {"DACC_VALUATION_UNAVAILABLE"}


def test_fixture_valuation_not_selectable_by_env(monkeypatch):
    monkeypatch.setenv(DA.VALUATION_ENV, "FIXTURE")
    r = run(val=None)
    assert places(r) == [] and tr(r)["why"] == "DACC_VALUATION_INVALID"


# --------------------------------------------------------- fail closed

MINE = {"id": "a1", "side": "UP", "price": "0.60", "qty": "0.05",
        "age_s": 3, "reason": C.ACCUM_REASON}


@pytest.mark.parametrize("kw,why", [
    (dict(p=None), "DACC_P_UNREADABLE"),
    (dict(age=30.0), "DACC_P_STALE"),
    (dict(book={"bid": "0.60", "ask": "0.62", "age_s": 9}),
     "DACC_BOOK_STALE"),
    (dict(book={"bid": None, "ask": "0.62", "age_s": 0.1}),
     "DACC_BOOK_UNREADABLE"),
    (dict(t=280.0), "DACC_TOO_LATE"),
    (dict(room=None), "DACC_LOSS_ROOM_MISSING"),
    (dict(room="0"), "DACC_CAMPAIGN_LOSS_STOP"),
    (dict(arm={"on": True}), "DACC_RECORDER_FRESHNESS_UNKNOWN"),
    (dict(arm=dict(ARM, recorder={"ok": True, "gate": "OFF"})),
     "DACC_RECORDER_FRESHNESS_UNKNOWN"),
    (dict(arm=dict(ARM, recorder={"ok": False, "gate": "ON",
                                  "age_s": 99})), "DACC_RECORDER_STALE"),
    (dict(inv="garbage"), "DACC_STATE_UNREADABLE")])
def test_fail_closed_withdraws_own_order(kw, why):
    a = dict(rest=[MINE])
    a.update(kw)
    if a.get("inv") == "garbage":
        res = {"action": C.HOLD_OR_SKIP, "why": "CORE", "orders": [],
               "evaluation": {}}
        r = DA.accumulate(res, book=BOOK, t_in_window_s=60.0,
                          inventory="garbage", resting=[MINE], params=ROOMY,
                          p_up="0.6", p_age_s=1.0, loss_room_usd="5",
                          accumulation=ARM, valuation=UPV)
    else:
        r = run(**a)
    assert places(r) == [] and tr(r)["why"] == why
    assert [o["id"] for o in r["orders"] if o["op"] == "CANCEL"] == ["a1"]


def test_invalid_flag_fails_closed(monkeypatch):
    monkeypatch.setenv(DA.ENV, "on")
    r = run(rest=[MINE])
    assert places(r) == [] and tr(r)["why"] == "DACC_FLAG_INVALID"


def test_invalid_ceiling_env_fails_closed(monkeypatch):
    monkeypatch.setenv(DA.GROSS_ENV, "-1")
    r = run()
    assert places(r) == [] and tr(r)["why"] == "DACC_CONFIG_INVALID"


def test_error_fails_closed(monkeypatch):
    class Boom(DA.Valuation):
        name = "BOOM"

        def value(self, *a):
            raise RuntimeError
    r = run(rest=[MINE], val=Boom())
    assert places(r) == [] and tr(r)["why"].startswith("DACC_ERROR")


def test_telemetry_fields():
    t = tr(run(inv={"UP": {"qty": "0.20", "cost": "0.12"}}))
    for k in ("valuation", "ev_per_ct", "qty", "spend_usd",
              "commitments_usd", "imbalance", "candidates", "role",
              "marginal_ev_usd", "payoff_if_candidate_fills", "resting_qty"):
        assert k in t
    assert "binding" in t


def test_decide_routes_only_with_arm_and_flag(monkeypatch):
    kw = dict(book=BOOK, t_in_window_s=60.0,
              inventory={"UP": {"qty": "0.08", "cost": "0.048"}},
              resting=[], params=C.Params(**G.STRADDLE), p_up="0.80",
              p_age_s=1.0, loss_room_usd="0.50")
    r = C.decide(accumulation=ARM, **kw)
    assert r["evaluation"]["accumulation"].get("dynamic") is True
    r0 = C.decide(**kw)
    assert "accumulation" not in r0["evaluation"]
    monkeypatch.delenv(DA.ENV)
    r1 = C.decide(accumulation=ARM, **kw)
    assert r1["evaluation"]["accumulation"].get("dynamic") is None


# ------------------------------------------- flag-off parity vs 9e8d0074

def _baseline_tree(tmp):
    try:
        tar = subprocess.run(["git", "-C", str(ROOT), "archive", BASE_SHA,
                              ":(exclude)analysis"], check=True,
                             capture_output=True).stdout
    except Exception:                                      # noqa: BLE001
        pytest.skip("baseline commit not available")
    d = tmp / "base"
    d.mkdir()
    subprocess.run(["tar", "-x", "-C", str(d)], input=tar, check=True)
    return d


def _emit(tree, out, tmp):
    src = ROOT / "tests" / "_dynaccum_parity_scenarios.py"
    dst = tree / "tests" / "_dynaccum_parity_scenarios.py"
    if src.resolve() != dst.resolve():
        shutil.copy(src, dst)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("L5_")}
    env["DYNACC_PARITY_OUT"] = str(out)
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-x",
                    "-p", "no:cacheprovider", "--basetemp", str(tmp),
                    "tests/_dynaccum_parity_scenarios.py"],
                   cwd=str(tree), env=env, check=True, capture_output=True)
    return json.loads(out.read_text())


def test_flag_off_controller_and_executor_byte_identical_to_9e8d0074(
        tmp_path):
    base = _baseline_tree(tmp_path)
    a = _emit(base, tmp_path / "a.json", tmp_path / "ta")
    b = _emit(ROOT, tmp_path / "b.json", tmp_path / "tb")
    assert set(a) == set(b) and len(a) >= 4
    assert a == b


# ------------------------- resting commitments are cost, never inventory

def test_resting_counts_as_cost_never_as_payout():
    inv = {"UP": {"qty": "0.20", "cost": "0.12"}}
    dn_rest = {"id": "r1", "side": "DOWN", "price": "0.38", "qty": "0.20",
               "age_s": 1, "reason": "STRADDLE_LEG"}
    t0, t1 = tr(run(inv=inv)), tr(run(inv=inv, rest=[dn_rest]))
    # the resting DOWN buy adds its cost to spend and worst case ...
    assert D(t1["spend_usd"]) == D(t0["spend_usd"]) + D("0.076")
    assert D(t1["worst_now"]) == D("0.12") + D("0.076")
    # ... but pays nothing: no matched floor, payoff vector filled-only
    assert D(t1["payoff_before"]["DOWN"]) == -D("0.196")
    assert D(t1["payoff_before"]["UP"]) == D("0.20") - D("0.196")
    assert t1["imbalance"] == "0.20" and t1["resting_qty"]["DOWN"] == "0.20"


def test_resting_hedge_does_not_unlock_extra_size():
    p = C.Params(**dict(G.STRADDLE, clip_usd=D("0.50"),
                        straddle_max_side_usd=D("3.00"),
                        straddle_max_unmatched_usd=D("2.00"),
                        straddle_max_window_loss_usd=D("0.30"),
                        max_exposure_usd=D("5.00")))
    inv = {"UP": {"qty": "0.20", "cost": "0.12"}}
    hedge = {"id": "r1", "side": "DOWN", "price": "0.38", "qty": "0.50",
             "age_s": 1, "reason": "STRADDLE_LEG"}
    a, b = run(inv=inv, params=p), run(inv=inv, params=p, rest=[hedge])
    qa = sum(o["qty"] for o in places(a))
    qb = sum(o["qty"] for o in places(b))
    assert qb < qa                    # a resting hedge only consumes room
    assert D(tr(b).get("worst_after", "0")) <= D("0.30") or not places(b)


def test_role_uses_filled_inventory_only():
    rest_up = {"id": "r1", "side": "UP", "price": "0.55", "qty": "1.00",
               "age_s": 1, "reason": "STRADDLE_LEG"}
    dn = DA.FixedValuation({"UP": "0.30", "DOWN": "0.60"})
    t = tr(run(rest=[rest_up], val=dn))
    assert t["role"] == "OPEN"        # nothing filled yet


# ------------------- FULL WINDOW through the executor (runner step path)

def _full_window(tmp_path, monkeypatch, val):
    from src import l5_behaviour_probe as PROBE
    from src import l5_btc5m_recorder_gate as RG
    from tests.test_l5_btc5m_accumulation import _accum_env, _probe_ok
    from tests.test_l5_btc5m_execution import Rig
    _accum_env(monkeypatch)
    monkeypatch.setattr(DA, "valuation_from_env", lambda: val)
    monkeypatch.setattr(RG, "check", lambda m, **k: dict(REC))
    r = Rig(tmp_path, ev_waiver_fn=_probe_ok,
            accum_arm_fn=PROBE.accumulation_arm,
            params=C.Params(**dict(G.STRADDLE,
                                   straddle_max_side_usd=D("0.60"),
                                   straddle_max_unmatched_usd=D("0.40"),
                                   straddle_max_window_loss_usd=D("0.40"))))
    reps, t = [], 30.0
    while t <= 255.0:
        from tests.test_l5_btc5m_execution import MARKET
        reps.append(r.ex.step(market=MARKET,
                              book={"bid": "0.60", "ask": "0.62",
                                    "age_s": 0.1},
                              t_in_window_s=t, p_up="0.75", p_source="TEST",
                              p_age_s=1.0, loss_room_usd="2.00"))
        for oid in list(r.venue.by_oid):
            if oid not in r.venue.full and oid not in r.venue.retired:
                r.venue.fill(oid)           # every resting rung fills
        r.tick(15)
        t += 15.0
    return r, reps


def test_full_window_positive_fixture_accumulates_through_executor(
        tmp_path, armed, monkeypatch):
    r, reps = _full_window(tmp_path, monkeypatch, UPV)
    evs = [x.get("accumulation_eval") or {} for x in reps]
    assert evs and all(e.get("dynamic") is True for e in evs if e)
    acc = [s for s in r.venue.sent if s.get("reason") == C.ACCUM_REASON]
    assert len(acc) >= 2 and all(s["post_only"] for s in acc)
    assert all(e.get("valuation") == "FIXTURE" for e in evs if e
               and e.get("why") not in ("DACC_TOO_LATE",))
    spends = [D(e["spend_after_usd"]) for e in evs if e.get("action")
              == "PLACE"]
    assert max(spends) <= D("10")
    placed = [e for e in evs if e.get("action") == "PLACE"]
    assert len(placed) >= 2                       # repeated adds
    assert all(e["side"] == "UP" for e in placed)
    for s in r.venue.sent:                        # maker-only everywhere
        assert s.get("post_only", True) is not False


def test_full_window_negative_valuation_never_adds(tmp_path, armed,
                                                   monkeypatch):
    r, reps = _full_window(tmp_path, monkeypatch, NEG)
    evs = [x.get("accumulation_eval") or {} for x in reps]
    assert evs and not any(e.get("action") == "PLACE" for e in evs)


def test_full_window_default_valuation_never_adds(tmp_path, armed,
                                                  monkeypatch):
    r, reps = _full_window(tmp_path, monkeypatch, DA.ConservativeValuation())
    evs = [x.get("accumulation_eval") or {} for x in reps]
    assert not any(e.get("action") == "PLACE" for e in evs)
