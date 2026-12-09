"""PMUS_REWARD_ADJ_REDISTRIBUTE (src/pmus_reward_adjusted, DEVELOPMENT ONLY,
default OFF; a modifier of PMUS_REWARD_ADJ_RANK / _ALLOC): promotion on the
pooled account x UTC-day total and on the joint (trading edge + reward) EV;
allocation may INCREASE a confident market's ladder depth up to the
configured ladder N and its budget up to the existing per-market cap, never
above any cap. No network, no orders; every figure MODELLED."""
import random
from decimal import Decimal as D

from src import pmus_reward_adjusted as RWA
from src import pmus_rn1_replica as R
from tests.test_pmus_best_bid_20261130 import PROB, bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder, _levels
from tests.test_pmus_best_bid_acq_simple import WIDE_YES
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)
from tests.test_pmus_reward_adjusted import PER, book


def priced(slug, proj, group="account|2026-12-02", model=None, risk=0.01,
           cap=5.0, te=None, fpch=0.5, qty=10.0, levels=None, tick=0.01):
    """A market_row-shaped 'ok' row before the floor."""
    model = proj / 3.0 if model is None else model
    return {"slug": slug, "status": "ok", "group": group,
            "reward_model_usd_h": model, "projected_usd": proj,
            "risk_usd_h": risk, "capital_usd": cap,
            "trade_edge_usd_per_contract": te,
            "fills_per_contract_h": fpch, "qty": qty, "tick": tick,
            "levels": levels or {"YES": [], "NO": []}}


# ------------------------------------------------------------- defaults
def test_flag_default_off():
    import os
    if os.getenv("PMUS_REWARD_ADJ_REDISTRIBUTE") is None:
        assert RWA.REDIST_ON is False
    assert RWA.config()["redistribute"] is RWA.REDIST_ON


# -------------------------------------------- (a) pooled UTC-day floor
def test_promotion_via_utc_day_pooling():
    """Three same-day candidates, $0.40 each: alone none reaches $1 (the
    per-market test promotes nothing); pooled over 3 free slots they do."""
    def rows():
        return {s: priced(s, 0.40) for s in ("a", "b", "c")}
    alone = RWA.apply_floor(rows(), held=[])
    assert not any(r["floor_ok"] for r in alone.values())
    assert not any(RWA.promotable(r) for r in alone.values())
    pooled = RWA.pool_floor(rows(), held=[], slots=3)
    assert all(r["floor_ok"] for r in pooled.values())
    assert all(abs(r["pooled_usd"] - 1.2) < 1e-9 for r in pooled.values())
    assert all(RWA.promotable(r) for r in pooled.values())
    # one free slot: nothing to pool with -> the per-market answer
    one = RWA.pool_floor(rows(), held=[], slots=1)
    assert not any(r["floor_ok"] for r in one.values())


def test_pooling_counts_held_and_accrued_but_never_other_days():
    rows = {"h": priced("h", 0.30), "a": priced("a", 0.30),
            "x": priced("x", 0.90, group="account|2026-12-03")}
    RWA.pool_floor(rows, held=["h"], slots=1,
                   accrued={"account|2026-12-02": 0.45})
    assert rows["a"]["floor_ok"] is True            # 0.45 + 0.30 + 0.30
    assert rows["x"]["floor_ok"] is False           # its own day: 0.90
    # held rule unchanged (held + accrued only, 0.75): nothing speculative
    # (a not-yet-held candidate) raises a held market
    assert rows["h"]["floor_ok"] is False


def test_pooling_never_turns_a_paid_row_unpaid():
    rows = {"a": priced("a", 1.5), "b": priced("b", 0.1)}
    RWA.pool_floor(rows, held=[], slots=0)
    assert rows["a"]["floor_ok"] is True


# ----------------------------------------------------- (b) joint EV
def test_joint_ev_promotes_positive_edge_with_modest_reward():
    """Sub-floor reward (payable 0), risk 0.20/h, trading edge +0.05 per
    contract x 0.5 fills/contract-h x 10 = +0.25/h -> joint +0.05/h."""
    r = priced("t", 0.10, risk=0.20, te=0.05)
    rows = RWA.apply_floor({"t": r})
    assert rows["t"]["reward_payable_usd_h"] == 0.0
    assert RWA.promotable(rows["t"]) is False       # reward-only test
    RWA.joint(rows)
    assert abs(rows["t"]["trade_usd_h"] - 0.25) < 1e-9
    assert rows["t"]["joint_usd_h"] > 0
    assert RWA.promotable_joint(rows["t"]) is True
    scored = [(0, 0, "o"), (0, 0, "t")]
    out = RWA.rank_joint(scored, {"o": {"status": "stale_book"},
                                  "t": rows["t"]})
    assert [x[2] for x in out] == ["t", "o"]


def test_reward_never_licenses_a_negative_edge():
    r = priced("n", 50.0, model=20.0, risk=0.0, te=-0.01)
    rows = RWA.joint(RWA.apply_floor({"n": r}))
    assert rows["n"]["joint_usd_h"] > 0
    assert RWA.promotable_joint(rows["n"]) is False
    assert RWA.confident(rows["n"]) is False
    assert RWA.worse(rows["n"]) is True


def test_chase_refusal_blocks_only_reward_motivated_rows():
    r = RWA.joint(RWA.apply_floor({"a": priced("a", 2.0, risk=0.0)}))["a"]
    assert RWA.promotable_joint(r)
    assert not RWA.promotable_joint(dict(r, chase_ok=False))
    assert RWA.promotable_joint(dict(r, chase_ok=False,
                                     trade_edge_usd_per_contract=0.02))


def test_rank_joint_keeps_members_and_order_of_the_rest():
    rng = random.Random(3)
    for _ in range(200):
        scored = [(0, 0, "m%d" % i) for i in range(rng.randint(0, 7))]
        rows = {}
        for x in scored:
            if rng.random() < 0.7:
                rows[x[2]] = priced(x[2], rng.uniform(0, 3),
                                    risk=rng.uniform(0, 1),
                                    te=rng.choice([None, -0.1, 0.0, 0.1]))
        RWA.joint(RWA.pool_floor(rows, held=[], slots=rng.randint(0, 4)))
        out = RWA.rank_joint(scored, rows)
        assert sorted(map(id, out)) == sorted(map(id, scored))
        rest = [x for x in out if not RWA.promotable_joint(rows.get(x[2]))]
        assert rest == [x for x in scored if x in rest]


# ------------------------------------------- (c) redistribution: caps
def _adv_row(rng, n):
    lv = [{"k": k, "px": 0.5 - k * 0.01,
           "reward_model_usd_h": rng.choice([0.0, 1e9, -1e9,
                                             rng.uniform(-1, 1)]),
           "risk_usd_h": rng.choice([0.0, -1e9, 1e9, rng.uniform(0, 1)]),
           "capital_usd": 1.0} for k in range(1, rng.randint(0, 25))]
    return {"status": rng.choice(["ok", "ok", "ok", "stale_book"]),
            "joint_ev_per_capital_h": rng.choice(
                [rng.uniform(-1e9, 1e9), 0.0, 1e300, -1e300]),
            "joint_low_ev_per_capital_h": rng.choice(
                [rng.uniform(-1e9, 1e9), 0.0, 1e300]),
            "trade_edge_usd_per_contract": rng.choice(
                [None, -1.0, 0.0, 1.0, 1e9]),
            "chase_ok": rng.choice([None, True, False]),
            "payable_factor": rng.choice([None, 0.0, 1.0, 1e9]),
            "floor_ok": rng.choice([True, False]),
            "fills_per_contract_h": rng.choice([0.0, 1e9, 0.5]),
            "qty": rng.choice([0.0, 1e6, 5.0]), "tick": 0.01,
            "levels": {"YES": lv, "NO": lv}}


def test_redistribution_never_exceeds_any_cap_under_adversarial_inputs():
    rng = random.Random(11)
    for _ in range(1500):
        held = ["m%d" % i for i in range(rng.randint(1, 6))]
        rows = {s: _adv_row(rng, 0) for s in held}
        cap = D(str(rng.choice([0, 1, 12, 1000])))
        tot = D(str(rng.choice([0, 5, 12, 40, 10 ** 6])))
        com = {s: D(str(rng.choice([0, 1, 5, 12, 50, 10 ** 4])))
               for s in held}
        out = RWA.allocate_redistribute(held, rows, com, cap, tot)
        if any(rows[s]["status"] != "ok" for s in held):
            assert out is None                       # existing behaviour
            continue
        assert set(out) == set(held)
        free = max(D(0), tot - sum(com.values()))
        head = D(0)
        for s in held:
            assert D(0) <= out[s] <= cap
            if RWA.worse(rows[s]):
                assert out[s] <= com[s]              # no new spend
            head += max(D(0), out[s] - com[s])
        assert head <= free
        for s in held:
            for n_cur in range(0, 6):
                for n_max in range(0, 21):
                    k = RWA.level_count_joint(rows[s], "YES", n_cur, n_max)
                    assert 1 <= k <= max(1, n_max)
                    if not RWA.confident(rows[s]):
                        assert k == max(1, min(max(1, n_max), n_cur))


def test_redistribution_moves_free_spend_from_worse_to_better():
    rows = {"good": priced("good", 3.0, risk=0.0, te=0.02),
            "bad": priced("bad", 0.0, model=0.0, risk=0.3)}
    RWA.joint(RWA.apply_floor(rows, held=["good", "bad"]))
    com = {"good": D(2), "bad": D(2)}
    old = RWA.allocate(["bad", "good"], rows, com, D(12), D(16))
    new = RWA.allocate_redistribute(["bad", "good"], rows, com, D(12),
                                    D(16))
    assert new["good"] == D(12) and new["bad"] == D(2)
    assert sum(new.values()) <= D(16) + sum(com.values())
    assert old["good"] == D(12)


def test_confident_row_deepens_to_n_max_never_beyond():
    lv = [{"k": k, "px": 0.5 - k * 0.01, "reward_model_usd_h": 1.0,
           "risk_usd_h": 0.001, "capital_usd": 0.5} for k in range(1, 6)]
    r = priced("d", 5.0, risk=0.0, te=0.03,
               levels={"YES": lv, "NO": lv})
    RWA.joint(RWA.apply_floor({"d": r}))
    assert RWA.confident(r)
    assert RWA.level_count_joint(r, "YES", 1, 3) == 3
    assert RWA.level_count_joint(r, "YES", 1, 6) == 6
    assert RWA.level_count_joint(r, "YES", 1, 1) == 1
    # an unprofitable deeper level stops the walk
    lv2 = [dict(lv[0]), dict(lv[1], reward_model_usd_h=0.0,
                             risk_usd_h=5.0)] + lv[2:]
    r2 = dict(r, levels={"YES": lv2, "NO": lv2})
    assert RWA.level_count_joint(r2, "YES", 1, 6) == 2


# ---------------------------------------------- engine: flag off / stale
def _run(e, v, box, monkeypatch, n=3):
    _ladder(monkeypatch, v, n=n)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    return _levels(v)


THREE = {D("0.55"): D("0.20"), D("0.54"): D("0.20"), D("0.53"): D("0.20")}


def test_flag_off_never_reaches_the_redistribution_code(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(RWA, "REDIST_ON", False)
    monkeypatch.setattr(RWA, "ALLOC_ON", True)

    def boom(*a, **k):
        raise AssertionError("redistribution code reached")
    for name in ("rwadj_levels_redist", "rwadj_accrued"):
        monkeypatch.setattr(e, name, boom)
    for name in ("pool_floor", "joint", "rank_joint",
                 "allocate_redistribute", "level_count_joint"):
        monkeypatch.setattr(RWA, name, boom)
    assert _run(e, v, box, monkeypatch) == THREE


def test_redistribute_alone_is_inert(bb, monkeypatch):
    """A modifier: with RANK / ALLOC off the ladder is the flag-off one."""
    e, v, box = bb
    monkeypatch.setattr(RWA, "REDIST_ON", True)
    monkeypatch.setattr(RWA, "ALLOC_ON", False)
    monkeypatch.setattr(RWA, "RANK_ON", False)

    def boom(*a, **k):
        raise AssertionError("reward-adjusted code reached")
    for name in ("rwadj_alloc", "rwadj_levels_redist", "rwadj_rank"):
        monkeypatch.setattr(e, name, boom)
    assert _run(e, v, box, monkeypatch) == THREE


def test_stale_inputs_keep_the_current_behaviour(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(RWA, "REDIST_ON", True)
    monkeypatch.setattr(RWA, "ALLOC_ON", True)
    monkeypatch.setattr(e, "rwadj_alloc", lambda: {
        "t": 0, "budgets": None, "rows": {SLUG: {"status": "stale_book"}}})
    # the existing reduce-only depth answer is kept exactly
    monkeypatch.setattr(RWA, "level_count", lambda r, s, n: min(n, 2))
    assert _run(e, v, box, monkeypatch) == {D("0.55"): D("0.20"),
                                            D("0.54"): D("0.20")}
    assert e.rwadj_budget(SLUG) == R.PER_MARKET_USD


def test_no_inputs_at_all_is_the_current_behaviour(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(RWA, "REDIST_ON", True)
    monkeypatch.setattr(RWA, "ALLOC_ON", True)
    assert _run(e, v, box, monkeypatch) == THREE
    assert e.rwadj_alloc()["budgets"] is None
    assert e.rwadj_accrued() == {}


def _confident_row():
    lv = [{"k": k, "px": 0.55 - k * 0.01, "reward_model_usd_h": 1.0,
           "risk_usd_h": 0.0, "capital_usd": 0.1} for k in range(1, 20)]
    r = priced(SLUG, 5.0, risk=0.0, te=0.05,
               levels={"YES": lv, "NO": lv})
    RWA.joint(RWA.apply_floor({SLUG: r}))
    assert RWA.confident(r)
    return r


def test_confident_market_regains_depth_up_to_the_configured_ladder(
        bb, monkeypatch):
    """The reduce-only rule says 1 level; redistribution with a confident
    joint EV restores the configured N = 3 -- and never more, even when
    the module (adversarially) answers 99 and the budget is huge."""
    e, v, box = bb
    monkeypatch.setattr(RWA, "REDIST_ON", True)
    monkeypatch.setattr(RWA, "ALLOC_ON", True)
    monkeypatch.setattr(RWA, "level_count", lambda r, s, n: 1)
    monkeypatch.setattr(e, "rwadj_alloc", lambda: {
        "t": 0, "budgets": {SLUG: D("100000")},
        "rows": {SLUG: _confident_row()}})
    assert _run(e, v, box, monkeypatch) == THREE
    monkeypatch.setattr(RWA, "level_count_joint", lambda *a, **k: 99)
    e2_levels = e.rwadj_levels_redist(SLUG, "YES", 1, 3)
    assert e2_levels == 3
    assert e.rwadj_budget(SLUG) == R.PER_MARKET_USD


def test_deeper_levels_still_bound_by_the_per_market_cap(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(RWA, "REDIST_ON", True)
    monkeypatch.setattr(RWA, "ALLOC_ON", True)
    monkeypatch.setattr(RWA, "level_count", lambda r, s, n: 1)
    monkeypatch.setattr(e, "rwadj_alloc", lambda: {
        "t": 0, "budgets": {SLUG: D("0.12")},
        "rows": {SLUG: _confident_row()}})
    lv = _run(e, v, box, monkeypatch)
    assert sum(p * q for p, q in lv.items()) <= D("0.12") + D("0.0001")
    assert len(lv) < 3


def test_rank_with_redistribution_makes_no_request(eng, monkeypatch,
                                                   capsys):
    e, v = eng
    monkeypatch.setattr(RWA, "RANK_ON", True)
    monkeypatch.setattr(RWA, "ALLOC_ON", True)
    monkeypatch.setattr(RWA, "REDIST_ON", True)

    def boom(*a, **k):
        raise AssertionError("network read")
    monkeypatch.setattr(e, "_reward_get", boom)
    monkeypatch.setattr(e, "reward_programs", boom)
    monkeypatch.setattr(v, "spec", boom, raising=False)
    monkeypatch.setattr(v, "gget", boom, raising=False)
    monkeypatch.setattr(v, "bbo", boom, raising=False)
    import time as _t
    from src import pmus_sports_two_sided as M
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
    assert sorted(r[2] for r in out) == ["cand-a", "cand-b"]
    e.rwadj_alloc()
    assert not logged(capsys, "reward_adj_rank_error")
    assert not logged(capsys, "reward_adj_alloc_error")
