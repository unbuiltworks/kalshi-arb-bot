"""BTC5m markets the account ledger never adopted are booked from the BTC5m
fill feed plus our own venue order reads (live 2026-12-03: 2245z/2250z/2255z
filled, expired and settled between two 5-minute position snapshots, were
never booked, and every later BTC5m window sat out)."""
from __future__ import annotations

import datetime as dt
from decimal import Decimal as D

import pytest

from src import l5_live_execution as LX
from src import l5_venue_cost_attestation as VCA

from tests.test_l5_sports_feed_settlement import venue_orders, res

M = "cpc-btc-updown-5m-2026-12-03-2245z"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setattr(VCA, "SETTLE_AGE_S", 0.0)
    monkeypatch.delenv(LX.InventoryStore.ACCEPT_BOUND_ENV, raising=False)


def now():
    return dt.datetime.now(dt.timezone.utc)


def feed(rows, market=M, *, age_s=1.0, strategy="BTC5M", state="FILLED"):
    return {"readable": True, "strategy": strategy,
            "as_of_utc": (now() - dt.timedelta(seconds=age_s)).isoformat(),
            "orders": [{"venue_order_id": vid, "market": market, "side": s,
                        "price": px, "filled_qty": q,
                        "filled_cost": str(D(q) * D(px)), "state": state}
                       for vid, s, q, px in rows]}


def store(tmp_path):
    s = LX.InventoryStore(str(tmp_path / "inv.json"))
    for k in ("realized_unattributed", "realized_attributed",
              "realized_today"):
        s.state.setdefault(k, "0")
    s.save()
    return s


def go(s, rows, yes, **kw):
    return s.settle_from_sibling_feed(
        M, yes_value=D(yes), resolution=res(M, yes),
        feed=kw.pop("doc", None) or feed(rows),
        venue_orders=kw.pop("orders", None) or venue_orders(rows, M),
        venue_net=kw.pop("net", None), owner=LX.ORIGIN.BTC5M, **kw)


MATCHED = [("A1", "YES", "0.10", "0.48"), ("B1", "NO", "0.10", "0.47")]
UP_HEAVY = [("A1", "YES", "0.16", "0.45"), ("B1", "NO", "0.10", "0.50")]


@pytest.mark.parametrize("rows,yes,pnl", [
    (MATCHED, "1", "0.0050"),              # balanced: the pair, either way
    (MATCHED, "0", "0.0050"),
    (UP_HEAVY, "1", "0.0380"),             # asymmetric, residual won
    (UP_HEAVY, "0", "-0.0220"),            # asymmetric, residual lost
])
def test_books_every_shape_once(tmp_path, rows, yes, pnl):
    s = store(tmp_path)
    out = go(s, rows, yes)
    assert out.get("retired") is True, out
    r = s.state["retired_markets"][M]
    assert D(str(r["settlement_pnl"])) == D(pnl)
    assert r["origin"] == "BTC5M"
    # the published day results the BTC5m reconciliation reads
    assert D(s.retired_results_current_utc_day()[M]) == D(pnl)
    # idempotent: a second pass books nothing more
    again = go(s, rows, yes)
    assert again["retired"] is False and again["reason"] == "ALREADY_RETIRED"
    assert D(str(s.state["retired_markets"][M]["settlement_pnl"])) == D(pnl)
    # durable across a restart
    s2 = LX.InventoryStore(str(tmp_path / "inv.json"))
    assert D(str(s2.state["retired_markets"][M]["settlement_pnl"])) == D(pnl)
    assert go(s2, rows, yes)["reason"] == "ALREADY_RETIRED"


def test_unfilled_cancelled_order_is_skipped(tmp_path):
    s = store(tmp_path)
    doc = feed(MATCHED)
    doc["orders"].append({"venue_order_id": "C9", "market": M, "side": "YES",
                          "price": "0.40", "filled_qty": "0",
                          "filled_cost": "0", "state": "CANCELLED"})
    assert go(s, MATCHED, "1", doc=doc)["retired"] is True


@pytest.mark.parametrize("mut,reason", [
    (lambda d, o: d.update(strategy="SPORTS"), "FEED_IS_ANOTHER_STRATEGYS"),
    (lambda d, o: d["orders"][0].update(state="OPEN"),
     "FEED_ORDER_STILL_OPEN"),
    (lambda d, o: d.update(readable=False), "FEED_NOT_READABLE"),
])
def test_refusals_write_nothing(tmp_path, mut, reason):
    s = store(tmp_path)
    d, o = feed(UP_HEAVY), venue_orders(UP_HEAVY, M)
    mut(d, o)
    before = (tmp_path / "inv.json").read_bytes()
    out = go(s, UP_HEAVY, "1", doc=d, orders=o)
    assert out["retired"] is False and out["reason"] == reason, out
    assert M not in (s.state.get("retired_markets") or {})
    assert (tmp_path / "inv.json").read_bytes() == before


def test_venue_qty_mismatch_refuses(tmp_path):
    s = store(tmp_path)
    o = venue_orders(UP_HEAVY, M, cum={"A1": "0.15"})
    out = go(s, UP_HEAVY, "1", orders=o)
    assert out["retired"] is False, out
    assert M not in (s.state.get("retired_markets") or {})


def test_stale_feed_refuses(tmp_path):
    s = store(tmp_path)
    out = go(s, UP_HEAVY, "1", doc=feed(UP_HEAVY, age_s=10_000))
    assert out["retired"] is False, out


def test_held_market_keeps_the_attestation_path(tmp_path):
    s = store(tmp_path)
    s.adopt_venue_position(M, {"%s|UP" % M: "0.06"}, why="test")
    out = go(s, UP_HEAVY, "1")
    assert out["reason"] == "HELD_HERE_USE_ATTESTATION", out


def test_wrong_owner_series_refuses(tmp_path):
    s = store(tmp_path)
    out = s.settle_from_sibling_feed(
        "aec-nba-lac-dal-2026-11-26", yes_value=D(1),
        resolution=res("aec-nba-lac-dal-2026-11-26"),
        feed=feed(UP_HEAVY, "aec-nba-lac-dal-2026-11-26"),
        venue_orders=venue_orders(UP_HEAVY, "aec-nba-lac-dal-2026-11-26"),
        venue_net=None, owner=LX.ORIGIN.BTC5M)
    assert out["reason"] == "NOT_THIS_OWNERS_SERIES"


def test_venue_net_given_must_still_agree(tmp_path):
    s = store(tmp_path)
    out = go(s, UP_HEAVY, "1", net="0.01")
    assert out["reason"] == "VENUE_NET_NE_FEED_NET", out


# ---------------------------------------------------------------- the hook
import collections
import io
import json

from src import l5_pmus_live_runner as R


class _T:
    def __init__(self, rows, yes="1", terminal=True):
        self.ords = venue_orders(rows, M)
        self.yes, self.terminal, self.reads = yes, terminal, 0

    def settlement(self, market):
        self.reads += 1
        return {"terminal": self.terminal, "settlement_px": D(self.yes),
                "resolution": res(market, self.yes), "state": "SETTLED"}

    def order(self, vid):
        return self.ords[vid]


class _Hook:
    discover_btc5m_settlements = R.Runner.discover_btc5m_settlements

    def __init__(self, s):
        self.store, self.now_t = s, 1000.0
        self.stats = collections.Counter()
        self.last_settlement_poll, self.accounted = {}, []

    def emit_window_accounting(self, market, settlement):
        self.accounted.append(market)


@pytest.fixture
def served(monkeypatch):
    box = {}

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr("urllib.request.urlopen",
                        lambda url, timeout=0: _Resp(
                            json.dumps(box["doc"]).encode()))
    monkeypatch.setenv(R.BTC5M_FILLS_URL_ENV, "http://btc5m/fills.json")
    return box


def test_hook_is_off_by_default(tmp_path, served, monkeypatch):
    monkeypatch.delenv(R.BTC5M_SETTLE_ENV, raising=False)
    served["doc"] = feed(UP_HEAVY)
    h, t = _Hook(store(tmp_path)), _T(UP_HEAVY)
    h.discover_btc5m_settlements(t)
    assert t.reads == 0 and M not in (h.store.state.get("retired_markets")
                                      or {})


def test_hook_books_once_and_waits_for_settlement(tmp_path, served,
                                                  monkeypatch):
    monkeypatch.setenv(R.BTC5M_SETTLE_ENV, "1")
    served["doc"] = feed(UP_HEAVY)
    h = _Hook(store(tmp_path))
    pending = _T(UP_HEAVY, terminal=False)
    h.discover_btc5m_settlements(pending)          # not settled yet
    assert M not in (h.store.state.get("retired_markets") or {})
    h.discover_btc5m_settlements(pending)          # paced: no read
    assert pending.reads == 1
    h.now_t += R.SETTLEMENT_POLL_S + 1
    done = _T(UP_HEAVY, yes="0")
    h.discover_btc5m_settlements(done)
    assert D(h.store.retired_results_current_utc_day()[M]) == D("-0.0220")
    assert h.accounted == [M]
    h.now_t += R.SETTLEMENT_POLL_S + 1
    h.discover_btc5m_settlements(done)             # retired: not a candidate
    assert done.reads == 1 and h.accounted == [M]


def test_hook_caps_markets_per_pass(tmp_path, served, monkeypatch):
    monkeypatch.setenv(R.BTC5M_SETTLE_ENV, "1")
    doc = feed([])
    for i in range(6):
        m = "cpc-btc-updown-5m-2026-12-03-23%02dz" % (i * 5)
        doc["orders"] += feed([("X%d" % i, "YES", "0.05", "0.5")], m)["orders"]
    served["doc"] = doc
    h, t = _Hook(store(tmp_path)), _T([], terminal=False)
    h.discover_btc5m_settlements(t)
    assert t.reads == R.BTC5M_DISCOVERY_CAP


def test_a_refused_old_market_never_starves_new_ones(tmp_path, served,
                                                     monkeypatch):
    monkeypatch.setenv(R.BTC5M_SETTLE_ENV, "1")
    doc = feed([])
    ms = ["cpc-btc-updown-5m-2026-12-03-23%02dz" % (i * 5) for i in range(6)]
    for i, m in enumerate(ms):
        doc["orders"] += feed([("X%d" % i, "YES", "0.05", "0.5")], m)["orders"]
    served["doc"] = doc
    h = _Hook(store(tmp_path))
    seen = []

    class T2(_T):
        def settlement(self, market):
            seen.append(market)
            return {"terminal": False}
    t = T2([])
    h.discover_btc5m_settlements(t)
    h.now_t += 1                                    # within the poll pace
    h._btc5m_discovery_at = 0.0
    h.discover_btc5m_settlements(t)
    assert seen == ms[::-1]                         # all six, newest first


def test_discovery_on_never_touches_a_sports_market(tmp_path, served,
                                                    monkeypatch):
    monkeypatch.setenv(R.BTC5M_SETTLE_ENV, "1")
    served["doc"] = feed(UP_HEAVY, "aec-nba-lac-dal-2026-11-26")
    h, t = _Hook(store(tmp_path)), _T(UP_HEAVY)
    h.discover_btc5m_settlements(t)
    assert t.reads == 0
    assert not (h.store.state.get("retired_markets") or {})
