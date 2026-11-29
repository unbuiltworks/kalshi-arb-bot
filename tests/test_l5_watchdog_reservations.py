"""Crash after the venue accepted an order but before the executor adopted
it: the watchdog matches the order to the executor's write-ahead
reservation (the venue takes no client order id). Fake venue only."""
import datetime as dt
import json
import time

import pytest

from src import l5_halt_gate as HG
from src import l5_watchdog as W

MK = "aec-nba-aaa-bbb-2026-11-29"
T0 = time.time() - 10                  # reset per test (autouse below)


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()


def res(rid="res-1", side="NO", px="0.45", qty="2", at=None, market=MK):
    at = T0 if at is None else at
    return {"reservation_id": rid, "market": market, "side": side,
            "price": px, "qty": qty, "state": "in_flight",
            "restored": False, "at": at}


class Box:
    def __init__(self, orders=(), reservations=()):
        self.orders, self.reservations, self.dead = list(orders), \
            list(reservations), False

    def __call__(self, url, timeout):
        if self.dead:
            raise ConnectionRefusedError("gone")
        d = {"readable": True, "as_of_utc": iso(time.time()),
             "orders": [{"venue_order_id": i, "market": MK}
                        for i in self.orders]}
        if self.reservations:
            d["reservations"] = self.reservations
        return json.dumps(d).encode()


class Venue:
    name = "FAKE_VENUE"

    def __init__(self):
        self.rows, self.cancels = {}, []

    def add(self, oid, side="NO", wire="0.55", qty=2, t=None,
            market=MK, ind=W.AUTOMATIC):
        t = T0 + 0.4 if t is None else T0 + t
        self.rows[oid] = {
            "id": oid, "marketSlug": market, "createTime": iso(t),
            "manualOrderIndicator": ind, "state": "ORDER_STATE_NEW",
            "outcomeSide": "OUTCOME_SIDE_" + side,
            "price": {"value": wire, "currency": "USD"}, "quantity": qty,
            "leavesQuantity": str(qty), "cumQuantity": "0"}

    def open_orders(self):
        return [dict(r) for r in self.rows.values()
                if r["leavesQuantity"] != "0"]

    def order(self, i):
        return dict(self.rows[i])

    def cancel(self, i, slug):
        self.cancels.append(i)
        self.rows[i].update(state="ORDER_STATE_CANCELED", leavesQuantity="0")


@pytest.fixture(autouse=True)
def _fresh_t0():
    global T0
    T0 = time.time() - 10


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("L5_WATCHDOG_RESERVATION_MATCH", "1")
    monkeypatch.setenv("L5_WATCHDOG_DEAD_AFTER_S", "30")
    monkeypatch.setenv("L5_WATCHDOG_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("L5_WATCHDOG_REMEMBER_CLAIMS_S", raising=False)
    return tmp_path


def dog(box, v, tmp_path):
    o = W.OwnershipOracle("http://bot:8090", opener=box)
    wd = W.Watchdog(v, W.asserter_for(HG.FileStore(str(tmp_path))),
                    max_order_age_s=300, cancel_enabled=True, oracle=o)
    return wd, o


def crash(box, o):
    box.dead = True
    o.claimed()
    o._unreachable_since = time.monotonic() - 31


def halted(tmp_path):
    kind, rec = HG._classify(HG.FileStore(str(tmp_path)))
    return kind == "PRESENT" and rec.get("halt") is not False


def test_crash_after_accept_before_adoption_cancels_exactly_that_order(
        env):
    box, v = Box(reservations=[res()]), Venue()
    wd, o = dog(box, v, env)
    v.add("manual-1", ind=W.MANUAL)                # owner's identical order
    v.add("other-mkt", market="aec-nba-zzz-2026-11-29")
    wd.sweep()                                     # bot alive: sees resv
    v.add("orphan")                                # accepted, never adopted
    crash(box, o)
    out = wd.sweep()
    assert v.cancels == ["orphan"]
    assert out["cancelled"][0]["ownership"] == "RESERVATION"
    assert out["cancelled"][0]["reservation_id"] == "res-1"
    assert halted(env)


@pytest.mark.parametrize("kw", [dict(wire="0.56"), dict(qty=3),
                                dict(t=-30), dict(t=600)])
def test_unrelated_order_same_market_different_terms_not_cancelled(
        env, kw):
    box, v = Box(reservations=[res()]), Venue()
    wd, o = dog(box, v, env)
    wd.sweep()
    v.add("someone-else", **kw)
    crash(box, o)
    out = wd.sweep()
    assert v.cancels == []
    assert any(n["why"] == "RESERVATION_AMBIGUOUS" for n in out["not_ours"])
    assert halted(env)


def test_two_identical_candidates_not_cancelled_and_halt(env):
    box, v = Box(reservations=[res()]), Venue()
    wd, o = dog(box, v, env)
    wd.sweep()
    v.add("c1")
    v.add("c2", t=0.6)
    crash(box, o)
    out = wd.sweep()
    assert v.cancels == []
    assert {n["venue_order_id"] for n in out["not_ours"]} == {"c1", "c2"}
    assert halted(env)


def test_registry_reachable_bot_alive_behaviour_unchanged(env):
    box, v = Box(reservations=[res()]), Venue()
    wd, o = dog(box, v, env)
    v.add("orphan")
    out = wd.sweep()
    assert v.cancels == [] and out["overdue"] == []
    assert "reservation_plan" not in out and not halted(env)
    assert out.get("heartbeat") is not None


def test_flag_off_crash_leaves_it_as_before(env, monkeypatch):
    monkeypatch.delenv("L5_WATCHDOG_RESERVATION_MATCH")
    box, v = Box(reservations=[res()]), Venue()
    wd, o = dog(box, v, env)
    wd.sweep()
    v.add("orphan")
    crash(box, o)
    out = wd.sweep()
    assert v.cancels == [] and out["overdue"] == []


def test_each_reservation_matches_at_most_one_and_vouched_ids_excluded(
        env):
    box = Box(orders=["known"],
              reservations=[res(), res("res-2", side="YES", px="0.30")])
    v = Venue()
    wd, o = dog(box, v, env)
    v.add("known")                                  # vouched by id
    wd.sweep()
    v.add("o-no")
    v.add("o-yes", side="YES", wire="0.30", t=1)
    crash(box, o)
    out = wd.sweep()
    assert sorted(v.cancels) == ["o-no", "o-yes"]   # 'known' is the id path
    assert "known" not in out["reservation_plan"]["matched"]


def test_venue_row_reread_disagreeing_is_not_cancelled(env):
    box, v = Box(reservations=[res()]), Venue()
    wd, o = dog(box, v, env)
    wd.sweep()
    v.add("orphan")
    crash(box, o)
    real = v.order
    v.order = lambda i: dict(real(i), manualOrderIndicator=W.MANUAL)
    out = wd.sweep()
    assert v.cancels == [] and out["not_ours"][0]["why"] == "VENUE_SAYS_MANUAL"


def test_expired_reservation_matches_nothing(env, monkeypatch):
    monkeypatch.setenv("L5_WATCHDOG_RESERVATION_TTL_S", "5")
    box, v = Box(reservations=[res()]), Venue()
    wd, o = dog(box, v, env)
    wd.sweep()
    v.add("orphan")
    crash(box, o)
    wd.sweep()
    assert v.cancels == []


def test_memory_survives_a_watchdog_restart_on_its_volume(env):
    box, v = Box(reservations=[res()]), Venue()
    wd, o = dog(box, v, env)
    wd.sweep()
    v.add("orphan")
    box.dead = True
    wd2, o2 = dog(box, v, env)                      # new watchdog process
    assert o2.reservations.source == "restored_from_disk"
    crash(box, o2)
    wd2.sweep()
    assert v.cancels == ["orphan"]


def test_a_released_reservation_is_forgotten(env):
    box, v = Box(reservations=[res()]), Venue()
    wd, o = dog(box, v, env)
    wd.sweep()
    box.reservations = []                            # the bot resolved it
    wd.sweep()
    v.add("orphan")
    crash(box, o)
    wd.sweep()
    assert v.cancels == []
