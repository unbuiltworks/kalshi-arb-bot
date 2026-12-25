"""Offline only. Confirmed quantities and all-in costs, no pair state."""
from decimal import Decimal as D
import pytest

from src import l5_btc5m_inventory_first as IF
from src import l5_btc5m_winwin_seed as WW
from src import l5_btc5m_execution as X
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import l5_btc5m_inventory_first_lane as LANE

LIMITS = dict(unmatched_usd=D(".4"), window_loss_usd=D(".5"),
              exposure_usd=D("1"), side_usd=D(".5"))
CFG = dict(WW.DEFAULTS, phased=D("1"), swing=D(".05"), seed_downside_usd=D(".4"))


def propose(fills=(), book=None, t=10, **kw):
    qty = {s: D(0) for s in WW.SIDES}
    cost = dict(qty)
    for s, q, c in fills:
        qty[s] += q
        cost[s] += c
    return IF.propose(qty=qty, cost=cost, pending=kw.pop("pending", []),
                      fills=fills, book=book or {"bid": ".49", "ask": ".51"},
                      t_in_window_s=t, cfg=kw.pop("cfg", CFG),
                      cap_usd=D(1), limits=LIMITS, **kw)


def test_one_opening_not_two():
    order, tr = propose()
    assert order["kind"] == "START" and order["qty"] == D(".5")
    assert order["post_only"] and D(tr["reserved_floor"]) >= D("-.4")


def test_cheap_other_side_improves_two_outcomes():
    fills = [("UP", D(".5"), D(".245"))]
    order, tr = propose(fills, {"bid": ".69", "ask": ".70"})
    assert order["side"] == "DOWN" and order["qty"] == D(".5")
    assert {s: D(v) for s, v in tr["if_filled"].items()} == {"UP": D(".105"), "DOWN": D(".105")}


def test_cheap_same_side_can_accumulate_without_pair():
    order, tr = propose([("UP", D(".5"), D(".245"))],
                        {"bid": ".19", "ask": ".20"})
    assert order["side"] == "UP" and order["kind"] == "ACCUMULATE"
    assert D(tr["reserved_floor"]) >= D("-.4")


def test_positive_floor_retention_and_fees():
    fills = [("UP", D(".5"), D(".245")), ("DOWN", D(".5"), D(".15"))]
    order, tr = propose(fills, {"bid": ".09", "ask": ".10"}, fee_per_share=D(".01"))
    assert order and order["kind"] == "ACCUMULATE"
    assert D(tr["reserved_floor"]) >= D(".0525")
    assert D(tr["if_filled"]["DOWN"]) >= D(".0525")


def test_wait_pending_and_late_and_invalid_book():
    assert propose(pending=[("UP", D(".1"), D(".2"), D(0))])[0] is None
    assert propose(t=295)[0] is None
    assert propose(book={"bid": ".9", "ask": ".1"})[0] is None
    assert propose([("UP", D(".5"), D(".245")), ("DOWN", D(".5"), D(".15"))],
                   t=220, book={"bid": ".09", "ask": ".10"})[0] is None


def test_promoted_selector_is_exact_value_and_refuses_by_name():
    # was test_research_admission_block (research-only refusal of "ON")
    assert X.blocked_open_experiments({IF.ENV: "ON"}) == ()
    assert X.inventory_first_fault({}) is None
    assert X.inventory_first_fault({IF.ENV: "OFF"}) == \
        "INVENTORY_FIRST_INVALID:VALUE_NOT_EXACTLY_ON"
    assert X.inventory_first_fault({IF.ENV: "ON"}).startswith(
        "INVENTORY_FIRST_INVALID:")


@pytest.mark.parametrize("path", [F.oscillating, F.one_way])
def test_executor_scripted_window(tmp_path, monkeypatch, path):
    # the maker-only lane the promoted mode requires (pre-send re-read,
    # no taker grant); same seed parameters and side cap as before
    sim = F.Sim(tmp_path, monkeypatch, path, extra_env=LANE.env(
        L5_BTC5M_STRADDLE_MAX_SIDE_USD=".5"))
    step = sim.ex.step
    counts = []
    def observed_step(**kw):
        rep = step(**kw)
        counts.append(sum(r.get("state") in X.OPEN for r in sim.ex._ledger["orders"].values()))
        return rep
    sim.ex.step = observed_step
    sim.session.run()
    assert counts and max(counts) <= 1
    orders = F.ww_orders(sim)
    assert orders, sim.steps()[:3]
    assert all(o.get("post_only") for o in orders)
    reports = [s for s in sim.steps() if s.get("inventory_first", {}).get("policy") == "INVENTORY_FIRST"]
    assert reports
    assert all(D(s["inventory_first"]["reserved_floor"]) >= D(s["inventory_first"]["threshold"])
               for s in reports if "reserved_floor" in s["inventory_first"])

    inv = sim.ex.inventory(F.M0)
    assert min(D(str(inv[s]["qty"])) for s in WW.SIDES) - sum(
        D(str(inv[s]["cost"])) for s in WW.SIDES) >= D("-.4")
