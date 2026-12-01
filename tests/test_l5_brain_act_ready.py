"""dev/l5-brain-integrated (30 Nov, "ready to act"): the gaps closed before
a first live activation, each on the REAL engine (select -> step_market ->
best-bid ladder -> place -> final_gate; tests/l5_alloc_world.py):

  a. replace / resize of a resting order as ONE action (cancel read back,
     then the replacement; never both resting; nothing after a raced fill)
  b. one-sided inventory: COMPLETE / HOLD / ADD chosen on marginal
     economics (none forced), and the pairing bid of a market left to
     settle (no slot, pair cap, every gate)
  c. sweep risk in the brain's score (fewer / deeper levels in a jumpy
     market; admission unchanged)
  d. PMUS_L5_BRAIN_ACT_SCOPE
  e. observe-select: bounded public reads, no signed request
  f. measured request price

No network, no orders, no money."""
import json
from decimal import Decimal as D

import pytest

from src import pmus_rn1_adaptive_size as AS
from src import pmus_sports_two_sided as M
from tests import l5_alloc_world as W

ATP = "aec-atp-ccc-ddd-2026-11-30"
WTA = "aec-wta-eee-fff-2026-11-30"
TT = "aec-setkamecz-aaa-bbb-2026-11-30"
NBA = "aec-nba-ggg-hhh-2026-11-30"
BOOK = (D("0.48"), D("0.50"))
WIDE = (D("0.44"), D("0.50"))
ALL = ("brain", "act", "alloc")


def _kinds(out, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def _jumpy(e, cl, slug, sizes=(3, 3, 3, 3), obs_s=600.0):
    """The market was observed for `obs_s` and jumped `sizes` ticks."""
    t = cl.t - obs_s
    e.l5_brain_jump_note(slug, None, t)
    while t < cl.t:
        t += 10.0
        e.l5_brain_jump_note(slug, None, t)
    for j in sizes:
        e.l5_brain_jump_note(slug, j, cl.t)


def _world(monkeypatch, tmp_path, flags, fair="0.52", book=BOOK, half="0"):
    """One ATP market; YES edges 0.04 .. 0.07 over the four levels (the
    admission needs 0.02), NO not admissible."""
    e, v, cl, w = W.build(monkeypatch, tmp_path, {ATP: book}, {ATP: fair},
                          flags=flags)
    w["fairs"][ATP] = W.prob(fair, half)
    M.RN1_PHASE[ATP] = "live"
    return e, v, cl, w


# ------------------------------------------------------------ (c) sweep
def test_c_sweep_cost_is_pure_bounded_and_zero_without_jumps():
    calm = AS.sweep_adverse(0, 0.01, 0.1, 0.0, [], 0.01)
    assert calm["as_usd"] == 0.01 and calm["share"] == 0.0
    j = [AS.sweep_adverse(k, 0.01, 0.1 * 0.5 ** k, 60.0, [3, 3, 4, 2],
                          0.01, prior_ticks=2) for k in range(4)]
    assert all(x["as_usd"] > 0.02 for x in j[:3])
    # a jump that reaches a deeper level is a bigger jump
    assert j[3]["jump_ticks"] > j[0]["jump_ticks"]
    assert j[3]["p_reach"] < j[0]["p_reach"]
    # more levels of one side in the same event -> a dearer event
    one = AS.sweep_adverse(1, 0.01, 0.05, 60.0, [3, 3], 0.01, n_side=1,
                           level_k=0.25)["as_usd"]
    four = AS.sweep_adverse(1, 0.01, 0.05, 60.0, [3, 3], 0.01, n_side=4,
                            level_k=0.25)["as_usd"]
    assert four > one
    # never below the level's own cost, never above the bound, never NaN
    for bad in (float("nan"), float("inf"), -5, None, "x"):
        r = AS.sweep_adverse(0, 0.01, bad, bad, [bad, 3], bad)
        assert r["as_usd"] == 0.01
    assert AS.sweep_adverse(0, 0.01, 0.0, 1e9, [99] * 9, 0.01,
                            max_usd=0.15)["as_usd"] == 0.15


def test_c_calm_market_gets_the_whole_admitted_ladder(monkeypatch,
                                                      tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"))
    W.tick(e, v, cl, 2)
    assert [x[2] for x in W.resting(v, ATP)] == ["0.45", "0.46", "0.47",
                                                 "0.48"]


def test_c_jumpy_market_gets_fewer_deeper_levels_admission_unchanged(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"))
    _jumpy(e, cl, ATP, sizes=(4, 4, 5, 4, 5, 4))
    W.tick(e, v, cl, 2)
    out = capsys.readouterr().out
    rest = [x[2] for x in W.resting(v, ATP)]
    assert rest and len(rest) < 4            # fewer levels
    assert "0.48" not in rest                # and not the touch
    assert max(rest) < "0.48"
    dec = [d for d in _kinds(out, "L5_BRAIN_DECISION") if d["admitted"]][0]
    # the ladder ADMITTED all four: no new gate, the brain chose a sub-plan
    assert len(dec["admitted"]) == 4
    assert dec["act"]["sweep"]["rate_h"] > 0
    assert all(p["sweep_as_usd"] >= float(p["as_usd"])
               for p in dec["act"]["per_level"])
    # no admission reads the jump record
    assert M.Engine.best_bid_admit(w["fairs"][ATP], "YES", D("0.48"),
                                   0)["ok"] is True


def test_c_sweep_is_shadow_only_without_act_and_off_with_its_flag(
        monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain",))
    _jumpy(e, cl, ATP, sizes=(4, 4, 5, 4, 5, 4))
    W.tick(e, v, cl, 2)
    # brain only: the configured ladder (D) is sent whatever the score says
    assert len(W.resting(v, ATP)) == 4
    e2, v2, cl2, w2 = _world(monkeypatch, tmp_path / "b", ("brain", "act"))
    monkeypatch.setattr(M, "L5_BRAIN_SWEEP", False)
    _jumpy(e2, cl2, ATP, sizes=(4, 4, 5, 4, 5, 4))
    W.tick(e2, v2, cl2, 2)
    assert len(W.resting(v2, ATP)) == 4


def test_c_jump_record_comes_from_the_engines_own_jump_pause(
        monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain",))
    W.tick(e, v, cl, 2)
    prev = {"bid": "0.4800", "ask": "0.5000"}
    new = {"bid": "0.4400", "ask": "0.4600"}
    e.react(ATP, [(prev, new, cl.t)])
    rec = e.b.d["l5_brain"]["jumps"]["mk"][ATP]
    assert rec["n"] == 1.0 and rec["sz"] == [4]
    assert e.b.d["l5_brain"]["jumps"]["sp"]["atp|live"]["sz"] == [4]


def test_c_no_jump_record_with_the_flag_off(monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ())
    W.tick(e, v, cl, 2)
    e.react(ATP, [({"bid": "0.4800", "ask": "0.5000"},
                   {"bid": "0.4400", "ask": "0.4600"}, cl.t)])
    assert "l5_brain" not in e.b.d


# ------------------------------------------------------------ (d) scope
def test_d_scope_parser_fails_closed():
    assert AS.parse_act_scope(None) == frozenset(AS.ACT_SCOPES)
    assert AS.parse_act_scope("") == frozenset(AS.ACT_SCOPES)
    assert AS.parse_act_scope("alloc , PLAN") == {"alloc", "plan"}
    assert AS.parse_act_scope("everything") == frozenset()     # a typo
    src = open(M.__file__).read()
    assert '_parse_act_scope(os.getenv("PMUS_L5_BRAIN_ACT_SCOPE"))' in src


@pytest.mark.parametrize("scope", [frozenset(), frozenset({"alloc"}),
                                   frozenset({"release", "alloc"})])
def test_d_scope_without_plan_sends_exactly_the_configured_ladder(
        monkeypatch, tmp_path, scope):
    """Allocation-only (or an empty / mistyped scope): the order and
    cancel stream of the ladder is the brain-only one."""
    e0, v0, cl0, w0 = _world(monkeypatch, tmp_path / "a", ("brain",))
    _jumpy(e0, cl0, ATP, sizes=(4, 4, 5, 4, 5, 4))
    W.tick(e0, v0, cl0, 4)
    e1, v1, cl1, w1 = _world(monkeypatch, tmp_path / "b", ALL)
    monkeypatch.setattr(M, "L5_BRAIN_ACT_SCOPE", scope)
    _jumpy(e1, cl1, ATP, sizes=(4, 4, 5, 4, 5, 4))
    W.tick(e1, v1, cl1, 4)
    assert W.stream(v0) == W.stream(v1)
    assert M.l5_act("plan") is False and M.l5_act("cancel") is False


def test_d_default_scope_is_everything_and_act_off_is_nothing(monkeypatch):
    monkeypatch.setattr(M, "L5_BRAIN_ACT", True)
    assert all(M.l5_act(s) for s in AS.ACT_SCOPES)
    monkeypatch.setattr(M, "L5_BRAIN_ACT", False)
    assert not any(M.l5_act(s) for s in AS.ACT_SCOPES)


def test_d_alloc_only_scope_still_switches_a_slot(monkeypatch, tmp_path,
                                                  capsys):
    from tests import test_l5_brain_allocation as TA
    monkeypatch.setattr(M, "L5_BRAIN_ACT_SCOPE", frozenset({"alloc"}))
    TA._scenario_a(monkeypatch, tmp_path, ALL)
    sw = _kinds(capsys.readouterr().out, "L5_BRAIN_ALLOC_SWITCH")
    assert len(sw) == 1
    capsys.readouterr()
    monkeypatch.setattr(M, "L5_BRAIN_ACT_SCOPE", frozenset({"plan"}))
    TA._scenario_a(monkeypatch, tmp_path / "b", ALL)
    assert _kinds(capsys.readouterr().out, "L5_BRAIN_ALLOC_SWITCH") == []


# ---------------------------------------------------------- (a) replace
def _learned_cost(e, usd="0.02", n=50.0, key="atp|live"):
    for k in (key, key + "|L0", key + "|L1", key + "|L2", key + "|L3"):
        e.l5_brain_store()["as"][k] = {"n": n, "mean": float(usd),
                                       "est": float(usd), "n_cur": n,
                                       "raw": n, "raw_old": 0, "t": 1.0}


def test_a_resize_is_one_action_cancel_read_back_then_place(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"))
    W.tick(e, v, cl, 2)
    assert {x[3] for x in W.resting(v, ATP)} == {"2"}
    seq = []
    orig_place, orig_cancel = v.place, v.cancel

    def place(slug, side, px, qty, stage, **kw):
        # at the moment a replacement is sent, the order it replaces is
        # already closed at the venue: never both resting
        seq.append(("place", str(px), str(qty), sorted(
            (str(o["px"]), str(o["qty"])) for o in v.orders.values()
            if o["open"])))
        return orig_place(slug, side, px, qty, stage, **kw)

    def cancel(oid):
        seq.append(("cancel", str(v.orders[oid]["px"])))
        return orig_cancel(oid)
    monkeypatch.setattr(v, "place", place)
    monkeypatch.setattr(v, "cancel", cancel)
    # the brain LEARNS a cost above the allowance: the policy reduces to
    # one contract per level behind the touch
    _learned_cost(e, "0.02")
    capsys.readouterr()
    W.tick(e, v, cl, 1)
    out = capsys.readouterr().out
    rp = _kinds(out, "L5_BRAIN_REPLACE")
    assert len(rp) == 1 and rp[0]["one_action"] is True
    assert {c["reason"] for c in rp[0]["cancelled"]} == {"brain:resize"}
    cancelled = {c["px"] for c in rp[0]["cancelled"]}
    assert cancelled and {p["qty"] for p in rp[0]["placed"]} == {"1"}
    # every cancel of the pass comes before every placement of the pass
    kinds = [s[0] for s in seq]
    assert kinds.index("place") > max(i for i, k in enumerate(kinds)
                                      if k == "cancel")
    for s in seq:
        if s[0] == "place":
            # the level being placed is free, and no 2-lot of a replaced
            # level is still open
            assert s[1] not in [p_ for p_, _q in s[3]]
            assert not [1 for p_, q_ in s[3] if q_ == "2" and
                        D(p_) in {D(c) for c in cancelled}]
    # accounting: no level twice, nothing above the worst case of before
    rest = W.resting(v, ATP)
    assert len({x[2] for x in rest}) == len(rest)
    assert sum(D(x[2]) * D(x[3]) for x in rest) <= D("3.72")
    cc = [c for c in _kinds(out, "BEST_BID_CANCEL")]
    assert {c["cancel_class"] for c in cc} == {"discretionary"}


def test_a_nothing_is_placed_when_a_fill_races_the_cancel(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"))
    W.tick(e, v, cl, 2)
    n0 = len(v.orders)
    orig_cancel = v.cancel

    def cancel(oid):
        o = v.orders[oid]
        if str(o["px"]) == "0.47" and o["open"]:
            o["filled"] = o["qty"]           # the venue filled it first
            o["open"] = False
            return False
        return orig_cancel(oid)
    monkeypatch.setattr(v, "cancel", cancel)
    _learned_cost(e, "0.02")
    capsys.readouterr()
    W.tick(e, v, cl, 1)
    out = capsys.readouterr().out
    # the fill is booked and NOTHING was placed in that pass
    assert e.b.m(ATP)["pos"]["YES"] == "2"
    assert len(v.orders) == n0
    assert _kinds(out, "L5_BRAIN_REPLACE") == []


def test_a_a_reserved_submission_blocks_its_level(monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"))
    # an in-flight / uncertain submission at 0.47: the level is occupied
    e.reserve_order(ATP, "YES", D("0.47"), D("2"), "rn1_open")
    W.tick(e, v, cl, 2)
    assert "0.47" not in [x[2] for x in W.resting(v, ATP)]
    assert len(W.resting(v, ATP)) == 3


def test_a_sweep_risk_cancel_is_discretionary_and_mandatory_comes_first(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"))
    W.tick(e, v, cl, 2)
    assert len(W.resting(v, ATP)) == 4
    _jumpy(e, cl, ATP, sizes=(6, 6, 7, 6, 7, 6))
    capsys.readouterr()
    W.tick(e, v, cl, 1)
    cc = _kinds(capsys.readouterr().out, "BEST_BID_CANCEL")
    assert cc and {c["reason"] for c in cc} == {"brain:sweep_risk"}
    assert {c["cancel_class"] for c in cc} == {"discretionary"}
    # a mandatory reason is never replaced by the brain's
    w["fairs"][ATP] = None
    W.tick(e, v, cl, 1)
    cc = _kinds(capsys.readouterr().out, "BEST_BID_CANCEL")
    assert all(c["reason"] == "safety:bb_no_fair" for c in cc)
    assert W.resting(v, ATP) == []


# -------------------------------------------------------- (b) inventory
def test_b_inventory_action_is_pure_and_none_is_forced():
    base = {"unpaired_qty": 2, "avg_cost": 0.45, "fair_c_held": 0.47,
            "risk_rate": 0.006, "req_cost_per_order": 0.0,
            "pair_cap": 0.97}
    lv = lambda px, edge, a=0.01: {"qty": 2, "px": px, "fill": 0.3,   # noqa
                                   "edge": edge, "as": a}
    c = AS.inventory_action(dict(base, complete=[lv(0.50, 0.03)],
                                 add=[lv(0.44, 0.03)]))
    assert c["action"] == "complete"         # same edge: pairing retires risk
    a = AS.inventory_action(dict(base, complete=[lv(0.50, 0.02)],
                                 add=[lv(0.44, 0.05)]))
    assert a["action"] == "add"
    h = AS.inventory_action(dict(base, complete=[lv(0.50, 0.02, 0.05)],
                                 add=[lv(0.44, 0.02, 0.05)]))
    assert h["action"] == "hold" and h["values"]["hold_ev_usd"] is not None
    # a completion above the pair cap is not an option at all
    p = AS.inventory_action(dict(base, complete=[lv(0.53, 0.09)], add=[]))
    assert p["action"] == "hold" and \
        p["values"]["complete_gain_usd"] is None
    assert AS.inventory_action({"complete": [{"qty": "x"}]})["action"] \
        == "hold"


def _one_sided(monkeypatch, tmp_path, fair, half="0"):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {ATP: WIDE}, {ATP: fair},
                          flags=ALL)
    # these tests check WHAT the brain decides. Its wall-clock time budget
    # (over it the admitted set is kept, by design) is measured in real
    # time and has its own tests; a stalled test machine must not turn a
    # decision test into a budget test
    monkeypatch.setattr(M, "L5_BRAIN_BUDGET_MS", 1e9)
    w["fairs"][ATP] = W.prob(fair, half)
    M.RN1_PHASE[ATP] = "live"
    W.hold(e, v, ATP, "YES", 2, "0.45", cl.t - 60)
    e.b.m(ATP)["done"] = False
    return e, v, cl, w


def test_b_complete_wins_when_pairing_is_worth_more(monkeypatch, tmp_path,
                                                    capsys):
    # YES edge 0.03 at the touch, NO edge 0.03: pairing also retires risk
    e, v, cl, w = _one_sided(monkeypatch, tmp_path, "0.47")
    W.tick(e, v, cl, 2)
    rest = W.resting(v, ATP)
    assert rest and {x[1] for x in rest} == {"NO"}
    assert all(D(x[2]) + D("0.45") <= D("0.97") for x in rest)
    d = [x for x in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
         if x.get("act") and x["act"].get("inventory_action")][0]
    assert d["act"]["inventory_action"]["action"] == "complete"
    assert d["act"]["why"] == "inventory:complete"


def test_b_add_wins_when_the_held_side_is_worth_more(monkeypatch, tmp_path,
                                                     capsys):
    # YES edge 0.05 at the touch, NO edge 0.01 (NO not admitted at L0)
    e, v, cl, w = _one_sided(monkeypatch, tmp_path, "0.49")
    W.tick(e, v, cl, 2)
    rest = W.resting(v, ATP)
    assert rest and {x[1] for x in rest} == {"YES"}
    d = [x for x in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
         if x.get("act") and x["act"].get("inventory_action")][0]
    assert d["act"]["inventory_action"]["action"] == "add"


def test_b_hold_wins_when_neither_is_worth_its_cost(monkeypatch, tmp_path,
                                                    capsys):
    e, v, cl, w = _one_sided(monkeypatch, tmp_path, "0.47")
    _jumpy(e, cl, ATP, sizes=(9, 9, 9, 9, 9, 9))     # every bid too risky
    W.tick(e, v, cl, 3)
    assert W.resting(v, ATP) == []
    out = capsys.readouterr().out
    d = [x for x in _kinds(out, "L5_BRAIN_DECISION") if x["admitted"]]
    assert d and all(x["chosen"] == [] for x in d)
    # held, not abandoned and not forced: position intact, no timer
    mk = e.b.m(ATP)
    assert mk["pos"] == {"YES": "2", "NO": "0"} and not mk.get("done")
    W.tick(e, v, cl, 30, 60.0)                       # half an hour later
    assert W.resting(v, ATP) == [] and mk["pos"]["YES"] == "2"


def test_b_inventory_scope_off_leaves_both_sides(monkeypatch, tmp_path):
    e, v, cl, w = _one_sided(monkeypatch, tmp_path, "0.47")
    monkeypatch.setattr(M, "L5_BRAIN_ACT_SCOPE", frozenset({"plan"}))
    W.tick(e, v, cl, 2)
    assert {x[1] for x in W.resting(v, ATP)} == {"YES", "NO"}


def _settling(monkeypatch, tmp_path, tt_fair="0.52"):
    """test_e of the allocation tests: table tennis (2 YES at 0.48) was
    left to settle, its slot went to NBA; three slots, all held."""
    from tests import test_l5_brain_allocation as TA
    books = {TT: BOOK, ATP: BOOK, WTA: BOOK}
    e, v, cl, w = W.build(monkeypatch, tmp_path, books,
                          {TT: tt_fair, ATP: "0.56", WTA: "0.56",
                           NBA: "0.62"}, flags=ALL)
    TA._fast(monkeypatch)
    W.tick(e, v, cl, 2)
    oid = next(i for i, o in v.orders.items()
               if o["slug"] == TT and str(o["px"]) == "0.48")
    W.fill(e, v, oid)
    W.tick(e, v, cl, 1)
    v.books[NBA] = BOOK
    W.tick(e, v, cl, 13, 30.0)
    mk = e.b.m(TT)
    assert mk.get("alloc_settle") and mk["pos"] == {"YES": "2", "NO": "0"}
    assert NBA in e.slot_claimants() and TT not in e.slot_claimants()
    return e, v, cl, w, mk


def test_b_settling_market_rests_one_pairing_bid_without_a_slot(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w, mk = _settling(monkeypatch, tmp_path)
    assert W.resting(v, TT) == []            # as before: nothing rests
    gates = []
    orig = e.final_gate
    monkeypatch.setattr(e, "final_gate", lambda *a, **k: (
        gates.append(a[:4]), orig(*a, **k))[1])
    # the price comes to the held side: NO is now cheap against the fair
    v.books[TT] = (D("0.55"), D("0.57"))     # NO touch 0.43
    w["fairs"][TT] = W.prob("0.52", "0")     # NO fair 0.48: edge 0.05
    capsys.readouterr()
    W.tick(e, v, cl, 2)
    rest = W.resting(v, TT)
    assert rest == [(TT, "NO", "0.43", "2")]             # ONE bid, <= unpaired
    assert D("0.43") + D("0.48") <= M.RN1.PAIR_CAP       # pair cost 0.91
    assert any(g[0] == TT and g[1] == "NO" for g in gates)   # final_gate
    o = next(o for o in mk["orders"].values() if o.get("open"))
    assert o.get("brain_pair") is True
    # it holds NO slot: the three slots stay with the other markets
    assert TT not in e.slot_claimants()
    assert len(e.slot_claimants()) == 3 and NBA in e.slot_claimants()
    assert len(W.resting(v, NBA)) > 0
    # nothing on the side it holds, ever
    W.tick(e, v, cl, 5, 30.0)
    assert {x[1] for x in W.resting(v, TT)} == {"NO"}
    # the fill pairs it: locked 1 - 0.91, nothing further is sent
    W.fill(e, v, next(i for i, x in v.orders.items()
                      if x["slug"] == TT and x["open"]))
    W.tick(e, v, cl, 3, 30.0)
    assert mk["pos"] == {"YES": "2", "NO": "2"}
    assert W.resting(v, TT) == []


def test_b_settling_market_no_pairing_bid_above_the_pair_cap_or_edge(
        monkeypatch, tmp_path):
    e, v, cl, w, mk = _settling(monkeypatch, tmp_path)
    # NO at 0.50: pair cost 0.98 > 0.97 -> refused by the pair cap; one
    # tick back (0.49, pair cost 0.97) is the dearest bid it may rest
    v.books[TT] = (D("0.48"), D("0.50"))
    w["fairs"][TT] = W.prob("0.40", "0")     # NO looks very cheap
    W.tick(e, v, cl, 3)
    assert W.resting(v, TT) == [(TT, "NO", "0.49", "2")]
    assert TT not in e.slot_claimants()
    # NO at 0.43 but the fair says it is not cheap -> admission refuses
    v.books[TT] = (D("0.55"), D("0.57"))
    w["fairs"][TT] = W.prob("0.62", "0")
    W.tick(e, v, cl, 3)
    assert W.resting(v, TT) == []
    assert mk["pos"] == {"YES": "2", "NO": "0"}


def test_b_settling_market_holds_when_pairing_is_not_worth_it(
        monkeypatch, tmp_path):
    e, v, cl, w, mk = _settling(monkeypatch, tmp_path)
    v.books[TT] = (D("0.55"), D("0.57"))
    w["fairs"][TT] = W.prob("0.52", "0")
    M.RN1_PHASE[TT] = "live"
    _jumpy(e, cl, TT, sizes=(9, 9, 9, 9, 9, 9))
    W.tick(e, v, cl, 3)
    assert W.resting(v, TT) == []            # HOLD to settlement won


def test_b_pairing_bid_respects_scope_and_the_market_limit(monkeypatch,
                                                           tmp_path):
    e, v, cl, w, mk = _settling(monkeypatch, tmp_path)
    v.books[TT] = (D("0.55"), D("0.57"))
    w["fairs"][TT] = W.prob("0.52", "0")
    monkeypatch.setattr(M, "L5_BRAIN_ACT_SCOPE",
                        frozenset({"plan", "alloc", "cancel", "release"}))
    W.tick(e, v, cl, 3)
    assert W.resting(v, TT) == []
    monkeypatch.setattr(M, "L5_BRAIN_ACT_SCOPE", frozenset(AS.ACT_SCOPES))
    monkeypatch.setattr(M, "L5_BRAIN_PAIR_MAX", 0)
    W.tick(e, v, cl, 3)
    assert W.resting(v, TT) == []


# ----------------------------------------------------- (e) observe-select
def test_e_observe_select_is_bounded_and_adds_no_signed_request(
        monkeypatch, tmp_path, capsys):
    def run(path, observe, every):
        e, v, cl, w = W.build(monkeypatch, path,
                              {TT: BOOK, ATP: BOOK, WTA: BOOK},
                              {TT: "0.56", ATP: "0.56", WTA: "0.56",
                               NBA: "0.58"}, flags=("brain",))
        monkeypatch.setattr(M, "L5_BRAIN_ALLOC_OBSERVE_SELECT", observe)
        monkeypatch.setattr(M, "L5_BRAIN_ALLOC_OBSERVE_S", every)
        reads = []
        orig = e.slate_targets
        e.slate_targets = lambda: (reads.append(cl.t), orig())[1]
        W.tick(e, v, cl, 2)
        n0 = len(reads)
        v.books[NBA] = BOOK                  # a candidate appears: slots full
        capsys.readouterr()
        W.tick(e, v, cl, 30, 10.0)           # five minutes, 30 passes
        al = _kinds(capsys.readouterr().out, "L5_BRAIN_ALLOCATION")
        return len(reads) - n0, W.stream(v), al
    off, s_off, a_off = run(tmp_path / "a", False, 60.0)
    on, s_on, a_on = run(tmp_path / "b", True, 60.0)
    every, s_ev, _a = run(tmp_path / "c", True, 0.0)
    assert off == 0                          # default: no extra read
    assert 4 <= on <= 6                      # one per minute, not per pass
    assert every == 30
    # the order / cancel stream (every signed request) is the same
    assert s_off == s_on == s_ev
    # and the candidate that appeared is ranked, fresh
    assert any(a["candidates_source"] == "this_selection_pass" and
               NBA in a["order_brain"] for a in a_on)
    assert all(NBA not in a["order_brain"] for a in a_off)


# -------------------------------------------------- (f) measured prices
def test_f_request_price_default_is_the_measured_one_and_configurable():
    src = open(M.__file__).read()
    assert 'else "0.00002"))' in src
    assert 'os.getenv("PMUS_L5_BRAIN_ALLOC_REQ_COST_USD")' in src


def test_f_at_the_measured_price_churn_alone_does_not_move_a_slot(
        monkeypatch, tmp_path, capsys):
    """At the assumed $0.0005 per request the mandatory churn of a market
    cost more than its edge, so a slot was released for churn alone
    (test_a of the allocation tests). At the measured price it is not."""
    from tests import test_l5_brain_allocation as TA
    orig = W.build

    def build(*a, **k):
        out = orig(*a, **k)
        monkeypatch.setattr(M, "L5_BRAIN_ALLOC_REQ_COST_USD", 0.00002)
        return out
    monkeypatch.setattr(W, "build", build)
    e, v, cl, w = TA._scenario_a(monkeypatch, tmp_path, ALL)
    out = capsys.readouterr().out
    assert _kinds(out, "L5_BRAIN_ALLOC_SWITCH") == []
    al = _kinds(out, "L5_BRAIN_ALLOCATION")[-1]
    tt = next(r for r in al["incumbents"] if r["slug"] == TA.TT)
    assert tt["exec_cost_usd_h"] < 0.01
