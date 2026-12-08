"""The canonical lifetime figure and the aggregate exposure gate.

This file and src/l5_account_canonical.py are byte-identical on every
lane's branch: the same inputs must give the same number whichever lane
asks.
"""
import datetime as dt
import threading
from decimal import Decimal as D

import pytest

from src import l5_account_canonical as CAN

NOW = dt.datetime(2026, 12, 7, 18, 0, 0, tzinfo=dt.timezone.utc)
ANCHOR = "2026-11-16T00:20:00+00:00"
CASH_READ = "2026-11-16T00:11:52+00:00"
BTC, SPORTS = "L5_BTC5M", "pmus-sports-two-sided"


def risk(life="-79.4351", cum="85", down="-8.0656", up="6.5951",
         booked=None, **over):
    r = {"readable": True, "lifetime_realized_usd": life,
         "cumulative_loss_ceiling_usd": cum, "retired_markets": [],
         "lifetime_basis": {"reconciled": True, "rebased_at_utc": ANCHOR,
                            "cash_read_utc": CASH_READ,
                            "results_since_rebase": dict(booked or {})},
         "venue_basis": {"state": "REPORT", "applied": False, "summary": {
             "downward_adjustment_usd": down,
             "upward_difference_pending_usd": up}}}
    r.update(over)
    return r


def settled(**m):
    return {"basis": CAN.BASIS_SETTLED, "by_market": dict(m)}


def marks(**m):
    return {"basis": CAN.BASIS_MARK, "by_market": dict(m)}


#: the BTC5m lane's -3.04, as markets (the split is illustrative; the total
#: is the figure L5_BTC5M_BLOCKED carried on 2026-12-06)
BTC_OWN = settled(**{"cpc-btc-updown-5m-a": "-1.90",
                     "cpc-btc-updown-5m-b": "-1.14"})
#: what the account service's L5_VENUE_BASIS line listed on 2026-12-07
LISTED = [{"market": "aec-x-1", "difference": "-4.10"},
          {"market": "aec-x-2", "difference": "-3.10"},
          {"market": "cpc-btc-updown-5m-manual-1", "difference": "-0.20"},
          {"market": "cpc-btc-updown-5m-manual-2", "difference": "-0.14"},
          {"market": "cpc-btc-updown-5m-manual-3", "difference": "-0.10"},
          {"market": "cpc-btc-updown-5m-manual-4", "difference": "-0.08"},
          {"market": "cpc-btc-updown-5m-gain", "difference": "3.04"}]


# ============================================================ PART 1

def test_the_audit_figures_of_7_dec_reconcile_line_by_line():
    r = CAN.canonical_lifetime(
        risk(), lanes={BTC: BTC_OWN, SPORTS: marks()}, venue_rows=LISTED)
    assert r["ok"]
    assert r["booked_ledger_usd"] == "-79.4351"
    assert D(r["lane_losses_not_in_ledger_usd"]) == D("-3.04")
    assert r["venue_losses_ledger_lacks_usd"] == "-8.0656"
    assert D(r["duplicates_removed_usd"]) == 0     # none is PROVEN
    assert D(r["lifetime_usd"]) == D("-90.5407")
    assert D(r["room_usd"]) == D("-5.5407") and r["would_halt"]
    #: listed downward rows are 7.20 + 0.52; the rest names no market
    assert D(r["venue_unlisted_usd"]) == D("-0.3456")
    assert D(r["possible_duplicate_upper_bound_usd"]) == D("-0.3456")
    assert D(r["lifetime_if_every_possible_duplicate_is_one_usd"]) \
        == D("-90.1951")
    #: the 11.1056 between the two lanes' old readings
    assert D(r["lifetime_usd"]) - D(r["booked_ledger_usd"]) == D("-11.1056")
    #: reported, never netted
    assert r["venue_upward_pending_not_counted_usd"] == "6.5951"
    assert r["rewards_and_rebates"] == "NOT_INCLUDED"


def test_the_exact_allowance_each_bounded_campaign_would_need():
    room = CAN.canonical_lifetime(
        risk(), lanes={BTC: BTC_OWN, SPORTS: marks()})["room_usd"]
    sports = CAN.campaign_allowance(room, "3.00")
    assert not sports["fits"]
    assert D(sports["allowance_required_usd"]) == D("8.5407")
    btc = CAN.campaign_allowance(room, "0.60")
    assert D(btc["allowance_required_usd"]) == D("6.1407")
    assert CAN.campaign_allowance("5.5649", "3.00")["fits"]
    assert CAN.campaign_allowance("x", "3")["ok"] is False


def test_the_same_inputs_give_the_same_number_whichever_lane_asks():
    lanes_a = {BTC: BTC_OWN, SPORTS: marks(**{"aec-open": "-0.25"})}
    lanes_b = dict(reversed(list(lanes_a.items())))
    a = CAN.canonical_lifetime(risk(), lanes=lanes_a)
    b = CAN.canonical_lifetime(risk(), lanes=lanes_b)
    assert a == b and D(a["lifetime_usd"]) == D("-90.7907")


def test_a_market_named_by_a_lane_and_by_the_venue_report_counts_once():
    own = settled(**{"cpc-btc-updown-5m-a": "-0.30",
                     "cpc-btc-updown-5m-b": "-0.05"})
    rows = [{"market": "cpc-btc-updown-5m-a", "difference": "-0.25"},
            {"market": "cpc-btc-updown-5m-b", "difference": "-0.09"},
            {"market": "aec-x", "difference": "-1.00"}]
    r = CAN.canonical_lifetime(risk(life="-40", down="-1.34"),
                               lanes={BTC: own}, venue_rows=rows)
    #: a: worse of -0.30/-0.25 = -0.30; b: worse of -0.05/-0.09 = -0.09
    assert D(r["lifetime_usd"]) == D("-40") - D("0.30") - D("0.09") - D("1")
    assert r["duplicates_removed_by_market"] == {
        "cpc-btc-updown-5m-a": "-0.25", "cpc-btc-updown-5m-b": "-0.05"}
    assert D(r["possible_duplicate_upper_bound_usd"]) == 0
    #: the naive sum the BTC5m lane used counted both in full
    assert D("-40") - D("0.35") - D("1.34") < D(r["lifetime_usd"])


def test_rows_published_inside_the_record_are_used_the_same_way():
    own = settled(**{"m-1": "-0.30"})
    r = risk(life="-40", down="-0.30")
    r["venue_basis"]["summary"]["downward_by_market"] = {"m-1": "-0.30"}
    assert D(CAN.canonical_lifetime(r, lanes={BTC: own})["lifetime_usd"]) \
        == D("-40.30")


def test_without_rows_nothing_is_removed_and_the_doubt_is_stated():
    r = CAN.canonical_lifetime(risk(), lanes={BTC: BTC_OWN})
    assert not r["venue_rows_used"]
    assert D(r["lifetime_usd"]) == D("-90.5407")
    assert D(r["possible_duplicate_upper_bound_usd"]) == D("-3.04")


def test_rows_that_say_more_than_their_own_total_remove_nothing():
    own = settled(**{"m-1": "-0.30"})
    rows = [{"market": "m-1", "difference": "-0.30"},
            {"market": "m-2", "difference": "-5"}]
    r = CAN.canonical_lifetime(risk(life="-40", down="-1"),
                               lanes={BTC: own}, venue_rows=rows)
    assert not r["venue_rows_used"]
    assert D(r["lifetime_usd"]) == D("-41.30")


def test_a_mark_on_a_market_the_ledger_has_booked_is_not_counted_again():
    sp = marks(**{"aec-booked": "-1.39", "aec-open": "-0.25"})
    r = CAN.canonical_lifetime(
        risk(life="-40", down="0", booked={"aec-booked": "-1.42"}),
        lanes={SPORTS: sp})
    assert D(r["lifetime_usd"]) == D("-40.25")
    assert r["lanes"][SPORTS]["dropped_as_booked"] == 1
    #: the three places the ledger names a booked market
    for over in ({"retired_markets": ["aec-booked"]},
                 {"retired_results_utc_day": {
                     "results": {"aec-booked": "-1.42"}}}):
        r = CAN.canonical_lifetime(risk(life="-40", down="0", **over),
                                   lanes={SPORTS: sp})
        assert D(r["lifetime_usd"]) == D("-40.25")


def test_two_lanes_naming_one_market_count_it_once_at_the_worse_figure():
    r = CAN.canonical_lifetime(
        risk(life="-40", down="0"),
        lanes={BTC: settled(m="-0.30"), SPORTS: marks(m="-0.20")})
    assert D(r["lifetime_usd"]) == D("-40.30")
    assert r["markets_named_by_two_lanes"] == ["m"]


def test_an_upward_difference_and_a_reward_never_add_room():
    lo = CAN.canonical_lifetime(risk(up="0"), lanes={BTC: BTC_OWN})
    hi = CAN.canonical_lifetime(risk(up="999"), lanes={BTC: BTC_OWN})
    assert lo["lifetime_usd"] == hi["lifetime_usd"]
    r = risk(rewards_paid_usd="25.10", maker_rebates_usd="10.42")
    assert CAN.canonical_lifetime(r, lanes={BTC: BTC_OWN})["lifetime_usd"] \
        == lo["lifetime_usd"]


def test_the_ceiling_and_the_anchor_come_back_exactly_as_published():
    src = risk()
    before = repr(src)
    r = CAN.canonical_lifetime(src, lanes={BTC: BTC_OWN})
    assert repr(src) == before                       # nothing written
    assert r["ceiling_usd"] == "85"
    assert r["anchor"] == {"rebased_at_utc": ANCHOR,
                           "cash_read_utc": CASH_READ,
                           "basis_reconciled": True}
    assert D(r["room_usd"]) == D("85") + D(r["lifetime_usd"])


def test_a_moved_anchor_refuses_when_the_owner_has_pinned_it():
    ok = CAN.canonical_lifetime(risk(), lanes={BTC: BTC_OWN},
                                expected_anchor_utc="2026-11-16T00:20:00Z")
    assert ok["ok"]
    moved = risk()
    moved["lifetime_basis"]["rebased_at_utc"] = "2026-12-07T12:00:00+00:00"
    #: a reset anchor with a clean ledger must not read as room
    moved["lifetime_realized_usd"] = "0"
    r = CAN.canonical_lifetime(moved, lanes={BTC: BTC_OWN},
                               expected_anchor_utc=ANCHOR)
    assert not r["ok"] and r["reason"] == "ANCHOR_DIFFERS_FROM_PIN"
    assert r["lifetime_usd"] is None and r["room_usd"] is None
    gone = risk(lifetime_basis=None)
    assert CAN.canonical_lifetime(
        gone, lanes={BTC: BTC_OWN},
        expected_anchor_utc=ANCHOR)["reason"] == "ANCHOR_NOT_PUBLISHED"


@pytest.mark.parametrize("bad, lanes, why", [
    (None, {BTC: BTC_OWN}, "ACCOUNT_RISK_NOT_PUBLISHED"),
    (risk(readable=False), {BTC: BTC_OWN}, "ACCOUNT_RISK_SAYS_UNREADABLE"),
    (risk(life="n/a"), {BTC: BTC_OWN}, "ACCOUNT_RISK_FIGURES_UNREADABLE"),
    (risk(cum=None), {BTC: BTC_OWN}, "ACCOUNT_RISK_FIGURES_UNREADABLE"),
    (risk(cum="0"), {BTC: BTC_OWN}, "ACCOUNT_RISK_FIGURES_UNREADABLE"),
    (risk(), None, "LANE_COMPONENTS_NOT_SUPPLIED"),
    (risk(), {}, "LANE_COMPONENTS_NOT_SUPPLIED"),
    (risk(), {BTC: None}, "LANE_COMPONENT_UNREADABLE"),
    (risk(), {BTC: {"basis": "?", "by_market": {}}},
     "LANE_COMPONENT_UNREADABLE"),
    (risk(), {BTC: settled(m="oops")}, "LANE_COMPONENT_UNREADABLE"),
    (risk(), {BTC: settled(m="0.50")}, "LANE_COMPONENT_UNREADABLE"),
    (risk(venue_basis=None), {BTC: BTC_OWN}, "VENUE_BASIS_NOT_PUBLISHED"),
    (risk(venue_basis={"state": "OFF"}), {BTC: BTC_OWN},
     "VENUE_BASIS_STATE_OFF"),
    (risk(venue_basis={"state": "REPORT", "summary": None}),
     {BTC: BTC_OWN}, "VENUE_BASIS_NO_COMPLETED_PASS"),
    (risk(down="?"), {BTC: BTC_OWN}, "VENUE_BASIS_FIGURE_UNREADABLE"),
    (risk(down="1.00"), {BTC: BTC_OWN}, "VENUE_BASIS_FIGURE_UNREADABLE"),
])
def test_anything_unreadable_refuses_and_gives_no_figure(bad, lanes, why):
    r = CAN.canonical_lifetime(bad, lanes=lanes)
    assert r["ok"] is False and r["reason"] == why
    assert r["lifetime_usd"] is None and r["room_usd"] is None


def test_both_switches_are_off_unless_set_to_exactly_one():
    for v in ("", "0", "true", "yes", "on", " 2 "):
        assert not CAN.lifetime_on({CAN.LIFETIME_ENV: v})
        assert not CAN.aggregate_on({CAN.AGGREGATE_ENV: v})
    assert not CAN.lifetime_on({}) and not CAN.aggregate_on({})
    assert CAN.lifetime_on({CAN.LIFETIME_ENV: "1"})
    assert CAN.aggregate_on({CAN.AGGREGATE_ENV: " 1 "})


# ============================================================ PART 2

ENV = {CAN.ACCOUNT_CAP_ENV: "10.00", CAN.ACCOUNT_LANES_ENV: "2"}


def blk(lane, resting="0", uncertain="0", inv="0", at=None, env=ENV, **kw):
    return CAN.lane_block(lane=lane, now=at or NOW, resting_usd=resting,
                          uncertain_usd=uncertain, inventory_usd=inv,
                          env=env, **kw)


def doc(*a, **kw):
    return {"readable": True, "orders": [], CAN.BLOCK_KEY: blk(*a, **kw)}


def gate(own, peers, need, **kw):
    return CAN.aggregate_gate(own=own, peers=peers, need_usd=need, now=NOW,
                              env=kw.pop("env", ENV), **kw)


def test_the_share_is_the_existing_split_floored_to_the_cent():
    assert CAN.lane_share(D("17"), 4) == D("4.25")
    assert CAN.lane_share(D("10"), 3) == D("3.33")
    assert CAN.lane_share(D("0.0986"), 1) == D("0.0986")
    assert CAN.lane_share(None, 2) is None
    assert CAN.account_lanes({CAN.ACCOUNT_LANES_ENV: "two"}) is None
    assert CAN.account_lanes({}) == 1


def test_an_order_inside_the_share_and_the_cap_is_admitted():
    v = gate(blk(BTC, resting="1", uncertain="0.5", inv="1"),
             [doc(SPORTS, resting="2", inv="1")], "2.50")
    assert v["ok"] and v["aggregate_if_admitted_usd"] == "8.00"


def test_uncertain_and_resting_dollars_count_against_the_share():
    assert gate(blk(BTC, resting="2", uncertain="2.5"),
                [doc(SPORTS)], "0.51")["reason"] == "LANE_SHARE"
    assert gate(blk(BTC, resting="2", uncertain="2.5"),
                [doc(SPORTS)], "0.50")["ok"]


@pytest.mark.parametrize("peer, why", [
    (None, "OTHER_LANE:PEER_UNREADABLE"),
    ("not a mapping", "OTHER_LANE:PEER_UNREADABLE"),
    ({"readable": True, "orders": []},
     "OTHER_LANE:PEER_PUBLISHES_NO_ACCOUNT_LANE"),
    (doc(SPORTS, at=NOW - dt.timedelta(seconds=31)),
     "OTHER_LANE:PEER_STALE"),
    (doc(SPORTS, at=NOW + dt.timedelta(seconds=6)), "OTHER_LANE:PEER_STALE"),
    (doc(SPORTS, resting="?"), "OTHER_LANE:PEER_SAYS_UNREADABLE"),
    (doc(BTC), "OTHER_LANE:PEER_LANE_NAME"),
    (doc(SPORTS, env={CAN.ACCOUNT_CAP_ENV: "60",
                      CAN.ACCOUNT_LANES_ENV: "2"}),
     "OTHER_LANE:PEER_CAP_OR_LANES_DIFFER"),
    (doc(SPORTS, env={CAN.ACCOUNT_CAP_ENV: "10.00"}),
     "OTHER_LANE:PEER_CAP_OR_LANES_DIFFER"),
    (doc(SPORTS, resting="5.01"), "OTHER_LANE:PEER_OVER_ITS_SHARE"),
])
def test_another_lane_that_cannot_be_trusted_refuses(peer, why):
    v = gate(blk(BTC), [peer], "0.10")
    assert v["ok"] is False and v["reason"] == why


def test_no_peer_configured_or_a_split_too_small_refuses():
    assert gate(blk(BTC), [], "0.10")["reason"] == "NO_PEER_CONFIGURED"
    one = {CAN.ACCOUNT_CAP_ENV: "10.00"}              # lanes unset = 1
    v = gate(blk(BTC, env=one), [doc(SPORTS, env=one)], "0.10", env=one)
    assert v["reason"] == "ACCOUNT_LANES_BELOW_LANE_COUNT"
    assert gate(blk(BTC), [doc(SPORTS)], "0.10",
                env={})["reason"] == "ACCOUNT_CAP_OR_LANES_UNREADABLE"
    assert gate({"readable": False}, [doc(SPORTS)],
                "0.10")["reason"] == "OWN_LANE_UNREADABLE"
    assert gate(blk(BTC), [doc(SPORTS)], "x")["reason"] == "NEED_UNREADABLE"


def test_a_lane_the_split_counts_and_nobody_read_is_charged_its_share():
    env = {CAN.ACCOUNT_CAP_ENV: "10.00", CAN.ACCOUNT_LANES_ENV: "3"}
    v = gate(blk(BTC, env=env), [doc(SPORTS, resting="3", env=env)],
             "3.33", env=env)
    assert v["ok"] and v["unread_lanes_charged_usd"] == "3.33"
    assert D(v["aggregate_if_admitted_usd"]) <= D("10.00")


def test_other_lanes_resting_orders_come_off_the_drawdown_capacity():
    peer = [doc(SPORTS, resting="1.50", uncertain="0.50", inv="2")]
    assert gate(blk(BTC), peer, "1.00", drawdown_capacity_usd="3.00")["ok"]
    v = gate(blk(BTC), peer, "1.01", drawdown_capacity_usd="3.00")
    assert v["reason"] == "DRAWDOWN_CAPACITY"
    assert v["drawdown_capacity_after_other_lanes_usd"] == "1.00"
    assert gate(blk(BTC), peer, "1", drawdown_capacity_usd="?")[
        "reason"] == "DRAWDOWN_CAPACITY_UNREADABLE"


def test_an_uncertain_hold_stays_until_it_is_reconciled():
    h = CAN.LaneHolds(BTC, ENV)
    peers = lambda: [doc(SPORTS)]                               # noqa: E731
    assert h.reserve("o1", "3", now=NOW, peers=peers)["ok"]
    assert h.reserve("o1", "3", now=NOW, peers=peers)["already_held"]
    assert h.uncertain("o1")
    assert h.release("o1") is False                  # no proof: held
    assert h.held_usd() == D("3")
    assert h.block(NOW)["uncertain_usd"] == "3"
    assert h.reserve("o2", "2.01", now=NOW, peers=peers)["reason"] \
        == "LANE_SHARE"
    assert h.release("o1", reconciled=True) is True
    assert h.reserve("o2", "2.01", now=NOW, peers=peers)["ok"]
    assert h.commit("o2") and h.block(NOW)["resting_usd"] == "2.01"
    assert h.release("o2") and h.held_usd() == 0


def test_a_hold_is_refused_when_the_other_lane_cannot_be_read():
    h = CAN.LaneHolds(BTC, ENV)

    def boom():
        raise OSError("no route")
    assert h.reserve("o1", "1", now=NOW, peers=boom)["reason"] \
        == "OTHER_LANE:PEER_UNREADABLE"
    assert h.reserve("o1", "1", now=NOW, peers=lambda: [None])["reason"] \
        == "OTHER_LANE:PEER_UNREADABLE"
    assert h.held_usd() == 0


def test_two_lanes_racing_never_exceed_the_account_cap():
    """Each lane reads the other's record at any moment it likes -- stale
    by a whole race -- and the total still cannot pass the cap, because
    each is held to a share and the shares are disjoint."""
    a, b = CAN.LaneHolds(BTC, ENV), CAN.LaneHolds(SPORTS, ENV)
    peak = {"v": D(0)}
    watch = threading.Lock()

    def see(other):
        return lambda: [{CAN.BLOCK_KEY: other.block(NOW)}]

    def run(me, other, tag):
        for i in range(200):
            k = "%s-%d" % (tag, i)
            if me.reserve(k, "0.37", now=NOW, peers=see(other))["ok"]:
                with watch:
                    peak["v"] = max(peak["v"], a.held_usd() + b.held_usd())
                if i % 3 == 0:
                    me.uncertain(k)
                    me.release(k)                    # refused: stays held
                elif i % 3 == 1:
                    me.commit(k)
                    me.release(k)
    ts = [threading.Thread(target=run, args=(a, b, "a%d" % n))
          for n in range(4)]
    ts += [threading.Thread(target=run, args=(b, a, "b%d" % n))
           for n in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert D(0) < peak["v"] <= D("10.00")
    assert a.held_usd() <= D("5.00") and b.held_usd() <= D("5.00")
    #: the uncertain holds were never given back
    assert a.held_usd() > D("4.60") and b.held_usd() > D("4.60")


def test_the_gate_writes_nothing_and_changes_no_limit():
    env = dict(ENV)
    own, peer = blk(BTC, resting="1"), doc(SPORTS, resting="1")
    before = (repr(own), repr(peer), dict(env))
    gate(own, [peer], "1", env=env)
    assert (repr(own), repr(peer), env) == before


def test_peer_components_feed_the_canonical_figure_or_refuse():
    d = doc(SPORTS, unbooked_losses=marks(**{"aec-open": "-0.25"}))
    got = CAN.peer_components([d], now=NOW, own_lane=BTC)
    assert got["ok"] and got["lanes"] == {
        SPORTS: marks(**{"aec-open": "-0.25"})}
    for bad, why in (([], "NO_PEER_CONFIGURED"), ([None], "PEER_UNREADABLE"),
                     ([doc(SPORTS)], "PEER_LOSSES_NOT_PUBLISHED"),
                     ([doc(BTC, unbooked_losses=marks())],
                      "PEER_LANE_NAME"),
                     ([doc(SPORTS, unbooked_losses=marks(),
                           at=NOW - dt.timedelta(seconds=40))],
                      "PEER_STALE")):
        r = CAN.peer_components(bad, now=NOW, own_lane=BTC)
        assert r["ok"] is False and r["reason"] == why


def test_fetch_peers_never_raises():
    def f(u):
        if u == "bad":
            raise OSError
        return {"u": u}
    assert CAN.fetch_peers(["a", "bad"], f) == [{"u": "a"}, None]
    assert CAN.peer_urls({CAN.PEER_URLS_ENV: " http://a , ,http://b "}) \
        == ["http://a", "http://b"]
