"""PMUS_ADAPTIVE_TAKER_COMPLETE (RC1, default OFF): with an UNPAIRED leg
held, the maker completion rests as today; when the light side's ask +
the held average + the taker fee per contract <= the simple profile's pair
cap, the residual is completed with an IOC BUY (stage
adaptive_taker_complete). Completion only; qty <= the residual; every
new-exposure gate (lock, account risk, latch, final gate, loss stops)
applies. No network, no orders, no money."""
from decimal import Decimal as D

import pytest

from src import pmus_micro_executor as MX
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)


def _prob(p="0.25"):
    p = D(p)
    return {"p": p, "lo": p - D("0.01"), "hi": p + D("0.01"),
            "source": "live:intl", "age_s": "1"}


def _setup(bb, monkeypatch, on=True, allow=True,  # noqa: F811
           bid="0.23", ask="0.24", no="0.4", no_cost="0.278"):
    e, v, box = bb
    _ladder(monkeypatch, v, n=1, clip="0.2", edge="0")
    monkeypatch.setattr(M, "ADAPTIVE_TAKER_COMPLETE", on)
    monkeypatch.setattr(M, "ALLOW_TAKER", allow)
    monkeypatch.setattr(M, "EDGE_TAKER", False)
    monkeypatch.setattr(R, "PAIR_CAP", D("0.97"))
    monkeypatch.setattr(M, "BEST_BID_ACQ_PAIR_CAP", D("0.97"))
    monkeypatch.setattr(R, "QTY", D("3"))
    v.bid, v.ask = D(bid), D(ask)
    box["prob"] = _prob()
    mk = e.b.m(SLUG)
    if no is not None:
        mk["pos"]["NO"], mk["cost"]["NO"] = D(no), D(no_cost)
    v.sends = []

    def place(slug, side, px, qty, stage, post_only=True, action="BUY"):
        v.n += 1
        oid = "o%d" % v.n
        v.orders[oid] = {"slug": slug, "side": side, "px": px, "qty": qty,
                         "filled": D(0), "open": True, "action": action}
        v.sends.append((side, D(str(px)), D(str(qty)), stage, post_only))
        return oid
    monkeypatch.setattr(v, "place", place)
    return e, v, box


def _taker(v):
    return [s for s in v.sends if not s[4]]


def _fill_open(v, side):
    for o in v.orders.values():
        if o["open"] and o["side"] == side:
            o["filled"], o["open"] = o["qty"], False
            return o
    raise AssertionError("no open order")


# ------------------------------------------------------------ default off
def test_default_off_and_not_a_completion_stage():
    import os
    if os.getenv("PMUS_ADAPTIVE_TAKER_COMPLETE") is None:
        assert M.ADAPTIVE_TAKER_COMPLETE is False
    # judged as new exposure by every gate (no completion exemption)
    assert not M.is_completion_stage(M.ATC_STAGE)
    assert M.ATC_STAGE in MX.EDGE_TAKER_IOC_STAGES


@pytest.mark.parametrize("on, allow, simple", [
    (False, True, True), (True, False, True), (False, False, True),
    (True, True, False)])
def test_off_or_unauthorized_never_runs_and_maker_path_is_identical(
        bb, monkeypatch, on, allow, simple):  # noqa: F811
    """Flag off (or ALLOW_TAKER off, or not the simple profile): the new
    pass is never even called, so the maker path's sends are exactly the
    baseline's."""
    def run(flag):
        e, v, box = _setup(bb, monkeypatch, on=flag, allow=allow)
        if not simple:
            monkeypatch.setattr(M, "BEST_BID_ACQ_SIMPLE", False)
        for _ in range(3):
            e.step_market(SLUG)
        return list(v.sends)

    def boom(*a, **k):
        raise AssertionError("_atc_pass must not run")
    monkeypatch.setattr(M.Engine, "_atc_pass", boom)
    sends = run(on)
    assert _taker_from(sends) == []
    if simple:
        assert sends                   # the maker path did place its bids


def _taker_from(sends):
    return [s for s in sends if not s[4]]


def test_off_sends_equal_baseline_byte_for_byte(bb, monkeypatch,  # noqa
                                                capsys):
    """Flag off: no state key, no log line, no taker send. A declining pass
    (flag on, returns False) leaves the maker path's sends and log lines
    byte-identical to the flag-off run."""
    def run(on):
        e, v, box = _setup(bb, monkeypatch, on=on, bid="0.26", ask="0.27")
        e.b.d["markets"].clear()
        v.orders.clear()
        v.n = 0
        mk = e.b.m(SLUG)
        mk["pos"]["NO"], mk["cost"]["NO"] = D("0.4"), D("0.278")
        capsys.readouterr()
        for _ in range(3):
            e.step_market(SLUG)
        out = [l.split('"t":', 1)[0] + l.split('"t":', 1)[1].split(",", 1)[1]
               if '"t":' in l else l
               for l in capsys.readouterr().out.splitlines()
               if "L5_LIVE" not in l and "_not_configured" not in l]
        return list(v.sends), out, e.b.m(SLUG)
    off, out_off, mk_off = run(False)
    assert off and _taker_from(off) == []
    assert "adaptive_complete" not in mk_off and "atc_why" not in mk_off
    assert not any("ADAPTIVE_COMPLETE" in l for l in out_off)
    monkeypatch.setattr(M.Engine, "_atc_pass", lambda self, *a: False)
    on, out_on, _mk = run(True)
    assert on == off
    assert out_on == out_off


# ------------------------------------------------------------- behaviour
def test_cheap_ask_completes_the_residual_with_one_ioc(bb, monkeypatch,  # noqa
                                                        capsys):
    e, v, box = _setup(bb, monkeypatch)
    e.step_market(SLUG)
    t = _taker(v)
    # 0.24 + 0.695 + fee 0.01/0.4 = 0.96 <= 0.97
    assert t == [("YES", D("0.24"), D("0.4"), M.ATC_STAGE, False)]
    rows = logged(capsys, "ADAPTIVE_COMPLETE")
    sub = [r for r in rows if r["status"] == "submitted"][0]
    assert D(sub["pair_cost_after_fee"]) == D("0.96")
    _fill_open(v, "YES")
    e.step_market(SLUG)                    # fill read back: flat pair
    mk = e.b.m(SLUG)
    assert D(str(mk["pos"]["YES"])) == D("0.4") == D(str(mk["pos"]["NO"]))
    assert mk["adaptive_complete"]["state"] == "done"
    assert len(_taker(v)) == 1             # nothing more once paired


def test_never_opens_or_extends(bb, monkeypatch):  # noqa: F811
    # flat: nothing to complete
    e, v, box = _setup(bb, monkeypatch, no=None)
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker(v) == []


def test_balanced_inventory_sends_no_taker(bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("0.4"), D("0.1")
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker(v) == []


def test_only_the_light_side_is_bought(bb, monkeypatch):  # noqa: F811
    # YES held heavy -> the completion buys NO at 1 - bid
    e, v, box = _setup(bb, monkeypatch, bid="0.75", ask="0.76", no=None)
    mk = e.b.m(SLUG)
    mk["pos"]["YES"], mk["cost"]["YES"] = D("0.4"), D("0.276")  # avg 0.69
    e.step_market(SLUG)
    t = _taker(v)
    assert t and all(s[0] == "NO" for s in t)
    assert t[0][1] == D("0.25") and t[0][2] == D("0.4")


@pytest.mark.parametrize("depth, want", [((D("1000"), D("0.1")), D("0.1")),
                                         ((D("1000"), D("1000")), D("0.4"))])
def test_qty_never_above_residual_or_displayed_size(bb, monkeypatch,  # noqa
                                                    depth, want):
    e, v, box = _setup(bb, monkeypatch)
    v.depth = depth
    e.step_market(SLUG)
    t = _taker(v)
    assert t and t[0][2] == want <= D("0.4")


def test_qty_bounded_by_completion_room_with_reserved(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(e, "completion_room", lambda slug, side: D("0.15"))
    e.step_market(SLUG)
    t = _taker(v)
    assert t and t[0][2] == D("0.15")


def test_pair_cap_is_judged_after_the_taker_fee(bb, monkeypatch,  # noqa
                                                capsys):
    # 0.27 + 0.695 = 0.965 <= 0.97 before the fee, 0.99 after it
    e, v, box = _setup(bb, monkeypatch, bid="0.26", ask="0.27")
    for _ in range(2):
        e.step_market(SLUG)
    assert _taker(v) == []
    rows = [r for r in logged(capsys, "ADAPTIVE_COMPLETE")
            if r["status"] == "declined"]
    assert rows and rows[0]["why"] == "pair_cap_after_fee"
    # the maker completion still rests (post-only), exactly as today
    assert any(s[0] == "YES" and s[4] for s in v.sends)


def test_resting_maker_completion_is_cancelled_before_crossing(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch, bid="0.26", ask="0.27")
    e.step_market(SLUG)                    # maker YES completion rests
    assert any(o["open"] and o["side"] == "YES" for o in v.orders.values())
    v.bid, v.ask = D("0.23"), D("0.24")    # the ask gets cheap
    e.step_market(SLUG)
    yes_open = [o for o in v.orders.values()
                if o["open"] and o["side"] == "YES"]
    # never a resting maker completion AND a taker completion together
    assert len(yes_open) <= 1
    t = _taker(v)
    if not t:
        e.step_market(SLUG)
        t = _taker(v)
    assert t and t[0][2] == D("0.4")
    yes_open = [o for o in v.orders.values()
                if o["open"] and o["side"] == "YES"]
    assert len(yes_open) == 1 and not v.sends[-1][4]


# ---------------------------------------------------------------- gates
def test_submission_lock_blocks(bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    real = M.submission_locked

    def locked(stage=None, post_only=True):
        if stage == M.ATC_STAGE:
            return True
        return real(stage, post_only)
    monkeypatch.setattr(M, "submission_locked", locked)
    for _ in range(2):
        e.step_market(SLUG)
    assert _taker(v) == []


def test_window_completions_only_grace_blocks_the_taker(monkeypatch):
    # inside a timed window's completions-only grace a maker completion may
    # still rest; a taker completion may not (judged as new exposure)
    monkeypatch.setattr(M, "lock_state", lambda now=None: {
        "new": True, "all": False, "why": "window_completions_only"})
    assert M.submission_locked(M.ATC_STAGE, post_only=False) is True
    assert M.submission_locked("two_sided_complete", post_only=True) is False


def test_account_risk_gate_blocks(bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(e, "account_risk_blocks",
                        lambda *a, **k: "account_loss_room")
    for _ in range(2):
        e.step_market(SLUG)
    assert _taker(v) == []


def test_place_level_account_risk_refuses_the_stage(bb, monkeypatch,  # noqa
                                                    capsys):
    e, v, box = _setup(bb, monkeypatch)
    calls = {"n": 0}

    def arb(*a, **k):
        calls["n"] += 1
        # the step's account-wide read passes; the per-order one refuses
        return None if not a else "order_above_room"
    monkeypatch.setattr(e, "account_risk_blocks", arb)
    e.step_market(SLUG)
    assert _taker(v) == []
    assert logged(capsys, "place_refused_account_risk")


def test_safety_latch_blocks(bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    e.b.d["safety_latch"] = {"why": "drill", "id": "x"}
    for _ in range(2):
        e.step_market(SLUG)
    assert _taker(v) == []


def test_persisted_taker_cumulative_latch_blocks(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch)
    e.b.d["edge_taker"] = {"trades": 5, "halt": "cumulative_loss:-2.5"}
    for _ in range(2):
        e.step_market(SLUG)
    assert _taker(v) == []


def test_campaign_loss_stop_blocks(bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(e, "pilot_block", lambda: "loss_stop_hit")
    for _ in range(2):
        e.step_market(SLUG)
    assert _taker(v) == []


def test_final_gate_loss_stop_refuses_even_if_reached(bb, monkeypatch):  # noqa
    # the final gate does NOT exempt this stage from the loss stops
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(e, "pilot_block", lambda: "loss_stop_hit")
    assert e.final_gate(SLUG, "YES", D("0.24"), D("0.4"), M.ATC_STAGE,
                        post_only=False).startswith("campaign_loss_stop")
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    monkeypatch.setattr(e, "daily_stopped", lambda: True)
    assert e.final_gate(SLUG, "YES", D("0.24"), D("0.4"), M.ATC_STAGE,
                        post_only=False) == "daily_loss_stop"


def test_final_gate_without_allow_taker_refuses(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch, allow=False)
    assert e.final_gate(SLUG, "YES", D("0.24"), D("0.4"), M.ATC_STAGE,
                        post_only=False) == "taker_not_authorized"


def test_residual_cap_and_market_spend_never_exceeded(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch)
    mk = e.b.m(SLUG)
    before = R.committed(mk["pos"], mk["cost"], [])
    e.step_market(SLUG)
    t = _taker(v)
    assert t
    after = R.committed(mk["pos"], mk["cost"],
                        [("YES", t[0][1], t[0][2], False)])
    assert after["unmatched"] <= before["unmatched"] <= R.RESIDUAL_CAP_USD
    assert after["spend"] <= R.PER_MARKET_USD
    # a per-market spend cap that the completion would breach refuses it
    e2, v2, _b = _setup(bb, monkeypatch)
    monkeypatch.setattr(R, "PER_MARKET_USD", D("0.30"))
    e2.b.m(SLUG)["orders"].clear()
    v2.sends.clear()
    mk2 = e2.b.m(SLUG)
    mk2.pop("adaptive_complete", None)
    mk2["pos"]["YES"], mk2["cost"]["YES"] = D("0"), D("0")
    assert e2.final_gate(SLUG, "YES", D("0.24"), D("0.4"), M.ATC_STAGE,
                         post_only=False).startswith("per_market_spend")


def test_pause_and_new_exposure_blocks_decline(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch)
    mk = e.b.m(SLUG)
    spec = v.spec(SLUG)
    assert e._atc_pass(SLUG, mk, spec, D("0.23"), D("0.24"), None, None,
                       "vol_pause", 0.0) is False
    assert e._atc_pass(SLUG, mk, spec, D("0.23"), D("0.24"),
                       "late:excluded", None, None, 0.0) is False
    assert e._atc_pass(SLUG, mk, spec, D("0.23"), D("0.24"), None,
                       "account_risk", None, 0.0) is False
    assert _taker(v) == []


def test_unfilled_ioc_is_not_retried_on_the_same_opportunity(bb,  # noqa
                                                             monkeypatch):
    e, v, box = _setup(bb, monkeypatch)
    e.step_market(SLUG)
    assert len(_taker(v)) == 1
    for o in v.orders.values():            # IOC expired unfilled
        o["open"] = False
    for _ in range(3):
        e.step_market(SLUG)
    assert len(_taker(v)) == 1
    v.bid, v.ask = D("0.22"), D("0.23")    # a changed opportunity
    e.step_market(SLUG)
    assert len(_taker(v)) == 2


def test_edge_taker_position_is_never_paired(bb, monkeypatch):  # noqa
    e, v, box = _setup(bb, monkeypatch)
    e.b.m(SLUG)["edge_taker"] = {"state": "open", "side": "NO"}
    e.step_market(SLUG)
    assert _taker(v) == []


# ------------------------------------------------------------- IOC body
class _T:
    def __init__(self):
        self.sent = []

    def request(self, method, path, body=None):
        if path == "/v1/order/preview":
            req = body["request"]
            return {"order": {"marketSlug": req["marketSlug"],
                              "tif": req["tif"]}}
        self.sent.append(body)
        return {"id": "o%d" % len(self.sent)}


def test_stage_sends_previewed_ioc(monkeypatch):
    monkeypatch.setattr(MX.q1, "outcome_bbo",
                        lambda t, s, side: {"bid": D("0.23"),
                                            "ask": D("0.24")})
    monkeypatch.setattr(MX.q1, "persist_intent", lambda *a, **k: None)
    monkeypatch.setattr(MX.q1, "ledger_append", lambda *a, **k: None)
    t = _T()
    MX.place_limit_buy(t, "m", "YES", D("0.24"), D("0.4"), M.ATC_STAGE,
                       post_only=False)
    assert t.sent and t.sent[0]["tif"] == "TIME_IN_FORCE_IMMEDIATE_OR_CANCEL"
    with pytest.raises(MX.Halt):           # never post-only / unpreviewed
        MX.place_limit_buy(t, "m", "YES", D("0.24"), D("0.4"), M.ATC_STAGE,
                           post_only=True)
