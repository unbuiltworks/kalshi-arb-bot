"""24 consecutive windows: delayed ledger, losses, partial fills, shrinking room.

WHY (live 2026-12-03). Two operational blockers stopped a positive
campaign:

1. 22:40z: the account's loss room dipped to 0.5412 under a 0.55 approved
   ceiling, and the gate refused the whole window although 0.5412 was
   available. The ceiling now follows the room: min(ceiling, room).
2. 23:00z onward: 2245z/2250z/2255z settled at the venue but the account
   ledger never booked them (it learned of 5-minute markets only from a
   position snapshot every ~5 min). The fix is in the ACCOUNT ledger
   (BTC5m settlement discovery from this lane's fills feed, branch
   dev/l5-account-ledger-btc5m-discovery); reconciliation here is
   UNCHANGED and still fails closed on any market the ledger lacks once
   its grace has passed.

Each window drives the REAL executor (production straddle profile with the
$0.02 trajectory) through book swings and a rotating fill pattern, settles
it, and feeds its durable row into the REAL `account_risk` against an
account ledger that books windows late, never, or not at all within the
run. Invariants checked at every step of every window:

* exposure (filled cost + resting notional) <= min(ceiling, room);
* the room equals the hand-computed conservative figure, so no gain is
  credited before it is booked and no loss is counted twice;
* a window is refused (CAMPAIGN_LEDGER_NOT_RECONCILED) exactly when a
  settled row is past its grace and still unbooked, and trading resumes
  once the ledger books it;
* the executor is restarted mid-window from its durable ledger and
  carries on within the same bounds.
"""
from __future__ import annotations

import datetime as dt
import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_runner as RUN

from tests.test_l5_btc5m_execution import (  # noqa: F401
    MARKET, T0 as EX_T0, W_1200, W_1205, armed, authorize_5m, clean_env,
)
from tests.test_l5_btc5m_trajectory_accumulation import (  # noqa: F401
    SWING, production, trajectory,
)
from tests.test_l5_btc5m_continuous_participation import Rig6
from src import l5_behaviour_probe as P
from src import l5_btc5m_execution as X

UTC = dt.timezone.utc
CEILING = D("0.55")
START_ROOM = D("0.5538")
WINDOWS = 24
SIZING = []
T0 = dt.datetime(2026, 12, 4, 0, 0, tzinfo=UTC)


class RoomRig(Rig6):
    """The production executor, stepped with the room-bound ceiling."""
    ceiling = None

    def go(self, t=20.0, p_up="0.50", **kw):
        return self.ex.step(market=MARKET, book=self.book(**kw),
                            t_in_window_s=t, p_up=p_up, p_source="TEST",
                            exposure_ceiling_usd=self.ceiling)


def exposure(rig):
    e = C.exposure(rig.ex.inventory(MARKET),
                   rig.ex._resting(MARKET, rig.ex._now()))  # noqa: SLF001
    return D(str(e["total_exposure_usd"]))


def fill_pattern(i):
    """Rotating fills: all, partial, one side only, none, alternating."""
    def all_(rig, _b):
        rig.fill_all()

    def partial(rig, _b):
        for oid in rig.working():
            q = D(str(rig.venue.by_oid[oid]["qty"]))
            if q >= D("0.02"):
                rig.venue.fill(oid, qty=(q / 2).quantize(D("0.01")))

    def only(side):
        def f(rig, _b):
            for oid in rig.working():
                if rig.venue.by_oid[oid]["side"] == side:
                    rig.venue.fill(oid)
        return f

    def none(_r, _b):
        return None
    return [all_, partial, only(C.UP), all_, only(C.DOWN), none][i % 6]


def account_doc(now, booked, day_booked):
    return {"as_of_utc": (now - dt.timedelta(seconds=2)).isoformat(),
            "account_risk": {
                "readable": True, "reason": None,
                "utc_day": now.date().isoformat(),
                "utc_day_realized_usd": str(day_booked),
                #: the daily limit is the one that binds: room = halt + day
                "daily_halt_usd": str(START_ROOM),
                "lifetime_realized_usd": "0",
                "cumulative_loss_ceiling_usd": "100",
                "operator_halt": False,
                "portfolio_drawdown": {"state": "OFF", "refusal": None},
                "equity_baseline": {"state": "OFF", "refusal": None},
                #: a complete, fresh venue-basis pass with nothing to add
                "venue_basis": {
                    "state": "REPORT", "applied": False,
                    "passes_completed": 1,
                    "summary": {"downward_adjustment_usd": "0",
                                "feed_complete": True,
                                "as_of": (now - dt.timedelta(minutes=10)
                                          ).isoformat()}},
                "retired_results_utc_day": {
                    "utc_day": now.date().isoformat(),
                    "results": {m: str(v) for m, v in booked.items()}}}}


def expected_room(rows, booked):
    """The conservative figure by hand: the ledger's booked results, plus
    every loss it has not booked in full, plus the gap where its booking is
    better than our own result. A gain it has not booked counts zero."""
    day = sum(booked.values(), D(0))
    add = D(0)
    for m, r in rows.items():
        o = r["pnl"]
        add += min(D(0), o - booked[m]) if m in booked else min(D(0), o)
    return START_ROOM + day + add


def settle_window(rig, up_won):
    rig.ex.end_of_window(MARKET)
    for _ in range(6):
        rig.tick(5)
        rig.ex.end_of_window(MARKET)
    out = rig.ex.settle(MARKET, up_won)
    assert out["provisional"] is False, out
    return rig.ex.settled_history()[MARKET]


@pytest.mark.parametrize("seed", [1, 7])
def test_24_consecutive_windows(tmp_path, trajectory, monkeypatch, seed):
    rnd = random.Random(seed)
    rows, booked = {}, {}
    #: the ledger books each settlement 0..3 windows late; 3 is past the
    #: 600 s grace and must stop the next window until it is booked
    delay = {i: rnd.choice([0, 0, 1, 2, 3]) for i in range(WINDOWS)}
    delay[3] = 3
    traded = blocked = losses = residual_windows = restarts = 0
    rooms = []
    for i in range(WINDOWS):
        name = "cpc-btc-updown-5m-2026-12-04-%04dz" % (i * 5)
        now = T0 + dt.timedelta(minutes=5 * i)
        #: the ledger books what is due by now
        for j, d in delay.items():
            m = "cpc-btc-updown-5m-2026-12-04-%04dz" % (j * 5)
            if d is not None and j + d < i and m in rows:
                booked[m] = rows[m]["pnl"]
        day_booked = sum(booked.values(), D(0))
        own = RUN.OwnSettled.of({m: r["pnl"] for m, r in rows.items()}, rows)
        #: the live campaign settings, for the account read only
        with monkeypatch.context() as mp:
            mp.setenv(RUN.PROBE.CAMPAIGN_DOC_ENV, "{}")
            mp.setenv(RUN.CAMPAIGN_OVERLAP_ENV, RUN.CAMPAIGN_OVERLAP_TOKEN)
            r = RUN.account_risk(url="http://15m/registry", now=now,
                                 own_unaccounted=own,
                                 fetch=lambda u: account_doc(now, booked,
                                                             day_booked))
        #: (a fully matched, verified row is exempt by the existing rule)
        late = [m for m, row in rows.items() if m not in booked
                and not RUN._flat_at_venue_not_a_loss(  # noqa: SLF001
                    row, row["pnl"])
                and (now - row["at"]).total_seconds()
                >= RUN.CAMPAIGN_RECON_DEADLINE_S]
        if late:
            #: fail closed, never bypassed
            assert r.get("ok") is False, (i, r)
            assert r.get("reason") == "CAMPAIGN_LEDGER_NOT_RECONCILED", r
            blocked += 1
            continue
        assert r.get("ok") is True, (i, r)
        room = D(r["loss_room_usd"])
        assert room == expected_room(rows, booked), (i, room)
        rooms.append(room)
        binding = min(CEILING, room)
        if binding <= 0:
            blocked += 1
            continue
        #: a fresh owner authorization and shared reservation per window,
        #: as each live window gets its own claim
        wdir = tmp_path / ("w%02d" % i)
        wdir.mkdir()
        authorize_5m(monkeypatch, wdir, now_fn=lambda: EX_T0,
                     starts=(W_1200, W_1205))
        monkeypatch.setenv("L5_SHARED_RESERVATION",
                           str(wdir / "shared_reservation.json"))
        rig = RoomRig(wdir, max_live_orders=X.live_order_bound(),
                      ev_waiver_fn=P.evaluate)
        rig.ceiling = str(binding)
        fill = fill_pattern(i + seed)
        t = 2.0
        k = rnd.randrange(len(SWING))
        while t <= 260.0:
            bid, ask = SWING[(k + int(t // 5)) % len(SWING)]
            _rep = rig.go(t=t, bid=bid, ask=ask)
            for _sz in ((_rep.get("sizing_eval") or {})
                        .get("payoff_sizing") or {}).values():
                SIZING.append(_sz.get("why"))
            assert exposure(rig) <= binding + D("0.0001"), (i, t)
            fill(rig, (bid, ask))
            assert exposure(rig) <= binding + D("0.0001"), (i, t)
            if t == 122.0 and i % 4 == 1:
                #: a service restart mid-window: rebuilt from its ledger
                before = rig.ex.inventory(MARKET)
                rig.restart()
                assert rig.ex.inventory(MARKET) == before
                restarts += 1
            rig.tick(5)
            t += 5.0
        h = settle_window(rig, up_won=rnd.random() < 0.5)
        row = dict(h, at=now + dt.timedelta(minutes=5))
        #: what the venue settled, before anyone counts it
        inv = rig.ex.inventory(MARKET)
        q = {s: D(str(inv[s]["qty"])) for s in C.SIDES}
        if q[C.UP] or q[C.DOWN]:
            traded += 1
        if q[C.UP] != q[C.DOWN]:
            residual_windows += 1
        if row["pnl"] < 0:
            losses += 1
        rows[name] = row
    #: the run exercised what it claims to
    assert traded >= 12, traded
    assert losses >= 1 and residual_windows >= 1, (losses, residual_windows)
    assert blocked >= 1 and restarts >= 5, (blocked, restarts)
    assert any(rooms[j + 1] < rooms[j] for j in range(len(rooms) - 1))
    #: never below what the account could have lost
    assert min(rooms) > 0


def test_a_settled_row_the_ledger_lacks_still_stops_after_grace():
    now = T0 + dt.timedelta(hours=1)
    row = {"at": now - dt.timedelta(seconds=900), "pnl": D("-0.03"),
           "residual_qty": D("0.05"), "provisional": False,
           "unresolved_orders": [], "fees_in_cost": True,
           "venue_fees_usd": D("0"), "cost_basis": RUN.ORIGIN.BASIS_AUTHENTICATED}
    own = RUN.OwnSettled.of({"m1": row["pnl"]}, {"m1": row})
    risk = account_doc(now, {}, D(0))["account_risk"]
    r = RUN.campaign_reconciliation(own, risk, now,
                                    {RUN.PROBE.CAMPAIGN_DOC_ENV: "{}"})
    assert r["ok"] is False and r["failed"] == {"m1": "NOT_IN_THE_ACCOUNT_LEDGER"}


def test_a_booking_that_disagrees_still_stops():
    now = T0 + dt.timedelta(hours=1)
    row = {"at": now - dt.timedelta(seconds=900), "pnl": D("0.02"),
           "residual_qty": D("0"), "provisional": False,
           "unresolved_orders": [], "fees_in_cost": True,
           "venue_fees_usd": D("0"), "cost_basis": RUN.ORIGIN.BASIS_AUTHENTICATED}
    own = RUN.OwnSettled.of({"m1": row["pnl"]}, {"m1": row})
    risk = account_doc(now, {"m1": D("-0.20")}, D("-0.20"))["account_risk"]
    r = RUN.campaign_reconciliation(own, risk, now,
                                    {RUN.PROBE.CAMPAIGN_DOC_ENV: "{}"})
    assert r["ok"] is False and r["failed"]["m1"].startswith("DIFFERS:")


def test_the_room_ceiling_refuses_an_order_past_it(tmp_path, trajectory):
    rig = RoomRig(tmp_path, max_live_orders=X.live_order_bound(),
                  ev_waiver_fn=P.evaluate)
    rig.ceiling = "0.02"
    rep = rig.go(t=2.0, bid="0.45", ask="0.46")
    assert exposure(rig) <= D("0.02")
    assert not rep["placed"] or all(
        D(str(o["price"])) * D(str(o["qty"])) <= D("0.02")
        for o in rep["placed"])



def test_zz_sizing_paths_are_reported_and_trajectory_sizes_legs():
    """Every payoff-sized leg now carries its sizing path into the step
    report (and the live L5_BTC5M_STEP record). Across the 24-window runs
    trajectory accumulation must have sized at least one leg."""
    assert SIZING, "no payoff-sized leg was reported"
    assert "TRAJECTORY_ADD" in SIZING, sorted(set(map(str, SIZING)))
