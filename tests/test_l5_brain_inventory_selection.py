"""dev/l5-brain-integrated (30 Nov, inventory selection): which inventory
the brain's bids acquire. Each item on the REAL engine (select ->
step_market -> best-bid ladder -> place -> final_gate;
tests/l5_alloc_world.py). All three flags default OFF.

  A. PMUS_L5_BRAIN_PRICE_SCORE  sport x price-range settled scorecard
  B. PMUS_L5_BRAIN_SIDE_STATE   strengthening / stable / deteriorating
  D. favourites, same-side replenishment (PMUS_L5_BRAIN_ACCUMULATE),
     declining a deteriorating side, sweep term and price
  F. no bias from sparse data; symmetric; adversarial values clamp

No network, no orders, no money."""
import json
from decimal import Decimal as D

import pytest

from src import pmus_rn1_adaptive_size as AS
from src import pmus_sports_two_sided as M
from tests import l5_alloc_world as W

ATP = "aec-atp-ccc-ddd-2026-11-30"
WTA = "aec-wta-eee-fff-2026-11-30"
BOOK = (D("0.48"), D("0.50"))
WIDE = (D("0.44"), D("0.50"))
FAV = (D("0.71"), D("0.73"))          # YES is the favourite
DOG = (D("0.26"), D("0.28"))          # YES is the underdog
ALL = ("brain", "act", "alloc")
NEW = ("L5_BRAIN_PRICE_SCORE", "L5_BRAIN_SIDE_STATE", "L5_BRAIN_ACCUMULATE")


def _kinds(out, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def _world(monkeypatch, tmp_path, flags, fair="0.52", book=BOOK, half="0",
           on=NEW, slug=ATP):
    e, v, cl, w = W.build(monkeypatch, tmp_path, {slug: book}, {slug: fair},
                          flags=flags)
    for k in NEW:
        monkeypatch.setattr(M, k, k in on)
    w["fairs"][slug] = W.prob(fair, half)
    M.RN1_PHASE[slug] = "live"
    return e, v, cl, w


def _bucket(est, n=50.0, n_cur=None, mean=None):
    return {"n": n, "mean": est if mean is None else mean, "est": est,
            "n_cur": n if n_cur is None else n_cur, "raw": int(n),
            "raw_old": 0, "t": 1.0}


def _settled_game(e, cl, i, side, px, won, sport="atp", brain=True, qty=2):
    """One settled game that bought `qty` of `side` at `px`."""
    slug = "aec-%s-g%03d-h%03d-2026-11-29" % (sport, i, i)
    mk = e.b.m(slug)
    mk["orders"]["s%d" % i] = {
        "side": side, "px": str(px), "qty": str(qty), "filled": str(qty),
        "open": False, "stage": "rn1_open", "placed_at": cl.t - 5000 + i}
    if brain:
        mk["orders"]["s%d" % i].update(brain="d0", brain_ticks=0)
    mk["pos"][side] = str(qty)
    mk["cost"][side] = str(D(str(qty)) * D(str(px)))
    yes_won = won if side == "YES" else not won
    mk["settle_px"] = "1" if yes_won else "0"
    mk["done"] = True
    return slug


def _path(e, cl, slug, yes_vals, dt=10.0, fair=True):
    """The market was read every `dt` seconds with these YES mids (the
    last one now): the engine's own markout history and the brain's fair
    ring, exactly as its passes fill them."""
    t = cl.t - dt * (len(yes_vals) - 1)
    for x in yes_vals:
        e._mids().add(slug, t, x - 0.01, x + 0.01)
        if fair:
            e.l5_brain_path_note(slug, t, D("0.01"), {"p": x})
        t += dt


# ------------------------------------------------------- (B) side state
def test_b_side_state_is_pure_symmetric_and_uses_only_the_past():
    down = [(i * 10.0, 0.60 - 0.004 * i) for i in range(61)]      # 10 min
    s = AS.side_state(down, 600.0, "YES", 0.01)
    assert s["state"] == "deteriorating" and s["horizons"] == 3
    assert AS.side_state(down, 600.0, "NO", 0.01)["state"] == \
        "strengthening"
    up = [(t, 1.0 - v) for t, v in down]
    assert AS.side_state(up, 600.0, "YES", 0.01)["state"] == "strengthening"
    flat = [(i * 10.0, 0.50) for i in range(61)]
    assert AS.side_state(flat, 600.0, "YES", 0.01)["state"] == "stable"
    # readings AFTER the decision are never used: a crash that happens
    # later does not change the state at `now`
    later = flat + [(605.0, 0.30), (610.0, 0.25)]
    assert AS.side_state(later, 600.0, "YES", 0.01) == \
        AS.side_state(flat, 600.0, "YES", 0.01)
    assert AS.side_state(later, 610.0, "YES", 0.01)["state"] == \
        "deteriorating"


def test_b_side_state_is_robust_to_noise_and_thresholds_are_in_ticks():
    # a book flickering one tick around 0.50 is not a trend
    flick = [(i * 5.0, 0.50 + (0.01 if i % 2 else 0.0)) for i in range(121)]
    assert AS.side_state(flick, 600.0, "YES", 0.01)["state"] == "stable"
    # a one-tick drift is below the two-tick minimum (the engine's jump)
    one = [(i * 10.0, 0.50) for i in range(60)] + [(600.0, 0.49)]
    assert AS.side_state(one, 600.0, "YES", 0.01)["state"] == "stable"
    # in a noisy market the same three-tick move is not a signal, in a
    # quiet one it is: the threshold scales with the path's own noise
    quiet = [(i * 10.0, 0.50) for i in range(58)] + [(590.0, 0.47),
                                                    (600.0, 0.47)]
    assert AS.side_state(quiet, 600.0, "YES", 0.01)["state"] == \
        "deteriorating"
    noisy = [(i * 10.0, 0.50 + 0.03 * (1 if i % 2 else -1))
             for i in range(60)] + [(600.0, 0.44)]
    assert AS.side_state(noisy, 600.0, "YES", 0.01)["state"] == "stable"
    # the same move on a half-cent tick is twice as many ticks
    assert AS.side_state(one, 600.0, "YES", 0.005)["state"] == \
        "deteriorating"


def test_b_side_state_unknown_without_cover_stale_or_bad_input():
    assert AS.side_state([], 100.0, "YES", 0.01)["state"] == "unknown"
    short = [(90.0, 0.5), (100.0, 0.4)]            # 10 s of history
    assert AS.side_state(short, 100.0, "YES", 0.01)["state"] == "unknown"
    old = [(0.0, 0.5), (10.0, 0.5), (40.0, 0.5)]
    assert AS.side_state(old, 100.0, "YES", 0.01)["state"] == "unknown"
    for bad in (None, "x", [("a", "b")], [(1, float("nan")), (2, 9.0)]):
        assert AS.side_state(bad, 100.0, "YES", 0.01)["state"] == "unknown"
    assert AS.side_state([(0, .5), (50, .5)], 50.0, "MAYBE",
                         0.01)["state"] == "unknown"
    assert AS.side_state([(0, .5), (50, .5)], 50.0, "YES",
                         0)["state"] == "unknown"
    m = AS.side_state_merge
    assert m("deteriorating", "stable") == "deteriorating"
    assert m("deteriorating", "strengthening") == "stable"     # conflict
    assert m("unknown", "strengthening") == "strengthening"
    assert m("unknown", "unknown") == "unknown" and m() == "unknown"


def test_b_engine_classifies_from_the_readings_of_its_own_passes(
        monkeypatch, tmp_path, capsys):
    """The engine's passes fill the paths (markout mid history + the
    brain's fair ring); no request is added and the decision line carries
    the state of each side."""
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"),
                         fair="0.62", book=(D("0.58"), D("0.60")))
    reads = {"n": 0}
    orig = v.bbo
    monkeypatch.setattr(v, "bbo", lambda s: (
        reads.__setitem__("n", reads["n"] + 1), orig(s))[1])
    W.tick(e, v, cl, 4, 5.0)
    n_flag = reads["n"]
    assert e.l5_brain_side_state(ATP, "YES", cl.t)["state"] == "unknown"
    W.tick(e, v, cl, 26, 5.0)             # two and a half quiet minutes
    assert e.l5_brain_side_state(ATP, "YES", cl.t)["state"] == "stable"
    for i in range(1, 9):                 # the price falls 8 ticks in 40 s
        px = D("0.58") - D("0.01") * i
        v.books[ATP] = (px, px + D("0.02"))
        w["fairs"][ATP] = W.prob(px + D("0.04"), "0")
        W.tick(e, v, cl, 1, 5.0)
    st = e.l5_brain_side_state(ATP, "YES", cl.t)
    assert st["state"] == "deteriorating"
    assert st["venue"]["state"] == "deteriorating"
    assert st["fair"]["state"] == "deteriorating"
    assert e.l5_brain_side_state(ATP, "NO", cl.t)["state"] == \
        "strengthening"
    dec = [d for d in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
           if d.get("act")]
    assert dec[-1]["act"]["side_state"]["YES"]["state"] == "deteriorating"
    # orders placed by the brain carry the state they were placed in
    tags = {o.get("brain_state") for o in e.b.m(ATP)["orders"].values()}
    assert tags <= set(AS.SIDE_STATES) and None not in tags
    # the same passes without the flag read the book exactly as often
    e2, v2, cl2, w2 = _world(monkeypatch, tmp_path / "b", ("brain", "act"),
                             fair="0.62", book=(D("0.58"), D("0.60")),
                             on=())
    r2 = {"n": 0}
    orig2 = v2.bbo
    monkeypatch.setattr(v2, "bbo", lambda s: (
        r2.__setitem__("n", r2["n"] + 1), orig2(s))[1])
    W.tick(e2, v2, cl2, 4, 5.0)
    assert r2["n"] == n_flag
    assert "_brain_path" not in e2.__dict__
    assert not any("brain_state" in o
                   for o in e2.b.m(ATP)["orders"].values())
    assert e2.l5_brain_side_state(ATP, "YES", cl2.t) == {"state": "unknown"}


def test_b_state_alone_changes_no_order_until_a_cost_is_learned(
        monkeypatch, tmp_path):
    """Side state is a score input. With no learned difference and the
    prior at 0, the order and cancel stream is the one without the flag."""
    def run(sub, on):
        e, v, cl, w = _world(monkeypatch, tmp_path / sub, ("brain", "act"),
                             fair="0.62", book=(D("0.58"), D("0.60")),
                             on=on)
        W.tick(e, v, cl, 3, 5.0)
        for i in range(1, 7):
            px = D("0.58") - D("0.01") * i
            v.books[ATP] = (px, px + D("0.02"))
            w["fairs"][ATP] = W.prob(px + D("0.04"), "0")
            W.tick(e, v, cl, 1, 5.0)
        return W.stream(v)
    assert run("a", NEW) == run("b", ())


# ------------------------------------- (C/D) learned cost by side state
def _fills(e, cl, state, values, t0=None, slug_fmt="aec-atp-m%03d-n%03d-x"):
    """Fills of the current strategy with these 120 s markouts, each its
    own market (one cluster each), tagged with the side's state."""
    t0 = cl.t - 4000.0 if t0 is None else t0
    for i, mo in enumerate(values):
        slug = slug_fmt % (i, len(e.b.d.get("markets") or {}))
        mk = e.b.m(slug)
        oid = "f%d" % i
        mk["orders"][oid] = {"side": "YES", "px": "0.5", "qty": "2",
                             "filled": "2", "open": False, "brain": "d1",
                             "brain_ticks": 1, "brain_state": state,
                             "stage": "rn1_open", "placed_at": t0 + i}
        mk["markouts"] = [{"t": t0 + i, "order_id": oid, "side": "YES",
                           "phase": "live", "px": "0.5",
                           "h": {"120": {"markout": mo}}}]
        mk["done"] = True
    e._l5_brain_learn(cl.t)


def test_d_state_cost_needs_the_sample_and_is_shrunk(monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"))
    d0 = e.l5_brain_state_delta("deteriorating")
    assert d0["usd"] == 0.0 and d0["basis"] == "prior"
    # seven clustered fills, all bad: below the minimum effective n
    _fills(e, cl, "deteriorating", [-0.08] * 7)
    assert e.l5_brain_state_delta("deteriorating")["usd"] == 0.0
    assert e.l5_brain_as_usd(ATP, 0, "deteriorating")["usd"] == \
        e.l5_brain_as_usd(ATP, 0)["usd"]
    # with the sample: dearer than a fill in general, but shrunk and
    # moved by bounded steps, never the raw mean
    _fills(e, cl, "deteriorating", [-0.08] * 30,
           slug_fmt="aec-atp-p%03d-q%03d-x")
    _fills(e, cl, "stable", [0.0] * 37, slug_fmt="aec-atp-r%03d-s%03d-x")
    d = e.l5_brain_state_delta("deteriorating")
    assert d["basis"].startswith("learned") and 0.0 < d["usd"] < 0.08
    a = e.l5_brain_as_usd(ATP, 0, "deteriorating")
    assert a["usd"] > e.l5_brain_as_usd(ATP, 0, "stable")["usd"]
    assert a["usd"] <= M.L5_BRAIN_AS_MAX_USD
    # "stable" has its sample too, but a CHEAPER state needs 40 current
    # observations: 37 are not enough to loosen
    assert e.l5_brain_state_delta("stable")["usd"] == 0.0
    assert e.l5_brain_state_delta("unknown")["usd"] == 0.0
    assert e.l5_brain_state_delta(None)["usd"] == 0.0
    # every fill was learned once: a second pass adds nothing
    snap = json.dumps(e.b.d["l5_brain"]["as"], sort_keys=True)
    e._l5_brain_learn(cl.t + 1)
    assert json.dumps(e.b.d["l5_brain"]["as"], sort_keys=True) == snap


def test_d_earlier_era_fills_never_loosen_a_state(monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"))
    monkeypatch.setattr(M, "L5_BRAIN_ERA_START", cl.t + 1e9)
    for i in range(300):
        slug = "aec-atp-o%03d-o%03d-x" % (i, i)
        mk = e.b.m(slug)
        mk["orders"]["f"] = {"side": "YES", "px": "0.5", "qty": "2",
                             "filled": "2", "open": False,
                             "brain_state": "strengthening",
                             "stage": "two_sided_open",
                             "placed_at": cl.t - 9000 + i}
        mk["markouts"] = [{"t": cl.t - 9000 + i, "order_id": "f",
                           "side": "YES", "phase": "live", "px": "0.5",
                           "h": {"120": {"markout": 0.05}}}]
        mk["done"] = True
    e._l5_brain_learn(cl.t)
    b = e.b.d["l5_brain"]["as"]["st|strengthening"]
    assert b["raw"] == 300 and b["n_cur"] == 0
    assert e.l5_brain_state_delta("strengthening")["usd"] == 0.0


def test_d_brain_declines_a_deteriorating_side_admission_unchanged(
        monkeypatch, tmp_path, capsys):
    """(iii) YES is deteriorating and the brain has LEARNED that such
    fills cost 4.5c more: the YES levels whose edge does not cover it are left
    out; the ladder still admitted them (no gate reads the state)."""
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"),
                         fair="0.52")
    e.l5_brain_store()["as"].update({
        "st|all": _bucket(0.01), "st|deteriorating": _bucket(0.055)})
    _path(e, cl, ATP, [0.60] * 20 + [0.57, 0.53, 0.49])
    assert e.l5_brain_side_state(ATP, "YES", cl.t)["state"] == \
        "deteriorating"
    W.tick(e, v, cl, 1)
    out = capsys.readouterr().out
    rest = [x[2] for x in W.resting(v, ATP)]
    # edges 0.04 / 0.05 / 0.06 / 0.07 against a cost of 0.055: the touch and
    # the next level would lose; the two deepest do not
    assert rest == ["0.45", "0.46"]
    dec = [d for d in _kinds(out, "L5_BRAIN_DECISION") if d["admitted"]][0]
    assert len(dec["admitted"]) == 4
    assert M.Engine.best_bid_admit(w["fairs"][ATP], "YES", D("0.48"),
                                   0)["ok"] is True
    lv = {p["px"]: p for p in dec["act"]["per_level"]}
    assert float(lv["0.48"]["as_usd"]) == pytest.approx(0.055)


def test_d_resting_bid_on_a_side_that_turned_is_a_discretionary_cancel(
        monkeypatch, tmp_path, capsys):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"),
                         fair="0.52")
    W.tick(e, v, cl, 2)
    assert len(W.resting(v, ATP)) == 4
    e.l5_brain_store()["as"].update({
        "st|all": _bucket(0.01), "st|deteriorating": _bucket(0.07)})
    _path(e, cl, ATP, [0.60] * 20 + [0.57, 0.53, 0.49])
    capsys.readouterr()
    W.tick(e, v, cl, 1)
    cc = _kinds(capsys.readouterr().out, "BEST_BID_CANCEL")
    assert cc and {c["reason"] for c in cc} == {"brain:side_deteriorating"}
    assert {c["cancel_class"] for c in cc} == {"discretionary"}
    # scope "cancel" off: nothing is cancelled for it
    e2, v2, cl2, w2 = _world(monkeypatch, tmp_path / "b", ("brain", "act"),
                             fair="0.52")
    monkeypatch.setattr(M, "L5_BRAIN_ACT_SCOPE", frozenset({"plan"}))
    W.tick(e2, v2, cl2, 2)
    e2.l5_brain_store()["as"].update({
        "st|all": _bucket(0.01), "st|deteriorating": _bucket(0.07)})
    _path(e2, cl2, ATP, [0.60] * 20 + [0.57, 0.53, 0.49])
    W.tick(e2, v2, cl2, 1)
    assert v2.cancels == []


def test_d_configured_prior_is_a_cost_only_for_a_deteriorating_side(
        monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"))
    monkeypatch.setattr(M, "L5_BRAIN_STATE_AS_USD", 0.02)
    assert e.l5_brain_state_delta("deteriorating")["usd"] == 0.02
    assert e.l5_brain_state_delta("stable")["usd"] == 0.0
    assert e.l5_brain_state_delta("strengthening")["usd"] == 0.0
    src = open(M.__file__).read()
    # default 0 and never negative: the flag alone is no rule
    assert '"PMUS_L5_BRAIN_STATE_AS_USD") or "0"' in src
    assert "L5_BRAIN_STATE_AS_USD = max(0.0" in src


# ------------------------------------------------ (D i) the favourite
def test_d_favourite_with_positive_edge_gets_its_whole_ladder(
        monkeypatch, tmp_path, capsys):
    """(i) a 0.71 favourite, stable, conservative edge 0.04..0.07: the
    brain sends every admitted level, exactly as for a 0.48 bid."""
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"),
                         fair="0.75", book=FAV)
    _path(e, cl, ATP, [0.72] * 62)
    assert e.l5_brain_side_state(ATP, "YES", cl.t)["state"] == "stable"
    W.tick(e, v, cl, 2)
    assert [x[2] for x in W.resting(v, ATP)] == ["0.68", "0.69", "0.70",
                                                 "0.71"]
    e2, v2, cl2, w2 = _world(monkeypatch, tmp_path / "s", ("brain", "act"),
                             fair="0.75", book=FAV)
    _path(e2, cl2, ATP, [0.60 + 0.002 * i for i in range(61)])
    assert e2.l5_brain_side_state(ATP, "YES", cl2.t)["state"] == \
        "strengthening"
    W.tick(e2, v2, cl2, 2)
    assert len(W.resting(v2, ATP)) == 4


def test_d_sweep_cost_does_not_depend_on_the_price_of_the_bid(
        monkeypatch, tmp_path, capsys):
    """(iv) the same jump record costs a 0.71 bid and a 0.26 bid the same
    (ticks x tick): the sweep term has no price in it. With ALLOC off the
    whole score is equal too."""
    def run(sub, fair, book):
        e, v, cl, w = _world(monkeypatch, tmp_path / sub, ("brain", "act"),
                             fair=fair, book=book)
        t = cl.t - 600.0
        while t < cl.t:
            e.l5_brain_jump_note(ATP, None, t)
            t += 10.0
        for j in (3, 3, 4, 3):
            e.l5_brain_jump_note(ATP, j, cl.t)
        W.tick(e, v, cl, 1)
        d = [x for x in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
             if x["admitted"]][0]["act"]
        return ([p["sweep_as_usd"] for p in d["per_level"]],
                d["sweep"]["cost_usd"], d["net_lower"],
                len(W.resting(v, ATP)))
    assert run("fav", "0.75", FAV) == run("dog", "0.30", DOG)


# --------------------------------------- (D ii) same-side replenishment
def test_d_inventory_action_both_is_pure_and_each_must_be_positive():
    base = {"unpaired_qty": 2, "avg_cost": 0.45, "fair_c_held": 0.47,
            "risk_rate": 0.006, "req_cost_per_order": 0.0,
            "pair_cap": 0.97}
    lv = lambda px, edge, a=0.01: {"qty": 2, "px": px, "fill": 0.3,   # noqa
                                   "edge": edge, "as": a}
    both = dict(base, complete=[lv(0.50, 0.03)], add=[lv(0.44, 0.03)])
    assert AS.inventory_action(both)["action"] == "complete"   # as before
    assert AS.inventory_action(dict(both, independent_add=True))[
        "action"] == "both"
    # the held side is not worth its cost: no add, completion stands
    c = AS.inventory_action(dict(base, independent_add=True,
                                 complete=[lv(0.50, 0.03)],
                                 add=[lv(0.44, 0.03, 0.05)]))
    assert c["action"] == "complete"
    a = AS.inventory_action(dict(base, independent_add=True,
                                 complete=[lv(0.50, 0.02, 0.05)],
                                 add=[lv(0.44, 0.05)]))
    assert a["action"] == "add"
    h = AS.inventory_action(dict(base, independent_add=True,
                                 complete=[lv(0.50, 0.02, 0.05)],
                                 add=[lv(0.44, 0.02, 0.05)]))
    assert h["action"] == "hold"
    # only the literal True switches it on
    assert AS.inventory_action(dict(both, independent_add="yes"))[
        "action"] == "complete"


def _one_sided(monkeypatch, tmp_path, fair, on=NEW, half="0", flags=ALL):
    e, v, cl, w = _world(monkeypatch, tmp_path, flags, fair=fair, book=WIDE,
                         half=half, on=on)
    W.hold(e, v, ATP, "YES", 2, "0.45", cl.t - 60)
    e.b.m(ATP)["done"] = False
    return e, v, cl, w


def test_d_add_is_its_own_decision_next_to_complete(monkeypatch, tmp_path,
                                                    capsys):
    """(ii) holding 2 YES; both the pairing NO bids and further YES bids
    are worth their cost: without the flag ONE action wins, with it the
    brain builds the held side AND keeps the pairing bids."""
    e0, v0, cl0, w0 = _one_sided(monkeypatch, tmp_path / "a", "0.47",
                                 on=())
    W.tick(e0, v0, cl0, 2)
    assert {x[1] for x in W.resting(v0, ATP)} == {"NO"}
    capsys.readouterr()
    e, v, cl, w = _one_sided(monkeypatch, tmp_path / "b", "0.47")
    gates = []
    orig = e.final_gate
    monkeypatch.setattr(e, "final_gate", lambda *a, **k: (
        gates.append(a[:4]), orig(*a, **k))[1])
    W.tick(e, v, cl, 2)
    rest = W.resting(v, ATP)
    assert {x[1] for x in rest} == {"YES", "NO"}
    d = [x for x in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
         if x.get("act") and x["act"].get("inventory_action")][0]
    assert d["act"]["inventory_action"]["action"] == "both"
    # every one of those orders went through final_gate, and the pairing
    # bids still respect the pair cap
    assert len(gates) >= len(rest)
    assert all(D(x[2]) + D("0.45") <= D("0.97") for x in rest
               if x[1] == "NO")


def test_d_no_add_to_a_deteriorating_side_and_caps_still_bind(
        monkeypatch, tmp_path, capsys):
    # the held side has turned and such fills are known to cost 6c: the
    # brain stops adding to it; the pairing bids stay
    e, v, cl, w = _one_sided(monkeypatch, tmp_path / "a", "0.47")
    e.l5_brain_store()["as"].update({
        "st|all": _bucket(0.01), "st|deteriorating": _bucket(0.07)})
    _path(e, cl, ATP, [0.58] * 20 + [0.55, 0.51, 0.47])
    assert e.l5_brain_side_state(ATP, "YES", cl.t)["state"] == \
        "deteriorating"
    W.tick(e, v, cl, 2)
    assert {x[1] for x in W.resting(v, ATP)} == {"NO"}
    # the unpaired cap leaves no room for more of the held side: the
    # brain's "both" cannot send what the caps refuse
    from src import pmus_rn1_replica as R
    e2, v2, cl2, w2 = _one_sided(monkeypatch, tmp_path / "b", "0.47")
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("0.95"))
    W.tick(e2, v2, cl2, 2)
    assert "YES" not in {x[1] for x in W.resting(v2, ATP)}


def test_d_accumulate_without_act_or_scope_changes_nothing(monkeypatch,
                                                           tmp_path):
    e0, v0, cl0, w0 = _one_sided(monkeypatch, tmp_path / "a", "0.47",
                                 on=(), flags=("brain",))
    W.tick(e0, v0, cl0, 3)
    e1, v1, cl1, w1 = _one_sided(monkeypatch, tmp_path / "b", "0.47",
                                 flags=("brain",))
    W.tick(e1, v1, cl1, 3)
    assert W.stream(v0) == W.stream(v1)


# ------------------------------------------- (A) price-range scorecard
def test_a_scorecard_one_observation_per_game_and_range_persisted(
        monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain",))
    for i in range(12):
        _settled_game(e, cl, i, "YES", "0.27", won=False)       # -0.27
    # a second market of game 0 in the same range: the same game
    s0 = "aec-atp-g000-h000-2026-11-29"
    twin = e.b.m("aec-atp-g000-h000-2026-11-29-spread")
    twin["orders"]["t"] = dict(e.b.m(s0)["orders"]["s0"])
    twin["pos"]["YES"], twin["cost"]["YES"] = "2", "0.54"
    twin["settle_px"], twin["done"] = "0", True
    e._l5_brain_learn(cl.t)
    px = e.b.d["l5_brain"]["px"]
    assert set(px) == {"atp|lt35", "*|lt35"}
    b = px["atp|lt35"]
    # (recency: a few seconds between the games decay almost nothing)
    assert b["raw"] == 12 and b["n"] == pytest.approx(12.0, abs=1e-3)
    assert b["n_cur"] == pytest.approx(12.0, abs=1e-3)
    assert b["mean"] == pytest.approx(0.27)
    # shrunk to 0 (12 / 42 of the mean would be 0.077), and moved one
    # bounded step per observation from the first that met the minimum
    assert 0.0 < b["est"] <= 5 * M.L5_BRAIN_PX_STEP_USD + 1e-9
    c = e.l5_brain_px_cost(ATP, "0.27")
    assert c["usd"] == b["est"] and c["bucket"] == "atp|lt35"
    assert e.l5_brain_px_cost(ATP, "0.50")["usd"] == 0.0
    assert e.l5_brain_px_cost(WTA, "0.27")["bucket"] == "*|lt35"
    # learned once: another pass, and a restart on the same book, add
    # nothing and keep the estimate
    snap = json.dumps(px, sort_keys=True)
    e._l5_brain_learn(cl.t + 5)
    assert json.dumps(e.b.d["l5_brain"]["px"], sort_keys=True) == snap
    e.b.save()
    e2 = M.Engine(v, M.Book(tmp_path / "s.json"))
    assert json.dumps(e2.b.d["l5_brain"]["px"], sort_keys=True) == snap
    e2._l5_brain_learn(cl.t + 9)
    assert json.dumps(e2.b.d["l5_brain"]["px"], sort_keys=True) == snap
    assert e2.l5_brain_px_cost(ATP, "0.27")["usd"] == b["est"]


def test_a_estimate_is_clamped_and_a_credit_needs_current_games(
        monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain",))
    for i in range(200):
        _settled_game(e, cl, i, "YES", "0.30", won=False)
    e._l5_brain_learn(cl.t)
    assert e.b.d["l5_brain"]["px"]["atp|lt35"]["est"] == \
        M.L5_BRAIN_PX_MAX_USD                              # bound, not 0.26
    # favourites that all WON: a credit (negative cost) needs 40 games of
    # the CURRENT strategy; 39 give nothing, earlier-era games never do
    monkeypatch.setattr(M, "L5_BRAIN_HALF_LIFE_S", 0.0)    # no recency
    for i in range(300, 339):
        _settled_game(e, cl, i, "YES", "0.80", won=True)
    for i in range(400, 700):
        _settled_game(e, cl, i, "YES", "0.80", won=True, sport="wta",
                      brain=False)
    monkeypatch.setattr(M, "L5_BRAIN_ERA_START", cl.t + 1e9)
    e._l5_brain_learn(cl.t)
    assert 38.9 < e.b.d["l5_brain"]["px"]["atp|gt65"]["n_cur"] < 40.0
    assert e.l5_brain_px_cost(ATP, "0.80")["usd"] == 0.0
    assert e.b.d["l5_brain"]["px"]["wta|gt65"]["n_cur"] == 0.0
    assert e.l5_brain_px_cost(WTA, "0.80")["usd"] == 0.0
    _settled_game(e, cl, 339, "YES", "0.80", won=True)
    e._l5_brain_learn(cl.t)
    c = e.l5_brain_px_cost(ATP, "0.80")["usd"]
    assert -M.L5_BRAIN_PX_STEP_USD - 1e-9 <= c < 0.0       # one step


def test_a_learned_range_cost_changes_the_plan_not_the_admission(
        monkeypatch, tmp_path, capsys):
    """The brain has a full sample of losing lt35 inventory in this
    sport: lt35 bids need more edge. The ladder still admits all four."""
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"),
                         fair="0.30", book=DOG)
    e.l5_brain_store()["px"]["atp|lt35"] = _bucket(0.05)
    W.tick(e, v, cl, 2)
    out = capsys.readouterr().out
    # edges 0.04..0.07 less 0.05 and the 0.01 allowance: the touch and
    # the next level would lose
    assert [x[2] for x in W.resting(v, ATP)] == ["0.23", "0.24"]
    dec = [d for d in _kinds(out, "L5_BRAIN_DECISION") if d["admitted"]][0]
    assert len(dec["admitted"]) == 4
    assert dec["act"]["price_score"]["YES@0.26"]["usd"] == 0.05
    # brain only (no ACT): the configured ladder, whatever the scorecard
    e2, v2, cl2, w2 = _world(monkeypatch, tmp_path / "b", ("brain",),
                             fair="0.30", book=DOG)
    e2.l5_brain_store()["px"]["atp|lt35"] = _bucket(0.05)
    W.tick(e2, v2, cl2, 2)
    assert len(W.resting(v2, ATP)) == 4


def test_a_flag_off_keeps_no_scorecard(monkeypatch, tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"), on=())
    for i in range(20):
        _settled_game(e, cl, i, "YES", "0.27", won=False)
    e._l5_brain_learn(cl.t)
    assert "px" not in e.b.d["l5_brain"]
    assert not [k for k in e.b.d["l5_brain"]["seen"]
                if str(k).startswith("settle_px|")]
    assert e.l5_brain_px_cost(ATP, "0.27")["usd"] == 0.0


# --------------------------------------------- (F) no bias from sparse data
def _plan(monkeypatch, tmp_path, sub, fair, book, prep=None, flags=(
        "brain", "act")):
    e, v, cl, w = _world(monkeypatch, tmp_path / sub, flags, fair=fair,
                         book=book)
    if prep:
        prep(e, cl)
    W.tick(e, v, cl, 2)
    return e, [(x[1], x[3]) for x in W.resting(v, ATP)], [
        D(x[2]) - book[0] for x in W.resting(v, ATP)]


def test_f_a_handful_of_results_moves_nothing(monkeypatch, tmp_path,
                                              capsys):
    """(1) seven favourite wins and seven underdog losses (below the
    minimum effective n of 8): every cost is still 0 and the plans for a
    favourite and an underdog are what they were with no data."""
    def few(e, cl):
        for i in range(7):
            _settled_game(e, cl, i, "YES", "0.74", won=True)
            _settled_game(e, cl, 100 + i, "YES", "0.26", won=False)
        _fills(e, cl, "deteriorating", [-0.20] * 7,
               slug_fmt="aec-wta-m%03d-n%03d-x")
        _fills(e, cl, "strengthening", [0.20] * 7,
               slug_fmt="aec-nba-u%03d-v%03d-x")
        e._l5_brain_learn(cl.t)
    e, fav, _ = _plan(monkeypatch, tmp_path, "f1", "0.75", FAV, few)
    assert e.b.d["l5_brain"]["px"]["atp|gt65"]["raw"] == 7
    assert e.l5_brain_px_cost(ATP, "0.74")["usd"] == 0.0
    assert e.l5_brain_px_cost(ATP, "0.26")["usd"] == 0.0
    assert e.l5_brain_state_delta("deteriorating")["usd"] == 0.0
    assert e.l5_brain_state_delta("strengthening")["usd"] == 0.0
    assert e.b.d["l5_brain"]["as"]["st|deteriorating"]["raw"] == 7
    _e, dog, _ = _plan(monkeypatch, tmp_path, "d1", "0.30", DOG, few)
    _e, fav0, _ = _plan(monkeypatch, tmp_path, "f0", "0.75", FAV)
    _e, dog0, _ = _plan(monkeypatch, tmp_path, "d0", "0.30", DOG)
    assert fav == fav0 and dog == dog0 and len(fav) == 4


def test_f_no_data_favourite_and_underdog_score_equally(monkeypatch,
                                                        tmp_path, capsys):
    """(2) equal edge, equal side state, no data: the favourite's and the
    underdog's levels get the same costs and the same plan score."""
    def score(sub, fair, book, vals):
        e, v, cl, w = _world(monkeypatch, tmp_path / sub, ("brain", "act"),
                             fair=fair, book=book)
        _path(e, cl, ATP, vals)
        W.tick(e, v, cl, 1)
        a = [d for d in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
             if d["admitted"]][0]["act"]
        return (a["net_lower"], [(p["edge_usd"], p["as_usd"], p["fill_prob"],
                                  p["sent_qty"]) for p in a["per_level"]],
                a["side_state"]["YES"]["state"],
                sorted(v_["usd"] for v_ in a["price_score"].values()))
    for nm, d in (("stable", 0.0), ("det", -0.003), ("str", 0.003)):
        f = score("f" + nm, "0.75", FAV, [0.72 - d * (61 - i)
                                          for i in range(62)])
        u = score("u" + nm, "0.30", DOG, [0.27 - d * (61 - i)
                                          for i in range(62)])
        assert f == u, nm
        assert f[3] == [0.0, 0.0, 0.0, 0.0]


def test_f_symmetric_learning_same_evidence_same_cost(monkeypatch,
                                                      tmp_path):
    """The same number of games with the same loss per contract gives the
    same cost whichever price range it is in."""
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain",))
    for i in range(20):
        # lose 0.20 per contract in each range (a 0.20 underdog that
        # lost; a 0.80 favourite bought as NO@0.20 would be lt35 too, so
        # the favourite loss is built from fills: 0.80 paid, 0.60 back
        # on average = 3 wins in 4)
        _settled_game(e, cl, i, "YES", "0.20", won=False)
        _settled_game(e, cl, 100 + i, "YES", "0.80", won=(i % 4 != 0))
    e._l5_brain_learn(cl.t)
    px = e.b.d["l5_brain"]["px"]
    assert px["atp|lt35"]["mean"] == pytest.approx(0.20)
    assert px["atp|gt65"]["mean"] == pytest.approx(0.05, abs=1e-6)
    # same rule for both: est = bounded steps toward n / (n + k) x mean
    for k, mean in (("atp|lt35", 0.20), ("atp|gt65", 0.05)):
        tgt = 20 / (20 + M.L5_BRAIN_SHRINK_K) * mean
        assert 0 < px[k]["est"] <= min(tgt, M.L5_BRAIN_PX_MAX_USD) + 1e-9


def test_f_adversarial_stored_values_are_clamped(monkeypatch, tmp_path,
                                                 capsys):
    """(3) a hand-edited or corrupt store cannot push a cost outside its
    bounds, create a credit without the sample, or break a pass."""
    e, v, cl, w = _world(monkeypatch, tmp_path, ("brain", "act"),
                         fair="0.75", book=FAV)
    st = e.l5_brain_store()
    st["px"].update({
        "atp|gt65": {"n": 1e12, "mean": -9e9, "est": -99.0, "n_cur": 3,
                     "raw": 5},                    # huge credit, no sample
        "*|lt35": {"n": "x", "mean": float("nan"), "est": float("inf")},
        "atp|35to65": ["not", "a", "bucket"]})
    st["as"].update({
        "st|strengthening": {"n": 1e9, "mean": -5.0, "est": -5.0,
                             "n_cur": 1.0},        # "free" fills, no sample
        "st|deteriorating": {"n": 1e9, "mean": 99.0, "est": 99.0,
                             "n_cur": 1e9},
        "st|all": "garbage", "st|stable": None})
    assert e.l5_brain_px_cost(ATP, "0.72")["usd"] == 0.0
    assert e.l5_brain_px_cost(WTA, "0.20")["usd"] == 0.0
    assert e.l5_brain_px_cost(ATP, "0.50")["usd"] == 0.0
    for bad in (None, "x", -1, 7, float("nan")):
        assert e.l5_brain_px_cost(ATP, bad)["usd"] == 0.0
    assert e.l5_brain_state_delta("strengthening")["usd"] == 0.0
    d = e.l5_brain_state_delta("deteriorating")["usd"]
    assert 0.0 <= d <= M.L5_BRAIN_AS_MAX_USD
    a = e.l5_brain_as_usd(ATP, 0, "deteriorating")["usd"]
    assert a <= M.L5_BRAIN_AS_MAX_USD
    assert e.l5_brain_as_usd(ATP, 0, "strengthening")["usd"] >= \
        float(M.BEST_BID_AS_USD) / 2
    st["px"]["atp|gt65"] = {"n": 1e12, "mean": 9e9, "est": 99.0,
                            "n_cur": 1e12}
    assert e.l5_brain_px_cost(ATP, "0.72")["usd"] == M.L5_BRAIN_PX_MAX_USD
    # and a pass with all of that in the store still runs and logs
    W.tick(e, v, cl, 2)
    out = capsys.readouterr().out
    assert _kinds(out, "L5_BRAIN_DECISION")
    assert "market_error" not in out
    e.__dict__["_brain_path"] = {ATP: {"t": "x", "f": "junk", "tick": {}}}
    assert e.l5_brain_side_state(ATP, "YES", cl.t)["state"] == "unknown"
    W.tick(e, v, cl, 1)
    assert "market_error" not in capsys.readouterr().out


# ------------------------------------------------ flags and their scope
def test_flags_default_off_and_need_the_brain(monkeypatch, tmp_path):
    src = open(M.__file__).read()
    for f in ("PMUS_L5_BRAIN_PRICE_SCORE", "PMUS_L5_BRAIN_SIDE_STATE",
              "PMUS_L5_BRAIN_ACCUMULATE"):
        assert ('os.getenv("%s",' % f) in src
        assert ('"%s",\n' % f) in src and '"0").strip() == "1"' in src
    import os
    if not any(os.getenv(f) for f in (
            "PMUS_L5_BRAIN_PRICE_SCORE", "PMUS_L5_BRAIN_SIDE_STATE",
            "PMUS_L5_BRAIN_ACCUMULATE")):
        assert (M.L5_BRAIN_PRICE_SCORE, M.L5_BRAIN_SIDE_STATE,
                M.L5_BRAIN_ACCUMULATE) == (False, False, False)
    # the three flags on WITHOUT the brain: nothing of it is reached
    e0, v0, cl0, w0 = _world(monkeypatch, tmp_path / "a", (), on=())
    W.tick(e0, v0, cl0, 4)
    e1, v1, cl1, w1 = _world(monkeypatch, tmp_path / "b", ())
    W.tick(e1, v1, cl1, 4)
    assert W.stream(v0) == W.stream(v1)
    assert "l5_brain" not in e1.b.d and "_brain_path" not in e1.__dict__


def test_heartbeat_shows_what_was_learned_only_with_a_flag(monkeypatch,
                                                           tmp_path):
    e, v, cl, w = _world(monkeypatch, tmp_path / "a", ("brain",))
    for i in range(12):
        _settled_game(e, cl, i, "YES", "0.27", won=False)
    e._l5_brain_learn(cl.t)
    b = e.l5_brain_brief()["selection"]
    assert b["price_ranges"]["atp|lt35"]["n_raw"] == 12
    assert b["price_ranges"]["atp|lt35"]["cost_usd"] > 0
    assert b["side_states"]["deteriorating"]["usd"] == 0.0
    json.dumps(b)
    e2, v2, cl2, w2 = _world(monkeypatch, tmp_path / "b", ("brain",), on=())
    assert "selection" not in e2.l5_brain_brief()


def test_flags_on_with_brain_only_send_the_configured_ladder(monkeypatch,
                                                             tmp_path):
    """PMUS_L5_BRAIN=1 + the three flags, ACT off: scoring and learning
    only; the order and cancel stream is the brain-only one."""
    def run(sub, on):
        e, v, cl, w = _world(monkeypatch, tmp_path / sub, ("brain",), on=on)
        e.l5_brain_store()["as"].update({
            "st|all": _bucket(0.01), "st|deteriorating": _bucket(0.07)})
        if on:
            e.l5_brain_store()["px"]["atp|35to65"] = _bucket(0.05)
        W.tick(e, v, cl, 2)
        for i in range(1, 6):
            px = D("0.48") - D("0.01") * i
            v.books[ATP] = (px, px + D("0.02"))
            w["fairs"][ATP] = W.prob(px + D("0.04"), "0")
            W.tick(e, v, cl, 1, 5.0)
        return W.stream(v)
    assert run("a", NEW) == run("b", ())
