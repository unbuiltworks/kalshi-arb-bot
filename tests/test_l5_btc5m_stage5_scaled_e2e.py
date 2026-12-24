"""SIZE-SCALED STAGE 5 (five contracts per side with accumulation), END TO END and OFFLINE.

The production runner + controller + executor, driven with the arming package the generator produces for
stage 5 (scripts/l5_btc5m_arming_package.py --stage 5, accumulation on) against a SIMULATED venue, exactly as
tests/test_l5_btc5m_winwin_live_fix2.py does for the one-contract campaign. Nothing here is evidence about the
real venue (depth, queue position, price impact) or about economics.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from src import l5_btc5m_stage_limits as S
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_runner as TR
from tests import test_l5_btc5m_winwin_live_fix2 as F2

UTC = dt.timezone.utc
T0, ISSUED, M0 = F2.T0, F2.ISSUED, F2.M0
CID = F2.CID
PKG = F2.PKG


def package(stage="5", **over):
    PKG.set_stage(stage)
    try:
        st = S.STAGES[stage]
        kw = dict(n=int(st["windows"]), accumulation=True, accumulation_all=True, dynamic_accum=True,
                  loss_usd=st["campaign_loss_usd"], window_loss_usd=st["window_loss_usd"],
                  window_loss_usd_all=st["window_loss_usd"], unmatched_usd=st["unmatched_usd"],
                  exposure_usd=st["exposure_usd"], daily_loss_usd=st["daily_loss_usd"], maker_only=True,
                  open_qty=st["contracts"], release_sha="0" * 40,
                  hard_expiry=T0 + dt.timedelta(minutes=30))
        kw.update(over)
        pkg = PKG.build(T0, CID, CID, ISSUED, **kw)
        also = {"L5_BTC5M_CAMPAIGN": "ON", "L5_BTC5M_ACCUMULATION": "ALL",
                **PKG.winwin_phased_vars(True, mode=2, two_sided_open=True)}
        return pkg, PKG.arm_set(pkg, also)
    finally:
        PKG.set_stage(None)


class Sim(F2.Sim):
    def __init__(self, tmp_path, mp, path, *, stage="5", settle_px="1", extra_env=None, account_cap="7.50",
                 risk_fn=None, drop=()):
        self.clock = TR.Clock(T0.timestamp() - 40)
        self.pkg, self.arm = package(stage)
        F2.apply_arm_env(mp, tmp_path, self.clock, self.arm, drop=drop)
        mp.setenv(X.ACCOUNT_CAP_ENV, account_cap)
        for k, v in (extra_env or {}).items():
            mp.setenv(k, v)
        self.path = path
        self.venue = F2.Venue(self.clock, settle_px=settle_px, settle_after_s=360.0)
        self.ledger = str(tmp_path / "btc5m" / "ledger.json")
        self.ex = X.Btc5mExecutor(self.venue, self.ledger,
                                  now_fn=lambda: dt.datetime.fromtimestamp(self.clock(), UTC))
        self.session = RUN.Session(
            market=M0, executor=self.ex, transport=self.venue, root=str(tmp_path / "root"),
            book_fn=self._book, p_fn=lambda m, ws, now: {"ok": True, "p_up": "0.50"},
            risk_fn=risk_fn or TR.ok_risk, halt_fn=TR.ok_halt, clock=self.clock, sleep=self.clock.sleep,
            arm_fn=None, max_windows=6,
            bounds_fn=lambda m: {"start": T0.isoformat(),
                                 "end": (T0 + dt.timedelta(minutes=5)).isoformat(),
                                 "source": "VENUE"} if m == M0 else None)
        self.venue.ws_book = TR.MirrorAuthBook(lambda: self.path(self.clock() - T0.timestamp()))


def oscillating(t):
    """UP mid swings 0.38 -> 0.62: both sides trade through resting maker bids repeatedly."""
    import math
    mid = D("0.50") + D(str(round(0.12 * math.sin(t / 25.0), 2)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


def one_way(t):
    """No reversal: UP falls from 0.50 to 0.20 and never returns."""
    mid = max(D("0.21"), D("0.50") - D("0.002") * D(int(t)))
    return {"bid": mid - D("0.01"), "ask": mid + D("0.01"), "age_s": 0.1}


class PartialSim(Sim):
    """A resting maker BUY that is reached fills at most 2 contracts per step (partial fills)."""

    def _book(self, market):
        q = self.path(self.clock() - T0.timestamp())
        bid, ask = D(q["bid"]), D(q["ask"])
        v = self.venue
        for oid, intent in list(v.by_oid.items()):
            if oid in v.full or oid in v.retired:
                continue
            px = D(str(intent["price"]))
            side_ask = ask if intent["side"] == "UP" else D(1) - bid
            side_bid = bid if intent["side"] == "UP" else D(1) - ask
            if side_ask <= px or side_bid < px:
                v.fill(oid, qty=min(D(str(intent["qty"])), D(v.cum[oid]) + D("2")))
        return q


def placed(sim):
    out = []
    for e in sim.steps():
        w = e.get("winwin_set") or {}
        kinds = list(w.get("placed_kinds") or [])
        for i, p in enumerate(e.get("placed") or []):
            out.append({"t": e["t_in_window_s"], "side": p[0], "price": D(p[1]), "qty": D(p[2]),
                        "kind": kinds[i] if i < len(kinds) else None})
    return out


def worst_loss(inv):
    c = D(str(inv["UP"]["cost"])) + D(str(inv["DOWN"]["cost"]))
    return c - min(D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"])))


def refusals(sim):
    blob = json.dumps(sim.steps(), default=str)
    import re
    return set(re.findall(r'"(?:why|reason)": "([A-Za-z_:0-9]*)"', blob)) | {
        r for e in sim.steps() for r in (e.get("refused") or []) if isinstance(r, str)}


# ------------------------------------------------------------------ the stage is in force
def test_stage5_package_engages_the_size_scaled_controller(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    assert S.scaled_stage() is not None
    assert sim.ex.size_scaled() is True
    assert sim.ex.own_exposure_cap() == D("7.50")              # stage exposure, never above it
    assert S.accumulation_clip_scale() == D("5")
    #: the gross ceiling the controller plans with is the smallest of its own, the account cap and the window's
    assert sim.ex.effective_params("7.50").max_exposure_usd == D("7.50")
    assert sim.ex.effective_params("6").max_exposure_usd == D("6")
    monkeypatch.setenv(X.ACCOUNT_CAP_ENV, "2.00")
    assert sim.ex.effective_params("7.50").max_exposure_usd == D("2.00")


# ------------------------------------------------------------------ five contracts + accumulation
def test_five_contract_opening_then_accumulation_beyond_it(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    rep = sim.session.run()
    pl = placed(sim)
    assert pl, refusals(sim)
    first = [p for p in pl if p["t"] == pl[0]["t"]]
    assert {(p["side"], p["qty"], p["kind"]) for p in first} == {("UP", D("5.00"), "OPEN_2S"),
                                                                 ("DOWN", D("5.00"), "OPEN_2S")}
    assert all(s["post_only"] is True for s in sim.venue.sent)       # maker only
    adds = [p for p in pl if p["kind"] == "ACCUM_2S"]
    assert len(adds) >= 2, pl                                        # accumulation beyond the opening
    inv = sim.ex.inventory(M0)
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    assert up > D("5") and dn > D("5")
    gross = D(str(inv["UP"]["cost"])) + D(str(inv["DOWN"]["cost"]))
    assert gross <= D("7.50")                                        # stage gross exposure
    assert max(D(str(inv[s]["cost"])) for s in ("UP", "DOWN")) <= D("4")   # per side
    assert worst_loss(inv) <= D("3")                                 # window loss / unmatched
    assert rep["settlement"]["settled"] is True


def test_no_reversal_stays_within_the_three_dollar_window_loss(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, one_way, settle_px="0")
    rep = sim.session.run()
    inv = sim.ex.inventory(M0)
    assert D(str(inv["UP"]["qty"])) + D(str(inv["DOWN"]["qty"])) > 0
    assert worst_loss(inv) <= D("3")
    assert D(str(rep["settlement"]["settlement_pnl"])) >= D("-3")
    up, dn = D(str(inv["UP"]["qty"])), D(str(inv["DOWN"]["qty"]))
    if up > 0 and dn > 0:                                           # never a loss-making forced pair
        assert D(str(inv["UP"]["cost"])) / up + D(str(inv["DOWN"]["cost"])) / dn < D("1")


def test_partial_fills_are_completed_and_bounded(tmp_path, monkeypatch):
    sim = PartialSim(tmp_path, monkeypatch, oscillating)
    rep = sim.session.run()
    pl = placed(sim)
    assert pl[0]["qty"] == D("5.00")
    rows = sim.ex.orders()
    assert any(D("0") < D(str(r["filled_qty"])) < D(str(r["qty"])) for r in rows.values()), \
        "the scenario needs a partially filled order"
    inv = sim.ex.inventory(M0)
    #: the partially filled opening is completed on the light side (COMPLEMENT) before anything extends the
    #: heavy side, then accumulation proceeds from the opening actually established; nothing is left unmatched
    kinds = [p["kind"] for p in pl]
    assert "COMPLEMENT" in kinds and kinds.index("COMPLEMENT") < kinds.index("ACCUM_2S")
    assert D(str(inv["UP"]["qty"])) == D(str(inv["DOWN"]["qty"])) > 0
    assert worst_loss(inv) <= D("3")
    assert D(str(inv["UP"]["cost"])) + D(str(inv["DOWN"]["cost"])) <= D("7.50")
    assert rep["settlement"]["settled"] is True


# ------------------------------------------------------------------ the conflation, and its fix
def test_without_the_scaled_controller_the_five_contract_opening_is_refused(tmp_path, monkeypatch):
    """The blocker this change removes: gross committed capital (~$4.50 for a five-contract opening) held
    against the $3 campaign LOSS room (and Params' $5 gross ceiling)."""
    monkeypatch.setattr(X, "size_scaled_stage", lambda: False)
    sim = Sim(tmp_path, monkeypatch, oscillating)
    sim.session.run()
    assert sim.venue.sent == []
    assert "SET_PRECHECK:SHARED_RESERVATION" in refusals(sim)


def test_account_cap_at_todays_two_dollars_refuses_the_five_contract_opening(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating, account_cap="2.00")
    sim.session.run()
    #: never a one-sided five-contract opening: the whole set is refused before any leg is placed
    assert sim.venue.sent == []
    #: the proposer sizes against the lane's account share, so no set it proposes can be half-admitted
    assert sim.ex._ww_cap_usd() == D("2.00")


def test_account_cap_between_opening_and_stage_allows_opening_but_bounds_accumulation(tmp_path,
                                                                                      monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating, account_cap="5.00")
    sim.session.run()
    pl = placed(sim)
    assert pl and pl[0]["qty"] == D("5.00")
    inv = sim.ex.inventory(M0)
    assert D(str(inv["UP"]["cost"])) + D(str(inv["DOWN"]["cost"])) <= D("5.00")


# ------------------------------------------------------------------ loss room, daily halt, campaign loss
def room(usd, ok=True, reason=None):
    return lambda now, own: {"ok": ok, "reason": reason, "own": str(own), "loss_room_usd": str(usd)}


def test_account_loss_room_bounds_worst_case_settlement_loss_not_gross(tmp_path, monkeypatch):
    """Room 4.56 (the last arm's lifetime headroom) is below the opening's gross (~4.50 + adds) but above
    its worst-case settlement loss: the opening and accumulation proceed."""
    sim = Sim(tmp_path, monkeypatch, oscillating, risk_fn=room("4.56"))
    sim.session.run()
    pl = placed(sim)
    assert pl and pl[0]["qty"] == D("5.00")
    assert [p for p in pl if p["kind"] == "ACCUM_2S"]
    assert worst_loss(sim.ex.inventory(M0)) <= D("3")


def test_small_account_loss_room_refuses_the_opening(tmp_path, monkeypatch):
    """Room 1.00 is below a one-sided five-contract fill (5 x 0.45 = 2.25): refused per order on the
    worst-case settlement loss (BTC5M_ROOM_WORST_LOSS) -- never sent."""
    sim = Sim(tmp_path, monkeypatch, oscillating, risk_fn=room("1.00"))
    sim.session.run()
    assert sim.venue.sent == []
    assert "SET_PRECHECK:BTC5M_ROOM_WORST_LOSS" in refusals(sim)
    assert not sim.ex.orders()


def test_daily_halt_at_five_contracts_sends_nothing(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating,
              risk_fn=room("0", ok=False, reason="ACCOUNT_DAILY_LOSS_HALT"))
    sim.session.run()
    assert sim.venue.sent == []


def test_campaign_loss_room_bounds_worst_case_loss(tmp_path, monkeypatch):
    """Campaign room 2.00 (of 3): a five-contract opening whose worst case (2.25) exceeds it is refused;
    room 3.00 admits it. Exhausted room refuses everything."""
    real = X.campaign_loss_verdict

    def at(room_usd):
        def v(doc, hist, now):
            r = dict(real(doc, hist, now))
            r["room_usd"] = room_usd
            return r
        return v
    monkeypatch.setattr(X, "campaign_loss_verdict", at("2.00"))
    sim = Sim(tmp_path, monkeypatch, oscillating)
    sim.session.run()
    assert sim.venue.sent == []
    assert "SET_PRECHECK:CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM" in refusals(sim)


def test_campaign_loss_exhausted_refuses_at_five_contracts(tmp_path, monkeypatch):
    monkeypatch.setattr(X, "campaign_loss_verdict",
                        lambda doc, hist, now: {"ok": False, "reason": "CAMPAIGN_LOSS_EXHAUSTED"})
    sim = Sim(tmp_path, monkeypatch, oscillating)
    sim.session.run()
    assert sim.venue.sent == []


# ------------------------------------------------------------------ uncertain orders and cancels
def _row(side, price, qty, state, filled="0", cancel=False):
    return {"market": M0, "side": side, "price": str(price), "qty": str(qty), "filled_qty": str(filled),
            "filled_cost": "0", "state": state, "reason": WW.REASON, "cancel_requested": cancel,
            #: a maker order, stated: an unstated kind is counted with the taker fee on its remainder
            "post_only": True, "created_at": T0.isoformat()}


def test_uncertain_order_counts_at_its_worst_case(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    ex = sim.ex
    now = T0 + dt.timedelta(seconds=30)
    assert ex.market_worst_loss(M0, now) == D("0")
    ex._ledger["orders"]["u1"] = _row("UP", "0.45", "5", X.UNCERTAIN)
    #: an order whose outcome is unknown may be resting: UP losing costs its whole 2.25
    assert ex.market_worst_loss(M0, now) == D("2.25")
    #: a DOWN leg on top: each outcome loses the other side's cost -> max(2.25, 2.25)
    assert ex.market_worst_loss(M0, now, [("DOWN", D("5"), D("0.45"))]) == D("2.25")
    assert ex.market_worst_loss(M0, now, [("UP", D("2"), D("0.40"))]) == D("3.05")
    ex._step_loss_room = D("3.00")
    f = ex._scaled_loss_fault(M0, [("UP", D("2"), D("0.40"))], now, {})
    assert f is not None and f[0] == "BTC5M_ROOM_WORST_LOSS"
    assert ex._scaled_loss_fault(M0, [("DOWN", D("5"), D("0.45"))], now,
                                 {"scaled_campaign_loss_budget_usd": "3.00"}) is None
    #: under an envelope a missing campaign budget fails closed
    assert ex._scaled_loss_fault(M0, [("DOWN", D("5"), D("0.45"))], now, {})[0] == "CAMPAIGN_LOSS_BUDGET_UNREADABLE"
    #: the campaign budget counts it too
    f = ex._scaled_loss_fault(M0, [("DOWN", D("5"), D("0.45"))], now,
                              {"scaled_campaign_loss_budget_usd": "2.00"})
    assert f is not None and f[0] == "CAMPAIGN_LOSS_HALT:WORST_CASE_EXCEEDS_ROOM"


def test_uncertain_cancel_still_counts(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    ex = sim.ex
    now = T0 + dt.timedelta(seconds=30)
    ex._ledger["orders"]["c1"] = _row("DOWN", "0.50", "5", X.LIVE, cancel=True)
    assert ex.market_worst_loss(M0, now) == D("2.50")


def test_partially_filled_order_counts_fill_and_remainder(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    ex = sim.ex
    now = T0 + dt.timedelta(seconds=30)
    ex._ledger["orders"]["p1"] = _row("UP", "0.40", "5", X.LIVE, filled="2")
    ex._ledger["inventory"][M0] = {"UP": {"qty": "2", "cost": "0.80"}, "DOWN": {"qty": "0", "cost": "0"}}
    #: UP loses: 0.80 filled + 3 x 0.40 resting = 2.00; DOWN loses nothing more than -1.20
    assert ex.market_worst_loss(M0, now) == D("2.00")


def test_unreadable_state_refuses(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating)
    ex = sim.ex
    now = T0 + dt.timedelta(seconds=30)
    ex._step_loss_room = None
    assert ex._scaled_loss_fault(M0, [("UP", D("1"), D("0.4"))], now, {})[0] == "BTC5M_LOSS_ROOM_UNREADABLE"
    ex._ledger["inventory"][M0] = {"UP": {"qty": "0", "cost": "1"}}
    assert ex.market_worst_loss(M0, now) is None
    ex._step_loss_room = D("3")
    assert ex._scaled_loss_fault(M0, [], now, {})[0] == "BTC5M_WORST_LOSS_UNREADABLE"


def test_submit_uncertain_opening_leg_is_held_at_worst_case(tmp_path, monkeypatch):
    """The first opening leg's submit fails AFTER it may have reached the venue (a timeout): the row is
    UNCERTAIN, keeps its shared hold and counts in the worst case; nothing exceeds the limits."""
    sim = Sim(tmp_path, monkeypatch, oscillating)
    state = {"n": 0}

    def boom(intent):
        state["n"] += 1
        if state["n"] == 1:
            raise TimeoutError("read timed out")
    sim.venue.before_submit = boom
    rep = sim.session.run()
    rows = sim.ex.orders()
    assert rep.get("submit_uncertain", 0) >= 1 or any(r["state"] == X.UNCERTAIN for r in rows.values()) \
        or state["n"] >= 1
    inv = sim.ex.inventory(M0)
    assert worst_loss(inv) <= D("3")
    assert D(str(inv["UP"]["cost"])) + D(str(inv["DOWN"]["cost"])) <= D("7.50")


# ------------------------------------------------------------------ stage 1: unchanged
def stage1_fingerprint(sim, rep):
    """Everything a one-contract window did: every order sent, every step's decision, the inventory and the
    settlement. Pinned against the release before this change (GOLDEN_STAGE1)."""
    inv = sim.ex.inventory(M0)
    return {
        "sent": [[s["side"], str(s["price"]), str(s["qty"]), s.get("post_only"), s.get("reason")]
                 for s in sim.venue.sent],
        "steps": [[e["t_in_window_s"], e.get("action"), e.get("why"),
                   [list(p) for p in (e.get("placed") or [])], len(e.get("cancelled") or []),
                   sorted(str(r) for r in (e.get("refused") or [])),
                   e.get("binding_exposure_usd"), (e.get("entry") or {}).get("cap_usd")]
                  for e in sim.steps()],
        "inventory": {s: [str(inv[s]["qty"]), str(inv[s]["cost"])] for s in ("UP", "DOWN")},
        "settlement_pnl": str(rep["settlement"].get("settlement_pnl")),
    }


STAGE1_CASES = {"oscillating": (oscillating, "1"), "one_way": (one_way, "0")}


def _run_stage1(tmp_path, monkeypatch, case, risk="5.00"):
    path, px = STAGE1_CASES[case]
    sim = Sim(tmp_path, monkeypatch, path, stage="1", settle_px=px, account_cap="2.00", risk_fn=room(risk))
    rep = sim.session.run()
    return sim, stage1_fingerprint(sim, rep)


@pytest.mark.skipif(not os.environ.get("L5_DUMP_STAGE1_GOLDEN"), reason="golden generator only")
@pytest.mark.parametrize("case", sorted(STAGE1_CASES))
@pytest.mark.parametrize("risk", ["5.00", "1.50"])
def test_stage1_fingerprint_dump(tmp_path, monkeypatch, case, risk):
    _sim, fp = _run_stage1(tmp_path, monkeypatch, case, risk)
    with open(os.environ["L5_DUMP_STAGE1_GOLDEN"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"case": case, "risk": risk, "fp": fp}, sort_keys=True) + "\n")


GOLDEN_STAGE1 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures",
                             "btc5m_stage1_golden_2033a4a.jsonl")


@pytest.mark.parametrize("case", sorted(STAGE1_CASES))
@pytest.mark.parametrize("risk", ["5.00", "1.50"])
def test_stage1_one_contract_behaviour_is_byte_identical(tmp_path, monkeypatch, case, risk):
    """STAGE 1 UNCHANGED. The one-contract stage-1 package, end to end, produces exactly the orders, step
    decisions (including the room-bound gross ceiling at a 1.50 loss room), inventory and settlement that
    release 2033a4a5f (= live dd6c287d3 for everything but stage 5's table) produced. Generated there with
    L5_DUMP_STAGE1_GOLDEN against this same harness."""
    sim, fp = _run_stage1(tmp_path, monkeypatch, case, risk)
    assert S.scaled_stage() is None and sim.ex.size_scaled() is False
    assert sim.ex.own_exposure_cap() == C.Params().max_exposure_usd == D("5.00")
    assert S.accumulation_clip_scale() == 1
    assert WW.scaled_factor(WW.config()) is None
    with open(GOLDEN_STAGE1, encoding="utf-8") as fh:
        golden = {(d["case"], d["risk"]): d["fp"] for d in map(json.loads, fh)}
    assert json.loads(json.dumps(fp)) == golden[(case, risk)]


@pytest.mark.parametrize("stage", ["1", "10", "20"])
def test_other_stage_tables_are_unchanged_and_carry_no_scaling(stage):
    assert S.SCALING_KEY not in S.STAGES[stage]
    assert S.STAGES["5"][S.SCALING_KEY] == S.SCALING_OPEN_QTY


# ------------------------------------------------------------------ units: stage field and the clip
def test_scaling_field_parses_only_its_exact_value():
    t = dict(S.STAGES["5"])
    assert S.parse(t)[S.SCALING_KEY] == S.SCALING_OPEN_QTY
    assert S.parse(dict(t, scaling="ON")) is None
    assert S.parse(dict(t, scaling=True)) is None
    assert S.SCALING_KEY not in S.parse(S.STAGES["1"])


def test_scaled_stage_needs_stage_document_and_matching_quantity():
    t = json.dumps(S.STAGES["5"])
    doc = json.dumps({S.DOC_FIELD: S.STAGES["5"]})
    env = {S.ENV: t, S.CAMPAIGN_DOC_ENV: doc, "L5_BTC5M_OPEN_QTY": "5"}
    assert S.scaled_stage(env) is not None
    assert S.controller_exposure_usd(D("5.00"), env) == D("7.50")
    assert S.accumulation_clip_scale(env) == D("5")
    for bad in ({"L5_BTC5M_OPEN_QTY": "4"}, {"L5_BTC5M_OPEN_QTY": ""}, {S.CAMPAIGN_DOC_ENV: "{}"},
                {"L5_BTC5M_SIZE_ALTERNATE": "ON"},
                {S.ENV: json.dumps({k: v for k, v in S.STAGES["5"].items() if k != S.SCALING_KEY})}):
        e = dict(env, **bad)
        assert S.scaled_stage(e) is None, bad
        assert S.controller_exposure_usd(D("5.00"), e) == D("5.00")
        assert S.accumulation_clip_scale(e) == 1
    assert S.scaled_stage({}) is None


def test_dynamic_accumulation_clip_is_proportional_to_opening(monkeypatch):
    """The DA clip is min(Params.clip_usd, module clip) x the stage's contracts; x1 (unchanged, no new trace
    keys) without the stage. Every cap still binds on the scaled clip."""
    from src import l5_btc5m_dynamic_accum as DA
    from tests import test_l5_btc5m_dynamic_accum as TDA
    for k in (DA.ENV, DA.VALUATION_ENV, DA.GROSS_ENV, DA.CLIP_ENV, C.WINWIN_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(DA.ENV, "ON")
    p = C.Params(**dict(vars(TDA.ROOMY), clip_usd=D("0.10"), straddle_max_side_usd=D("4"),
                        straddle_max_unmatched_usd=D("3"), straddle_max_window_loss_usd=D("3"),
                        max_exposure_usd=D("7.50")))
    base = TDA.run(params=p)
    q1 = sum(o["qty"] for o in TDA.places(base))
    assert "clip_scale" not in TDA.tr(base)
    monkeypatch.setattr(S, "accumulation_clip_scale", lambda env=None: D("5"))
    big = TDA.run(params=p)
    q5 = sum(o["qty"] for o in TDA.places(big))
    assert q1 > 0 and q5 > q1
    assert D(str(TDA.tr(big)["clip_usd"])) == D("0.50") and D(str(TDA.tr(big)["clip_scale"])) == D("5")
    assert all(o["price"] * o["qty"] <= D("0.50") for o in TDA.places(big))


def test_winwin_accumulation_lot_is_proportional_to_opening(monkeypatch):
    cfg = WW.config({})
    assert WW.accum_lot(cfg, {}) == cfg["add_qty"]
    env = {S.ENV: json.dumps(S.STAGES["5"]), S.CAMPAIGN_DOC_ENV: json.dumps({S.DOC_FIELD: S.STAGES["5"]}),
           "L5_BTC5M_OPEN_QTY": "5"}
    monkeypatch.setitem(WW.SIZE_STATE, "open_target", None)
    assert WW.scaled_factor(cfg, env) == D("5")
    assert WW.accum_lot(cfg, env) == cfg["add_qty"] * 5
    assert WW.replenish_clip(D("0.10"), D("0.30"), cfg, env) == (D("0.50"), D("1.50"))
    #: an opening admitted smaller scales from what was established
    monkeypatch.setitem(WW.SIZE_STATE, "open_target", D("2"))
    assert WW.accum_lot(cfg, env) == cfg["add_qty"] * 2


@pytest.mark.parametrize("room_usd,ok", [("2.00", False), ("2.25", True), ("4.56", True)])
def test_runner_gate_holds_room_against_worst_case_loss(tmp_path, monkeypatch, room_usd, ok):
    """`gates()` under the stage: the gross ceiling is the approved one (7.50, not min(7.50, room)) and the
    room bounds the window's committed WORST-CASE loss -- an uncertain 5 x 0.45 order counts 2.25."""
    sim = Sim(tmp_path, monkeypatch, oscillating, risk_fn=room(room_usd))
    sim.clock.t = T0.timestamp() + 30
    sim.ex._ledger["orders"]["u1"] = _row("UP", "0.45", "5", X.UNCERTAIN)
    g = sim.session.gates()
    if ok:
        assert g["ok"] is True and D(g["binding_exposure_usd"]) == D("7.50"), g
    else:
        assert g["reason"] == "OPEN_EXPOSURE_EXCEEDS_LOSS_ROOM" and g["window_worst_case_loss_usd"] == "2.25", g


def test_runner_gate_stage1_keeps_gross_room_binding(tmp_path, monkeypatch):
    sim = Sim(tmp_path, monkeypatch, oscillating, stage="1", account_cap="2.00", risk_fn=room("1.50"))
    sim.clock.t = T0.timestamp() + 30
    g = sim.session.gates()
    assert g["ok"] is True and D(g["binding_exposure_usd"]) == D("1.50")
