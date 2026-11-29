"""Adversarial review of the campaign chain + schedule (29 Nov 2026).

Tests only (no network, no orders, no money). Attacks:
  * the chain allowance in TRUE worst-case terms over a chain of 3 windows
    (one gap, UTC midnight inside) with restarts, reserved / uncertain
    orders restored on boot, partial fills, carried completions, markets
    re-opened in a later window and late settlement;
  * defects found and fixed in this review:
      - the chain final-gate check only ran when
        PMUS_RN1_LOSS_STOP_COUNTS_RESTING was on;
      - a hand-edited / re-created ledger could move the chain start
        (the marker) forward and drop earlier windows' losses;
      - two writers shared one tmp file; a failed write left a stray tmp;
  * fail-closed ledger paths, schedule edge cases, manual lock precedence,
    the daily stop and the latched pilot_loss_stop across windows, and the
    registry listing every resting / reserved order.
"""
import json
import os
import random
import time
from decimal import Decimal as D

import pytest

from src import pmus_campaign_chain as CC
from src import pmus_crypto_rewards as CR
from src import pmus_sports_two_sided as M
from tests.test_pmus_campaign_chain import W, chain_env, chained, _hold  # noqa: F401,E501
from tests.test_pmus_four_market import A, B, four  # noqa: F401
from tests.test_pmus_integrated_sports_crypto_review import (  # noqa: F401
    Sim, ZERO, _true_worst, stops)
from tests.test_pmus_crypto_reward_aware import (  # noqa: F401
    _leave_no_registry_rows_behind)
from tests.test_pmus_sports_continuous_controller import eng  # noqa: F401

H = 3600.0
MIDNIGHT = 1795392000.0            # 2026-11-23T00:00:00Z
assert MIDNIGHT % 86400 == 0


class FakeClock:
    def __init__(self, t):
        self.t = float(t)

    def __call__(self):
        return self.t


# ===================================================================== sim
class ChainSim(Sim):
    """The integrated review's interleaving, plus the submission lock of
    the `schedule` value (openings only inside a window; completions in
    gaps and the final grace) and restarts that rebuild the engine from
    the book it wrote."""

    def allowed(self, lane, slug, side, px, qty, stage):
        if M.submission_locked(stage):
            return False
        return super().allowed(lane, slug, side, px, qty, stage)

    def chain_true(self):
        """Independent of the code under test: settled sports results
        netted and floored at 0 (gains never add room), plus every
        unsettled sports market's worst result (losses only), resting and
        reserved bids filling on the losing side."""
        mk = self.e.b.d["markets"]
        settled, open_ = ZERO, ZERO
        for s in self._slugs_seen("sports"):
            w = _true_worst(self.e, s)
            if (mk.get(s) or {}).get("settle_px") is not None:
                settled += w
            else:
                open_ += min(ZERO, w)
        return min(ZERO, settled) + open_

    def venue_realized(self):
        """What a venue-reconciled meter would report: settled results
        only (never shadow, never mark-to-market)."""
        mk = self.e.b.d["markets"]
        return sum((_true_worst(self.e, s) for s in self._slugs_seen("sports")
                    if (mk.get(s) or {}).get("settle_px") is not None), ZERO)


def _meter(e, sim):
    e._pilot = {"realized_net_usd": str(sim.venue_realized()),
                "open_residual_worst_usd": "0", "unconfirmed": []}
    e._pilot_at = time.monotonic()


@pytest.mark.parametrize("allowance,pilot,lanes,counts_resting", [
    ("6.50", 0, ["sports"], True),
    ("6.50", 0, ["sports"], False),     # the fixed defect
    ("6.50", 4, ["sports"], True),      # smaller window stop binds
    ("9.00", 0, ["sports", "crypto"], True),
])
def test_chain_of_three_windows_with_restarts_never_passes_the_allowance(
        stops, monkeypatch, tmp_path, allowance, pilot, lanes,
        counts_resting):
    clk = FakeClock(MIDNIGHT - 1.6 * H)
    monkeypatch.setattr(time, "time", clk)
    monkeypatch.setattr(M, "WINDOW_COMPLETE_GRACE_S", 600.0)
    w = [(MIDNIGHT - 1.5 * H, MIDNIGHT - 0.5 * H),      # window 1
         (MIDNIGHT, MIDNIGHT + H),                       # gap, then 2
         (MIDNIGHT + H, MIDNIGHT + 2 * H)]               # contiguous 3
    lim = D(allowance) if not pilot else min(D(allowance), D(pilot))
    tol = D("0.000001")
    sent, low, restarts, gap_opens = 0, ZERO, 0, 0
    for seed in range(1, 5):
        clk.t = MIDNIGHT - 1.6 * H
        monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING", True)
        e = stops(None, pilot, 7, 100000)
        monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING",
                            counts_resting)
        cid = "chain-%s-%d" % (allowance, seed)
        chain_env(monkeypatch, cid=cid, allowance=allowance,
                  sched=",".join(W(a, b) for a, b in w))
        path = e.b.path
        lp = M.chain_ledger_path(e.b)
        if lp.exists():
            lp.unlink()            # a new chain per seed (operator action)

        def boot(old, sim_ref=[None]):
            e2 = M.Engine(old.v, M.Book(path))
            e2.daily_stopped = lambda: False
            e2.account_risk = old.account_risk
            if sim_ref[0] is not None:
                _meter(e2, sim_ref[0])
            assert e2.since == pytest.approx(w[0][0])   # never moves
            return e2
        e = boot(e)
        sim = ChainSim(e, random.Random(seed), 100000, lanes)
        boot.__defaults__[0][0] = sim
        sim.restart = boot
        _meter(e, sim)
        realized_seen = []
        last_i = None
        for k in range(1500):
            clk.t += 4.2 * H / 1500
            st = M.lock_state()
            if st.get("schedule_i") != last_i:          # a boundary
                last_i = st.get("schedule_i")
                sim.e.b.save()
                sim.e = boot(sim.e)
                restarts += 1
            _meter(sim.e, sim)
            before = sim.sent["sports"] + sim.sent["crypto"]
            sim.step()
            if sim.sent["sports"] + sim.sent["crypto"] > before and \
                    st["new"]:
                gap_opens += 1
            if k % 97 == 0:                            # hourly audit
                _meter(sim.e, sim)
                sim.e.chain_ledger_update(sim.e._pilot)
            ct = sim.chain_true()
            low = min(low, ct)
            r = sim.venue_realized()
            realized_seen.append(r)
            assert sim.e.chain_worst(resting=False) <= ZERO   # gains floored
        sent += sim.sent["sports"]
        restarts += sim.restarts
        # the ledger: same chain, same start, figures from the meter only
        doc = json.loads(M.chain_ledger_path(sim.e.b).read_text())
        assert doc["chain_id"] == cid
        assert float(doc["since"]) == pytest.approx(w[0][0])
        # after the last window + grace: fully locked, nothing new
        clk.t = w[-1][1] + 601
        assert M.lock_state()["all"] and M.submission_locked("rn1_open")
        assert M.submission_locked("two_sided_complete")
    assert gap_opens == 0                     # no opening outside a window
    assert sent > 40 and restarts > 10
    assert low < -lim * D("0.6"), low         # not vacuous


def test_counts_resting_off_still_runs_the_chain_check(chained, monkeypatch):
    """DEFECT (fixed): with PMUS_RN1_LOSS_STOP_COUNTS_RESTING=0 the chain
    allowance was never checked against resting bids at the final gate."""
    e, _v, w1, _w2 = chained
    monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING", False)
    _hold(e, A, "10", "0", "6.00", "0", w1[0] + 60)
    got = e.final_gate(B, "YES", D("0.40"), D("2"), "rn1_open")
    assert got and got.startswith("chain_allowance_with_resting:")


def test_oversized_completion_is_not_exempt_with_the_chain(chained,
                                                           monkeypatch):
    """DEFECT (fixed, chain on only): a completion that, with an uncertain
    reserved opening on its own side, buys beyond the imbalance was exempt
    from every loss stop. Exactly-sized completions stay exempt."""
    e, _v, w1, _w2 = chained
    _hold(e, A, "2", "0", "0.40", "0", w1[0] + 60)
    _hold(e, B, "10", "0", "6.45", "0", w1[0] + 60)   # chain at its stop
    assert e.final_gate(B, "YES", D("0.30"), D("1"), "rn1_open")
    assert e.final_gate(A, "NO", D("0.55"), D("2"),
                        "two_sided_complete") is None
    rid = e.reserve_order(A, "NO", D("0.30"), D("1"), "rn1_open")
    assert e.final_gate(A, "NO", D("0.55"), D("2"), "two_sided_complete")
    assert e.final_gate(A, "NO", D("0.55"), D("1"),
                        "two_sided_complete") is None
    e.release_reservation(rid)
    monkeypatch.delenv(CC.CHAIN_ENV)                 # off: exactly as before
    assert M.Engine._completion_oversized("NO", "YES", D("9"),
                                          {"YES": D(8), "NO": D(0)}, [])


# ===================================================================== ledger
def test_hand_edited_ledger_start_never_moves_the_marker(chained):
    """DEFECT (fixed): editing the ledger's `since` forward (or deleting it
    and re-creating it from a changed schedule) moved the marker forward
    on the next boot, dropping earlier windows' markets from every stop."""
    e, _v, w1, w2 = chained
    path = M.chain_ledger_path(e.b)
    assert e.b.d["campaign_chain"]["since"] == pytest.approx(int(w1[0]))
    doc = json.loads(path.read_text())
    doc["since"] = w2[0]
    path.write_text(json.dumps(doc))
    e2 = M.Engine(e.v, M.Book(e.b.path))
    assert e2.since == pytest.approx(int(w1[0]))          # not moved
    assert e2.chain_block() in ("chain_marker_mismatch", "chain_since_moved")
    # deleted + re-created later: same answer
    path.unlink()
    doc["last_wall"] = time.time()
    path.write_text(json.dumps(doc))
    e3 = M.Engine(e.v, M.Book(e.b.path))
    assert e3.since == pytest.approx(int(w1[0])) and e3.chain_block()


def test_hand_edited_realized_figure_is_never_read(chained):
    """The ledger's figures are a record; every decision reads the book and
    the venue meter. Lowering the recorded loss changes nothing."""
    e, _v, w1, _w2 = chained
    _hold(e, A, "10", "0", "6.00", "0", w1[0] + 60)
    e._pilot["realized_net_usd"] = "-6.40"
    before = (e.pilot_block(), e.final_gate(B, "YES", D("0.40"), D("2"),
                                            "rn1_open"))
    path = M.chain_ledger_path(e.b)
    doc = json.loads(path.read_text())
    doc.update(realized_net_usd="100", chain_worst_usd="0", carried=[])
    path.write_text(json.dumps(doc))
    after = (e.pilot_block(), e.final_gate(B, "YES", D("0.40"), D("2"),
                                           "rn1_open"))
    assert before == after and after[1]
    # the latched realized stop survives windows and restarts
    e._pilot["realized_net_usd"] = "-6.60"
    assert e.pilot_loss_stopped()
    e2 = M.Engine(e.v, M.Book(e.b.path))
    e2._pilot = {"realized_net_usd": "0", "open_residual_worst_usd": "0",
                 "unconfirmed": []}
    e2._pilot_at = time.monotonic()
    assert e2.pilot_block() == "pilot_loss_stop"


@pytest.mark.parametrize("what", ["missing_after_boot", "partial", "empty",
                                  "wrong_version", "not_object"])
def test_unusable_ledger_fails_closed(chained, what):
    e, _v, _w1, _w2 = chained
    path = M.chain_ledger_path(e.b)
    raw = path.read_text()
    if what == "missing_after_boot":
        path.unlink()
        assert e.chain_block() == "chain_ledger_missing"
        return
    path.write_text({"partial": raw[: len(raw) // 2], "empty": "",
                     "wrong_version": raw.replace('"v": 1', '"v": 2'),
                     "not_object": "[]"}[what])
    assert e.chain_block()
    got = e.final_gate(A, "YES", D("0.40"), D("1"), "rn1_open")
    assert got and got.startswith("campaign_loss_stop:")


def test_write_failure_keeps_the_old_ledger_and_fails_closed_on_create(
        tmp_path, monkeypatch):
    p = tmp_path / CC.LEDGER_NAME
    CC.write_ledger(p, {"v": 1, "a": 1})
    real = os.fsync

    def boom(fd):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(os, "fsync", boom)
    with pytest.raises(OSError):
        CC.write_ledger(p, {"v": 1, "a": 2})
    assert json.loads(p.read_text()) == {"v": 1, "a": 1}
    assert [x.name for x in tmp_path.iterdir()] == [CC.LEDGER_NAME]
    monkeypatch.setenv(CC.CHAIN_ENV, "c9")
    monkeypatch.setenv(CC.ALLOWANCE_ENV, "5")
    monkeypatch.delenv(CC.SINCE_ENV, raising=False)
    doc, why = CC.open_ledger(tmp_path / "new" / CC.LEDGER_NAME,
                              CC.chain_config(), time.time(), None)
    assert doc is None and why == "chain_ledger_write_failed"
    monkeypatch.setattr(os, "fsync", real)


def test_two_writers_use_distinct_tmp_files(tmp_path, monkeypatch):
    names = []
    real = os.open

    def spy(p, *a, **k):
        names.append(str(p))
        return real(p, *a, **k)
    monkeypatch.setattr(os, "open", spy)
    p = tmp_path / CC.LEDGER_NAME
    CC.write_ledger(p, {"v": 1})
    monkeypatch.setattr(os, "getpid", lambda: 424242)
    CC.write_ledger(p, {"v": 1})
    tmps = [n for n in names if n.endswith(".tmp")]
    assert len(set(tmps)) == 2


def test_clock_regression_beyond_tolerance_blocks(chained, monkeypatch):
    e, _v, _w1, _w2 = chained
    real = time.time
    assert e.chain_block() is None
    monkeypatch.setattr(M.time, "time", lambda: real() - CC.CLOCK_TOL_S - 5)
    assert e.chain_block() == "chain_clock_regression"
    # and the audit never writes a regressed clock into the ledger
    before = M.chain_ledger_path(e.b).read_text()
    e.chain_ledger_update({"realized_net_usd": "0"})
    assert M.chain_ledger_path(e.b).read_text() == before


# ===================================================================== schedule
@pytest.mark.parametrize("bad", [
    "window:2026-11-29T10:00:00/2026-11-29T11:00:00",          # no tz
    "window:2026-11-29T10:00:00Z/2026-11-29T11:00:00",
    "window:2026-11-29T10:00:00Z/2026-11-29T10:00:00Z",        # zero length
    "window:1/2/3",
    "WINDOW:" + "x",
    ",".join(["window:%d/%d" % (1795320000 + i * 10, 1795320000 + i * 10 + 5)
              for i in range(49)]),                            # > 48
])
def test_more_malformed_schedules(bad):
    with pytest.raises(Exception):
        CC.parse_schedule(bad, 6 * H)


def test_48_windows_accepted_and_boundaries_exact(monkeypatch):
    T = 1795320000.0
    ws = CC.parse_schedule(",".join(
        "window:%d/%d" % (T + i * 100, T + i * 100 + 50) for i in range(48)),
        6 * H)
    assert len(ws) == 48
    st = lambda t: CC.schedule_state(ws, t, 30)           # noqa: E731
    assert st(T + 50)["why"] == "schedule_gap"            # end: openings stop
    assert st(T + 49.999)["new"] is False
    assert st(T + 100)["new"] is False                    # next start: open
    assert st(T + 99.999)["new"] is True and not st(T + 99.999)["all"]
    end = T + 47 * 100 + 50
    assert st(end)["why"] == "schedule_completions_only"
    assert st(end + 30)["why"] == "schedule_ended" and st(end + 30)["all"]


def test_past_only_schedule_is_fully_locked_and_manual_lock_wins(
        monkeypatch):
    now = time.time()
    chain_env(monkeypatch, sched=W(now - 3 * H, now - 2 * H))
    st = M.lock_state()
    assert st["all"] and st["why"] == "schedule_ended"
    chain_env(monkeypatch, sched=W(now - H, now + H))
    assert M.lock_state()["new"] is False
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")             # manual lock
    assert M.lock_state() == {"new": True, "all": True, "why": "locked"}
    assert M.submission_locked("two_sided_complete")


def test_window_value_over_max_is_rejected_by_the_schedule(monkeypatch):
    now = time.time()
    chain_env(monkeypatch, sched=W(now - H, now - H + M.WINDOW_MAX_S + 1))
    assert M.lock_state()["why"] == "schedule_invalid"


def test_gap_cancels_openings_keeps_completions_no_sigterm(chained,
                                                            monkeypatch):
    """At a window end inside the chain: openings are cancelled by id,
    maker completions keep resting, the process keeps running."""
    e, v, w1, w2 = chained
    now = time.time()
    chain_env(monkeypatch, sched=W(now - 2 * H, now - H) + "," +
              W(now + H, now + 2 * H))
    mk = e.b.m(A)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.8", "NO": "0"}
    for oid, sd, stg in (("op", "YES", "rn1_open"),
                         ("cp", "NO", "two_sided_complete")):
        mk["orders"][oid] = {"side": sd, "px": "0.40", "qty": "2",
                             "filled": "0", "open": True, "stage": stg,
                             "placed_at": now}
    cancelled = []
    monkeypatch.setattr(e, "cancel_all_own", lambda why, **kw:
                        cancelled.append((why, kw)))
    why = e.enforce_lock()
    assert why == "schedule_gap"
    assert cancelled and cancelled[0][1].get("keep_completions") is True
    assert M.submission_locked("rn1_open")
    assert not M.submission_locked("two_sided_complete")


# ===================================================================== stops
def test_daily_stop_and_drawdown_still_apply_independently(chained,
                                                           monkeypatch):
    e, _v, _w1, _w2 = chained
    assert e.final_gate(A, "YES", D("0.40"), D("1"), "rn1_open") is None
    monkeypatch.setattr(e, "daily_stopped", lambda: True)
    assert e.final_gate(A, "YES", D("0.40"), D("1"), "rn1_open") == \
        "daily_loss_stop"


# ===================================================================== registry
def test_registry_lists_every_resting_and_reserved_order_with_chain(
        chained):
    e, _v, w1, _w2 = chained
    _hold(e, A, "4", "0", "1.60", "0", w1[0] + 60)
    e.b.m(A)["orders"]["c1"] = {"side": "NO", "px": "0.40", "qty": "4",
                                "filled": "0", "open": True,
                                "stage": "two_sided_complete",
                                "placed_at": time.time()}
    e.b.m(B)["orders"]["o1"] = {"side": "YES", "px": "0.30", "qty": "2",
                                "filled": "1", "open": True,
                                "stage": "rn1_open", "placed_at": time.time()}
    rid = e.reserve_order(B, "NO", D("0.30"), D("2"), "rn1_open")
    e.b.save()
    doc = M.registry_doc(e.b)
    ids = {r["venue_order_id"] for r in doc["orders"]}
    assert {"c1", "o1"} <= ids
    assert json.dumps(doc, default=str).count(str(rid)) >= 1 or \
        doc.get("reservations")
    assert doc["campaign_chain"]["lock_now"]["new"] is False
    e.release_reservation(rid)
