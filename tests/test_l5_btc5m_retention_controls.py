"""Offline admission runner tests for the at-bid opening retention switch.

Run with the signed checkout on PYTHONPATH. These are synthetic orders and
snapshots, including deliberate delays during the exact-ID order poll.
No live credentials, external data, or other experiment files are needed.
"""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from src.l5_live_safety import AUTH_PRICING_MAX_STREAM_AGE_S
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_open_keep_bid import profile
from tests.test_l5_btc5m_prepair_coverage import maker
from tests.test_l5_btc5m_three_window_recovery_review import lane, T0


@pytest.fixture
def settings(lane, maker):
    # Synthetic reduced-limit profile, never a release environment.
    env = profile(lane, "ON")
    for key in ("KEEP_VALID_RESTING", "WINWIN_SEED_PARAMS", "WW_FILL_REASSESS", "WW_PAYOFF_SLOTS"):
        name = "L5_BTC5M_" + key
        env[name] = maker[name]
    env.pop(X.TAKER_FEE_BOOKING_FLOOR_ENV, None)
    env.update(L5_BTC5M_TAKER_SLIPPAGE_TICKS="0",
               L5_BTC5M_WW_OPEN_TAKER_FEE_ROUNDING="VENUE")
    assert env.get(WW.PREPAIR_ACCUM_ENV) != "ON"
    return env


def run(tmp_path, settings, fault, flat=False, mirror=False, restart=False):
    # Quote holds through the delayed poll. No rebound is used to clear
    # uncertainty in the contradictory zero-remaining-quantity case.
    last = .45 if fault == "zero" else .53
    path = [(0, .50), (10, .50), (15, .45), (24, .45), (27, last), (300, last)]
    if restart:
        path = [(0, .50), (300, .50)]
    if mirror:
        path = [(t, round(1-p, 2)) for t, p in path]
    begin = 4 if flat else 12
    rows, delays, cancels, reboot = [], [], [], {}

    def prepare(s):
        v = s.venue
        read, cancel, auth, step = v.order, v.cancel, v.ws_book.snapshot, s.ex.step

        def now():
            return s.clock() - T0.timestamp()

        def order(oid):
            row = read(oid)
            if now() >= begin and row["state"] == "ORDER_STATE_NEW":
                if fault == "missing":
                    row.pop("leavesQuantity")
                elif fault == "mismatch":
                    row["leavesQuantity"] = ".25"
                elif fault == "zero":
                    row["leavesQuantity"] = "0"
                elif fault in ("negative", "invalid", "nested", "lag", "race", "foreign_terminal"):
                    if v.by_oid[oid]["side"] == "UP":
                        row["leavesQuantity"] = {"negative": "-1", "invalid": "NaN",
                                                 "nested": {"value": "0"}}.get(fault, "0")
                elif fault == "wrong_id":
                    row["id"] = "different"
                elif fault == "slow" and (restart or not delays):
                    delays.append((now(), oid))
                    s.clock.sleep(4)
            if fault == "foreign_terminal" and row["state"] == "ORDER_STATE_CANCELED" and now() < 9:
                row["id"] = "other"
            return row

        def withdraw(oid, market_slug=None):
            if fault == "race" and v.by_oid[oid]["side"] == "UP":
                v.fill_on_cancel.add(oid)
            if fault == "lag" and v.by_oid[oid]["side"] == "UP" and not v.lag[oid]:
                v.lag[oid] = 1
            cancels.append((now(), oid))
            return cancel(oid, market_slug)

        def snapshot(slug):
            row = auth(slug)
            if restart and now() >= 40:
                return row
            if now() >= begin and fault in ("stale", "boundary"):
                delta = D(".001") if fault == "stale" else D(0)
                row["stream_age_s"] = str(AUTH_PRICING_MAX_STREAM_AGE_S + delta)
            if now() >= begin and fault == "missing_auth":
                return None
            return row

        def observe(**kw):
            nonlocal step
            at = now()
            if restart and at >= 40 and not reboot:
                # Recreate the executor from its actual on-disk ledger, leaving
                # the same session, market and simulated venue in place.
                old = s.ex
                new = X.Btc5mExecutor(v, old.ledger_path, old.params, old._now_fn,
                                       old.max_live_orders, old._ev_waiver_fn, old._accum_arm_fn)
                # Session installs pre-send readers once, before its loop.
                # Reattach the same session hooks, never a synthetic verdict.
                for name in ("presend_quote", "open_redecide_take", "open_redecide_book",
                             "book_reread_fn"):
                    if hasattr(old, name):
                        setattr(new, name, getattr(old, name))
                s.ex = s.session.ex = new
                v.cancel_owner_oracle = new.owns_venue_order_id
                step, new.step = new.step, observe
                reboot["saved"] = [r.get("open_keep_bid_stop") for r in new.orders().values()]
            report = step(**kw)
            if reboot and "decision" not in reboot:
                reboot["decision"] = (report.get("winwin") or {}).get("why")
            rows.append(dict(start=at, finish=now(), age=kw["book"].get("age_s"),
                             bid=kw["book"].get("bid"), live=s.ex.live_orders(),
                             halted=report.get("halted_reason"), sent=len(v.sent)))
            return report
        v.order, v.cancel, v.ws_book.snapshot, s.ex.step = order, withdraw, snapshot, observe

    def inspect(s, out):
        out["reboot"] = reboot
        out["working"] = s.ex.live_orders()
        out["original"] = {s.ex.orders()[o["client_order_id"]]["venue_order_id"]
                           for o in s.venue.sent[:2]}

    result = A.run_scenario(settings, fault, path, conservative=D(".7604"),
                            venue=D("20.7"), workdir=str(tmp_path),
                            prepare=prepare, inspect=inspect)
    assert not result.get("error") and result["preflight"] == "PASSED"
    assert result["reconcile"]["qty_match"] and not result["working"]
    assert not result["first_reservation_refusal"]
    assert {o["side"] for o in result["orders"][:2]} == {"UP", "DOWN"}
    assert all(o["t"] == 0 and o["post_only"] and D(o["price"]) == D(".49")
               for o in result["orders"][:2])
    prior = [r for r in rows if r["start"] < begin][-1]
    affected = next(r for r in rows if r["start"] >= begin)
    expected = {o["venue_order_id"] for o in prior["live"].values()}
    assert expected <= result["original"] and len(expected) == (2 if flat else 1)
    if not flat:
        assert all(D(o["prepair_working_qty"]) == D(".50") for o in prior["live"].values())
    withdrawn = {oid for t, oid in cancels if affected["start"] <= t <= affected["finish"]}
    return result, affected, expected, withdrawn


@pytest.mark.parametrize("mirror", [False, True])
def test_exact_age_boundary_allows_confirmed_bid(tmp_path, settings, mirror):
    r, at, _, withdrawn = run(tmp_path, settings, "boundary", mirror=mirror)
    assert D(at["age"]) == AUTH_PRICING_MAX_STREAM_AGE_S
    assert not withdrawn and len(r["orders"]) == 2
    assert set(map(D, r["reconcile"]["ledger_qty"].values())) == {D(".50")}


@pytest.mark.parametrize("flat", [True, False])
@pytest.mark.parametrize("fault", ["stale", "missing_auth"])
def test_unusable_auth_book_withdraws_at_next_step(tmp_path, settings, flat, fault):
    r, at, expected, withdrawn = run(tmp_path, settings, fault, flat)
    assert at["bid"] is None and not at["live"]
    assert withdrawn == expected and len(r["orders"]) == 2


def test_new_with_zero_leaves_preserves_uncertainty_after_fill(tmp_path, settings):
    r, at, expected, withdrawn = run(tmp_path, settings, "zero", False)
    assert "ORDER_ROW_INCOHERENT" in at["halted"]
    assert {o["venue_order_id"] for o in at["live"].values() if o["state"] == X.UNCERTAIN} == expected
    assert all("prepair_working_qty" not in o for o in at["live"].values())
    assert not withdrawn and len(r["orders"]) == 2


@pytest.mark.parametrize("fault", ["missing", "mismatch", "wrong_id"])
@pytest.mark.parametrize("flat", [False, True])
def test_unconfirmed_remainder_ends_special_hold(tmp_path, settings, fault, flat):
    _, at, expected, withdrawn = run(tmp_path, settings, fault, flat)
    assert withdrawn == expected and not at["live"] and at["sent"] == 2


@pytest.mark.parametrize("flat,mirror", [(True, False), (False, False), (False, True)])
def test_quote_ages_out_during_exact_id_poll(tmp_path, settings, flat, mirror):
    _, at, expected, withdrawn = run(tmp_path, settings, "slow", flat, mirror)
    assert D(at["age"]) < AUTH_PRICING_MAX_STREAM_AGE_S
    assert at["finish"] - at["start"] == 4
    assert D(at["age"]) + 4 > WW.wholepos_stale_s()
    assert withdrawn == expected and not at["live"] and at["sent"] == 2


@pytest.mark.parametrize("fault", ["missing", "slow"])
def test_disabled_flag_leaves_ordinary_flat_split_unchanged(tmp_path, settings, fault):
    plain = dict(settings, L5_BTC5M_OPEN_KEEP_BID="OFF")
    _, at, expected, withdrawn = run(tmp_path, plain, fault, flat=True)
    # Ordinary target keeps one bid and pulls its partner at the first refresh.
    assert len(withdrawn) == len(at["live"]) == 1
    assert withdrawn | {r["venue_order_id"] for r in at["live"].values()} == expected


@pytest.mark.parametrize("fault,reason", [
    ("missing", "OPEN_KEEP_BID_PAIR_UNCONFIRMED"),
    ("slow", "OPEN_KEEP_BID_BOOK_STALE"),
    ("mismatch", "OPEN_KEEP_BID_PAIR_UNCONFIRMED"),
    ("wrong_id", "OPEN_KEEP_BID_PAIR_UNCONFIRMED"),
])
def test_no_flat_reopening_across_restart(tmp_path, settings, fault, reason):
    r, at, expected, withdrawn = run(tmp_path, settings, fault, flat=True, restart=True)
    assert withdrawn == expected and not at["live"]
    assert len(r["orders"]) == 2
    assert r["reboot"]["saved"] == [reason, reason]
    assert r["reboot"]["decision"] == "OPEN_KEEP_BID_REOPEN_BLOCKED"

@pytest.mark.parametrize("fault", ["stale", "missing_auth"])
def test_already_stale_on_arrival_keeps_ordinary_fresh_retry(tmp_path, settings, fault):
    r, at, expected, withdrawn = run(tmp_path, settings, fault, flat=True, restart=True)
    assert withdrawn == expected and not at["live"] and at["sent"] == 2
    assert r["reboot"]["saved"] == [None, None]
    assert r["reboot"]["decision"] != "OPEN_KEEP_BID_REOPEN_BLOCKED"
    assert len(r["orders"]) == 4
    assert all(order["t"] >= 40 for order in r["orders"][2:])


@pytest.mark.parametrize("fault", ["zero", "negative", "invalid", "nested"])
@pytest.mark.parametrize("mirror", [False, True])
def test_flat_zero_withdraws_both_before_later_fill(tmp_path, settings, fault, mirror):
    r, at, expected, withdrawn = run(tmp_path, settings, fault, flat=True, mirror=mirror)
    assert withdrawn == expected and not at["live"] and not at["halted"]
    assert len(r["orders"]) == 2
    assert not any(map(D, r["reconcile"]["ledger_qty"].values()))


@pytest.mark.parametrize("fault", ["lag", "foreign_terminal"])
def test_unverified_cancel_keeps_uncertainty(tmp_path, settings, fault):
    r, at, expected, withdrawn = run(tmp_path, settings, fault, flat=True)
    assert withdrawn == expected and at["live"] and at["halted"]
    assert all(row["state"] == X.UNCERTAIN and row["cancel_requested"]
               and row["open_keep_bid_stop"] == X.BAD_OPEN_LEAVES for row in at["live"].values())
    assert len(r["orders"]) == 2


def test_flat_zero_stop_survives_restart(tmp_path, settings):
    r, at, expected, withdrawn = run(tmp_path, settings, "zero", flat=True, restart=True)
    assert expected == withdrawn and not at["live"]
    assert len(r["orders"]) == 2
    assert r["reboot"]["saved"] == [X.BAD_OPEN_LEAVES] * 2
    assert r["reboot"]["decision"] == "OPEN_KEEP_BID_REOPEN_BLOCKED"


def test_cancel_race_books_real_fill(tmp_path, settings):
    r, at, expected, withdrawn = run(tmp_path, settings, "race", flat=True)
    assert expected == withdrawn and not at["live"] and not at["halted"]
    assert at["sent"] == 2
    assert D(r["reconcile"]["ledger_qty"]["UP"]) == D(".50")


def test_disabled_switch_preserves_ordinary_uncertainty(tmp_path, settings):
    env = dict(settings, L5_BTC5M_OPEN_KEEP_BID="OFF")
    _, at, expected, withdrawn = run(tmp_path, env, "zero", flat=True)
    assert not withdrawn and "ORDER_ROW_INCOHERENT" in at["halted"]
    assert {o["venue_order_id"] for o in at["live"].values() if o["state"] == X.UNCERTAIN} == expected
