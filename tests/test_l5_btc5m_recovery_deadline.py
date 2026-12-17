"""RECOVERY DEADLINE FROM THE OPENING'S DURABLE PLACEMENT
(L5_BTC5M_RECOVERY_DEADLINE_FROM_PLACEMENT, exactly "ON"; default OFF).

Root cause (d42b1a57): the opening recovery's deadline
`min(t0 + fallback_deadline_s, ladder_until_s)` took t0 from `mh_placed_t`,
a telemetry stamp written only by `_mh_tag`, which only M's `_mh_report`
calls (M on). The SEED controller's opening rows are never stamped, so t0
fell back to ZERO (live 15:15Z: logged deadline_s "120" for an opening
placed at ~97.7 s). ON: t0 = the earliest opening row's `created_at` (the
fsync'd ledger row written immediately before the venue POST) relative to
the slug's window start; missing / uncertain / unacknowledged fails closed.

Offline. The sim runs are SIMULATED over recorded books; the 15:15Z case
uses the log values recorded in RECOVERY_1515Z.md (branch
dev/l5-btc5m-progressive-study-v2), not a recorded book.
"""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_maker_hybrid as MH
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_completion_payoff as P
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as W

FLAG = X.RECOVERY_DEADLINE_ENV
UTC = dt.timezone.utc
M15 = "cpc-btc-updown-5m-2026-12-17-1515z"
WS15 = dt.datetime(2026, 12, 17, 15, 15, tzinfo=UTC)


def row(t_s, state=X.FILLED, vid="v", filled="5", created=True, **kw):
    r = {"market": M15, "reason": WW.REASON, "open_pair": ["a", "b"],
         "state": state, "venue_order_id": vid, "filled_qty": filled}
    if created:
        r["created_at"] = (WS15 + dt.timedelta(seconds=t_s)).isoformat()
    r.update(kw)
    return r


def t0(rows):
    rs = sorted(rows.items())
    return X.opening_placed_t0(M15, rs, set(rows))


# ------------------------------------------------------------ the switch
def test_switch_exactly_on():
    assert not X.recovery_deadline_from_placement_on({})
    for v in ("on", "YES", "1", " ON", "ON "):
        assert not X.recovery_deadline_from_placement_on({FLAG: v})
    assert X.recovery_deadline_from_placement_on({FLAG: "ON"})


# ------------------------------------------------- placement time, pure
def test_1515z_placement_from_durable_rows():
    #: live: maker set placed 15:16:39.5 (t 97.7; the log rounds the step
    #: time), UP 5 @0.43 filled at t 104.6, DOWN 5 @0.50 resting
    rows = {"a": row(97.7), "b": row(97.7, state=X.LIVE, filled="0")}
    assert t0(rows) == (D("97.7"), None)
    dl = min(D("97.7") + 120, D(MH.DEFAULTS["ladder_until_s"]))
    assert dl == D("217.7")
    #: an absolute cutoff below it binds (e.g. the 210 s accumulation cutoff)
    assert min(D("97.7") + 120, D("210")) == D("210")


def test_deferred_second_leg_uses_the_earliest_placement():
    rows = {"a": row(97.7), "b": row(103.2, state=X.LIVE, filled="0")}
    assert t0(rows) == (D("97.7"), None)


def test_missing_and_unreadable_timestamps_fail_closed():
    assert t0({"a": row(97.7, created=False)}) == (
        None, "PLACEMENT_TIME_MISSING")
    assert t0({"a": row(97.7, created_at="not-a-time")}) == (
        None, "PLACEMENT_TIME_MISSING")
    #: naive (no offset) is unreadable, never assumed UTC
    assert t0({"a": row(97.7, created_at="2026-12-17T15:16:37.7")}) == (
        None, "PLACEMENT_TIME_MISSING")
    assert t0({}) == (None, "PLACEMENT_TIME_MISSING")
    #: one good leg does not cover a leg whose time is missing
    assert t0({"a": row(97.7), "b": row(0, created=False)})[0] is None


def test_out_of_window_and_unknown_window_fail_closed():
    assert t0({"a": row(-1)}) == (None, "PLACEMENT_TIME_OUT_OF_WINDOW")
    assert t0({"a": row(301)}) == (None, "PLACEMENT_TIME_OUT_OF_WINDOW")
    assert X.opening_placed_t0("not-a-slug", [("a", row(97.7))], {"a"}) == (
        None, "WINDOW_START_UNREADABLE")


def test_uncertain_or_unacknowledged_fail_closed():
    assert t0({"a": row(97.7), "b": row(97.7, state=X.UNCERTAIN)}) == (
        None, "OPENING_ORDER_UNCERTAIN")
    assert t0({"a": row(97.7), "b": row(97.7, state=X.NEW, vid=None,
                                        filled="0")}) == (
        None, "OPENING_ORDER_UNACKNOWLEDGED")
    #: a fill on an order we never saw acknowledged is still uncertain
    assert t0({"a": row(97.7, vid=None)})[1] == "OPENING_ORDER_UNACKNOWLEDGED"
    #: a submission refused before going live (cancelled, nothing filled,
    #: no venue id) placed nothing and is skipped
    assert t0({"a": row(97.7), "b": row(90.0, state=X.CANCELLED, vid=None,
                                        filled="0")}) == (D("97.7"), None)


def test_partial_fills_keep_the_placement_time():
    rows = {"a": row(97.7, state=X.LIVE, filled="2"),
            "b": row(97.7, state=X.LIVE, filled="0")}
    assert t0(rows) == (D("97.7"), None)
    rows["a"].update(state=X.FILLED, filled="5")
    assert t0(rows) == (D("97.7"), None)


# ---------------------------------------- 15:15Z: the deadline alone
def test_1515z_deadline_alone_does_not_cross_at_15_16_45():
    """The owner's point: correcting the deadline does not rescue 15:15Z.
    At 15:16:45 (t 104.6, cost_ok true) the 30 s / 20-tick trigger was not
    met; the deadline was never the gate there. Log values only."""
    cfg = dict(MH.DEFAULTS, fb_wait_s=30, fb_move_ticks=20)
    ref = [D("0.55")]              # light DOWN reference (18 ticks at 0.73)
    seen = D("104.6")
    #: (t, UP bid, UP ask) from the log
    for t, ub, ua in ((D("104.6"), "0.44", "0.45"), (D("111.0"), "0.34", "0.36"),
                      (D("116.8"), "0.26", "0.27")):
        bk = {"bid": D(ub), "ask": D(ua), "bid_shares": D("10"),
              "ask_shares": D("10")}
        trig, doc = MH.fallback_trigger(cfg=cfg, book=bk, light="DOWN",
                                        resting_px=ref, elapsed_s=t - seen)
        assert not trig, (t, doc)
        #: and t is inside both the old (120) and corrected (217.7) deadline
        assert t <= D("120") <= D("217.7")
    #: the wait trigger first fires at 134.6 -- reachable only with the
    #: corrected deadline -- but the light ask then is 0.75..0.92, above
    #: the pair-cap price 1.15 - 0.43 = 0.72: NO_CROSS, not a recovery
    assert D("134.6") > D("120") and D("134.6") <= D("217.7")
    cap_px = D("1.15") - D("0.43")
    for down_ask in ("0.75", "0.92"):
        assert D(down_ask) > cap_px


# ------------------------------------------- the production path (SIM)
def _sim(tmp_path, mp, name, flag, cap="1.20"):
    return W.run(tmp_path, mp, name, W.terms(cap, **{FLAG: flag}))


@pytest.mark.parametrize("name", ["0115z", "0140z", "0050z"])
def test_root_cause_and_flag_parity_SIMULATED(tmp_path, monkeypatch, name):
    off = _sim(tmp_path, monkeypatch, name, "")
    on = _sim(tmp_path, monkeypatch, name, "ON")
    #: ROOT CAUSE: the seed opening rows never carry mh_placed_t, so OFF
    #: computes from t0 = 0 (deadline "120")
    op = [r for _c, r in off.ex._ledger["orders"].items()
          if r.get("open_pair")]
    assert op and all(r.get("mh_placed_t") is None for r in op)
    assert all(r.get("created_at") for r in op)
    dl_off = {f.get("deadline_s") for f in W.fb(off)} - {None}
    assert dl_off == {"120"}
    #: ON reads the durable created_at: these openings were placed at t 0,
    #: so the deadline (and every decision) is the same
    tr = [f for f in W.fb(on) if f.get("deadline_s") is not None]
    assert tr and {(f["placed_t_s"], f["deadline_s"], f["deadline_source"])
                   for f in tr} == {("0.0", "120.0", "LEDGER_CREATED_AT")}
    assert on.ev == off.ev
    assert [f["outcome"] for f in W.fb(on)] == [f["outcome"]
                                               for f in W.fb(off)]
    assert on.limits == off.limits


def test_flag_off_golden_unchanged_SIMULATED(tmp_path, monkeypatch):
    for name in ("0115z", "0140z", "0050z"):
        sim = W.run(tmp_path, monkeypatch, name)
        if name in P.FX["golden_switch_unset_a6ab5825"]:
            assert sim.ev == P.FX["golden_switch_unset_a6ab5825"][name]
            #: the new switch alone (recovery off) changes nothing either
            sim = W.run(tmp_path, monkeypatch, name, {FLAG: "ON"})
            assert sim.ev == P.FX["golden_switch_unset_a6ab5825"][name]


def _late(sim, secs):
    """Shift the durable opening rows to a later placement (as 15:15Z)."""
    for _c, r in sim.ex._ledger["orders"].items():
        if r.get("open_pair"):
            ws = X.HX.slug_window_start(r["market"])
            r["created_at"] = (ws + dt.timedelta(seconds=secs)).isoformat()


def test_late_opening_pending_window_and_restart_SIMULATED(tmp_path,
                                                         monkeypatch):
    #: 01:15Z at cap 1.10 never crosses: the recovery order is still left
    sim = _sim(tmp_path, monkeypatch, "0115z", "ON", cap="1.10")
    assert W.takers(sim) == []
    #: the run's environment (reverted when the run returned)
    for k, v in dict(P.ENV, **W.terms("1.10", **{
            FLAG: "ON", MH.ENV: "", MH.FALLBACK_ENV: ""})).items():
        monkeypatch.setenv(k, v)
    _late(sim, 97.7)
    m = F.M0
    assert sim.ex._open_recovery_pending(m, D("134.6"))
    assert sim.ex._open_recovery_pending(m, D("217.7"))
    assert not sim.ex._open_recovery_pending(m, D("217.8"))
    #: OFF: the bare 120 (t0 = 0) -- the bug
    monkeypatch.setenv(FLAG, "")
    assert not sim.ex._open_recovery_pending(m, D("134.6"))
    monkeypatch.setenv(FLAG, "ON")
    #: late opening: the absolute cutoff binds
    _late(sim, 200)
    lu = D(MH.DEFAULTS["ladder_until_s"])
    assert sim.ex._open_recovery_pending(m, lu)
    assert not sim.ex._open_recovery_pending(m, lu + D("0.1"))
    #: RESTART: a fresh executor over the same fsync'd ledger file keeps it
    _late(sim, 97.7)
    assert sim.ex._save_or_halt()
    ex2 = X.Btc5mExecutor(sim.venue, sim.ledger,
                          now_fn=lambda: dt.datetime.now(UTC))
    rs = ex2._taker_open_rows(m)
    op = {c for c, r in rs if r.get("open_pair")}
    assert X.opening_placed_t0(m, rs, op) == (D("97.7"), None)
    assert ex2._open_recovery_pending(m, D("217.7"))
    assert not ex2._open_recovery_pending(m, D("217.8"))
    #: a reloaded row without its time fails closed (never 0, never now)
    for c in op:
        ex2._ledger["orders"][c].pop("created_at")
    assert not ex2._open_recovery_pending(m, D("1"))
    #: and an uncertain opening row fails closed too
    sim.ex._ledger["orders"][sorted(op)[0]]["state"] = X.UNCERTAIN
    assert not sim.ex._open_recovery_pending(m, D("1"))


def test_missing_timestamp_hands_over_in_the_step_SIMULATED(tmp_path,
                                                            monkeypatch):
    """End to end: the opening rows lose their durable time right after
    placement -> the fallback step hands over with a named reason and no
    taker is sent (fail closed)."""
    real = X.Btc5mExecutor._mh_fallback_step

    def strip(self, market, *a, **k):
        for _c, r in self._ledger["orders"].items():
            if r.get("open_pair"):
                r.pop("created_at", None)
        return real(self, market, *a, **k)

    monkeypatch.setattr(X.Btc5mExecutor, "_mh_fallback_step", strip)
    sim = _sim(tmp_path, monkeypatch, "0140z", "ON")   # crosses when timed
    assert W.takers(sim) == []
    assert "HANDED_OVER:DEADLINE_UNKNOWN:PLACEMENT_TIME_MISSING" in {
        f["outcome"] for f in W.fb(sim)}
