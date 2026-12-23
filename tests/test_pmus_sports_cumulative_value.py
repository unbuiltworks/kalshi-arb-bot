"""Moving cumulative execution prices on buys and reducing exits."""
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from src import pmus_micro_executor as MX
from src import pmus_sports_pnl as PNL
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_audit_starvation import eng  # noqa: F401


SLUG = "aec-nba-example"
OID = "example"


def seed(e, side, action):
    mk = e.b.m(SLUG)
    mk["pos"][side] = "3" if action == "SELL" else "0"
    mk["cost"][side] = "1.50" if action == "SELL" else "0"
    mk["orders"][OID] = {"filled": "0", "side": side, "qty": "3",
                         "px": "0.10" if action == "SELL" else "0.90",
                         "action": action, "stage": "rn1_open", "open": True}
    return mk


def status(side, qty, avg):
    price = D(avg) if side == "YES" else 1 - D(avg)
    row = {"outcomeSide": "OUTCOME_SIDE_" + side, "quantity": "3",
           "cumQuantity": qty, "avgPx": {"value": str(price)},
           "state": "ORDER_STATE_PARTIALLY_FILLED" if D(qty) < 3 else "ORDER_STATE_FILLED"}
    return M.Venue.status_from(SimpleNamespace(micro=MX), row)


@pytest.mark.parametrize("side", ["YES", "NO"])
@pytest.mark.parametrize("action", ["BUY", "SELL"])
@pytest.mark.parametrize("first,avg", [("0.40", "0.50"), ("0.60", "0.50")])
@pytest.mark.parametrize("restart", [True, False])
def test_cumulative_cost_once_even_at_cancel_or_restart(
        eng, tmp_path, monkeypatch, side, action, first, avg, restart):
    seed(eng, side, action)
    st = status(side, "1", first)
    eng._record_fill(SLUG, side, OID, st)
    eng._record_fill(SLUG, side, OID, st)
    eng.b.save()
    if restart:
        eng = M.Engine(eng.v, M.Book(tmp_path / "s.json"))
    seen = []
    monkeypatch.setattr(eng, "_markout_open", lambda *a: seen.append(a[4:6]))
    end = status(side, "3", avg)
    eng._record_fill(SLUG, side, OID, end)
    eng._record_fill(SLUG, side, OID, end)
    mk = eng.b.m(SLUG)
    assert D(mk["pos"][side]) == (3 if action == "BUY" else 0)
    assert D(mk["cost"][side]) == (D("1.50") if action == "BUY" else 0)
    row, = M.fills_doc(eng.b)["orders"]
    assert D(row["filled_cost"]) == D("1.50")
    assert D(row["price"]) == D(avg)
    assert D(row["filled_qty"]) == 3
    assert seen == ([((3 * D(avg) - D(first)) / 2, D(2))] if action == "BUY" else [])
    assert end["px"] == D(avg)


def test_repeating_decimal_uses_notional_directly(eng):
    mk = seed(eng, "YES", "BUY")
    for q, a in [("0.1", "0.80"), ("0.4", "0.45")]:
        eng._record_fill(SLUG, "YES", OID, status("YES", q, a))
    assert D(mk["cost"]["YES"]) == D("0.18")
    assert D(mk["orders"][OID]["fill_cost"]) == D("0.18")


@pytest.mark.parametrize("side", ["YES", "NO"])
def test_partial_terminal_cancel_seen_once(eng, side):
    mk = seed(eng, side, "BUY")
    eng._record_fill(SLUG, side, OID, status(side, "1", "0.40"))
    st = dict(status(side, "2", "0.45"), state="ORDER_STATE_CANCELED", open=False)
    for _ in range(2):
        eng._record_fill(SLUG, side, OID, st)
    assert D(mk["cost"][side]) == D("0.90")
    assert D(mk["pos"][side]) == 2


@pytest.mark.parametrize("qty,px", [
    ("2", "0.01"), ("2", "0.90"), ("2", "NaN"), ("2", "Infinity"),
    ("2", None), ("1", "0.41"), ("0.5", "0.40")])
def test_impossible_change_latches_before_book_mutation(eng, monkeypatch, qty, px):
    monkeypatch.setattr(M, "SAFETY_LATCH_ON", True)
    mk = seed(eng, "YES", "BUY")
    eng._record_fill(SLUG, "YES", OID, status("YES", "1", "0.40"))
    with pytest.raises(ValueError, match="unverified_cumulative_fill"):
        eng._record_fill(SLUG, "YES", OID, {"qty": D(qty), "px": D(px) if px else None})
    assert eng.b.d["safety_latch"]["why"] == "unverified_cumulative_fill"
    assert D(mk["pos"]["YES"]) == 1
    assert D(mk["cost"]["YES"]) == D("0.40")
    assert D(mk["orders"][OID]["fill_cost"]) == D("0.40")


@pytest.mark.parametrize("first,final", [("0.60", "0.40"), ("0.40", "0.60")])
def test_flat_exit_with_final_price_keeps_realized_cash(eng, first, final):
    mk = seed(eng, "YES", "SELL")
    mk["cost"]["YES"] = str(3 * D(first))
    eng._record_fill(SLUG, "YES", OID, status("YES", "3", final))
    assert not PNL.book_settled({SLUG: mk})["markets"]
    mk["settle_px"] = "1"
    out = PNL.book_settled({SLUG: mk})
    assert out["markets"] == 1
    assert out["settled_usd"] == 3 * (D(final) - D(first))


def test_old_partial_at_its_limit_can_finish(eng):
    mk = seed(eng, "YES", "BUY")
    mk["pos"]["YES"], mk["cost"]["YES"] = "1", "0.90"
    mk["orders"][OID]["filled"] = "1"
    eng._record_fill(SLUG, "YES", OID, status("YES", "3", "0.90"))
    assert D(mk["cost"]["YES"]) == D("2.70")
    assert D(mk["orders"][OID]["fill_cost"]) == D("2.70")


def test_legacy_partial_at_unknown_average_keeps_its_previous_record(eng, tmp_path, monkeypatch):
    monkeypatch.setattr(M, "SAFETY_LATCH_ON", True)
    mk = seed(eng, "YES", "BUY")
    mk["pos"]["YES"], mk["cost"]["YES"] = "1", "0.43"
    mk["orders"][OID]["filled"] = "1"
    with pytest.raises(ValueError, match="unverified_cumulative_fill"):
        eng._record_fill(SLUG, "YES", OID, status("YES", "3", "0.60"))
    saved = M.Book(tmp_path / "s.json")
    assert saved.d["safety_latch"]["why"] == "unverified_cumulative_fill"
    assert saved.m(SLUG)["orders"][OID]["filled"] == "1"
    assert "fill_cost" not in saved.m(SLUG)["orders"][OID]


@pytest.mark.parametrize("fault", ["oversell", "side", "quantity", "basis"])
def test_conflicting_fill_is_not_applied(eng, fault):
    mk = seed(eng, "YES", "SELL")
    if fault == "oversell":
        mk["pos"]["YES"] = "1"
    if fault == "side":
        mk["orders"][OID]["side"] = "NO"
    if fault == "quantity":
        mk["orders"][OID]["qty"] = "1"
    if fault == "basis":
        mk["orders"][OID]["fill_cost"] = "0.25"
    prev = dict(mk["pos"])
    with pytest.raises(ValueError, match="unverified_cumulative_fill"):
        eng._record_fill(SLUG, "YES", OID, status("YES", "2", "0.50"))
    assert mk["orders"][OID]["filled"] == "0"
    assert mk["pos"] == prev
