"""INTEGRATION CANDIDATE: the five default-off BTC5m corrections together. OFFLINE, SIMULATED venue only.

Corrections (each active only when its switch is exactly "ON"):
  RESV      L5_BTC5M_RESV_GROSS_LOSS_SPLIT            replacement reservation (gross cap / atomic daily loss)
  PRESEND   L5_BTC5M_OPEN_PRESEND_REDECIDE            opening re-decide on the fresh book (+ STALE_REFUSAL_RECOMPUTE)
  ADAPTIVE  L5_BTC5M_ADAPTIVE_OPEN_SIZE               adaptive opening below five, expansion toward five
  LADDER    L5_BTC5M_LADDER_RUNG_SCALE                cheap-ladder rungs 0.12/0.05 -> 0.60/0.25 at five contracts
  RECOVERY  L5_BTC5M_RECOVERY_DEADLINE_FROM_PLACEMENT recovery deadline from the durable placement time

(a) combined lifecycles through runner -> controller -> executor -> simulated venue with all five ON;
(b) each correction's key regression with the other four ON, its own switch ON vs OFF;
(c) all switches off: byte-identical to d42b1a57 (fingerprints generated on d42b1a57 with this harness).

Nothing here is evidence about real-venue depth, queue position or economics.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_stage5_scaled_e2e as E

FLAGS = {
    "RESV": "L5_BTC5M_RESV_GROSS_LOSS_SPLIT",
    "PRESEND": "L5_BTC5M_OPEN_PRESEND_REDECIDE",
    "ADAPTIVE": "L5_BTC5M_ADAPTIVE_OPEN_SIZE",
    "LADDER": "L5_BTC5M_LADDER_RUNG_SCALE",
    "RECOVERY": "L5_BTC5M_RECOVERY_DEADLINE_FROM_PLACEMENT",
}
RECOMPUTE = "L5_BTC5M_STALE_REFUSAL_RECOMPUTE"
ALL_ON = {**{v: "ON" for v in FLAGS.values()}, RECOMPUTE: "ON"}
GOLDEN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures",
                      "btc5m_int5_alloff_golden_d42b1a57.jsonl")

LIM_GROSS, LIM_SIDE, LIM_LOSS, LIM_IMB = D("7.50"), D("4"), D("3"), D("5")


def _set(mp, env):
    for k, v in env.items():
        if v is None:
            mp.delenv(k, raising=False)
        else:
            mp.setenv(k, v)


def _reset():
    if hasattr(WW, "adaptive_reset"):
        WW.adaptive_reset()
    WW.set_size_arm(None)
    WW.SIZE_STATE["open_target"] = None


def test_switch_names_are_the_ones_the_code_reads():
    assert X.RESV_GROSS_LOSS_SPLIT_ENV == FLAGS["RESV"]
    assert X.OPEN_PRESEND_REDECIDE_ENV == FLAGS["PRESEND"]
    assert WW.ADAPTIVE_OPEN_ENV == FLAGS["ADAPTIVE"]
    assert WW.LADDER_RUNG_SCALE_ENV == FLAGS["LADDER"]
    assert X.RECOVERY_DEADLINE_ENV == FLAGS["RECOVERY"]
    assert RUN.STALE_RECOMPUTE_ENV == RECOMPUTE


# ================================================================== (a) combined, all five ON
def _assert_limits(sim, vmin=D("0.01")):
    for s in sim.venue.sent:
        q = D(str(s["qty"]))
        assert q >= vmin and q % D("0.01") == 0, s                      # venue grid / minimum
        assert s["post_only"] is True                                    # maker only on these paths
    inv = sim.ex.inventory(E.M0)
    cu, cd = D(str(inv["UP"]["cost"])), D(str(inv["DOWN"]["cost"]))
    assert cu + cd <= LIM_GROSS and max(cu, cd) <= LIM_SIDE
    assert E.worst_loss(inv) <= LIM_LOSS                                 # unmatched / window loss
    assert abs(D(str(inv["UP"]["qty"])) - D(str(inv["DOWN"]["qty"]))) <= LIM_IMB
    return inv


def _assert_cutoffs(sim):
    cfg = WW.config()
    for p in E.placed(sim):
        assert p["t"] < cfg["complete_until_s"]                          # 295: nothing after
        if p["kind"] in ("OPEN_2S", "ACCUM_2S", "LADDER_RUNG"):
            assert p["t"] < cfg["late_from_s"]                           # 210: no new adds in LATE
    assert cfg["late_from_s"] == D("210") and cfg["complete_until_s"] == D("295")


def _assert_settlement(rep):
    st = rep["settlement"]
    assert st["settled"] is True
    at = st["attribution"]
    pnl = D(str(st["settlement_pnl"]))
    assert D(str(at["matched"]["pnl"])) + D(str(at["unmatched"]["pnl"])) == pnl
    assert D(str(st["redemption_total"])) - D(str(st["cost_total"])) == pnl     # fees 0 in the sim
    return pnl


def _lifecycle(swing):
    from tests import test_l5_btc5m_adaptive_open_e2e as AE
    return AE.lifecycle(swing)


def _rung_spy(mp):
    seen = []
    real = WW.ladder_rung_qtys

    def spy(cl, cfg, env=None):
        r = real(cl, cfg, env)
        seen.append((WW.ADAPTIVE_STATE["q"], r))
        return r
    mp.setattr(WW, "ladder_rung_qtys", spy)
    return seen


@pytest.mark.parametrize("partial", [False, True])
def test_combined_adaptive_expansion_ladder_complements_reversal_settlement(tmp_path, monkeypatch, partial):
    """Adaptive opening below five (4.34 at the 0.74 touch), legs filled (partially in the PartialSim), the
    stranded leg completed, the paired opening expanded toward five, accumulation lots and ladder rungs sized
    from the five-contract target (2.50 lot, 0.60/0.25 rungs), reversals completing the residual, settled."""
    _reset()
    from tests import test_l5_btc5m_adaptive_open_e2e as AE
    seen = _rung_spy(monkeypatch)
    env = {**ALL_ON, WW.OPEN_QTY_STRICT_ENV: "ON", WW.CHEAP_LADDER_ENV: "ON"}
    cls = E.PartialSim if partial else E.Sim
    sim = cls(tmp_path, monkeypatch, _lifecycle(0.22), extra_env=env)
    rep = sim.session.run()
    pl = E.placed(sim)
    first = [p for p in pl if p["t"] == pl[0]["t"]]
    assert {(p["kind"], p["qty"]) for p in first} == {("OPEN_2S", D("4.34"))}     # adaptive, below five
    kinds = [p["kind"] for p in pl]
    assert "COMPLEMENT" in kinds                                                 # complementary purchase
    tr = AE.adaptive_traces(sim)
    assert any(a and isinstance(a.get("expand"), dict) for _, a, _ in tr)       # expansion toward five
    assert {lot for _, _, lot in tr} == {"2.50"}                                 # scaled accumulation lot
    #: ladder rungs from the five-contract target even though the opening was 4.34
    assert seen and all(r == (D("0.60"), D("0.25")) for q, r in seen if q is not None)
    assert all(p["qty"] <= D("0.60") for p in pl if p["kind"] == "LADDER_RUNG")
    if partial:
        rows = sim.ex.orders().values()
        assert any(D("0") < D(str(r["filled_qty"])) < D(str(r["qty"])) for r in rows)
    inv = _assert_limits(sim)
    _assert_cutoffs(sim)
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    if not partial:
        assert up > D("4.34") and dn > D("4.34")                                 # beyond the opening
    _assert_settlement(rep)


@pytest.mark.parametrize("ladder", [False, True])
def test_combined_strand_latches_expansion_and_leaves_bounded_residual(tmp_path, monkeypatch, ladder):
    _reset()
    from tests import test_l5_btc5m_adaptive_open_e2e as AE
    env = {**ALL_ON, WW.OPEN_QTY_STRICT_ENV: "ON"}
    if ladder:
        env[WW.CHEAP_LADDER_ENV] = "ON"
    else:
        monkeypatch.delenv(WW.CHEAP_LADDER_ENV, raising=False)
    sim = E.Sim(tmp_path, monkeypatch, _lifecycle(0.12), extra_env=env)
    rep = sim.session.run()
    tr = AE.adaptive_traces(sim)
    assert any(a and a.get("expand") == "STOPPED_AFTER_STRAND" for _, a, _ in tr)
    inv = _assert_limits(sim)
    _assert_cutoffs(sim)
    resid = abs(D(str(inv["UP"]["qty"])) - D(str(inv["DOWN"]["qty"])))
    if not ladder:
        #: the unpaired expansion fill stays as residual (no forced loss-making completion), as on the
        #: adaptive branch alone; with the cheap ladder on, later rungs/complements may pair it
        assert resid == D("0.35")
    assert resid <= LIM_IMB
    pnl = _assert_settlement(rep)
    assert pnl >= -LIM_LOSS


@pytest.mark.parametrize("path", ["deep", "oscillating"])
def test_combined_full_five_scaled_ladder_reversals(tmp_path, monkeypatch, path):
    """Full five eligible (adaptive inert), scaled 0.60 rungs on both cheap sides, complements pairing them."""
    from tests import test_l5_btc5m_ladder_rung_scale as L
    _reset()
    _set(monkeypatch, ALL_ON)
    sim, rep, rec = L.run(tmp_path, monkeypatch, path, True)
    s = L.summary(sim, rep, rec)
    assert s["rungs"] and D("0.12") < max(p["qty"] for p in s["rungs"]) <= D("0.60")   # limits may clip
    assert {p["side"] for p in s["rungs"]} == {"UP", "DOWN"}                     # reversal of the cheap side
    assert [p for p in s["placed"] if p["kind"] == "COMPLEMENT"]
    L.assert_limits(s)
    _assert_limits(sim)
    _assert_cutoffs(sim)
    _assert_settlement(rep)


@pytest.mark.parametrize("up_bid", ["0.70", "0.85"])
def test_combined_fresh_book_redecide_resizes_adaptively(tmp_path, monkeypatch, up_bid):
    """Presend touch-move: the re-decision on the fresh book (all checks rerun) chooses the adaptive quantity the
    fresh prices admit, on the 0.01 grid, and that is what is sent."""
    from tests import test_l5_btc5m_open_redecide_full_book as FB
    _reset()
    others = {k: v for k, v in ALL_ON.items() if k != FLAGS["PRESEND"]}
    sim, _sc = FB.run5(tmp_path, monkeypatch, presend=[FB.fresh(up_bid)] * 4,
                       extra={**others, WW.CHEAP_LADDER_ENV: "ON"})
    r = FB.rd0(sim)
    assert r["taken"] is True and r["placed"] is True
    q = D(r["rerun"]["size_aware"]["adaptive"]["opened_qty"])
    assert D("0.01") <= q < D("5") and q % D("0.01") == 0
    assert {x for _s, x, _p in FB.first_set(sim)} == {q}
    _assert_limits(sim)


def test_combined_recovery_deadline_from_actual_placement(tmp_path, monkeypatch):
    """deadline = min(placed + 120, ladder_until_s), restart-safe; missing / uncertain fails closed."""
    from tests import test_l5_btc5m_recovery_deadline as R
    _reset()
    _set(monkeypatch, ALL_ON)
    R.test_late_opening_pending_window_and_restart_SIMULATED(tmp_path / "late", monkeypatch)
    R.test_missing_timestamp_hands_over_in_the_step_SIMULATED(tmp_path / "miss", monkeypatch)
    assert D(MH.DEFAULTS["ladder_until_s"]) <= D("295")


def test_combined_replacement_reservation_1025z(tmp_path, monkeypatch):
    """withdraw -> confirm -> reconcile -> resync -> re-read -> re-price, atomic daily loss under the lock."""
    from tests import test_l5_btc5m_resv_1025z_e2e as Q
    _reset()
    _set(monkeypatch, ALL_ON)
    Q.test_1025z_split_on_withdraw_confirm_resync_reprice_submit(tmp_path / "a", monkeypatch)
    Q.test_1025z_fill_raced_the_cancel_is_reconciled_before_resizing(tmp_path / "b", monkeypatch)
    Q.test_1025z_cancel_not_confirmed_never_crosses_and_holds_stay(tmp_path / "c", monkeypatch)
    Q.test_1025z_reprice_on_the_fresh_book_refuses_when_it_moved(tmp_path / "d", monkeypatch)
    Q.test_1025z_atomic_daily_loss_room_refuses_when_a_sibling_took_it(tmp_path / "e", monkeypatch)


# ================================================================== (b) each correction, the other four ON
def _others_on(mp, name):
    _reset()
    _set(mp, {**ALL_ON, FLAGS[name]: None})


def test_effective_RESV(tmp_path, monkeypatch):
    from tests import test_l5_btc5m_resv_1025z_e2e as Q
    _others_on(monkeypatch, "RESV")
    Q.test_1025z_split_on_withdraw_confirm_resync_reprice_submit(tmp_path / "on", monkeypatch)   # cross sent
    _others_on(monkeypatch, "RESV")
    Q.test_1025z_flag_off_d42b_alone_refuses(tmp_path / "off", monkeypatch)                       # refused


def test_effective_PRESEND(tmp_path, monkeypatch):
    from tests import test_l5_btc5m_open_redecide_full_book as FB
    _others_on(monkeypatch, "PRESEND")
    others = {k: v for k, v in ALL_ON.items() if k != FLAGS["PRESEND"]}
    fr = FB.fresh("0.70")
    on, _ = FB.run5(tmp_path / "on", monkeypatch, presend=[fr] * 4, extra=others)
    assert FB.rd0(on).get("taken") is True and FB.rd0(on).get("placed") is True
    off, _ = FB.run5(tmp_path / "off", monkeypatch, flag="", presend=[fr] * 4, extra=others)
    assert not FB.rd0(off).get("taken")
    assert FB.first_set(off) != FB.first_set(on)


def test_effective_ADAPTIVE(tmp_path, monkeypatch):
    from tests import test_l5_btc5m_adaptive_open_e2e as AE
    _others_on(monkeypatch, "ADAPTIVE")
    AE.test_submitted_quantity_equals_the_chosen_adaptive_quantity(tmp_path / "on", monkeypatch)  # 4.34 sent
    _others_on(monkeypatch, "ADAPTIVE")
    AE.test_flag_off_same_path_sends_nothing(tmp_path / "off", monkeypatch)                       # refused


@pytest.mark.parametrize("adaptive_q", [None, D("4.34")])
def test_effective_LADDER_unit(monkeypatch, adaptive_q):
    """At five contracts, and after an ADAPTIVE 4.34 opening, rungs scale from the five-contract target."""
    import json as _j
    from src import l5_btc5m_stage_limits as S
    stage = {S.ENV: _j.dumps(S.STAGES["5"]), S.CAMPAIGN_DOC_ENV: _j.dumps({S.DOC_FIELD: S.STAGES["5"]}),
             "L5_BTC5M_OPEN_QTY": "5"}
    cl, cfg = WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: "ON"}), WW.config({})
    _reset()
    if adaptive_q is not None:
        monkeypatch.setitem(WW.ADAPTIVE_STATE, "q", adaptive_q)
        monkeypatch.setitem(WW.SIZE_STATE, "open_target", adaptive_q)
    on = dict(stage, **{k: v for k, v in ALL_ON.items()})
    off = dict(on)
    off.pop(FLAGS["LADDER"])
    assert WW.ladder_rung_qtys(cl, cfg, on) == (D("0.60"), D("0.25"))
    assert WW.ladder_rung_qtys(cl, cfg, off) == (D("0.12"), D("0.05"))
    if adaptive_q is not None:
        #: consistent with accumulation / replenishment: all scale from scaling_target (5), not 4.34
        assert WW.scaling_target(cfg, on) == D("5") and WW.accum_lot(cfg, on) == cfg["add_qty"] * 5
        no_ad = dict(on)
        no_ad.pop(FLAGS["ADAPTIVE"])
        assert WW.ladder_rung_qtys(cl, cfg, no_ad) == (D("0.52"), D("0.21"))    # x 4.34 without adaptive


@pytest.mark.parametrize("path", ["deep", "oscillating"])
def test_effective_LADDER_lifecycle(tmp_path, monkeypatch, path):
    from tests import test_l5_btc5m_ladder_rung_scale as L
    _others_on(monkeypatch, "LADDER")
    L.test_scaled_accumulates_more_than_unscaled_within_the_same_limits(tmp_path, monkeypatch, path)


def test_effective_RECOVERY(tmp_path, monkeypatch):
    from tests import test_l5_btc5m_recovery_deadline as R
    _others_on(monkeypatch, "RECOVERY")
    #: OFF -> the bare t0 = 0 deadline ("120"); ON -> LEDGER_CREATED_AT
    R.test_root_cause_and_flag_parity_SIMULATED(tmp_path / "p", monkeypatch, "0140z")
    _others_on(monkeypatch, "RECOVERY")
    R.test_late_opening_pending_window_and_restart_SIMULATED(tmp_path / "l", monkeypatch)


# ================================================================== (c) all off: byte-identical to d42b1a57
def _parity_cases():
    return {
        "s5_oscillating": ("5", E.oscillating, "1", E.Sim, {}),
        "s5_one_way": ("5", E.one_way, "0", E.Sim, {}),
        "s5_partial": ("5", E.oscillating, "1", E.PartialSim, {}),
        "s5_ladder_oscillating": ("5", E.oscillating, "1", E.Sim, {"L5_BTC5M_WW_CHEAP_LADDER": "ON"}),
        "s5_strict_flat074": ("5", lambda t: {"bid": D("0.73"), "ask": D("0.75"), "age_s": 0.1}, "1", E.Sim,
                              {"L5_BTC5M_OPEN_QTY_STRICT": "ON"}),
        "s1_oscillating": ("1", E.oscillating, "1", E.Sim, {}),
        "s1_one_way": ("1", E.one_way, "0", E.Sim, {}),
    }


PARITY = ["s5_oscillating", "s5_one_way", "s5_partial", "s5_ladder_oscillating", "s5_strict_flat074",
          "s1_oscillating", "s1_one_way"]


def _fingerprint(tmp_path, mp, case):
    stage, path, px, cls, env = _parity_cases()[case]
    for k in list(ALL_ON):
        mp.delenv(k, raising=False)
    WW.set_size_arm(None)
    WW.SIZE_STATE["open_target"] = None
    kw = {"account_cap": "2.00", "risk_fn": E.room("5.00")} if stage == "1" else {}
    sim = cls(tmp_path, mp, path, stage=stage, settle_px=px, extra_env=env, **kw)
    rep = sim.session.run()
    return E.stage1_fingerprint(sim, rep)


@pytest.mark.skipif(not os.environ.get("L5_DUMP_INT5_GOLDEN"), reason="golden generator only (run on d42b1a57)")
@pytest.mark.parametrize("case", PARITY)
def test_int5_golden_dump(tmp_path, monkeypatch, case):
    fp = _fingerprint(tmp_path, monkeypatch, case)
    with open(os.environ["L5_DUMP_INT5_GOLDEN"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"case": case, "fp": fp}, sort_keys=True) + "\n")


@pytest.mark.parametrize("case", PARITY)
def test_all_off_byte_identical_to_d42b1a57(tmp_path, monkeypatch, case):
    fp = _fingerprint(tmp_path, monkeypatch, case)
    with open(GOLDEN, encoding="utf-8") as fh:
        golden = {d["case"]: d["fp"] for d in map(json.loads, fh)}
    assert json.dumps(json.loads(json.dumps(fp)), sort_keys=True) == json.dumps(golden[case], sort_keys=True)


def test_all_off_stage1_golden_still_pinned(tmp_path, monkeypatch):
    for k in list(ALL_ON):
        monkeypatch.delenv(k, raising=False)
    for case in sorted(E.STAGE1_CASES):
        for risk in ("5.00", "1.50"):
            E.test_stage1_one_contract_behaviour_is_byte_identical(tmp_path / f"{case}{risk}", monkeypatch,
                                                                   case, risk)
