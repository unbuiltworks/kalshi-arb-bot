"""LADDER RUNG SCALE (L5_BTC5M_LADDER_RUNG_SCALE = "ON" exactly; DEFAULT OFF).

Under the SIZE-SCALED stage (five contracts), the cheap-side ladder's rungs scale with the established opening
like the accumulation lot and the replenishment clip already do: 0.12 / 0.05 -> 0.60 / 0.25. Off, at one
contract, without the stage, or with L5_BTC5M_SIZE_AWARE_LOTS set, the rungs are exactly as before.

The lifecycle tests drive the production runner + controller + executor against the SIMULATED venue of
tests/test_l5_btc5m_stage5_scaled_e2e.py (stage-5 arming package, cheap ladder ON). Nothing here is evidence
about real-venue depth, queue position or economics; the synthetic paths are what-ifs.
"""
from __future__ import annotations

import json
import math
from decimal import Decimal as D

import pytest

from src import l5_btc5m_stage_limits as S
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_stage5_scaled_e2e as E

UP, DOWN = "UP", "DOWN"
CL = WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: "ON"})
STAGE5 = {S.ENV: json.dumps(S.STAGES["5"]), S.CAMPAIGN_DOC_ENV: json.dumps({S.DOC_FIELD: S.STAGES["5"]}),
          "L5_BTC5M_OPEN_QTY": "5"}


# ------------------------------------------------------------------ the pure sizing rule
@pytest.fixture
def fresh_target(monkeypatch):
    monkeypatch.setitem(WW.SIZE_STATE, "open_target", None)


def test_default_values_unchanged():
    assert WW.CHEAP_LADDER_DEFAULT["rung_qty"] == D("0.12")
    assert WW.CHEAP_LADDER_DEFAULT["min_rung_qty"] == D("0.05")


@pytest.mark.parametrize("val", [None, "", "on", "On", "1", "TRUE", "ON ", "OFF", "{}"])
def test_switch_is_exactly_on(fresh_target, val):
    env = dict(STAGE5)
    if val is not None:
        env[WW.LADDER_RUNG_SCALE_ENV] = val
    want = (D("0.60"), D("0.25")) if val is not None and val.strip() == "ON" else (D("0.12"), D("0.05"))
    assert WW.ladder_rung_qtys(CL, WW.config({}), env) == want


def test_scaled_rungs_at_five_contracts(fresh_target):
    env = dict(STAGE5, **{WW.LADDER_RUNG_SCALE_ENV: "ON"})
    cfg = WW.config({})
    assert WW.ladder_rung_qtys(CL, cfg, env) == (D("0.60"), D("0.25"))
    #: same factor the accumulation lot and replenishment clip already use
    assert WW.scaled_factor(cfg, env) == D("5")
    assert WW.accum_lot(cfg, env) == cfg["add_qty"] * 5


def test_scales_from_the_opening_actually_established(monkeypatch):
    env = dict(STAGE5, **{WW.LADDER_RUNG_SCALE_ENV: "ON"})
    monkeypatch.setitem(WW.SIZE_STATE, "open_target", D("2"))
    assert WW.ladder_rung_qtys(CL, WW.config({}), env) == (D("0.24"), D("0.10"))


@pytest.mark.parametrize("drop", ["L5_BTC5M_OPEN_QTY", S.ENV, S.CAMPAIGN_DOC_ENV])
def test_no_scaled_stage_no_scaling(fresh_target, drop):
    env = dict(STAGE5, **{WW.LADDER_RUNG_SCALE_ENV: "ON"})
    env.pop(drop)
    assert WW.ladder_rung_qtys(CL, WW.config({}), env) == (D("0.12"), D("0.05"))


def test_one_contract_stage_unchanged(fresh_target):
    env = {S.ENV: json.dumps(S.STAGES["1"]), S.CAMPAIGN_DOC_ENV: json.dumps({S.DOC_FIELD: S.STAGES["1"]}),
           "L5_BTC5M_OPEN_QTY": "1", WW.LADDER_RUNG_SCALE_ENV: "ON"}
    assert WW.ladder_rung_qtys(CL, WW.config({}), env) == (D("0.12"), D("0.05"))
    assert WW.ladder_rung_qtys(CL, WW.config({}), {WW.LADDER_RUNG_SCALE_ENV: "ON"}) == (D("0.12"), D("0.05"))


@pytest.mark.parametrize("lots", ["ON", '{"rung_frac": "0.3"}', "garbage"])
def test_size_aware_lots_takes_precedence_and_is_untouched(fresh_target, lots):
    base = dict(STAGE5, **{WW.SIZE_LOTS_ENV: lots})
    on = dict(base, **{WW.LADDER_RUNG_SCALE_ENV: "ON"})
    cfg = WW.config({})
    assert WW.ladder_rung_qtys(CL, cfg, on) == WW.ladder_rung_qtys(CL, cfg, base)


def test_custom_ladder_rungs_scale_and_min_never_exceeds_max(fresh_target):
    env = dict(STAGE5, **{WW.LADDER_RUNG_SCALE_ENV: "ON"})
    cl = dict(CL, rung_qty=D("0.03"), min_rung_qty=D("0.03"))
    assert WW.ladder_rung_qtys(cl, WW.config({}), env) == (D("0.15"), D("0.15"))


def _ladder(fits, rq):
    cfg = dict(WW.DEFAULTS)
    cfg.update(early_until_s=D("90"), late_from_s=D("210"), complete_until_s=D("285"), last_add_s=D("285"),
               add_qty=D("0.5"), min_qty=D("0.01"))
    cl = dict(CL, rung_qty=rq[0], min_rung_qty=rq[1])
    return WW.cheap_ladder(want=[], qty={UP: D("0.5"), DOWN: D("0.5")}, cost={UP: D("0.24"), DOWN: D("0.25")},
                           own=[], book={"bid": "0.59", "ask": "0.60"}, t_in_window_s=30, cfg=cfg, fee=D("0"),
                           slots=4, open_lots={UP: [], DOWN: []}, fits=fits, cl=cl)


def test_whole_set_check_still_clips_and_refuses_scaled_rungs():
    """The scaled size is only the upper bound of the existing binary search: a whole-set check that admits
    at most 0.70 contracts in total clips two 0.60 rungs to 0.35, and one admitting under 2 x 0.25 drops a
    rung (then the last one) instead of placing anything that does not fit."""
    out, tr = _ladder(lambda o: True, (D("0.60"), D("0.25")))
    assert tr["why"] == "OK" and {o["qty"] for o in out} == {D("0.60")}
    lim = lambda o: sum((x["qty"] for x in o), D(0)) <= D("0.70")   # noqa: E731
    out, tr = _ladder(lim, (D("0.60"), D("0.25")))
    assert all(sum((x["qty"] for x in out), D(0)) <= D("0.70") for _ in [0]) and tr["why"] == "OK"
    assert max(o["qty"] for o in out) <= D("0.60")
    out, tr = _ladder(lambda o: sum((x["qty"] for x in o), D(0)) < D("0.25"), (D("0.60"), D("0.25")))
    assert not [o for o in out if o["kind"] == "LADDER_RUNG"]


# ------------------------------------------------------------------ the whole lifecycle, simulated venue
def deep(t):
    """Wide fast swings (0.30 <-> 0.70): repeated cheap-side fills on both sides, reversals."""
    mid = D("0.50") + D(str(round(0.20 * math.sin(t / 15.0), 2)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def saw(t):
    """Alternating 60 s excursions to 0.25 / 0.75 and back: ladder fills, then the other side cheapens."""
    ph = (t % 60) / 60.0
    amp = 0.25 * (1 - 2 * abs(2 * ph - 1)) * (1 if int(t // 60) % 2 else -1)
    mid = D("0.50") + D(str(round(amp, 2)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def dip_rev(t):
    """UP falls 0.50 -> 0.18 then recovers: one long excursion, one reversal."""
    x = D("0.50") - D("0.004") * D(int(t)) if t < 80 else D("0.18") + D("0.004") * D(int(t - 80))
    mid = min(max(x, D("0.12")), D("0.80"))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


PATHS = {"oscillating": E.oscillating, "deep": deep, "saw": saw, "dip_rev": dip_rev, "one_way": E.one_way}


def run(tmp_path, mp, path, scale, settle_px="1", adaptive=False):
    """One session; records every cheap-ladder evaluation: (t, why, rung_qty, n rungs, |UP-DOWN| before
    the step, opening established) and which existing check refused a larger rung size. These lifecycles
    assume the FULL five-contract opening: ADAPTIVE_OPEN_ENV is cleared unless `adaptive` (then ON)."""
    env = {WW.CHEAP_LADDER_ENV: "ON"}
    if adaptive:
        env[WW.ADAPTIVE_OPEN_ENV] = "ON"
    else:
        mp.delenv(WW.ADAPTIVE_OPEN_ENV, raising=False)
    if hasattr(WW, "adaptive_reset"):
        WW.adaptive_reset()
    if scale:
        env[WW.LADDER_RUNG_SCALE_ENV] = "ON"
    else:
        mp.delenv(WW.LADDER_RUNG_SCALE_ENV, raising=False)
    sim = E.Sim(tmp_path, mp, PATHS[path], extra_env=env, settle_px=settle_px)
    rec, ctx = [], {"on": False, "why": []}
    o_cl, o_sr, o_res = WW.cheap_ladder, WW.subset_risk, WW.set_reserve_ok

    def sr(*a, **k):
        r = o_sr(*a, **k)
        if ctx["on"] and not r["ok"]:
            ctx["why"].extend("SUBSET:" + str(b) for b in (r.get("breach") or []))
        return r

    def res(*a, **k):
        r = o_res(*a, **k)
        if ctx["on"] and not r:
            ctx["why"].append("RESERVE")
        return r

    # The observed-floor veto runs before the original reserve check.
    # Without this observer, fits() mislabels those vetoes as exposure.
    observed_ok = sim.ex._ww_observed_ok

    def observed(st, pending, cfg, dcfg):
        ok = observed_ok(st, pending, cfg, dcfg)
        if ctx["on"] and not ok:
            q, c = st["qty"], st["cost"]
            fraction = (dcfg or cfg)["retain_frac"]
            required = min(st["ww_observed_peak"] * fraction, WW.floor(q, c))
            assert min(WW.reserved(q, c, pending).values()) < required
            ctx["why"].extend(["RESERVE", "OBSERVED_RESERVE"])
        return ok

    mp.setattr(sim.ex, "_ww_observed_ok", observed)

    def cl(**kw):
        f0 = kw["fits"]

        def fits(o):
            n = len(ctx["why"])
            ok = f0(o)
            if not ok and len(ctx["why"]) == n:
                ctx["why"].append("EXPOSURE_CAP")
            return ok
        kw["fits"] = fits
        ctx.update(on=True, why=[])
        try:
            out, tr = o_cl(**kw)
        finally:
            ctx["on"] = False
        q = kw["qty"]
        rec.append({"t": kw["t_in_window_s"], "why": tr.get("why"), "rung_qty": tr.get("rung_qty"),
                    "n": len(tr.get("rungs") or []), "imb": abs(q[UP] - q[DOWN]),
                    "est": min(q[UP], q[DOWN]) >= D("5"), "bound": sorted(set(ctx["why"]))})
        return out, tr
    mp.setattr(WW, "cheap_ladder", cl)
    mp.setattr(WW, "subset_risk", sr)
    mp.setattr(WW, "set_reserve_ok", res)
    rep = sim.session.run()
    return sim, rep, rec


def summary(sim, rep, rec):
    inv = sim.ex.inventory(E.M0)
    pl = E.placed(sim)
    up, dn = D(str(inv[UP]["qty"])), D(str(inv[DOWN]["qty"]))
    filled = {}
    for r in sim.ex.orders().values():
        k = (r.get("klass"), r["side"])
        filled[k] = filled.get(k, D(0)) + D(str(r.get("filled_qty") or 0))
    return {"inv": inv, "up": up, "dn": dn, "residual": abs(up - dn),
            "gross": D(str(inv[UP]["cost"])) + D(str(inv[DOWN]["cost"])),
            "worst": E.worst_loss(inv), "pnl": rep["settlement"].get("settlement_pnl"),
            "rungs": [p for p in pl if p["kind"] == "LADDER_RUNG"], "placed": pl, "filled": filled,
            "post_est_imb": [r["imb"] for r in rec if r["est"]],
            "bound": sorted({b for r in rec for b in r["bound"]})}


def assert_limits(s):
    assert s["gross"] <= D("7.50")                                               # stage gross exposure
    assert max(D(str(s["inv"][x]["cost"])) for x in (UP, DOWN)) <= D("4")        # per side
    assert s["worst"] <= D("3")                                                   # window loss / unmatched
    assert all(p["qty"] <= D("0.60") for p in s["rungs"])
    assert all(i <= D("5") for i in s["post_est_imb"])                            # max_imbalance_shares


@pytest.mark.parametrize("path", ["deep", "saw"])
def test_lifecycle_multiple_scaled_fills_complements_reversals(tmp_path, monkeypatch, path):
    sim, rep, rec = run(tmp_path, monkeypatch, path, True)
    s = summary(sim, rep, rec)
    assert all(x["post_only"] is True for x in sim.venue.sent)                   # maker only
    full = [p for p in s["rungs"] if p["qty"] == D("0.60")]
    assert len(full) >= 2, s["rungs"]                                             # rungs placed at 0.60
    assert {p["side"] for p in s["rungs"]} == {UP, DOWN}                          # cheap side reverses
    #: ladder fills beyond the opening on both sides, and complementary purchases pairing them
    assert s["up"] > D("5.60") and s["dn"] > D("5.60")
    #: (ledger klass COMPLETE = an order pairing existing unmatched contracts; the opening's own completion
    #: is 5, anything beyond it is complementary buying of ladder fills)
    assert [p for p in s["placed"] if p["kind"] == "COMPLEMENT" and p["qty"] < D("5")]
    assert sum((q for k, q in s["filled"].items() if k[0] == "COMPLETE"), D(0)) > D("5"), s["filled"]
    assert_limits(s)
    #: the existing whole-set checks still clip the scaled rungs (protected-floor retention at least)
    assert "RESERVE" in s["bound"]
    #: residual (unpaired) inventory at window end stays small vs the ladder fills; both outcomes win here
    assert s["residual"] <= D("1.20")
    assert s["worst"] < 0
    assert rep["settlement"]["settled"] is True
    print(f"\n[{path}] UP={s['up']} DOWN={s['dn']} residual={s['residual']} gross={s['gross']} "
          f"worst={s['worst']} pnl={s['pnl']} max_post_open_imb={max(s['post_est_imb'] or [0])} "
          f"bound={s['bound']} rung_qtys={sorted({str(p['qty']) for p in s['rungs']})}")


@pytest.mark.parametrize("path", ["deep", "saw", "oscillating"])
def test_scaled_accumulates_more_than_unscaled_within_the_same_limits(tmp_path, monkeypatch, path):
    s0 = summary(*run(tmp_path / "off", monkeypatch, path, False))
    s1 = summary(*run(tmp_path / "on", monkeypatch, path, True))
    assert all(p["qty"] == D("0.12") for p in s0["rungs"])
    assert s1["rungs"] and max(p["qty"] for p in s1["rungs"]) > D("0.12")
    assert min(s1["up"], s1["dn"]) >= min(s0["up"], s0["dn"])                    # more matched inventory
    for s in (s0, s1):
        assert_limits(s)


@pytest.mark.parametrize("path,settle", [("one_way", "0"), ("dip_rev", "1")])
def test_no_ladder_room_paths_are_identical_on_and_off(tmp_path, monkeypatch, path, settle):
    """One-way: the opening never establishes (residual bounded by the unchanged $3 window loss); dip and
    reversal: the protected floor refuses every rung at any size. The switch changes nothing."""
    s0 = summary(*run(tmp_path / "off", monkeypatch, path, False, settle))
    s1 = summary(*run(tmp_path / "on", monkeypatch, path, True, settle))
    strip = lambda s: [(p["t"], p["side"], p["price"], p["qty"], p["kind"]) for p in s["placed"]]  # noqa: E731
    assert strip(s0) == strip(s1)
    assert s1["worst"] <= D("3") and D(str(s1["pnl"])) >= D("-3")


def test_complements_keep_pace_imbalance_trajectory(tmp_path, monkeypatch):
    """After the opening is established the |UP - DOWN| gap never exceeds max_imbalance_shares (5), and at
    every evaluation it is at most a few rungs: COMPLEMENT orders pair scaled ladder fills."""
    worst = {}
    for path in ("deep", "saw", "oscillating"):
        sim, rep, rec = run(tmp_path / path, monkeypatch, path, True)
        s = summary(sim, rep, rec)
        traj = s["post_est_imb"]
        assert traj and max(traj) <= D("5")
        worst[path] = (max(traj), s["residual"])
        assert max(traj) <= D("2.40")          # at most 4 x 0.60 rungs ahead of the pairing side
    print("\n[imbalance] max post-opening |UP-DOWN| and end residual:", {k: tuple(map(str, v))
                                                                       for k, v in worst.items()})


# ------------------------------------------------------------------ with ADAPTIVE opening size also ON
def test_adaptive_on_deep_rungs_scaled_from_five_and_bounded(tmp_path, monkeypatch):
    """Adaptive ON, a path where the opening establishes: the rung logic runs at 0.60 / 0.25 and every
    limit still binds."""
    seen, real = [], WW.ladder_rung_qtys
    monkeypatch.setattr(WW, "ladder_rung_qtys", lambda cl, cfg, env=None: seen.append(real(cl, cfg, env))
                        or seen[-1])
    sim, rep, rec = run(tmp_path, monkeypatch, "deep", True, adaptive=True)
    s = summary(sim, rep, rec)
    assert seen and set(seen) == {(D("0.60"), D("0.25"))}                 # configured upper bound
    assert [p for p in s["rungs"] if p["qty"] == D("0.60")]
    assert all(p["qty"] <= D("0.60") for p in s["rungs"])               # clipped below by the limits
    assert_limits(s)
    assert rep["settlement"]["settled"] is True


def test_adaptive_on_saw_opening_never_established_in_time(tmp_path, monkeypatch):
    """Why the saw lifecycle has no rungs with adaptive ON (a scenario difference, not a ladder defect):
    the full five is refused at t 0 only by the quantity bounds, so adaptive opens 4.28 at 0.70/0.20; the
    DOWN leg pairs only near the late phase, so every ladder evaluation before the cutoff is
    OPENING_NOT_ESTABLISHED. Rungs, when evaluated, would scale from five (scaling_target)."""
    sim, rep, rec = run(tmp_path, monkeypatch, "saw", True, adaptive=True)
    pl = E.placed(sim)
    assert {(p["kind"], p["qty"]) for p in pl if p["t"] == 0} == {("OPEN_2S", D("4.28"))}
    assert rec and {r["why"] for r in rec} <= {"OPENING_NOT_ESTABLISHED", "LATE_PHASE"}
    assert not [p for p in pl if p["kind"] == "LADDER_RUNG"]
    assert WW.scaling_target(WW.config()) == D("5")
    assert_limits(summary(sim, rep, rec))
