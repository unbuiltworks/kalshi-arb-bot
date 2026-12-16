"""INTEGRATED CANDIDATE under the DEPLOYED production behavioural configuration.

The production runner + executor + the REAL Win-Win seed proposer (`WW.propose_set` through `_winwin_set_step`;
nothing here replaces the proposer unless a test says SYNTHETIC) over the simulated venue, with:

  PROD  the behavioural keys of the deployed lane that the repository's reference environment does not already
        carry (cheap ladder, lot complement ceiling 0.98, completion payoff ACCUMULATION, opening taker recovery
        cap 1.15 / $0.08 / wait 30 s / move 20 ticks / venue fee rounding, retain budget). Campaign ids, nonces,
        approval documents, allowlists and hashes are the test package's synthetic ones.
  LATS  the latency switches of the integrated release.
  CAND  the opening-candidate switches (patient wait as a parameter, proposed 30 s).

Offline, SIMULATED, exact clock, zero request time: mechanism evidence only -- never venue, latency, fill or
profit evidence.
"""
from __future__ import annotations

import datetime as dt
import functools
import json
import os
from decimal import Decimal as D

import pytest

from src import l5_btc5m_c6_timing as LAT
from src import l5_btc5m_dynamic_inventory as DI
from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_order_stream as OS
from src import l5_btc5m_runner as RUN
from src import pmus_auth as PA
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_open_candidate as OC
from tests import test_l5_btc5m_runner as TR
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as W

UP, DOWN = "UP", "DOWN"
UTC = dt.timezone.utc
FX = json.load(open(os.path.join(os.path.dirname(__file__), "..", "analysis", "l5", "btc5m", "integrated",
                                 "prod_parity_golden.json")))
#: the deployed behavioural keys (configuration only)
PROD = dict(FX["prod_behavioural_env"])
LATS = {LAT.EVENT_LOOP_ENV: "ON", OS.STREAM_ENV: "ON", X.SIMUL_OPEN_ENV: "ON", RUN.NEXT_WINDOW_PREP_ENV: "ON",
        RUN.PREPARED_PREFLIGHT_ENV: "ON", LAT.MEASURE_ENV: "ON", PA.KEEPALIVE_ENV: "ON"}
WAIT, MOVE, FAST, ATTR = OC.WAIT, OC.MOVE, OC.FAST, OC.ATTR
CAND = {WAIT: "30", MOVE: "ON", FAST: "ON", ATTR: "ON"}
ALL = dict(LATS, **CAND)
FLAT = OC.FLAT_AFTER                     # 0.48/0.50, then 0.51/0.53 from 7.4 s
_N = [0]

class Crash(BaseException):
    pass

def prod_run(tmp_path, mp, rows, env=None, *, fill_at=(), cancel_lag=0, restart_at=(), setup=None):
    _N[0] += 1
    name = "integ%d" % _N[0]
    with mp.context() as m:
        m.setattr(F.PKG, "build", functools.partial(W._BUILD, maker_hybrid=True, mh_fallback=True))
        m.setattr(TR, "Clock", OC.ExactClock)
        m.setitem(P.FX["incidents"], name, {"steps": [[t, b, a, 0.5, t] for t, b, a in rows], "fills": []})
        e = {MH.ENV: "", MH.FALLBACK_ENV: ""}
        e.update(PROD)
        e.update(env or {})
        for k in OC.NEW:
            if k not in e:
                m.delenv(k, raising=False)
        sim = P.IncidentSim(tmp_path / name, m, name, e)
        sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
        v = sim.venue
        if cancel_lag:
            rc = v.cancel
            def cancel(oid, market_slug=None):
                out = rc(oid, market_slug)
                if v.by_oid[oid].get("post_only") is True:
                    v.lag[oid] = cancel_lag
                return out
            v.cancel = cancel
        sim.filled = []
        def mk(fside, qty, hints):
            def fill():
                for oid, it in v.by_oid.items():
                    if it["side"] == fside and oid not in v.retired and oid not in v.full \
                            and it.get("post_only") is True:
                        v.fill(oid, qty)
                        sim.filled.append((round(sim._t(), 3), fside, str(it["price"]), oid))
                        for _ in range(hints):
                            sim.session.note_order_event(oid, "FILL")
                        return
            return fill
        for item in fill_at:
            ft, fside = item[0], item[1]
            qty = item[2] if len(item) > 2 else None
            hints = item[3] if len(item) > 3 else 1
            sim.clock.at.append((ft, mk(fside, None if qty is None else D(qty), hints)))
        sim.live_max, sim.side_live_max, sim.open_dupes, sim.resv_short = [0], [0], [], 0
        sim.unconfirmed_cross = []
        rs = v.submit
        def submit(intent):
            #: BEFORE the venue accepts it: what is already live
            live0 = [v.by_oid[o] for o in v.by_oid if o not in v.full and o not in v.retired]
            inv = sim.ex.inventory(F.M0)
            if min(inv[UP]["qty"], inv[DOWN]["qty"]) == 0 and intent.get("post_only") is True:
                #: OPENING PHASE (one side still empty): a maker order for a side that already has a live one
                sim.open_dupes += [o for o in live0 if o["side"] == intent["side"]]
            if intent.get("post_only") is not True:
                #: A TAKER: any maker order of that side the venue would still show OPEN (never cancelled, or
                #: cancelled but not yet confirmed terminal by the venue) = a cross before confirmation
                sim.unconfirmed_cross += [o for o in v.by_oid if o not in v.full
                                          and v.by_oid[o]["side"] == intent["side"]
                                          and (o not in v.retired or v.lag[o] > 0)]
            ack = rs(intent)
            live = [v.by_oid[o]["side"] for o in v.by_oid if o not in v.full and o not in v.retired]
            sim.live_max[0] = max(sim.live_max[0], len(live))
            sim.side_live_max[0] = max(sim.side_live_max[0], live.count(UP), live.count(DOWN))
            #: every live order is covered by a reservation hold taken BEFORE its POST
            sim.resv_short += int(X.RESV.aggregate()["holds"] < len(live))
            return ack
        v.submit = submit
        if setup:
            setup(sim)
        sim.all_events = []
        def crash():
            raise Crash()
        for t in restart_at:
            sim.clock.at.append((t, crash))
        while True:
            try:
                sim.session.run()
                break
            except Crash:
                sim.all_events += list(sim.session.events)
                old = sim.session
                sim.ex = X.Btc5mExecutor(v, sim.ledger, now_fn=lambda: dt.datetime.fromtimestamp(sim.clock(), UTC))
                sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
                sim.session = RUN.Session(
                    market=F.M0, executor=sim.ex, transport=v, root=str(tmp_path / name / "root"),
                    book_fn=sim._book, p_fn=old.p_fn, risk_fn=TR.ok_risk, halt_fn=TR.ok_halt,
                    clock=sim.clock, sleep=sim.clock.sleep, arm_fn=None, max_windows=24,
                    bounds_fn=lambda mk_: {"start": F.T0.isoformat(),
                                          "end": (F.T0 + dt.timedelta(minutes=5)).isoformat(),
                                          "source": "VENUE"} if mk_ == F.M0 else None)
        sim.all_events += list(sim.session.events)
        sim.inv = sim.ex.inventory(F.M0)
        return sim

@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)


from src import l5_btc5m_order_stream as OS
from src import pmus_auth as PA
LATS = {LAT.EVENT_LOOP_ENV: "ON", OS.STREAM_ENV: "ON", X.SIMUL_OPEN_ENV: "ON", RUN.NEXT_WINDOW_PREP_ENV: "ON",
        RUN.PREPARED_PREFLIGHT_ENV: "ON", LAT.MEASURE_ENV: "ON", PA.KEEPALIVE_ENV: "ON"}
CAND = {OC.WAIT: "30", OC.MOVE: "ON", OC.FAST: "ON", OC.ATTR: "ON"}
ALL = dict(LATS, **CAND)

def show(sim, tag):
    print("\n==", tag)
    for e in sim.ev: print(e)
    print(sim.filled)
    print(OC.fb_outcomes(sim)[:10])
    print(sim.inv, sim.live_max, sim.side_live_max, len(W.takers(sim)))
    print("kept", [(s["t_in_window_s"]) for s in sim.steps() if s.get("open_patient_kept")])



def steps(sim):
    return [e for e in sim.all_events if e["kind"] == "L5_BTC5M_STEP"]


def fb(sim):
    return [(s["t_in_window_s"], f) for s in steps(sim)
            for f in [(s.get("maker_hybrid") or {}).get("fallback")] if f]


def outcomes(sim):
    return [(t, f["outcome"]) for t, f in fb(sim) if f.get("outcome") not in ("NO_OPENING", "FLAT")]


def kept(sim):
    return [(s["t_in_window_s"], k) for s in steps(sim) for k in s.get("open_patient_kept") or ()]


def makers(sim, side, before=None):
    return [e for e in sim.ev if e[2] == side and (e[0] == "CANCEL" or e[5] is True)
            and (before is None or e[1] < before)]


def qty(sim, side):
    return D(str(sim.inv[side]["qty"]))


def invariants(sim, takers=1):
    """What must hold in EVERY scenario."""
    assert sim.live_max[0] <= 2 == sim.ex.max_live_orders        # the live-order bound
    assert sim.open_dupes == []                                  # never two live orders for one opening leg
    assert len(W.takers(sim)) <= takers <= 1                     # never more than one taker
    assert sim.resv_short == 0                                   # reservation taken before every POST
    assert sim.unconfirmed_cross == []                           # taker only after the venue-confirmed cancel
    for tk in W.takers(sim):
        assert tk["reason"] == X.TAKER_OPEN_COMPLETE_REASON
    #: no overfill: neither side holds more than the opening size plus what its accumulation makers bought
    sent = {s_: sum(D(str(o["qty"])) for o in sim.venue.sent if o["side"] == s_) for s_ in (UP, DOWN)}
    for s_ in (UP, DOWN):
        assert qty(sim, s_) <= sent[s_]
    assert sim.ex.live_orders() == {}                            # the window ended with nothing resting
    assert sim.ex.sync_reservation()["ok"] is True
    assert X.RESV.aggregate()["holds"] == 0


def taker_terms(sim):
    (t, f), = [(t, f) for t, f in fb(sim) if f.get("outcome") == "FILLED"]
    assert f["plan"]["pair_cap"] == "1.15" and f["plan"]["max_open_loss_usd"] == "0.08"
    #: (confirmed in an earlier step when the venue was slow: then this step's exact-id read did it)
    assert set(f.get("light_cancel", {"-": "CONFIRMED_TERMINAL"}).values()) == {"CONFIRMED_TERMINAL"}
    assert sim.unconfirmed_cross == []
    assert OC.pair_all_in(sim) <= D("1.15")
    loss = sum(D(str(sim.inv[s_]["cost"])) for s_ in (UP, DOWN)) - qty(sim, UP)
    assert loss <= D("0.08")
    return t, f


# ====================================================================
# 0. the fixture IS the deployed configuration's behaviour
# ====================================================================
class TestProdParityWithTheDeployedBase:
    """Every candidate switch unset, production configuration: the order events equal those RECORDED FROM THE
    DEPLOYED BASE COMMIT (fixture `base_sha`) on the same inputs."""

    def run(self, tmp_path, mp, name, extra=None):
        with mp.context() as m:
            m.setattr(F.PKG, "build", functools.partial(W._BUILD, maker_hybrid=True, mh_fallback=True))
            sh = FX["shapes"][name]
            if sh is not None:
                m.setitem(P.FX["incidents"], name, {"steps": [[t, b, a, 0.5, t] for t, b, a in sh["rows"]],
                                                    "fills": sh["fills"]})
            e = {MH.ENV: "", MH.FALLBACK_ENV: ""}
            e.update(PROD)
            e.update(extra or {})
            for k in OC.NEW:
                if k not in e:
                    m.delenv(k, raising=False)
            _N[0] += 1
            sim = P.IncidentSim(tmp_path / ("%s_%d" % (name, _N[0])), m, name, e)
            sim.ex._ev_waiver_fn = lambda **k: {"ok": True}
            sim.session.run()
            return sim

    def test_the_fixture_names_the_deployed_commit(self):
        assert FX["base_sha"] == "c7559a1258779a7dfb8e33b33f5047bb115f9be9"
        assert PROD["L5_BTC5M_WW_OPEN_TAKER_PAIR_CAP"] == "1.15"
        assert PROD["L5_BTC5M_WW_OPEN_TAKER_MAX_LOSS_USD"] == "0.08"
        assert PROD["L5_BTC5M_WW_OPEN_TAKER_WAIT_S"] == "30"
        assert PROD["L5_BTC5M_WW_OPEN_TAKER_MOVE_TICKS"] == "20"
        assert PROD["L5_BTC5M_WW_LOT_COMPLEMENT_CEILING"] == "0.98"
        assert PROD["L5_BTC5M_WW_COMPLETION_PAYOFF"] == "ACCUMULATION"
        #: nothing identifying: no campaign id, nonce, approval, allowlist or hash
        assert not [k for k in PROD if any(w in k for w in (
            "ALLOWLIST", "APPROVAL", "ENVELOPE", "SHA256", "_ID", "CAMPAIGN", "NOT_AFTER", "EXPIRY", "ARM"))]

    @pytest.mark.parametrize("name", sorted(FX["golden"]))
    def test_unset_equals_the_deployed_base(self, tmp_path, monkeypatch, name):
        sim = self.run(tmp_path, monkeypatch, name)
        assert sim.ev == FX["golden"][name]
        for s in sim.steps():
            assert "open_gate" not in s and "open_attr" not in s and "open_patient_kept" not in s
        assert all("oc_fill_ref" not in r for r in sim.ex._ledger["orders"].values())

    @pytest.mark.parametrize("env", [
        {WAIT: "0"}, {WAIT: "x"}, {WAIT: "91"}, {WAIT: "²"}, {WAIT: "٣٠"}, {MOVE: "on"},
        {FAST: "YES"}, {OC.DELAY: "٥"}, {OC.SPREAD: "²"}, {OC.SPREAD: "٢"},
        {OC.DELAY: "-1", OC.SPREAD: "0", OC.AGE: "١"}, {ATTR: "ON"}])
    def test_off_or_unreadable_values_change_no_order(self, tmp_path, monkeypatch, env):
        for name in ("g_flat_wait", "g_late"):
            assert self.run(tmp_path, monkeypatch, name, env).ev == FX["golden"][name]

    def test_a_patient_wait_at_or_below_the_configured_wait_never_moves_the_taker_earlier(
            self, tmp_path, monkeypatch):
        """(S3) production waits 30 s; a patient wait of 1..30 s leaves the taker exactly where it is."""
        for w in ("1", "10", "30"):
            sim = self.run(tmp_path, monkeypatch, "g_flat_wait", {WAIT: w})
            assert sim.ev == FX["golden"]["g_flat_wait"], w
        later = self.run(tmp_path, monkeypatch, "g_flat_wait", {WAIT: "45"})
        t_base = next(e[1] for e in FX["golden"]["g_flat_wait"] if e[0] == "SEND" and e[5] is False)
        t_late = next(e[1] for e in later.ev if e[0] == "SEND" and e[5] is False)
        assert t_late == t_base + 15

    @pytest.mark.parametrize("name", ["g_flat_mm", "g_drift", "g_late", "g_none", "0050z", "0115z"])
    def test_the_hold_changes_nothing_but_the_openings_missing_leg(self, tmp_path, monkeypatch, name):
        """Hold scope with the REAL proposer: where the opening completes maker/maker, is never filled, or
        fills after the taker deadline, every accumulation order (ladder rungs, lot complements,
        replenishment) and every late completion is placed exactly as with the hold off."""
        sim = self.run(tmp_path, monkeypatch, name, {WAIT: "30", MOVE: "ON"})
        assert sim.ev == FX["golden"][name]
        assert [s for s in sim.steps() if s.get("open_patient_kept")] == []


# ====================================================================
# 1. pure pieces changed by the review (S2, S3, inert reporting)
# ====================================================================
class TestReviewFixes:

    @pytest.mark.parametrize("raw", ["²", "٣", "١٠", "1²", "１０", "١٠"])
    def test_non_ascii_digits_fail_off_and_are_named(self, raw):
        assert MH.open_patient_wait_s({WAIT: raw}) is None
        assert MH.open_gate_config({OC.SPREAD: raw})["max_spread_ticks"] is None
        assert MH.open_gate_config({OC.DELAY: raw})["min_delay_s"] == 0
        g = MH.open_gate_config({OC.SPREAD: "2", OC.AGE: raw})
        assert g["max_book_age_s"] == MH.OPEN_BOOK_AGE_DEFAULT_S and OC.AGE in g["invalid"]
        d = MH.open_candidate_doc({WAIT: raw, OC.SPREAD: raw, OC.DELAY: raw})
        assert set(d["invalid"]) == {WAIT, OC.SPREAD, OC.DELAY}
        assert d["open_patient_wait_s"] is None and d["open_max_spread_ticks"] is None
        #: the deployed recovery's own integers: unreadable = INVALID = no taker (never a raise)
        env = dict(PROD, **{X.WW_OPEN_TAKER_WAIT_ENV: raw})
        assert X.ww_open_taker_cfg(env) == MH.INVALID

    def test_zero_is_off(self):
        assert MH.open_patient_wait_s({WAIT: "0"}) is None
        assert MH.open_candidate_doc({WAIT: "0"})["invalid"] == [WAIT]

    def test_the_effective_wait_is_never_below_the_configured_one(self):
        cfg = {"fb_wait_s": 30, "fb_move_ticks": 20}
        for pw, want in ((1, 30), (29, 30), (30, 30), (31, 31), (90, 90)):
            c2, _px = MH.patient_trigger_inputs(cfg, [], wait_s=pw, move_from_fill=False, fill_ref_bid=None)
            assert c2["fb_wait_s"] == want
        assert cfg["fb_wait_s"] == 30

    def test_set_but_inert_is_reported(self):
        on = {"L5_BTC5M_WINWIN_SEED": "ON", "L5_BTC5M_OPEN_PAIR_OR_SKIP": "ON",
              "L5_BTC5M_OPEN_PAIR_PREVALIDATE": "ON", X.WW_OPEN_TAKER_ENV: "ON"}
        sw = {WAIT: "30", MOVE: "ON", FAST: "ON"}
        assert MH.open_candidate_doc(dict(on, **sw))["inert"] == {}
        d = MH.open_candidate_doc(dict(on, **sw, **{"L5_BTC5M_OPEN_PAIR_PREVALIDATE": ""}))
        assert set(d["inert"]) == set(sw)
        assert all(w[0].startswith("OPENING_ROWS_NOT_STAMPED") for w in d["inert"].values())
        d = MH.open_candidate_doc(dict(on, **sw, **{X.WW_OPEN_TAKER_ENV: ""}))
        assert all(w[0].startswith("NO_OPENING_TAKER_RECOVERY") for w in d["inert"].values())
        #: only switches that are SET are named
        assert set(MH.open_candidate_doc({WAIT: "30"})["inert"]) == {WAIT}
        assert MH.open_candidate_doc({OC.DELAY: "5"})["inert"] == {}


# ====================================================================
# 2. scenarios: production configuration + latency switches + candidate
# ====================================================================
class TestFlatMarket:

    def test_the_missing_leg_fills_as_maker_at_its_original_price(self, tmp_path, monkeypatch):
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN), (27.4, UP)])
        invariants(sim, takers=0)
        assert W.takers(sim) == []
        #: the SAME venue order rested from 0 s to its own fill: sent once, never cancelled or replaced
        assert makers(sim, UP, before=27.4) == [["SEND", 0.0, UP, "0.44", "0.50", True]]
        (t1, s1, p1, o1), (t2, s2, p2, o2) = sim.filled
        assert (s1, p1, s2, p2) == (DOWN, "0.46", UP, "0.44")
        up_ids = [o for o, it in sim.venue.by_oid.items() if it["side"] == UP and it.get("post_only") is True]
        assert o2 == up_ids[0] and (o2, F.M0) not in sim.venue.cancelled
        assert OC.pair_all_in(sim) == D("0.90")
        assert {w for t, w in outcomes(sim) if t < 27.4} == {"WAITING_MAKER"}
        #: the fill woke the loop (hint), no 5 s wait
        a = [s["open_attr"] for s in steps(sim) if s.get("open_attr")][-1]
        assert D(a["fill_seen_t"]) <= D("8.5") and a["reprices"] == 0

    def test_nothing_fills_the_missing_leg_one_capped_taker_at_the_wait(self, tmp_path, monkeypatch):
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)])
        invariants(sim)
        t, f = taker_terms(sim)
        assert f["eval"]["by_wait"] is True and f["eval"]["by_move"] is False
        assert D("37.4") <= D(str(t)) <= D("39.5")              # fill seen (<= 1 s late) + 30 s
        #: until then the opening bid kept its original price and order
        assert makers(sim, UP, before=t - 0.5) == [["SEND", 0.0, UP, "0.44", "0.50", True]]
        assert f["patient"] == {"wait_s": 30, "move_from_fill": True, "fill_ref_bid": "0.5100",
                                "fill_seen_t": f["patient"]["fill_seen_t"]}

    @pytest.mark.parametrize("wait", ["30", "45", "60"])
    def test_the_wait_is_a_parameter(self, tmp_path, monkeypatch, wait):
        sim = prod_run(tmp_path, monkeypatch, FLAT, dict(ALL, **{WAIT: wait}), fill_at=[(7.4, DOWN)])
        invariants(sim)
        t, f = taker_terms(sim)
        assert D("7.4") + int(wait) <= D(str(t)) <= D("9.5") + int(wait)


class TestPartialFills:

    def test_a_partial_fill_of_the_first_leg(self, tmp_path, monkeypatch):
        """0.2 of 0.5 DOWN fills. The BASE controller withdraws the rest of the opening and re-sends the
        missing leg at its ORIGINAL price for the matched quantity (unchanged by the candidate: the same
        events with every candidate switch unset); the patient wait then runs on that order."""
        f_ = [(7.4, DOWN, "0.2")]
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=f_)
        invariants(sim)
        base = prod_run(tmp_path, monkeypatch, FLAT, LATS, fill_at=f_)
        assert sim.ev == base.ev
        t, f = taker_terms(sim)
        (tk,) = W.takers(sim)
        assert D(str(tk["qty"])) == D("0.2") and qty(sim, UP) == qty(sim, DOWN) == D("0.2")
        #: the re-sent missing leg kept the ORIGINAL price and was never re-priced before the taker
        up = makers(sim, UP, before=t)
        assert [e[3] for e in up if e[0] == "SEND"] == ["0.44", "0.44"]

    def test_repeated_partial_fills_on_both_legs(self, tmp_path, monkeypatch):
        f_ = [(7.4, DOWN, "0.2"), (12.2, UP, "0.1"), (17.3, UP, "0.2")]
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=f_)
        invariants(sim, takers=0)
        assert W.takers(sim) == []
        assert qty(sim, UP) == qty(sim, DOWN) == D("0.2") and OC.pair_all_in(sim) == D("0.90")
        #: the partly filled missing leg stayed the same venue order between its two fills
        assert sim.filled[1][3] == sim.filled[2][3]
        assert [e for e in makers(sim, UP) if 8.5 < e[1] < 17.3] == []
        assert "HANDED_OVER:OPENING_COMPLETE" in {w for _t, w in outcomes(sim)}

    def test_partial_fills_of_the_missing_leg_then_the_taker_buys_only_the_gap(self, tmp_path, monkeypatch):
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN), (15.0, UP, "0.1"),
                                                                 (25.0, UP, "0.3")])
        invariants(sim)
        (tk,) = W.takers(sim)
        assert D(str(tk["qty"])) == D("0.2")
        assert qty(sim, UP) == qty(sim, DOWN) == D("0.5")
        taker_terms(sim)


class TestCancelRaces:

    def _racing(self, sim, part):
        v, rc = sim.venue, sim.venue.cancel

        def cancel(oid, market_slug=None):
            it = v.by_oid[oid]
            if it["side"] == UP and it.get("post_only") is True and oid not in v.full:
                if part is None:
                    v.fill_on_cancel.add(oid)               # the whole leg fills as it is cancelled
                else:
                    v.fill(oid, D(part))                    # part of it does
            return rc(oid, market_slug)
        v.cancel = cancel

    @pytest.mark.parametrize("lag", [0, 1, 3])
    def test_the_missing_leg_fills_as_it_is_cancelled(self, tmp_path, monkeypatch, lag):
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=lag,
                       setup=lambda s_: self._racing(s_, None))
        invariants(sim, takers=0)
        assert W.takers(sim) == []                          # no taker
        assert qty(sim, UP) == qty(sim, DOWN) == D("0.5")   # no overfill
        assert OC.pair_all_in(sim) == D("0.90")

    @pytest.mark.parametrize("lag", [0, 1, 3])
    def test_a_partial_fill_races_the_cancel_and_the_re_entry(self, tmp_path, monkeypatch, lag):
        """0.2 of the missing leg fills as it is cancelled: the taker is re-sized on the re-derived state
        (also on the later-step re-entry of the fast confirm) and buys only 0.3."""
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=lag,
                       setup=lambda s_: self._racing(s_, "0.2"))
        invariants(sim)
        (tk,) = W.takers(sim)
        assert D(str(tk["qty"])) == D("0.3")
        assert qty(sim, UP) == qty(sim, DOWN) == D("0.5")
        assert OC.pair_all_in(sim) <= D("1.15")

    @pytest.mark.parametrize("lag", [0, 1, 3])
    def test_a_cancel_confirmed_late(self, tmp_path, monkeypatch, lag):
        """The venue shows the cancelled maker open for 0 / 1 / 3 more reads: the taker is POSTed only after
        the exact-id read says terminal."""
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=lag)
        invariants(sim)
        taker_terms(sim)
        i_c = next(i for i, e in enumerate(sim.ev) if e[0] == "CANCEL" and e[2] == UP)
        i_t = next(i for i, e in enumerate(sim.ev) if e[0] == "SEND" and e[5] is False)
        assert i_c < i_t
        if lag == 3:
            path = [f["fast_cancel_confirm"]["path"] for _t, f in fb(sim) if f.get("fast_cancel_confirm")]
            assert path == ["LATER_STEP_READ"]
            assert "CANCEL_PENDING" in [w for _t, w in outcomes(sim)]

    def test_a_cancel_that_never_confirms_never_crosses(self, tmp_path, monkeypatch):
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=10 ** 6)
        assert W.takers(sim) == [] and sim.live_max[0] <= 2 and sim.open_dupes == []
        assert sim.unconfirmed_cross == []

    def test_the_re_entry_fails_closed_when_the_reservation_cannot_be_synced(self, tmp_path, monkeypatch):
        """Later-step confirmation, but the shared reservation cannot be re-synced in that step: no fast
        re-entry, nothing crosses in that step (the base's next-step re-evaluation stands)."""
        def setup(sim):
            sim.ex.sync_reservation = lambda *a, **k: {"ok": False, "reason": "UNREACHABLE"}
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=3, setup=setup)
        oc = outcomes(sim)
        i = [w for _t, w in oc].index("CANCEL_CONFIRMED_REEVALUATE_NEXT_STEP")
        t_conf = oc[i][0]
        st = [f for t, f in fb(sim) if t == t_conf][0]
        assert st["fast_cancel_confirm"] == {"path": "REFUSED:RESERVATION_SYNC", "reservation_sync_ok": False}
        assert "attempt" not in st and "plan" not in st
        assert [e for e in sim.ev if e[0] == "SEND" and e[5] is False and e[1] <= t_conf] == []
        assert len(W.takers(sim)) <= 1 and sim.live_max[0] <= 2 and sim.open_dupes == []

    def test_a_raising_sync_also_fails_closed(self, tmp_path, monkeypatch):
        def setup(sim):
            def boom(*a, **k):
                raise ConnectionError("reservation unreachable")
            sim.ex.sync_reservation = boom
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=3, setup=setup)
        assert [f["fast_cancel_confirm"]["path"] for _t, f in fb(sim) if f.get("fast_cancel_confirm")] == [
            "REFUSED:RESERVATION_SYNC"]

    def test_the_taker_that_does_not_fill_is_withdrawn_and_never_repeated(self, tmp_path, monkeypatch):
        """The crossing order finds no fill (SIMULATED): it is read by exact id and its remainder cancelled
        before anything else is placed; the single order is consumed; the maker set step that follows in a
        LATER step never leaves the leg with two live orders (review: same-step re-placement)."""
        def setup(sim):
            v, rf = sim.venue, sim.venue.fill

            def fill(oid, q=None):
                if v.by_oid[oid].get("post_only") is True:
                    return rf(oid, q)
            v.fill = fill
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=3, setup=setup)
        assert len(W.takers(sim)) == 1 and sim.live_max[0] <= 2 and sim.open_dupes == []
        assert qty(sim, UP) == 0
        assert "HANDED_OVER:RETRIES_EXHAUSTED" in [w for _t, w in outcomes(sim)]
        #: at no submission were two UP orders live together
        t_tk = next(e[1] for e in sim.ev if e[0] == "SEND" and e[5] is False)
        after = [e for e in sim.ev if e[2] == UP and e[1] >= t_tk]
        live = 0
        for e in after:
            live += 1 if e[0] == "SEND" else -1
            assert live <= 1


class TestMoves:

    #: SCRIPTED (not a natural path): the missing side's bid is 0.30 when the first fill is seen, then 0.50
    MOVE_OK = [(0.0, "0.4800", "0.5000"), (6.0, "0.3000", "0.3200"), (20.0, "0.5000", "0.5200")]
    RUN_AWAY = FLAT + [(22.0, "0.7500", "0.7700")]

    def test_a_post_fill_move_fires_the_bounded_taker(self, tmp_path, monkeypatch):
        """20 ticks above the missing side's bid at the first fill, inside the wait: ONE taker inside the
        cap. NOTE: with the production opening (pair ~0.90) a 20-tick move from the fill normally prices the
        pair above 1.15, so this needs the bid to have FALLEN before the fill was seen -- hence scripted."""
        sim = prod_run(tmp_path, monkeypatch, self.MOVE_OK, ALL, fill_at=[(7.4, DOWN)])
        invariants(sim)
        t, f = taker_terms(sim)
        assert f["eval"]["by_move"] is True and f["eval"]["by_wait"] is False
        assert f["eval"]["moved_ticks"] == 20 and D(f["patient"]["fill_ref_bid"]) == D("0.30")
        assert D("20") <= D(str(t)) <= D("22.1") and D(f["eval"]["elapsed_s"]) < 30

    def test_nineteen_ticks_is_not_a_move(self, tmp_path, monkeypatch):
        rows = self.MOVE_OK[:2] + [(20.0, "0.4900", "0.5100")]
        sim = prod_run(tmp_path, monkeypatch, rows, ALL, fill_at=[(7.4, DOWN)])
        invariants(sim)
        t, f = taker_terms(sim)
        assert f["eval"]["by_wait"] is True and f["eval"]["by_move"] is False

    def test_a_run_away_beyond_the_cap_sends_no_taker(self, tmp_path, monkeypatch):
        sim = prod_run(tmp_path, monkeypatch, self.RUN_AWAY, ALL, fill_at=[(7.4, DOWN)])
        invariants(sim, takers=0)
        assert W.takers(sim) == []
        fbs = [f for _t, f in fb(sim)]
        assert all("light_cancel" not in f for f in fbs)        # the recovery withdrew nothing
        trig = [f["outcome"] for f in fbs if (f.get("eval") or {}).get("trigger")]
        assert trig and all(o.startswith("NO_CROSS") for o in trig)
        assert qty(sim, DOWN) == D("0.5") and qty(sim, UP) == 0
        #: the opening bid rested untouched until the controller's own late completion (210 s)
        assert makers(sim, UP, before=209.0) == [["SEND", 0.0, UP, "0.44", "0.50", True]]
        base = prod_run(tmp_path, monkeypatch, self.RUN_AWAY, LATS, fill_at=[(7.4, DOWN)])
        assert sim.ev == base.ev and sim.ex._winwin_limits() == base.ex._winwin_limits()

    @pytest.mark.parametrize("fill_t", [125.0, 150.0, 185.0, 265.0])
    def test_a_first_fill_after_the_taker_deadline(self, tmp_path, monkeypatch, fill_t):
        """No taker (deadline = placement + 120 s), nothing held: the candidate changes no order."""
        rows = [(0.0, "0.4800", "0.5000"), (fill_t, "0.5100", "0.5300")]
        sim = prod_run(tmp_path, monkeypatch, rows, ALL, fill_at=[(fill_t, DOWN)])
        assert W.takers(sim) == [] and kept(sim) == []
        assert sim.live_max[0] <= 2 and sim.open_dupes == [] and sim.resv_short == 0
        assert {w for _t, w in outcomes(sim)} <= {"HANDED_OVER:PAST_DEADLINE"}
        base = prod_run(tmp_path, monkeypatch, rows, LATS, fill_at=[(fill_t, DOWN)])
        assert sim.ev == base.ev

    def test_a_fill_whose_wait_would_end_after_the_deadline(self, tmp_path, monkeypatch):
        """TAKER DEADLINE INTERACTION: first fill seen at ~100 s, wait 30 s -> the wait would end at ~130 s,
        after the 120 s deadline: no taker by the wait (as on the base, which waits the same 30 s)."""
        rows = [(0.0, "0.4800", "0.5000"), (99.4, "0.5100", "0.5300")]
        sim = prod_run(tmp_path, monkeypatch, rows, ALL, fill_at=[(99.4, DOWN)])
        assert W.takers(sim) == []
        base = prod_run(tmp_path, monkeypatch, rows, LATS, fill_at=[(99.4, DOWN)])
        assert sim.ev == base.ev


class TestHoldScope:
    """SYNTHETIC proposer (the real one proposes no upward re-price of the missing leg in these shapes): every
    wanted price of every step is raised one tick, so each resting order of ours would be re-priced upward
    each step. The hold may keep ONLY the opening's missing leg, only inside the wait."""

    def run(self, tmp_path, mp, env, fill_at, rows=FLAT):
        with mp.context() as m:
            real = DI.engine

            def engine(**kw):
                want, tr = real(**kw)
                q = kw["qty"]
                if q[UP] > 0 or q[DOWN] > 0:
                    want = [dict(w, price=w["price"] + D("0.01")) for w in want]
                return want, tr
            m.setattr(DI, "engine", engine)
            return prod_run(tmp_path, m, rows, env, fill_at=fill_at)

    def test_only_the_openings_missing_leg_is_ever_kept(self, tmp_path, monkeypatch):
        sim = self.run(tmp_path, monkeypatch, {WAIT: "30"}, [(7.4, DOWN), (27.4, UP)])
        k = kept(sim)
        assert k and all(x["side"] == UP and D(x["resting_px"]) == D("0.44") for _t, x in k)
        assert all(7.4 <= t < 27.4 for t, _x in k)
        assert sim.live_max[0] <= 2 and sim.open_dupes == []

    def test_accumulation_after_the_opening_is_identical_with_the_hold_on_or_off(self, tmp_path,
                                                                                 monkeypatch):
        """Both opening legs filled before anything could be held (same step): every later order -- ladder
        rungs, lot complements, replenishment, late completion -- is the same with the hold on."""
        f_ = [(7.4, DOWN), (7.41, UP)]
        off = self.run(tmp_path, monkeypatch, {}, f_)
        on = self.run(tmp_path, monkeypatch, {WAIT: "90", MOVE: "ON"}, f_)
        assert len(off.ev) > 2 and on.ev == off.ev and kept(on) == []

    def test_orders_after_the_opening_completes_are_identical_from_then_on(self, tmp_path, monkeypatch):
        """Opening completed maker/maker at 27.4 s: with the hold the missing leg filled at 0.44 instead of
        the re-priced 0.45+ (that is the hold); nothing after the completion is kept or restricted."""
        f_ = [(7.4, DOWN), (27.4, UP)]
        on = self.run(tmp_path, monkeypatch, {WAIT: "30"}, f_)
        assert [t for t, _x in kept(on) if t >= 27.4] == []
        post = [e for e in on.ev if e[1] > 27.4]
        assert [e for e in post if e[0] == "SEND"] != []        # accumulation went on

    def test_a_late_complement_is_never_held(self, tmp_path, monkeypatch):
        f_ = [(190.0, DOWN)]
        rows = [(0.0, "0.4800", "0.5000"), (190.0, "0.5100", "0.5300")]
        off = self.run(tmp_path, monkeypatch, {}, f_, rows)
        on = self.run(tmp_path, monkeypatch, {WAIT: "90", MOVE: "ON"}, f_, rows)
        assert on.ev == off.ev and kept(on) == []


class TestDuplicateSubmission:

    def test_every_step_entered_twice(self, tmp_path, monkeypatch):
        """Each step body runs twice in a row on the same clock reading and inputs."""
        def setup(sim):
            real = sim.ex.step

            def step(**kw):
                out = real(**kw)
                real(**kw)
                return out
            sim.ex.step = step
        for f_ in ([(7.4, DOWN)], [(7.4, DOWN), (27.4, UP)]):
            sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=f_, setup=setup)
            invariants(sim)
            assert [e[2] for e in sim.ev[:2]] == [UP, DOWN] and sim.ev[2][1] > 7.0

    def test_a_wake_storm_of_repeated_fill_hints(self, tmp_path, monkeypatch):
        """500 hints for the one fill, then a hint every 0.2 s for 40 s (duplicates, as a reconnecting
        stream would replay them): one opening, one taker, the same orders as with one hint."""
        def setup(sim):
            def hint():
                for oid in list(sim.venue.by_oid):
                    sim.session.note_order_event(oid, "FILL")
            for i in range(200):
                sim.clock.at.append((7.5 + 0.2 * i, hint))
        one = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)])
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN, None, 500)], setup=setup)
        invariants(sim)
        taker_terms(sim)
        assert [e[0:1] + e[2:] for e in sim.ev[:4]] == [e[0:1] + e[2:] for e in one.ev[:4]]
        assert len([e for e in sim.ev if e[0] == "SEND" and e[5] is False]) == 1


class TestRestartMidWindow:
    """The process dies and a new executor + session are built on the same durable ledger, reservation and
    venue. Nothing is duplicated, the wait continues from the ORIGINAL first fill, and a consumed taker stays
    consumed."""

    def refs(self, sim):
        return [r["oc_fill_ref"] for r in sim.ex._ledger["orders"].values() if r.get("oc_fill_ref")]

    def test_before_the_first_fill(self, tmp_path, monkeypatch):
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], restart_at=(3.0,))
        invariants(sim)
        #: the resting opening was re-adopted: two maker orders in all before the taker, never re-sent
        t, f = taker_terms(sim)
        assert [e for e in sim.ev if e[1] < t] == [["SEND", 0.0, UP, "0.44", "0.50", True],
                                                   ["SEND", 0.0, DOWN, "0.46", "0.50", True]]
        assert D("37.4") <= D(str(t)) <= D("40.5")

    def test_between_the_first_fill_and_the_end_of_the_wait(self, tmp_path, monkeypatch):
        one = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)])
        t0, f0 = taker_terms(one)
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], restart_at=(22.0,))
        invariants(sim)
        t, f = taker_terms(sim)
        #: the ORIGINAL first-fill time and reference price, from the durable rows
        assert f["patient"]["fill_seen_t"] == f0["patient"]["fill_seen_t"]
        assert f["patient"]["fill_ref_bid"] == f0["patient"]["fill_ref_bid"] == "0.5100"
        assert self.refs(sim) and all(r["light"] == UP and D(r["bid"]) == D("0.51") for r in self.refs(sim))
        #: the wait was NOT restarted at 22 s (that would cross at >= 52 s)
        assert f["eval"]["by_wait"] is True and abs(D(str(t)) - D(str(t0))) <= D("2.1")
        assert [e for e in sim.ev if e[1] < t] == [["SEND", 0.0, UP, "0.44", "0.50", True],
                                                   ["SEND", 0.0, DOWN, "0.46", "0.50", True]]

    def test_several_restarts_inside_the_wait(self, tmp_path, monkeypatch):
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)],
                       restart_at=(12.0, 20.0, 28.0, 36.0))
        invariants(sim)
        t, f = taker_terms(sim)
        assert D(str(t)) <= D("41") and len([e for e in sim.ev if e[1] < t]) == 2

    def test_the_fill_is_first_seen_by_the_new_process(self, tmp_path, monkeypatch):
        """Restart between the fill and its first observation: there is NO post-fill reference and no
        first-seen time (documented safe behaviour): no early (move) trigger, nothing held; the recovery's
        own durable first-fill stamp still runs the wait, and the move is NOT measured the old way."""
        rows = FLAT + [(15.0, "0.7500", "0.7700"), (16.0, "0.5100", "0.5300")]
        sim = prod_run(tmp_path, monkeypatch, rows, ALL, fill_at=[(7.4, DOWN)], restart_at=(7.42,))
        invariants(sim)
        assert self.refs(sim) == []
        pat = [f["patient"] for _t, f in fb(sim) if f.get("patient")]
        assert pat and all(p["fill_ref_bid"] is None and p["fill_seen_t"] is None for p in pat)
        ev = [f["eval"] for _t, f in fb(sim) if f.get("eval")]
        assert all(e["by_move"] is False for e in ev)
        t, f = taker_terms(sim)
        assert f["eval"]["by_wait"] is True and D("37.4") <= D(str(t)) <= D("40.5")

    def test_after_the_taker_fired(self, tmp_path, monkeypatch):
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], restart_at=(45.0, 80.0))
        invariants(sim)
        taker_terms(sim)
        assert len(W.takers(sim)) == 1

    def test_a_consumed_taker_stays_consumed(self, tmp_path, monkeypatch):
        """The single taker order was used and did NOT fill (SIMULATED); the gap is still open after the
        restart: the allowance is not restored, no second taker is ever sent."""
        def setup(sim):
            v, rf = sim.venue, sim.venue.fill

            def fill(oid, q=None):
                if v.by_oid[oid].get("post_only") is True:
                    return rf(oid, q)
            v.fill = fill
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], restart_at=(45.0, 70.0),
                       setup=setup)
        assert len(W.takers(sim)) == 1 and qty(sim, UP) == 0
        after = [w for t, w in outcomes(sim) if t > 45.0]
        assert after and "HANDED_OVER:RETRIES_EXHAUSTED" in after
        assert not [w for w in after if w in ("FILLED", "CANCEL_PENDING")]
        assert sim.live_max[0] <= 2 and sim.open_dupes == []

    @pytest.mark.parametrize("lag", [4, 8])
    def test_with_a_cancel_in_flight(self, tmp_path, monkeypatch, lag):
        """Restart right after the recovery sent the missing leg's cancel, before the venue confirmed it:
        the cancel is read by exact id by the new process; one taker, only after the confirmation; the leg
        is never given a second maker order meanwhile."""
        one = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=lag)
        t_c = next(e[1] for e in one.ev if e[0] == "CANCEL" and e[2] == UP)
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=lag,
                       restart_at=(t_c + 0.05,))
        invariants(sim)
        taker_terms(sim)
        ups = [e for e in sim.ev if e[2] == UP]
        assert [(e[0], e[5] if e[0] == "SEND" else None) for e in ups[:3]] == [
            ("SEND", True), ("CANCEL", None), ("SEND", False)]


class TestTheWholeSwitchSet:
    """Entry gates too (delay 5 s, spread <= 2 ticks): composition only."""

    def test_gates_latency_and_patient_together(self, tmp_path, monkeypatch):
        env = dict(ALL, **{OC.DELAY: "5", OC.SPREAD: "2", OC.AGE: "2"})
        rows = [(0.0, "0.4400", "0.5200"), (6.0, "0.4800", "0.5000"), (13.4, "0.5100", "0.5300")]
        sim = prod_run(tmp_path, monkeypatch, rows, env, fill_at=[(13.4, DOWN), (33.4, UP)])
        invariants(sim, takers=0)
        first = [e for e in sim.ev if e[0] == "SEND"][:2]
        assert {e[2] for e in first} == {UP, DOWN} and first[0][1] == first[1][1] >= 6.0
        assert OC.pair_all_in(sim) == D("0.90")

    def test_the_boot_line_reports_nothing_inert_for_the_integrated_set(self, tmp_path, monkeypatch):
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[],
                       setup=lambda s_: setattr(s_, "doc", MH.open_candidate_doc()))
        assert sim.doc["inert"] == {} and sim.doc["invalid"] == []
        assert sim.doc["open_patient_wait_s"] == 30 and sim.doc["open_move_from_fill"] is True
