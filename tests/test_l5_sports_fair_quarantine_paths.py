"""PMUS_FAIR_QUARANTINE on EVERY path to new exposure (2026-12-07).

The check lived only inside rn1_directional_prob. The reward-led lane reads
its fair through rl_band (rn1_live_fair / intl_fair_band directly), so
rl_qualify and REWARD_LED_RANK were never filtered, and Engine.place only
refused markets a trading-led fair read had already flagged (live, disarmed:
5 FAIR_QUARANTINE lines against 1,868 refused intl snapshots while those
table-tennis markets kept qualifying).

Real engine, real international guard and book, fake venue. Nothing here
reaches a venue."""
from decimal import Decimal as D

import pytest

from src import pmus_reward_led as RL
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_reward_led import (  # noqa: F401
    PER, TT, book, intl_quote, opened, rt, run_cycle, setup_markets, tgt,
    tt_program)

TT2 = "aec-setkamecz-kolnov-havpet-2026-11-30"
OPENING = ("rn1_open", "rn1_extend", "two_sided_open",
           "two_sided_open_rewarded", "two_sided_extend", "edge_taker_open")


def ev(rt, name):  # noqa: F811
    return [kw for e_, kw in rt["logs"] if e_ == name]


def slate(rt, monkeypatch, tt=("0.455", "0.465"),  # noqa: F811
          tt2=("0.455", "0.465")):
    """Two table-tennis markets with a paying live programme, PMUS book
    0.45 / 0.47 each, and room for both in the reward-led lane."""
    e, v = rt["e"], rt["v"]
    monkeypatch.setattr(RL, "MARKETS", 2)
    monkeypatch.setattr(RL, "RESERVE", 2)
    monkeypatch.setattr(M, "MAX_MARKETS", 3)
    monkeypatch.setattr(M, "LIVE_FAIR", False)
    monkeypatch.setattr(M, "MARKET_FAIR", False)
    setup_markets(v, tt_fair=False)
    v.targets.append(tgt(TT2, "0.45", "0.47"))
    v.bbos[TT2] = (D("0.45"), D("0.47"))
    v.programs[TT2] = tt_program()
    v.books[TT2] = v.books[TT]
    v.guard.resolved[TT2] = "tok-tt2"
    v.guard.track([TT, TT2])
    if tt:
        intl_quote(v.guard, "tok-tt", *tt)
    if tt2:
        intl_quote(v.guard, "tok-tt2", *tt2)
    # a clean, current pilot meter (as run_cycle sets): rl_room_ok runs real
    e._pilot = {"realized_net_usd": "0", "open_residual_worst_usd": "0",
                "unconfirmed": False}
    e._pilot_at = M.time.monotonic()
    return e, v


def per(e, slug):
    return PER


def rank(rt):  # noqa: F811
    return ev(rt, "REWARD_LED_RANK")[-1]


# ------------------------------------------------------------ the defect
def test_flag_off_wide_intl_book_qualifies_and_is_bid(rt, monkeypatch):  # noqa
    """As deployed at 86ff289e: the mid of a WIDE intl book (0.01 / 0.43)
    is the reward-led fair; the market qualifies, is selected and bid."""
    e, v = slate(rt, monkeypatch, tt=("0.01", "0.43"))
    assert M.FAIR_QUARANTINE is False
    boom = lambda *a, **k: (_ for _ in ()).throw(AssertionError("called"))
    for name in ("fair_quarantine_check", "fair_quarantine_block",
                 "fair_quarantine_gate"):
        monkeypatch.setattr(e, name, boom)
    assert "why" not in e.rl_qualify(TT, per(e, TT))
    run_cycle(e, v)
    assert e.rl_is(TT) and opened(v, TT)
    assert not ev(rt, "FAIR_QUARANTINE")
    assert not [k for k in e.__dict__ if k.startswith("_fq")]


# ------------------------------------------------- qualification / ranking
@pytest.mark.parametrize("quote, why", [
    (("0.01", "0.43"), "fq_source_wide_spread"),
    (("0.21", "0.23"), "fq_disagrees_pmus_mid")])
def test_quarantined_market_cannot_qualify_or_rank(rt, monkeypatch,  # noqa
                                                   quote, why):
    """Same slate: TT's fair is quarantined (wide source book; or a tight
    book far from the executable PMUS mid), TT2's is clean. TT is refused
    by rl_qualify, absent from the ranking and receives nothing on any
    lane; TT2 qualifies, is selected and bid."""
    e, v = slate(rt, monkeypatch, tt=quote)
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    assert e.rl_qualify(TT, per(e, TT))["why"] == "fair_quarantined"
    assert e.fair_quarantine_block(TT).startswith(why)
    q2 = e.rl_qualify(TT2, per(e, TT2))
    assert "why" not in q2 and q2["sides"]
    assert e.fair_quarantine_block(TT2) is None
    for _ in range(3):
        run_cycle(e, v)
    rks = ev(rt, "REWARD_LED_RANK")
    # ranked while a candidate (once held by any lane it is not one)
    assert rks[0]["rejected"] == {"fair_quarantined": 1}
    assert [f["slug"] for f in rks[0]["first"]] == [TT2]
    assert all(TT not in [f["slug"] for f in r["first"]] for r in rks)
    assert [k["slug"] for k in ev(rt, "REWARD_LED_SELECTED")] == [TT2]
    assert not e.rl_is(TT) and e.rl_is(TT2)
    assert opened(v, TT) == []
    assert not [o for o in v.orders.values() if o["slug"] == TT]
    assert opened(v, TT2)
    fq = ev(rt, "FAIR_QUARANTINE")
    assert {k["slug"] for k in fq} == {TT}
    # at most one line per market and reason, however many passes / lanes
    keys = [(k["slug"], k["why"].split(":")[0]) for k in fq]
    assert len(keys) == len(set(keys))


def test_fair_first_ranking_counts_the_quarantine(rt, monkeypatch):  # noqa
    e, v = slate(rt, monkeypatch, tt=("0.01", "0.43"))
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    monkeypatch.setattr(M, "RN1_RL_FAIR_FIRST", True)
    reads = []
    real = e.rl_score
    monkeypatch.setattr(e, "rl_score",
                        lambda s, p: reads.append(s) or real(s, p))
    run_cycle(e, v)
    assert rank(rt)["rejected"] == {"fair_quarantined": 1}
    assert TT not in reads               # no book read spent on it
    assert opened(v, TT) == [] and opened(v, TT2)


def test_clean_slate_is_the_same_with_the_flag_on(rt, monkeypatch):  # noqa
    """Tightening only: with both fairs clean the flag changes no order."""
    got = {}
    e, v = slate(rt, monkeypatch)
    for flag in (False, True):
        monkeypatch.setattr(M, "FAIR_QUARANTINE", flag)
        for o in v.orders.values():
            o["open"] = False
        v.orders.clear()
        e.b.d["markets"].clear()
        e.b.d.pop("reward_led_tags", None)
        e._rl_rank_logged = None
        run_cycle(e, v)
        got[flag] = sorted((o["slug"], o["side"], str(o["px"]),
                            str(o["qty"]), o.get("stage"))
                           for o in v.orders.values())
    assert got[False] and got[True] == got[False]
    assert {s for s, *_ in got[True]} >= {TT, TT2}
    assert not ev(rt, "FAIR_QUARANTINE")
    assert not ev(rt, "place_refused_fair_quarantine")


# ------------------------------------------------ the order boundary
def _held(rt, monkeypatch):  # noqa: F811
    """TT and TT2 selected reward-led on clean fairs, bids resting."""
    e, v = slate(rt, monkeypatch)
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    run_cycle(e, v)
    assert e.rl_is(TT) and e.rl_is(TT2) and opened(v, TT) and opened(v, TT2)
    return e, v


def _pull(e, v, slug):
    for o in v.orders.values():
        if o["slug"] == slug:
            o["open"] = False
    for o in e.b.d["markets"][slug]["orders"].values():
        o["open"] = False


def test_boundary_holds_when_no_decision_layer_checks(rt, monkeypatch):  # noqa
    """Every decision-layer filter is removed (rl_band, rn1_directional_prob
    and the record-only reads return the raw fair and record nothing, as a
    lane that never asked would): the reward-led placement of a market
    whose fair went bad is refused in Engine.place from a FRESH evaluation;
    the clean market in the same pass is bid as before."""
    e, v = _held(rt, monkeypatch)
    _pull(e, v, TT)
    _pull(e, v, TT2)
    n0 = len(v.orders)
    monkeypatch.setattr(e, "rl_band", e._rl_band_raw)
    monkeypatch.setattr(e, "rn1_directional_prob",
                        e._rn1_directional_prob_raw)
    real = e.fair_quarantine_check
    monkeypatch.setattr(
        e, "fair_quarantine_check",
        lambda slug, prob, **k: real(slug, prob, **k)
        if k.get("need_pmus") else None)
    e.__dict__.pop("_fq", None)
    e.__dict__.pop("_fq_seen", None)
    intl_quote(v.guard, "tok-tt", "0.01", "0.43")
    assert "why" not in e.rl_qualify(TT, per(e, TT))   # filters are gone
    run_cycle(e, v)
    ref = ev(rt, "place_refused_fair_quarantine")
    assert ref and {k["slug"] for k in ref} == {TT}
    assert all(k["reason"].startswith("fq_source_wide_spread") for k in ref)
    new = list(v.orders.values())[n0:]
    assert new and {o["slug"] for o in new} >= {TT2}
    assert TT not in {o["slug"] for o in new}


@pytest.mark.parametrize("stage", OPENING)
def test_every_new_exposure_stage_is_refused(rt, monkeypatch, stage):  # noqa
    e, v = _held(rt, monkeypatch)
    intl_quote(v.guard, "tok-tt", "0.01", "0.43")
    e.__dict__.pop("_fq", None)             # no recorded hit: fresh only
    n0 = len(v.orders)
    e.place(TT, "NO", D("0.53"), D("1"), stage,
            post_only=stage != "edge_taker_open")
    assert len(v.orders) == n0
    ref = ev(rt, "place_refused_fair_quarantine")
    assert [(k["slug"], k["stage"]) for k in ref] == [(TT, stage)]
    assert ref[0]["reason"].startswith("fq_source_wide_spread")


def test_boundary_fails_closed(rt, monkeypatch):  # noqa: F811
    """A fair that cannot be checked refuses: the executable book of this
    market is not known; the evaluation itself raises."""
    e, v = _held(rt, monkeypatch)
    n0 = len(v.orders)
    e.__dict__["_fq_bbo"].pop(TT)
    e.place(TT, "NO", D("0.53"), D("1"), "rn1_open")
    assert ev(rt, "place_refused_fair_quarantine")[-1]["reason"] == \
        "fq_pmus_book_unknown"
    e.step_market(TT)                       # the book is read again
    e.__dict__.pop("_fq", None)
    assert e.fair_quarantine_gate(TT) is None

    def boom(slug):
        raise RuntimeError("x")
    monkeypatch.setattr(e, "_rn1_directional_prob_raw", boom)
    e.place(TT, "NO", D("0.53"), D("1"), "rn1_open")
    assert ev(rt, "place_refused_fair_quarantine")[-1]["reason"] == \
        "fq_gate_error:RuntimeError"
    assert len(v.orders) == n0
    # per market: the other one is evaluated on its own
    monkeypatch.undo()


def test_completion_and_sell_never_consult_it(rt, monkeypatch):  # noqa: F811
    e, v = _held(rt, monkeypatch)
    intl_quote(v.guard, "tok-tt", "0.01", "0.43")
    assert e.rl_band(TT) is None and e.fair_quarantine_block(TT)
    _pull(e, v, TT)
    mk = e.b.m(TT)
    mk["pos"]["YES"], mk["cost"]["YES"] = "1", "0.45"
    called = []
    for name in ("fair_quarantine_gate", "fair_quarantine_block"):
        monkeypatch.setattr(e, name, lambda *a, n=name: called.append(n))
    n0 = len(v.orders)
    e.place(TT, "NO", D("0.50"), D("1"), "two_sided_complete")
    sent = list(v.orders.values())[n0:]
    assert [(o["slug"], o["side"], str(o["qty"])) for o in sent] == [
        (TT, "NO", "1")], [x for x in rt["logs"][-6:]]
    e.place(TT, "YES", D("0.45"), D("1"), "edge_taker_exit",
            post_only=False, action="SELL")
    assert called == []
    assert not ev(rt, "place_refused_fair_quarantine")


def test_held_market_whose_fair_goes_bad(rt, monkeypatch):  # noqa: F811
    """Through the ordinary loop: nothing new in TT; TT2 keeps quoting."""
    e, v = _held(rt, monkeypatch)
    intl_quote(v.guard, "tok-tt", "0.01", "0.43")
    _pull(e, v, TT)
    _pull(e, v, TT2)
    n0 = len(v.orders)
    for _ in range(3):
        run_cycle(e, v)
    new = list(v.orders.values())[n0:]
    assert TT not in {o["slug"] for o in new}
    assert TT2 in {o["slug"] for o in new}
    assert e.rl_qualify(TT, per(e, TT))["why"] == "fair_quarantined"
    assert e.final_gate(TT, "NO", D("0.53"), D("1"), "rn1_open") == \
        "reward_led_no_fair"
    assert len(ev(rt, "FAIR_QUARANTINE")) == 1


# ----------------------------------------- the other direct fair readers
def test_edge_gate_and_extend_fair_reads_record_only(rt, monkeypatch):  # noqa
    """rn1_quote_cfg / rn1_extend_cfg read the intl fair directly. They
    return exactly what they returned (a completion is priced from the same
    fair), and a failed check refuses the market's NEW exposure."""
    e, v = slate(rt, monkeypatch, tt=("0.01", "0.43"))
    monkeypatch.setattr(R, "EDGE_GATE", True)
    monkeypatch.setattr(R, "EXTEND_EV", True)
    mk = e.b.m(TT)
    tick = D("0.01")
    off = (e.rn1_quote_cfg(TT, mk, tick), e.rn1_extend_cfg(TT))
    assert off[0]["fair_yes"] == D("0.22") == off[1]["fair_yes"]
    for reader in (lambda: e.rn1_quote_cfg(TT, mk, tick),
                   lambda: e.rn1_extend_cfg(TT)):
        monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
        e.__dict__.pop("_fq", None)
        e.__dict__.pop("_fq_seen", None)
        got = reader()
        assert got in off
        assert e.fair_quarantine_block(TT).startswith(
            "fq_source_wide_spread")
        assert e.fair_quarantine_block(TT2) is None
        monkeypatch.setattr(M, "FAIR_QUARANTINE", False)


def test_log_is_limited_per_market_and_reason(rt, monkeypatch):  # noqa: F811
    e, v = slate(rt, monkeypatch, tt=("0.01", "0.43"), tt2=("0.21", "0.23"))
    monkeypatch.setattr(M, "FAIR_QUARANTINE", True)
    e.__dict__["_fq_bbo"] = {TT2: (M.time.monotonic(), D("0.45"),
                                   D("0.47"))}
    for _ in range(25):
        e.rl_band(TT)
        e.rn1_directional_prob(TT)
        e.rl_band(TT2)
        e.fair_quarantine_gate(TT)
    fq = ev(rt, "FAIR_QUARANTINE")
    assert sorted((k["slug"], k["why"].split(":")[0]) for k in fq) == \
        sorted([(TT, "fq_source_wide_spread"),
                (TT2, "fq_disagrees_pmus_mid")])
    lg = e.__dict__["_fq_logged"]
    lg[(TT, "fq_source_wide_spread")] -= 61.0
    e.rl_band(TT)
    assert len(ev(rt, "FAIR_QUARANTINE")) == 3
