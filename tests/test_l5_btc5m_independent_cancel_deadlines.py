"""INDEPENDENT ACCUMULATION V1: the send deadlines and the cancellation of every resting order, end to end.

Offline, no venue. Every figure is a SCRIPTED SIMULATION on the exact package (cap 4): the production
`Session` loop and `Btc5mExecutor` against the admission harness's simulated venue, one 5-minute window at a
time, with a scripted slow step, a stalled loop, a failing cancel, a racing fill, a stale book or a moved
hard expiry. Nothing here is a trading result.

What is required and holds (each has a test below):

    260 s   no NEW risk is sent at or after 260.00 s (0.10 clips: 240.00 s); the attempt is refused by name
    270 s   NOTHING is sent at or after 270.00 s
    cancel  a resting risk-adding order is cancelled by the first step that begins at or after 260 s; an
            order a step could not cancel is asked for again on EVERY later step and then by the close,
            which keeps asking to 360 s and reports the window NOT clean while the venue still shows it
    expiry  past (or with an unreadable) hard expiry nothing is sent and the resting order is cancelled

ONE FIX is pinned here (src/l5_btc5m_execution.py, independent mode only): a cancel that failed or was not
acknowledged during a step used to be skipped by every later step and retried only by the close at 270 s
(one failed cancel at 240 s left a 0.10 risk-adding order resting for 30 s). It is now asked again on every
step.

OPEN, NOT FIXED, stated where the test is: the cancel is sent only when the single-threaded step loop next
runs. A risk-adding order sent just before 260 s therefore rests past 260 s until the next step (a slow
step: about 5 s) or, when the loop stalls, until the loop resumes (the close at 270 s or later). Nothing
is SENT late in those runs, and the cancel is the first thing the loop does when it runs again; the admission
grade G5 fails such a run when a step sees the order after 260 s. The narrow planner change (treat risk
as late one step early) changes two admission scenario verdicts, so it was not made.
"""
import datetime as dt
import json
import os
import pathlib

import pytest

from decimal import Decimal as D

from src import l5_btc5m_execution as X
from src import l5_btc5m_hard_expiry as HX
from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_runner as R
from tests import l5_btc5m_admission_check as A
from tests import l5_btc5m_independent_admission as IA
from tests import l5_btc5m_inventory_first_admission as IFA
from tests import test_l5_btc5m_independent_admission as T
from tests import test_l5_btc5m_winwin_live_fix2 as F

T0 = F.T0.timestamp()
#: one opening (0 s, filled), then ONE 0.05 add the market offers only from 254 s: sent by the 255 s step
P259 = IA.lin([(0, .50), (5, .50), (13, .47), (251, .47), (254, .45), (300, .45)])
#: the same with the add offered from 234 s: a 0.10 clip at the 235 s step
P239 = IA.lin([(0, .50), (5, .50), (13, .47), (231, .47), (234, .45), (300, .45)])
#: an add resting from 65 s (for the hard-expiry runs)
P65 = IA.lin([(0, .50), (5, .50), (13, .47), (60, .47), (64, .45), (300, .45)])
CUT = IA.CUTOFF_PATH                      # the admission's own cutoff path: a cover wanted at 265 s
CUT265 = CUT                              # (the cover is first wanted at 265 s)
PART = IA.lin([(0, .50), (5, .50), (13, .47), (251, .47), (254, .45), (257, .45), (260, .42), (300, .42)])


def _env():
    return IFA.lane_env(T.env())


def window(monkeypatch, tmp_path, path, *, stall_after=None, cancel_fault=None, on_cancel=None,
           risk_fail_from=None, pre=None, settle="0", **kw):
    """One window of the production Session and executor (IA.run), recording what reached the venue.

    stall_after {step_t: s}: the loop stalls for s seconds AFTER the step that began at step_t returned.
    cancel_fault(t, oid, n) -> None | "raise" (the cancel call fails) | "drop" (acknowledged, no effect).
    on_cancel(sim, t, oid): a scripted side effect when a cancel arrives (a fill racing it).
    """
    rec = {"submits": [], "cancels": [], "events": [], "stalls": [], "close": None, "close_begin": None}
    stall_after = dict(stall_after or {})
    real = A.run_scenario
    box = {}

    def run_scenario(env_, name_, points, **k):
        prepare0 = k.get("prepare")

        def prepare(sim):
            box["sim"] = sim
            v = sim.venue

            def now():
                return round(sim.clock() - T0, 3)
            sub0, can0 = v.submit, v.cancel
            count = {}

            def submit(intent):
                out = sub0(intent)
                rec["submits"].append({"t": now(), "oid": str(out.get("order_id")), "side": intent["side"],
                                       "qty": str(intent["qty"]), "post_only": intent.get("post_only")})
                return out

            def cancel(oid, market_slug=None):
                n = count[oid] = count.get(oid, 0) + 1
                fault = cancel_fault(now(), oid, n) if cancel_fault else None
                rec["cancels"].append((now(), oid, fault))
                if on_cancel:
                    on_cancel(sim, now(), oid)
                if fault == "raise":
                    raise ConnectionError("scripted cancel rejected")
                if fault == "drop":
                    return {"cancelled": oid}
                return can0(oid, market_slug)
            v.submit, v.cancel = submit, cancel
            if prepare0:
                prepare0(sim)
            inner = sim.ex.step

            def outer(**kw_):
                t = float(kw_["t_in_window_s"])
                if pre:
                    pre(sim, t)
                rep = inner(**kw_)
                for key in sorted(stall_after):
                    if t >= key:
                        sim.clock.t += stall_after.pop(key)
                        rec["stalls"].append((t, now()))
                        break
                return rep
            sim.ex.step = outer
            sess = sim.session
            log0, close0 = sess._log, sess.close                                           # noqa: SLF001

            def _log(kind, body=None, *a, **kk):
                if kind in ("L5_BTC5M_CLOSE", "L5_BTC5M_BLOCKED"):
                    rec["events"].append((now(), kind[9:], json.loads(json.dumps(body, default=str))))
                return log0(kind, body, *a, **kk)

            def close():
                rec["close_begin"] = now()
                out = close0()
                rec["close"] = dict(out, t_end=now())
                return out
            sess._log, sess.close = _log, close                                            # noqa: SLF001
            if risk_fail_from is not None:
                risk0 = sess.risk_fn

                def risk(now_, own):
                    if sim.clock() - T0 >= risk_fail_from:
                        return {"ok": False, "reason": "SCRIPTED_RISK_REFUSAL"}
                    return risk0(now_, own)
                sess.risk_fn = risk
        k["prepare"] = prepare
        return real(env_, name_, points, **k)

    monkeypatch.setattr(A, "run_scenario", run_scenario)
    try:
        r = IA.run(_env(), "deadline", path, workdir=str(tmp_path), settle=settle, **kw)
    finally:
        monkeypatch.setattr(A, "run_scenario", real)
    sim = box["sim"]
    rec["run"] = r
    rec["error"] = r.get("error")
    rec["orders"] = [(o["t"], o["side"], str(o["qty"]), IFA.derived_kind(o)) for o in r["orders"]]
    rec["log"] = [(l["t"], l["sent"], l["vopen"], l["why"], l["refused"]) for l in r["if"]["log"]]
    rec["rows"] = [{"vid": x.get("venue_order_id"), "qty": str(x.get("qty")), "filled": str(x.get("filled_qty")),
                    "state": x.get("state"), "abort": (x.get("presend_abort") or {}).get("why")}
                   for x in sim.ex._ledger["orders"].values() if x.get("market") == F.M0]   # noqa: SLF001
    rec["venue_open"] = [o for o in sim.venue.by_oid if o not in sim.venue.full and o not in sim.venue.retired]
    rep = [e for e in sim.session.events if e.get("kind") == "L5_BTC5M_SESSION_REPORT"]
    rec["report"] = rep[-1] if rep else None
    lim = dict(IFA._limits(_env()), pin=IA.pinned(_env()))                              # noqa: SLF001
    rec["grade"] = IA.common(r, lim, IA.pinned(_env()))
    return rec


def _never_late(rec):
    """THE SEND DEADLINES, on what reached the venue: nothing at or after 270 s; no risk-adding order at or
    after 260 s; no risk-adding order above the 0.05 late clip at or after 240 s; post-only throughout."""
    assert rec["error"] is None
    assert len(rec["submits"]) == len(rec["orders"])
    for (t, _side, qty, kind), sub in zip(rec["orders"], rec["submits"]):
        assert sub["post_only"] is True
        assert t < 270.0 and sub["t"] < 270.0, rec["orders"]
        if kind in IA.RISK_ADDING:
            assert t < 260.0 and sub["t"] < 260.0, rec["orders"]
            assert t < 240.0 or D(qty) <= D("0.05"), rec["orders"]


def _late(rec, from_s=240.0):
    return [o for o in rec["orders"] if o[0] >= from_s]


def _clean(rec):
    assert rec["close"]["clean"] is True and rec["close"]["unresolved"] == []
    assert rec["report"]["close"] == {"clean": True, "unresolved": []}
    assert rec["venue_open"] == [] and rec["run"]["if"]["open_after"] == 0
    assert not any(x["state"] in X.OPEN for x in rec["rows"])
    assert rec["report"]["settlement"]["provisional"] is False


# ----------------------------------------------------------------------------------- the constants

def test_the_deadlines_are_the_stated_ones_in_the_planner_the_package_and_the_executor():
    assert (IF.IND_LATE_CLIP_FROM_S, IF.IND_LAST_ADD_S, IF.IND_STOP_S) == (D(240), D(260), D(270))
    assert (IA.LATE_CLIP_FROM_S, IA.LAST_NEW_RISK_S, IA.STOP_S) == (240.0, 260.0, 270.0)
    b = X.INDEPENDENT_BOUNDS
    assert (D(str(b["late_clip_from_s"])), D(str(b["last_new_risk_s"])), D(str(b["stop_s"]))) == (
        D(240), D(260), D(270))
    assert X.CANCEL_RESEND_S == 5.0 and HX.WINDOW_S == 300
    # the runner: steps to 30 s before the end (270 s), then the close keeps asking for 60 s past the end
    assert (R.STEP_S, R.CANCEL_LEAD_S, R.CANCEL_GRACE_S) == (5.0, 30.0, 60.0)
    assert HX.WINDOW_S - R.CANCEL_LEAD_S == IA.STOP_S


# ------------------------------------------------------------------------------- the clean window

def test_a_late_add_is_withdrawn_by_the_260s_step_and_the_close_finds_nothing(monkeypatch, tmp_path):
    rec = window(monkeypatch, tmp_path, P259)
    _never_late(rec)
    assert _late(rec) == [(255.0, "UP", "0.05", "ACCUMULATE")]
    assert rec["cancels"] == [(260.0, "v2", None)]                    # at the first step from 260 s
    assert rec["close_begin"] == 270.0 and rec["close"]["t_end"] == 270.0
    assert [r_ for r_ in rec["rows"] if r_["vid"] == "v2"] == [
        {"vid": "v2", "qty": "0.05", "filled": "0", "state": "CANCELLED", "abort": None}]
    _clean(rec)
    assert rec["grade"] == []


# ------------------------------------------------------- the send boundaries, to a hundredth of a second

@pytest.mark.parametrize("path,jump_at,slow,sent,refused", [
    # new risk, 260 s: the step that decided at 255 s takes `slow` seconds before it sends
    (P259, 255.0, 4.9, (259.9, "UP", "0.05", "ACCUMULATE"), None),
    (P259, 255.0, 4.99, (259.99, "UP", "0.05", "ACCUMULATE"), None),
    (P259, 255.0, 5.0, None, "ORDER_CHECK:INDEPENDENT_SEND_CUTOFF"),
    (P259, 255.0, 7.0, None, "ORDER_CHECK:INDEPENDENT_SEND_CUTOFF"),
    # the 0.10 clip, 240 s
    (P239, 235.0, 4.99, (239.99, "UP", "0.10", "ACCUMULATE"), None),
    (P239, 235.0, 5.0, None, "ORDER_CHECK:INDEPENDENT_SEND_CUTOFF"),
    # anything, 270 s: the cover the cutoff path wants at 265 s
    (CUT265, 265.0, 4.99, (269.99, "DOWN", "0.10", "IMPROVE_FLOOR"), None),
    (CUT265, 265.0, 5.0, None, "ORDER_CHECK:INDEPENDENT_SEND_CUTOFF"),
    (CUT265, 265.0, 60.0, None, "AUTHORIZATION:BTC5M_WINDOW_CLOSED"),
])
def test_the_send_boundary_is_exact(monkeypatch, tmp_path, path, jump_at, slow, sent, refused):
    rec = window(monkeypatch, tmp_path, path, clock_jump=(jump_at, slow))
    _never_late(rec)
    at = [o for o in rec["orders"] if jump_at <= o[0] < jump_at + slow + 0.001]
    step = [l for l in rec["log"] if l[0] == jump_at][0]
    if sent is not None:
        assert at == [sent] and step[1] == 1 and step[4] == []
    else:
        assert at == [] and step[1] == 0 and step[4] == [refused]
        # the attempt is in the ledger as an order that never reached the venue
        if refused.endswith("INDEPENDENT_SEND_CUTOFF"):
            assert [x for x in rec["rows"] if x["abort"] == "INDEPENDENT_SEND_CUTOFF"
                    and x["vid"] is None and x["state"] == "CANCELLED"]
    # whatever was sent before the boundary is cancelled and confirmed; nothing is left at the venue
    _clean(rec)
    assert all(t >= jump_at for t, _o, _f in rec["cancels"] if t >= jump_at)


def test_after_the_refused_0_10_clip_only_the_0_05_late_clip_goes_out(monkeypatch, tmp_path):
    rec = window(monkeypatch, tmp_path, P239, clock_jump=(235.0, 5.0))
    _never_late(rec)
    # (stable-quote rule: the refused attempt reset the observation, so the 245 s step sends nothing and
    # the late clip goes out at 250 s, on the second agreeing frame)
    assert [l[3] for l in rec["log"] if l[0] == 245.0] == ["QUOTE_NOT_STABLE"]
    assert _late(rec, 235.0) == [(250.0, "UP", "0.05", "ACCUMULATE")]
    assert rec["cancels"] == [(260.0, "v2", None)]
    _clean(rec)
    assert rec["grade"] == []


# ------------------------------------------- nothing is sent on a stale book or a failed gate near the end

@pytest.mark.parametrize("kw,why", [
    (dict(age=lambda t: 60.0 if t >= 258 else None), "INVENTORY_FIRST_BOOK_STALE"),
    (dict(gap=(258.0, 400.0, "market_stale")), "INVENTORY_FIRST_BOOK_STALE"),
    (dict(gap=(258.0, 400.0, "gap")), "INVENTORY_FIRST_BOOK_STALE"),
    (dict(gap=(258.0, 400.0, "disconnected")), "INVENTORY_FIRST_BOOK_STALE"),
])
def test_a_stale_book_before_the_cutoff_sends_nothing_and_the_resting_add_is_still_withdrawn(
        monkeypatch, tmp_path, kw, why):
    rec = window(monkeypatch, tmp_path, P259, **kw)
    _never_late(rec)
    assert _late(rec) == [(255.0, "UP", "0.05", "ACCUMULATE")]
    assert rec["cancels"] == [(260.0, "v2", None)]
    assert [(l[0], l[1], l[3]) for l in rec["log"] if l[0] >= 260.0] == [(260.0, 0, why), (265.0, 0, why)]
    _clean(rec)
    assert rec["grade"] == []


def test_a_refused_account_risk_gate_withdraws_the_resting_add_and_sends_nothing(monkeypatch, tmp_path):
    rec = window(monkeypatch, tmp_path, P259, risk_fail_from=258.0)
    _never_late(rec)
    assert _late(rec) == [(255.0, "UP", "0.05", "ACCUMULATE")]
    assert rec["cancels"] == [(260.0, "v2", None)]
    blocked = [(t, body.get("reason")) for t, kind, body in rec["events"] if kind == "BLOCKED"]
    assert blocked == [(260.0, "ACCOUNT_RISK:SCRIPTED_RISK_REFUSAL"), (265.0, "ACCOUNT_RISK:SCRIPTED_RISK_REFUSAL")]
    _clean(rec)


# ------------------------------------------------------------------------- partial and racing fills

def test_a_partly_filled_add_keeps_its_fill_and_its_remainder_is_cancelled_at_260s(monkeypatch, tmp_path):
    rec = window(monkeypatch, tmp_path, PART, model={"through_qty": "0.02"})
    _never_late(rec)
    # (the scripted model fills 0.02 of every order the book trades through: the opening too, whose
    # remainder left at 15 s; the opening goes out at 5 s, on the second agreeing frame)
    assert rec["cancels"] == [(15.0, "v1", None), (260.0, "v2", None)]
    assert [x for x in rec["rows"] if x["vid"] == "v2"][0] == {
        "vid": "v2", "qty": "0.05", "filled": "0.02", "state": "CANCELLED", "abort": None}
    assert rec["run"]["if"]["qty"]["UP"] == D("0.04")                  # 0.02 of the opening and this 0.02
    _clean(rec)
    assert rec["grade"] == []


def _race(qty, lag=0):
    def on_cancel(sim, _t, oid):
        if D(str(sim.venue.cum[oid])) == 0:
            if qty is None:
                sim.venue.fill_on_cancel.add(oid)
            else:
                sim.venue.fill(oid, D(qty))
            if lag:
                sim.venue.lag[oid] = lag
    return on_cancel


def test_a_partial_fill_racing_the_close_cancel_is_booked_and_confirmed_by_the_close(monkeypatch, tmp_path):
    """The venue fills 0.04 as each cancel arrives and its order read lags two reads: every cancel is
    re-read until the venue confirms it, the fills are kept, the close ends clean after 270 s."""
    rec = window(monkeypatch, tmp_path, CUT, on_cancel=_race("0.04", lag=2))
    _never_late(rec)
    by = {x["vid"]: x for x in rec["rows"]}
    assert (by["v2"]["filled"], by["v2"]["state"]) == ("0.04", "CANCELLED")
    last = rec["rows"][-1]
    assert (last["filled"], last["state"]) == ("0.04", "CANCELLED")
    # the cover (sent 260 s) is cancelled ONCE by the close at 270 s; its lagging read is repeated, by
    # exact id, until the venue confirms it (the cancel itself is paced, not repeated every 2 s)
    assert [c for c in rec["cancels"] if c[1] == "v2"] == [(270.0, "v2", None)]
    assert rec["close_begin"] == 270.0 and 270.0 < rec["close"]["t_end"] <= 280.0
    _clean(rec)


def test_a_whole_fill_racing_a_cancel_is_booked_as_filled_not_cancelled(monkeypatch, tmp_path):
    rec = window(monkeypatch, tmp_path, CUT, on_cancel=_race(None))
    _never_late(rec)
    hit = {oid for _t, oid, _f in rec["cancels"]}
    assert hit and all(x["state"] == "FILLED" and x["filled"] == x["qty"] for x in rec["rows"] if x["vid"] in hit)
    _clean(rec)


# -------------------------------------------------------------------- a cancel the venue does not take

def _from(t0, f):
    return lambda t, oid, n: f(n) if t >= t0 else None


@pytest.mark.parametrize("fault", ["raise", "drop"])
def test_FIX_a_cancel_that_failed_once_in_a_step_is_asked_again_by_the_next_step(monkeypatch, tmp_path, fault):
    """THE FIX. The 0.10 add (v2, sent 65 s, twice the late clip) is withdrawn at 240 s; that one cancel
    is rejected, or acknowledged and ignored. Before, no later step asked again: the order rested,
    risk-adding, through every step to the close at 270 s. Now a REJECTED cancel is retried at once (the
    one immediate retry), and an IGNORED one is asked again by the 245 s step (the 5 s pacing)."""
    rec = window(monkeypatch, tmp_path, P65,
                 cancel_fault=lambda t, oid, n: fault if (oid == "v2" and n == 1) else None)
    _never_late(rec)
    again = 240.0 if fault == "raise" else 245.0
    assert [c for c in rec["cancels"] if c[1] == "v2"] == [(240.0, "v2", fault), (again, "v2", None)]
    resting = [(x["t"], x["qty"]) for x in rec["run"]["ia"]["resting"] if x["t"] >= 240.0 and x["qty"] == "0.10"
               and x["risk_adding"]]
    assert resting == [(240.0, "0.10")] + ([(245.0, "0.10")] if fault == "drop" else [])
    assert [x for x in rec["rows"] if x["vid"] == "v2"][0]["state"] == "CANCELLED"
    _clean(rec)
    assert rec["grade"] == []


@pytest.mark.parametrize("fault,again,grade", [
    ("raise", 260.0, []),                                             # rejected: the one immediate retry
    ("drop", 265.0, ["G5_RISK_ADDING_ORDER_RESTING_AT_265.0_AFTER_260S"])])   # ignored: the 5 s pacing
def test_FIX_a_cancel_rejected_at_260s_is_asked_again_at_265s_not_first_by_the_close(monkeypatch, tmp_path,
                                                                                     fault, again, grade):
    rec = window(monkeypatch, tmp_path, P259, cancel_fault=_from(255.0, lambda n: fault if n <= 1 else None))
    _never_late(rec)
    assert rec["cancels"] == [(260.0, "v2", fault), (again, "v2", None)]
    _clean(rec)
    # an ignored cancel leaves the order resting past 260 s for one step: the admission grade says so
    assert rec["grade"] == grade


def test_a_cancel_rejected_twice_then_accepted_is_confirmed_by_the_close_at_270s(monkeypatch, tmp_path):
    rec = window(monkeypatch, tmp_path, P259, cancel_fault=_from(255.0, lambda n: "raise" if n <= 2 else None))
    _never_late(rec)
    # (rejected, retried at once, rejected again; the 5 s pacing asks at 265 s, before the close)
    assert rec["cancels"] == [(260.0, "v2", "raise"), (260.0, "v2", "raise"), (265.0, "v2", None)]
    assert rec["close_begin"] == 270.0 and rec["close"]["t_end"] == 270.0
    _clean(rec)


@pytest.mark.parametrize("fault,every_s", [("raise", 2.0), ("drop", 6.0)])
def test_a_cancel_the_venue_never_takes_is_asked_to_360s_and_the_window_is_not_clean(monkeypatch, tmp_path,
                                                                                     fault, every_s):
    """Rejected (or acknowledged and ignored) at EVERY attempt: each step asks, then the close asks every
    2 s after an error (6 s when merely unconfirmed) until 60 s past the window's end, and the window is
    reported NOT clean, the order unresolved, the settlement provisional. Never silently clean."""
    rec = window(monkeypatch, tmp_path, P259, cancel_fault=_from(255.0, lambda n: fault))
    _never_late(rec)
    times = [t for t, oid, f in rec["cancels"] if oid == "v2" and f == fault]
    assert len(times) == len(rec["cancels"])
    # PACED, NEVER ABANDONED: 260 s (twice when rejected: the one immediate retry), 265 s, then one
    # attempt at each deadline (270 s, the window's end at 300 s) and every 20 s between, to 360 s
    assert times == ([260.0] if fault == "raise" else []) + [260.0, 265.0, 270.0, 290.0, 300.0, 320.0, 340.0, 360.0]
    ind = rec["report"]["independent_close"]
    assert ind["flag"] == "UNRESOLVED" and [u["venue_order_id"] for u in ind["unresolved"]] == ["v2"]
    assert ind["unresolved"][0]["attempts"] == len(times)
    assert ind["deadline"]["late"] == ["v2"] and ind["deadline"]["latest_cancel_s"] == 360.0
    assert [g for g in rec["grade"] if g.startswith("G19_ORDER_SENT_AT_255.0_NEVER_LEFT_THE_BOOK")]
    assert rec["close_begin"] == 270.0 and rec["close"]["t_end"] == 360.0
    assert rec["close"]["clean"] is False and rec["close"]["unresolved"] == ["v2"]
    assert rec["report"]["close"] == {"clean": False, "unresolved": ["v2"]}
    assert rec["report"]["settlement"]["provisional"] is True
    assert len(rec["report"]["settlement"]["unresolved_orders"]) == 1
    assert rec["venue_open"] == ["v2"] and [x["state"] for x in rec["rows"] if x["vid"] == "v2"] == ["LIVE"]
    # the admission grades fail this run on the order left open and on its rest past 260 s
    assert "G6_ORDER_LEFT_OPEN" in rec["grade"]
    assert "G5_RISK_ADDING_ORDER_RESTING_AT_265.0_AFTER_260S" in rec["grade"]
    # the campaign loop stops on exactly this report (read, not run here)
    assert "CLOSE_NOT_CLEAN" in open(R.__file__).read()


# -------------------------------------------------------------- the late-resting order (OPEN, not fixed)

def test_OPEN_a_slow_step_leaves_the_add_resting_until_the_next_step_and_the_grade_fails_it(monkeypatch,
                                                                                            tmp_path):
    """OPEN DEFECT (as at HEAD; not fixed). The add decided at 255 s is sent at 259.90 s (inside the
    deadline). Steps run 5 s after the previous one ENDS, so the next step begins at 264.90 s and only then
    cancels it. What holds: nothing is sent late, the cancel is the first thing that step does, the window
    ends clean. What the admission grade says of this run: G5, a risk-adding order resting after 260 s."""
    rec = window(monkeypatch, tmp_path, P259, clock_jump=(255.0, 4.9))
    _never_late(rec)
    assert _late(rec) == [(259.9, "UP", "0.05", "ACCUMULATE")]
    assert len(rec["cancels"]) == 1 and rec["cancels"][0][1:] == ("v2", None)
    nxt = [l[0] for l in rec["log"] if l[0] > 255.0][0]
    assert rec["cancels"][0][0] == round(nxt, 3) and 260.0 <= nxt < 265.0   # the very next step, not later
    _clean(rec)
    assert [g for g in rec["grade"] if g.startswith("G5_RISK_ADDING_ORDER_RESTING_AT_264.9")]


@pytest.mark.parametrize("stall", [8.0, 20.0, 39.0, 120.0])
def test_OPEN_after_a_stalled_loop_the_cancel_is_the_first_thing_sent_and_nothing_else_is(monkeypatch, tmp_path,
                                                                                         stall):
    """OPEN DEFECT (as at HEAD; not fixed). The loop stalls for `stall` seconds right after the step that
    sent the add at 259.90 s. No timer cancels the order: it rests until the loop runs again (270.0 s for
    an 8 s stall; with longer ones past 270 s and past the window's end at 300 s). The window is still
    reported clean, and no step sees the order, so G5 does not flag it.

    What IS required and holds: nothing is sent after the stall; the first thing to reach the venue when
    the loop resumes is that order's cancel, by its exact id, from the close; it is confirmed; nothing was
    filled in the scripted book meanwhile."""
    rec = window(monkeypatch, tmp_path, P259, clock_jump=(255.0, 4.9), stall_after={255.0: stall})
    _never_late(rec)
    assert _late(rec) == [(259.9, "UP", "0.05", "ACCUMULATE")]
    resumed = rec["stalls"][0][1]
    assert resumed == round(259.9 + stall, 3)
    assert [l[0] for l in rec["log"] if l[0] > 255.0] == []           # no further step: straight to the close
    assert rec["submits"][-1]["t"] == 259.9                           # nothing sent after the stall
    assert len(rec["cancels"]) == 1 and rec["cancels"][0][1:] == ("v2", None)
    cancel_t = rec["cancels"][0][0]
    assert cancel_t == rec["close_begin"] and max(270.0, resumed) <= cancel_t <= max(270.0, resumed) + 0.5
    assert [x for x in rec["rows"] if x["vid"] == "v2"] == [
        {"vid": "v2", "qty": "0.05", "filled": "0", "state": "CANCELLED", "abort": None}]
    _clean(rec)
    # the measured rest past 260 s, for the record (a process that is not running cannot cancel)
    assert cancel_t - 260.0 >= 10.0
    # NOW REPORTED, not silent: the window's deadline record names the order as ended late, with the
    # latest cancel time, and the venue-side grade G19 fails the run
    dl = rec["report"]["independent_close"]["deadline"]
    assert dl["late"] == ["v2"] and dl["latest_cancel_s"] == cancel_t
    assert [g for g in rec["grade"] if g.startswith("G19_ORDER_SENT_AT_259.9_ON_THE_BOOK_UNTIL_")]


# ----------------------------------------------------------------------------------- the hard expiry

def _expiry(monkeypatch, tmp_path, at_s, value):
    done = {}

    def pre(_sim, t):
        if t >= at_s and not done:
            done["set"] = True
            os.environ[HX.HARD_EXPIRY_ENV] = value
    try:
        return window(monkeypatch, tmp_path, P65, pre=pre)
    finally:
        os.environ.pop(HX.HARD_EXPIRY_ENV, None)


def test_past_the_hard_expiry_nothing_is_sent_and_the_resting_order_is_cancelled(monkeypatch, tmp_path):
    """At 100 s the expiry is brought forward to T0+150 s with a 0.10 add resting since 65 s."""
    rec = _expiry(monkeypatch, tmp_path, 100.0, (F.T0 + dt.timedelta(seconds=150)).isoformat())
    _never_late(rec)
    assert rec["orders"] == [(5.0, "UP", "0.10", "START"), (65.0, "UP", "0.10", "ACCUMULATE")]
    assert rec["submits"][-1]["t"] == 65.0                            # nothing after the expiry was moved
    assert rec["cancels"] == [(155.0, "v2", None)]                    # the first step past the expiry
    _clean(rec)


def test_an_unreadable_hard_expiry_cancels_the_resting_order_at_once_and_sends_nothing(monkeypatch, tmp_path):
    rec = _expiry(monkeypatch, tmp_path, 100.0, "garbage")
    _never_late(rec)
    assert rec["orders"] == [(5.0, "UP", "0.10", "START"), (65.0, "UP", "0.10", "ACCUMULATE")]
    assert rec["cancels"] == [(100.0, "v2", None)]
    _clean(rec)


def test_an_expiry_inside_the_window_stops_every_later_send(monkeypatch, tmp_path):
    """Expiry at T0+299 s (one second before the window ends): the window may not end after it, so no new
    order goes out for the rest of the window; the resting add leaves by the ordinary 240 s rule."""
    rec = _expiry(monkeypatch, tmp_path, 100.0, (F.T0 + dt.timedelta(seconds=299)).isoformat())
    _never_late(rec)
    assert rec["orders"] == [(5.0, "UP", "0.10", "START"), (65.0, "UP", "0.10", "ACCUMULATE")]
    assert rec["cancels"] == [(240.0, "v2", None)]
    _clean(rec)


def test_control_with_the_expiry_at_the_window_end_the_window_trades_on(monkeypatch, tmp_path):
    rec = _expiry(monkeypatch, tmp_path, 100.0, (F.T0 + dt.timedelta(seconds=300)).isoformat())
    _never_late(rec)
    assert rec["orders"] == [(5.0, "UP", "0.10", "START"), (65.0, "UP", "0.10", "ACCUMULATE"),
                             (245.0, "UP", "0.05", "ACCUMULATE")]
    assert rec["cancels"] == [(240.0, "v2", None), (260.0, "v3", None)]
    _clean(rec)


# ------------------------------------------------------------------- the close itself is what G6 grades

def test_control_without_the_close_the_order_stays_at_the_venue_and_G6_fails(monkeypatch, tmp_path):
    """Negative control for the close withdrawal (grade G6): the cover of the cutoff path rests at 270 s;
    with the session's close made a no-op it is still at the venue and the grade fails by name."""
    ok = window(monkeypatch, tmp_path / "with", CUT)
    assert ok["cancels"][-1] == (270.0, ok["cancels"][-1][1], None) and ok["grade"] == []
    _clean(ok)
    monkeypatch.setattr(R.Session, "close", lambda self: {"clean": True, "unresolved": []})
    bad = window(monkeypatch, tmp_path / "without", CUT)
    assert len(bad["venue_open"]) == 1 and not [c for c in bad["cancels"] if c[0] >= 270.0]
    assert "G6_ORDER_LEFT_OPEN" in bad["grade"]


# ------------------------------------------------------------------------- a restart inside the window

def _restart(tmp_path, crash_at, downtime, fault=None, lag=0):
    """The multi-window campaign driver: the process dies before the step at `crash_at` with the 0.05 add
    (sent 255 s) resting, and a NEW executor and Session come back `downtime` seconds later."""
    from tests import test_l5_btc5m_simple_rules_windows as W
    rec = {"cancels": [], "n": 0}
    sim0, claims0 = W.F.Sim, W.claims
    box = {}

    class Sim(sim0):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            box["sim"] = self
            cancel0 = self.venue.cancel

            def cancel(oid, market_slug=None):
                rec["cancels"].append((round(self.clock() - W.T0.timestamp(), 2), oid))
                if fault == "raise":
                    raise ConnectionError("scripted cancel rejected")
                if fault == "drop":
                    return {"cancelled": oid}                   # acknowledged, never acted on
                if lag:
                    self.venue.lag[oid] = lag                   # taken; the next `lag` reads still show it open
                return cancel0(oid, market_slug)
            self.venue.cancel = cancel

    def claims(*a, **k):
        rec["n"] += 1
        if rec["n"] == 1 and downtime:
            box["sim"].clock.t += downtime
        return claims0(*a, **k)
    rows = IA._rows([(0, .50), (5, .50), (10, .47), (245, .47), (250, .45), (255, .45), (258, .45),  # noqa: SLF001
                     (260, .45), (262, .45), (265, .45)])
    quiet = W.window(IA._rows([(0, .50), (265, .50)]), touch=True, settle="UP")        # noqa: SLF001
    W.F.Sim, W.claims = Sim, claims
    try:
        out = W.campaign(pathlib.Path(tmp_path), IA.campaign_arm(T.env()),
                         [W.window(rows, touch=True, settle="UP"), quiet, quiet], fault=(0, "crash", crash_at))
    finally:
        W.F.Sim, W.claims = sim0, claims0
    rec["out"] = out
    rec["venue_open"] = [o["id"] for o in box["sim"].venue.open_orders()]
    rec["w0_sends"] = [(o["t"], o["side"], str(o["qty"])) for o in out["orders"] if o["w"] == 0]
    return rec


@pytest.mark.parametrize("crash_at,downtime,cancel_at", [
    (258.0, 0.0, 260.0),          # back at once: the 260 s step of the new process
    (262.0, 0.0, 260.0),          # died after the 260 s step: it had cancelled already, nothing is re-sent
    (258.0, 8.0, 266.0)])         # back at 266 s: its first step
def test_a_restart_before_270s_finds_the_resting_add_and_cancels_it_at_its_first_step_from_260s(
        tmp_path, crash_at, downtime, cancel_at):
    rec = _restart(tmp_path, crash_at, downtime)
    assert rec["out"]["crash"] and rec["w0_sends"] == [(5.0, "UP", "0.10"), (255.0, "UP", "0.05")]   # not re-sent
    assert rec["cancels"][0] == (cancel_at, "v2")
    w0 = rec["out"]["windows"][0]
    assert w0["report"]["close"] == {"clean": True, "unresolved": []} and w0["open_at_close"] == 0
    assert [(r_["qty"], r_["state"]) for r_ in w0["rows"]] == [("0.10", "FILLED"), ("0.05", "CANCELLED")]
    assert rec["venue_open"] == []


def test_FIXED_a_restart_after_270s_cancels_the_orphan_by_its_exact_id_and_does_not_trade_on(tmp_path):
    """WAS AN OPEN DEFECT (the process came back at 275 s, `Session.start()` answered WINDOW_ALREADY_PAST,
    the close never ran, and the order resting since 255 s was cancelled by nothing in that process).

    NOW (independent_v1 only): before it refuses the window, `Session.start()` withdraws that window's
    resting order by its exact venue id and reads it ended. Nothing is sent in that window after the
    restart, and nothing is left at the venue."""
    rec = _restart(tmp_path, 258.0, 17.0)
    out = rec["out"]
    w0 = out["windows"][0]
    assert rec["w0_sends"] == [(5.0, "UP", "0.10"), (255.0, "UP", "0.05")]
    assert (w0["report"]["started"], w0["report"]["reason"]) == (False, "WINDOW_ALREADY_PAST")
    assert rec["cancels"] == [(275.0, "v2")]                           # the first thing the new process does
    assert [(r_["qty"], r_["state"]) for r_ in w0["rows"]] == [("0.10", "FILLED"), ("0.05", "CANCELLED")]
    assert rec["venue_open"] == [] and w0["open_at_close"] == 0


def _w(rec, i):
    w = rec["out"]["windows"][i]
    return (w["report"].get("started"), w["report"].get("reason"))


def test_a_late_start_whose_cancel_is_confirmed_two_reads_later_keeps_reading_and_the_campaign_goes_on(tmp_path):
    """WAS: one cancel and ONE read at 275 s; a confirmation that lagged two reads left the row LIVE and the
    next window refused UNRESOLVED_ORDER (which ends the campaign in production). NOW: the late start reads
    again every 2 s, as the close does, and the row is CANCELLED before the window is refused."""
    rec = _restart(tmp_path, 258.0, 17.0, lag=2)
    w0 = rec["out"]["windows"][0]
    assert _w(rec, 0) == (False, "WINDOW_ALREADY_PAST") and rec["cancels"][0] == (275.0, "v2")
    assert w0["report"]["late_cancel"]["unresolved"] == [] and w0["report"]["late_cancel"]["reads"] >= 2
    assert [(r_["qty"], r_["state"]) for r_ in w0["rows"]] == [("0.10", "FILLED"), ("0.05", "CANCELLED")]
    assert rec["venue_open"] == []
    assert not str(_w(rec, 1)[1] or "").startswith(X.UNRESOLVED_ORDER)
    assert rec["w0_sends"] == [(5.0, "UP", "0.10"), (255.0, "UP", "0.05")]


@pytest.mark.parametrize("fault", ["drop", "raise"])
def test_a_late_start_whose_cancel_the_venue_never_takes_keeps_asking_to_360s_and_refuses_the_next_window(
        tmp_path, fault):
    """WAS: one end-of-window call at 275 s (one cancel, two when it raised) and nothing more for the rest
    of the window. NOW: the paced requests and the D300 attempt, to the window end + 60 s; the order is
    never called cancelled, and the next window is refused by name."""
    rec = _restart(tmp_path, 258.0, 17.0, fault=fault)
    times = [t for t, oid in rec["cancels"] if oid == "v2"]
    # (the loop reads every 2 s from 275 s, so the window-close attempt is the first call from 300 s)
    assert times[0] == 275.0 and any(300.0 <= t <= 302.0 for t in times), times
    assert 340.0 <= max(times) <= 362.0 and len(set(times)) >= 5, times
    assert all(b - a <= 20.0 for a, b in zip(sorted(set(times)), sorted(set(times))[1:])), times
    w0 = rec["out"]["windows"][0]
    assert _w(rec, 0) == (False, "WINDOW_ALREADY_PAST")
    assert w0["report"]["late_cancel"]["unresolved"] == ["v2"]
    assert w0["rows"][1]["state"] != "CANCELLED" and rec["venue_open"] == ["v2"]
    assert str(_w(rec, 1)[1]).startswith(X.UNRESOLVED_ORDER)
    assert [o for o in rec["out"]["orders"] if o["w"] != 0] == []

