"""PRE-DECISION ACCOUNT READ (L5_BTC5M_PREDECISION_ACCOUNT_READ, exact "ON"; default OFF).

Regression fixtures for the 2026-12-15 14:00-14:20Z submission loss (e652c6f5, C99_1400 settings): every opening
pair was withheld by the pre-send book check because the signed account reads of both opening legs (made in
`_place`, through the 1.5 rps / burst 4 read limiter already drained by the window-boundary reads) sat between the
pricing decision and the pre-send read: ~2.5 s live, while the book moved 3-12 ticks.

Driver: the production runner + controller + executor + maker-hybrid CYCLE set step against the simulated venue
(tests.test_l5_btc5m_maker_hybrid), with the C99_1400 execution switches, every signed venue call paced by the REAL
`RateLimiter` on the virtual clock (fixed round trip), the limiter drained at window start, and the recorded
decision-book -> pre-send-book pairs of today's refused windows as the scripted book. Offline; mechanism only, not
venue evidence: the move's exact timing inside the live gap is NOT recorded (no tick tape), so each fixture states
the jump time it assumes."""
from __future__ import annotations

import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src.l5_pmus_transport import RateLimiter
from tests import test_l5_btc5m_maker_hybrid as H

PDA = X.PREDECISION_ACCOUNT_ENV
F2 = "L5_BTC5M_STALE_REFUSAL_RECOMPUTE"
MHP = json.dumps({"ladder_mode": "CYCLE", "ld_max_adds": 1, "pair_ceiling": "0.96", "completion_ceiling": "0.98",
                  "rung_margins": ["0.04", "0.06", "0.12"]})
#: the execution switches of go26/C99_1400 (non-secret feature file), as far as this driver exercises them
C99 = {"L5_BTC5M_PRESEND_BOOK_REFRESH": "ON", "L5_BTC5M_OPEN_PAIR_OR_SKIP": "ON",
       "L5_BTC5M_OPEN_PAIR_PREVALIDATE": "ON", "L5_BTC5M_PRESEND_TOUCH_TOL_TICKS": "1,2",
       "L5_BTC5M_MH_INIT_PAIR_PREVALIDATE": "ON", "L5_BTC5M_OPEN_SIBLING_RESYNC": "ON"}
RTT_S = 0.15
#: recorded (decision UP bid/ask) -> (UP bid/ask at pre-send / step end), STEP lines 2026-12-15
W1400 = (("0.46", "0.47"), ("0.43", "0.44"))
W1405 = (("0.45", "0.47"), ("0.57", "0.58"))
W1415 = (("0.53", "0.55"), ("0.61", "0.62"))


class Jump:
    """The decision book until `j_s` after the window's first decision, then the recorded fresh book."""

    def __init__(self, pair, j_s):
        self.b0, self.b1, self.j_s, self.t_dec = pair[0], pair[1], j_s, None

    def __call__(self, t):
        b, a = self.b0 if self.t_dec is None or t < self.t_dec + self.j_s else self.b1
        return {"bid": D(b), "ask": D(a), "age_s": 0.1}


def _pace(sim, lim):
    v, t0 = sim.venue, H.F.T0.timestamp()
    st = {"drained": False}
    for name, write in (("open_orders", False), ("positions", False), ("account", False), ("order", False),
                        ("submit", True), ("cancel", True)):
        if not (name in vars(v) or any(name in vars(c) for c in type(v).__mro__)):
            continue
        f = getattr(v, name)

        def w(*a, __f=f, __w=write, __n=name, **k):
            if not st["drained"] and sim.clock() >= t0:
                #: the window-boundary reads (fees, reconcile, settle) have emptied the bucket
                st["drained"] = True
                lim.tokens, lim.last_t = 0.0, sim.clock()
            lim.before(write=__w)
            sim.clock.sleep(RTT_S)
            sim.reads.append((round(sim.clock() - t0, 3), __n))
            return __f(*a, **k)
        setattr(v, name, w)


def _run(tmp_path, mp, path, extra=None):
    for k, v in C99.items():
        mp.setenv(k, v)
    for k in (PDA, F2):
        mp.delenv(k, raising=False)
    for k, v in (extra or {}).items():
        mp.setenv(k, v)
    sim = H._msim(tmp_path, mp, path=path, params=MHP)
    sim.reads, sim.marks = [], []
    t0 = H.F.T0.timestamp()
    _pace(sim, RateLimiter(rps=1.5, burst=4.0, now_fn=sim.clock, sleep_fn=sim.clock.sleep))
    real = sim.ex.step

    def step(**k):
        if isinstance(path, Jump) and path.t_dec is None:
            path.t_dec = sim.clock() - t0
        sim.marks.append(("decision", round(sim.clock() - t0, 3)))
        pq = getattr(sim.ex, "presend_quote", None)
        if pq is not None and not getattr(pq, "_w", False):
            def q(__pq=pq):
                sim.marks.append(("presend", round(sim.clock() - t0, 3)))
                return __pq()
            q._w = True
            sim.ex.presend_quote = q
        return real(**k)
    sim.ex.step = step
    sim.session.run()
    return sim


def _first_gap(sim):
    """decision -> first pre-send read of the first opening attempt (virtual seconds)."""
    d = next(t for k, t in sim.marks if k == "decision")
    p = next(t for k, t in sim.marks if k == "presend")
    return round(p - d, 3)


def _opening(sim):
    return [(s["side"], D(str(s["price"])), s.get("post_only")) for s in sim.venue.sent[:2]]


def _aborts(sim):
    return [a.get("why") for st in sim.steps()[:1] for a in (st.get("presend_aborted") or ())]


# ------------------------------------------------------------------ switch
def test_switch_is_exact_on(monkeypatch):
    monkeypatch.delenv(PDA, raising=False)
    assert X.predecision_account_on() is False
    for v in ("on", "1", "YES", "true", " ", "ON2"):
        monkeypatch.setenv(PDA, v)
        assert X.predecision_account_on() is False, v
    monkeypatch.setenv(PDA, " ON ")
    assert X.predecision_account_on() is True


# ------------------------------------------------------- latency (the cause)
def test_c99_reproduces_the_live_gap_and_the_1405z_refusal(tmp_path, monkeypatch):
    """C99 settings, drained limiter: the account reads of both legs sit between decision and pre-send (live
    2.51 s at 1415z; 2.50 s decision->POST at 0215z on 455e6e7f). The book moves 1 s after the decision, as
    recorded at 1405z: the set is withheld exactly as live (UP TOUCH_MOVED 0.45->0.57, DOWN WOULD_CROSS)."""
    sim = _run(tmp_path, monkeypatch, Jump(W1405, 1.0))
    assert _first_gap(sim) >= 2.0
    assert sorted(_aborts(sim)) == ["PRESEND_TOUCH_MOVED", "PRESEND_WOULD_CROSS"]
    first = sim.steps()[0]
    assert first["placed"] == []
    pa = {a["side"]: a for a in first["presend_aborted"]}
    assert (pa["UP"]["own_bid_at_decision"], pa["UP"]["own_bid_now"]) == ("0.45", "0.57")
    assert (pa["DOWN"]["price"], pa["DOWN"]["own_ask_now"]) == ("0.52", "0.43")


def test_switch_moves_the_reads_before_the_decision(tmp_path, monkeypatch):
    sim = _run(tmp_path, monkeypatch, Jump(W1405, 1.0), {PDA: "ON"})
    assert _first_gap(sim) < 0.1
    first = sim.steps()[0]
    assert first["predecision_account"]["primed"] is True


@pytest.mark.parametrize("pair", [W1400, W1405, W1415], ids=["1400z", "1405z", "1415z"])
def test_previously_admissible_opening_stays_admissible_when_the_book_is_unchanged_at_send(
        tmp_path, monkeypatch, pair):
    """Equivalent safe condition: the book is still the decision book when the (now immediate) pre-send read
    happens. Both legs are POSTed post-only, at the unchanged maker-hybrid prices, under the touch."""
    with monkeypatch.context() as mp:
        base = _run(tmp_path / "off", mp, Jump(pair, 1.0))
    with monkeypatch.context() as mp:
        on = _run(tmp_path / "on", mp, Jump(pair, 1.0), {PDA: "ON"})
    assert base.steps()[0]["placed"] == []                         # the live loss, reproduced
    sent = _opening(on)
    assert sorted(s for s, _p, _po in sent) == ["DOWN", "UP"]
    assert all(po is True for _s, _p, po in sent)
    want = {w["side"]: D(w["price"]) for w in on.steps()[0]["maker_hybrid"]["plan"]["want"]}
    assert {s: p for s, p, _po in sent} == want                     # prices are the planner's, unchanged
    b, a = D(pair[0][0]), D(pair[0][1])
    own_ask = {"UP": a, "DOWN": D(1) - b}
    assert all(p < own_ask[s] for s, p, _po in sent)                # never at or through the ask


@pytest.mark.parametrize("pair", [W1400, W1405, W1415], ids=["1400z", "1405z", "1415z"])
def test_a_book_that_already_moved_before_the_send_is_still_refused(tmp_path, monkeypatch, pair):
    """Unsafe condition: the move happens before the pre-send read even with the switch. The unchanged
    pre-send check still withholds the pair (WOULD_CROSS / TOUCH_MOVED); nothing crossing is sent."""
    sim = _run(tmp_path, monkeypatch, Jump(pair, 0.0), {PDA: "ON"})
    first = sim.steps()[0]
    assert first["placed"] == [] and _aborts(sim)
    assert set(_aborts(sim)) <= {"PRESEND_TOUCH_MOVED", "PRESEND_WOULD_CROSS", "PRESEND_SIBLING_STALE"}


def test_with_f2_both_legs_are_repriced_on_one_fresh_book_and_sent_1405z(tmp_path, monkeypatch):
    """Switch + F2 recompute: after the refusal both legs are re-derived through the unchanged decision path on
    one fresh verified read and both are sent post-only, under the fresh touch (UP bid 0.57, DOWN bid 0.42)."""
    sim = _run(tmp_path, monkeypatch, Jump(W1405, 0.0), {PDA: "ON", F2: "ON"})
    steps = sim.steps()
    assert steps[0]["placed"] == []
    assert steps[1].get("stale_recompute", {}).get("kind") == "STALE_REFUSAL_RECOMPUTE"
    sent = _opening(sim)
    assert sorted(sent) == [("DOWN", D("0.40"), True), ("UP", D("0.55"), True)]
    #: the recompute's own decision -> pre-send gap is the in-process work only
    decs = [t for k, t in sim.marks if k == "decision"]
    pres = [t for k, t in sim.marks if k == "presend"]
    assert pres[2] - decs[1] < 0.1


def test_f2_alone_pays_the_account_reads_again(tmp_path, monkeypatch):
    sim = _run(tmp_path, monkeypatch, Jump(W1405, 0.0), {F2: "ON"})
    decs = [t for k, t in sim.marks if k == "decision"]
    pres = [t for k, t in sim.marks if k == "presend"]
    assert pres[2] - decs[1] >= 1.0


def test_1415z_reprice_is_refused_by_the_open_band(tmp_path, monkeypatch):
    """Recorded 1415z: the fresh UP mid (~0.615) is above the 0.40-0.60 opening band, so the re-derived set
    is refused by the unchanged band; the switch never widens admission."""
    sim = _run(tmp_path, monkeypatch, Jump(W1415, 0.0), {PDA: "ON", F2: "ON"})
    steps = sim.steps()
    assert steps[0]["placed"] == []
    assert steps[1].get("stale_recompute", {}).get("kind") == "STALE_REFUSAL_RECOMPUTE"
    assert steps[1]["maker_hybrid"]["plan"]["opening"].get("why") == "OUTSIDE_OPEN_BAND"
    assert [s for s in sim.venue.sent if s.get("reason") == H.WW.REASON] == []


# ----------------------------------------------------- executor unit checks
from tests.test_l5_btc5m_step_account_snapshot import Counting  # noqa: E402
from tests.test_l5_btc5m_execution import Rig, armed, clean_env, rig  # noqa: E402,F401


def test_prime_is_consumed_by_one_step_and_reused_inside_it(tmp_path, armed, monkeypatch):
    monkeypatch.setenv(PDA, "ON")
    r = Rig(tmp_path, venue=Counting())
    assert r.ex.prime_step_account()["primed"] is True
    assert r.venue.calls == {"open_orders": 1, "positions": 1}
    r.step()
    assert r.venue.calls == {"open_orders": 1, "positions": 1}          # the step read nothing more
    assert r.ex._step_acct_rows is None and getattr(r.ex, "_primed_acct", None) is None
    r.ex.account_exposure()                          # no snapshot left over: reads the venue again
    assert r.venue.calls == {"open_orders": 2, "positions": 2}


def test_a_stale_prime_is_not_used(tmp_path, armed, monkeypatch):
    monkeypatch.setenv(PDA, "ON")
    r = Rig(tmp_path, venue=Counting())
    r.ex.prime_step_account()
    r.tick(X.STEP_ACCOUNT_SNAPSHOT_MAX_AGE_S + 0.01)
    r.step()
    assert r.venue.calls["open_orders"] == 2


def test_a_failed_prime_is_never_cached(tmp_path, armed, monkeypatch):
    monkeypatch.setenv(PDA, "ON")
    r = Rig(tmp_path, venue=Counting())
    r.venue.account_error = ConnectionError("down")
    out = r.ex.prime_step_account()
    assert out["primed"] is False and getattr(r.ex, "_primed_acct", None) is None
    r.venue.account_error = None
    assert r.ex.account_exposure()["unknown"] is False


def test_foreign_rows_from_the_prime_are_still_charged(tmp_path, armed, monkeypatch):
    monkeypatch.setenv(PDA, "ON")
    r = Rig(tmp_path, venue=Counting())
    r.venue.extra_open = [{"id": "f1", "clientOrderId": "l5f-" + "c" * 24, "marketSlug": "other-market",
                           "qty": "0.6", "remainingQuantity": "0.4"}]
    r.ex.prime_step_account()
    r.ex._step_acct_armed = True
    pa = r.ex._primed_acct
    r.ex._step_acct_rows = (pa[0], pa[1], pa[2])
    a = r.ex.account_exposure()
    assert a["rows_source"] == "STEP_SNAPSHOT" and a["other_usd"] == D("0.40") and a["unknown"] is False


def test_off_prime_reads_nothing(tmp_path, armed, monkeypatch):
    monkeypatch.delenv(PDA, raising=False)
    r = Rig(tmp_path, venue=Counting())
    assert r.ex.prime_step_account() == {"primed": False, "why": "OFF"}
    assert r.venue.calls == {}


@pytest.mark.parametrize("flag", ["", "ON"])
def test_step_places_the_same_order_on_and_off(tmp_path, armed, monkeypatch, flag):
    monkeypatch.setenv(PDA, flag)
    r = Rig(tmp_path, venue=Counting())
    if flag:
        r.ex.prime_step_account()
    rep = r.step()
    assert rep["action"] == "OPEN_FAVORITE"
    assert r.sent() == [("UP", D("0.58"), D("0.17"))]


class TestReportedBuyingPower:
    """REPORTED foreign mode: the buying-power read is primed too, and the unchanged cash check still refuses on
    it (ACCOUNT_CASH_SHORT); an unreadable primed figure is not cached and the step reads for itself."""

    @pytest.fixture(autouse=True)
    def _parser(self, monkeypatch):
        from src.l5_pmus_transport import PmusTransport
        from tests.test_l5_btc5m_execution import Venue
        monkeypatch.setattr(Venue, "buying_power", staticmethod(PmusTransport.buying_power), raising=False)

    def _rig(self, tmp_path, monkeypatch, cash):
        from tests.test_l5_btc5m_execution import place, scripted
        monkeypatch.setenv(PDA, "ON")
        monkeypatch.setenv(X.FOREIGN_EXPOSURE_ENV, "REPORTED")
        r = Rig(tmp_path, venue=Counting())
        n = {"k": 0}

        def account():
            n["k"] += 1
            return {"balances": [{"buyingPower": cash}]}
        r.venue.account = account
        scripted(monkeypatch, place())
        return r, n

    def test_primed_cash_is_used_once_read(self, tmp_path, armed, monkeypatch):
        r, n = self._rig(tmp_path, monkeypatch, "500.00")
        assert r.ex.prime_step_account()["buying_power"] is True and n["k"] == 1
        rep = r.step()
        assert len(rep["placed"]) == 1 and n["k"] == 1
        assert rep["exposure"]["buying_power_source"] == "PREDECISION_SNAPSHOT"
        assert rep["exposure"]["buying_power_usd"] == "500.00"

    def test_primed_cash_short_still_refuses(self, tmp_path, armed, monkeypatch):
        r, n = self._rig(tmp_path, monkeypatch, "0.01")
        r.ex.prime_step_account()
        rep = r.step()
        assert [x["reason"] for x in rep["refused"]] == ["ACCOUNT_CASH_SHORT"] and r.venue.sent == []

    def test_stale_primed_cash_is_read_again(self, tmp_path, armed, monkeypatch):
        r, n = self._rig(tmp_path, monkeypatch, "500.00")
        r.ex.prime_step_account()
        r.tick(X.STEP_ACCOUNT_SNAPSHOT_MAX_AGE_S + 0.01)
        rep = r.step()
        assert n["k"] == 2 and "buying_power_source" not in rep["exposure"]
