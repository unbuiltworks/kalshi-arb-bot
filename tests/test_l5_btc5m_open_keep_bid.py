"""Synthetic one-leg fill followed by a short reversal or continued drift."""
from decimal import Decimal as D

import pytest

from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_three_window_recovery_review import lane  # noqa: F401


def profile(lane, flag):
    return dict(lane, L5_BTC5M_OPEN_KEEP_BID=flag,
                L5_BTC5M_WHOLEPOS_SURPLUS_PARAMS='{"open_pair_ceiling":"0.98"}',
                L5_BTC5M_WHOLEPOS_SURPLUS="ON", L5_BTC5M_WHOLEPOS_SIZING="ON",
                L5_BTC5M_OPEN_PATIENT_WAIT_S="30", L5_BTC5M_OPEN_MOVE_FROM_FILL="ON",
                L5_BTC5M_SIMUL_OPEN="ON")


def exercise(tmp_path, settings, mirror=False, bounce=True, mismatch=False):
    end = .53 if bounce else .45
    path = [(0, .50), (10, .50), (15, .45), (24, .45), (27, end), (300, end)]
    if mirror:
        path = [(t, round(1-p, 2)) for t, p in path]

    def prepare(sim):
        if mismatch:
            read = sim.venue.order

            def order(oid):
                row = read(oid)
                if row["state"] == "ORDER_STATE_NEW":
                    return dict(row, leavesQuantity=".25")
                return row
            sim.venue.order = order

    r = A.run_scenario(settings, "maker", path, conservative=D(".7604"),
                       venue=D("20.7"), workdir=str(tmp_path), prepare=prepare)
    assert r["preflight"] == "PASSED" and r["reconcile"]["qty_match"]
    assert not r["first_reservation_refusal"]
    assert all(D(o["qty"]) <= D(".50") for o in r["orders"])
    return r


@pytest.mark.parametrize("mirror", [False, True])
def test_original_sibling_catches_bounce(tmp_path, lane, mirror):
    old = exercise(tmp_path, profile(lane, "OFF"), mirror)
    assert any(o["price"] == "0.41" for o in old["orders"])
    assert min(map(D, old["reconcile"]["ledger_qty"].values())) == 0
    new = exercise(tmp_path, profile(lane, "ON"), mirror)
    assert all(o["t"] <= 10 and o["post_only"] and D(o["price"]) == D(".49")
               for o in new["orders"])
    assert set(map(D, new["reconcile"]["ledger_qty"].values())) == {D(".50")}


@pytest.mark.parametrize("flag,mismatch", [("ON", True), ("on", False)])
def test_no_hold_without_confirmed_size_or_opt_in(tmp_path, lane, flag, mismatch):
    r = exercise(tmp_path, profile(lane, flag), mismatch=mismatch)
    assert any(o["price"] == "0.41" for o in r["orders"])


def test_hold_expires(tmp_path, lane):
    r = exercise(tmp_path, profile(lane, "ON"), bounce=False)
    later = [o for o in r["orders"] if o["t"] > 10]
    assert later and 41 <= later[0]["t"] <= 55


def test_flat_pair_survives_first_refresh_then_fill(tmp_path, lane):
    from tests.test_l5_btc5m_prepair_coverage import maker
    with pytest.MonkeyPatch.context() as mp:
        template = maker.__wrapped__(mp)
    settings = profile(lane, "ON")
    for key in ("KEEP_VALID_RESTING", "WINWIN_SEED_PARAMS", "WW_FILL_REASSESS", "WW_PAYOFF_SLOTS"):
        settings["L5_BTC5M_" + key] = template["L5_BTC5M_" + key]
    r = exercise(tmp_path, settings)
    assert len(r["orders"]) == 2
    assert all(o["t"] == 0 and D(o["price"]) == D(".49") for o in r["orders"])
    assert set(map(D, r["reconcile"]["ledger_qty"].values())) == {D(".50")}
