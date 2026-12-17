"""PARTIAL OPENING RECOVERY and the scaled-stage gross cap (owner, issue #251, 2026-12-17 12:50Z). OFFLINE.

Regression strands from the live logs: 1025z (stage 5, five contracts), 0145z and 0315z (1x). Book values are
the logged touch; nothing here is evidence about venue depth or economics."""
from __future__ import annotations

from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_taker_open as TO

HAIRCUT = D("0.25")
COEF = D("0.11")
CFG5 = {"pair_cap": D("1.15"), "max_open_loss_usd": D("0.40"), "pair_ceiling_all_in": D("1.15")}
PC = D("0.08")


def ok_risk(legs):
    return True, None


def up_book(ask, depth):
    """UP offers `depth` shares at `ask` (own terms), with a deep book behind at 0.99."""
    return {"ask_rungs": {"UP": [[str(ask), str(depth)]], "DOWN": [["0.50", "100"]]}}


def partial(book, *, gap="5", heavy="0.37", spent="0", working="0", cfg=CFG5, room="3", risk=ok_risk):
    return TO.plan_light_partial(
        book=book, cfg=cfg, light="UP", gap=D(gap), heavy_avg=D(heavy), room_usd=D(room), coef=COEF,
        slip_ticks=0, haircut=HAIRCUT, min_qty=D("0.01"), risk_ok=risk, spent_usd=D(spent),
        working_light_qty=D(working), venue_rounding=True, per_contract=PC)


# ------------------------------------------------------------------ 1025z (five contracts)
def test_1025z_102552_full_five_eligible():
    r = partial(up_book("0.68", "393.74"))
    assert r["ok"] and r["legs"][0][1] == D("5.00") and r["legs"][0][2] == D("0.68")
    #: fee rounded once on 5: 0.11 x 5 x 0.68 x 0.32 = 0.11968 -> 0.12 (venue rounding)
    assert D(r["fee"]) == D("0.12")
    assert D(r["charge_usd"]) == D("0.37")                      # 5 x 0.05 + 0.12
    assert D(r["loss_per_contract"]) == D("0.074")
    assert "partial_of_gap" not in r


def test_1025z_102552_gross_risk_binds_largest_passing_q():
    #: a risk check admitting at most 3.00 gross of light notional: the largest passing q is taken
    def risk(legs):
        return (legs[0][1] * legs[0][2] <= D("3.00")), "GROSS"
    r = partial(up_book("0.68", "393.74"), risk=risk)
    assert r["ok"] and r["legs"][0][1] == D("4.41") and r.get("partial_of_gap")


@pytest.mark.parametrize("ask,why", [("0.71", "LOSS_ABOVE_PER_CONTRACT"), ("0.80", "LIGHT_ABOVE_CAP"),
                                     ("0.75", "LOSS_ABOVE_PER_CONTRACT"), ("0.82", "LIGHT_ABOVE_CAP")])
def test_1025z_later_ticks_refuse(ask, why):
    r = partial(up_book(ask, "393.74"))
    assert not r["ok"] and r["why"] == why


def test_1025z_102657_only_depth_above_cap_refuses():
    r = partial(up_book("0.99", "4"))
    assert not r["ok"] and r["why"] == "LIGHT_ABOVE_CAP"


# ------------------------------------------------------------------ 0145z / 0315z (1x)
CFG1 = {"pair_cap": D("1.15"), "max_open_loss_usd": D("0.08"), "pair_ceiling_all_in": D("1.15")}


def down_book(ask):
    #: DOWN takes 1 - UP bid
    b = str(D(1) - D(ask))
    return {"bid": b, "ask": str(D(b) + D("0.01")), "bid_shares": "100", "ask_shares": "100"}


def light_1x(heavy, ask):
    return TO.plan_light(book=down_book(ask), cfg=CFG1, light="DOWN", gap=D("1"), heavy_avg=D(heavy),
                         held_cost_usd=D(heavy), matched_after=D("1"), room_usd=D("3"), coef=COEF,
                         slip_ticks=0, haircut=HAIRCUT, risk_ok=ok_risk, venue_rounding=True,
                         per_contract=PC)


def partial_1x(heavy, ask):
    return TO.plan_light_partial(book=down_book(ask), cfg=CFG1, light="DOWN", gap=D("1"),
                                 heavy_avg=D(heavy), room_usd=D("3"), coef=COEF, slip_ticks=0,
                                 haircut=HAIRCUT, min_qty=D("0.01"), risk_ok=ok_risk,
                                 venue_rounding=True, per_contract=PC)


@pytest.mark.parametrize("ask", ["0.78", "0.84", "0.90"])
def test_0145z_refuses_whole_and_partial(ask):
    assert not light_1x("0.32", ask)["ok"]
    assert not partial_1x("0.32", ask)["ok"]


def test_0315z_refuses_loss_009():
    r = light_1x("0.26", "0.81")
    assert not r["ok"] and r["why"] == "LOSS_ABOVE_PER_CONTRACT"
    assert D(r["projected_loss_usd"]) == D("0.09")
    assert not partial_1x("0.26", "0.81")["ok"]


# ------------------------------------------------------------------ partial depth, cumulative allowance
def depth_book():
    #: 8 shares at 0.66 (2 usable at the 0.25 haircut), the rest at 0.75 (fails per contract)
    return {"ask_rungs": {"UP": [["0.66", "8"], ["0.75", "400"]], "DOWN": [["0.50", "100"]]}}


def test_depth_allows_two_of_five_buys_two():
    r = partial(depth_book())
    assert r["ok"] and r["legs"][0][1] == D("2.00") and r["legs"][0][2] == D("0.66")
    assert D(r["charge_usd"]) == D("0.11")                      # 2 x 0.03 + fee 0.05


def test_cumulative_allowance_never_exceeds_cap():
    first = partial(depth_book())
    spent = D(first["charge_usd"])
    #: carry it forward over several retries at 0.68; the cumulative never passes 0.40
    gap = D("3")
    for _ in range(10):
        r = partial(up_book("0.68", "393.74"), gap=str(gap), spent=str(spent))
        if not r["ok"]:
            assert r["why"] in ("LOSS_ABOVE_MAX", "NO_REMAINING_GAP")
            break
        spent += D(r["charge_usd"])
        gap -= r["legs"][0][1]
        assert spent <= D("0.40")
    assert spent <= D("0.40")
    #: spent already at the cap: nothing more
    r = partial(up_book("0.68", "393.74"), gap="3", spent="0.40")
    assert not r["ok"] and r["why"] == "LOSS_ABOVE_MAX"


def test_uncertain_order_counts_against_gap_no_overcompletion():
    r = partial(up_book("0.68", "393.74"), working="2")
    assert r["ok"] and r["legs"][0][1] == D("3.00")
    r = partial(up_book("0.68", "393.74"), working="5")
    assert not r["ok"] and r["why"] == "NO_REMAINING_GAP"


def test_recovery_charge_rounds_once():
    #: 5 x per-contract fees (0.11 x 0.68 x 0.32 = 0.0239 -> 0.02 each, 0.10) differ from once-on-5 (0.12)
    assert TO.recovery_fee(D("5"), D("0.68"), COEF, True) == D("0.12")
    assert TO.recovery_charge(D("5"), D("0.37"), D("0.68"), COEF, True) == D("0.37")
    assert TO.recovery_charge(D("1"), D("0.30"), D("0.50"), COEF, True) == D("0")   # never negative


def test_partial_flag_off(monkeypatch):
    assert TO.partial_recovery_on({})
    assert not TO.partial_recovery_on({TO.PARTIAL_RECOVERY_ENV: "OFF"})


# ------------------------------------------------------------------ executor helpers
class _Ex:
    _recovery_gross_cap = X.Btc5mExecutor._recovery_gross_cap
    _recovery_spent = X.Btc5mExecutor._recovery_spent
    _taker_open_rows = X.Btc5mExecutor._taker_open_rows

    def __init__(self, scaled, orders=None):
        self._scaled = scaled
        self._ledger = {"orders": orders or {}}

    def size_scaled(self):
        return self._scaled


def test_unscaled_gross_cap_is_the_reservation_cap():
    assert _Ex(False)._recovery_gross_cap(D("3"), None) == D("3")


def test_scaled_gross_cap_is_independent_gross(monkeypatch):
    monkeypatch.setattr(X.RESV, "aggregate_ceiling", lambda: D("7.50"))
    monkeypatch.setattr(X.PMODE, "envelope", lambda now=None: {"ok": True, "scope": {"max_aggregate_usd": D("7.50")}})
    monkeypatch.delenv(X.ACCOUNT_CAP_ENV, raising=False)
    assert _Ex(True)._recovery_gross_cap(D("3"), None) == D("7.50")
    monkeypatch.setenv(X.ACCOUNT_CAP_ENV, "6.00")
    assert _Ex(True)._recovery_gross_cap(D("3"), None) == D("6.00")
    monkeypatch.setattr(X.PMODE, "envelope", lambda now=None: {"ok": True, "scope": {"max_aggregate_usd": D("5")}})
    assert _Ex(True)._recovery_gross_cap(D("3"), None) == D("5")


def test_1025z_gross_525_within_scaled_gross_cap(monkeypatch):
    """CORRECTED (owner, 2026-12-17): the incident's reservation aggregate at 10:25:52 was 5.848, not 1.85 --
    DOWN 5 @0.37 filled (1.85) PLUS the UP makers still resting (5 @0.54 = 2.70, 2.20 @0.59 = 1.298; the
    $3.998 existing maker reservation). With the cross UP 5 @0.68 (3.40) that is 9.248 > the 7.50 gross cap:
    d42b1a57's scaled gross cap ALONE STILL REFUSES the full cross at risk_ok (and `_place` still folds the
    daily-loss room into its cap). 5.25 fits 7.50 only once the makers are withdrawn, confirmed terminal and
    the reservation re-synced -- L5_BTC5M_RESV_GROSS_LOSS_SPLIT (tests/test_l5_btc5m_resv_1025z_e2e.py)."""
    monkeypatch.setattr(X.RESV, "aggregate_ceiling", lambda: D("7.50"))
    monkeypatch.setattr(X.PMODE, "envelope", lambda now=None: {"ok": True, "scope": {"max_aggregate_usd": D("7.50")}})
    monkeypatch.delenv(X.ACCOUNT_CAP_ENV, raising=False)
    gc = _Ex(True)._recovery_gross_cap(D("3"), None)
    assert gc == D("7.50")
    agg = D("1.85") + D("5") * D("0.54") + D("2.20") * D("0.59")
    assert agg == D("5.848")
    assert agg + D("5") * D("0.68") == D("9.248") > gc                  # the incident: refused by d42b alone
    assert D("1.85") + D("3.40") == D("5.25") <= gc                     # only after withdrawal + re-sync


def test_recovery_spent_from_ledger_never_resets():
    rows = {
        "a": {"market": "M", "side": "UP", "reason": X.TAKER_OPEN_COMPLETE_REASON, "qty": "2", "price": "0.66",
              "filled_qty": "2", "state": "FILLED"},
        "b": {"market": "M", "side": "UP", "reason": X.TAKER_OPEN_COMPLETE_REASON, "qty": "2", "price": "0.68",
              "filled_qty": "0", "state": X.UNCERTAIN},
        "c": {"market": "M", "side": "UP", "reason": X.TAKER_OPEN_COMPLETE_REASON, "qty": "1", "price": "0.68",
              "filled_qty": "0", "state": "CANCELLED"},
    }
    sp = _Ex(True, rows)._recovery_spent("M", "UP", D("0.37"), COEF, True, (X.TAKER_OPEN_COMPLETE_REASON,))
    #: a: 2 x 0.03 + 0.05 = 0.11; b (uncertain, worst case filled at limit): 2 x 0.05 + 0.05 = 0.15; c: nothing
    assert sp["spent_usd"] == D("0.26") and sp["working_light_qty"] == D("2")
    rows["d"] = {"market": "M", "side": "UP", "reason": X.TAKER_OPEN_COMPLETE_REASON, "qty": None,
                 "price": "0.68", "state": "FILLED"}
    assert _Ex(True, rows)._recovery_spent("M", "UP", D("0.37"), COEF, True,
                                           (X.TAKER_OPEN_COMPLETE_REASON,))["spent_usd"] is None
