"""A BTC5m market held here ONLY at the $1 bound -- adopted from a mid-window
venue snapshot -- is booked from the BTC5m feed at settlement, exactly like a
market the snapshot missed, instead of becoming an unresolved row.

Live 2026-12-04 (campaign 1800z-1955z):
  18:11:08 cpc-btc-updown-5m-2026-12-04-1805z  held UP 0.02 (stale), fills 0.12
           NET_FILLS_NE_NET_POSITION / FRESH_POSITION_ABSENT_BUT_GROSS_UNMATCHED
           -> booked at the bound; BTC5m 1810z blocked 18:11:10-18:13:47
              (ACCOUNT_RISK_SAYS_UNREADABLE, UNRESOLVED_COST_BASIS:1) until the
              venue walk restated it at 18:13:51.
  18:21:16 1815z  held DOWN 0.01 (stale), fills 0.27  -> same; 1820z blocked
           18:21:17 to its close; restated 18:24:14.
  19:56:35 1950z  held UP 0.03 (stale), fills 0.46 -> same; 1955z blocked
           19:56:30 to its close (178 s); restated 19:59:57 (+0.0368).
  18:15:38 1810z  NOT held (snapshot missed it) -> booked from the feed at
           settlement (SIBLING_FEED_ATTESTED_AT_SETTLEMENT), no block.
The 1505z campaign shows the same refusal on 8 of 24 windows.

The venue drops an expired 5-minute market's position row before settlement
is posted, so neither the stale snapshot nor a fresh read can ever agree with
the final gross fills; whether a snapshot landed mid-window is a sampling
accident. Fail-closed is kept: every feed/venue-order check of the discovery
form applies, the stale snapshot must be one the feed's fills could have
produced, and the venue walk still confirms trade by trade (a contradiction
makes the row unresolved again).
"""
from __future__ import annotations

import collections
import copy
import json
from decimal import Decimal as D

import pytest

from src import l5_live_execution as LX
from src import l5_pmus_live_runner as R
from src import l5_venue_cost_attestation as VCA

from tests.test_l5_btc5m_ledger_discovery import (M, UP_HEAVY, MATCHED, feed,
                                                  store)
from tests.test_l5_sports_feed_settlement import venue_orders, res
from tests.test_l5_venue_cost_attestation import Feed, fill, run_until_idle


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(VCA, "SETTLE_AGE_S", 0.0)
    monkeypatch.delenv(LX.InventoryStore.ACCEPT_BOUND_ENV, raising=False)
    monkeypatch.setenv(LX.BTC5M_SETTLE_FLOOR_ENV, "2026-12-03")


def held(tmp_path, *, up="0.02", dn="0"):
    """The stale mid-window snapshot, adopted at the $1 bound."""
    s = store(tmp_path)
    rows = {}
    if D(up):
        rows["%s|UP" % M] = up
    if D(dn):
        rows["%s|DOWN" % M] = dn
    s.adopt_venue_position(M, rows, why="test")
    s.save()
    return s


def go(s, rows, yes, *, held_at_bound=True, **kw):
    return s.settle_from_sibling_feed(
        M, yes_value=D(yes), resolution=res(M, yes),
        feed=kw.pop("doc", None) or feed(rows),
        venue_orders=kw.pop("orders", None) or venue_orders(rows, M),
        venue_net=None, owner=LX.ORIGIN.BTC5M,
        held_at_bound=held_at_bound, **kw)


# ------------------------------------------------------------- the store

@pytest.mark.parametrize("rows,yes,pnl,up,dn", [
    (UP_HEAVY, "1", "0.0380", "0.02", "0"),     # 1805z shape: UP stale
    (UP_HEAVY, "0", "-0.0220", "0.06", "0"),    # snapshot == final net
    (UP_HEAVY, "1", "0.0380", "0", "0.03"),     # 1815z shape: other side
    (MATCHED, "0", "0.0050", "0.10", "0"),      # first leg only seen
    (UP_HEAVY, "0", "-0.0220", "0.03", "0"),    # 1950z shape, other winner
])
def test_stale_snapshot_books_the_feed_result(tmp_path, rows, yes, pnl,
                                              up, dn):
    s = held(tmp_path, up=up, dn=dn)
    assert s.unresolved_bound()["count"] == 0
    out = go(s, rows, yes)
    assert out.get("retired") is True, out
    r = s.state["retired_markets"][M]
    # the SAME figure an undiscovered market books
    assert D(str(r["settlement_pnl"])) == D(pnl)
    assert r["pnl_provenance"] == LX.InventoryStore.SIBLING_FEED_SETTLEMENT
    ev = r["sibling_feed_settlement"]
    assert ev["venue_confirmation"] == "PENDING_ACTIVITY_WALK"
    assert ev["held_at_bound"]["stale_snapshot"] == {"UP": str(D(up)),
                                                     "DOWN": str(D(dn))}
    assert ev["unknown_basis_keys_cleared"]
    assert not [k for k in s.state.get("leg_cost_basis_unknown") or []
                if k.startswith(M)]
    # the account-wide loss readers stay readable: nothing at the bound
    assert s.unresolved_bound()["count"] == 0
    # idempotent
    assert go(s, rows, yes)["reason"] == "ALREADY_RETIRED"


def test_same_result_as_the_bound_then_venue_restatement(tmp_path):
    """The feed booking equals what the venue walk later restates the
    bound row to, so the change moves WHEN the result is known, not WHAT
    it is."""
    (tmp_path / "a").mkdir()
    a = held(tmp_path / "a")
    out = go(a, UP_HEAVY, "1")
    assert out["retired"] is True
    b_dir = tmp_path / "b"
    b_dir.mkdir()
    b = held(b_dir)
    bound = b.retire_settled_market(M, yes_value=D(1),
                                    resolution=res(M, "1"))
    assert bound["retired"] is True
    assert b.unresolved_bound()["count"] == 1          # today's behaviour
    assert D(str(a.state["retired_markets"][M]["settlement_pnl"])) == \
        D("0.0380")


def test_without_the_flag_a_held_market_still_refuses(tmp_path):
    s = held(tmp_path)
    out = go(s, UP_HEAVY, "1", held_at_bound=False)
    assert out["reason"] == "HELD_HERE_USE_ATTESTATION", out


def test_flag_on_a_market_not_held_at_the_bound(tmp_path):
    s = store(tmp_path)
    out = go(s, UP_HEAVY, "1")
    assert out["reason"] == "NOT_HELD_AT_THE_BOUND", out


def test_flag_is_btc5m_only(tmp_path):
    s = held(tmp_path)
    out = s.settle_from_sibling_feed(
        M, yes_value=D(1), resolution=res(M, "1"), feed=feed(UP_HEAVY),
        venue_orders=venue_orders(UP_HEAVY, M), venue_net=None,
        owner=LX.ORIGIN.SPORTS, held_at_bound=True)
    assert out["retired"] is False
    assert out["reason"] == "HELD_AT_BOUND_FORM_IS_BTC5M_ONLY"


@pytest.mark.parametrize("up,dn,reason", [
    # more UP than the feed ever bought: a fill the feed does not name
    ("0.17", "0", "HELD_SNAPSHOT_EXCEEDS_FEED_GROSS"),
    ("0", "0.11", "HELD_SNAPSHOT_EXCEEDS_FEED_GROSS"),
])
def test_snapshot_the_feed_could_not_have_produced_refuses(tmp_path, up,
                                                            dn, reason):
    s = held(tmp_path, up=up, dn=dn)
    before = copy.deepcopy(s.state)
    out = go(s, UP_HEAVY, "1")
    assert out["retired"] is False and out["reason"] == reason, out
    assert s.state == before


def test_two_sided_snapshot_is_not_a_venue_net(tmp_path):
    s = held(tmp_path, up="0.02", dn="0.01")
    out = go(s, UP_HEAVY, "1")
    assert out["reason"] == "HELD_SNAPSHOT_NOT_NETTED", out


def test_a_side_with_known_basis_refuses(tmp_path):
    s = held(tmp_path)
    s.state["leg_cost_basis_unknown"] = []
    s.state["leg_cost_basis_unknown"].append("%s|DOWN" % M)  # not the held
    out = go(s, UP_HEAVY, "1")
    assert out["reason"] == "KNOWN_SIDE_HELD", out


@pytest.mark.parametrize("mut,reason", [
    (lambda d, o: d["orders"][0].update(state="OPEN"),
     "FEED_ORDER_STILL_OPEN"),
    (lambda d, o: d.update(strategy="SPORTS"), "FEED_IS_ANOTHER_STRATEGYS"),
    (lambda d, o: o["A1"].update(cumQuantity="0.15"),
     "VENUE_QTY_NE_FEED_QTY"),
    (lambda d, o: o["A1"].update(leavesQuantity="0.01"),
     "VENUE_ORDER_NOT_TERMINAL"),
    (lambda d, o: o["A1"].update(marketSlug="cpc-btc-updown-5m-x"),
     "VENUE_ORDER_NOT_IN_MARKET"),
])
def test_every_discovery_check_still_applies_and_writes_nothing(
        tmp_path, mut, reason):
    s = held(tmp_path)
    d, o = feed(UP_HEAVY), venue_orders(UP_HEAVY, M)
    mut(d, o)
    before = (tmp_path / "inv.json").read_bytes()
    out = go(s, UP_HEAVY, "1", doc=d, orders=o)
    assert out["retired"] is False and out["reason"] == reason, out
    assert (tmp_path / "inv.json").read_bytes() == before
    # and the ordinary settlement then books the bound exactly as before
    assert s.retire_settled_market(M, yes_value=D(1),
                                   resolution=res(M, "1"))["retired"]
    assert s.unresolved_bound()["count"] == 1


def _walk(rows, extra=()):
    canon = {"YES": "UP", "NO": "DOWN"}
    return [fill(M, canon[sd], q, px, "T-" + vid, vid,
                 t="2026-12-03T22:4%d:00Z" % (6 + i))
            for i, (vid, sd, q, px) in enumerate(rows)] + list(extra)


def test_venue_walk_confirms_it(tmp_path):
    s = held(tmp_path)
    assert go(s, UP_HEAVY, "1")["retired"] is True
    run_until_idle(s, Feed([_walk(UP_HEAVY)]))
    ev = s.state["retired_markets"][M]["sibling_feed_settlement"]
    assert ev["venue_confirmation"] == "CONFIRMED"
    assert s.unresolved_bound()["count"] == 0


def test_a_fill_the_feed_did_not_name_makes_it_unresolved_again(tmp_path):
    s = held(tmp_path)
    assert go(s, UP_HEAVY, "1")["retired"] is True
    extra = [fill(M, "UP", "0.01", "0.50", "T-MAN1", "MANUAL1",
                  t="2026-12-03T22:49:00Z")]
    run_until_idle(s, Feed([_walk(UP_HEAVY, extra)]))
    r = s.state["retired_markets"][M]
    assert r["sibling_feed_settlement"]["venue_confirmation"] == \
        "CONTRADICTED"
    assert s.unresolved_bound()["count"] == 1        # fail closed


# ----------------------------------------------------------- the runner

class _Shell:
    settle_btc5m_held_from_feed = R.Runner.settle_btc5m_held_from_feed

    def __init__(self, s, reads=None):
        self.store = s
        self.stats = collections.Counter()
        self._btc5m_attest_reads = reads


def _rep(yes="1"):
    return {"terminal": True, "settlement_px": D(yes),
            "resolution": res(M, yes), "state": "SETTLED"}


@pytest.fixture
def on(monkeypatch):
    seen = []
    monkeypatch.setattr(R, "emit", lambda k, d: seen.append((k, d)))
    monkeypatch.setenv(R.BTC5M_SETTLE_ENV, "1")
    return seen


def test_runner_uses_this_sweeps_reads_only(tmp_path, on):
    s = held(tmp_path)
    sh = _Shell(s, {"market": M, "doc": feed(UP_HEAVY),
                    "rows": venue_orders(UP_HEAVY, M)})
    out = sh.settle_btc5m_held_from_feed(M, _rep("1"))
    assert out and out["retired"] is True
    assert D(str(out["settlement_pnl"])) == D("0.0380")
    assert s.unresolved_bound()["count"] == 0


def test_runner_off_without_the_discovery_switch(tmp_path, on, monkeypatch):
    monkeypatch.delenv(R.BTC5M_SETTLE_ENV, raising=False)
    s = held(tmp_path)
    sh = _Shell(s, {"market": M, "doc": feed(UP_HEAVY),
                    "rows": venue_orders(UP_HEAVY, M)})
    assert sh.settle_btc5m_held_from_feed(M, _rep()) is None
    assert M not in (s.state.get("retired_markets") or {})


@pytest.mark.parametrize("reads", [
    None,                                                # nothing read
    {"market": "cpc-btc-updown-5m-2026-12-03-2250z",     # another market
     "doc": feed(UP_HEAVY), "rows": venue_orders(UP_HEAVY, M)},
])
def test_runner_refuses_without_this_markets_reads(tmp_path, on, reads):
    s = held(tmp_path)
    assert _Shell(s, reads).settle_btc5m_held_from_feed(M, _rep()) is None
    assert M not in (s.state.get("retired_markets") or {})
    assert ("L5_BTC5M_HELD_FEED_SETTLE_REFUSED",
            {"market": M, "reason": "NO_READS_THIS_SWEEP"}) in on


def test_runner_refusal_falls_back_to_the_bound(tmp_path, on):
    s = held(tmp_path, up="0.50")                         # > feed gross
    sh = _Shell(s, {"market": M, "doc": feed(UP_HEAVY),
                    "rows": venue_orders(UP_HEAVY, M)})
    assert sh.settle_btc5m_held_from_feed(M, _rep()) is None
    assert sh.stats[
        "btc5m_held_feed_refused:HELD_SNAPSHOT_EXCEEDS_FEED_GROSS"] == 1
    assert M not in (s.state.get("retired_markets") or {})


# ---------------------------------------- the 1805z sequence, end to end

class _Venue:
    """Our transport after expiry: order rows readable, NO position row."""

    def __init__(self, rows):
        self.rows, self.pos_reads, self.asked = rows, 0, []

    def order(self, vid):
        self.asked.append(vid)
        return json.loads(json.dumps(self.rows[vid]))

    def positions(self):
        self.pos_reads += 1
        return []


def test_1805z_sequence_attest_refuses_then_feed_books_it(tmp_path, on,
                                                          monkeypatch):
    import io
    import urllib.request as UR

    rows = UP_HEAVY
    doc = feed(rows)
    # the live BTC5m feed names sides UP/DOWN
    for o in doc["orders"]:
        o["side"] = {"YES": "UP", "NO": "DOWN"}[o["side"]]

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(UR, "urlopen",
                        lambda url, timeout=0: _Resp(json.dumps(doc).encode()))
    monkeypatch.setenv(R.BTC5M_FILLS_URL_ENV, "http://btc5m/fills.json")
    orders = venue_orders(rows, M)
    for o in orders.values():
        o["lastTransactTime"] = "2026-12-03T22:49:20.000000000Z"
    s = held(tmp_path, up="0.02")
    v = _Venue(orders)

    class Shell(_Shell):
        attest_other_strategy_cost = R.Runner.attest_other_strategy_cost
    sh = Shell(s)
    att = sh.attest_other_strategy_cost(M, v)
    # today's refusal, unchanged
    assert att["attested"] is False
    assert att["netted_refusal"] == "NET_FILLS_NE_NET_POSITION"
    assert att["fresh_position_refusal"] == \
        "FRESH_POSITION_ABSENT_BUT_GROSS_UNMATCHED"
    reads_before = (len(v.asked), v.pos_reads)
    out = sh.settle_btc5m_held_from_feed(M, _rep("1"))
    # booked from the feed; NO further venue read of any kind
    assert out and out["retired"] is True, out
    assert (len(v.asked), v.pos_reads) == reads_before
    assert s.unresolved_bound()["count"] == 0


# ------------------------- every production refusal of 2026-12-04, replayed

#: Each BTC5m market whose settlement-time attestation refused on
#: 2026-12-04 and was booked at the $1 bound (19 of them blocked BTC5m
#: windows with UNRESOLVED_COST_BASIS:1). Production figures, read
#: only: the adopted snapshot, the lane's own filled orders at the venue's
#: price, the settlement, and the venue walk's later restatement.
_INC_PATH = __import__("os").path.join(
    __import__("os").path.dirname(__file__), "fixtures",
    "l5_btc5m_held_bound_incidents_20261204.json")
with open(_INC_PATH) as _fh:
    INCIDENTS = json.load(_fh)["incidents"]

#: what the branch does with each, by shape:
#:   NETTED  snapshot == the final venue net (UP - DOWN): the netted
#:           attestation books it when our activity proves ownership;
#:   FRESH   stale snapshot, gross UP == gross DOWN: the fresh read finds
#:           no row (ABSENT_ROW_MATCHED_GROSS) and the attestation books it
#:           when our activity proves ownership;
#:   FEED    stale snapshot, gross unmatched: the attestation can never
#:           book it (NET_FILLS_NE_NET_POSITION / FRESH_POSITION_ABSENT_BUT_
#:           GROSS_UNMATCHED); only the held-at-bound feed form does;
#:   REFUSED the feed's own price disagreed with the venue's at settlement
#:           (1405z): both forms refuse, the bound is booked, fail closed.
#: NETTED and FRESH without readable activity fall to the feed form.
EXPECT = {
    "0320z": "NETTED", "0355z": "FEED", "0410z": "NETTED",
    "0415z": "NETTED", "0420z": "FRESH", "0430z": "NETTED",
    "0435z": "NETTED", "0445z": "FRESH", "0500z": "FRESH",
    "1405z": "REFUSED", "1510z": "FRESH", "1525z": "FEED", "1555z": "FEED",
    "1600z": "FEED", "1605z": "FEED", "1610z": "FEED", "1635z": "FRESH",
    "1650z": "FEED", "1805z": "FEED", "1815z": "FEED", "1950z": "FEED",
}


def _shape(inc):
    g = {"UP": D(0), "DOWN": D(0)}
    for _vid, sd, q, _px, _t in inc["orders"]:
        g[sd] += D(q)
    snap = {sd: D(inc["snapshot"][sd]) for sd in g}
    if inc.get("feed_price_at_settlement"):
        return "REFUSED"
    if g["UP"] - g["DOWN"] == snap["UP"] - snap["DOWN"]:
        return "NETTED"
    return "FRESH" if g["UP"] == g["DOWN"] else "FEED"


def test_every_incident_is_classified():
    assert {i["window"] for i in INCIDENTS} == set(EXPECT)
    for i in INCIDENTS:
        assert _shape(i) == EXPECT[i["window"]], i["window"]
    # the snapshot is netted and within the feed's gross on its side in
    # every production record: the new checks never refused a real one
    for i in INCIDENTS:
        snap = {sd: D(q) for sd, q in i["snapshot"].items()}
        assert snap["UP"] == 0 or snap["DOWN"] == 0
        for sd in snap:
            assert snap[sd] <= sum(D(q) for _v, s, q, _p, _t in i["orders"]
                                   if s == sd), i["window"]


class _ProdVenue(_Venue):
    """After expiry: order rows readable, no position row; our activity
    readable (one page, newest first) or failing."""

    def __init__(self, rows, activity):
        super().__init__(rows)
        self.activity = activity
        self.activity_reads = 0

    def _get(self, path):
        self.activity_reads += 1
        if self.activity is None:
            raise ConnectionError("activity unreadable")
        return {"activities": self.activity, "eof": True}


@pytest.mark.parametrize("with_activity", [True, False],
                         ids=["activity", "no_activity"])
@pytest.mark.parametrize("inc", INCIDENTS,
                         ids=[i["window"] for i in INCIDENTS])
def test_production_incident_replay(tmp_path, on, monkeypatch, inc,
                                    with_activity):
    import io
    import urllib.request as UR

    mk, yes = inc["market"], inc["yes_value"]
    shape = EXPECT[inc["window"]]
    feed_px = inc.get("feed_price_at_settlement") or {}
    # the BTC5m feed as served at settlement (sides UP/DOWN, price and cost
    # in own-outcome terms)
    doc = {"readable": True, "strategy": "BTC5M",
           "as_of_utc": (LX.dt.datetime.now(LX.dt.timezone.utc)
                         - LX.dt.timedelta(seconds=1)).isoformat(),
           "orders": []}
    orders, acts = {}, []
    for vid, sd, q, own, t in inc["orders"]:
        px = feed_px.get(vid, own)
        doc["orders"].append({"venue_order_id": vid, "market": mk,
                              "side": sd, "price": px, "filled_qty": q,
                              "filled_cost": str(D(q) * D(px)),
                              "state": "FILLED"})
        wire = D(own) if sd == "UP" else D(1) - D(own)
        orders[vid] = {"id": vid, "marketSlug": mk,
                       "state": "ORDER_STATE_FILLED", "quantity": q,
                       "cumQuantity": q, "leavesQuantity": "0",
                       "avgPx": {"value": str(wire)},
                       "commissionNotionalTotalCollected": {"value": "0"},
                       "lastTransactTime": t}
        acts.append(fill(mk, sd, q, own, "T-" + vid, vid, t=t[:26] + "Z"))
    acts.sort(key=lambda r: r["trade"]["time"], reverse=True)

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(UR, "urlopen",
                        lambda url, timeout=0: _Resp(json.dumps(doc).encode()))
    monkeypatch.setenv(R.BTC5M_FILLS_URL_ENV, "http://btc5m/fills.json")

    s = store(tmp_path)
    s.adopt_venue_position(mk, {"%s|%s" % (mk, sd): q
                                for sd, q in inc["snapshot"].items() if D(q)},
                           why="mid-window venue snapshot")
    s.save()
    v = _ProdVenue(orders, acts if with_activity else None)

    class Shell(_Shell):
        attest_other_strategy_cost = R.Runner.attest_other_strategy_cost
    sh = Shell(s)
    rep = {"terminal": True, "settlement_px": D(yes),
           "resolution": res(mk, yes), "state": "SETTLED"}

    # the settlement sweep, in its order: attestation, then the held-at-
    # bound feed form, then the ordinary settlement (the bound) on a miss
    att = sh.attest_other_strategy_cost(mk, v)
    reads = (len(v.asked), v.pos_reads, v.activity_reads)
    out = sh.settle_btc5m_held_from_feed(mk, rep)
    assert (len(v.asked), v.pos_reads, v.activity_reads) == reads, \
        "the feed form made a venue read"
    if out is None:
        out = s.retire_settled_market(mk, yes_value=D(yes),
                                      resolution=res(mk, yes))
    assert out["retired"] is True, out
    r = s.state["retired_markets"][mk]

    if shape == "REFUSED":
        assert att["attested"] is False
        assert att["reason"] == "VENUE_PRICE_DISAGREES"
        assert sh.stats[
            "btc5m_held_feed_refused:VENUE_PRICE_NE_FEED_PRICE"] == 1
        # today's behaviour, fail closed: booked at the bound, unresolved
        assert s.unresolved_bound()["count"] == 1
        return
    attests = with_activity and shape in ("NETTED", "FRESH")
    assert att["attested"] is attests, att
    if attests:
        assert att["form"] == "NETTED_POSITION_GROSS_FILLS"
        if shape == "FRESH":
            assert att["venue_position_fresh"]["evidence"]["form"] == \
                "ABSENT_ROW_MATCHED_GROSS"
        assert r.get("pnl_provenance") != \
            LX.InventoryStore.SIBLING_FEED_SETTLEMENT
    else:
        if shape == "FEED":
            # exactly production's refusal
            assert att["netted_refusal"] == "NET_FILLS_NE_NET_POSITION"
            assert att["fresh_position_refusal"] == \
                "FRESH_POSITION_ABSENT_BUT_GROSS_UNMATCHED"
        else:
            assert str(att["netted_refusal"]).startswith(
                "ACTIVITY_INCOMPLETE"), att
        assert r["pnl_provenance"] == \
            LX.InventoryStore.SIBLING_FEED_SETTLEMENT
        assert r["sibling_feed_settlement"]["held_at_bound"][
            "stale_snapshot"] == {sd: str(D(q)) for sd, q in
                                  inc["snapshot"].items()}
    # the figure the venue walk later restated it to, known at settlement
    assert D(str(r["settlement_pnl"])) == D(inc["restated_pnl"])
    # nothing at the bound: the account-wide loss readers stay readable
    assert s.unresolved_bound()["count"] == 0
