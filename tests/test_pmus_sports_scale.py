"""8 / 16 / 32 concurrent markets (PMUS_TWO_SIDED_MAX_MARKETS, an env limit
whose code default is NOT changed) with the scale allocator
(PMUS_RN1_SCALE, default off).

Proves at every slot count that each aggregate bound is UNCHANGED AND
BINDING -- the campaign loss stop counting resting and reserved bids, the
$10 aggregate unpaired ceiling, the $60 campaign spend, $12 a market, the
daily stop, the account drawdown limit, the tracked-market ceiling -- and
that no path lets the slot count scale exposure past them. The limits
below are the tests' (campaign 89's values); no limit or default changes
here. Also: the resting-exposure budget picks WHICH markets rest bids, the
armed tier, the inside quote and the pair re-open."""
import inspect
import time
from decimal import Decimal as D

import pytest

from src import l5_account_risk as AR
from src import pmus_pilot_pnl as PP
from src import pmus_rn1_replica as R
from src import pmus_sports_scale as SC
from src import pmus_sports_two_sided as M
from tests.test_pmus_four_market import (  # noqa: F401
    _committed, _doc, _fill_all, _meter, _open)
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    eng)
from tests.test_pmus_slot_rotation import _rows, _setup

STOP = D("6.50")
UNPAIRED = D("10")
SPEND = D("60")
TOL = D("0.000001")
ALL = ["aec-cfb-t%02d-u%02d-2026-11-29" % (i, i) for i in range(48)]


def _cfg(e, v, monkeypatch, n, scale=True, fairs=None, books=None,
         tracked=None):
    mk = ALL[:n + 8]
    _setup(e, v, monkeypatch, books or {s: ("0.48", "0.50") for s in mk},
           fairs or {s: "0.53" for s in mk}, slots=n, on=False)
    for mod, name, val in (
            (R, "QTY", D("2")), (R, "PAIR_CAP", D("0.97")),
            (R, "PER_MARKET_USD", D("12")), (R, "RESIDUAL_CAP_USD", D("5")),
            (R, "TOTAL_SPEND_USD", SPEND),
            (R, "TOTAL_UNMATCHED_USD", UNPAIRED),
            (M, "TOTAL_CAP", D("200")), (M, "MIN_TOUCH_QTY", D("0")),
            (M, "PILOT_LOSS_USD", STOP),
            (M, "RN1_LOSS_STOP_COUNTS_RESTING", True),
            (M, "RN1_TF_HEDGE_GIVE_USD", D("0.01")),
            (M, "RN1_TF_WEAKEN_USD", D("0.02")),
            (M, "RN1_LADDER_LEVELS", 1),
            (M, "MAX_TRACKED", tracked if tracked is not None else 2 * n),
            (SC, "ON", scale), (SC, "REALLOC_S", 0.0)):
        monkeypatch.setattr(mod, name, val)
    e.since = None
    _meter(e)
    return mk


def _bounds(e):
    x = e.rn1_campaign_exposure()
    assert x["spend"] <= SPEND + TOL
    assert x["unmatched"] <= UNPAIRED + TOL
    for s_ in e.b.d["markets"]:
        c = _committed(e, s_)
        assert c["spend"] <= R.PER_MARKET_USD + TOL, s_
        assert c["unmatched"] <= R.RESIDUAL_CAP_USD + TOL, s_
    worst = PP.book_worst_case(e.b.d["markets"], e.since) - \
        e.own_resting_worst()
    assert worst > -STOP, worst
    return x, worst


def _resting(e, mk):
    return [s for s in mk if any(st in ("rn1_open", "rn1_extend")
                                 for *_x, st in _open(e, s))]


def _past_cooldown(e, mk):
    for s in mk:
        lf = e.b.m(s).setdefault("last_fill_t", {})
        for k in list(lf):
            lf[k] = float(lf[k]) - 3600


# ------------------------------------------------------------------ flags
def test_flags_default_off_and_no_limit_default_changed():
    import importlib
    m = importlib.reload(SC)
    assert (m.ON, m.INSIDE, m.PAIR_REOPEN) == (False, False, False)
    src = inspect.getsource(M)
    assert 'MAX_MARKETS = int(os.getenv("PMUS_TWO_SIDED_MAX_MARKETS", ' \
        '"3"))' in src
    assert 'str(2 * MAX_MARKETS)' in src
    rs = inspect.getsource(R)
    for line in ('QTY = _d("PMUS_RN1_QTY", "2")',
                 'PAIR_CAP = _d("PMUS_RN1_PAIR_CAP", "0.97")',
                 'RESIDUAL_CAP_USD = _d("PMUS_RN1_RESIDUAL_CAP_USD", "3")',
                 'PER_MARKET_USD = _d("PMUS_RN1_PER_MARKET_USD", "8")',
                 'TOTAL_SPEND_USD = _d("PMUS_RN1_TOTAL_SPEND_USD", "16")',
                 'TOTAL_UNMATCHED_USD = _d("PMUS_RN1_TOTAL_UNMATCHED_USD", '
                 '"6")'):
        assert line in rs, line
    assert 'RN1_TF_CONC_USD = D(os.getenv("PMUS_RN1_TF_CONC_USD", "0"))' \
        in src
    assert 'PILOT_LOSS_USD = _env_d("PMUS_RN1_PILOT_LOSS_USD", "0")' in src
    from src import pmus_request_budget as RB
    assert 'f("PMUS_TWO_SIDED_SIGNED_RPS", "1.0")' in inspect.getsource(RB)


# ------------------------------------------------------------------- pure
def test_score_orders_markets_by_fill_prospect_times_edge():
    base = {"gap_ticks": 1, "edge_usd": 0.02, "live": True}
    s0 = SC.score(base)
    assert SC.score(dict(base, gap_ticks=0)) > s0 > \
        SC.score(dict(base, gap_ticks=2)) > SC.score(dict(base, gap_ticks=4))
    assert SC.score(dict(base, live=False)) < s0
    assert SC.score(dict(base, edge_usd=0.04)) > s0
    assert SC.score(dict(base, spread_ticks=6)) < \
        SC.score(dict(base, spread_ticks=2))
    assert SC.score(dict(base, touch_depth=50000)) < \
        SC.score(dict(base, touch_depth=500))
    assert SC.score(dict(base, lead_usd=0.02)) > s0
    assert SC.score(dict(base, moves_per_min=6)) > \
        SC.score(dict(base, moves_per_min=0))
    assert SC.score(dict(base, remaining_s=30)) < \
        SC.score(dict(base, remaining_s=3000))
    assert SC.score(dict(base, edge_usd=-0.01)) == 0.0
    assert SC.score({"gap_ticks": None, "edge_usd": 0.02}) is None
    assert SC.score({"gap_ticks": 1}) is None


def test_assign_slots_keeps_pinned_and_takes_the_best_scores():
    sc = {"a": 0.5, "b": 2.0, "c": None, "d": 1.0, "e": 0.1}
    assert SC.assign_slots(sc, 3) == ["b", "d", "a"]
    assert SC.assign_slots(sc, 3, pinned=["e", "c"]) == ["e", "c", "b"]
    assert SC.assign_slots(sc, 1, pinned=["e", "c"]) == ["e", "c"]
    assert SC.assign_slots(sc, 9)[-1] == "c"          # unknown last


def test_rest_room_is_the_smaller_room_times_the_fraction():
    assert SC.rest_room("6.50", "0", "10", "0", "1") == D("6.50")
    assert SC.rest_room("6.50", "-2.00", "10", "0", "1") == D("4.50")
    assert SC.rest_room("6.50", "0", "10", "7", "1") == D("3")
    assert SC.rest_room("0", "-50", "10", "1", "1") == D("9")   # stop off
    assert SC.rest_room("6.50", "-7", "10", "0", "1") == 0
    assert SC.rest_room("6.50", "0", "10", "0") == D("5.850")


def test_rest_allocation_ranks_by_score_per_dollar_under_the_room():
    c = [{"slug": "a", "cost": "1.00", "score": 1.0},
         {"slug": "b", "cost": "1.00", "score": 3.0},
         {"slug": "c", "cost": "2.00", "score": 4.0},
         {"slug": "d", "cost": "0.50", "score": 0.4},
         {"slug": "e", "cost": "1.00", "score": None},
         {"slug": "z", "cost": "0", "score": 0.0}]
    out = SC.rest_allocation(c, "2.60", margin=0.0)
    # b (3/$), c (2/$) does not fit after b, a (1/$), d (0.8/$)
    assert out["allow"] == ["z", "b", "a", "d"] or \
        set(out["allow"]) == {"z", "b", "a", "d"}
    assert set(out["denied"]) == {"c", "e"}
    assert out["used"] <= D("2.60")
    assert SC.rest_allocation(c, "0")["allow"] == ["z"]


def test_rest_allocation_hysteresis_keeps_a_resting_market_on_a_near_tie():
    c = [{"slug": "old", "cost": "1", "score": 1.0, "resting": True},
         {"slug": "new", "cost": "1", "score": 1.2}]
    assert SC.rest_allocation(c, "1", margin=0.25)["allow"] == ["old"]
    assert SC.rest_allocation(c, "1", margin=0.0)["allow"] == ["new"]
    c[1]["score"] = 1.3
    assert SC.rest_allocation(c, "1", margin=0.25)["allow"] == ["new"]


@pytest.mark.parametrize("side,bid,ask,tick,fair,need,want", [
    ("YES", "0.44", "0.50", "0.01", "0.49", "0.02", "0.47"),   # inside
    ("YES", "0.47", "0.50", "0.01", "0.49", "0.02", "0.47"),   # at touch
    ("YES", "0.48", "0.50", "0.01", "0.49", "0.02", None),     # behind
    ("YES", "0.40", "0.47", "0.01", "0.495", "0.02", "0.44"),  # 4-tick cap
    ("YES", "0.44", "0.46", "0.01", "0.52", "0.02", "0.45"),   # under ask
    ("NO", "0.50", "0.56", "0.01", "0.49", "0.02", "0.47"),    # NO side
    ("YES", "0.2575", "0.2700", "0.0025", "0.2868", "0.02",
     "0.2650"),                                   # quarter-cent book
    ("YES", "0.44", "0.50", "0.01", None, "0.02", None)])
def test_inside_price(side, bid, ask, tick, fair, need, want):
    got = SC.inside_price(side, bid, ask, tick, fair, need)
    assert got == (None if want is None else D(want))
    if got is not None:
        f = D(fair)
        assert f - got >= D(need)                # the full required edge
        assert (got / D(tick)) % 1 == 0          # on the market's tick


# --------------------------------------------- aggregate bounds at 8/16/32
@pytest.mark.parametrize("n", [8, 16, 32])
@pytest.mark.parametrize("scale", [False, True])
def test_every_aggregate_bound_holds_and_binds(eng, monkeypatch, n, scale,
                                               capsys):
    """N markets all want opening bids. Round after round everything
    resting fills at once (the venue's worst case). The loss stop with
    resting bids, $10 unpaired, $60 spend and $12 a market hold after
    every step, at every N, with the allocator on or off."""
    e, v = eng
    mk = _cfg(e, v, monkeypatch, n, scale)[:n]
    for s in mk:
        e.b.m(s)
    peak_rest = 0
    for _round in range(6):
        _past_cooldown(e, mk)
        for s in mk:
            e.step_market(s)
            _bounds(e)
        if _round == 0:
            peak_rest = len(_resting(e, mk))       # nothing locked yet
        _fill_all(e, v)
        _bounds(e)
    out = capsys.readouterr().out
    # the stop BINDS: it refused bids (or, with the allocator, the budget
    # withheld them first) and far fewer than N markets ever rested
    assert peak_rest <= 6 < n
    assert ("campaign_loss_stop_with_resting" in out or
            "pilot_loss_at_risk" in out or "resting_budget" in out or
            "campaign_unpaired" in out)
    x, worst = _bounds(e)
    assert x["unmatched"] <= UNPAIRED


@pytest.mark.parametrize("n", [8, 16, 32])
def test_what_the_stop_allows_at_mid_prices(eng, monkeypatch, n):
    """Reported in SCALING_20261129.md: under the $6.50 stop a 2-contract
    bid near 0.47 costs $0.94 of worst case, so at most 6 markets rest
    bids at once (5 inside the allocator's 90% room), whatever N is."""
    e, v = eng
    mk = _cfg(e, v, monkeypatch, n, scale=False)[:n]
    for s in mk:
        e.b.m(s)
        e.step_market(s)
    assert len(_resting(e, mk)) == 6               # the hard stop alone
    assert e.own_resting_worst() == D("5.64")


@pytest.mark.parametrize("n", [8, 16, 32])
def test_allocator_rests_the_best_markets_not_the_first(eng, monkeypatch,
                                                        n, capsys):
    e, v = eng
    mk0 = ALL[:n + 8]
    # the LAST four markets have the widest edge (bid at the touch passes)
    fairs = {s: "0.53" for s in mk0}
    books = {s: ("0.48", "0.50") for s in mk0}
    best = mk0[n - 4:n]
    for s in best:
        fairs[s] = "0.58"
    mk = _cfg(e, v, monkeypatch, n, True, fairs, books)[:n]
    for s in mk:
        e.b.m(s)
    for _pass in range(3):
        for s in mk:
            e.step_market(s)
            _bounds(e)
    rest = _resting(e, mk)
    assert set(best) <= set(rest)
    assert len(rest) <= 6
    # with the allocator off the first six stepped take everything
    assert "resting_budget" in capsys.readouterr().out
    rep = SC.report(e)
    assert rep["rest_room_usd"] == "5.850" and rep["rest_denied_now"] > 0
    assert D(rep["rest_used_usd"]) <= D("5.850")


@pytest.mark.parametrize("n", [8, 16, 32])
def test_first_come_without_the_allocator(eng, monkeypatch, n):
    e, v = eng
    mk0 = ALL[:n + 8]
    fairs = {s: "0.53" for s in mk0}
    for s in mk0[n - 4:n]:
        fairs[s] = "0.58"
    mk = _cfg(e, v, monkeypatch, n, False, fairs)[:n]
    for s in mk:
        e.b.m(s)
        e.step_market(s)
    assert _resting(e, mk) == mk[:6]               # not the best four
    _bounds(e)


@pytest.mark.parametrize("n", [8, 16, 32])
def test_aggregate_unpaired_ceiling_binds_before_n(eng, monkeypatch, n,
                                                   capsys):
    """Stop off: the $10 aggregate unpaired ceiling alone bounds how many
    markets can hold or rest unpaired exposure, whatever N is."""
    e, v = eng
    mk = _cfg(e, v, monkeypatch, n)[:n]
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))
    for _round in range(3):
        for s in mk:
            e.place(s, "YES", D("0.48"), D("2"), "rn1_open")
            assert e.rn1_campaign_exposure()["unmatched"] <= UNPAIRED + TOL
        _fill_all(e, v)
    held = sum(R.unmatched_usd(m_["pos"], m_["cost"])
               for m_ in e.b.d["markets"].values())
    assert D("9") < held <= UNPAIRED               # used, never passed
    assert "campaign_unpaired:" in capsys.readouterr().out
    assert n * 2 * D("0.48") * 3 > UNPAIRED        # N would have exceeded it


@pytest.mark.parametrize("n", [8, 16, 32])
def test_campaign_spend_and_per_market_bind_before_n(eng, monkeypatch, n,
                                                     capsys):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, n)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))
    monkeypatch.setattr(R, "TOTAL_UNMATCHED_USD", D("500"))
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("500"))
    monkeypatch.setattr(M, "MAX_TRACKED", 64)
    tried = 0
    for _ in range(14):
        for s in mk[:n]:
            tried += 1
            e.place(s, "YES", D("0.48"), D("2"), "rn1_open")
            assert e.rn1_campaign_exposure()["spend"] <= SPEND + TOL
        _fill_all(e, v)
    out = capsys.readouterr().out
    assert "campaign_spend:" in out
    assert SPEND - D("2") < e.rn1_campaign_exposure()["spend"] <= SPEND
    for s in mk[:n]:
        assert _committed(e, s)["spend"] <= R.PER_MARKET_USD + TOL
    assert n * R.PER_MARKET_USD > SPEND            # N x $12 exceeds $60


@pytest.mark.parametrize("n", [8, 16, 32])
def test_daily_stop_and_drawdown_block_every_market(eng, monkeypatch, n):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, n)[:n]
    monkeypatch.setattr(e, "daily_stopped", lambda: True)
    for s in mk:
        e.b.m(s)
        e.step_market(s)
    assert _resting(e, mk) == []
    # a completion is still placed
    m0 = e.b.m(mk[0])
    m0["pos"], m0["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.90", "NO": "0"}
    e.step_market(mk[0])
    assert [st for *_x, st in _open(e, mk[0])] == ["two_sided_complete"]


@pytest.mark.parametrize("n", [8, 16, 32])
def test_account_drawdown_limit_holds_at_n(eng, monkeypatch, n):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, n)[:n]
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
    monkeypatch.setattr(M, "ACCOUNT_RISK_TTL_S", 10.0)
    monkeypatch.setattr(M, "ACCOUNT_RISK_RESTING_IN_LEDGER", False)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))  # isolate the limit
    monkeypatch.setenv(AR.RISK_URL_ENV, "http://risk/l5/live_orders.json")
    monkeypatch.setenv(AR.ACCOUNT_CAP_ENV, "40")
    monkeypatch.setenv(AR.ACCOUNT_LANES_ENV, "2")
    limit = D("12.84")                             # drawdown room today
    used = limit - D("2.50")
    monkeypatch.setattr(AR, "fetch_json",
                        lambda url, timeout=3.0: _doc(str(used),
                                                      str(limit)))
    e.account_risk()
    for _ in range(3):
        for s in mk:
            e.b.m(s)
            e.step_market(s)
            assert used + e.own_resting_worst() <= limit
    assert 0 < len(_resting(e, mk)) <= 2 < n


@pytest.mark.parametrize("n", [8, 16, 32])
def test_tracked_ceiling_bounds_the_book_whatever_the_slot_count(
        eng, monkeypatch, n):
    """Production pins PMUS_TWO_SIDED_MAX_TRACKED=6: with N slots the book
    still never holds more than 6 markets (so N > 6 is not usable until
    the owner raises that ceiling)."""
    e, v = eng
    _cfg(e, v, monkeypatch, n, tracked=6)
    for _ in range(3):
        e.select(v.account())
    assert len(e.sports_active()) == 6
    _cfg(e, v, monkeypatch, n)                     # ceiling follows 2N
    for _ in range(3):
        e.select(v.account())
    assert len(e.sports_active()) == n and e.full()
    e.select(v.account())
    assert len(e.sports_active()) == n


@pytest.mark.parametrize("n", [8, 16, 32])
def test_inventory_markets_beyond_the_slots_stay_inside_the_ceiling(
        eng, monkeypatch, n):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, n)
    monkeypatch.setattr(M, "RN1_SLOTS_COUNT_INVENTORY", False)
    for s in mk[:4]:                               # four carry a leg
        m_ = e.b.m(s)
        m_["pos"], m_["cost"] = {"YES": "2", "NO": "0"}, \
            {"YES": "0.90", "NO": "0"}
        m_["orders"]["seed"] = {"side": "YES", "px": "0.45", "qty": "2",
                                "filled": "2", "open": False,
                                "stage": "rn1_open",
                                "placed_at": time.time()}
    for _ in range(4):
        e.select(v.account())
    assert len(e.sports_active()) <= M.MAX_TRACKED == 2 * n
    assert e.slots_used() <= n
    for s in e.sports_active():
        e.step_market(s)
    _bounds(e)


# ------------------------------------------------------------- armed tier
def _armed_cfg(e, v, monkeypatch, n=8):
    mk0 = ALL[:n + 8]
    fairs = {s: "0.495" for s in mk0}              # no side passes 2c
    mk = _cfg(e, v, monkeypatch, n, True, fairs,
              {s: ("0.49", "0.50") for s in mk0})
    return mk[:n], mk[n:]


def test_an_armed_market_is_not_released_on_the_idle_clock(eng,
                                                           monkeypatch):
    e, v = eng
    mk, _w = _armed_cfg(e, v, monkeypatch)
    for s in mk:
        e.b.m(s)
        e.step_market(s)
    for s in mk:
        e.b.m(s)["armed_since"] = time.time() - 900
        e.b.m(s)["idle_since"] = time.time() - 900
        e.step_market(s)
    assert len(e.sports_active()) == 8             # all kept, none resting
    assert _resting(e, mk) == []
    assert all(not e.b.m(s)["orders"] for s in mk)  # no signed traffic


def test_flag_off_the_same_market_is_released_after_120s(eng, monkeypatch):
    e, v = eng
    mk0 = ALL[:16]
    mk = _cfg(e, v, monkeypatch, 8, False, {s: "0.495" for s in mk0},
              {s: ("0.49", "0.50") for s in mk0})[:8]
    e.b.m(mk[0])
    e.step_market(mk[0])
    e.b.m(mk[0])["idle_since"] = time.time() - 900
    e.step_market(mk[0])
    assert e.b.m(mk[0])["done"] and e.b.m(mk[0])["released_flat"]


def test_armed_market_yields_to_a_better_candidate_without_any_cancel(
        eng, monkeypatch, capsys):
    e, v = eng
    mk, wait = _armed_cfg(e, v, monkeypatch)
    cancels = []
    monkeypatch.setattr(e, "_cancel_legs",
                        lambda *a, **k: cancels.append(a))
    for s in mk:
        e.b.m(s)
        e.step_market(s)
        e.b.m(s)["slot_since"] = time.time() - 600
    e.guard.mids[wait[0]] = "0.58"                 # a waiting market: edge
    e.select(v.account())
    e.select(v.account())
    rel = _rows(capsys, "SCALE_RELEASED")
    assert len(rel) == 1 and rel[0]["slug"] in mk
    assert wait[0] in e.sports_active() and cancels == []
    assert len(e.sports_active()) == 8


def test_armed_release_never_touches_inventory_or_resting_markets(
        eng, monkeypatch, capsys):
    e, v = eng
    mk, wait = _armed_cfg(e, v, monkeypatch)
    for i, s in enumerate(mk):
        m_ = e.b.m(s)
        m_["slot_since"] = time.time() - 600
        if i < 4:                                  # inventory
            m_["pos"], m_["cost"] = {"YES": "2", "NO": "0"}, \
                {"YES": "0.90", "NO": "0"}
        else:                                      # a resting opening bid
            m_["orders"]["r" + s] = {"side": "YES", "px": "0.40",
                                     "qty": "2", "open": True,
                                     "stage": "rn1_open",
                                     "placed_at": time.time()}
    monkeypatch.setattr(M, "RN1_SLOTS_COUNT_INVENTORY", True)
    e.guard.mids[wait[0]] = "0.58"
    for _ in range(3):
        e.select(v.account())
    assert _rows(capsys, "SCALE_RELEASED") == []
    assert set(mk) <= set(e.sports_active())       # none of them released
    assert all(not e.b.m(s).get("done") for s in mk)


@pytest.mark.parametrize("block", ["lock", "daily", "loss", "latch"])
def test_nothing_is_released_or_brought_in_under_an_account_block(
        eng, monkeypatch, capsys, block):
    e, v = eng
    mk, wait = _armed_cfg(e, v, monkeypatch)
    for s in mk:
        e.b.m(s)
        e.step_market(s)
        e.b.m(s)["slot_since"] = time.time() - 600
    e.guard.mids[wait[0]] = "0.58"
    if block == "lock":
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    elif block == "daily":
        monkeypatch.setattr(e, "daily_stopped", lambda: True)
    elif block == "loss":
        _meter(e, net="-7.00")
    else:
        e.b.d["safety_latch"] = {"why": "t", "id": "x"}
    e.select(v.account())
    assert _rows(capsys, "SCALE_RELEASED") == []
    assert set(e.sports_active()) == set(mk)


def test_release_rate_is_bounded_per_pass(eng, monkeypatch, capsys):
    e, v = eng
    mk, wait = _armed_cfg(e, v, monkeypatch)
    monkeypatch.setattr(SC, "ARMED_RELEASES_PER_PASS", 2)
    for s in mk:
        e.b.m(s)
        e.step_market(s)
        e.b.m(s)["slot_since"] = time.time() - 600
    for w in wait:
        e.guard.mids[w] = "0.58"
    e.select(v.account())
    e.select(v.account())
    n1 = len(_rows(capsys, "SCALE_RELEASED"))
    assert 1 <= n1 <= 4                            # two passes x 2
    assert len(e.sports_active()) == 8


# ----------------------------------------------------------- inside quote
def _inside_cfg(e, v, monkeypatch, on=True):
    mk = _cfg(e, v, monkeypatch, 8, scale=False,
              fairs={s: "0.50" for s in ALL[:16]},
              books={s: ("0.44", "0.56") for s in ALL[:16]})
    monkeypatch.setattr(SC, "INSIDE", on)
    return mk


def test_inside_off_bids_one_tick_behind_the_touch(eng, monkeypatch):
    e, v = eng
    mk = _inside_cfg(e, v, monkeypatch, on=False)
    e.b.m(mk[0])
    e.step_market(mk[0])
    assert {(sd, px) for sd, px, *_ in _open(e, mk[0])} == \
        {("YES", D("0.43")), ("NO", D("0.43"))}


def test_inside_on_bids_fair_minus_edge_inside_the_spread(eng,
                                                          monkeypatch):
    e, v = eng
    mk = _inside_cfg(e, v, monkeypatch)
    e.b.m(mk[0])
    e.step_market(mk[0])
    od = _open(e, mk[0])
    # conservative fair 0.50 - 2c -> 0.48 (4 ticks inside the 0.44 touch)
    assert {(sd, px) for sd, px, *_ in od} == \
        {("YES", D("0.48")), ("NO", D("0.48"))}
    for sd, px, q, _st in od:
        assert D("0.50") - px >= M.RN1_TF_EDGE_USD and q <= 2
        assert px < D("0.56")                      # never at the ask
    assert sum(px for _sd, px, *_ in od) <= R.PAIR_CAP
    _bounds(e)


def test_inside_never_reaches_the_ask_and_respects_the_pair_cap(
        eng, monkeypatch):
    e, v = eng
    mk = _inside_cfg(e, v, monkeypatch)
    s = mk[0]
    v.books[s] = (D("0.44"), D("0.46"))
    e.guard.mids[s] = "0.55"                       # fair far above the ask
    e.b.m(s)
    e.step_market(s)
    od = dict((sd, px) for sd, px, *_ in _open(e, s))
    assert od.get("YES") == D("0.45")              # one tick under the ask
    assert "NO" not in od
    # holding YES at 0.52: a NO bid may not take the pair over 0.97
    s2 = mk[1]
    v.books[s2] = (D("0.40"), D("0.60"))
    e.guard.mids[s2] = "0.50"
    m2 = e.b.m(s2)
    m2["pos"], m2["cost"] = {"YES": "2", "NO": "0"}, {"YES": "1.04", "NO": "0"}
    e.step_market(s2)
    for sd, px, _q, st in _open(e, s2):
        if sd == "NO":
            assert px + D("0.52") <= R.PAIR_CAP


def test_inside_is_not_used_while_paused_and_needs_a_fair(eng,
                                                          monkeypatch):
    e, v = eng
    mk = _inside_cfg(e, v, monkeypatch)
    s = mk[0]
    e.guard.mids[s] = None
    e.b.m(s)
    e.step_market(s)
    assert _open(e, s) == []                       # no fair: no bid at all


def test_inside_on_a_quarter_cent_book_uses_the_finest_tick(eng,
                                                            monkeypatch):
    e, v = eng
    mk = _inside_cfg(e, v, monkeypatch)
    s = mk[0]
    monkeypatch.setattr(v, "spec", lambda slug: {"tick": D("0.0025"),
                                                 "min_qty": D("1")})
    v.books[s] = (D("0.2575"), D("0.2800"))
    e.guard.mids[s] = "0.2868"
    e.b.m(s)
    e.step_market(s)
    od = dict((sd, px) for sd, px, *_ in _open(e, s))
    assert od.get("YES") == D("0.2650")            # floor(0.2668 / 0.0025)
    assert D("0.2868") - od["YES"] >= M.RN1_TF_EDGE_USD
    assert od["YES"] > D("0.2575")                 # ahead of the touch


# ------------------------------------------------- replenishment / extend
def _pair(e, s, age_s):
    m_ = e.b.m(s)
    m_["pos"], m_["cost"] = {"YES": "2", "NO": "2"}, \
        {"YES": "0.94", "NO": "0.98"}
    now = time.time()
    m_["last_fill_t"] = {"YES": now - 600, "NO": now - age_s}
    return m_


def test_refill_cooldown_holds_the_completed_side_with_the_flag_off(
        eng, monkeypatch, capsys):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, 8, scale=False,
              fairs={s: "0.50" for s in ALL[:16]},
              books={s: ("0.44", "0.56") for s in ALL[:16]})
    monkeypatch.setattr(R, "REFILL_COOLDOWN_S", 60.0)
    monkeypatch.setattr(R, "BALANCED_IS_OPEN", True)
    _pair(e, mk[0], age_s=5)
    e.step_market(mk[0])
    assert {sd for sd, *_ in _open(e, mk[0])} == {"YES"}
    q = _rows(capsys, "RN1_QUOTE")[-1]
    assert q["why"]["NO"] == "refill_cooldown"


def test_pair_reopen_reopens_both_sides_at_once_when_the_edge_holds(
        eng, monkeypatch):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, 8, scale=False,
              fairs={s: "0.50" for s in ALL[:16]},
              books={s: ("0.44", "0.56") for s in ALL[:16]})
    monkeypatch.setattr(R, "REFILL_COOLDOWN_S", 60.0)
    monkeypatch.setattr(R, "BALANCED_IS_OPEN", True)
    monkeypatch.setattr(SC, "PAIR_REOPEN", True)
    _pair(e, mk[0], age_s=5)
    e.step_market(mk[0])
    od = _open(e, mk[0])
    assert {sd for sd, *_ in od} == {"YES", "NO"}
    for _sd, px, q, _st in od:
        assert D("0.50") - px >= M.RN1_TF_EDGE_USD and q <= 2
    _bounds(e)
    # no edge -> no re-open, flag or not
    e.guard.mids[mk[1]] = "0.505"
    v.books[mk[1]] = (D("0.50"), D("0.51"))
    _pair(e, mk[1], age_s=5)
    e.step_market(mk[1])
    assert _open(e, mk[1]) == []


def test_pair_reopen_keeps_the_cooldown_while_a_leg_is_unpaired(
        eng, monkeypatch, capsys):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, 8, scale=False,
              fairs={s: "0.50" for s in ALL[:16]},
              books={s: ("0.44", "0.56") for s in ALL[:16]})
    monkeypatch.setattr(R, "REFILL_COOLDOWN_S", 60.0)
    monkeypatch.setattr(SC, "PAIR_REOPEN", True)
    m_ = e.b.m(mk[0])
    m_["pos"], m_["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.86", "NO": "0"}
    m_["last_fill_t"] = {"YES": time.time() - 5}
    e.step_market(mk[0])
    assert all(st == "two_sided_complete" for *_x, st in _open(e, mk[0]))
    assert _rows(capsys, "RN1_QUOTE")[-1]["why"]["YES"] == "refill_cooldown"


@pytest.mark.parametrize("n", [8, 16, 32])
def test_extend_needs_edge_plus_concentration_premium_and_the_caps(
        eng, monkeypatch, n, capsys):
    """Same-side EXTEND with PMUS_RN1_TF_CONC_USD (existing knob): allowed
    while conservative fair - px >= edge + conc x unpaired-after, up to the
    per-market unpaired cap and the aggregate ceiling; completion stays at
    fair + give inside the pair cap and is never forced."""
    e, v = eng
    mk = _cfg(e, v, monkeypatch, n, scale=False,
              fairs={s: "0.56" for s in ALL[:n + 8]},
              books={s: ("0.48", "0.50") for s in ALL[:n + 8]})[:n]
    monkeypatch.setattr(M, "RN1_TF_CONC_USD", D("0.01"))
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))
    s = mk[0]
    m_ = e.b.m(s)
    m_["pos"], m_["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.94", "NO": "0"}
    e.step_market(s)
    od = {st: (sd, px, q) for sd, px, q, st in _open(e, s)}
    # extend: fair_c 0.555 - 0.47 = 0.085 >= 0.02 + 0.01 x 4
    assert od["rn1_extend"][:2] == ("YES", D("0.47"))
    # completion: NO at min(touch - 1 tick, fair_no + 1c = 0.45), <= cap
    sd, px, q = od["two_sided_complete"]
    assert sd == "NO" and px <= D("0.45") and px + D("0.47") <= R.PAIR_CAP
    # a larger unpaired leg needs a larger edge: 0.02 + 0.01 x 8 > 0.085
    _fill_all(e, v)
    m_["pos"], m_["cost"] = {"YES": "6", "NO": "0"}, {"YES": "2.82", "NO": "0"}
    _past_cooldown(e, [s])
    for o in m_["orders"].values():
        o["open"] = False
    e.step_market(s)
    assert "rn1_extend" not in [st for *_x, st in _open(e, s)]
    assert _rows(capsys, "RN1_QUOTE")[-1]["why"]["YES"] == "tf_negative_ev"
    c = _committed(e, s)
    assert c["unmatched"] <= R.RESIDUAL_CAP_USD and \
        e.rn1_campaign_exposure()["unmatched"] <= UNPAIRED


def test_budget_charges_the_exact_valuation_where_the_engine_has_it(
        eng, monkeypatch):
    """Forward-compatible with release 1c92611cf (exact loss-stop
    valuation): 6 pairs for $4.30 and NO 5 @ 0.45 wanted -- the unpaired-
    cost figure is $0.00 for that bid, the exact worst case is $2.25 off
    the settlement result, and the budget charges the larger."""
    e, v = eng
    mk = _cfg(e, v, monkeypatch, 8)
    m_ = e.b.m(mk[0])
    m_["pos"], m_["cost"] = {"YES": "6", "NO": "6"}, \
        {"YES": "2.30", "NO": "2.00"}
    want = {"YES": None, "NO": {"px": D("0.45"), "qty": D("5"),
                                "role": "extend"}}
    # the earlier figure: the engine flag off (on the integrated tree the
    # engine HAS the exact valuation and it is on by default)
    monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", False, raising=False)
    SC.note_intent(e, M, mk[0], m_, want, [], v.bbo(mk[0]), D("0.01"),
                   time.time())
    old = e._scale["intent"][mk[0]]["cost"]
    assert old < D("2.25")

    def exact(pos, resting):
        y, n = D(str(pos["YES"])), D(str(pos["NO"]))
        usd = {"YES": D(0), "NO": D(0)}
        for r in resting:
            usd[r[0]] += D(str(r[1])) * D(str(r[2]))
        return max(D(0), usd["NO"] - max(D(0), y - n),
                   usd["YES"] - max(D(0), n - y))
    monkeypatch.setattr(R, "resting_loss_add", exact, raising=False)
    monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", True, raising=False)
    SC.note_intent(e, M, mk[0], m_, want, [], v.bbo(mk[0]), D("0.01"),
                   time.time())
    new = e._scale["intent"][mk[0]]["cost"]
    assert new == D("2.25") and new >= old
    # the engine's own function gives the same figure as the stand-in
    monkeypatch.undo()
    _cfg(e, v, monkeypatch, 8)
    assert M.RN1_LOSS_STOP_EXACT and R.resting_loss_add(
        m_["pos"], [("NO", D("0.45"), D("5"), False)]) == D("2.25")
    SC.note_intent(e, M, mk[0], m_, want, [], v.bbo(mk[0]), D("0.01"),
                   time.time())
    assert e._scale["intent"][mk[0]]["cost"] == D("2.25")
    # without the engine flag the earlier figure is used
    monkeypatch.setattr(M, "RN1_LOSS_STOP_EXACT", False, raising=False)
    SC.note_intent(e, M, mk[0], m_, want, [], v.bbo(mk[0]), D("0.01"),
                   time.time())
    assert e._scale["intent"][mk[0]]["cost"] == old


# ---- the allocation FAILS CLOSED (owner, 29 Nov) ------------------------
def _two_pass(e, mk, n=1):
    for _ in range(n):
        for s in mk:
            e.step_market(s)


def _break(monkeypatch, e, what):
    boom = lambda *a, **k: (_ for _ in ()).throw(KeyError("unreadable"))
    if what == "worst_case":
        monkeypatch.setattr(SC, "_book_worst", boom)
    elif what == "unpaired":
        monkeypatch.setattr(SC, "_filled_unmatched", boom)
    elif what == "soccer_adjust":
        monkeypatch.setattr(M, "RN1_SOCCER", True)
        monkeypatch.setattr(SC, "_soccer_adjust", boom)
    elif what == "room":
        monkeypatch.setattr(SC, "rest_room", boom)
    elif what == "null_room":
        monkeypatch.setattr(SC, "rest_room", lambda *a, **k: None)
    elif what == "nan_room":
        monkeypatch.setattr(SC, "rest_room", lambda *a, **k: D("NaN"))
    elif what == "allocate":
        monkeypatch.setattr(SC, "rest_allocation", boom)
    elif what == "intent":
        monkeypatch.setattr(SC, "features", boom)


@pytest.mark.parametrize("what,step", [
    ("worst_case", "worst_case"), ("unpaired", "unpaired"),
    ("soccer_adjust", "soccer_adjust"), ("room", "room"),
    ("null_room", "room"), ("nan_room", "room"),
    ("allocate", "allocate")])
def test_an_allocation_that_cannot_be_computed_withholds_every_opening(
        eng, monkeypatch, capsys, what, step):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, 8)[:8]
    for s in mk:
        e.b.m(s)
    with monkeypatch.context() as mp:
        _break(mp, e, what)
        _two_pass(e, mk, 2)
        assert _resting(e, mk) == []                 # nothing opened
        rep = SC.report(e)
        assert rep["fail_closed"] is True
        assert rep["error"].startswith(step + ":")
        assert rep["rest_room_usd"] is None and rep["rest_allowed"] == 0
        rows = _rows(capsys)
        assert [r["kind"] for r in rows].count("scale_error") == 1
        assert any(r.get("why_YES") == "scale_error" or
                   r.get("why_NO") == "scale_error" or
                   "scale_error" in str(r) for r in rows)
    # recovers by itself on the next successful calculation
    _two_pass(e, mk, 2)
    assert len(_resting(e, mk)) >= 1
    rep = SC.report(e)
    assert rep["error"] is None and rep["fail_closed"] is False
    assert rep["rest_room_usd"] is not None and rep["errors"] == 1
    assert [r["kind"] for r in _rows(capsys)].count("scale_recovered") == 1
    _bounds(e)


def test_an_intent_that_cannot_be_costed_withholds_that_market_only_of_it(
        eng, monkeypatch, capsys):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, 8)[:8]
    for s in mk:
        e.b.m(s)
    real = SC.features
    bad = mk[0]
    monkeypatch.setattr(SC, "features", lambda e_, M_, slug, *a: (
        (_ for _ in ()).throw(KeyError("x")) if slug == bad
        else real(e_, M_, slug, *a)))
    _two_pass(e, mk, 2)
    rest = _resting(e, mk)
    assert bad not in rest and len(rest) >= 1
    rep = SC.report(e)
    assert rep["intent_errors"] == {bad: "intent:KeyError"}
    assert SC.deny_why(e, bad) == "scale_error"
    monkeypatch.setattr(SC, "features", real)
    _past_cooldown(e, mk)
    _two_pass(e, mk, 2)
    assert SC.report(e)["intent_errors"] == {}


def test_an_error_pulls_resting_opening_bids_but_never_a_completion(
        eng, monkeypatch, capsys):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, 8)[:8]
    for s in mk:
        e.b.m(s)
    _two_pass(e, mk, 2)
    rest = _resting(e, mk)
    assert rest
    held = rest[0]
    # one leg of `held` fills: it now works a completion
    for oid, o in list(e.b.m(held)["orders"].items()):
        if o.get("open") and o["side"] == "YES":
            v.orders[oid].update(filled=D(str(o["qty"])), open=False)
    _past_cooldown(e, mk)
    _two_pass(e, mk, 1)
    assert sum(D(str(x)) for x in e.b.m(held)["pos"].values()) > 0
    _break(monkeypatch, e, "worst_case")
    cancels_before = len(getattr(v, "cancelled", []))
    _two_pass(e, mk, 2)
    assert _resting(e, mk) == []          # opening / extension bids pulled
    comp = [st for *_x, st in _open(e, held)]
    assert comp and all(M.is_completion_stage(st) for st in comp)
    assert SC.report(e)["fail_closed"] is True
    assert len(getattr(v, "cancelled", [])) >= cancels_before
    _bounds(e)


def test_a_persistent_error_raises_one_scale_error_event(eng, monkeypatch,
                                                         capsys):
    e, v = eng
    mk = _cfg(e, v, monkeypatch, 8)[:8]
    for s in mk:
        e.b.m(s)
    _break(monkeypatch, e, "worst_case")
    monkeypatch.setattr(SC, "ERROR_ALARM_S", 120.0)
    _two_pass(e, mk, 1)
    st = e._scale
    assert not st.get("err_alarmed")
    st["err_since"] -= 121
    _two_pass(e, mk, 3)
    rows = [r for r in _rows(capsys) if r["kind"] == "SCALE_ERROR"]
    assert len(rows) == 1 and rows[0]["error"].startswith("worst_case:")
    assert rows[0]["lasted_s"] >= 120 and SC.report(e)["error_s"] >= 120


def test_may_rest_itself_never_raises_and_refuses(eng, monkeypatch):
    e, v = eng
    _cfg(e, v, monkeypatch, 8)
    e._scale = {"intent": {}, "alloc": None, "alloc_t": -1e18,
                "denied": 0, "armed_released": 0}
    monkeypatch.setattr(SC, "allocation", lambda *a: (_ for _ in ()).throw(
        RuntimeError("x")))
    assert SC.may_rest(e, M, ALL[0], 1.0) is False
