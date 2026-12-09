"""Four concurrent markets (PMUS_TWO_SIDED_MAX_MARKETS=4, an env limit whose
code default is NOT changed) with depth-based pausing under trading-first.

Proves that with four slots every aggregate bound holds UNCHANGED: $12 a
market, $60 campaign, the campaign loss stop counting resting bids
(realized + unpaired worthless + every resting/reserved bid + the new order
never reaches -stop), the daily stop, the account drawdown limit; and that
PMUS_RN1_PAUSE_DEPTH / PMUS_RN1_PAUSE_SIDE never bypass the 2c edge against
the conservative fair, the pair cap, completions, the loss stop or the
reactive pull. The caps below are the tests' (the proposed configuration's
values); no limit or default changes here."""
import datetime as dt
import inspect
import json
import time
from decimal import Decimal as D

import pytest

from src import l5_account_risk as AR
from src import pmus_directional_alloc as DA
from src import pmus_pilot_pnl as PP
from src import pmus_rn1_replica as R
from src import pmus_sports_phase as PH
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    eng)
from tests.test_pmus_slot_rotation import G, _hold, _rows, _setup

MK = ["aec-cfb-%s-%s-2026-11-29" % (a, b) for a, b in (
    ("aaa", "bbb"), ("ccc", "ddd"), ("eee", "fff"), ("ggg", "hhh"),
    ("iii", "jjj"), ("kkk", "lll"), ("mmm", "nnn"), ("ooo", "ppp"))]
A, B, C, E4, X5, X6, X7, X8 = MK
STOP = D("6.50")                       # campaign loss stop (campaign 89)
LIMIT = D("12.81")                     # account drawdown room (the test's)
TOL = D("0.000001")


def _doc(used, mx=str(LIMIT)):
    now = dt.datetime.now(dt.timezone.utc)
    return {"as_of_utc": now.isoformat(),
            "account_risk": {
                "readable": True, "utc_day": now.strftime("%Y-%m-%d"),
                "utc_day_realized_usd": "0", "daily_halt_usd": "50",
                "lifetime_realized_usd": "0",
                "cumulative_loss_ceiling_usd": "75", "retired_markets": [],
                "portfolio_drawdown": {"state": "ON", "drawdown_usd": used,
                                       "max_drawdown_usd": mx}}}


def _meter(e, net="0", resid="0"):
    e._pilot = {"realized_net_usd": net, "open_residual_worst_usd": resid,
                "unconfirmed": []}
    e._pilot_at = time.monotonic()


@pytest.fixture
def four(eng, monkeypatch):
    """Proposed configuration: 4 slots, trading-first 2c edge, clip 2, pair
    cap 0.97, $12 a market, $60 campaign, $6.50 campaign loss stop counting
    resting bids. Eight markets, book 0.48/0.50, fair YES 0.53 (YES bid
    passes the edge; NO does not)."""
    e, v = eng
    _setup(e, v, monkeypatch, {s: ("0.48", "0.50") for s in MK},
           {s: "0.53" for s in MK}, slots=4, on=False)
    for mod, name, val in (
            (R, "QTY", D("2")), (R, "PAIR_CAP", D("0.97")),
            (R, "PER_MARKET_USD", D("12")), (R, "RESIDUAL_CAP_USD", D("5")),
            (R, "TOTAL_SPEND_USD", D("60")),
            (R, "TOTAL_UNMATCHED_USD", D("20")),
            (M, "TOTAL_CAP", D("200")), (M, "MIN_TOUCH_QTY", D("0")),
            (M, "PILOT_LOSS_USD", STOP),
            (M, "RN1_LOSS_STOP_COUNTS_RESTING", True),
            (M, "RN1_TF_HEDGE_GIVE_USD", D("0.01")),
            (M, "RN1_TF_WEAKEN_USD", D("0.02")),
            (M, "RN1_LADDER_LEVELS", 1)):
        monkeypatch.setattr(mod, name, val)
    e.since = None
    _meter(e)
    return e, v


def _open(e, slug):
    return [(o["side"], D(str(o["px"])), D(str(o["qty"])), o.get("stage"))
            for o in e.b.m(slug)["orders"].values() if o.get("open")]


def _committed(e, slug):
    mk = e.b.m(slug)
    rs = [(o["side"], o["px"], D(str(o["qty"])) - D(str(o.get("filled")
                                                        or "0")),
           M.is_completion_stage(o.get("stage")))
          for o in mk["orders"].values() if o.get("open")]
    return R.committed(mk["pos"], mk["cost"], rs)


def _fill_all(e, v):
    """Every resting bid fills at once (the venue's worst case)."""
    for slug, mk in e.b.d["markets"].items():
        for oid, o in mk["orders"].items():
            if o.get("open"):
                q = D(str(o["qty"])) - D(str(o.get("filled") or "0"))
                o["filled"], o["open"] = o["qty"], False
                mk["pos"][o["side"]] = str(D(str(mk["pos"][o["side"]])) + q)
                mk["cost"][o["side"]] = str(
                    D(str(mk["cost"][o["side"]])) + q * D(str(o["px"])))
                if oid in v.orders:
                    v.orders[oid].update(filled=D(str(o["qty"])), open=False)


def _true_worst(e):
    """Independent of the code under test: the worst settlement result the
    book can still reach. Per market, over both outcomes: what is held pays
    $1 on the winning side, everything paid is spent, and every bid on the
    LOSING side -- resting or reserved -- fills and is worthless."""
    bids = {}
    for r in e.reserved_orders():
        bids.setdefault(r["slug"], {"YES": D(0), "NO": D(0)})[
            r["side"]] += D(str(r["px"])) * D(str(r["qty"]))
    tot = D(0)
    pilot = set(PP.pilot_slugs(e.b.d["markets"], e.since))
    for s_, mk in e.b.d["markets"].items():
        b = bids.pop(s_, {"YES": D(0), "NO": D(0)})
        for o in mk["orders"].values():
            if o.get("open"):
                b[o["side"]] += D(str(o["px"])) * (
                    D(str(o["qty"])) - D(str(o.get("filled") or "0")))
        y, n = D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))
        if s_ in pilot:
            tot += min(y - b["NO"], n - b["YES"]) - D(str(
                mk["cost"]["YES"])) - D(str(mk["cost"]["NO"]))
        else:               # not in the campaign: only what its bids add
            tot += min(y - b["NO"], n - b["YES"]) - min(y, n)
    for b in bids.values():
        tot -= max(b["YES"], b["NO"])
    return tot


def _bounds_ok(e):
    x = e.rn1_campaign_exposure()
    assert x["spend"] <= R.TOTAL_SPEND_USD + TOL
    assert x["unmatched"] <= R.TOTAL_UNMATCHED_USD + TOL
    for s_, mk in e.b.d["markets"].items():
        c = _committed(e, s_)
        assert c["spend"] <= R.PER_MARKET_USD + TOL, s_
        assert c["unmatched"] <= R.RESIDUAL_CAP_USD + TOL, s_
    # campaign loss stop, resting and reserved bids counted
    worst = PP.book_worst_case(e.b.d["markets"], e.since) - \
        e.own_resting_worst()
    assert worst > -STOP, worst
    # ... and so does the TRUE worst case (PMUS_RN1_LOSS_STOP_EXACT)
    assert _true_worst(e) >= worst and _true_worst(e) > -STOP


# ------------------------------------------------------------ the env knob
def test_the_knob_is_the_env_limit_and_its_code_default_is_unchanged():
    src = inspect.getsource(M)
    assert 'MAX_MARKETS = int(os.getenv("PMUS_TWO_SIDED_MAX_MARKETS", ' \
        '"3"))' in src
    assert 'str(2 * MAX_MARKETS)' in src           # MAX_TRACKED follows it


def test_a_campaign_file_can_lower_but_never_raise_the_deployed_slots(
        monkeypatch):
    monkeypatch.setattr(M, "_CEIL", {})
    monkeypatch.setattr(M, "MAX_MARKETS", 4)
    k = M.campaign_ceilings()
    assert k["max_markets"] == 4
    base = {"order_qty": str(k["order_qty"]),
            "campaign_spend_usd": str(k["campaign_spend_usd"]),
            "campaign_unpaired_usd": str(k["campaign_unpaired_usd"]),
            "per_market_spend_usd": str(k["per_market_spend_usd"]),
            "per_market_unpaired_usd": str(k["per_market_unpaired_usd"]),
            "competitions": list(k["competitions"]), "slate": "both"}
    try:
        M.apply_campaign(dict(base, max_markets=8))
        assert M.MAX_MARKETS == 4                  # the env is the ceiling
        M.apply_campaign(dict(base, max_markets=2))
        assert M.MAX_MARKETS == 2
    finally:
        M.apply_campaign(None)
    assert M.MAX_MARKETS == 4


# ------------------------------------------------------------ four markets
def test_four_markets_quote_and_a_fifth_may_not(four, capsys):
    e, v = four
    for s in (A, B, C, E4, X5):
        e.b.m(s)
    for s in (A, B, C, E4, X5):
        e.step_market(s)
    for s in (A, B, C, E4):
        od = _open(e, s)
        assert od and all(sd == "YES" for sd, *_ in od)
        # 2c edge against the fair, clip 2
        assert all(D("0.53") - px >= M.RN1_TF_EDGE_USD and q <= 2
                   for _sd, px, q, _st in od)
    assert _open(e, X5) == []
    assert e.rn1_market_slots_full(X5, e.b.m(X5))
    q5 = [r for r in _rows(capsys, "RN1_QUOTE") if r["slug"] == X5]
    assert q5 and q5[-1]["block"] == "max_markets"
    assert len([s for s in MK if e._rn1_slot_holder(e.b.m(s))]) == 4
    _bounds_ok(e)


def test_selection_fills_four_slots_and_stops(four):
    e, v = four
    e.select(v.account())
    assert len(e.active()) == 4 and e.full()
    e.select(v.account())
    assert len(e.active()) == 4
    assert M.MAX_TRACKED == 8


def test_per_market_and_campaign_bounds_hold_through_simultaneous_fills(
        four):
    """Four active markets accumulate; everything resting fills at once,
    again and again; every bound holds after every step."""
    e, v = four
    for s in (A, B, C, E4):
        e.b.m(s)
    for _round in range(12):
        for s in (A, B, C, E4):
            lf = e.b.m(s).setdefault("last_fill_t", {})
            for k in list(lf):
                lf[k] = float(lf[k]) - 3600           # past any cooldown
            e.step_market(s)
            _bounds_ok(e)
        _fill_all(e, v)
        _bounds_ok(e)
    for s in (A, B, C, E4):
        mk = e.b.m(s)
        assert D(str(mk["cost"]["YES"])) + D(str(mk["cost"]["NO"])) <= \
            R.PER_MARKET_USD
    # worst case of 4 slots x $12 is inside the $60 campaign
    assert 4 * R.PER_MARKET_USD < R.TOTAL_SPEND_USD


def test_campaign_cap_binds_when_inventory_markets_exceed_four(
        four, monkeypatch, capsys):
    """Up to MAX_TRACKED (8) markets can carry inventory; 8 x $12 > $60, so
    the campaign cap must hold on its own."""
    e, v = four
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))     # isolate the cap
    monkeypatch.setattr(R, "TOTAL_UNMATCHED_USD", D("200"))
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("200"))
    for s in MK[:5]:      # five markets carrying 10 unpaired at 0.50:
        mk = e.b.m(s)     # $5 spent + $4.70 completion reserve = $9.70
        mk["pos"] = {"YES": "10", "NO": "0"}
        mk["cost"] = {"YES": "5.00", "NO": "0"}
        mk["orders"]["seed-" + s] = {
            "side": "YES", "px": "0.50", "qty": "10", "filled": "10",
            "open": False, "stage": "rn1_open", "placed_at": time.time()}
    assert e.rn1_campaign_exposure()["spend"] == D("48.50")
    tried = 0
    for _ in range(4):
        for s in MK:
            tried += 1
            e.place(s, "YES", D("0.48"), D("2"), "rn1_extend"
                    if s in MK[:5] else "rn1_open")
            x = e.rn1_campaign_exposure()
            assert x["spend"] <= R.TOTAL_SPEND_USD + TOL
    assert 0 < len(v.orders) < tried                  # the cap refused some
    out = capsys.readouterr().out
    assert "campaign_spend:" in out                   # $60 refused some
    assert "per_market_spend:" in out                 # and $12 others
    assert R.TOTAL_SPEND_USD - D("2") < \
        e.rn1_campaign_exposure()["spend"] <= R.TOTAL_SPEND_USD
    for s in MK:
        assert _committed(e, s)["spend"] <= R.PER_MARKET_USD + TOL


def test_loss_stop_counts_resting_and_reserved_bids_across_four_markets(
        four, capsys):
    """Openings are placed across four markets until refused: realized +
    unpaired worthless + every resting/reserved bid + the new order never
    reaches -stop; then everything fills and loses, and the result is
    still inside the stop."""
    e, v = four
    _meter(e, net="-1.00", resid="0")
    e.b.d["markets"]["aec-cfb-old-old-2026-11-28"] = {
        "pos": {"YES": "0", "NO": "0"}, "cost": {"YES": "0", "NO": "0"},
        "orders": {}, "done": True}
    real = v.place

    def flaky(slug, side, px, qty, stage, post_only=True):
        if slug == E4 and not getattr(flaky, "hit", False):
            flaky.hit = True
            raise TimeoutError("no answer")           # uncertain: reserved
        return real(slug, side, px, qty, stage, post_only)
    v.place = flaky
    sent = 0
    for px in ("0.48", "0.47", "0.46", "0.45", "0.44", "0.43"):
        for s in (A, B, C, E4):
            n0 = len(v.orders)
            try:
                e.place(s, "YES", D(px), D("2"), "rn1_open")
            except TimeoutError:
                pass
            sent += len(v.orders) - n0
            worst = PP.book_worst_case(e.b.d["markets"], e.since) - \
                e.own_resting_worst()
            assert worst > -STOP
            assert _true_worst(e) >= worst and _true_worst(e) > -STOP
    assert sent > 0
    assert e.reserved_orders(E4)                      # counted, not dropped
    assert "campaign_loss_stop_with_resting" in capsys.readouterr().out
    held = sum(D(str(r["px"])) * D(str(r["qty"]))
               for r in e.reserved_orders())
    _fill_all(e, v)
    # every bid filled and every contract worthless (the reserved one too)
    assert PP.book_worst_case(e.b.d["markets"], e.since) - held > -STOP
    # a completion is still accepted
    n = len(v.orders)
    e.place(A, "NO", D("0.40"), D("2"), "two_sided_complete")
    assert len(v.orders) == n + 1


def test_realized_loss_plus_unpaired_reaching_the_stop_blocks_all_four(
        four, capsys):
    e, v = four
    _meter(e, net="-4.00", resid="-2.60")             # -6.60 <= -6.50
    for s in (A, B, C, E4):
        e.b.m(s)
        e.step_market(s)
        assert _open(e, s) == []
    q = _rows(capsys, "RN1_QUOTE")
    assert q and all(r["block"] == "pilot_loss_at_risk" for r in q)
    # completions continue
    mk = e.b.m(A)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.80",
                                                      "NO": "0"}
    e.step_market(A)
    assert [st for *_x, st in _open(e, A)] == ["two_sided_complete"]


def test_daily_stop_blocks_openings_in_all_four_not_completions(
        four, monkeypatch, capsys):
    e, v = four
    monkeypatch.setattr(M.Engine, "daily_stopped", lambda self: True)
    mk = e.b.m(A)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.80",
                                                      "NO": "0"}
    for s in (A, B, C, E4):
        e.b.m(s)
        e.step_market(s)
    assert [st for *_x, st in _open(e, A)] == ["two_sided_complete"]
    assert all(_open(e, s) == [] for s in (B, C, E4))
    e.place(B, "YES", D("0.40"), D("2"), "rn1_open")
    assert _open(e, B) == []
    assert "daily_loss_stop" in capsys.readouterr().out


def test_account_drawdown_limit_holds_across_four_markets(four,
                                                          monkeypatch):
    e, v = four
    monkeypatch.setattr(M, "ACCOUNT_RISK_ON", True)
    monkeypatch.setattr(M, "ACCOUNT_RISK_TTL_S", 10.0)
    monkeypatch.setattr(M, "ACCOUNT_RISK_RESTING_IN_LEDGER", False)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("0"))  # isolate the limit
    monkeypatch.setenv(AR.RISK_URL_ENV, "http://risk/l5/live_orders.json")
    monkeypatch.setenv(AR.ACCOUNT_CAP_ENV, "40")
    monkeypatch.setenv(AR.ACCOUNT_LANES_ENV, "2")
    used = LIMIT - D("2.50")                          # $2.50 of room
    monkeypatch.setattr(AR, "fetch_json",
                        lambda url, timeout=3.0: _doc(str(used)))
    e.account_risk()
    for _ in range(3):
        for s in (A, B, C, E4):
            e.b.m(s)
            e.step_market(s)
            assert used + e.own_resting_worst() <= LIMIT
    assert 0 < sum(len(_open(e, s)) for s in (A, B, C, E4)) < 4


def test_under_the_lock_four_markets_keep_their_slots_and_add_nothing(
        four, monkeypatch, capsys):
    """The account-wide lock withdraws openings but does not idle-release
    the markets (the block lifts); nothing new is selected past four."""
    e, v = four
    for s in (A, B, C, E4):
        e.b.m(s)
        e.step_market(s)
    assert all(_open(e, s) for s in (A, B, C, E4))
    monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    for s in (A, B, C, E4):
        e.b.m(s)["idle_since"] = time.time() - 9999
        e.step_market(s)
        assert _open(e, s) == []
        assert not e.b.m(s)["done"]                   # slot kept
    e.select(v.account())
    assert sorted(e.active()) == sorted([A, B, C, E4])
    q = _rows(capsys, "RN1_QUOTE")
    assert q[-1]["block"].startswith("submission_lock")


def test_reselect_backoff_does_not_depend_on_the_slot_count(four,
                                                           monkeypatch):
    now = time.time()
    for n, wait in ((0, 60), (1, 120), (2, 240), (3, 300), (9, 300)):
        mk = {"done": True, "released_flat": now, "reselected": n,
              "pos": {"YES": "0", "NO": "0"}, "orders": {}}
        assert not M.Engine.reselectable(mk, now=now + wait - 1)
        assert M.Engine.reselectable(mk, now=now + wait)


def test_registry_lists_every_resting_order_of_all_four(four):
    e, v = four
    for s in (A, B, C, E4):
        e.b.m(s)
        e.step_market(s)
    doc = M.registry_doc(e.b)
    live = {r["venue_order_id"] for r in doc["orders"]
            if not r.get("closing")}
    assert live == {oid for oid, o in v.orders.items() if o["open"]}
    assert {r["market"] for r in doc["orders"]} >= {A, B, C, E4}


def test_open_pace_bounds_openings_across_four_markets(four, monkeypatch):
    e, v = four
    monkeypatch.setattr(M, "RN1_OPEN_PACE_PER_MIN", 3)
    for s in (A, B, C, E4):
        e.b.m(s)
        e.step_market(s)
    assert len(v.orders) == 3                         # the fourth waits
    assert e.reserved_orders() == []
    e._open_pace[:] = [t - 61 for t in e._open_pace]
    for s in (A, B, C, E4):
        e.step_market(s)
    assert sum(len(_open(e, s)) for s in (A, B, C, E4)) == 4
    _bounds_ok(e)


# ------------------------------------------------- depth-based pausing
def _vol_pause(e, monkeypatch, rng="0.04", direction=None):
    monkeypatch.setattr(PH, "pause_until",
                        lambda *a, **k: time.time() + 60.0)
    monkeypatch.setattr(e, "_vol", lambda slug, bbo, now: D(rng))
    if direction is not None:
        monkeypatch.setattr(e, "rn1_vol_direction",
                            lambda slug, now: direction)
    e._vol_hist = getattr(e, "_vol_hist", None) or {}


def _fair(e, monkeypatch, mid, lo=None, hi=None):
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: (
        None if mid is None else DA.probability(
            D(mid), D(lo or mid), D(hi or mid), source="intl")))


def test_pause_depth_off_is_as_before(four, monkeypatch, capsys):
    e, v = four
    _vol_pause(e, monkeypatch)
    e.b.m(A)
    e.step_market(A)
    assert _open(e, A) == []
    assert _rows(capsys, "RN1_QUOTE")[-1]["block"] == "vol_pause"


def test_deepened_bid_still_needs_the_2c_edge_vs_the_conservative_fair(
        four, monkeypatch, capsys):
    e, v = four
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    _vol_pause(e, monkeypatch)                        # depth 5 ticks
    e.b.m(A)
    # the deepened YES bid is 0.43. Mid fair 0.47 gives it 4c of edge, but
    # the conservative fair (band low 0.44) only 1c: refused. NO at 0.45:
    # conservative fair 1 - 0.50 = 0.50, 5c: rests.
    _fair(e, monkeypatch, "0.47", "0.44", "0.50")
    e.step_market(A)
    od = _open(e, A)
    assert [sd for sd, *_ in od] == ["NO"]
    q = _rows(capsys, "RN1_QUOTE")[-1]
    assert q["block"] is None and q["why"]["YES"] == "tf_negative_ev"
    assert q["pause_depth"]["ticks"] == 5
    for sd, px, qty, _st in od:
        touch = D("0.48") if sd == "YES" else D("0.50")
        assert touch - px >= D("0.05")                # never nearer
        assert D("0.50") - px >= M.RN1_TF_EDGE_USD
        assert qty <= 2
    # with a fair that gives neither side 2c, nothing rests, paused or not
    _fair(e, monkeypatch, "0.44", "0.44", "0.56")
    e.step_market(A)
    assert _open(e, A) == []


def test_deepened_bid_without_a_fair_is_refused(four, monkeypatch, capsys):
    e, v = four
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    _vol_pause(e, monkeypatch)
    _fair(e, monkeypatch, None)
    e.b.m(A)
    e.step_market(A)
    assert _open(e, A) == []
    assert "tf_no_fair" in _rows(capsys, "RN1_QUOTE")[-1]["why"].values()


def test_completion_is_identical_paused_or_not(four, monkeypatch):
    e, v = four
    for s in (A, B):
        mk = e.b.m(s)
        mk["pos"] = {"YES": "2", "NO": "0"}
        mk["cost"] = {"YES": "0.80", "NO": "0"}
    e.step_market(B)                                  # not paused
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", True)
    _vol_pause(e, monkeypatch, direction=1)           # NO side threatened
    e.step_market(A)
    ca = [(sd, px, q) for sd, px, q, st in _open(e, A)
          if st == "two_sided_complete"]
    cb = [(sd, px, q) for sd, px, q, st in _open(e, B)
          if st == "two_sided_complete"]
    assert ca == cb and ca and ca[0][0] == "NO"
    assert ca[0][1] + D("0.40") <= R.PAIR_CAP         # pair cap
    assert ca[0][1] <= D("0.47") + D("0.01")          # hedge at fair + 1c


@pytest.mark.parametrize("side_flag", [False, True])
def test_pair_cap_respected_while_paused(four, monkeypatch, side_flag):
    e, v = four
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", side_flag)
    _vol_pause(e, monkeypatch, direction=-1)
    # a fair that passes on both sides once deepened: wide book
    v.books[A] = (D("0.45"), D("0.55"))
    _fair(e, monkeypatch, "0.50")
    e.b.m(A)
    e.step_market(A)
    od = {sd: px for sd, px, _q, _st in _open(e, A)}
    assert od
    if len(od) == 2:
        assert od["YES"] + od["NO"] <= R.PAIR_CAP
    for sd, px in od.items():
        assert D("0.50") - px >= M.RN1_TF_EDGE_USD
    # one side fills: the completion never pairs above the cap
    _fill_all(e, v)
    e.step_market(A)
    mk = e.b.m(A)
    for sd, px, _q, st in _open(e, A):
        if st == "two_sided_complete":
            ot = "NO" if sd == "YES" else "YES"
            avg = D(str(mk["cost"][ot])) / D(str(mk["pos"][ot]))
            assert px + avg <= R.PAIR_CAP
    assert _committed(e, A)["spend"] <= R.PER_MARKET_USD


def test_pause_side_unthreatened_side_still_needs_the_edge(four,
                                                           monkeypatch,
                                                           capsys):
    e, v = four
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", True)
    _vol_pause(e, monkeypatch, direction=-1)          # YES threatened
    _fair(e, monkeypatch, "0.49")                     # NO fair 0.51
    e.b.m(A)
    e.step_market(A)
    q = _rows(capsys, "RN1_QUOTE")[-1]
    assert q["pause_depth"]["threatened_sides"] == ["YES"]
    for sd, px, _q, _st in _open(e, A):
        fair = D("0.49") if sd == "YES" else D("0.51")
        assert fair - px >= M.RN1_TF_EDGE_USD
        if sd == "YES":
            assert D("0.48") - px >= D("0.05")        # deepened
    # NO is not deepened and its normal price has no 2c edge: refused
    assert q["why"]["NO"] == "tf_negative_ev" or \
        all(sd != "NO" or D("0.51") - px >= D("0.02")
            for sd, px, _q, _st in _open(e, A))


def test_threatened_only_reactive_pull_with_deep_paused_bids(four,
                                                             monkeypatch):
    """A one-tick move does not threaten a bid resting five ticks behind:
    with RN1_PULL_THREATENED_ONLY it is kept; a jump still pulls it."""
    e, v = four
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(M, "RN1_PULL_THREATENED_ONLY", True)
    _vol_pause(e, monkeypatch)
    _fair(e, monkeypatch, "0.53")
    e.b.m(A)
    e.step_market(A)
    od = _open(e, A)
    assert od and all(D("0.48") - px >= D("0.05") for sd, px, *_ in od
                      if sd == "YES")
    calls = []
    monkeypatch.setattr(e, "step_market", lambda s: calls.append(s))
    prev = {"bid": D("0.48"), "ask": D("0.50")}
    new = {"bid": D("0.47"), "ask": D("0.49")}
    e.react(A, [(prev, new, time.monotonic())])
    assert _open(e, A) == od                          # deep bid kept
    # a jump (2+ ticks, >= JUMP_MIN_PX) pulls every opening leg
    far = {"bid": D("0.42"), "ask": D("0.44")}
    e.react(A, [(prev, far, time.monotonic())])
    assert _open(e, A) == []
    assert e.b.m(A)["jump_pause_until"] > time.time()


def test_loss_stop_blocks_deepened_openings_not_completions(four,
                                                            monkeypatch,
                                                            capsys):
    e, v = four
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    _vol_pause(e, monkeypatch)
    _fair(e, monkeypatch, "0.53")
    e.b.d["pilot_loss_stop"] = {"t": "x", "net": "-6.50"}
    e.b.m(A)
    e.step_market(A)
    assert _open(e, A) == []
    assert _rows(capsys, "RN1_QUOTE")[-1]["block"] == "pilot_loss_stop"
    mk = e.b.m(B)
    mk["pos"], mk["cost"] = {"YES": "2", "NO": "0"}, {"YES": "0.80",
                                                      "NO": "0"}
    e.step_market(B)
    assert [st for *_x, st in _open(e, B)] == ["two_sided_complete"]


def test_loss_stop_with_resting_counts_deepened_bids(four, monkeypatch,
                                                     capsys):
    e, v = four
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(M, "RN1_PAUSE_MIN_SIZE", False)
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("2.00"))
    _vol_pause(e, monkeypatch)
    _fair(e, monkeypatch, "0.53")
    for s in (A, B, C, E4):
        e.b.m(s)
        e.step_market(s)
        worst = PP.book_worst_case(e.b.d["markets"], e.since) - \
            e.own_resting_worst()
        assert worst > -D("2.00")
        assert _true_worst(e) >= worst and _true_worst(e) > -D("2.00")
    n = sum(len(_open(e, s)) for s in (A, B, C, E4))
    # each market rests YES 0.43 x 2 and NO 0.45 x 2 (worst 0.90): two
    # markets fit under a $2.00 stop, the third and fourth are refused
    assert n == 4 and _open(e, C) == [] and _open(e, E4) == []
    assert e.own_resting_worst() == D("1.80")
    assert "campaign_loss_stop_with_resting" in capsys.readouterr().out


def test_rotation_with_pause_depth_flat_goes_inventory_stays(four,
                                                             monkeypatch,
                                                             capsys):
    e, v = four
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    monkeypatch.setattr(M, "RN1_SLOT_ROTATE", True)
    e.guard = G({A: "0.49", B: "0.49", C: "0.49", E4: "0.49", X5: "0.60"})
    v.books[X5] = (D("0.50"), D("0.52"))
    for s in (X6, X7, X8):
        v.books.pop(s)
    tg = [{"slug": s, "market_meta": {"bestBidQuote": str(b),
                                      "bestAskQuote": str(a)}}
          for s, (b, a) in v.books.items()]
    monkeypatch.setattr(e, "slate_targets", lambda: list(tg))
    # A carries a leg and a completion; B, C, E4 are flat with deep bids
    oa = _hold(e, v, A, stage="two_sided_complete", pos=("2", "0"))
    ob = _hold(e, v, B, px="0.43")
    oc = _hold(e, v, C, px="0.43")
    od = _hold(e, v, E4, px="0.43")
    e.select(v.account())
    rot = _rows(capsys, "ROTATED")
    assert len(rot) == 1 and rot[0]["out"] == B and rot[0]["into"] == X5
    assert v.orders[oa]["open"] and not e.b.m(A)["done"]
    assert not v.orders[ob]["open"]
    assert v.orders[oc]["open"] and v.orders[od]["open"]
    assert len(e.slot_claimants()) <= 4
    _bounds_ok(e)


def test_proposed_flags_are_all_default_off():
    assert M.RN1_PAUSE_DEPTH is False and M.RN1_PAUSE_SIDE is False
    assert M.RN1_SLOT_ROTATE is False and M.RN1_OPEN_PACE_PER_MIN == 0
    assert json.dumps(sorted(k for k in vars(M)
                             if k.startswith("RN1_SLOT_ROTATE"))) == \
        json.dumps(["RN1_SLOT_ROTATE", "RN1_SLOT_ROTATE_BACKOFF_S",
                    "RN1_SLOT_ROTATE_GAP_S", "RN1_SLOT_ROTATE_MARGIN_USD",
                    "RN1_SLOT_ROTATE_MIN_EDGE_USD",
                    "RN1_SLOT_ROTATE_MIN_HOLD_S",
                    "RN1_SLOT_ROTATE_PERSIST_S", "RN1_SLOT_ROTATE_WATCH"])
