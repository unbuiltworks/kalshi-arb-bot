"""SIMULATED IOC MATCH (offline; mechanism only, never venue or economic evidence).

Until this model existed the simulated venue could not fill an immediate-or-cancel order at all: submit
never matched, the only fill routine ran at the NEXT book poll, and production (correctly) read the IOC back
and cancelled its remainder in the same step. Every simulated recovery therefore showed zero fill whatever
its price. The model is OPT-IN (`ioc_fill_model=A.IOC_FILL_MODEL`): every existing run, grade and assertion
keeps the legacy never-matched venue. It fills an arriving crossing order ONLY against size displayed at or
below its limit, cheapest level first, partially when the size is short, charges the taker commission and
retires the remainder. Nothing is forced."""
from decimal import Decimal as D

import pytest

from src import l5_btc5m_execution as X
from tests import l5_btc5m_admission_check as A
from tests.test_l5_btc5m_first_check import first_check_env

IOC_SCENARIOS = ("stranded", "stranded_mild", "reversals", "falling", "oscillating")


def test_model_is_labelled_simulated():
    assert A.IOC_FILL_MODEL == "SIMULATED_IOC_MATCH_DISPLAYED_DEPTH"
    assert A.IOC_FILL_LEGACY == "LEGACY_IOC_NEVER_MATCHED"


@pytest.mark.parametrize("limit,qty,levels,want_qty,want_cost", [
    (".54", ".50", [(".54", "1000")], ".50", ".2700"),          # full fill at the displayed ask
    (".53", ".50", [(".54", "1000")], "0", "0"),                # limit one tick below the ask: nothing
    (".54", ".50", [(".54", ".20")], ".20", ".1080"),           # displayed size short: partial
    (".54", ".50", [(".54", "0")], "0", "0"),                   # no size displayed
    (".54", ".50", [(".52", ".10"), (".54", ".10"), (".55", "9")], ".20", ".1060"),  # stops at the limit
    (".54", ".50", [(".55", "9"), (".52", ".30"), (".53", ".30")], ".50", ".2620"),  # cheapest first
    (".54", ".50", [], "0", "0"),
])
def test_match_fills_only_displayed_size_at_or_below_the_limit(limit, qty, levels, want_qty, want_cost):
    got = A.simulated_ioc_match(D(limit), D(qty), [(D(p), D(s)) for p, s in levels], D(".11"))
    assert got["filled_qty"] == D(want_qty) and got["cost"] == D(want_cost)
    assert sum(q for _p, q in got["fills"]) == got["filled_qty"] <= D(qty)
    assert all(p <= D(limit) for p, _q in got["fills"])
    if got["filled_qty"] == 0:
        assert got["fee"] == 0


def test_match_fee_is_the_cent_rounded_taker_commission():
    got = A.simulated_ioc_match(D(".54"), D(".50"), [(D(".54"), D("1000"))], D(".11"))
    # 0.11 x 0.50 x 0.54 x 0.46 = 0.013662 -> 0.01
    assert got["fee_exact"] == D(".11") * D(".50") * D(".54") * D(".46") and got["fee"] == D(".01")
    got = A.simulated_ioc_match(D(".50"), D("1"), [(D(".50"), D("5"))], D(".11"))
    assert got["fee"] == D(".03")                               # 0.0275 -> 0.03 (half even on the cent grid)
    with pytest.raises(ValueError):
        A.simulated_ioc_match(D(".54"), D(".50"), [(D(".54"), D("1"))], None)


def _run(tmp_path, name, **kw):
    run = A.run_scenario(first_check_env(), name, A.SCENARIOS[name], workdir=str(tmp_path),
                         conservative=D(1), venue=D("20.7"), **kw)
    assert not run.get("error") and run["preflight"] == "PASSED", run.get("error")
    return run


def test_legacy_venue_is_the_default_and_is_named(tmp_path):
    run = _run(tmp_path, "stranded_mild")
    assert run["ioc_fill_model"] == A.IOC_FILL_LEGACY and run["ioc_audit"] == []
    assert run["recovery_check"]["matched_full_fill"] is False


@pytest.mark.parametrize("name", IOC_SCENARIOS)
def test_recovery_fills_against_the_displayed_ask(tmp_path, name):
    """ZERO ARRIVAL LATENCY: A FILL BY CONSTRUCTION, NOT EVIDENCE OF RECOVERY. The order is matched against
    the scripted book of the very instant the decision priced on (limit == ask, 1000 displayed against
    0.50). This pins the mechanism (pricing, sizing, booking, fee, no further send) and nothing else; what
    happens when the order arrives later is `test_arrival_latency_sweep`."""
    run = _run(tmp_path, name, ioc_fill_model=A.IOC_FILL_MODEL)
    assert run["ioc_fill_model"] == A.IOC_FILL_MODEL
    (ioc,) = [o for o in run["orders"] if not o["post_only"]]
    (audit,) = run["ioc_audit"]
    assert audit["simulated"] is True and audit["model"] == A.IOC_FILL_MODEL
    assert audit["arrival_latency_s"] == 0 and audit["filled_by_construction"] is True
    # both fee columns: what the simulated venue states (nearest cent) and production's formula (rounded up)
    assert audit["fee_rule"] == "VENUE_STATED_NEAREST_CENT_HALF_EVEN"
    assert D(audit["fee"]) == D(".01") < D(audit["fee_formula_round_up"]) == D(".02")
    # priced at the missing side's own displayed ask, sized to the confirmed gap
    assert D(audit["limit"]) == D(ioc["price"]) == D(audit["venue_ask"])
    assert D(audit["qty"]) == D(ioc["qty"]) == D(".50") <= D(audit["displayed_size"])
    assert D(audit["filled_qty"]) == D(".50") and D(audit["fee"]) == D(".01")
    rc, rec = run["recovery_check"], run["reconcile"]
    assert rc["ok"] and rc["matched_full_fill"] and rc["balanced"] and rec["qty_match"]
    assert rec["rows_qty"] == {"UP": "0.50", "DOWN": "0.50"} and D(rec["fees_usd"]) == D(".01")
    up, down = D(rec["payoff_if_up_usd"]), D(rec["payoff_if_down_usd"])
    # one locked pair: the same result both ways, inside the unchanged $0.04 all-in bound
    assert up == down and D("-0.04") <= up <= 0
    # no second crossing order, no maker sent after the pair is locked at a loss
    assert run["sent"] == 3 and run["orders"][-1] == ioc


#: SIMULATED. Full fills among the five scenarios that send a crossing order, per arrival latency. In every
#: one of them the missing side's ask is moving AWAY at the decision, and the limit has no slack.
LATENCY_FILLS = {0: ("falling", "oscillating", "reversals", "stranded", "stranded_mild"),
                 0.5: ("falling", "oscillating", "reversals", "stranded", "stranded_mild"),
                 1: ("falling", "oscillating", "reversals"),
                 2: ("falling",),
                 3: ()}


def test_latency_sweep_default_is_the_stated_list():
    assert tuple(A.IOC_LATENCY_SWEEP_S) == tuple(sorted(LATENCY_FILLS)) == (0, 0.5, 1, 2, 3)


@pytest.mark.parametrize("latency", sorted(LATENCY_FILLS))
def test_arrival_latency_sweep(tmp_path, latency):
    """The crossing order meets the scripted book of decision time + latency, against its unchanged limit.
    1 s: 3 of 5 fill. 2 s: 1 of 5. 3 s (the book age the IOC gate still accepts): 0 of 5. Each miss spends
    the window's only crossing attempt and the maker cover becomes the fourth send."""
    out = A.ioc_latency_sweep(first_check_env(), latencies=(latency,), workdir=str(tmp_path))
    assert out["simulated"] is True and out["model"] == A.IOC_FILL_MODEL
    rows = {r["scenario"]: r for r in out["rows"]}
    assert not [r for r in rows.values() if r["error"]]
    sent = sorted(n for n, r in rows.items() if r["ioc_sent"])
    assert sent == sorted(IOC_SCENARIOS) and not rows["oscillating_fast"]["ioc_sent"]
    full = tuple(sorted(n for n in sent if D(rows[n]["filled_qty"]) == D(rows[n]["qty"])))
    assert full == LATENCY_FILLS[latency]
    assert out["filled_of_sent"] == {str(float(latency)): "%d/5" % len(full)}
    for n in sent:
        r = rows[n]
        hit = n in full
        # never a fill above the limit, never a partial here (1000 displayed): all or nothing
        assert D(r["filled_qty"]) == (D(r["qty"]) if hit else 0)
        assert (D(r["ask_at_arrival"]) <= D(r["limit"])) is hit
        assert D(r["limit"]) == D(r["ask_at_decision"])                     # zero slack at the decision
        assert r["matched_full_fill"] is hit and r["recovery_ok"] is hit
        assert r["sent"] == (3 if hit else 4)                               # a miss costs the fourth send
        if hit:
            up, dn = D(r["payoff_if_up_usd"]), D(r["payoff_if_down_usd"])
            up2, dn2 = D(r["payoff_if_up_usd_fee_round_up"]), D(r["payoff_if_down_usd_fee_round_up"])
            assert (D(r["fee_venue_stated"]), D(r["fee_formula_round_up"])) == (D(".01"), D(".02"))
            assert up == dn and up2 == dn2 == up - D(".01")
            # venue-stated fee: -0.015 to -0.020; production's round-up formula: -0.025 to -0.030;
            # both inside the unchanged $0.04 all-in bound
            assert D("-0.020") <= up <= D("-0.015") and D("-0.040") < D("-0.030") <= up2 <= D("-0.025")
        else:
            assert D(r["fee_venue_stated"]) == 0


def test_latency_is_refused_outside_the_ioc_model(tmp_path):
    with pytest.raises(ValueError):
        A.run_scenario(first_check_env(), "stranded_mild", A.SCENARIOS["stranded_mild"],
                       workdir=str(tmp_path), conservative=D(1), venue=D("20.7"), ioc_arrival_latency_s=1)
    with pytest.raises(ValueError):
        A.run_scenario(first_check_env(), "stranded_mild", A.SCENARIOS["stranded_mild"],
                       workdir=str(tmp_path), conservative=D(1), venue=D("20.7"),
                       ioc_fill_model=A.IOC_FILL_MODEL, ioc_arrival_latency_s=-1)


def test_fee_columns_nearest_cent_and_round_up():
    got = A.simulated_ioc_match(D(".53"), D(".50"), [(D(".53"), D("1000"))], D(".11"))
    # 0.11 x 0.50 x 0.53 x 0.47 = 0.0137005: the venue states 0.01, production's formula books 0.02
    assert got["fee_exact"] == D("0.0137005")
    assert (got["fee"], got["fee_formula_round_up"]) == (D(".01"), D(".02"))
    row = {"post_only": False, "reason": X.TAKER_OPEN_COMPLETE_REASON, "price": "0.53", "qty": "0.50",
           "filled_qty": "0.50", "filled_cost": "0.265", "mode": "TAKER"}
    assert X.booked_order_fee(row, D(".50"), D(".11")) == got["fee_formula_round_up"]
    none = A.simulated_ioc_match(D(".52"), D(".50"), [(D(".53"), D("1000"))], D(".11"))
    assert none["fee"] == none["fee_formula_round_up"] == 0


def test_no_ioc_where_none_can_fill_inside_the_bounds(tmp_path):
    run = _run(tmp_path, "oscillating_fast", ioc_fill_model=A.IOC_FILL_MODEL)
    assert not [o for o in run["orders"] if not o["post_only"]] and run["ioc_audit"] == []
    assert any(k.startswith("NO_CROSS") for k in run["recovery_outcomes"])


def test_partial_fill_when_the_venue_has_less_than_displayed(tmp_path):
    """The size the order meets on arrival is smaller than the size the decision saw (`sim_ioc_depth`, a
    stated latency case). The IOC fills that size only, the remainder is retired, and the grader refuses to
    call it a recovery."""
    plain = A._lin(A.SCENARIOS["stranded_mild"])

    def path(t):
        return dict(plain(t), sim_ioc_depth=D(".20"))
    run = A.run_scenario(first_check_env(), "stranded_mild_thin", path, workdir=str(tmp_path),
                         conservative=D(1), venue=D("20.7"), ioc_fill_model=A.IOC_FILL_MODEL)
    assert not run.get("error")
    (audit,) = run["ioc_audit"]
    assert D(audit["filled_qty"]) == D(".20") and D(audit["qty"]) == D(".50")
    assert run["recovery_check"]["matched_full_fill"] is False and run["reconcile"]["qty_match"]
    assert len([o for o in run["orders"] if not o["post_only"]]) == 1          # no retry


def test_zero_fill_when_the_ask_moved_one_tick_before_arrival(tmp_path):
    plain = A._lin(A.SCENARIOS["stranded_mild"])

    def path(t):
        return dict(plain(t), sim_ioc_adverse_ticks=1)
    run = A.run_scenario(first_check_env(), "stranded_mild_moved", path, workdir=str(tmp_path),
                         conservative=D(1), venue=D("20.7"), ioc_fill_model=A.IOC_FILL_MODEL)
    (audit,) = run["ioc_audit"]
    assert D(audit["filled_qty"]) == 0 and D(audit["venue_ask"]) == D(audit["limit"]) + D(".01")
    assert run["recovery_check"]["ok"] is False
    assert len([o for o in run["orders"] if not o["post_only"]]) == 1          # the single attempt is spent


def test_default_package_under_the_ioc_model(tmp_path):
    """Reconciliation pin, not a target: with the crossing order filled honestly the default package
    (re-entry absent) still demonstrates the opening and the recovery only."""
    out = A.simulate_admission(first_check_env(), conservative_headroom="1.00",
                               ioc_fill_model=A.IOC_FILL_MODEL)
    assert out["ioc_fill_model"] == A.IOC_FILL_MODEL
    assert out["capabilities"]["a_open"] == out["capabilities"]["b_stranded_recovery"] == "PASS"
    assert not out["reservation_refusals"]
    for name in IOC_SCENARIOS:
        assert out["runs"][name]["recovery_check"]["ok"], name
    assert sorted(out["failures"]) == ["c_falling_accumulation", "d_complement", "e_pivot_rebalance",
                                       "f_reaccumulate_after_rebalance"]


def test_reentry_package_under_the_ioc_model_is_not_six_of_six():
    """The earlier 6/6 with re-entry 2 depended on the simulated venue never filling the crossing order:
    filled, `reversals` is paired at a small locked loss and nothing further is sent."""
    from tests.test_l5_btc5m_cycle_reentry_admission import reentry_env
    out = A.simulate_admission(reentry_env("2"), conservative_headroom="1.00",
                               scenarios={"reversals": A.SCENARIOS["reversals"]},
                               ioc_fill_model=A.IOC_FILL_MODEL)
    run = out["runs"]["reversals"]
    assert run["recovery_check"]["ok"] and run["sent"] == 3
    assert not any(run["capabilities"][c] for c in A.CAPS[2:])
    assert X.cycle_reentry_limit(reentry_env("2")) == (2, None)
