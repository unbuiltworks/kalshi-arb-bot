"""PMUS_L5_BRAIN_CANDIDATES (issue #251, 1 Dec 2026; default OFF).

The acting brain could only drop or shrink the additions the ladder's
greedy pass admitted. With the flag it chooses among every price within the
configured depths that passes the SAME admission on its own, at any size up
to the engine's own, on either side; the joint rules and every cap are
checked on the whole plan. Each end-to-end test runs the REAL engine
(select -> step_market -> best-bid ladder -> place -> final_gate;
tests/l5_alloc_world.py). No network, no orders, no money."""
import json
from decimal import Decimal as D

from src import pmus_rn1_adaptive_size as AS
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests import l5_alloc_world as W

ATP = "aec-atp-ccc-ddd-2026-12-01"
BOOK = (D("0.48"), D("0.50"))
T = D("0.01")


def _kinds(out, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def _world(monkeypatch, tmp_path, cand, fair="0.52", levels=(0, 1, 2, 3),
           depths=(0, 1, 2), flags=("brain", "act"), half="0"):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {ATP: BOOK}, {ATP: fair},
                          flags=flags)
    w["fairs"][ATP] = W.prob(fair, half)
    M.RN1_PHASE[ATP] = "live"
    monkeypatch.setattr(M, "BEST_BID_LEVELS", tuple(levels))
    monkeypatch.setattr(M, "L5_BRAIN_CANDIDATES", bool(cand))
    monkeypatch.setattr(M, "L5_BRAIN_CANDIDATE_DEPTHS", tuple(depths))
    return e, v, cl, w


def _admit_ok(w, side, px):
    return M.Engine.best_bid_admit(w["fairs"][ATP], side, D(px), 0)["ok"]


# ------------------------------------------------------------ pure helpers
def test_universe_keeps_the_engine_additions_first_and_is_bounded():
    seed = [("YES", D("0.48"), D(2))]
    u = AS.candidate_universe(
        ("YES", "NO"), {"YES": D("0.48"), "NO": D("0.50")}, T, (0, 1, 2, 3),
        {"YES": [D("0.47")], "NO": []}, lambda s, p: True, lambda s, p: 2,
        seed=seed)
    assert u[0] == seed[0] and len(u) <= 8
    assert ("YES", D("0.47"), D(2)) not in u           # already resting
    assert len({(s, p) for s, p, _q in u}) == len(u)   # no level twice
    many = AS.candidate_universe(
        ("YES", "NO"), {"YES": D("0.48"), "NO": D("0.50")}, T, range(20),
        {}, lambda s, p: True, lambda s, p: 2)
    assert len(many) == 8


def test_universe_leaves_out_anything_not_admitted_or_too_small():
    touch = {"YES": D("0.48"), "NO": D("0.50")}
    assert AS.candidate_universe(("YES", "NO"), touch, T, (0, 1), {},
                                 lambda s, p: False, lambda s, p: 2) == []
    assert AS.candidate_universe(("YES", "NO"), touch, T, (0, 1), {},
                                 lambda s, p: True, lambda s, p: 0) == []
    # a truthy non-True answer, an error, or a bad size is not an admission
    assert AS.candidate_universe(("YES",), touch, T, (0,), {},
                                 lambda s, p: "yes", lambda s, p: 2) == []

    def boom(s, p):
        raise RuntimeError("x")
    assert AS.candidate_universe(("YES",), touch, T, (0,), {}, boom,
                                 lambda s, p: 2) == []
    assert AS.candidate_universe(("YES",), touch, T, (0,), {},
                                 lambda s, p: True,
                                 lambda s, p: float("nan")) == []
    assert AS.candidate_universe(("XX",), {"XX": D("0.5")}, T, (0,), {},
                                 lambda s, p: True, lambda s, p: 2) == []
    # a price outside (0, 1) is never offered
    assert AS.candidate_universe(("YES",), {"YES": D("0.01")}, T, (0, 1, 2),
                                 {}, lambda s, p: True, lambda s, p: 1
                                 ) == [("YES", D("0.01"), D(1))]


def test_joint_rules_levels_per_side_and_pair_cap_both_ways():
    free = {"YES": 1, "NO": 1}
    ok = AS.candidate_joint_ok
    assert ok([("YES", "0.47", 1), ("NO", "0.50", 1)], {}, "0.97", free)
    assert not ok([("YES", "0.48", 1), ("NO", "0.50", 1)], {}, "0.97", free)
    # two new levels on a side with room for one
    assert not ok([("YES", "0.47", 1), ("YES", "0.46", 1)], {}, "0.97", free)
    # the other side's resting bid and held average count as partners
    assert not ok([("YES", "0.48", 1)], {"YES": [D("0.50")]}, "0.97", free)
    assert ok([("YES", "0.47", 1)], {"YES": [D("0.50")]}, "0.97", free)
    assert ok([], {}, "0.97", free)                       # no action
    assert not ok([("YES", "x", 1)], {}, "0.97", free)    # doubt = no
    assert not ok([("YES", "0.4", 1)], {}, "0.97", {})


# ------------------------------------------------------------ default off
def test_flag_off_is_exactly_the_engine_ladder(monkeypatch, tmp_path,
                                               capsys):
    import os
    import subprocess
    import sys
    env = {k: v_ for k, v_ in os.environ.items()
           if k != "PMUS_L5_BRAIN_CANDIDATES"}
    assert subprocess.run(
        [sys.executable, "-c", "import src.pmus_sports_two_sided as M;"
         "print(M.L5_BRAIN_CANDIDATES)"], env=env, capture_output=True,
        text=True).stdout.strip() == "False"            # module default
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=False)
    W.tick(e, v, cl, 2)
    assert [x[2] for x in W.resting(v, ATP)] == ["0.45", "0.46", "0.47",
                                                 "0.48"]
    out = capsys.readouterr().out
    assert all("candidates" not in (d.get("act") or {})
               for d in _kinds(out, "L5_BRAIN_DECISION"))
    assert "L5_BRAIN_CANDIDATES" not in out


def test_same_orders_when_the_engine_set_is_already_the_best(monkeypatch,
                                                             tmp_path):
    """Flag on, a calm market whose whole ladder is admitted: the stream of
    orders and cancels is identical to the flag off."""
    def run(cand, sub):
        p = tmp_path / sub
        p.mkdir()
        e, v, cl, w = _world(monkeypatch, p, cand=cand)
        W.tick(e, v, cl, 3)
        o, c = W.stream(v)
        return [x[1:] for x in o], len(c)
    assert run(False, "off") == run(True, "on")


def test_needs_act_and_scope_plan(monkeypatch, tmp_path):
    # brain observing only: the flag does nothing
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,), flags=("brain",))
    W.tick(e, v, cl, 2)
    assert W.resting(v, ATP) == []
    cfg = M.l5_brain_config()
    assert cfg["candidates"]["on"] is False
    assert any("PMUS_L5_BRAIN_CANDIDATES" in x for x in cfg["warnings"])


def test_scope_without_plan_ignores_the_flag(monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,))
    monkeypatch.setattr(M, "L5_BRAIN_ACT_SCOPE", frozenset({"cancel"}))
    W.tick(e, v, cl, 2)
    assert W.resting(v, ATP) == []


# ------------------------------------------------- an alternative price
def test_a_deeper_price_is_chosen_when_the_touch_is_not_admitted(
        monkeypatch, tmp_path, capsys):
    """Engine quotes the touch only (level 0). At fair 0.495 the touch
    (0.48) fails the admission and 0.47 / 0.46 pass it. Flag off: nothing.
    Flag on: one bid behind the touch, through place()."""
    off = tmp_path / "off"
    off.mkdir()
    e, v, cl, w = _world(monkeypatch, off, cand=False, fair="0.495",
                         levels=(0,))
    assert not _admit_ok(w, "YES", "0.48") and _admit_ok(w, "YES", "0.47")
    W.tick(e, v, cl, 2)
    assert W.resting(v, ATP) == []
    on = tmp_path / "on"
    on.mkdir()
    e, v, cl, w = _world(monkeypatch, on, cand=True, fair="0.495",
                         levels=(0,))
    capsys.readouterr()
    W.tick(e, v, cl, 2)
    rest = W.resting(v, ATP)
    # ONE level a side, as configured; neither at its (refused) touch
    assert sorted(x[1] for x in rest) == ["NO", "YES"]
    for _slug, side, px, qty in rest:
        assert D(px) < {"YES": D("0.48"), "NO": D("0.50")}[side]
        assert _admit_ok(w, side, px)           # the same admission
        assert D(qty) <= M.BEST_BID_MAX_QTY     # the same size limit
    ys = [D(x[2]) for x in rest if x[1] == "YES"][0]
    ns = [D(x[2]) for x in rest if x[1] == "NO"][0]
    assert ys + ns <= R.PAIR_CAP                # the same pair cap
    dec = [d for d in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
           if (d.get("act") or {}).get("candidates")][0]
    c = dec["act"]["candidates"]
    assert c["engine_additions"] == []
    assert sorted(x[0] for x in c["beyond_engine"]) == ["NO", "YES"]
    # the orders really went through place(): they are in the book
    o = [x for x in e.b.m(ATP)["orders"].values() if x.get("open")]
    assert len(o) == 2 and all(x["stage"] == "rn1_open" for x in o)


def test_nothing_is_offered_when_no_price_passes_admission(monkeypatch,
                                                           tmp_path):
    # depths (0,): only the touches, and both fail the admission
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,), depths=(0,))
    assert not _admit_ok(w, "YES", "0.48") and not _admit_ok(w, "NO", "0.50")
    W.tick(e, v, cl, 3)
    assert W.resting(v, ATP) == []              # no action is a valid plan


def test_depths_bound_the_alternatives(monkeypatch, tmp_path):
    """At fair 0.485 the first YES price that passes is 0.46 (two ticks
    back): with depths (0, 1) it is out of reach, so no YES bid is sent.
    NO passes one tick back and is sent there."""
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.485",
                         levels=(0,), depths=(0, 1))
    assert not _admit_ok(w, "YES", "0.47") and _admit_ok(w, "YES", "0.46")
    W.tick(e, v, cl, 2)
    assert [(x[1], x[2]) for x in W.resting(v, ATP)] == [("NO", "0.49")]


# ------------------------------------------------- hard limits unchanged
def test_submission_lock_still_blocks_every_candidate(monkeypatch,
                                                      tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,))
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    W.tick(e, v, cl, 3)
    assert v.orders == {}


def test_final_gate_refusal_blocks_a_candidate(monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,))
    seen = []
    real = e.final_gate

    def gate(*a, **k):
        seen.append(a)
        return "test_refusal"
    monkeypatch.setattr(e, "final_gate", gate)
    W.tick(e, v, cl, 2)
    assert seen and v.orders == {}              # asked, refused, not sent
    del real


def test_caps_hold_on_the_whole_plan(monkeypatch, tmp_path):
    """A residual cap that fits one contract: whatever the brain picks from
    the wider set, the committed exposure stays inside every cap."""
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.52")
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("0.50"))
    W.tick(e, v, cl, 3)
    mk = e.b.m(ATP)
    rest = [(o["side"], D(str(o["px"])), D(str(o["qty"])), False)
            for o in mk["orders"].values() if o.get("open")]
    c = R.committed(mk["pos"], mk["cost"], rest)
    assert rest and c["unmatched"] <= R.RESIDUAL_CAP_USD
    assert c["spend"] <= R.PER_MARKET_USD


def test_pair_cap_holds_between_the_two_sides(monkeypatch, tmp_path):
    """Both sides admissible on their own (fair interval 0.46-0.56); the
    touches sum to 0.98 > the 0.97 pair cap. No two resting bids of
    opposite sides may ever exceed the cap."""
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.51",
                         half="0.05")
    W.tick(e, v, cl, 3)
    rest = W.resting(v, ATP)
    ys = [D(x[2]) for x in rest if x[1] == "YES"]
    ns = [D(x[2]) for x in rest if x[1] == "NO"]
    assert all(y + n <= R.PAIR_CAP for y in ys for n in ns)
    assert len(ys) <= len(M.BEST_BID_LEVELS)
    assert len(ns) <= len(M.BEST_BID_LEVELS)


def test_safety_block_on_a_side_offers_nothing_there(monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,))
    W.tick(e, v, cl, 1)
    mk = e.b.m(ATP)
    touch = {"YES": D("0.48"), "NO": D("0.50")}
    cross = {"YES": D("0.50"), "NO": D("0.52")}
    cu = e._l5_candidates(ATP, mk, {"min_qty": 1}, T, w["fairs"][ATP],
                          {"YES": "test_block", "NO": None}, touch, cross,
                          (0,), {"YES": [], "NO": []}, [], [], (), None)
    assert all(s != "YES" for s, _p, _q in cu["universe"])
    assert cu["admit"]("YES", D("0.47")) is False


# ------------------------------------------------- queue position kept
def test_a_resting_order_is_never_moved_or_duplicated(monkeypatch,
                                                      tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,))
    W.tick(e, v, cl, 2)
    first = [(oid, str(o["px"])) for oid, o in v.orders.items() if o["open"]]
    assert len(first) == 2
    W.tick(e, v, cl, 6)                         # same book, same fair
    now = [(oid, str(o["px"])) for oid, o in v.orders.items() if o["open"]]
    assert now == first and v.cancels == []     # same order ids, no cancel
    assert len(v.orders) == 2                   # nothing else was sent


# ------------------------------------------------- fail safe
def test_an_invalid_plan_is_refused_and_the_engine_set_stands(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,))

    def bad(*a, **k):
        # a price that was never offered, and one that fails admission
        return {"plan": [("YES", D("0.40"), D(2)), ("YES", D("0.48"), D(2))],
                "why": "forged"}
    monkeypatch.setattr(e, "l5_brain_act", bad)
    W.tick(e, v, cl, 2)
    assert v.orders == {}                       # engine set here is empty
    q = _kinds(capsys.readouterr().out, "BEST_BID_QUOTE")
    assert any((x.get("why") or {}).get("brain") ==
               "candidates_invalid_refused_kept_engine" for x in q)


def test_validation_rejects_each_kind_of_bad_plan(monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,))
    W.tick(e, v, cl, 1)
    mk = e.b.m(ATP)
    for o in mk["orders"].values():
        o["open"] = False
    touch = {"YES": D("0.48"), "NO": D("0.50")}
    cross = {"YES": D("0.50"), "NO": D("0.52")}
    cu = e._l5_candidates(ATP, mk, {"min_qty": 1}, T, w["fairs"][ATP],
                          {"YES": None, "NO": None}, touch, cross, (0,),
                          {"YES": [], "NO": []}, [], [], (), None)
    ox = {"spend": D(0), "unmatched": D(0)}
    ok = lambda pl: e._l5_candidates_valid(mk, {"min_qty": 1}, cu, pl, [],
                                           ox)                 # noqa: E731
    good = [("YES", D("0.47"), D(2))]
    assert good[0] in cu["universe"] and ok(good) and ok([])
    assert not ok([("YES", D("0.40"), D(2))])          # never offered
    assert not ok([("YES", D("0.47"), D(3))])          # above the size
    assert not ok([("YES", D("0.47"), D(1)),
                   ("YES", D("0.46"), D(1))])          # two levels, room 1
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("0.10"))
    assert not ok(good)                                 # outside a cap
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("10"))
    assert ok(good)
    monkeypatch.setattr(M, "BEST_BID_MIN_EDGE_USD", D("0.05"))
    assert not ok(good)                                 # admission re-run


def test_an_error_building_the_set_is_the_flag_off_behaviour(monkeypatch,
                                                            tmp_path,
                                                            capsys):
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True)

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(AS, "candidate_universe", boom)
    W.tick(e, v, cl, 2)
    assert [x[2] for x in W.resting(v, ATP)] == ["0.45", "0.46", "0.47",
                                                 "0.48"]
    assert "L5_BRAIN_CANDIDATES_ERROR" in capsys.readouterr().out


def test_a_brain_error_sends_the_engine_additions_not_the_whole_set(
        monkeypatch, tmp_path):
    """l5_brain_act's own failure path returns its fallback: with the flag
    that is the engine's additions, never every offered candidate."""
    e, v, cl, w = _world(monkeypatch, tmp_path, cand=True, fair="0.495",
                         levels=(0,))

    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(e, "l5_brain_fill_rate", boom)
    W.tick(e, v, cl, 2)
    assert v.orders == {}                       # engine added nothing here
