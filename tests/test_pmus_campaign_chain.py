"""Durable campaign chain + authorization schedule (2026-11-29, default
OFF): src/pmus_campaign_chain.py and its wiring in the sports bot."""
import json
import time
from decimal import Decimal as D

import pytest

from src import pmus_campaign_chain as CC
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    eng)
from tests.test_pmus_four_market import A, B, four  # noqa: F401

H = 3600.0


def W(a, b):
    return "window:%s/%s" % (M._iso(a), M._iso(b))


# ------------------------------------------------------------ schedule (pure)
T0 = 1795320000.0


def test_schedule_contiguous_and_gapped_walk_by_itself():
    ws = CC.parse_schedule(",".join([W(T0, T0 + H), W(T0 + H, T0 + 2 * H),
                                     W(T0 + 3 * H, T0 + 4 * H)]), 6 * H)
    st = lambda t: CC.schedule_state(ws, t, 600)      # noqa: E731
    assert st(T0 - 1)["why"] == "schedule_not_started" and st(T0 - 1)["all"]
    assert st(T0)["new"] is False and st(T0)["schedule_i"] == 0
    # contiguous boundary: open on both sides, no gap, no restart
    assert st(T0 + H - 0.001)["new"] is False
    assert st(T0 + H)["new"] is False and st(T0 + H)["schedule_i"] == 1
    # gap: completions only
    g = st(T0 + 2.5 * H)
    assert g["why"] == "schedule_gap" and g["new"] and not g["all"]
    assert st(T0 + 3 * H)["new"] is False
    # final grace, then locked for good (no repeat)
    assert st(T0 + 4 * H + 1)["why"] == "schedule_completions_only"
    assert not st(T0 + 4 * H + 1)["all"]
    for t in (T0 + 4 * H + 600, T0 + 400 * H):
        assert st(t)["why"] == "schedule_ended" and st(t)["all"]


@pytest.mark.parametrize("bad", [
    "", "1", "window:x/y",
    W(T0, T0 + 7 * H),                                     # > max
    W(T0 + H, T0),                                         # reversed
    W(T0, T0 + 2 * H) + "," + W(T0 + H, T0 + 3 * H),       # overlapping
    W(T0 + 2 * H, T0 + 3 * H) + "," + W(T0, T0 + H),       # unordered
    W(T0, T0 + H) + ",runtime",
    W(T0, T0 + H) + ",",
])
def test_schedule_malformed_is_rejected(bad):
    with pytest.raises(Exception):
        CC.parse_schedule(bad, 6 * H)


def chain_env(monkeypatch, cid="c1", allowance="6.50", sched=None,
              since=None):
    monkeypatch.setenv(CC.CHAIN_ENV, cid)
    monkeypatch.setenv(CC.ALLOWANCE_ENV, allowance)
    if since is None:
        monkeypatch.delenv(CC.SINCE_ENV, raising=False)
    else:
        monkeypatch.setenv(CC.SINCE_ENV, since)
    if sched is not None:
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "schedule")
        monkeypatch.setenv(CC.SCHEDULE_ENV, sched)


def test_schedule_lock_requires_a_chain_and_fails_closed(monkeypatch):
    monkeypatch.delenv(CC.CHAIN_ENV, raising=False)
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "schedule")
    monkeypatch.setenv(CC.SCHEDULE_ENV, W(T0, T0 + H))
    st = M.lock_state(T0 + 1)
    assert st["all"] and st["why"] == "schedule_without_chain"
    chain_env(monkeypatch, sched=W(T0, T0 + H) + "," + W(T0, T0 + H))
    st = M.lock_state(T0 + 1)
    assert st["all"] and st["why"] == "schedule_invalid"
    chain_env(monkeypatch, sched=W(T0, T0 + H))
    assert M.lock_state(T0 + 1)["new"] is False
    assert M.lock_state(T0 + H + 86400)["all"]


def test_flag_off_loss_limit_is_the_same_object(monkeypatch):
    monkeypatch.delenv(CC.CHAIN_ENV, raising=False)
    assert M.loss_limit() is M.PILOT_LOSS_USD
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("4"))
    chain_env(monkeypatch, allowance="6.50")
    assert M.loss_limit() == D("4")          # window stop smaller: kept
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))
    assert M.loss_limit() == D("6.50")


# ------------------------------------------------------------ engine
@pytest.fixture
def chained(four, monkeypatch):
    e, v = four
    now = time.time()
    w1, w2 = (now - 3 * H, now - H), (now - H, now + H)
    chain_env(monkeypatch, sched=W(*w1) + "," + W(*w2))
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))     # chain only
    e.since = M.adopt_campaign_marker(e.b)
    e._pilot = {"realized_net_usd": "0", "open_residual_worst_usd": "0",
                "unconfirmed": []}
    e._pilot_at = time.monotonic()
    return e, v, w1, w2


def _hold(e, slug, y, ny, cy, cn, placed):
    mk = e.b.m(slug)
    mk["pos"], mk["cost"] = {"YES": y, "NO": ny}, {"YES": cy, "NO": cn}
    mk["orders"]["f-" + slug] = {
        "side": "YES", "px": "0.40", "qty": y, "filled": y, "open": False,
        "stage": "rn1_open", "placed_at": placed}


def test_marker_is_chain_start_and_ledger_is_durable(chained, tmp_path):
    e, _v, w1, _w2 = chained
    assert e.since == pytest.approx(int(w1[0]))
    path = M.chain_ledger_path(e.b)
    doc = json.loads(path.read_text())
    assert doc["chain_id"] == "c1" and doc["allowance_usd"] == "6.50"
    assert e.chain_block() is None
    # a restart in window 2 keeps the chain start (not window 2's start)
    e2 = M.Engine(e.v, M.Book(e.b.path))
    assert e2.since == e.since
    assert not e2.campaign_marker_mismatch()


@pytest.mark.parametrize("break_", ["corrupt", "id", "allowance", "clock",
                                    "since"])
def test_ledger_problems_fail_closed_completions_still_pass(
        chained, monkeypatch, break_):
    e, _v, _w1, _w2 = chained
    path = M.chain_ledger_path(e.b)
    doc = json.loads(path.read_text())
    if break_ == "corrupt":
        path.write_text("{not json")
    elif break_ == "id":
        monkeypatch.setenv(CC.CHAIN_ENV, "c2")
    elif break_ == "allowance":
        monkeypatch.setenv(CC.ALLOWANCE_ENV, "9")
    elif break_ == "clock":
        doc["last_wall"] = time.time() + 3600
        path.write_text(json.dumps(doc))
    else:
        monkeypatch.setenv(CC.SINCE_ENV, "1")
    assert e.chain_block()
    got = e.final_gate(A, "YES", D("0.40"), D("2"), "rn1_open")
    assert got and got.startswith("campaign_loss_stop:")
    _hold(e, B, "2", "0", "0.80", "0", time.time())
    assert e.final_gate(B, "NO", D("0.40"), D("2"),
                        "two_sided_complete") is None
    if break_ == "id":
        # never overwritten by another chain
        assert json.loads(path.read_text())["chain_id"] == "c1"


def test_carried_inventory_of_an_earlier_window_binds_the_stop(chained):
    e, _v, w1, _w2 = chained
    # window 1 left 10 unpaired YES @ 0.60 = -6.00 worst case
    _hold(e, A, "10", "0", "6.00", "0", w1[0] + 60)
    assert e.chain_worst() == D("-6.00")
    assert e.pilot_block() is None                    # -6.00 > -6.50
    # in window 2: a new 2 @ 0.40 bid would take the chain to -6.80
    got = e.final_gate(B, "YES", D("0.40"), D("2"), "rn1_open")
    assert got and ("6.80" in got)
    # the carried completion bid is counted, and itself never refused
    e.b.m(A)["orders"]["c"] = {"side": "NO", "px": "0.35", "qty": "10",
                               "filled": "0", "open": True,
                               "stage": "two_sided_complete",
                               "placed_at": time.time()}
    assert e.final_gate(A, "NO", D("0.35"), D("2"),
                        "two_sided_complete") is None
    doc = M.registry_doc(e.b)
    assert any(r["venue_order_id"] == "c" for r in doc["orders"])
    assert "campaign_chain" in doc


def test_gains_never_raise_the_room_above_the_allowance(chained):
    e, _v, w1, _w2 = chained
    mk = e.b.m(A)                                     # settled +5.00 gain
    _hold(e, A, "10", "0", "5.00", "0", w1[0] + 60)
    mk["settle_px"] = "1"
    _hold(e, B, "10", "0", "6.20", "0", w1[0] + 90)   # -6.20 open
    assert e.chain_worst() == D("-6.20")
    e._pilot["realized_net_usd"] = "5.00"
    got = e.final_gate(B, "YES", D("0.30"), D("2"), "rn1_open")
    assert got and got.startswith("chain_allowance_with_resting:")


def test_meter_audit_writes_the_ledger(chained):
    e, _v, w1, _w2 = chained
    _hold(e, A, "4", "0", "2.00", "0", w1[0] + 60)
    e.chain_ledger_update({"realized_net_usd": "-0.50",
                           "open_residual_worst_usd": "-2.00"})
    doc = json.loads(M.chain_ledger_path(e.b).read_text())
    assert doc["realized_net_usd"] == "-0.50"
    assert doc["carried"][0]["market"] == A
    assert D(doc["chain_worst_usd"]) == D("-2.00")


def test_chain_status_and_closeout(chained, monkeypatch, capsys):
    e, _v, _w1, w2 = chained
    cs = e.chain_status()
    assert cs["chain"] == "c1" and cs["schedule"]["window_index"] == 1
    assert cs["schedule"]["windows"] == 2
    monkeypatch.setattr(M, "CLOSEOUT_REPORT", True)
    monkeypatch.setattr(M, "WINDOW_COMPLETE_GRACE_S", 0.0)
    real = time.time
    monkeypatch.setattr(M.time, "time", lambda: real() + 2 * H)
    e.closeout_report(True, True)
    out = capsys.readouterr().out
    assert "CAMPAIGN_CLOSEOUT" in out and "CHAIN_CLOSEOUT" in out


def test_off_nothing_new_in_the_registry(four, monkeypatch):
    e, _v = four
    monkeypatch.delenv(CC.CHAIN_ENV, raising=False)
    assert "campaign_chain" not in M.registry_doc(e.b)
    assert e.chain_block() is None and e.chain_status() is None
    assert not M.chain_ledger_path(e.b).exists()
