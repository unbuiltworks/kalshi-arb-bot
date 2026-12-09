"""dev/l5-coherent-safe (30 Nov): fail-closed durable book (default ON),
joint worst-case exposure in final_gate (PMUS_RN1_JOINT_EXPOSURE, default
off) and the risk block (PMUS_RN1_RISK_REPORT, default off). No network,
no orders."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_rn1_replica as RN1
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_two_sided import FakeVenue
from tests.test_pmus_durable_reservations import crash_mid_send

SPORT = "aec-nba-x"


@pytest.fixture(autouse=True)
def _clean():
    yield
    M._REGISTRY_SEEN.clear()


def engine(tmp_path, v=None):
    v = v or FakeVenue()
    return M.Engine(v, M.Book(tmp_path / "s.json")), v


def test_defaults():
    import os
    if os.getenv("PMUS_BOOK_FAIL_CLOSED") is None:
        assert M.BOOK_FAIL_CLOSED is True
    if os.getenv("PMUS_RN1_JOINT_EXPOSURE") is None:
        assert M.RN1_JOINT_EXPOSURE is False
    if os.getenv("PMUS_RN1_RISK_REPORT") is None:
        assert M.RN1_RISK_REPORT is False


def _seed_resting(tmp_path):
    e, v = engine(tmp_path)
    e.place(SPORT, "YES", D("0.44"), D("2"), "open")
    assert any(o["open"] for o in v.orders.values())
    return e, v


@pytest.mark.parametrize("bad", ["{not json", "[]", '{"markets": []}',
                                 '{"markets": {"x": {"pos": {"YES": "nan",'
                                 ' "NO": "0"}, "cost": {"YES": "0", '
                                 '"NO": "0"}}}}'])
def test_corrupt_state_refuses_new_orders_cancels_still_work(tmp_path, bad):
    e, v = _seed_resting(tmp_path)
    (tmp_path / "s.json").write_text(bad)
    e2, v2 = engine(tmp_path, v)          # restart: same venue
    assert e2.b.load_failed
    # never flat: the marker is on disk, the original copied aside
    d = json.loads((tmp_path / "s.json").read_text())
    assert d["book_load_failed"]["quarantine"]
    assert open(d["book_load_failed"]["quarantine"]).read() == bad
    n = v.n
    e2.place(SPORT, "NO", D("0.50"), D("1"), "open")
    e2.place(SPORT, "NO", D("0.50"), D("1"), "complete")
    e2.place("aec-other", "YES", D("0.40"), D("1"), "rn1_open")
    assert v.n == n                       # nothing sent
    assert e2.final_gate(SPORT, "NO", D("0.5"), D("1"), "rn1_open") == \
        "book_load_failed"
    # cancels work: the orphan sweep adopts and cancels the venue order
    # the lost book no longer knows
    oo = [{"id": oid, "marketSlug": o["slug"], "price": str(o["px"]),
           "quantity": str(o["qty"]), "manualOrderIndicator": "AUTOMATIC"}
          for oid, o in v.orders.items() if o["open"]]
    assert oo
    e2.orphan_sweep(oo)
    assert not any(o["open"] for o in v.orders.values())
    # a restart still refuses (durable marker)
    e3, _ = engine(tmp_path, v)
    assert e3.b.load_failed
    e3.place(SPORT, "NO", D("0.50"), D("1"), "open")
    assert v.n == n


def test_recovery_only_by_venue_reconciliation(tmp_path):
    e, v = engine(tmp_path)
    (tmp_path / "s.json").write_text("{garbage")
    e2, _ = engine(tmp_path, v)
    # venue still shows a position: stays failed
    assert not e2.book_reconcile_recover(
        {"positions": {SPORT: D("2")}, "open_orders": []})
    # an open automatic order: stays failed
    assert not e2.book_reconcile_recover(
        {"positions": {}, "open_orders": [{"id": "z", "marketSlug": SPORT,
                                           "manualOrderIndicator":
                                           "AUTOMATIC"}]})
    assert e2.b.load_failed
    assert e2.book_reconcile_recover({"positions": {SPORT: D("0")},
                                      "open_orders": []})
    assert not e2.b.load_failed
    d = json.loads((tmp_path / "s.json").read_text())
    assert "book_load_failed" not in d and d["book_load_failed_history"]
    e3, _ = engine(tmp_path, v)
    assert not e3.b.load_failed
    n = v.n
    e3.place(SPORT, "YES", D("0.44"), D("1"), "open")
    assert v.n == n + 1


def test_flag_off_restores_empty_book(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "BOOK_FAIL_CLOSED", False)
    (tmp_path / "s.json").write_text("{garbage")
    b = M.Book(tmp_path / "s.json")
    assert not b.load_failed and b.d["markets"] == {}


def test_valid_book_unchanged(tmp_path):
    e, v = _seed_resting(tmp_path)
    e2, _ = engine(tmp_path, v)
    assert not e2.b.load_failed and "book_load_failed" not in e2.b.d


# ------------------------------------------------------------ joint check
def test_joint_worst_matches_committed_for_one_order_per_side():
    pos = {"YES": "2", "NO": "0"}
    cost = {"YES": "0.88", "NO": "0"}
    legs = [("YES", D("0.44"), D("2")), ("NO", D("0.50"), D("2"))]
    a = RN1.joint_worst(pos, cost, legs)
    b = RN1.committed(pos, cost, [l + (False,) for l in legs])
    assert a == b


def _joint(monkeypatch, on, room="3"):
    monkeypatch.setattr(RN1, "ON", True)
    monkeypatch.setattr(M, "RN1_JOINT_EXPOSURE", on)
    for n_, v_ in (("PER_MARKET_USD", room), ("RESIDUAL_CAP_USD", "100"),
                   ("TOTAL_SPEND_USD", "200"),
                   ("TOTAL_UNMATCHED_USD", "100")):
        monkeypatch.setattr(RN1, n_, D(v_))


def test_joint_refuses_and_survives_restart(tmp_path, monkeypatch):
    _joint(monkeypatch, True, room="4.5")
    e, v = engine(tmp_path)
    # a resting YES 2 @0.44 and an uncertain YES 2 @0.44 (crash mid-send)
    mk = e.b.m(SPORT)
    mk["orders"]["r1"] = {"side": "YES", "px": "0.44", "qty": "2",
                          "filled": "0", "open": True, "stage": "rn1_open"}
    e.b.save()
    crash_mid_send(tmp_path, e, v, SPORT, "YES", D("0.44"), D("2"),
                   "rn1_extend")
    e2, v2 = engine(tmp_path)
    assert e2.reserved_orders()[0]["restored"]
    # resting + restored uncertain + this one: 5 x 0.97 > $4.50
    w = e2.final_gate(SPORT, "YES", D("0.44"), D("1"), "rn1_extend")
    assert w is not None
    mk2 = e2.b.m(SPORT)
    rest = [("YES", D("0.44"), D("2")), ("YES", D("0.44"), D("2"))]
    assert e2.joint_exposure_why(mk2, rest, "YES", D("0.44"), D("1"),
                                 D("100")).startswith("joint_spend")
    # restored reservation also holds openings; drop that marker to see
    # the joint check itself decide
    for r in e2._reservations().values():
        r.pop("restored", None)
    assert e2.final_gate(SPORT, "YES", D("0.44"), D("1"),
                         "rn1_extend").startswith(("joint_",
                                                   "per_market_spend"))


def test_joint_allows_order_that_only_reduces(tmp_path, monkeypatch):
    _joint(monkeypatch, True)
    monkeypatch.setattr(M, "COMPLETION_SIZE_FIX", True)
    e, v = engine(tmp_path)
    mk = e.b.m(SPORT)
    mk["pos"]["YES"], mk["cost"]["YES"] = "6", "2.82"   # 0.47 avg
    # oversized completion (falls through every gate) that still only
    # reduces the worst case: allowed by the joint check
    jw = e.joint_exposure_why(mk, [], "NO", D("0.45"), D("4"), D("100"))
    assert jw is None
    # an extension on the heavy side over the room: refused
    jw = e.joint_exposure_why(mk, [], "YES", D("0.45"), D("2"), D("100"))
    assert jw and jw.startswith("joint_spend")


def test_joint_off_is_unchanged(tmp_path, monkeypatch):
    _joint(monkeypatch, False)
    e, v = engine(tmp_path)
    called = []
    monkeypatch.setattr(e, "joint_exposure_why",
                        lambda *a, **k: called.append(1))
    e.final_gate(SPORT, "YES", D("0.44"), D("1"), "rn1_open")
    assert not called


# ------------------------------------------------------------ risk report
def test_risk_report_components(tmp_path, monkeypatch):
    monkeypatch.setattr(RN1, "ON", True)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("6.50"))
    e, v = engine(tmp_path)
    e.since = 0
    mk = e.b.m(SPORT)
    mk["pos"]["YES"], mk["cost"]["YES"] = "2", "0.88"
    mk["orders"]["a"] = {"side": "YES", "px": "0.40", "qty": "1",
                         "filled": "0", "open": True, "stage": "rn1_open"}
    e.reserve_order(SPORT, "YES", "0.40", "1", "rn1_extend")
    r = e.risk_report()
    assert r["filled_inventory_worst_usd"] == "-0.8800"
    assert D(r["resting_orders_worst_add_usd"]) == D("0.40")
    assert D(r["uncertain_reserved_worst_add_usd"]) == D("0.40")
    assert D(r["campaign_loss_capacity_usd"]) == D("6.50") - D("0.88") - \
        D("0.80")


def test_joint_worst_never_below_committed():
    import random
    rnd = random.Random(7)
    for _ in range(300):
        pos = {"YES": str(rnd.randint(0, 5)), "NO": str(rnd.randint(0, 5))}
        cost = {k: str(D(pos[k]) * D(str(rnd.randint(5, 95))) / 100)
                for k in pos}
        legs = [(rnd.choice(("YES", "NO")), D(rnd.randint(5, 95)) / 100,
                 D(rnd.randint(1, 4))) for _ in range(rnd.randint(0, 5))]
        a = RN1.joint_worst(pos, cost, legs)
        b = RN1.committed(pos, cost, [l + (False,) for l in legs])
        assert a["spend"] >= b["spend"] and \
            a["unmatched"] >= b["unmatched"]
