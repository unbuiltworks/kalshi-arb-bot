"""Offline controls for second moves in the flat-opening retry only."""
from decimal import Decimal as D

import pytest

from tests.l5_btc5m_research_session import research_session  # noqa: F401

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_open_presend_redecide as RD

SW = X.OPEN_REDECIDE_STABLE_ENV
VETO = X.OPEN_REDECIDE_UNSTABLE


def quote(b, a):
    return {"ok": True, "bid": D(b), "ask": D(a)}


@pytest.mark.parametrize("b,a,b2,a2,held", [
    # Dec 22 last judging read and full read from the STEP records.
    (".46", ".47", ".50", ".51", True),   # 14:55
    (".57", ".58", ".53", ".54", True),   # 15:00
    (".58", ".59", ".58", ".59", False),  # unchanged
    (".65", ".66", ".65", ".67", False),
    # Directional tolerance on both bids, including a spread change.
    (".41", ".47", ".43", ".47", False),
    (".41", ".47", ".40", ".47", False),
    (".41", ".47", ".39", ".47", True),
    (".41", ".47", ".41", ".49", True),
    (".41", ".47", ".41", ".45", False),
    (".41", ".47", ".41", ".44", True),
])
def test_opposite_bid_and_both_directions(monkeypatch, b, a, b2, a2, held):
    monkeypatch.setenv(X.PRESEND_TOL_ENV, "1,2")
    why = X._opening_motion_fault([quote(b, a)] * 2, quote(b2, a2), 2)
    assert bool(why) is held
    if held:
        assert why["why"] == VETO and why["detail"] == "TOUCH_MOVED_AGAIN"


@pytest.mark.parametrize("bad", [None, {}, {"ok": False}, {"ok": True, "bid": ".5"},
                                 quote(".51", ".51"), quote("NaN", ".61"),
                                 quote(".55", ".51"), quote("0", ".51")])
def test_cannot_select_only_the_last_good_read(monkeypatch, bad):
    monkeypatch.setenv(SW, "ON")
    calls = []
    r = RD.check(RD.FakeEx(take=lambda: calls.append(True)), fresh=[bad, RD.FRESH[1]])
    assert r["why"] == VETO and not calls


def test_all_samples_must_agree(monkeypatch):
    monkeypatch.setenv(X.PRESEND_TOL_ENV, "1,2")
    a, b, c = (quote(x, ".60") for x in (".40", ".42", ".43"))
    assert X._opening_motion_fault([a], a, 2)["why"] == VETO
    assert X._opening_motion_fault([a, b], c, 2)["from_sample"] == 0
    assert X._opening_motion_fault([a, b], a, 2)["from_sample"] == 1
    monkeypatch.setenv(X.PRESEND_TOL_ENV, "bad")
    assert X._opening_motion_fault([a, a], b, 2)["why"] == VETO


@pytest.mark.parametrize("flag", [None, "OFF", "on", " ON", "ON"])
@pytest.mark.parametrize("up", [True, False])
@pytest.mark.parametrize("early", [False, True])
def test_flat_reprice_runner_no_immediate_retry(tmp_path, monkeypatch, flag, up, early):
    monkeypatch.setenv(X.OPEN_PRECLAIM_ENV, "ON" if early else "OFF")
    claims = []
    claim = X.AUTH.claim_btc5m_submission

    def track(*args, **kwargs):
        claims.append(True)
        return claim(*args, **kwargs)

    monkeypatch.setattr(X.AUTH, "claim_btc5m_submission", track)
    # Production runner/executor, synthetic books. Force an initial move,
    # then a second move while the executor obtains its replacement book.
    if flag is None:
        monkeypatch.delenv(SW, raising=False)
    else:
        monkeypatch.setenv(SW, flag)
    dec, judge = RD.e2e_books()[0]
    shift = D(".04") if up else D("-.04")
    full = tuple(x + shift for x in judge)
    sim, sc, srr = RD.run(tmp_path, monkeypatch, flag="ON", decisions=[dec, full],
                          presend=[judge, judge, full, full], redecide=[full])
    first = sim.steps()[0]
    r = first["open_redecide"]
    t = next(e[1] for e in sc.events if e[0] == "decision")
    sent = [e for e in sc.events if e[0] == "submit" and e[1] == t]
    if flag == "ON":
        assert r["why"] == VETO and not sent and not first.get("placed")
        # The step records either veto. The stale-refusal counter only
        # sees actual aborts. An early veto has no ticket or ledger row.
        assert bool(r.get("before_claim")) is early
        assert len(claims) == (2 if early else 4)  # includes next ordinary pair
        if early:
            assert VETO not in srr["held"]
            assert not first.get("presend_aborted_set")
        else:
            assert srr["held"].get(VETO) == 1
        assert not srr["open_redecides"] and not srr["n"]
        assert not any(step.get("stale_recompute") for step in sim.steps())
        assert RD.first_submit(sc)[1] == t + 5  # ordinary decision, no stale retry
        assert len(RD.aborted(sim)) == (0 if early else 2)
        assert all(row["state"] == X.CANCELLED and not row.get("venue_order_id")
                   and D(row["filled_qty"]) == 0 for row in RD.aborted(sim))
    else:
        assert r["placed"] and sorted(e[2] for e in sent) == ["DOWN", "UP"]


def test_stable_retry_still_checks_both_legs(tmp_path, monkeypatch):
    monkeypatch.setenv(SW, "ON")
    dec, judge = RD.e2e_books()[0]
    sim, sc, srr = RD.run(tmp_path, monkeypatch, flag="ON", decisions=[dec],
                          presend=[judge]*4)
    r = sim.steps()[0]["open_redecide"]
    assert r["placed"] and srr["open_redecides"] == 1
    first = RD.first_submit(sc)
    assert len([e for e in sc.events if e[0] == "presend" and e[1] <= first[1]]) == 4


def test_unrelated_holds_are_unchanged():
    st = {"cfg": {}}
    for rep in (None, {}, {"winwin": None}, {"winwin": {"open_redecide": {"why": "OTHER"}}}):
        assert RUN.stale_recompute_refusal(None, st, 0, {}, rep, [], 0) == "NOT_A_STALE_BOOK_REFUSAL"


@pytest.mark.parametrize("lag", [3, 999])
def test_inventory_recovery_still_waits_for_confirmation(tmp_path, monkeypatch, lag):
    from tests import test_l5_btc5m_integrated_prod as IP
    monkeypatch.setattr(RUN, "emit", lambda *a, **kw: None)
    env = {**IP.CAND, SW: "ON", X.OPEN_PRESEND_REDECIDE_ENV: "ON",
           X.CANCEL_RECONCILE_ENV: "ON"}
    sim = IP.prod_run(tmp_path, monkeypatch, IP.FLAT, env,
                      fill_at=[(7.4, "DOWN")], cancel_lag=lag)
    first = next(t for t, f in IP.fb(sim) if f["outcome"] == "CANCEL_PENDING")
    assert not sim.unconfirmed_cross
    if lag == 999:
        assert not IP.W.takers(sim)
    else:
        IP.invariants(sim)
        assert IP.taker_terms(sim)[0] - first == pytest.approx(1)
