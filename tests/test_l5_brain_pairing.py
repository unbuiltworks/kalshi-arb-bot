"""PMUS_BEST_BID_PAIR_ADMIT with the brain (1 Dec): a pairing bid the
engine admits on pair cost REACHES the brain, which decides COMPLETE / HOLD
/ ADD on the settled value of an unpaired contract: the operator setting
PMUS_L5_BRAIN_UNPAIRED_VALUE_USD, else the value LEARNED from settled
results. With NO valid value the acting brain does not judge the pairing
bid: it passes through (the engine's decision, as with the brain
observing). The acting brain never adds a level, and a configuration that
could undo the pairing admission is downgraded to observe. Brain off or
observing: the admitted pairing bid stands. Real engine
(tests/l5_alloc_world.py). No network, no orders."""
import json
from decimal import Decimal as D

import pytest

from src import pmus_sports_two_sided as M
from tests import l5_alloc_world as W

ATP = "aec-atp-ccc-ddd-2026-11-30"
WIDE = (D("0.44"), D("0.50"))            # NO touch 0.50; held YES at 0.45
ALL = ("brain", "act", "alloc")


def _kinds(out, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def _held(monkeypatch, tmp_path, flags, fair="0.60"):
    """YES 2 @ 0.45 held; fair NO 0.40, so a NO bid at 0.50 fails the fair
    inequality while it would lock a pair at 0.95."""
    e, v, cl, w = W.build(monkeypatch, tmp_path, {ATP: WIDE}, {ATP: fair},
                          flags=flags)
    w["fairs"][ATP] = W.prob(fair, "0")
    M.RN1_PHASE[ATP] = "live"
    W.hold(e, v, ATP, "YES", 2, "0.45", cl.t - 60)
    e.b.m(ATP)["done"] = False
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    # decisions are tested here, not the wall-clock time budget
    monkeypatch.setattr(M, "L5_BRAIN_BUDGET_MS", 1e9)
    return e, v, cl, w


def _no(v):
    return [x for x in W.resting(v, ATP) if x[1] == "NO"]


def test_default_unset():
    import os
    if os.getenv("PMUS_L5_BRAIN_UNPAIRED_VALUE_USD") is None:
        assert M.L5_BRAIN_UNPAIRED_VALUE_USD is None


@pytest.mark.parametrize("flags", [(), ("brain",)])
def test_brain_off_or_observing_the_pairing_bid_stands(monkeypatch,
                                                       tmp_path, flags):
    e, v, cl, w = _held(monkeypatch, tmp_path, flags)
    W.tick(e, v, cl, 3)
    no = _no(v)
    assert len(no) == 1 and D(no[0][2]) == D("0.50") and D(no[0][3]) == 2


def test_off_and_observing_send_the_same_orders(monkeypatch, tmp_path):
    out = []
    for i, flags in enumerate([(), ("brain",)]):
        e, v, cl, w = _held(monkeypatch, tmp_path / str(i), flags)
        W.tick(e, v, cl, 4)
        out.append(sorted((x[1], x[2], x[3]) for x in W.resting(v, ATP)))
    assert out[0] == out[1]


def _pairing_log(out):
    return [x["act"]["pairing"] for x in _kinds(out, "L5_BRAIN_DECISION")
            if x.get("act") and x["act"].get("pairing")]


def _route_b(monkeypatch):
    """One bid per side at the touch, $1.00 residual cap."""
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0,))
    monkeypatch.setattr(W.R, "RESIDUAL_CAP_USD", D("1.00"))


# ------------------------------------------------- no value: pass-through
@pytest.mark.parametrize("route_b", [False, True])
def test_no_value_the_acting_brain_passes_the_pairing_bid_through(
        monkeypatch, tmp_path, capsys, route_b):
    """Value unset and nothing learned: the acting brain's pairing bids
    are exactly the observing brain's (the engine's pair-admit decision);
    the fair value says NO is not cheap and that no longer declines it."""
    assert M.L5_BRAIN_UNPAIRED_VALUE_USD is None
    out = []
    for i, flags in enumerate([("brain",), ALL]):
        e, v, cl, w = _held(monkeypatch, tmp_path / str(i), flags)
        if route_b:
            _route_b(monkeypatch)
        W.tick(e, v, cl, 4)
        out.append(sorted((x[1], x[2], x[3]) for x in W.resting(v, ATP)
                          if route_b or x[1] == "NO"))
    assert out[0] == out[1] and ("NO", "0.50", "2") in out[1]
    lg = _pairing_log(capsys.readouterr().out)
    assert lg and all(x["decision"] == "passthrough" and x["why"] ==
                      "pairing_passthrough:no_unpaired_value" and
                      x["unpaired_value"]["source"] == "none" and
                      x["sent"] == [["NO", "0.50"]] for x in lg)


def test_no_value_streams_equal_observing_in_route_b(monkeypatch, tmp_path):
    """Route B (touch only, $1 cap, pairing admission): with no value the
    acting brain sends and cancels exactly what the observing brain does,
    through a fill of the pairing bid and the re-quote."""
    out = []
    for i, flags in enumerate([(), ("brain",), ALL]):
        e, v, cl, w = _held(monkeypatch, tmp_path / str(i), flags)
        _route_b(monkeypatch)
        W.tick(e, v, cl, 3)
        for oid, o in list(v.orders.items()):
            if o["open"] and o["side"] == "NO":
                W.fill(e, v, oid)
        w["fairs"][ATP] = W.prob("0.47", "0")
        W.tick(e, v, cl, 4)
        st = W.stream(v)
        out.append(([x[1:] for x in st[0]], len(st[1])))
        mk = e.b.m(ATP)
        assert D(mk["pos"]["YES"]) == D(mk["pos"]["NO"]) == 2
    assert out[0] == out[1] == out[2]


def test_no_value_and_no_fair_the_pairing_bid_still_rests(monkeypatch,
                                                          tmp_path):
    """The policy overlay (fair unavailable -> add nothing) never judges
    an engine-admitted pairing bid."""
    for i, flags in enumerate([("brain",), ALL]):
        e, v, cl, w = _held(monkeypatch, tmp_path / str(i), flags)
        w["fairs"][ATP] = None
        W.tick(e, v, cl, 3)
        assert [(x[1], x[2], x[3]) for x in W.resting(v, ATP)] == [
            ("NO", "0.50", "2")]


def test_tactic_hold_and_cancel_scope_leave_the_pairing_bid(monkeypatch,
                                                            tmp_path):
    """A churn hold stops new exposure, not a pairing bid; a resting
    pairing bid has no discretionary cancel."""
    for i, val in enumerate([None, D("-0.32")]):
        monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD", val)
        e, v, cl, w = _held(monkeypatch, tmp_path / str(i), ALL)
        monkeypatch.setattr(e, "l5_brain_tactic", lambda slug: "hold")
        seen = []

        def keep(slug, oid, o, *a, **k):
            seen.append(o["side"])
            return "brain:test" if o["side"] == "NO" else None
        monkeypatch.setattr(e, "l5_brain_keep", keep)
        W.tick(e, v, cl, 4)
        assert _no(v) and D(_no(v)[0][2]) == D("0.50")
        assert "NO" not in seen and v.cancels == []


# ------------------------------------------------------- operator value
def test_acting_brain_completes_on_measured_unpaired_value(
        monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD", D("-0.32"))
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    W.tick(e, v, cl, 3)
    no = _no(v)
    assert len(no) == 1 and D(no[0][2]) == D("0.50") and D(no[0][3]) == 2
    d = [x for x in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
         if x.get("act") and x["act"].get("inventory_action")]
    assert d and d[0]["act"]["inventory_action"]["action"] in (
        "complete", "both")


def test_acting_brain_holds_when_holding_is_worth_more(monkeypatch,
                                                       tmp_path):
    # an unpaired contract measured at +0.10: the 0.05 pair is not worth it
    monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD", D("0.10"))
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    W.tick(e, v, cl, 3)
    assert _no(v) == []


def test_operator_value_complete_hold_and_add_are_all_evaluated(
        monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD", D("-0.32"))
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    W.tick(e, v, cl, 1)
    out = capsys.readouterr().out
    d = [x["act"] for x in _kinds(out, "L5_BRAIN_DECISION")
         if x.get("act") and x["act"].get("inventory_action")]
    val = d[0]["inventory_action"]["values"]
    assert val["complete_gain_usd"] is not None and \
        val["add_gain_usd"] is not None and val["hold_usd"] == 0.0
    # complete: 2 x fill x (1 - 0.45 - 0.50 + 0.32) > 0
    assert val["complete_gain_usd"] > 0
    pl = d[0]["pairing"]
    assert pl["decision"] == "evaluated" and pl["why"] == \
        "evaluated:operator_unpaired_value" and \
        pl["unpaired_value"]["usd"] == "-0.32"
    assert [x for x in d[0]["per_level"] if x["side"] == "NO"][0][
        "edge_usd"] == "0.37"


@pytest.mark.parametrize("raw", ["abc", "nan", "5", "-1.5", "", None])
def test_operator_value_must_be_a_number_in_range(raw):
    assert M._unpaired_value(raw) is None
    assert M._unpaired_value("-0.32") == D("-0.32")


# -------------------------------------------------------- learned value
def _settled(e, cl, n, sport="atp", px="0.45", settle=0, brain=True,
             start=0):
    """n settled games of `sport`, each left with 2 unpaired YES @ px."""
    for i in range(start, start + n):
        _hold_settled(
            e, "aec-%s-p%02d-q%02d-2026-11-%02d" % (sport, i, i, 1 + i % 28),
            px, cl.t - 60.0 * (40 - i), brain, settle)


def _hold_settled(e, slug, px, t, brain, settle):
    mk = e.b.m(slug)
    o = {"side": "YES", "px": str(px), "qty": "2", "filled": "2",
         "open": False, "stage": "rn1_open", "placed_at": t}
    if brain:
        o.update(brain="d0000000", brain_ticks=0)
    mk["orders"]["h-" + slug] = o
    mk["pos"]["YES"], mk["cost"]["YES"] = "2", str(2 * D(str(px)))
    mk["settle_px"], mk["done"] = str(settle), True


def test_learned_value_is_used_and_cited_with_n_and_weight(
        monkeypatch, tmp_path, capsys):
    """10 settled games each lost 0.45 a contract unpaired: the brain
    weighs the pairing bid on the learned value (shrunk, bounded steps) and
    the decision log cites the bucket, n and weight."""
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    _route_b(monkeypatch)
    _settled(e, cl, 10)
    e._l5_brain_learn(cl.t)
    b = e.b.d["l5_brain"]["unp"]["atp"]
    assert b["raw"] == 10 and b["n"] == pytest.approx(10, abs=0.01) and \
        0 < b["est"] <= 0.06 + 1e-9
    e._l5_brain_learn(cl.t)                       # learned once: no change
    assert e.b.d["l5_brain"]["unp"]["atp"] == b
    uv = e.l5_brain_unpaired_value(ATP)
    assert uv["source"] == "learned" and uv["bucket"] == "atp" and \
        uv["n_eff"] == pytest.approx(10, abs=0.01) and \
        uv["weight"] == pytest.approx(0.25, abs=0.001) and \
        uv["usd"] == D(str(-b["est"])) and uv["mean_obs_usd"] == -0.45
    W.tick(e, v, cl, 2)
    no = _no(v)
    assert len(no) == 1 and D(no[0][2]) == D("0.50")
    pl = _pairing_log(capsys.readouterr().out)[0]
    assert pl["decision"] == "evaluated" and \
        pl["why"] == "evaluated:learned_unpaired_value"
    c = pl["unpaired_value"]
    assert c["source"] == "learned" and c["n_eff"] == uv["n_eff"] and \
        c["n_raw"] == 10 and c["weight"] == uv["weight"] > 0 and \
        c["bucket"] == "atp" and D(c["usd"]) == uv["usd"] < 0


def test_three_observations_are_not_used(monkeypatch, tmp_path, capsys):
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    _settled(e, cl, 3, settle=1)                  # three games that WON
    e._l5_brain_learn(cl.t)
    assert e.b.d["l5_brain"]["unp"]["atp"]["raw"] == 3
    uv = e.l5_brain_unpaired_value(ATP)
    assert uv["usd"] is None and uv["source"] == "none" and \
        uv["below_sample"][0]["n_raw"] == 3
    W.tick(e, v, cl, 2)
    assert len(_no(v)) == 1                       # passes through
    pl = _pairing_log(capsys.readouterr().out)[0]
    assert pl["why"] == "pairing_passthrough:no_unpaired_value"


def test_one_game_is_one_observation_and_other_sport_falls_back(
        monkeypatch, tmp_path):
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    for mkt in ("", "-spread", "-total"):         # three markets, one game
        _hold_settled(e, "aec-nba-aaa-bbb-2026-11-20" + mkt, "0.40",
                      cl.t - 9000, True, 0)
    e._l5_brain_learn(cl.t)
    assert e.b.d["l5_brain"]["unp"]["nba"]["raw"] == 1
    _settled(e, cl, 9, sport="nba")
    e._l5_brain_learn(cl.t)
    # atp has no bucket of its own: the all-sports bucket is cited
    uv = e.l5_brain_unpaired_value(ATP)
    assert uv["source"] == "learned" and uv["bucket"] == "*" and \
        uv["n_raw"] == 10


def test_earlier_era_games_are_discounted(monkeypatch, tmp_path):
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    monkeypatch.setattr(M, "L5_BRAIN_ERA_START", 0.0)
    _settled(e, cl, 12, brain=False)
    e._l5_brain_learn(cl.t)
    b = e.b.d["l5_brain"]["unp"]["atp"]
    assert b["raw"] == 12 and b["raw_old"] == 12 and b["n"] < 8
    assert e.l5_brain_unpaired_value(ATP)["usd"] is None


def test_holding_is_never_learned_as_profitable_on_a_small_sample(
        monkeypatch, tmp_path):
    """A POSITIVE value of an unpaired contract (the direction that
    declines a pairing bid) needs L5_BRAIN_DOWN_MIN_N current games."""
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    _route_b(monkeypatch)
    _settled(e, cl, 20, settle=1)                 # 20 games won 0.55 each
    e._l5_brain_learn(cl.t)
    uv = e.l5_brain_unpaired_value(ATP)
    assert uv["source"] == "learned" and uv["usd"] == 0
    W.tick(e, v, cl, 2)
    assert len(_no(v)) == 1                       # still completes


@pytest.mark.parametrize("bucket,lo,hi", [
    ({"n": 1e9, "n_cur": 1e9, "mean": -50, "est": -50, "raw": 9}, "0.5",
     "0.5"),
    ({"n": 1e9, "n_cur": 1e9, "mean": 50, "est": 99, "raw": 9}, "-0.5",
     "-0.5"),
    ({"n": 50, "n_cur": 0, "mean": -9, "est": -9, "raw": 50}, "0", "0"),
    ({"n": "x", "est": float("nan")}, None, None),
    ({"n": float("inf"), "est": float("inf"), "n_cur": float("inf")},
     None, None),
    ("garbage", None, None)])
def test_adversarial_stored_value_is_clamped(monkeypatch, tmp_path, bucket,
                                             lo, hi):
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    e.l5_brain_store()["unp"] = {"atp": bucket}
    uv = e.l5_brain_unpaired_value(ATP)
    if lo is None:
        assert uv["usd"] is None
    else:
        assert D(lo) <= uv["usd"] <= D(hi)
        assert abs(uv["usd"]) <= D(str(M.L5_BRAIN_UNPAIRED_MAX_USD))
    W.tick(e, v, cl, 2)                           # and the loop survives
    e.l5_brain_store()["unp"] = "garbage"
    assert e.l5_brain_unpaired_value(ATP)["usd"] is None
    W.tick(e, v, cl, 1)


def test_operator_value_overrides_the_learned_one(monkeypatch, tmp_path):
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    _settled(e, cl, 10)
    e._l5_brain_learn(cl.t)
    monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD", D("0.10"))
    uv = e.l5_brain_unpaired_value(ATP)
    assert uv["source"] == "operator" and uv["usd"] == D("0.10")
    W.tick(e, v, cl, 2)
    assert _no(v) == []                           # HOLD on the setting


def test_learning_off_means_no_learned_value(monkeypatch, tmp_path):
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    _settled(e, cl, 10)
    e._l5_brain_learn(cl.t)
    monkeypatch.setattr(M, "L5_BRAIN_LEARN", False)
    assert e.l5_brain_unpaired_value(ATP)["usd"] is None


# ------------------------------------------------- levels, configuration
def test_act_cannot_add_levels_to_a_single_level_configuration(
        monkeypatch, tmp_path):
    flat = "aec-atp-eee-fff-2026-11-30"
    for i, (act_levels, flags) in enumerate([
            (None, ALL), ((0, 1, 2, 3), ALL), ((2, 3), ALL),
            (None, ("brain",))]):
        e, v, cl, w = W.build(monkeypatch, tmp_path / str(i),
                              {flat: (D("0.44"), D("0.46"))}, {flat: "0.50"},
                              flags=flags)
        monkeypatch.setattr(M, "BEST_BID_LEVELS", (0,))
        monkeypatch.setattr(M, "L5_BRAIN_ACT_LEVELS", act_levels)
        M.RN1_PHASE[flat] = "live"
        W.tick(e, v, cl, 4)
        rs = W.resting(v, flat)
        assert rs and all(
            D(x[2]) == (D("0.44") if x[1] == "YES" else D("0.54"))
            for x in rs), rs
        assert len(rs) == len({x[1] for x in rs})   # one bid per side


def _cfg(monkeypatch, **kw):
    base = dict(L5_BRAIN_ACT=True, L5_BRAIN_ALLOC=True,
                BEST_BID_PAIR_ADMIT=True, L5_BRAIN_UNPAIRED_VALUE_USD=None,
                L5_BRAIN_UNPAIRED_VALUE_RAW="", L5_BRAIN_LEARN=True,
                L5_BRAIN_ACT_SCOPE=M._parse_act_scope(None),
                L5_BRAIN_PAIR_MAX=1, L5_BRAIN_ACT_LEVELS=None,
                BEST_BID_LEVELS=(0,))
    base.update(kw)
    for k, v_ in base.items():
        monkeypatch.setattr(M, k, v_)
    monkeypatch.setenv("PMUS_L5_BRAIN", "1")
    return M.l5_brain_config()


def test_config_check_downgrades_allocation_without_a_value(monkeypatch):
    c = _cfg(monkeypatch)
    assert "alloc" in c["downgraded"] and "alloc" not in c["scope"]
    assert not M.l5_act("alloc") and M.l5_act("plan") and \
        M.l5_act("inventory")
    assert any(w.startswith("CONFIG: allocation downgraded to observe")
               for w in c["warnings"])
    assert any("pairing bids pass through" in w for w in c["warnings"])
    # the operator value makes allocation's settle decision a valued one
    c = _cfg(monkeypatch, L5_BRAIN_UNPAIRED_VALUE_USD=D("-0.32"))
    assert c["downgraded"] == {} and M.l5_act("alloc") and \
        c["warnings"] == []


def test_config_check_downgrades_scopes_that_drop_the_pairing_bid(
        monkeypatch):
    c = _cfg(monkeypatch, L5_BRAIN_UNPAIRED_VALUE_USD=D("-0.32"),
             L5_BRAIN_ACT_SCOPE=M._parse_act_scope("alloc,plan"))
    assert "alloc" in c["downgraded"] and not M.l5_act("alloc")
    c = _cfg(monkeypatch, L5_BRAIN_UNPAIRED_VALUE_USD=D("-0.32"),
             L5_BRAIN_PAIR_MAX=0)
    assert "alloc" in c["downgraded"] and not M.l5_act("alloc")


def test_config_check_other_cases(monkeypatch):
    # pairing admission off: nothing to undo, allocation unchanged
    c = _cfg(monkeypatch, BEST_BID_PAIR_ADMIT=False)
    assert c["downgraded"] == {} and M.l5_act("alloc")
    # no value source at all: the pairing class is observe (pass-through)
    c = _cfg(monkeypatch, L5_BRAIN_LEARN=False,
             L5_BRAIN_ACT_SCOPE=M._parse_act_scope("plan,inventory"))
    assert "pairing" in c["downgraded"]
    # an unusable operator value is reported and ignored
    c = _cfg(monkeypatch, L5_BRAIN_UNPAIRED_VALUE_RAW="minus thirty-two")
    assert any("not a number" in w for w in c["warnings"])
    c = _cfg(monkeypatch, L5_BRAIN_UNPAIRED_VALUE_USD=D("7"))
    assert c["unpaired_value"]["operator_usd"] is None
    # levels outside the engine's are ignored
    c = _cfg(monkeypatch, L5_BRAIN_ACT_LEVELS=(0, 1, 2, 3))
    assert c["levels"] == [0] and any("PMUS_L5_BRAIN_ACT_LEVELS" in w
                                      for w in c["warnings"])
    # ACT off: nothing acts, nothing to warn about
    c = _cfg(monkeypatch, L5_BRAIN_ACT=False)
    assert c["scope"] == frozenset() and c["warnings"] == [] and \
        not M.l5_act("plan")
    monkeypatch.delenv("PMUS_L5_BRAIN")
    monkeypatch.setattr(M, "L5_BRAIN_ACT", True)
    assert any("without PMUS_L5_BRAIN=1" in w
               for w in M.l5_brain_config()["warnings"])


def test_downgraded_allocation_leaves_a_settling_market_as_the_engine(
        monkeypatch, tmp_path, capsys):
    """ACT + ALLOC, pairing admission on, no operator value: a market the
    book marks left to settle is quoted as the engine quotes it."""
    out = []
    for i, flags in enumerate([("brain",), ALL]):
        e, v, cl, w = _held(monkeypatch, tmp_path / str(i), flags)
        _route_b(monkeypatch)
        e.b.m(ATP)["alloc_settle"] = cl.t
        W.tick(e, v, cl, 3)
        out.append(sorted((x[1], x[2], x[3]) for x in W.resting(v, ATP)))
    assert out[0] == out[1] == [("NO", "0.50", "2")]
    al = _kinds(capsys.readouterr().out, "L5_BRAIN_ALLOCATION")
    assert al and all(x["mode"] == "observe_only" for x in al)


def test_brief_reports_the_configuration(monkeypatch, tmp_path):
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    b = e.l5_brain_brief()["config"]
    assert "alloc" in b["downgraded"] and "alloc" not in \
        b["scope_effective"] and b["warnings"]


def test_over_the_pair_cap_never_reaches_the_brain(monkeypatch, tmp_path,
                                                   capsys):
    monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD", D("-0.32"))
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    v.books[ATP] = (D("0.44"), D("0.46"))        # NO touch 0.54: 0.99
    W.tick(e, v, cl, 3)
    assert _no(v) == []
    d = _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
    assert all(all(a[0] != "NO" for a in x.get("admitted") or [])
               for x in d)
