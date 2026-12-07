"""PMUS_EDGE_TAKER release-candidate corrections (5 Dec 2026) and the issue
#251 live-readiness checklist, end to end through the engine with the venue
mocked at the client boundary. No network, no orders, no money.

Checklist item -> test (other files cover the rest, named in each block):
  taker-only switch leak (LIVE 3 Dec MIN-LAC)   test_taker_only_*
  config inert at boot                          test_config_check_*
  real fee per fill, fractional qty, rounding   test_exact_decision_fee_*
  entry reserved loss incl. fees / held exits   test_strict_*
  durable stop across restart                   test_exit_net_is_durable_*
  terminal partial IOC fills, held-qty SELL     test_partial_*
  IOC exit refused / suspended                  test_exit_not_accepted_*
  depth from another touch                      test_depth_touch_mismatch_*
  stale / disconnected fair, causal age         test_intl_silence_*
  contract mapping (reversed refused)           test_reversed_outcome_*
  transport IOC preview, CANCELED partial       test_venue_*
  hard expiry / grace: test_pmus_edge_taker.py (window tests)
  shared halt / latch: test_pmus_edge_taker.py
"""
from decimal import Decimal as D

import pytest

from src import pmus_micro_executor as MX
from src import pmus_sports_live_fair as LF
from src import pmus_sports_two_sided as M
from src import pmus_sports_xv as X
from tests.test_pmus_best_bid_20261130 import bb  # noqa: F401
from tests.test_pmus_edge_taker import (_clock, _enter, _fill_last, _prob,
                                        _setup, _taker_sends, _tot)
from tests.test_pmus_edge_taker_ioc import _T
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)


# ------------------------------------------------ taker-only switch leak
def test_taker_only_refuses_every_non_taker_stage_at_place(bb,  # noqa: F811
                                                           monkeypatch,
                                                           capsys):
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", True)
    n0 = v.n
    for stage in ("rn1_open", "rn1_complete", "best_bid", "recovery",
                  "trading_led_open"):
        e.place(SLUG, "YES", D("0.40"), D("1"), stage)
    assert v.n == n0, "nothing reaches the venue"
    rows = logged(capsys, "place_refused_taker_only")
    assert len(rows) == 5 and {r["stage"] for r in rows} >= {"rn1_open"}


def test_taker_only_still_sends_the_taker_legs(bb, monkeypatch,  # noqa: F811
                                               capsys):
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", True)
    e.step_market(SLUG)
    assert _taker_sends(v) == [("YES", D("0.56"), "BUY")]
    _fill_last(v, "YES")
    e.step_market(SLUG)
    box["prob"] = _prob("0.54")
    c["t"] += 5
    e.step_market(SLUG)
    assert _taker_sends(v)[-1] == ("YES", D("0.55"), "SELL")
    assert not logged(capsys, "place_refused_taker_only")


def test_taker_only_gate_inactive_when_switch_off(bb, monkeypatch,  # noqa
                                                  capsys):
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", False)
    e.place(SLUG, "YES", D("0.40"), D("1"), "rn1_open")
    assert not logged(capsys, "place_refused_taker_only")


ALL_NON_TAKER_STAGES = (
    "rn1_open", "rn1_extend", "rn1_complete", "best_bid", "trading_led_open",
    "two_sided_open", "two_sided_complete", "recovery", "completion",
    "crypto_open", "crypto_complete", "reward_open", "spring_rung", "", None)


@pytest.mark.parametrize("taker", [True, False])
def test_taker_only_refuses_every_other_stage_even_with_taker_off(
        bb, monkeypatch, capsys, taker):  # noqa: F811
    """Disarmed deployment: PMUS_EDGE_TAKER=0 with PMUS_EDGE_TAKER_ONLY=1
    leaves NO order path at all (stricter than the switch alone)."""
    e, v, box = _setup(bb, monkeypatch, taker=taker)
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", True)
    n0 = v.n
    for st in ALL_NON_TAKER_STAGES:
        for po, act in ((True, "BUY"), (False, "BUY"), (False, "SELL")):
            e.place(SLUG, "YES", D("0.40"), D("1"), st, post_only=po,
                    action=act)
    assert v.n == n0
    assert len(logged(capsys, "place_refused_taker_only")) == \
        3 * len(ALL_NON_TAKER_STAGES)


def test_taker_off_and_only_on_sends_nothing_over_many_passes(
        bb, monkeypatch, capsys):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch, taker=False)
    monkeypatch.setattr(M, "EDGE_TAKER_ONLY", True)
    for _ in range(6):
        e.step_market(SLUG)
    assert v.n == 0 and _taker_sends(v) == []


def test_every_order_leaves_through_engine_place_only():
    """Structural: the venue's order call is reached ONLY from Engine.place
    (after the taker-only gate), and the micro executor's order function
    only from Venue; batched intents are queued only inside Engine.place,
    after the gate."""
    import ast
    import inspect
    src = inspect.getsource(M)
    tree = ast.parse(src)
    owners = {"v.place": set(), "micro.place_limit_buy": set(),
              "BO.queue": set(), "BO.create_many": set(),
              "self._place": set(), "self._place_no_preview": set()}

    def name(n):
        if isinstance(n, ast.Attribute):
            b = name(n.value)
            return (b + "." if b else "") + n.attr
        if isinstance(n, ast.Name):
            return n.id
        return ""
    for cls in [n for n in tree.body if isinstance(n, (ast.ClassDef,
                                                        ast.FunctionDef))]:
        funcs = [cls] if isinstance(cls, ast.FunctionDef) else \
            [f for f in cls.body if isinstance(f, ast.FunctionDef)]
        for f in funcs:
            for c in ast.walk(f):
                if isinstance(c, ast.Call):
                    nm = name(c.func)
                    for k in owners:
                        if nm.endswith(k):
                            owners[k].add("%s.%s" % (
                                getattr(cls, "name", ""), f.name))
    assert owners["v.place"] == {"Engine.place"}, owners
    venue = {"Venue.place", "Venue._place", "Venue._place_no_preview"}
    assert owners["micro.place_limit_buy"] <= venue, owners
    assert owners["self._place"] | owners["self._place_no_preview"] <= \
        venue, owners
    assert owners["BO.queue"] <= {"Engine.place"}, owners
    assert owners["BO.create_many"] == set(), owners
    body = inspect.getsource(M.Engine.place)
    g = body.index("place_refused_taker_only")
    assert g < body.index("BO.queue(") and g < body.index("self.v.place(")


def test_only_the_two_sided_engine_runs_in_this_service():
    """PMUS_SPORTS_MODE=two_sided: the entrypoint hands the process to
    pmus_sports_two_sided.main() before the L5 spring session can run."""
    import inspect
    from src import pmus_l5_continuous_session as CS
    src = inspect.getsource(CS)
    tail = src[src.index('if __name__ == "__main__":'):]
    assert tail.index("two_sided") < tail.index("raise SystemExit(main())")


# ------------------------------------------------ boot configuration check
def test_config_check_taker_off_is_inert_and_reports_the_lock(
        monkeypatch):
    monkeypatch.setattr(M, "EDGE_TAKER", False)
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    got = M.edge_taker_config_check()
    assert got["inert"] == ["PMUS_EDGE_TAKER_not_1"]
    assert got["locked_now"]["new"] is True and got["locked_now"]["all"]
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "garbage")
    assert M.edge_taker_config_check()["locked_now"]["new"] is True


@pytest.mark.parametrize("allow, bbm, lf, why", [
    (True, True, True, None),
    (False, True, True, ["PMUS_TWO_SIDED_ALLOW_TAKER_not_1"]),
    (True, False, True, ["PMUS_BEST_BID_MODE_not_1:taker_pass_never_runs"]),
    (True, True, False, ["PMUS_LIVE_FAIR_not_1:intl_fair_has_no_age"]),
])
def test_config_check_names_every_inert_switch(monkeypatch, allow, bbm, lf,
                                               why):
    monkeypatch.setattr(M, "EDGE_TAKER", True)
    monkeypatch.setattr(M, "ALLOW_TAKER", allow)
    monkeypatch.setattr(M, "BEST_BID_MODE", bbm)
    monkeypatch.setattr(M, "LIVE_FAIR", lf)
    got = M.edge_taker_config_check()
    assert got["inert"] == why
    assert got["cfg"]["max_usd"] and got["cum_loss_stop"]


def test_config_check_logged_at_boot_and_defaults_frozen():
    import inspect
    src = inspect.getsource(M.Engine.run)
    assert "EDGE_TAKER_CONFIG" in src and "edge_taker_config_check" in src
    # the RC corrections are all default OFF; ENGINE defaults unchanged
    assert M.EDGE_TAKER_EXACT_DECISION_FEE is False
    assert M.EDGE_TAKER_STRICT_RISK is False
    assert M.EDGE_TAKER_DEPTH_MATCH is False
    c = M.EDGE_TAKER_CFG
    assert (c["thr_us"], c["thr_tennis"], c["min_rt"], c["catchup"],
            c["slip"], c["max_qty"], c["max_usd"], c["exit_s"],
            c["max_hold_s"], c["hold_edge"], c["max_age_s"],
            c["max_spread"]) == (
        D("0.03"), D("0.02"), D("0.005"), D("0.6"), D("0.005"), D("2"),
        D("1"), 30.0, 300.0, D("0.01"), D("10"), D("0.05"))


# ------------------------------------------------ fee per fill, small size
def _small(bb, monkeypatch, exact):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setitem(M.EDGE_TAKER_CFG, "max_usd", D("0.05"))
    monkeypatch.setattr(M, "EDGE_TAKER_EXACT_DECISION_FEE", exact)
    monkeypatch.setattr(v, "spec",
                        lambda slug: {"tick": D("0.01"),
                                      "min_qty": D("0.01")})
    box["prob"] = _prob("0.60")
    return e, v, box


def test_exact_decision_fee_rounds_to_zero_on_a_minimum_size_order():
    from src import pmus_fees as FEES
    # $0.05 at 0.56 = 0.08 contracts: the venue charges $0.00 per fill
    assert sum(FEES.taker_fee_order([(D("0.56"), D("0.08"))]), D(0)) == 0
    assert M.Engine._et_fee_pc(D("0.56"), D("0.08")) == 0
    exact = FEES.taker_fee(D("0.56"), D(1), cents=False)
    assert D("0.017") < exact < D("0.0172")


def test_default_rounded_fee_admits_a_minimum_size_trade(
        bb, monkeypatch):  # noqa: F811
    # frozen default (rounded $0 fee): 0.60 - 0.56 - 0 = 4c >= 3c, rt +1.2c
    e, v, box = _small(bb, monkeypatch, exact=False)
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == [("YES", D("0.56"), "BUY")]
    assert D(e.b.m(SLUG)["edge_taker"]["fee_pc"]) == 0


def test_exact_decision_fee_refuses_what_rounding_would_admit(
        bb, monkeypatch):  # noqa: F811
    # exact: 0.60 - 0.56 - 0.0171 = 2.3c < 3c, rt negative: refused
    e, v, box = _small(bb, monkeypatch, exact=True)
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []
    assert not e.b.m(SLUG).get("edge_taker"), "no entry state at all"
    f = M.Engine._et_dec_fee_pc(D("0.56"), D("0.08"))
    assert D("0.60") - D("0.56") - f < M.EDGE_TAKER_CFG["thr_us"]


def test_exact_fee_still_enters_a_real_edge_and_charges_rounded(
        bb, monkeypatch, capsys):  # noqa: F811
    e, v, box = _small(bb, monkeypatch, exact=True)
    box["prob"] = _prob("0.70")
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == [("YES", D("0.56"), "BUY")]
    st = e.b.m(SLUG)["edge_taker"]
    assert D(st["qty"]) == D("0.08")
    assert D(st["fee_pc"]) > D("0.017") and D(st["fee_pc_charged"]) == 0


# ------------------------------------------------ strict reserved loss
def test_fee_reserve_is_conservative_and_rounded_up():
    assert M.edge_taker_fee_reserve(D("1")) == D("0.12")      # .11 + .005
    assert M.edge_taker_fee_reserve(D("0.03")) == D("0.01")
    assert M.edge_taker_fee_reserve(D("0")) == D("0.01")
    from src import pmus_fees as FEES
    for px in ("0.05", "0.30", "0.50", "0.70", "0.95"):
        p = D(px)
        q = (D("1") / p).quantize(D("0.01"), rounding="ROUND_DOWN")
        charged = sum(FEES.taker_fee_order([(p, q)]), D(0))
        assert charged <= M.edge_taker_fee_reserve(p * q), px


def test_strict_reserve_counts_the_entry_fee(bb, monkeypatch):  # noqa: F811
    monkeypatch.setattr(M, "EDGE_TAKER_STRICT_RISK", False)
    assert M.Engine._et_reserve() == D("1")
    monkeypatch.setattr(M, "EDGE_TAKER_STRICT_RISK", True)
    assert M.Engine._et_reserve() == D("1.12")
    # -1.90 - $1 > -3 enters by default; -1.90 - 1.12 <= -3 latches strict
    e, v, box = _setup(bb, monkeypatch)
    e.b.d["edge_taker"] = {"trades": 3, "net": "-1.90"}
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []
    assert _tot(e)["halt"].startswith("cumulative_loss:")


def _other_held(e, qty="1.78", px="0.56", state="open"):
    mk = e.b.m("aec-other")
    mk["edge_taker"] = {"state": state, "side": "YES", "qty": qty,
                        "entry_px": px}
    return mk


def test_strict_counts_held_taker_positions_elsewhere(bb, monkeypatch,  # noqa
                                                     capsys):
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_STRICT_RISK", True)
    monkeypatch.setattr(M, "EDGE_TAKER_CUM_LOSS_STOP", D("2"))
    _other_held(e)
    # 0 - (0.9968 + 0.12) - 1.12 = -2.2368 <= -2: declined, not latched
    assert e._et_open_worst() == D("1.1168")
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []
    assert not _tot(e).get("halt")
    rows = [r for r in logged(capsys, "CANDIDATE_EVAL")
            if r.get("reason") == "cumulative_loss_room_open"]
    assert rows
    # once the other position is closed the room returns
    e.b.m("aec-other")["edge_taker"]["state"] = "done"
    for _ in range(2):
        e.step_market(SLUG)
    assert _taker_sends(v) == [("YES", D("0.56"), "BUY")]


def test_open_worst_ignores_closed_states_and_default_is_unchanged(
        bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    for s in ("done", None):
        _other_held(e, state=s)
        assert e._et_open_worst() == 0
    _other_held(e, state="exiting")
    assert e._et_open_worst() > 0
    monkeypatch.setattr(M, "EDGE_TAKER_STRICT_RISK", False)
    monkeypatch.setattr(M, "EDGE_TAKER_CUM_LOSS_STOP", D("0.01"))
    assert e._et_open_room_ok({"net": "-5"}) is True


# ------------------------------------------------ durable stop
def test_exit_net_is_durable_before_anything_else_runs(bb, monkeypatch,  # noqa
                                                       tmp_path):
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    box["prob"] = _prob("0.54")
    c["t"] += 5
    e.step_market(SLUG)                         # SELL sent
    _fill_last(v, "YES")

    def crash(tot):
        raise KeyboardInterrupt("process killed after the fill was read")
    monkeypatch.setattr(e, "_et_cum_check", crash)
    c["t"] += 1
    with pytest.raises(KeyboardInterrupt):
        e.step_market(SLUG)
    disk = M.Book(e.b.path)                     # restart: read from disk
    net = D(str(disk.d["edge_taker"]["net"]))
    assert net < 0 and net == D(str(e.b.d["edge_taker"]["net"]))
    assert int(disk.d["edge_taker"]["trades"]) == 1


def test_halt_latch_is_on_disk_and_blocks_after_restart(bb,  # noqa: F811
                                                        monkeypatch):
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_RT_LOSS_STOP", D("0.01"))
    _enter(e, v, box)
    box["prob"] = _prob("0.54")
    c["t"] += 5
    e.step_market(SLUG)
    _fill_last(v, "YES")
    c["t"] += 1
    e.step_market(SLUG)
    disk = M.Book(e.b.path)
    assert disk.d["edge_taker"]["halt"].startswith("round_trip_loss:")
    e2 = M.Engine(v, disk)
    e2.guard = None
    monkeypatch.setattr(e2, "rn1_directional_prob", lambda s: _prob("0.70"))
    v.taker = []
    for _ in range(3):
        c["t"] += 40
        e2.step_market(SLUG)
    assert _taker_sends(v) == []


def test_position_left_without_exit_latches_under_strict(bb,  # noqa: F811
                                                         monkeypatch,
                                                         capsys):
    _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_STRICT_RISK", True)
    _enter(e, v, box)
    e.b.m(SLUG)["pos"]["YES"] = "0"             # settled / reduced elsewhere
    e.step_market(SLUG)
    assert e.b.m(SLUG)["edge_taker"]["state"] == "done"
    assert _tot(e)["halt"].startswith("position_left_without_exit:")
    assert M.Book(e.b.path).d["edge_taker"]["halt"]
    assert [r for r in logged(capsys, "TAKER_TRADE")
            if r["status"] == "position_left_without_exit"]


def test_position_left_default_unchanged(bb, monkeypatch):  # noqa: F811
    _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    e.b.m(SLUG)["pos"]["YES"] = "0"
    e.step_market(SLUG)
    assert e.b.m(SLUG)["edge_taker"]["state"] == "done"
    assert not _tot(e).get("halt")


# ------------------------------------------------ terminal partial fills
def _fill_part(v, side, q):
    for o in reversed(list(v.orders.values())):
        if o["side"] == side and o["open"]:
            o["filled"], o["open"] = D(q), False
            return o
    raise AssertionError("no open %s order" % side)


def test_partial_ioc_entry_holds_only_the_fill_and_sells_only_that(
        bb, monkeypatch, capsys):  # noqa: F811
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    e.step_market(SLUG)
    e.step_market(SLUG)
    assert _taker_sends(v) == [("YES", D("0.56"), "BUY")]
    _fill_part(v, "YES", "0.50")               # IOC: 0.50 of 1.78, rest gone
    e.step_market(SLUG)
    st = e.b.m(SLUG)["edge_taker"]
    assert st["state"] == "open" and D(st["qty"]) == D("0.50")
    assert D(str(e.b.m(SLUG)["pos"]["YES"])) == D("0.50")
    box["prob"] = _prob("0.54")
    c["t"] += 5
    e.step_market(SLUG)
    sell = [o for o in v.orders.values() if o.get("action") == "SELL"]
    assert len(sell) == 1 and D(str(sell[0]["qty"])) == D("0.50")
    # nothing above the held quantity may ever be sold
    assert str(e.final_gate(SLUG, "YES", D("0.55"), D("0.51"),
                            "edge_taker_exit", post_only=False,
                            action="SELL")).startswith("sell_above_held")


def test_partial_exit_resells_only_the_remainder(bb, monkeypatch,  # noqa
                                                 capsys):
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    box["prob"] = _prob("0.54")
    c["t"] += 5
    e.step_market(SLUG)                         # SELL 1.78
    _fill_part(v, "YES", "1.00")
    c["t"] += 1
    e.step_market(SLUG)          # 1.00 sold; the 0.78 left is re-sold
    net1 = D(str(_tot(e)["net"]))
    assert net1 < 0 and M.Book(e.b.path).d["edge_taker"]["net"] == str(net1)
    sells = [o for o in v.orders.values() if o.get("action") == "SELL"]
    assert [D(str(o["qty"])) for o in sells] == [D("1.78"), D("0.78")]
    _fill_last(v, "YES")
    c["t"] += 1
    e.step_market(SLUG)
    st = e.b.m(SLUG)["edge_taker"]
    assert st["state"] == "done"
    assert D(str(e.b.m(SLUG)["pos"]["YES"])) == 0
    assert D(str(_tot(e)["net"])) < net1


def test_unfilled_ioc_exit_is_resent_not_latched(bb, monkeypatch):  # noqa
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    box["prob"] = _prob("0.54")
    c["t"] += 5
    e.step_market(SLUG)
    _fill_part(v, "YES", "0")                   # IOC exit: nothing filled
    c["t"] += 1
    e.step_market(SLUG)
    c["t"] += 1
    e.step_market(SLUG)
    sells = [o for o in v.orders.values() if o.get("action") == "SELL"]
    assert len(sells) >= 2 and all(D(str(o["qty"])) == D("1.78")
                                   for o in sells)
    assert not _tot(e).get("halt")


def test_exit_preview_rejected_suspended_market_latches_entries(
        bb, monkeypatch, capsys):  # noqa: F811
    """Suspended / closed market: the venue's preview rejects the SELL (the
    client raises Halt). The position stays held and counted; new entries
    latch off. The send got no definite answer the engine can prove, so
    the SELL is NOT sent again until its reservation has been reconciled
    against the venue's orders and positions (owner 2026-12-07: "An
    uncertain submission must be reconciled before another potentially
    duplicative order is authorized"); once the venue proves it left
    nothing behind, the exit is retried."""
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    real = v.place

    def suspended(slug, side, px, qty, stage, post_only=True, action="BUY"):
        if action == "SELL":
            v.suspended = getattr(v, "suspended", 0) + 1
            raise MX.Halt("PREVIEW_REJECTED:edge_taker_exit")
        return real(slug, side, px, qty, stage, post_only, action)
    monkeypatch.setattr(v, "place", suspended)
    box["prob"] = _prob("0.54")
    for _ in range(3):
        c["t"] += 5
        e.step_market(SLUG)
    assert _tot(e)["halt"].startswith("exit_refused:")
    assert v.suspended == 1, "no second SELL before reconciliation"
    assert [(r["side"], r["action"], r["state"])
            for r in e.reserved_orders(SLUG)] == [
        ("YES", "SELL", "uncertain")]
    assert e.final_gate(SLUG, "YES", D("0.55"), D("1.78"),
                        "edge_taker_exit", post_only=False,
                        action="SELL").startswith(
        "sell_unreconciled_submission")
    assert D(str(e.b.m(SLUG)["pos"]["YES"])) == D("1.78")
    assert e._et_open_worst() > D("0.99")
    assert [r for r in logged(capsys, "TAKER_TRADE")
            if r["status"] == "exit_refused"]
    # the venue shows the position still there in full: a possible fill
    # is not ruled out -> held, still no second SELL
    net = {"v": D("0")}
    monkeypatch.setattr(e, "_venue_net_complete", lambda slug: net["v"])
    acct = {"open_orders": []}
    assert e.release_reconciled_reservations(c["t"] + 60, acct) == 0
    c["t"] += 5
    e.step_market(SLUG)
    assert v.suspended == 1
    # reconciled: no order of ours open at the venue, and its position
    # equals the book's -> the reservation goes and the exit is retried
    net["v"] = D("1.78")
    assert e.release_reconciled_reservations(c["t"] + 60, acct) == 1
    assert e.reserved_orders(SLUG) == []
    c["t"] += 5
    e.step_market(SLUG)
    assert v.suspended == 2, "retried once reconciled"
    c["t"] += 5
    e.step_market(SLUG)
    assert v.suspended == 2, "and held again until the next reconciliation"


def test_exit_refused_by_an_engine_gate_latches_entries(bb,  # noqa: F811
                                                        monkeypatch, capsys):
    """A gate inside place() refuses the SELL (nothing is sent, no order
    id): same outcome, latched, held, counted."""
    c = _clock(monkeypatch)
    e, v, box = _setup(bb, monkeypatch)
    _enter(e, v, box)
    real = e.final_gate

    def gate(slug, side, px, qty, stage, post_only=True, action="BUY",
             **kw):
        if action == "SELL":
            return "market_suspended"
        return real(slug, side, px, qty, stage, post_only=post_only,
                    action=action, **kw)
    monkeypatch.setattr(e, "final_gate", gate)
    box["prob"] = _prob("0.54")
    n = len(_taker_sends(v))
    for _ in range(2):
        c["t"] += 5
        e.step_market(SLUG)
    assert len(_taker_sends(v)) == n, "nothing sent"
    assert _tot(e)["halt"].startswith("exit_refused:")
    assert D(str(e.b.m(SLUG)["pos"]["YES"])) == D("1.78")


# ------------------------------------------------ depth of another touch
def test_depth_touch_mismatch_declines_under_switch(bb, monkeypatch,  # noqa
                                                    capsys):
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_DEPTH_MATCH", True)
    monkeypatch.setattr(v, "top_depth",
                        lambda slug: {"bid": D("0.54"), "bid_qty": D("500"),
                                      "ask": D("0.56"), "ask_qty": D("500")})
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == []
    rows = logged(capsys, "TAKER_DEPTH_MISMATCH")
    assert len(rows) == 1 and rows[0]["depth_bid"] == "0.54"


def test_depth_same_touch_enters(bb, monkeypatch):  # noqa: F811
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(M, "EDGE_TAKER_DEPTH_MATCH", True)
    monkeypatch.setattr(v, "top_depth",
                        lambda slug: {"bid": D("0.55"), "bid_qty": D("12"),
                                      "ask": D("0.56"), "ask_qty": D("900")})
    for _ in range(3):
        e.step_market(SLUG)
    assert _taker_sends(v) == [("YES", D("0.56"), "BUY")]
    assert D(e.b.m(SLUG)["edge_taker"]["qty"]) == D("1.78")


def test_thin_displayed_touch_is_refused_by_the_depth_gate(  # noqa: F811
        bb, monkeypatch, capsys):
    """The engine's existing depth gate (min displayed touch, default 10)
    still applies to the taker entry: a 0.30-lot touch is not taken."""
    e, v, box = _setup(bb, monkeypatch)
    monkeypatch.setattr(v, "top_depth",
                        lambda slug: {"bid": D("0.55"), "bid_qty": D("0.30"),
                                      "ask": D("0.56"), "ask_qty": D("900")})
    for _ in range(2):
        e.step_market(SLUG)
    assert _taker_sends(v) == []
    assert logged(capsys, "place_refused_depth")


# ------------------------------------------------ fair freshness end to end
class _G:
    def __init__(self, book):
        self.intl = book

    def token(self, slug):
        return "A"


C_PROD = {"max_age_s": 15.0, "max_spread": D("0.06"),
          "max_disagree": D("0.04"), "base_half": D("0.005"),
          "drift_per_s": D("0.001"), "require_confirm": False}


def _fair_at(g, t):
    r = LF.intl_reading(g, SLUG, now=t)
    got = LF.combine({"intl": r}, ["intl"], C_PROD)
    return M.Engine._et_fair(got if got.get("ok") else None)


def test_intl_silence_ages_the_fair_until_the_taker_refuses_it():
    t = [1000.0]
    b = X.IntlBook(clock=lambda: t[0])
    b.ingest([{"event_type": "book", "asset_id": "A",
               "bids": [{"price": "0.69", "size": "10"}],
               "asks": [{"price": "0.71", "size": "10"}]}])
    g = _G(b)
    f0 = _fair_at(g, 1000.0)
    assert f0 and f0["p"] == D("0.70") and f0["age_s"] == 0
    # no message for 9.9 s: still usable, band wider by 0.001/s
    f1 = _fair_at(g, 1009.9)
    assert f1 and f1["spread"] > f0["spread"]
    # disconnected / silent > 10 s: refused (the age is local receive time,
    # never the exchange timestamp of a message that arrived late)
    assert _fair_at(g, 1010.5) is None
    assert _fair_at(g, 1060.0) is None
    # a heartbeat-like non-book message never refreshes the age
    b.ingest({"event_type": "last_trade_price", "asset_id": "A",
              "price": "0.70"})
    t[0] = 1061.0
    assert _fair_at(g, 1061.0) is None
    # a fresh message makes it usable again
    b.ingest({"event_type": "price_change", "price_changes": [
        {"asset_id": "A", "price": "0.70", "size": "3", "side": "BUY",
         "best_bid": "0.70", "best_ask": "0.71"}]})
    assert _fair_at(g, 1061.0)["p"] == D("0.705")


def test_intl_wide_or_unknown_age_is_refused_by_the_taker():
    assert M.Engine._et_fair(_prob("0.70", age=None)) is None
    assert M.Engine._et_fair(_prob("0.70", age="-1")) is None
    assert M.Engine._et_fair(_prob("0.70", half="0.026")) is None
    assert M.Engine._et_fair(_prob("0.70", source="live:kalshi")) is None
    assert M.Engine._et_fair(None) is None
    assert M.Engine._et_fair({"source": "live:intl", "age_s": "1"}) is None


# ------------------------------------------------ contract mapping
def test_reversed_outcome_order_is_refused():
    # PMUS YES is its FIRST outcome; an intl market listing the other team
    # first (or naming the YES team second) is never the YES fair
    rev = [{"slug": "cbb-duke-unc-2026-12-05",
            "outcomes": '["UNC Tar Heels", "Duke Blue Devils"]',
            "clobTokenIds": '["T_UNC", "T_DUKE"]', "closed": False}]
    ok = [dict(rev[0], outcomes='["Duke Blue Devils", "UNC Tar Heels"]',
               clobTokenIds='["T_DUKE", "T_UNC"]')]
    slug = "aec-cbb-duke-unc-2026-12-05"
    pmo = ["Duke Blue Devils", "UNC Tar Heels"]
    al = ["Duke", "Duke Blue Devils", "DUKE"]
    assert X.resolve_token(lambda path: rev, slug, pmo, al) is None
    assert X.resolve_token(lambda path: ok, slug, pmo, al) == "T_DUKE"
    # a label that differs but names the YES team first: by identity only
    lab = [dict(ok[0], outcomes='["Duke", "UNC"]')]
    assert X.resolve_token(lambda path: lab, slug, pmo, al) == "T_DUKE"
    assert X.resolve_token(lambda path: lab, slug, pmo, []) is None
    closed = [dict(ok[0], closed=True)]
    assert X.resolve_token(lambda path: closed, slug, pmo, al) is None


# ------------------------------------------------ venue client boundary
@pytest.fixture
def quiet(monkeypatch):
    monkeypatch.setattr(MX.q1, "outcome_bbo",
                        lambda t, s, side: {"bid": D("0.55"),
                                            "ask": D("0.56")})
    monkeypatch.setattr(MX.q1, "persist_intent", lambda *a, **k: None)
    monkeypatch.setattr(MX.q1, "ledger_append", lambda *a, **k: None)


def test_venue_fractional_ioc_buy_and_held_sell_bodies(quiet):
    t = _T()
    MX.place_limit_buy(t, "aec-x", "YES", D("0.56"), D("0.08"),
                       "edge_taker_open", post_only=False)
    MX.place_limit_buy(t, "aec-x", "YES", D("0.55"), D("0.08"),
                       "edge_taker_exit", post_only=False, action="SELL")
    assert [b["tif"] for b in t.sent] == [
        "TIME_IN_FORCE_IMMEDIATE_OR_CANCEL"] * 2
    assert [b["action"] for b in t.sent] == ["ORDER_ACTION_BUY",
                                             "ORDER_ACTION_SELL"]
    assert all(b["quantity"] == 0.08 and b["participateDontInitiate"] is
               False for b in t.sent)


def test_venue_stale_taker_prices_send_nothing(quiet):
    t = _T()
    with pytest.raises(MX.Halt):               # SELL above the live bid
        MX.place_limit_buy(t, "aec-x", "YES", D("0.56"), D("1"),
                           "edge_taker_exit", post_only=False, action="SELL")
    with pytest.raises(MX.Halt):               # BUY below the live ask
        MX.place_limit_buy(t, "aec-x", "YES", D("0.55"), D("1"),
                           "edge_taker_open", post_only=False)
    with pytest.raises(MX.Halt):               # a SELL is never unpreviewed
        MX.place_limit_buy(t, "aec-x", "YES", D("0.55"), D("1"),
                           "edge_taker_exit", post_only=False, action="SELL",
                           preview=False)
    assert t.sent == []


@pytest.mark.parametrize("state, open_", [
    ("ORDER_STATE_CANCELED", False),
    ("ORDER_STATE_EXPIRED", False),
    ("ORDER_STATE_FILLED", False),
    ("ORDER_STATE_PARTIALLY_FILLED", True),
    ("ORDER_STATE_PENDING_CANCEL", True),
])
def test_venue_terminal_partial_ioc_status(state, open_):
    v = M.Venue.__new__(M.Venue)
    v.micro = MX
    o = {"state": state, "quantity": "1.78", "cumQuantity": "0.50",
         "avgPx": {"value": "0.56"}, "price": {"value": "0.56"}}
    st = v.status_from(o)
    assert st["open"] is open_
    if not open_:
        assert st["qty"] == D("0.50"), "the partial is booked, not dropped"
