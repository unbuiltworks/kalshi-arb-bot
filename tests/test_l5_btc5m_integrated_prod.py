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
from tests.btc5m_opening_trace import opening_trace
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
#: the integrated release's latency switches. OWN_FILL_WAKE is there because the private order stream is not
#: STARTED without it (`OS.mode`); with the event loop on, the loop -- not the own-fill-wake cadence -- consumes
#: the stream's hints.
LATS = {LAT.EVENT_LOOP_ENV: "ON", OS.STREAM_ENV: "ON", RUN.OWN_FILL_WAKE_ENV: "ON", X.SIMUL_OPEN_ENV: "ON",
        RUN.NEXT_WINDOW_PREP_ENV: "ON", RUN.PREPARED_PREFLIGHT_ENV: "ON", LAT.MEASURE_ENV: "ON",
        PA.KEEPALIVE_ENV: "ON"}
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
            seen = v.accepted_snapshot()
            live0 = [seen[o] for o in seen if o not in v.full and o not in v.retired]
            inv = sim.ex.inventory(F.M0)
            if min(inv[UP]["qty"], inv[DOWN]["qty"]) == 0 and intent.get("post_only") is True:
                #: OPENING PHASE (one side still empty): a maker order for a side that already has a live one
                sim.open_dupes += [o for o in live0 if o["side"] == intent["side"]]
            if intent.get("post_only") is not True:
                #: A TAKER: any maker order of that side the venue would still show OPEN (never cancelled, or
                #: cancelled but not yet confirmed terminal by the venue) = a cross before confirmation
                sim.unconfirmed_cross += [o for o in seen if o not in v.full
                                          and seen[o]["side"] == intent["side"]
                                          and (o not in v.retired or v.lag[o] > 0)]
            ack = rs(intent)
            seen = v.accepted_snapshot()
            live = [seen[o]["side"] for o in seen if o not in v.full and o not in v.retired]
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
            # Observe the real threaded dispatch. Only accept a reordered
            # opening if the first two events came from one two-leg batch.
            dispatch = X.simul_send
            sim.parity_batches = []

            def observe(sends):
                before = len(sim.ev)
                out = dispatch(sends)
                sim.parity_batches.append((before, len(sim.ev), len(sends)))
                return out

            m.setattr(X, "simul_send", observe)
            sim.session.run()
            return sim

    @staticmethod
    def assert_trace(sim, expected):
        assert sim.parity_batches[:1] == [(0, 2, 2)]
        # The executor must still process acknowledgments in proposal order,
        # each bound to the correct simulated venue ID.
        placed = sim.steps()[0]["placed"]
        assert len(placed) == len({row[3] for row in placed}) == 2
        for (side, price, qty, oid), event in zip(placed, expected[:2]):
            assert [side, str(D(price).normalize()), qty] == event[2:5]
            intent = sim.venue.by_oid[oid]
            assert intent["side"] == side and D(intent["price"]) == D(price)
            assert D(intent["qty"]) == D(qty) and intent["post_only"] is True
        assert opening_trace(sim.ev) == expected

    @pytest.mark.parametrize("name", ["g_flat_wait", "g_late"])
    @pytest.mark.parametrize("first", [0, 1])
    def test_unreadable_wait_both_worker_orders(self, tmp_path, monkeypatch, name, first):
        # Keep both production worker threads. Control only the order in
        # which their first pair reaches the simulated venue.
        import threading
        dispatch = X.simul_send
        seen = []

        def scheduled(sends):
            if seen:
                return dispatch(sends)
            assert len(sends) == 2
            ready = threading.Barrier(2, timeout=5)
            done = threading.Event()

            def call(i):
                ready.wait()
                if i != first:
                    assert done.wait(5)
                seen.append(i)
                try:
                    return sends[i]()
                finally:
                    if i == first:
                        done.set()

            return dispatch([lambda: call(0), lambda: call(1)])

        monkeypatch.setattr(X, "simul_send", scheduled)
        sim = self.run(tmp_path, monkeypatch, name, {WAIT: "\u0663\u0660"})
        expected = FX["golden"][name]
        assert seen == [first, 1 - first]
        assert sim.ev == [expected[first], expected[1 - first], *expected[2:]]
        self.assert_trace(sim, expected)
        assert not sim.ex.halted_reason and sim.ex.live_orders() == {}
        assert sim.ex.sync_reservation()["ok"] and X.RESV.aggregate()["holds"] == 0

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
        self.assert_trace(sim, FX["golden"][name])
        for s in sim.steps():
            assert "open_gate" not in s and "open_attr" not in s and "open_patient_kept" not in s
        assert all("oc_fill_ref" not in r for r in sim.ex._ledger["orders"].values())

    @pytest.mark.parametrize("env", [
        {WAIT: "0"}, {WAIT: "x"}, {WAIT: "91"}, {WAIT: "²"}, {WAIT: "٣٠"}, {MOVE: "on"},
        {FAST: "YES"}, {OC.DELAY: "٥"}, {OC.SPREAD: "²"}, {OC.SPREAD: "٢"},
        {OC.DELAY: "-1", OC.SPREAD: "0", OC.AGE: "١"}, {ATTR: "ON"}])
    def test_off_or_unreadable_values_change_no_order(self, tmp_path, monkeypatch, env):
        for name in ("g_flat_wait", "g_late"):
            self.assert_trace(self.run(tmp_path, monkeypatch, name, env), FX["golden"][name])

    def test_a_patient_wait_at_or_below_the_configured_wait_never_moves_the_taker_earlier(
            self, tmp_path, monkeypatch):
        """(S3) production waits 30 s; a patient wait of 1..30 s leaves the taker exactly where it is."""
        for w in ("1", "10", "30"):
            sim = self.run(tmp_path, monkeypatch, "g_flat_wait", {WAIT: w})
            self.assert_trace(sim, FX["golden"]["g_flat_wait"])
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
        self.assert_trace(sim, FX["golden"][name])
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


# ====================================================================
# 3. BOOK FRESHNESS: quiet-but-healthy vs disconnected vs gapped
# ====================================================================
from src import l5_live_safety as SAFE                      # noqa: E402
from src import l5_pmus_auth_book as AB                     # noqa: E402

SLUG = "cpc-btc-updown-5m-2026-12-16-1910z"


def _frame(bid, ask, slug=SLUG):
    return {"marketData": {"marketSlug": slug, "state": "MARKET_STATE_OPEN",
                           "bids": [{"px": {"value": bid}, "qty": "100"}],
                           "offers": [{"px": {"value": ask}, "qty": "100"}]}}


class TestStreamLivenessEvidence:
    """What the authenticated stream itself can say (src/l5_pmus_auth_book.py `_liveness`)."""

    def book(self):
        t = [1000.0]
        ab = AB.AuthBook(clock=lambda: t[0], window_s=300)
        ab.connected, ab.conn_t = True, 990.0
        ab.state[SLUG] = {"bid": "0.48", "bid_qty": "100", "ask": "0.50", "ask_qty": "100",
                          "both_sides_served": True, "trades": [], "book_updates": 7,
                          "bbo_history": [{"t": 995.0}], "market_state": "MARKET_STATE_OPEN"}
        ab.last_frame_t, ab.slug_frame_t[SLUG] = 995.0, 995.0
        return ab, t

    def test_the_existing_keys_are_unchanged(self):
        ab, t = self.book()
        s = ab.snapshot(SLUG)
        assert (s["bid"], s["ask"], s["stream_age_s"], s["book_updates"], s["source"]) == (
            "0.48", "0.50", 5.0, 7, "authenticated_ws")

    def test_a_frame_of_any_kind_is_liveness_a_book_change_is_not_needed(self):
        ab, t = self.book()
        #: a heartbeat, then another market's book: the socket is alive although THIS book did not change
        t[0] = 1003.0
        ab.ingest({"heartbeat": {}}, 1002.9)
        s = ab.snapshot(SLUG)
        assert s["stream_age_s"] == pytest.approx(0.1) and s["book_change_age_s"] == 8.0
        assert s["slug_frame_age_s"] == 8.0 and s["connected"] is True and s["gap_suspected"] is False
        assert s["conn_age_s"] == 13.0

    def test_a_silent_socket_has_no_liveness_signal(self):
        """Nothing arrives: the only thing that changes is the age. (No ping/pong or sequence evidence is
        exposed; the socket is replaced by STALL_S, not sooner.)"""
        ab, t = self.book()
        t[0] = 1001.5
        s = ab.snapshot(SLUG)
        assert s["stream_age_s"] == 6.5 and s["connected"] is True and s["gap_suspected"] is False
        assert AB.STALL_S == 10.0

    def test_disconnected_gives_no_snapshot(self):
        ab, t = self.book()
        ab.connected = False
        assert ab.snapshot(SLUG) is None
        #: and a reconnect never serves the previous socket's top of book
        ab.connected = True
        ab.drop_books()
        assert ab.snapshot(SLUG) is None

    def test_a_draining_backlog_is_a_suspected_gap(self):
        ab, t = self.book()
        iso = dt.datetime.fromtimestamp(996.0, UTC).isoformat().replace("+00:00", "Z")
        ab.state[SLUG]["trades"] = [{"t": 999.5, "trade_time": iso}]        # received 3.5 s after it happened
        assert ab.snapshot(SLUG)["gap_suspected"] is True
        iso = dt.datetime.fromtimestamp(999.45, UTC).isoformat().replace("+00:00", "Z")
        ab.state[SLUG]["trades"] = [{"t": 999.5, "trade_time": iso}]
        assert ab.snapshot(SLUG)["gap_suspected"] is False
        #: an old late print (before the look-back) no longer marks the stream
        iso = dt.datetime.fromtimestamp(980.0, UTC).isoformat().replace("+00:00", "Z")
        ab.state[SLUG]["trades"] = [{"t": 985.0, "trade_time": iso}]
        assert ab.snapshot(SLUG)["gap_suspected"] is False


class TestBookFreshnessRule:
    B1 = D("1")

    def bk(self, age, pub=("0.48", "0.50", "0.2"), **fr):
        f = {"connected": True, "gap_suspected": False, "conn_age_s": 30, "slug_frame_age_s": age,
             "book_change_age_s": 9.0, "public": dict(zip(("bid", "ask", "age_s"), pub))}
        f.update(fr)
        return {"bid": "0.48", "ask": "0.50", "age_s": age, "freshness": f}

    def v(self, book, quiet=True):
        return MH.book_freshness(book, self.B1, quiet_confirm=quiet)

    def test_the_quiet_ceiling_is_the_existing_pricing_bound(self):
        assert MH.OPEN_BOOK_QUIET_MAX_AGE_S == SAFE.AUTH_PRICING_MAX_STREAM_AGE_S == D("2.0")
        assert MH.OPEN_BOOK_QUIET_MAX_AGE_S <= MH.OPEN_BOOK_AGE_RANGE[1]

    def test_a_frame_within_the_bound_is_fresh_whatever_the_book_change_age(self):
        r = self.v(self.bk(0.4))
        assert r["fresh"] and r["why"] == "FRAME" and r["book_change_age_s"] == "9.0"
        assert self.v(self.bk(1.0))["why"] == "FRAME"

    def test_quiet_and_healthy_is_fresh_only_with_an_agreeing_fresh_confirm(self):
        r = self.v(self.bk(1.6))
        assert r["fresh"] and r["why"] == "QUIET_CONFIRMED"
        #: the switch off: exactly the strict rule
        r = self.v(self.bk(1.6), quiet=False)
        assert not r["fresh"] and r["why"] == "NO_FRAME_WITHIN_BOUND"
        #: the confirm disagrees by a tick, is itself old, or is missing
        assert self.v(self.bk(1.6, pub=("0.47", "0.50", "0.2")))["why"] == "QUIET_CONFIRM_DISAGREES"
        assert self.v(self.bk(1.6, pub=("0.48", "0.51", "0.2")))["why"] == "QUIET_CONFIRM_DISAGREES"
        assert self.v(self.bk(1.6, pub=("0.48", "0.50", "1.2")))["why"] == "QUIET_NO_FRESH_CONFIRM"
        assert self.v(self.bk(1.6, pub=(None, None, None)))["why"] == "QUIET_NO_FRESH_CONFIRM"
        assert self.v(self.bk(1.6, pub=("0.48", "0.50", None)))["why"] == "QUIET_NO_FRESH_CONFIRM"

    def test_silent_past_the_pricing_bound_is_stale_even_when_confirmed(self):
        for age in (2.01, 3.0, 9.0):
            r = self.v(self.bk(age))
            assert not r["fresh"] and r["why"] == "SILENT_TOO_LONG"

    def test_disconnected_is_stale_at_any_age(self):
        for age in (0.1, 1.6):
            r = self.v(self.bk(age, connected=False))
            assert not r["fresh"] and r["why"] == "DISCONNECTED"

    def test_gapped_is_stale_at_any_age(self):
        for age in (0.1, 1.6):
            r = self.v(self.bk(age, gap_suspected=True))
            assert not r["fresh"] and r["why"] == "GAP_SUSPECTED"

    def test_quiet_without_explicit_liveness_is_not_confirmed(self):
        assert self.v(self.bk(1.6, connected=None))["why"] == "QUIET_LIVENESS_UNPROVEN"
        assert self.v(self.bk(1.6, gap_suspected=None))["why"] == "QUIET_LIVENESS_UNPROVEN"
        #: no stream evidence at all (another book source): the age rule alone, never the quiet path
        plain = {"bid": "0.48", "ask": "0.50", "age_s": 1.6}
        assert self.v(plain)["why"] == "NO_FRAME_WITHIN_BOUND" and self.v(plain)["evidence"] == "AGE_ONLY"
        assert self.v(dict(plain, age_s=0.3))["fresh"]

    def test_unreadable_age(self):
        for age in (None, "x", -1):
            assert self.v(self.bk(age))["why"] == "AGE_UNREADABLE"

    def gate(self, book, quiet="ON"):
        cfg = MH.open_gate_config({OC.SPREAD: "2", OC.AGE: "1", MH.OPEN_BOOK_QUIET_CONFIRM_ENV: quiet})
        return MH.open_gate(cfg, 10, book)

    def test_the_gate(self):
        assert self.gate(self.bk(0.3))["hold"] is None
        g = self.gate(self.bk(1.6))
        assert g["hold"] is None and g["freshness"]["why"] == "QUIET_CONFIRMED"
        assert self.gate(self.bk(1.6), quiet="")["hold"] == MH.HELD_STALE
        assert self.gate(self.bk(1.6, connected=False))["hold"] == MH.HELD_STALE
        assert self.gate(self.bk(0.2, gap_suspected=True))["hold"] == MH.HELD_STALE
        assert self.gate(self.bk(2.5))["hold"] == MH.HELD_STALE
        assert self.gate({"bid": None, "ask": None, "age_s": 0.1})["hold"] == MH.HELD_BOOK
        #: a wide quiet-confirmed book is still judged on its spread
        wide = dict(self.bk(1.6, pub=("0.44", "0.52", "0.2")), bid="0.44", ask="0.52")
        assert self.gate(wide)["hold"] == MH.HELD_SPREAD

    def test_the_switch(self):
        assert MH.open_gate_config({OC.SPREAD: "2"})["quiet_confirm"] is False
        assert MH.open_gate_config({OC.SPREAD: "2", MH.OPEN_BOOK_QUIET_CONFIRM_ENV: "ON"})["quiet_confirm"]
        c = MH.open_gate_config({OC.SPREAD: "2", MH.OPEN_BOOK_QUIET_CONFIRM_ENV: "on"})
        assert c["quiet_confirm"] is False and MH.OPEN_BOOK_QUIET_CONFIRM_ENV in c["invalid"]
        #: without the spread gate it is inert, and says so
        assert MH.open_gate_config({MH.OPEN_BOOK_QUIET_CONFIRM_ENV: "ON"}) is None
        d = MH.open_candidate_doc({MH.OPEN_BOOK_QUIET_CONFIRM_ENV: "ON"})
        assert MH.OPEN_BOOK_QUIET_CONFIRM_ENV in d["inert"] and d["open_book_quiet_confirm"] is False


class TestFreshnessThroughTheSession:
    """The runner carries the stream's evidence to the gate; production configuration, real proposer."""

    ENV = dict(ALL, **{OC.SPREAD: "2", OC.AGE: "1"})

    def run(self, tmp_path, mp, auth, env=None, rows=None):
        def setup(sim):
            real = sim.venue.ws_book.snapshot

            def snapshot(slug):
                s = dict(real(slug))
                s.update(auth(sim._t()))
                return s
            sim.venue.ws_book.snapshot = snapshot
        return prod_run(tmp_path, mp, rows or [(0.0, "0.4800", "0.5000")], dict(self.ENV, **(env or {})),
                        fill_at=[], setup=setup)

    def held(self, sim):
        return [(s["t_in_window_s"], s["open_gate"]["hold"], (s["open_gate"].get("freshness") or {}).get("why"))
                for s in steps(sim) if (s.get("open_gate") or {}).get("hold")]

    def first_send(self, sim):
        return next((e[1] for e in sim.ev if e[0] == "SEND"), None)

    HEALTHY = {"connected": True, "gap_suspected": False, "conn_age_s": 60}

    def test_a_busy_healthy_stream_opens_at_once(self, tmp_path, monkeypatch):
        sim = self.run(tmp_path, monkeypatch, lambda t: dict(self.HEALTHY, stream_age_s="0.05"))
        assert self.first_send(sim) == 0.0 and self.held(sim) == []

    def test_a_quiet_healthy_stream_is_held_stale_without_the_confirm(self, tmp_path, monkeypatch):
        """The builder's concern, reproduced: last frame 1.5 s ago on a healthy socket, bound 1 s."""
        sim = self.run(tmp_path, monkeypatch,
                       lambda t: dict(self.HEALTHY, stream_age_s="1.5" if t < 20 else "0.05"))
        h = self.held(sim)
        assert h and {x[1] for x in h} == {MH.HELD_STALE} and {x[2] for x in h} == {"NO_FRAME_WITHIN_BOUND"}
        assert self.first_send(sim) >= 20.0

    def test_a_quiet_healthy_stream_opens_with_the_confirm(self, tmp_path, monkeypatch):
        sim = self.run(tmp_path, monkeypatch, lambda t: dict(self.HEALTHY, stream_age_s="1.5"),
                       {MH.OPEN_BOOK_QUIET_CONFIRM_ENV: "ON"})
        assert self.first_send(sim) == 0.0 and self.held(sim) == []
        g = [s["open_gate"] for s in steps(sim) if s.get("open_gate")][0]
        assert g["freshness"]["why"] == "QUIET_CONFIRMED" and g["freshness"]["public"]["bid"] == "0.4800"
        assert sim.live_max[0] <= 2 and sim.open_dupes == []

    @pytest.mark.parametrize("bad,why", [
        ({"connected": False}, "DISCONNECTED"), ({"gap_suspected": True}, "GAP_SUSPECTED")])
    def test_a_disconnected_or_gapped_stream_never_opens(self, tmp_path, monkeypatch, bad, why):
        for age in ("0.05", "1.5"):
            sim = self.run(tmp_path, monkeypatch, lambda t: dict(self.HEALTHY, stream_age_s=age, **bad),
                           {MH.OPEN_BOOK_QUIET_CONFIRM_ENV: "ON"})
            assert sim.ev == [] and {x[2] for x in self.held(sim)} == {why}

    def test_silent_past_two_seconds_has_no_price_at_all(self, tmp_path, monkeypatch):
        """Unchanged upstream rule: the step is given no price (AUTH_BOOK_STALE), confirm or not."""
        sim = self.run(tmp_path, monkeypatch, lambda t: dict(self.HEALTHY, stream_age_s="2.5"),
                       {MH.OPEN_BOOK_QUIET_CONFIRM_ENV: "ON"})
        assert sim.ev == []
        assert {x[1] for x in self.held(sim)} <= {MH.HELD_BOOK, MH.HELD_STALE}

    def test_the_confirm_disagreeing_holds(self, tmp_path, monkeypatch):
        """The stream says 0.48/0.50, the public record read in the same step says 0.49/0.51."""
        def setup(sim_):
            real_pub = sim_.session.book_fn
            sim_.session.book_fn = lambda m: dict(real_pub(m), bid=D("0.49"), ask=D("0.51"))
            real = sim_.venue.ws_book.snapshot
            sim_.venue.ws_book.snapshot = lambda slug: dict(
                real(slug), **dict(self.HEALTHY, stream_age_s="1.5", bid="0.48", ask="0.50"))
        sim = prod_run(tmp_path, monkeypatch, [(0.0, "0.4800", "0.5000")],
                       dict(self.ENV, **{MH.OPEN_BOOK_QUIET_CONFIRM_ENV: "ON"}), fill_at=[], setup=setup)
        assert sim.ev == [] and {x[2] for x in self.held(sim)} == {"QUIET_CONFIRM_DISAGREES"}

    def test_with_the_spread_gate_off_the_step_book_carries_no_evidence(self, tmp_path, monkeypatch):
        seen = []

        def setup(sim):
            real = sim.ex.step

            def step(**kw):
                seen.append("freshness" in kw["book"])
                return real(**kw)
            sim.ex.step = step
        prod_run(tmp_path, monkeypatch, FLAT, dict(LATS, **CAND), fill_at=[], setup=setup)
        assert seen and not any(seen)


# ====================================================================
# 4. the latency switches as ONE configuration
# ====================================================================
class TestTheLatencySwitchesCompose:

    def test_the_private_stream_needs_own_fill_wake_to_start(self):
        assert OS.mode(dict(LATS))["mode"] == OS.MODE_HINTS
        without = {k: v for k, v in LATS.items() if k != RUN.OWN_FILL_WAKE_ENV}
        m = OS.mode(without)
        assert m["mode"] == OS.MODE_OFF and RUN.OWN_FILL_WAKE_ENV in m["why"]

    def test_the_switches_read_on(self, monkeypatch):
        for k, v in LATS.items():
            monkeypatch.setenv(k, v)
        monkeypatch.delenv(RUN.PREOPEN_ENV, raising=False)
        assert LAT.event_loop_on() and LAT.measure_on() and X.simul_open_on()
        assert RUN.prepared_preflight_on() and RUN.next_window_prep_on() and PA.keepalive_on()
        #: prepared preflight alone: none of the rest of pre-open arming comes with it
        assert not RUN.preopen_arming_on()

    def test_the_event_loop_consumes_the_hints(self, tmp_path, monkeypatch):
        """With the event loop and own-fill-wake both on, every wake is the event loop's (a full
        reconciliation step); the fill is seen within the loop's 1 s minimum interval."""
        sim = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN), (27.4, UP)])
        why = [(s.get("event_loop") or {}).get("reason") for s in steps(sim)]
        assert LAT.WAKE_ORDER_HINT in why and None not in why[1:]
        a = [s["open_attr"] for s in steps(sim) if s.get("open_attr")][-1]
        assert D(a["fill_seen_t"]) <= D("8.5")

    @pytest.mark.parametrize("drop", sorted(LATS))
    def test_each_latency_switch_removed_keeps_every_invariant(self, tmp_path, monkeypatch, drop):
        """Fast fill detection, prepared preflight, persistent connections, venue-confirmed cancel: any one
        latency switch off, the rest and the candidate on -- one opening, one capped taker after the confirmed
        cancel, inside every bound."""
        env = {k: v for k, v in ALL.items() if k != drop}
        sim = prod_run(tmp_path, monkeypatch, FLAT, env, fill_at=[(7.4, DOWN)], cancel_lag=1)
        invariants(sim)
        taker_terms(sim)

    def test_the_orders_do_not_depend_on_the_transport_or_measurement_switches(self, tmp_path, monkeypatch):
        """Persistent connections, latency measurement, prepared preflight, next-window preparation and the
        stream's start switches decide WHEN something is read or sent, never WHAT: the order events are the
        same with them off (simulated venue, zero request time)."""
        neutral = (PA.KEEPALIVE_ENV, LAT.MEASURE_ENV, RUN.PREPARED_PREFLIGHT_ENV, RUN.NEXT_WINDOW_PREP_ENV,
                   OS.STREAM_ENV, RUN.OWN_FILL_WAKE_ENV)
        full = prod_run(tmp_path, monkeypatch, FLAT, ALL, fill_at=[(7.4, DOWN)], cancel_lag=1)
        less = prod_run(tmp_path, monkeypatch, FLAT, {k: v for k, v in ALL.items() if k not in neutral},
                        fill_at=[(7.4, DOWN)], cancel_lag=1)
        assert full.ev == less.ev
