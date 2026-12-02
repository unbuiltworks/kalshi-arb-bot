"""PMUS_REWARD_ADJ_RANK / PMUS_REWARD_ADJ_ALLOC (src/pmus_reward_adjusted,
default OFF): modelled reward-adjusted EV per capital-hour ranking and a
reduce-only redistribution of the existing per-market cap / campaign spend /
favoured-side ladder depth. No network, no orders, no money; every reward
figure is MODELLED, never realized."""
import random
from decimal import Decimal as D

import pytest

from src import pmus_reward_adjusted as RWA
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder, _levels
from tests.test_pmus_best_bid_acq_simple import WIDE_YES
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)

PER = {"programId": "p1", "period": "live", "pool": 360.0, "df": 0.25,
       "targetSize": 100.0, "maxSpread": None, "period_s": 3 * 3600.0,
       "pool_rate_usd_s": 360.0 / (3 * 3600.0)}


def book(bid=0.50, ask=0.52, comp=100.0, tick=0.01, depth=4):
    return {"bids": [{"px": round(bid - k * tick, 4), "qty": comp}
                     for k in range(depth)],
            "offers": [{"px": round(ask + k * tick, 4), "qty": comp}
                       for k in range(depth)]}


def row(slug="m", **kw):
    a = dict(period=PER, book_md=book(), book_age_s=5.0, tick=0.01,
             qty=10.0, pair_cap=0.98, day="d", uptime=1.0,
             fills_per_contract_h=0.0, adverse_usd=0.0)
    a.update(kw)
    return RWA.market_row(slug, **a)


# ------------------------------------------------------------ defaults
def test_flags_default_off():
    import os
    if os.getenv("PMUS_REWARD_ADJ_RANK") is None:
        assert RWA.RANK_ON is False
    if os.getenv("PMUS_REWARD_ADJ_ALLOC") is None:
        assert RWA.ALLOC_ON is False


# ----------------------------------------------------------- the math
def test_reward_is_share_times_pool_rate_times_uptime_and_calibration():
    seen = {}

    def scorer(md, per, y, n, tick, oy, on):
        seen["args"] = (y, n, tick)
        return {"usd_per_hour": 4.0, "share": 0.1, "bid_share": 0.1,
                "ask_share": 0.1, "max_spread_ok": None}
    r = row(scorer=scorer, uptime=0.5, cal=0.5)
    assert r["status"] == "ok"
    assert seen["args"] == ([(0.5, 10.0)], [(0.48, 10.0)], 0.01)
    assert r["reward_gross_usd_h"] == 4.0
    assert r["reward_model_usd_h"] == pytest.approx(1.0)
    assert r["uptime_basis"] == "measured"
    assert r["capital_usd"] == pytest.approx(10 * (0.5 + 0.48))
    # projection: min(horizon 3h, period 3h)
    assert r["projected_usd"] == pytest.approx(3.0)


def test_competition_lowers_the_modelled_reward():
    thin = row(book_md=book(comp=50.0))
    deep = row(book_md=book(comp=5000.0))
    assert thin["reward_gross_usd_h"] > deep["reward_gross_usd_h"] > 0


def test_one_sided_quote_earns_half_the_two_sided_side_allocation():
    """Each side is normalised to half the pool (the advisory's check of
    the external arithmetic: 20 contracts against 50,000 per side, $5000
    pool -> 0.0004 per side; one side alone credits half of that)."""
    per = dict(PER, pool=5000.0, targetSize=100.0, period_s=86400.0,
               pool_rate_usd_s=5000.0 / 86400.0)
    md = {"bids": [{"px": 0.50, "qty": 50000.0}],
          "offers": [{"px": 0.51, "qty": 50000.0}]}
    two = RWA.score_quote(md, per, [(0.50, 20.0)], [(0.49, 20.0)], 0.01)
    one = RWA.score_quote(md, per, [(0.50, 20.0)], [], 0.01)
    assert one["usd_per_hour"] == pytest.approx(two["usd_per_hour"] / 2,
                                                rel=1e-6)
    day_two = two["usd_per_hour"] * 24
    assert day_two == pytest.approx(5000 * 20 / 50020, rel=1e-3)   # ~$2


def test_payout_floor_zeroes_a_grouping_under_one_dollar():
    small = row("a", book_md=book(comp=100000.0))
    assert 0 < small["projected_usd"] < 1.0
    rows = RWA.apply_floor({"a": small}, held=[])
    assert rows["a"]["floor_ok"] is False
    assert rows["a"]["reward_payable_usd_h"] == 0.0
    assert rows["a"]["ev_per_capital_h"] <= 0
    assert not RWA.promotable(rows["a"])


def test_payout_floor_pools_a_held_market_of_the_same_grouping():
    a = row("a", book_md=book(comp=100000.0))
    b = row("b", book_md=book(comp=100000.0))
    need = 1.0 / a["projected_usd"]
    # enough held markets of the same programme|period|day cross the floor
    held = {"h%d" % i: row("h%d" % i, book_md=book(comp=100000.0))
            for i in range(int(need) + 1)}
    rows = RWA.apply_floor(dict(held, b=b), held=list(held))
    assert rows["b"]["floor_ok"] is True
    assert rows["b"]["reward_payable_usd_h"] > 0
    # a different programme does not pool
    other = dict(PER, programId="p2")
    c = row("c", period=other, book_md=book(comp=100000.0))
    rows = RWA.apply_floor(dict(held, c=c), held=list(held))
    assert rows["c"]["floor_ok"] is False
    assert a["group"] != c["group"]


def test_inventory_risk_is_subtracted_and_reported():
    r = row(fills_per_contract_h=0.5, adverse_usd=0.02)
    RWA.apply_floor({"m": r})
    assert r["risk_usd_h"] == pytest.approx(0.5 * 2 * 10 * 0.02)
    assert r["reward_adj_usd_h"] == pytest.approx(
        r["reward_payable_usd_h"] - r["risk_usd_h"])
    d = RWA.market_row("m", period=PER, book_md=book(), book_age_s=1.0,
                       tick=0.01, qty=10.0, pair_cap=0.98)
    assert (d["uptime_basis"], d["fills_basis"], d["adverse_basis"]) == \
        ("ASSUMED", "ASSUMED", "ASSUMED")


def test_trading_edge_is_separate_and_never_added():
    a = row(trade_edge=0.05)
    b = row(trade_edge=-0.05)
    RWA.apply_floor({"a": a, "b": b})
    assert a["ev_per_capital_h"] == b["ev_per_capital_h"]
    assert a["trade_edge_usd_per_contract"] == 0.05
    assert RWA.promotable(a) and not RWA.promotable(b)


@pytest.mark.parametrize("kw,why", [
    ({"period": None}, "no_paying_programme"),
    ({"book_md": None}, "no_cached_book"),
    ({"book_age_s": None}, "no_cached_book"),
    ({"book_age_s": 1e6}, "stale_book"),
    ({"tick": None}, "no_spec_or_clip"),
    ({"qty": 0}, "no_spec_or_clip"),
    ({"book_md": {"bids": [], "offers": []}}, "no_two_sided_book"),
])
def test_missing_or_stale_inputs_are_not_ranked(kw, why):
    r = row(**kw)
    assert r["status"] == why
    RWA.apply_floor({"m": r})
    assert not RWA.promotable(r)


def test_pair_cap_lowers_the_dearer_leg():
    assert RWA.feasible_quote(0.50, 0.51, 0.01, 0.98) == (0.49, 0.49)
    assert RWA.feasible_quote(0.50, 0.52, 0.01, 0.98) == (0.50, 0.48)
    assert RWA.feasible_quote(0.50, 0.52, 0.01, 0.98, offset_ticks=1) == \
        (0.49, 0.47)


# ------------------------------------------------------------- ranking
def test_rank_promotes_only_positive_and_keeps_every_other_order():
    rows = {"lo": row("lo", book_md=book(comp=3000.0)),
            "hi": row("hi", book_md=book(comp=50.0)),
            "neg": row("neg", book_md=book(comp=50.0), trade_edge=-0.01),
            "none": row("none", period=None)}
    RWA.apply_floor(rows)
    scored = [(0, 0, "none"), (0, 0, "neg"), (0, 0, "lo"), (0, 0, "hi"),
              (0, 0, "unknown")]
    out = RWA.rank(scored, rows)
    assert [r[2] for r in out] == ["hi", "lo", "none", "neg", "unknown"]
    assert sorted(out) == sorted(scored)


def test_rank_with_no_rows_is_the_identity():
    scored = [(0, 0, s) for s in "abcde"]
    assert RWA.rank(scored, {}) == scored


# ------------------------------------------------------------- levels
def test_ladder_weights_follow_the_discount_factor():
    """DF .25: per-tick weights 1, .25, .0625, .015625 -- a deeper level's
    marginal modelled reward falls by roughly that factor."""
    r = row(levels=4, book_md=book(comp=50.0, depth=8),
            period=dict(PER, targetSize=380.0))
    m = [lv["reward_model_usd_h"] for lv in r["levels"]["YES"]]
    assert len(m) == 3 and m[0] > m[1] > m[2] > 0
    # each deeper tick ~ x0.25 (our share is small next to the book)
    assert 0.2 < m[1] / m[0] < 0.3 and 0.2 < m[2] / m[1] < 0.3


def test_level_count_reduce_only_and_fallbacks():
    r = row(levels=4, book_md=book(comp=50.0, depth=8),
            period=dict(PER, targetSize=380.0),
            fills_per_contract_h=0.5, adverse_usd=0.02)
    RWA.apply_floor({"m": r})
    n = RWA.level_count(r, "YES", 4)
    assert 1 <= n <= 4
    for k in range(1, 6):
        assert RWA.level_count(r, "YES", k) <= k
    assert RWA.level_count(None, "YES", 3) == 3
    assert RWA.level_count({"status": "stale_book"}, "YES", 3) == 3
    pos = dict(r, trade_edge_usd_per_contract=0.0)
    assert RWA.level_count(pos, "YES", 3) == 3       # trading justifies
    unpaid = dict(r, floor_ok=False)
    assert RWA.level_count(unpaid, "YES", 3) == 1    # no payable reward


# ---------------------------------------------------------- allocation
def test_allocate_greedy_best_first_inside_the_caps():
    rows = {"a": row("a", book_md=book(comp=50.0)),
            "b": row("b", book_md=book(comp=3000.0))}
    RWA.apply_floor(rows, held=["a", "b"])
    out = RWA.allocate(["b", "a"], rows, {"a": D(2), "b": D(2)}, D(12),
                       D(16))
    assert out == {"a": D(12), "b": D(4)}


def test_allocate_falls_back_when_any_input_is_missing():
    rows = {"a": row("a"), "b": row("b", book_age_s=1e9)}
    RWA.apply_floor(rows, held=["a", "b"])
    assert RWA.allocate(["a", "b"], rows, {}, D(12), D(100)) is None
    assert RWA.allocate([], rows, {}, D(12), D(100)) == {}


def test_allocate_never_exceeds_any_cap_under_adversarial_inputs():
    rng = random.Random(7)
    for _ in range(500):
        held = ["m%d" % i for i in range(rng.randint(1, 6))]
        rows = {s: {"status": "ok",
                    "ev_per_capital_h": rng.choice(
                        [rng.uniform(-1e9, 1e9), 0.0, 1e300, -1e300]),
                    "trade_edge_usd_per_contract": rng.choice(
                        [None, -1.0, 0.0, 1.0])} for s in held}
        cap = D(str(rng.choice([0, 1, 12, 1000])))
        tot = D(str(rng.choice([0, 5, 12, 40, 10 ** 6])))
        com = {s: D(str(rng.choice([0, 1, 5, 12, 50, 10 ** 4])))
               for s in held}
        out = RWA.allocate(held, rows, com, cap, tot)
        assert set(out) == set(held)
        free = max(D(0), tot - sum(com.values()))
        head = D(0)
        for s in held:
            assert D(0) <= out[s] <= cap
            head += max(D(0), out[s] - com[s])
        assert head <= free


# ---------------------------------------------------- engine: flag off
def test_flag_off_select_and_ladder_never_reach_the_new_code(bb,
                                                             monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(RWA, "RANK_ON", False)
    monkeypatch.setattr(RWA, "ALLOC_ON", False)

    def boom(*a, **k):
        raise AssertionError("reward-adjusted code reached")
    for name in ("rwadj_rank", "rwadj_alloc", "rwadj_budget",
                 "rwadj_levels", "rwadj_row"):
        monkeypatch.setattr(e, name, boom)
    _ladder(monkeypatch, v, n=3)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert _levels(v) == {D("0.55"): D("0.20"), D("0.54"): D("0.20"),
                          D("0.53"): D("0.20")}


def _ladder_run(e, v, box, monkeypatch):
    _ladder(monkeypatch, v, n=3)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    return _levels(v)


def test_alloc_on_without_inputs_is_the_current_behaviour(bb, monkeypatch):
    """No cached book / programme (the feed missing): budget = the cap,
    levels = N, so the ladder is exactly the flag-off ladder."""
    e, v, box = bb
    monkeypatch.setattr(RWA, "ALLOC_ON", True)
    assert _ladder_run(e, v, box, monkeypatch) == {
        D("0.55"): D("0.20"), D("0.54"): D("0.20"), D("0.53"): D("0.20")}
    a = e.rwadj_alloc()
    assert a["budgets"] is None
    assert e.rwadj_budget(SLUG) == R.PER_MARKET_USD


def test_alloc_on_can_only_reduce_the_ladder(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(RWA, "ALLOC_ON", True)
    # adversarial: a budget far above the cap and more levels than N
    monkeypatch.setattr(e, "rwadj_alloc", lambda: {
        "t": 0, "budgets": {SLUG: D("100000")}, "rows": {}})
    monkeypatch.setattr(RWA, "level_count", lambda r, s, n: 99)
    assert e.rwadj_budget(SLUG) == R.PER_MARKET_USD
    assert _ladder_run(e, v, box, monkeypatch) == {
        D("0.55"): D("0.20"), D("0.54"): D("0.20"), D("0.53"): D("0.20")}


def test_alloc_on_fewer_levels_and_a_smaller_budget(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(RWA, "ALLOC_ON", True)
    monkeypatch.setattr(e, "rwadj_alloc", lambda: {
        "t": 0, "budgets": {SLUG: D("100000")}, "rows": {}})
    monkeypatch.setattr(RWA, "level_count", lambda r, s, n: min(n, 2))
    assert _ladder_run(e, v, box, monkeypatch) == {
        D("0.55"): D("0.20"), D("0.54"): D("0.20")}


def test_alloc_budget_binds_like_a_smaller_cap(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(RWA, "ALLOC_ON", True)
    # 0.55 x 0.2 = 0.11 of spend fits, the next level does not
    monkeypatch.setattr(e, "rwadj_alloc", lambda: {
        "t": 0, "budgets": {SLUG: D("0.12")}, "rows": {}})
    lv = _ladder_run(e, v, box, monkeypatch)
    assert sum(p * q for p, q in lv.items()) <= D("0.12") + D("0.0001")
    assert len(lv) < 3


# ------------------------------------------------ engine: no network
def test_ranking_and_allocation_make_no_request(eng, monkeypatch, capsys):
    e, v = eng
    monkeypatch.setattr(RWA, "RANK_ON", True)
    monkeypatch.setattr(RWA, "ALLOC_ON", True)

    def boom(*a, **k):
        raise AssertionError("network read")
    monkeypatch.setattr(e, "_reward_get", boom)
    monkeypatch.setattr(e, "reward_programs", boom)
    monkeypatch.setattr(v, "spec", boom, raising=False)
    monkeypatch.setattr(v, "gget", boom, raising=False)
    monkeypatch.setattr(v, "bbo", boom, raising=False)
    monkeypatch.setattr(v, "top_depth", boom, raising=False)
    # a fresh cached programme, book and spec for one candidate
    import time as _t
    e._prog["cand-a"] = (_t.monotonic(), {"periods": []})
    v.__dict__["_depth_md"] = {"cand-a": book(comp=5.0, depth=40)}
    v.__dict__["_depth_md_t"] = {"cand-a": _t.monotonic()}
    v.__dict__["_spec"] = {"cand-a": (_t.monotonic(),
                                      {"tick": D("0.01"), "min_qty": D(1)})}
    monkeypatch.setattr(M.Engine, "_event_live", lambda self, s: True)
    from src import pmus_sports_rewards as SR
    monkeypatch.setattr(SR, "paying_period", lambda *a, **k: dict(PER))
    scored = [(0, 0, "cand-b"), (0, 0, "cand-a")]
    out = e.rwadj_rank(scored)
    assert [r[2] for r in out] == ["cand-a", "cand-b"]
    assert logged(capsys, "REWARD_ADJ_RANK")
    e.rwadj_alloc()
    assert not logged(capsys, "reward_adj_rank_error")
    assert not logged(capsys, "reward_adj_alloc_error")


def test_stale_feed_keeps_the_existing_order(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(RWA, "RANK_ON", True)
    import time as _t
    e._prog["cand-a"] = (_t.monotonic() - 10 * M.REWARD_REFRESH_S,
                         {"periods": []})
    v.__dict__["_depth_md"] = {"cand-a": book()}
    v.__dict__["_depth_md_t"] = {"cand-a": _t.monotonic() - 1e5}
    scored = [(0, 0, "cand-b"), (0, 0, "cand-a")]
    assert e.rwadj_rank(scored) == scored
