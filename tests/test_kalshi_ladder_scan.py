"""Kalshi strike-ladder Win-Win scan: synthetic books only, no network."""
from __future__ import annotations

from fractions import Fraction as F

from analysis.l5.kalshi_ladder import ladder_scan as ls
from src import fee_calc


def test_fee_matches_repo_fee_calc():
    for q, c in ((1, 50), (100, 92), (100, 7), (37, 33), (5000, 99)):
        assert ls.fee(q, F(c, 100)) == F(fee_calc.taker_fee_cents(q, c), 100)


def test_owner_example_092_007():
    # 100 YES lower @0.92 + 100 NO higher @0.07: cost $99, pays 100/200/100
    legs = [("yes", 46000.0, 100), ("no", 47000.0, 100)]
    assert ls.payoff_vector(legs, [46000.0, 47000.0]) == [100, 200, 100]
    r = ls.best_pair([(F("0.92"), 100)], [(F("0.07"), 100)])
    assert r["top_cost"] == F("0.99")
    assert r["prefee_q"] == 100 and r["prefee_floor"] == 1
    # fees: ceil(0.07*100*.92*.08 = 0.5152) + ceil(0.07*100*.07*.93 = 0.4557)
    assert r["q"] == 100 and r["cost"] == 99 and r["fees"] == F("0.98")
    assert r["floor"] == F("0.02")
    assert r["net_at_1"] == F("-0.01")     # 1 lot: 2c of rounded fees eat the 1c


def test_books_list_bids_only():
    # NO bid 0.08 x 50.9 -> YES ask 0.92 x 50 (fractional size floored)
    assert ls.asks_from_bids([["0.0700", "10"], ["0.0800", "50.9"]]) == [
        (F("0.92"), 50), (F("0.93"), 10)]


def test_depth_limits_size_and_stops_at_par():
    yes = [(F("0.90"), 10), (F("0.95"), 500)]
    no = [(F("0.05"), 30), (F("0.06"), 500)]
    r = ls.best_pair(yes, no)
    assert r["prefee_q"] == 10 and r["prefee_floor"] == F("0.50")
    assert r["q"] == 10 and r["floor"] == F("0.50") - F("0.07") - F("0.04")
    assert ls.best_pair([(F("0.93"), 100)], [(F("0.07"), 100)])["q"] == 0
    assert ls.best_pair([], [(F("0.07"), 100)])["top_cost"] is None


def test_triple_only_adds_depth():
    yes = [(F("0.90"), 20)]
    r3 = ls.best_triple(yes, [(F("0.05"), 10)], [(F("0.06"), 10)])
    assert r3["q"] == 20 and r3["floor"] > ls.best_pair(yes, [(F("0.05"), 10)])["floor"]
    assert ls.payoff_vector([("yes", 1.0, 20), ("no", 2.0, 10), ("no", 3.0, 10)],
                            [1.0, 2.0, 3.0]) == [20, 40, 30, 20]


def _m(k, ya, yb, **o):
    m = {"ticker": "KXBTCD-X-T%s" % k, "event_ticker": "KXBTCD-X",
         "strike_type": "greater", "floor_strike": k, "status": "active",
         "close_time": "2026-12-07T14:00:00Z",
         "expected_expiration_time": "2026-12-07T14:05:00Z",
         "rules_primary": "If the BRTI average is above $%s at 9 AM EST" % k,
         "yes_ask_dollars": ya, "yes_bid_dollars": yb,
         "no_ask_dollars": "%.4f" % (1 - float(yb)),
         "no_bid_dollars": "%.4f" % (1 - float(ya))}
    m.update(o)
    return m


def test_grouping_rejects_other_expiry_and_reference():
    ms = [_m(100, "0.92", "0.90"), _m(200, "0.95", "0.93"),
          _m(300, "0.5", "0.4", close_time="2026-12-07T15:00:00Z"),
          _m(400, "0.5", "0.4", rules_primary="If the ETH index is above 400")]
    g = ls.group_markets(ms)
    assert sorted(len(v) for v in g.values()) == [1, 1, 2]
    grp = max(g.values(), key=len)
    st = ls.bbo_scan(grp)
    # YES bid at higher strike (0.93) > YES ask at lower (0.92): executable
    assert st["viol_bid_gt_ask"] == 1 and st["prefee_pos"] == 1
    assert st["cands"][0]["cost"] == F("0.99")
    assert st["pairs"] == 3 and st["same_strike_prefee_pos"] == 0


def test_scan_once_flags_stale_legs_and_rereads():
    ms = [_m(100, "0.92", "0.90"), _m(200, "0.95", "0.93")]
    clock = {"n": 0}

    def get(path, params=None):
        if path.startswith("/series/"):
            return {"series": {"fee_type": "quadratic", "fee_multiplier": 1}}
        if path == "/markets":
            return {"markets": ms}
        k = path.split("-T")[1].split("/")[0]
        yb, ya = {"100": ("0.90", "0.92"), "200": ("0.93", "0.95")}[k]
        return {"orderbook_fp": {"yes_dollars": [[yb, "100"]],
                                 "no_dollars": [["%.2f" % (1 - float(ya)), "100"]]}}

    sc = ls.scan_once(ls.Client(get, min_interval=0), ["KXBTCD"], max_gap=5.0)
    assert sc["label"].startswith("SNAPSHOT/THEORETICAL")
    (s,) = sc["depth_structures"]
    assert s["q"] == 100 and s["floor"] == F("0.02") and s["mode"] == ls.TAKER_BOTH
    assert s["fresh"] and s["gap_s"] <= 5.0
    # zero tolerance: every candidate is stale, re-read cannot rescue it
    sc = ls.scan_once(ls.Client(get, min_interval=0), ["KXBTCD"], max_gap=-1.0)
    assert sc["depth_structures"] == [] and sc["groups"][0]["depth"]["stale_gap"] == 1
