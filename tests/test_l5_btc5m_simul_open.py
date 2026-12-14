"""L5_BTC5M_SIMUL_OPEN (default OFF): the opening two-sided WINWIN seed legs are claimed, reserved and written
to the ledger one by one exactly as before, then their POSTs go out concurrently. Driven end to end through the
production runner + executor against the simulated venue. Mechanism only; not venue evidence."""
from __future__ import annotations

import threading

from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_winwin_twosided as TS


def _sim(tmp_path, mp, on, hook=None, atomic="OFF"):
    if on:
        mp.setenv(X.SIMUL_OPEN_ENV, "ON")
    else:
        mp.delenv(X.SIMUL_OPEN_ENV, raising=False)
    sim = F.Sim(tmp_path, mp, TS.up_trend, settle_px="1", extra_env={
        "L5_BTC5M_WINWIN_SEED_PARAMS": TS.TWO, "L5_BTC5M_STRADDLE_MAX_SIDE_USD": "1.20",
        "L5_BTC5M_WINWIN_ATOMIC_SET": atomic})                  # arm D: ATOMIC_SET OFF
    orig = sim.venue.submit
    calls = []

    def submit(intent):
        rows = {c: r["state"] for c, r in sim.ex._ledger["orders"].items()}
        calls.append({"thread": threading.get_ident(), "intent": dict(intent), "ledger": rows})
        if hook:
            got = hook(len(calls), intent)
            if got is not None:
                if isinstance(got, BaseException):
                    raise got
                return got
        return orig(intent)
    sim.venue.submit = submit
    return sim, calls


def _first_two(calls):
    return [(c["intent"]["side"], str(c["intent"]["price"]), str(c["intent"]["qty"]),
             c["intent"].get("post_only")) for c in calls[:2]]


def test_flag_default_off():
    assert X.simul_open_on({}) is False and X.simul_open_on({X.SIMUL_OPEN_ENV: "ON"}) is True


def test_on_same_pricing_and_sizing_as_off_and_both_claimed_before_any_post(tmp_path, monkeypatch):
    s0, c0 = _sim(tmp_path / "off", monkeypatch, False)
    s0.session.run()
    s1, c1 = _sim(tmp_path / "on", monkeypatch, True)
    s1.session.run()
    assert _first_two(c1) == _first_two(c0)                       # identical to arm D
    assert {x[0] for x in _first_two(c1)} == {"UP", "DOWN"} and all(x[3] is True for x in _first_two(c1))
    # at the first POST both legs are already on the durable ledger (claimed + reserved, state NEW)
    coids = [c["intent"]["client_order_id"] for c in c1[:2]]
    assert all(c in c1[0]["ledger"] for c in coids)
    assert c1[0]["thread"] != threading.get_ident() or c1[1]["thread"] != threading.get_ident()


def test_one_leg_rejected_other_placed_rejected_is_uncertain(tmp_path, monkeypatch):
    sim, calls = _sim(tmp_path, monkeypatch, True,
                      hook=lambda n, it: {} if n == 2 else None)     # 2nd POST: no order id
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    c1, c2 = (c["intent"]["client_order_id"] for c in calls[:2])
    assert rows[c2]["state"] == X.UNCERTAIN
    assert rows[c1]["venue_order_id"]                              # the other leg was placed


def test_uncertain_post_on_one_leg_halts_reentry(tmp_path, monkeypatch):
    sim, calls = _sim(tmp_path, monkeypatch, True,
                      hook=lambda n, it: TimeoutError("read timeout") if n == 1 else None)
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    c1 = calls[0]["intent"]["client_order_id"]
    assert rows[c1]["state"] == X.UNCERTAIN
    # never re-sent: each client order id appears exactly once at the venue
    ids = [c["intent"]["client_order_id"] for c in calls]
    assert len(ids) == len(set(ids))


def test_not_used_where_a_rollback_could_be_needed(tmp_path, monkeypatch):
    sim, calls = _sim(tmp_path, monkeypatch, True, atomic="ON")       # atomic set, no dynamic inventory
    sim.session.run()
    # sequential path: at the first POST only that leg is on the ledger
    assert len(calls[0]["ledger"]) == 1


def test_partial_fill_on_one_leg_is_booked_once_and_nothing_resent(tmp_path, monkeypatch):
    from decimal import Decimal as D
    holder = {}

    def hook(n, it):
        if n != 1:
            return None
        ack = holder["orig"](it)                                   # place leg 1, then fill half of it
        oid = ack.get("order_id") or (ack.get("order") or {}).get("id") if isinstance(ack, dict) else None
        oid = oid or list(holder["sim"].venue.by_oid)[-1]
        q = D(str(it["qty"]))
        holder["part"] = (it["client_order_id"], q, (q / 2).quantize(D("1")) if q >= 2 else q)
        holder["sim"].venue.fill(oid, holder["part"][2])
        return ack
    sim, calls = _sim(tmp_path, monkeypatch, True, hook=hook)
    holder["sim"] = sim
    holder["orig"] = type(sim.venue).submit.__get__(sim.venue)
    sim.session.run()
    coid, q, part = holder["part"]
    row = sim.ex._ledger["orders"][coid]
    assert D(str(row["filled_qty"])) >= part and D(str(row["filled_qty"])) <= q
    ids = [c["intent"]["client_order_id"] for c in calls]
    assert len(ids) == len(set(ids))                               # no leg was resent
    assert row["state"] != X.UNCERTAIN


def test_both_legs_uncertain_no_resend_and_no_new_open(tmp_path, monkeypatch):
    sim, calls = _sim(tmp_path, monkeypatch, True,
                      hook=lambda n, it: ConnectionError("reset") if n <= 2 else None)
    sim.session.run()
    rows = sim.ex._ledger["orders"]
    c1, c2 = (c["intent"]["client_order_id"] for c in calls[:2])
    assert rows[c1]["state"] == X.UNCERTAIN and rows[c2]["state"] == X.UNCERTAIN
    ids = [c["intent"]["client_order_id"] for c in calls]
    assert len(ids) == len(set(ids))
