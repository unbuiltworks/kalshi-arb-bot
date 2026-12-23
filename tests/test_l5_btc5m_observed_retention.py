"""S04, S06-S09. Observed floors, out-of-order maker fills and reversals.
Historical quantities and prices, then hypothetical orders on a fake venue.
No replayed profit attributed to a changed decision.
"""
from decimal import Decimal as D
import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as W
from tests import test_l5_btc5m_accum_e2e as A
from tests.test_l5_btc5m_execution import MARKET, Rig
from tests.test_l5_btc5m_integrated_prod import clean  # noqa: F401

# Dec 22 02:55 UTC. The UP .08 was created between DOWN .02 and .04,
# but did not fill until after the next three DOWN orders. No commission.
LOTS = [("UP",".50",".20"), ("DOWN",".50",".70"), ("UP",".11",".13"),
        ("DOWN",".02",".68"), ("UP",".08",".13"), ("DOWN",".04",".61"),
        ("DOWN",".02",".71"), ("DOWN",".01",".74"), ("DOWN",".10",".86")]
ORDER = [0,1,2,3,5,6,7,4]


def ledger(tmp_path, mp, on=True, fee="0"):
    mp.setenv(W.ENV, "ON" if on else "OFF")
    mp.setenv(W.PARAMS_ENV, '{"phased":2,"two_sided_open":true}')
    rig = Rig(tmp_path)
    def book(i, qty=None):
        s, size, price = LOTS[i]
        k = X.COID_PREFIX + "observed" + str(i)
        row = rig.ex._ledger["orders"].setdefault(k, dict(
            side=s, price=price, qty=size, filled_qty="0", filled_cost="0",
            venue_order_id="v"+str(i), market=MARKET, state=X.LIVE,
            post_only=True, created_at="2026-12-22T02:55:%02dZ" % i))
        oid = row["venue_order_id"]
        rig.venue.by_oid[oid] = dict(qty=size, side=s)
        rig.venue.fill(oid, qty)
        events = []
        assert rig.ex._read(k, events)["ok"]
        rig.ex._save()
        return events
    get = rig.venue.order
    mp.setattr(rig.venue, "order", lambda oid: dict(get(oid),
               commissionNotionalTotalCollected=fee if oid=="v0" else "0"))
    return rig, book


@pytest.mark.parametrize("restart", [False, True])
def test_order_placement_cannot_erase_a_confirmed_floor(tmp_path, monkeypatch, restart):
    rig, book = ledger(tmp_path, monkeypatch)
    for i in ORDER:
        book(i)
    if restart:
        rig.restart()
    e = rig.ex
    st = e._profit_lock_state(MARKET)
    assert st["ok"]
    assert W.high_water(st["fills"]) == D(".0557")
    risk = [("UP", D(".10"), D(".25"), D(0))]
    assert W.set_reserve_ok(qty=st["qty"], cost=st["cost"], pending=risk,
                            fills=st["fills"], cfg=W.config())
    assert not e._winwin_reserve_ok(st, risk, W.config(), None, {})
    assert st["ww_observed_peak"] == D(".0661")
    assert e._winwin_set_precheck(MARKET, rig.now, [
        dict(side="UP", qty=D(".10"), price=D(".25"))], {}, D(0), W.config())["why"] == "OBSERVED_RESERVE"
    # Partial release cannot spend the same surplus twice. A complement is
    # still allowed, even with the earlier UP order in the pending set.
    half = [("UP", D(".05"), D(".25"), D(0))]
    assert e._winwin_reserve_ok(st, half, W.config(), None, {})
    assert not e._winwin_reserve_ok(st, half+half, W.config(), None, {})
    comp = [("DOWN", D(".10"), D(".86"), D(0))]
    assert e._winwin_reserve_ok(st, comp+half, W.config(), None, {})
    book(8)
    assert e._profit_lock_state(MARKET)["ww_observed_peak"] == D(".0697")


def test_partial_duplicate_fee_and_corrupt_restart(tmp_path, monkeypatch):
    rig, book = ledger(tmp_path, monkeypatch, fee=".01")
    for i in ORDER[:-1]:
        book(i)
    assert book(4, ".03")[0]["qty"] == D(".03")
    assert book(4, ".03") == []
    assert book(4)[0]["qty"] == D(".05")
    assert rig.restart()._profit_lock_state(MARKET)["ww_observed_peak"] == D(".0561")
    bad = rig.disk()
    row = next(r for r in bad["orders"].values() if "ww_observed_peak" in r)
    row["ww_observed_peak"] = "NaN"
    with pytest.raises(ValueError):
        X.Btc5mExecutor._validated(bad)


def test_no_record_when_two_sided_mode_off(tmp_path, monkeypatch):
    rig, book = ledger(tmp_path, monkeypatch, on=False)
    for i in ORDER:
        book(i)
    assert all("ww_observed_peak" not in row for row in rig.disk()["orders"].values())


@pytest.mark.parametrize("reverse", [False, True])
def test_existing_runner_protects_surplus_through_drift_and_reversals(tmp_path, monkeypatch, reverse):
    # Synthetic venue, scripted fills, synthetic authorization and EV waiver.
    path = A.REVERSAL + [(180., ".3000", ".3200")] if reverse else A.NO_REVERSAL
    later = ([(150., "DOWN"), (165., "DOWN"), (205., "UP")] if reverse
             else [(90., "UP"), (110., "UP"), (130., "UP")])
    def setup(sim):
        send = sim.venue.submit
        sim.protected = []
        def submit(intent):
            state = sim.ex._profit_lock_state(A.F.M0)
            assert state["ok"]
            if "ww_observed_peak" in state:
                minimum = min(W.reserved(state["qty"], state["cost"], state["pending"]).values())
                sim.protected.append((state["ww_observed_peak"], minimum))
            return send(intent)
        sim.venue.submit = submit
    sim = A.run(tmp_path, monkeypatch, "BASE", A.TWO_RUNGS+later, rows=path, loop=True, setup=setup)
    A.safe(sim)
    assert sim.protected and all(low >= peak/2 for peak, low in sim.protected)
    assert [s for _, s, _, _ in sim.filled[2:]] == (["UP", "UP", "DOWN", "DOWN", "UP"]
                                                    if reverse else ["UP", "UP"])
    assert min(A.payoff(sim).values()) == D(".1448" if reverse else ".026")


def test_stricter_profit_keep_still_sizes_from_the_observed_peak(tmp_path, monkeypatch):
    from src import l5_btc5m_profit_keep as PK
    rig, book = ledger(tmp_path, monkeypatch)
    for i in ORDER:
        book(i)
    e = rig.restart()
    st = e._profit_lock_state(MARKET)
    cfg = dict(PK.DEFAULT, retain=D(".60"))
    leg = ("UP", D(".08"), D(".25"), D(0))
    assert e._winwin_reserve_ok(st, [leg], W.config(), None, {})
    k = e._profit_keep_state(st)
    assert k["hw"] == D(".0661")
    assert not PK.verdict(cfg, pending=[], cand=[leg], **k)["ok"]
    want = [dict(side="UP", qty=D(".08"), price=D(".25"))]
    out, _ = PK.shape(cfg, want, pending=[], **k, fee=D(0), min_qty=PK.MIN_QTY)
    assert out[0]["qty"] == D(".06")


def test_reconciled_fill_during_order_halt(tmp_path, monkeypatch):
    rig, book = ledger(tmp_path, monkeypatch)
    book(0)
    book(1, ".10")
    e = rig.ex
    rig.venue.read_error["v1"] = 1
    e.poll()
    assert e.halted_reason and not e._profit_lock_state(MARKET)["ok"]
    rig.venue.fill("v1")
    e.poll()
    assert not e.halted_reason
    assert rig.restart()._profit_lock_state(MARKET)["ww_observed_peak"] == D(".05")


def test_fee_correction_without_quantity_change(tmp_path, monkeypatch):
    rig, book = ledger(tmp_path, monkeypatch, fee=".01")
    book(0)
    book(1)
    assert rig.ex._profit_lock_state(MARKET)["ww_observed_peak"] == D(".04")
    get = rig.venue.order
    monkeypatch.setattr(rig.venue, "order", lambda oid: dict(get(oid), commissionNotionalTotalCollected="0"))
    assert book(0) == []
    assert rig.restart()._profit_lock_state(MARKET)["ww_observed_peak"] == D(".05")
