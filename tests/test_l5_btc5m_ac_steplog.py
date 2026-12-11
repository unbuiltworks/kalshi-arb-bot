"""Adaptive completion on the STEP line and in the SESSION_REPORT.

LOGGING ONLY. On ccd2b79e the executor computed `adaptive_completion_arm`
and (arm B) the `adaptive_completion` trace, but the runner's STEP line
enumerates its keys and dropped both. These tests drive the real
`Session.run()` and parse the line exactly as production prints it
(`emit` -> stdout), for arm A and arm B.

ARM ASSIGNMENT -- READ THIS BEFORE ANALYSING AN A/B.
`adaptive_completion_arm` (src/l5_btc5m_execution.py) assigns by the
5-minute window index SINCE 00:00Z parsed from the market slug: odd -> B,
even -> A. It does NOT use the window's position in the campaign. The two
agree only when the campaign's first window has an EVEN slug index. A
campaign started at 03:15Z (index 39, odd) has campaign window 0 on arm B,
window 1 (03:20Z, idx 40) on A, and so on: "campaign index odd -> B" is
wrong for every window of such a campaign. Because the slug rule is a pure
function of the slug, the arm survives a process restart unchanged; any
campaign-ordinal counter would not.
"""
from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_adaptive_completion as AC
from src import l5_btc5m_controller as C
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests.test_l5_btc5m_execution import clean_env  # noqa: F401

UTC = dt.timezone.utc


@pytest.fixture(autouse=True)
def controller_on(clean_env, monkeypatch):  # noqa: F811
    _SEEN.clear()
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.delenv(RUN.STEP_LOG_EVAL_ENV, raising=False)


def slug(hhmm, day="2026-11-11"):
    return "cpc-btc-updown-5m-%s-%sz" % (day, hhmm)


_SEEN: list = []


def printed(capsys, kind):
    """The lines exactly as production prints them, parsed back. stdout is
    drained once per call and kept, so several kinds can be read."""
    _SEEN.extend(capsys.readouterr().out.splitlines())
    out = []
    for line in _SEEN:
        if line.startswith(kind + " "):
            out.append(json.loads(line[len(kind) + 1:]))
    return out


def run_session(tmp_path, monkeypatch, *, hhmm="1200", inject=None):
    from tests import test_l5_btc5m_runner as TR
    ws = dt.datetime(2026, 11, 11, int(hhmm[:2]), int(hhmm[2:]), tzinfo=UTC)
    monkeypatch.setattr(TR, "M", slug(hhmm))
    monkeypatch.setattr(TR, "WS", ws)
    rig = TR.Rig(tmp_path, monkeypatch, fill_at={12.0: ("v1", "0.05")},
                 venue_kw={"fee": "0", "settle_px": "1"})
    if inject is not None:
        real = rig.ex.step

        def step(*a, **kw):
            return inject(real(*a, **kw))
        rig.ex.step = step
    rig.session.run()
    return rig


# ------------------------------------------------------------ OFF: unchanged
def test_unset_flag_adds_no_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(X.ADAPTIVE_COMPLETION_ENV, raising=False)
    run_session(tmp_path, monkeypatch)
    steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps
    for s in steps:
        assert not any(k.startswith("adaptive_completion") for k in s)
    sess = printed(capsys, "L5_BTC5M_SESSION_REPORT")
    assert all("adaptive_completion" not in r for r in sess)


def test_helper_is_empty_without_the_arm():
    assert RUN.adaptive_completion_step_fields({}) == {}
    assert RUN.adaptive_completion_step_fields(None) == {}
    assert RUN.adaptive_completion_window_summary([], {}) == {}
    assert RUN.AC_ORDER_REASON == AC.AC_REASON


# ------------------------------------------------------- arm A / arm B lines
def test_arm_a_is_logged_without_trace(tmp_path, monkeypatch, capsys):
    """12:00Z = index 144, even -> A. The arm is on every STEP line."""
    monkeypatch.setenv(X.ADAPTIVE_COMPLETION_ENV, "ALTERNATE")
    run_session(tmp_path, monkeypatch, hhmm="1200")
    steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps
    for s in steps:
        a = s["adaptive_completion_arm"]
        assert a["arm"] == "A" and a["on"] is False
        assert a["window_index"] == 144
        assert "adaptive_completion" not in s
    rep = printed(capsys, "L5_BTC5M_SESSION_REPORT")[0]
    assert rep["adaptive_completion"]["arm"]["arm"] == "A"
    assert rep["adaptive_completion"]["steps"] == len(steps)


def test_arm_b_is_logged_with_trace(tmp_path, monkeypatch, capsys):
    """11:55Z = index 143, odd -> B. Real executor, real trace."""
    monkeypatch.setenv(X.ADAPTIVE_COMPLETION_ENV, "ALTERNATE")
    run_session(tmp_path, monkeypatch, hhmm="1155")
    steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps
    for s in steps:
        assert s["adaptive_completion_arm"]["arm"] == "B"
        assert s["adaptive_completion_arm"]["window_index"] == 143
        tr = s["adaptive_completion"]
        assert tr["action"] and tr["why"]
        assert tr["budget_usd"] == "0.05"
    rep = printed(capsys, "L5_BTC5M_SESSION_REPORT")[0]
    assert rep["adaptive_completion"]["arm"]["arm"] == "B"
    assert sum(rep["adaptive_completion"]["actions"].values()) == len(steps)


DOWN_HELD = {"UP": {"qty": "0", "cost": "0"},
             "DOWN": {"qty": "0.08", "cost": "0.0448"}}


def _reprice_trace():
    """A genuine REPRICE trace from the production decision function."""
    p = C.Params(adaptive_completion=True, ac_loss_budget_usd=D("0.05"),
                 ac_min_dwell_s=20.0, ac_ev_margin_usd=D("0.002"),
                 straddle_max_window_loss_usd=D("0.50"),
                 max_exposure_usd=D("2.00"))
    out = AC.apply({"action": C.HOLD_OR_SKIP, "why": "STRADDLE_RESTING",
                    "orders": [], "evaluation": {"pair_completion": {}}},
                   book={"bid": "0.70", "ask": "0.72", "bid_shares": "20",
                         "ask_shares": "20"},
                   t_in_window_s=60, inventory=DOWN_HELD, resting=[],
                   p_up=0.80, loss_room_usd="2.00", params=p)
    tr = out["adaptive_completion"]
    assert tr["action"] == "REPRICE"
    tr = dict(tr, cancels=[{"id": "coid-SECRET-1", "why": "AC_REPLACE_CORE"}])
    return tr


def test_arm_b_reprice_trace_fields_and_no_ids(tmp_path, monkeypatch,
                                               capsys):
    tr = _reprice_trace()

    def inject(rep):
        if isinstance(rep, dict) and rep.get("adaptive_completion_arm"):
            rep = dict(rep, adaptive_completion=tr,
                       placed=list(rep.get("placed") or []) + [{
                           "side": "UP", "price": "0.70", "qty": "0.08",
                           "reason": AC.AC_REASON,
                           "client_order_id": "coid-SECRET-2",
                           "venue_order_id": "VENUE-SECRET-3"}],
                       cancelled=list(rep.get("cancelled") or []) + [
                           {"id": "coid-SECRET-1"}])
        return rep
    monkeypatch.setenv(X.ADAPTIVE_COMPLETION_ENV, "ALTERNATE")
    run_session(tmp_path, monkeypatch, hhmm="1155", inject=inject)
    steps = printed(capsys, "L5_BTC5M_STEP")
    s = steps[0]
    t = s["adaptive_completion"]
    assert t["action"] == "REPRICE" and t["why"] == "EV_BETTER"
    assert t["price"] == "0.70" and t["qty"] == "0.08"
    assert t["ev_hold"] is not None and t["ev_reprice"] is not None
    assert D(t["ev_reprice"]) > D(t["ev_hold"])
    c0 = t["candidates"][0]
    assert set(c0) >= {"price", "rung", "p_fill", "ev", "payoff_if_filled",
                       "refused", "budget_remaining_usd"}
    worst = min(D(v) for v in c0["payoff_if_filled"].values())
    assert D(c0["budget_remaining_usd"]) == D("0.05") + worst
    assert t["cancels"] == ["AC_REPLACE_CORE"] and t["cancels_sent"] == 1
    assert {"side": "UP", "price": "0.70", "qty": "0.08",
            "outcome": "PLACED"} in t["orders"]
    blob = json.dumps({k: v for k, v in s.items()
                       if k.startswith("adaptive_completion")})
    assert "SECRET" not in blob
    assert "account" not in blob


def test_logging_never_breaks_the_step():
    bad = {"adaptive_completion_arm": {"arm": "B"},
           "adaptive_completion": {"candidates": [object()],
                                   "cancels": "x"},
           "refused": [None, {"order": None}]}
    out = RUN.adaptive_completion_step_fields(bad)
    assert out["adaptive_completion_arm"] == {"arm": "B"}


# ------------------------------------------------- arm vs slug vs campaign
def _idx(hhmm):
    return int(hhmm[:2]) * 12 + int(hhmm[2:]) // 5


def _hhmm(i):
    return "%02d%02d" % (i // 12, (i % 12) * 5)


@pytest.mark.parametrize("start", ["0315", "0320", "2355"])
def test_arm_follows_slug_index_not_campaign_index(monkeypatch, start):
    monkeypatch.setenv(X.ADAPTIVE_COMPLETION_ENV, "ALTERNATE")
    s0 = _idx(start)
    disagree = 0
    for k in range(12):
        i = (s0 + k) % 288
        day = "2026-11-11" if s0 + k < 288 else "2026-11-12"
        a = X.adaptive_completion_arm(slug(_hhmm(i), day))
        assert a["window_index"] == i
        assert a["arm"] == ("B" if i % 2 == 1 else "A")
        by_campaign = "B" if k % 2 == 1 else "A"
        disagree += a["arm"] != by_campaign
    # odd-index start (03:15 = 39): every window disagrees with the
    # campaign-index rule. Even start (03:20 = 40): all agree. 23:55 (287,
    # odd) crossing midnight to index 0: 288 windows a day is even, so the
    # alternation continues across 00:00Z and every window still disagrees.
    if start == "0320":
        assert disagree == 0
    else:
        assert disagree == 12


def test_live_campaign_sequence_from_0315z(monkeypatch):
    monkeypatch.setenv(X.ADAPTIVE_COMPLETION_ENV, "ALTERNATE")
    got = [X.adaptive_completion_arm(slug(h, "2026-12-11"))["arm"]
           for h in ("0315", "0320", "0325", "0330", "0335")]
    assert got == ["B", "A", "B", "A", "B"]


def test_arm_is_stable_across_a_restart(tmp_path, monkeypatch, capsys):
    """Two independent sessions (fresh executor, fresh Session object, same
    ledger directory) on the same window log the same arm: assignment has
    no in-process state to lose."""
    monkeypatch.setenv(X.ADAPTIVE_COMPLETION_ENV, "ALTERNATE")
    import os
    r1 = run_session(tmp_path, monkeypatch, hhmm="1155")
    first = {s["adaptive_completion_arm"]["arm"]
             for s in printed(capsys, "L5_BTC5M_STEP")}
    os.remove(r1.session.marker())      # let the restarted session run
    _SEEN.clear()
    run_session(tmp_path, monkeypatch, hhmm="1155")
    second = {s["adaptive_completion_arm"]["arm"]
              for s in printed(capsys, "L5_BTC5M_STEP")}
    assert first == {"B"}
    assert second == {"B"}
    assert X.adaptive_completion_arm(slug("1155"))["arm"] == "B"


# ------------------------------------- FCV per-window A/B through the real STEP line
@pytest.mark.parametrize("hhmm,arm,idx", [("1200", "A", 144), ("1155", "B", 143)])
def test_fcv_alternate_arm_on_every_step_line(tmp_path, monkeypatch, capsys,
                                              hhmm, arm, idx):
    monkeypatch.setenv("L5_BTC5M_WINWIN_FCV", "ALTERNATE")
    monkeypatch.setenv(X.ADAPTIVE_COMPLETION_ENV, "ON")
    run_session(tmp_path, monkeypatch, hhmm=hhmm)
    steps = printed(capsys, "L5_BTC5M_STEP")
    assert steps
    for s in steps:
        f = s["winwin_fcv_arm"]
        assert f["arm"] == arm and f["window_index"] == idx
        assert f["on"] is (arm == "B")
        # adaptive completion is ON in both FCV arms
        assert s["adaptive_completion_arm"]["on"] is True


def test_fcv_unset_adds_no_key(tmp_path, monkeypatch, capsys):
    run_session(tmp_path, monkeypatch, hhmm="1155")
    for s in printed(capsys, "L5_BTC5M_STEP"):
        assert "winwin_fcv_arm" not in s
