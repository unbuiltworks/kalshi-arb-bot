"""Durable in-flight reservations (owner 29 Nov): a submission is on disk
before it leaves; a restart between "sent" and "answered" finds it, counts
it at face value, shows it to the watchdog and holds new openings in that
market until a reconciled account read resolves it. Plus the crypto lane's
own per-market unpaired cap. No network, no orders."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_crypto_rewards as CR
from src import pmus_rn1_replica as RN1
from src import pmus_sports_two_sided as M
from tests.test_pmus_crypto_reward_aware import (RV, ra_arm, ra_on, sel,
                                                 stage_a)   # noqa: F401
from tests.test_pmus_crypto_rewards import fresh_meter, wire
from tests.test_pmus_sports_two_sided import FakeVenue

SPORT = "aec-nba-x"


@pytest.fixture(autouse=True)
def _clean():
    yield
    M._REGISTRY_SEEN.clear()


class Died(BaseException):
    """The process dies inside the send: nothing after it runs."""


def sports_engine(tmp_path, v=None):
    v = v or FakeVenue()
    return M.Engine(v, M.Book(tmp_path / "s.json")), v


def on_disk(tmp_path):
    return json.loads((tmp_path / "s.json").read_text())


def test_the_reservation_is_on_disk_before_the_request_leaves(tmp_path):
    e, v = sports_engine(tmp_path)
    seen = {}
    real = v.place

    def place(slug, side, px, qty, stage, post_only=True):
        seen["disk"] = on_disk(tmp_path).get("acct_reservations") or {}
        return real(slug, side, px, qty, stage, post_only)
    v.place = place
    e.place(SPORT, "YES", D("0.44"), D("2"), "open")
    assert len(seen["disk"]) == 1
    r = next(iter(seen["disk"].values()))
    assert (r["slug"], r["side"], r["px"], r["qty"], r["state"]) == \
        (SPORT, "YES", "0.44", "2", "in_flight")
    # answered: the book holds the order and nothing stays reserved
    assert not on_disk(tmp_path).get("acct_reservations")
    assert len(e.b.m(SPORT)["orders"]) == 1


def test_with_nothing_outstanding_the_registry_and_book_are_unchanged(
        tmp_path):
    """Sports behaviour with no reservation outstanding is as before: no
    extra key in the watchdog document, nothing left in the book."""
    e, v = sports_engine(tmp_path)
    e.place(SPORT, "YES", D("0.44"), D("2"), "open")
    doc = M.registry_doc(e.b)
    assert "reservations" not in doc
    assert e.b.d.get("acct_reservations") == {}
    assert e.reserved_orders() == []


def test_write_ahead_off_restores_the_old_order_of_writes(tmp_path,
                                                          monkeypatch):
    monkeypatch.setattr(M, "RESERVATION_WAL", False)
    e, v = sports_engine(tmp_path)
    seen = {}
    real = v.place

    def place(*a, **k):
        p = tmp_path / "s.json"
        seen["disk"] = json.loads(p.read_text()).get(
            "acct_reservations") if p.exists() else None
        return real(*a, **k)
    v.place = place
    e.place(SPORT, "YES", D("0.44"), D("2"), "open")
    assert not seen["disk"]


def test_a_reservation_that_cannot_be_written_sends_nothing(tmp_path,
                                                            monkeypatch):
    e, v = sports_engine(tmp_path)
    monkeypatch.setattr(e.b, "save", lambda: (_ for _ in ()).throw(
        OSError("disk full")))
    e.place(SPORT, "YES", D("0.44"), D("2"), "open")
    assert not v.orders and e.reserved_orders() == []


def crash_mid_send(tmp_path, e, v, slug, side, px, qty, stage):
    def place(*a, **k):
        raise Died()
    v.place = place
    with pytest.raises(Died):
        e.place(slug, side, px, qty, stage)


def test_crash_after_send_before_ack_is_found_on_restart(tmp_path):
    e, v = sports_engine(tmp_path)
    crash_mid_send(tmp_path, e, v, SPORT, "YES", D("0.44"), D("2"), "open")
    assert len(on_disk(tmp_path)["acct_reservations"]) == 1
    # a new process on the same book
    e2, v2 = sports_engine(tmp_path)
    res = e2.reserved_orders()
    assert len(res) == 1
    assert res[0]["state"] == "uncertain" and res[0]["restored"] is True
    # counted at face value in the resting worst case
    assert e2.own_resting_worst() == D("0.88")
    # shown to the watchdog
    doc = M.registry_doc(e2.b)
    assert doc["reservations"][0]["market"] == SPORT
    assert doc["reservations"][0]["restored"] is True
    assert doc["reservations"][0]["qty"] == "2"


def test_no_new_opening_in_that_market_until_it_is_reconciled(tmp_path,
                                                              monkeypatch):
    monkeypatch.setattr(RN1, "ON", True)
    e, v = sports_engine(tmp_path)
    crash_mid_send(tmp_path, e, v, SPORT, "YES", D("0.44"), D("2"),
                   "rn1_open")
    e2, v2 = sports_engine(tmp_path)
    assert e2.final_gate(SPORT, "NO", D("0.50"), D("2"), "rn1_open") == \
        "reservation_unresolved_after_restart"
    # another market is not held back by it
    assert e2.final_gate("aec-nba-y", "YES", D("0.44"), D("2"),
                         "rn1_open") is None
    # an account read that is too young, or shows an order the book does
    # not know, releases nothing
    acct = {"positions": {}, "open_orders": []}
    assert e2.release_reconciled_reservations(time.monotonic(), acct) == 0
    late = time.monotonic() + M.RESERVATION_HOLD_S + 1
    unknown = {"positions": {}, "open_orders": [
        {"id": "ghost", "marketSlug": SPORT}]}
    monkeypatch.setattr(e2, "_venue_net_complete", lambda slug: D(0))
    assert e2.release_reconciled_reservations(late, unknown) == 0
    assert e2.final_gate(SPORT, "NO", D("0.50"), D("2"), "rn1_open") == \
        "reservation_unresolved_after_restart"
    # incomplete positions: still held
    monkeypatch.setattr(e2, "_venue_net_complete", lambda slug: None)
    assert e2.release_reconciled_reservations(late, acct) == 0
    # definitive: no unknown order, positions complete and equal the book
    monkeypatch.setattr(e2, "_venue_net_complete", lambda slug: D(0))
    assert e2.release_reconciled_reservations(late, acct) == 1
    assert e2.reserved_orders() == []
    assert e2.final_gate(SPORT, "NO", D("0.50"), D("2"),
                         "rn1_open") is None
    assert "reservations" not in M.registry_doc(e2.b)


def test_a_timeout_is_held_and_survives_a_restart(tmp_path):
    e, v = sports_engine(tmp_path)

    def place(*a, **k):
        raise TimeoutError("no answer")
    v.place = place
    with pytest.raises(TimeoutError):
        e.place(SPORT, "YES", D("0.44"), D("2"), "open")
    assert e.reserved_orders()[0]["state"] == "uncertain"
    e2, _ = sports_engine(tmp_path)
    assert len(e2.reserved_orders()) == 1
    assert e2.reserved_orders()[0]["restored"] is True


def test_reservation_ids_are_never_reused(tmp_path, monkeypatch):
    e, v = sports_engine(tmp_path)
    monkeypatch.setattr(time, "time", lambda: 1_800_000_000.0)
    a = e.reserve_order(SPORT, "YES", D("0.44"), D("2"), "open")
    e._res_seq = 0                       # as after a restart, same instant
    b = e.reserve_order(SPORT, "NO", D("0.50"), D("2"), "open")
    assert a != b and len(e.reserved_orders()) == 2


def test_a_replayed_order_id_does_not_reset_the_booked_order(tmp_path):
    e, v = sports_engine(tmp_path)
    e.place(SPORT, "YES", D("0.44"), D("2"), "open")
    oid = next(iter(e.b.m(SPORT)["orders"]))
    e.b.m(SPORT)["orders"][oid]["filled"] = "2"
    v.place = lambda *a, **k: oid        # the venue repeats the same id
    e.place(SPORT, "YES", D("0.44"), D("2"), "open")
    assert e.b.m(SPORT)["orders"][oid]["filled"] == "2"
    assert len(e.b.m(SPORT)["orders"]) == 1 and e.reserved_orders() == []


# ------------------------------------------------ crypto lane

def test_a_crypto_reservation_survives_a_restart_and_binds_the_campaign(
        stage_a, tmp_path, monkeypatch):
    e, v = stage_a
    sel(e, v)

    def place(*a, **k):
        raise Died()
    monkeypatch.setattr(v, "place", place)
    slug = None
    for s_ in (v.eth, v.sol, v.xrp):     # the focus market sends first
        try:
            e.step_market(s_)
        except Died:
            slug = s_
            break
    assert slug == v.eth
    e2 = wire(M.Engine(v, M.Book(tmp_path / "s.json")), v)
    fresh_meter(e2)
    res = e2.reserved_orders(v.eth)
    assert len(res) == 1 and res[0]["restored"] is True
    # counted in the crypto campaign bound at face value: $4.70 reserved
    assert e2.crypto_reserved_usd() == D("4.70")
    # nothing new opens in that market, and the lane's budget is reduced
    assert e2.final_gate(v.eth, "NO", D("0.49"), D("10"), "crypto_open") == \
        "reservation_unresolved_after_restart"
    assert e2.crypto_campaign_block(v.sol, "YES", D("0.47"), D("10")) \
        is not None                      # 4.70 + 4.70 > 7.00
    doc = M.registry_doc(e2.b)
    assert doc["reservations"][0]["stage"] == "crypto_open"


# ------------------------------------------------ crypto unpaired cap

def test_crypto_unpaired_cap_is_its_own_variable_and_bounded_by_the_stop(
        monkeypatch):
    assert CR.PER_MARKET_UNPAIRED_USD == ""
    assert CR.per_market_unpaired_cap() == (None, None)
    monkeypatch.setattr(CR, "LOSS_STOP_USD", D("7"))
    monkeypatch.setattr(CR, "PER_MARKET_UNPAIRED_USD", "7")
    assert CR.per_market_unpaired_cap() == (D("7"), None)
    monkeypatch.setattr(CR, "PER_MARKET_UNPAIRED_USD", "7.01")
    assert CR.per_market_unpaired_cap() == \
        (None, "crypto_unpaired_cap_above_loss_stop:7.01>7")
    for bad in ("abc", "0", "-1", "NaN"):
        monkeypatch.setattr(CR, "PER_MARKET_UNPAIRED_USD", bad)
        assert CR.per_market_unpaired_cap() == \
            (None, "crypto_unpaired_cap_unreadable")


@pytest.fixture
def capped(tmp_path, monkeypatch):
    """Stage A settings, but the SPORTS per-market unpaired cap left at its
    $3 and the crypto lane given its own $7."""
    monkeypatch.setattr(RN1, "ON", True)
    for k, val in (("RESIDUAL_CAP_USD", D("3")), ("PER_MARKET_USD", D("12")),
                   ("TOTAL_SPEND_USD", D("60")),
                   ("TOTAL_UNMATCHED_USD", D("10"))):
        monkeypatch.setattr(RN1, k, val)
    ra_on(monkeypatch, RA_PROBE=True, RA_CLIP=D("10"), QTY=D("10"),
          MIN_QTY=D("10"), RA_MAX_UNPAIRED_QTY=D("10"),
          RA_MAX_UNPAIRED_USD="7.00", RA_PX_MIN=D("0.30"),
          RA_PX_MAX=D("0.70"), LOSS_STOP_USD=D("7"), HARD_LOSS_BUDGET=True,
          PER_MARKET_USD=D("12"), TOTAL_USD=D("12"),
          PER_MARKET_UNPAIRED_USD="7")
    ra_arm(monkeypatch)
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
    monkeypatch.setattr(M, "rn1_paid_fraction", lambda now=None: 0.858)
    v = RV()
    e = wire(M.Engine(v, M.Book(tmp_path / "s.json")), v)
    fresh_meter(e)
    return e, v


def test_ten_a_side_rests_under_the_crypto_cap_with_the_sports_cap_at_3(
        capped):
    e, v = capped
    assert RN1.RESIDUAL_CAP_USD == D("3")
    assert e.per_market_unpaired_cap(v.eth, "crypto_open") == D("7")
    assert e.per_market_unpaired_cap(SPORT, "rn1_open") == D("3")
    assert e.per_market_unpaired_cap(v.eth, "rn1_open") == D("3")
    assert e.per_market_unpaired_cap(v.btc, "crypto_open") == D("3")
    sel(e, v)
    e.step_market(v.eth)
    assert sorted(o["qty"] for o in v.live(v.eth).values()) == \
        [D("10"), D("10")]
    # the sports cap still refuses a sports order that would leave $3.60
    assert e.final_gate(SPORT, "YES", D("0.90"), D("4"), "rn1_open") \
        .startswith("size_above_maximum")
    assert e.final_gate(SPORT, "YES", D("0.90"), D("2"), "rn1_open") is None
    e.b.m(SPORT)["pos"]["YES"], e.b.m(SPORT)["cost"]["YES"] = "2", "1.80"
    assert e.final_gate(SPORT, "YES", D("0.90"), D("2"), "rn1_open") \
        .startswith("per_market_unpaired:3.60>3")
    # and the crypto cap refuses crypto above $7
    mk = e.b.m(v.sol)
    mk["pos"]["YES"], mk["cost"]["YES"] = "10", "6.50"
    assert e.final_gate(v.sol, "YES", D("0.60"), D("1"), "crypto_open") \
        .startswith("per_market_unpaired:7.10>7")


def test_without_the_crypto_cap_the_sports_cap_still_governs_crypto(
        capped, monkeypatch):
    e, v = capped
    monkeypatch.setattr(CR, "PER_MARKET_UNPAIRED_USD", "")
    ra_arm(monkeypatch)
    sel(e, v)
    e.step_market(v.eth)
    assert not v.orders
    assert e.crypto_block(v.eth, e.b.m(v.eth), time.time()).startswith(
        "qty_above_global_clip") or "ra_clip_above_caps" in str(
        e.crypto_block(v.eth, e.b.m(v.eth), time.time()))


def test_a_crypto_cap_above_the_loss_stop_quotes_nothing(capped,
                                                         monkeypatch):
    e, v = capped
    monkeypatch.setattr(CR, "PER_MARKET_UNPAIRED_USD", "9")
    ra_arm(monkeypatch)
    sel(e, v)
    e.step_market(v.eth)
    assert not v.orders
    assert e.per_market_unpaired_cap(v.eth, "crypto_open") == D("3")
    monkeypatch.setattr(CR, "QTY", D("2"))
    monkeypatch.setattr(CR, "RA_CLIP", D("2"))
    assert e.crypto_block(v.eth, e.b.m(v.eth), time.time()) == \
        "crypto_unpaired_cap_above_loss_stop:9>7"


# ------------------------------------------------ crypto touch gate setting

def test_crypto_touch_gate_setting_default_on_and_off_only_for_crypto(
        capped, monkeypatch):
    from tests.test_pmus_crypto_rewards import book
    e, v = capped
    assert CR.RA_TOUCH_GATE is True
    dust = book([(0.48, 300), (0.47, 900), (0.46, 1500)],
                [(0.50, 0.05), (0.51, 900), (0.52, 1500)])
    for s_ in (v.eth, v.sol, v.xrp):
        v.books[s_] = dust
    sel(e, v)
    e.step_market(v.eth)
    assert not v.orders                       # 0.05 at the best offer
    assert e.depth_block(v.eth, "NO") is not None
    monkeypatch.setattr(CR, "RA_TOUCH_GATE", False)
    ra_arm(monkeypatch)
    assert e.depth_block(v.eth, "NO") is None
    e.step_market(v.eth)
    assert len(v.live(v.eth)) == 2
    # the sports gate is untouched
    v.depth = (D("1000"), D("1"))
    assert e.depth_block(SPORT, "NO") is not None
    # stale or missing crypto depth still refuses
    e._cfeed._book.clear()
    assert e.depth_block(v.sol, "YES") is not None


# ------------------------------------------------ crypto lane window

def win(a, b):
    from datetime import datetime, timedelta, timezone
    n = datetime.now(timezone.utc)
    f = lambda s: (n + timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return "window:%s/%s" % (f(a), f(b))


def test_lane_window_parser_fails_closed(monkeypatch):
    now = time.time()
    assert CR.LANE_WINDOW == ""
    assert CR.lane_window(now) == {"set": False, "open": False,
                                   "why": "lane_window_unset"}
    assert CR.lane_window(now, win(-60, 3600))["open"] is True
    assert CR.lane_window(now, win(60, 3600))["why"] == \
        "lane_window_not_started"
    assert CR.lane_window(now, win(-3600, -60))["why"] == "lane_window_ended"
    for bad in ("1", "window:x/y", win(3600, 60), win(0, 90000),
                "2026-11-30T08:00:00Z/2026-11-30T22:00:00Z"):
        w = CR.lane_window(now, bad)
        assert w["set"] and not w["open"] and w["why"] == \
            "lane_window_invalid", bad


def test_without_a_lane_window_the_account_lock_stops_crypto_as_before(
        capped, monkeypatch):
    e, v = capped
    sel(e, v)
    e.step_market(v.eth)
    assert len(v.live(v.eth)) == 2
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    assert e.crypto_lane_active(time.time()) is False
    e.enforce_lock()
    assert not v.live()
    assert e.crypto_block(v.eth, e.b.m(v.eth), time.time()) == \
        "submission_lock"


def test_crypto_alone_runs_while_sports_is_locked_and_flat(capped,
                                                           monkeypatch):
    e, v = capped
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-60, 3600))
    ra_arm(monkeypatch)
    sel(e, v)
    assert e.crypto_lane_permit(time.time()) is None
    assert e.crypto_lane_active(time.time())
    e.enforce_lock()
    e.step_market(v.eth)
    assert sorted(o["qty"] for o in v.live(v.eth).values()) == \
        [D("10"), D("10")]
    e.enforce_lock()                       # the lock does not cancel them
    assert len(v.live(v.eth)) == 2
    # sports stays locked: nothing of sports can be placed
    n = len(v.orders)
    e.place(SPORT, "YES", D("0.44"), D("2"), "rn1_open")
    e.place(SPORT, "YES", D("0.44"), D("2"), "two_sided_complete")
    assert len(v.orders) == n
    assert M.submission_locked() and M.fully_locked()
    # a crypto order of another stage, or a taker, is still refused
    e.place(v.eth, "YES", D("0.47"), D("2"), "rn1_open")
    assert len(v.orders) == n
    # the watchdog document does not claim submission is disabled
    assert M.registry_doc(e.b)["submission_disabled"] is False
    assert {o["venue_order_id"] for o in M.registry_doc(e.b)["orders"]
            if not o.get("closing")} == set(v.live())


def test_the_lane_window_ends_and_everything_is_cancelled(capped,
                                                          monkeypatch):
    e, v = capped
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-60, 3600))
    ra_arm(monkeypatch)
    sel(e, v)
    e.enforce_lock()
    e.step_market(v.eth)
    assert len(v.live(v.eth)) == 2
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-3600, -1))
    e.enforce_lock()
    assert not v.live()
    assert e.crypto_block(v.eth, e.b.m(v.eth), time.time()) == \
        "lane_window_ended"
    assert M.registry_doc(e.b)["submission_disabled"] is True
    n = len(v.orders)
    e.step_market(v.eth)
    e.place(v.eth, "YES", D("0.47"), D("10"), "crypto_open")
    assert len(v.orders) == n


@pytest.mark.parametrize("lock", ["0", "", None])
def test_with_a_lane_window_crypto_never_runs_beside_an_open_sports_lock(
        capped, monkeypatch, lock):
    """Sequential means sequential: with the window set, crypto opens only
    while the account lock is resting-locked."""
    e, v = capped
    if lock is None:
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, win(-60, 3600))
    else:
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, lock)
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-60, 3600))
    ra_arm(monkeypatch)
    sel(e, v)
    e.step_market(v.eth)
    assert not v.orders
    assert e.crypto_block(v.eth, e.b.m(v.eth), time.time()) == \
        "sports_not_locked"


def test_crypto_does_not_open_until_sports_is_flat(capped, monkeypatch):
    e, v = capped
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-60, 3600))
    ra_arm(monkeypatch)
    sel(e, v)
    mk = e.b.m(SPORT)
    mk["pos"]["YES"], mk["cost"]["YES"] = "2", "0.90"      # a lone leg
    assert e.sports_flat() == "sports_inventory_unpaired:" + SPORT
    e.step_market(v.eth)
    assert not v.orders
    assert e.crypto_block(v.eth, e.b.m(v.eth), time.time()) == \
        "sports_inventory_unpaired:" + SPORT
    mk["settle_px"] = "1"                                   # settled
    assert e.sports_flat() is None
    mk["orders"]["s1"] = {"side": "NO", "px": "0.5", "qty": "2",
                          "filled": "0", "open": True, "stage": "rn1_open"}
    assert e.sports_flat() == "sports_order_open:" + SPORT
    mk["orders"]["s1"]["open"] = False
    rid = e.reserve_order(SPORT, "YES", D("0.4"), D("2"), "rn1_open")
    assert e.sports_flat() == "sports_reservation:" + SPORT
    e.release_reservation(rid)
    e.step_market(v.eth)
    assert len(v.live(v.eth)) == 2


def test_sequential_room_is_the_full_room_only_while_the_lane_is_active(
        capped, monkeypatch):
    """Lifetime room $7.3943 with $6.50 reserved for sports leaves $0.8943;
    crypto alone, sports locked and flat, gets the whole room."""
    e, v = capped
    monkeypatch.setattr(M, "PILOT_LOSS_USD", 6.5)
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING", False)
    e.account_risk = lambda fresh=False: {"ok": True, "lane_cap_usd": "1000",
                                          "loss_room_usd": "7.3943"}
    assert e.crypto_shared_room() == D("0.8943")
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-60, 3600))
    ra_arm(monkeypatch)
    assert e.crypto_shared_room() == D("7.3943")
    sel(e, v)
    e.enforce_lock()
    e.step_market(v.eth)
    assert len(v.live(v.eth)) == 2
    # sports not flat: back to the reserved figure, and crypto is refused
    e.b.m(SPORT)["pos"]["YES"] = "2"
    assert e.crypto_shared_room() == D("0.8943")


def test_approval_must_repeat_the_lane_window(monkeypatch):
    ra_on(monkeypatch, RA_PROBE=True)
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-60, 3600))
    ra_arm(monkeypatch)
    assert CR.arm_state(time.time())["armed"]
    monkeypatch.setattr(CR, "LANE_WINDOW", win(-60, 7200))
    assert CR.arm_state(time.time())["why"] == \
        "approval_mismatch:reward_aware"


# ------------------------------------------------ concurrent small split

def test_a_no_allowance_concurrent_split_fits_the_shared_room(tmp_path,
                                                              monkeypatch):
    """Sports stop $3.50 + crypto $3.50 (5 a side, band <= 0.70) = $7.00
    inside a $7.39 room, under a $7.00 portfolio stop, inside an open
    sports window lock. The lane's shared room (room - sports stop = $3.89)
    admits the 5-contract leg; a 6-contract leg ($4.20) does not fit."""
    monkeypatch.setattr(RN1, "ON", True)
    for k, val in (("RESIDUAL_CAP_USD", D("3")), ("PER_MARKET_USD", D("12")),
                   ("TOTAL_SPEND_USD", D("60")),
                   ("TOTAL_UNMATCHED_USD", D("10"))):
        monkeypatch.setattr(RN1, k, val)
    ra_on(monkeypatch, RA_PROBE=True, RA_CLIP=D("5"), QTY=D("5"),
          MIN_QTY=D("5"), RA_MAX_UNPAIRED_QTY=D("5"),
          RA_MAX_UNPAIRED_USD="3.50", RA_TOTAL_UNPAIRED_QTY="5",
          RA_PX_MIN=D("0.30"), RA_PX_MAX=D("0.70"),
          LOSS_STOP_USD=D("3.5"), HARD_LOSS_BUDGET=True,
          PER_MARKET_USD=D("12"), TOTAL_USD=D("12"),
          PER_MARKET_UNPAIRED_USD="3.5", RA_CONCENTRATE=True)
    ra_arm(monkeypatch)
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
    monkeypatch.setattr(M, "rn1_paid_fraction", lambda now=None: 0.858)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", 3.5)
    monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING", True)
    monkeypatch.setenv(M.PORTFOLIO_STOP_ENV, "7.00")
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, win(-60, 3600))  # sports open
    v = RV()
    e = wire(M.Engine(v, M.Book(tmp_path / "s.json")), v)
    fresh_meter(e)
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    e.account_risk = lambda fresh=False: {"ok": True, "lane_cap_usd": "1000",
                                          "loss_room_usd": "7.39"}
    assert e.crypto_shared_room() == D("3.89")
    assert not M.submission_locked()
    sel(e, v)
    for s in (v.eth, v.sol, v.xrp):
        e.step_market(s)
    assert sorted(o["qty"] for o in v.live().values()) == [D("5"), D("5")]
    assert CR.ra_worst_case(e.b.d["markets"]) >= D("-3.5")
    # sports still has its own $3.50: a sports bid passes its stop and the
    # combined stop while crypto rests ($2.45 + $1.80 <= $7.00)
    assert e.final_gate(SPORT, "YES", D("0.90"), D("2"), "rn1_open") is None
    assert e.portfolio_worst() >= D("-7.00")
    # a larger crypto leg does not fit the room left after the sports stop
    monkeypatch.setattr(CR, "LOSS_STOP_USD", D("4.2"))
    assert CR.unpaired_cap(e.b.d["markets"], e.crypto_shared_room()) == \
        D("3.89")
