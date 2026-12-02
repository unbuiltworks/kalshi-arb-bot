"""PMUS_BEST_BID_ACQ_SIMPLE (default 0 = off): the simplified favorite
acquisition profile -- identify the favourite, rest a small maker bid at or
below the best bid (adaptive price), repeat; economical fractional hedge.
Fair-value gates unchanged by default; the default-off economic switches
PMUS_BEST_BID_ACQ_FRESH_FAIR / _SKIP_NOT_CHEAP / _MIN_EDGE are tested
separately. Fractional contract and notional clips, fail closed on invalid
configuration. Every safety gate unchanged: the $1 joint residual cap, no fair ->
nothing new, submission lock, loss stops, halts, maker-only. Also PMUS
netting / average cost with fractional fills (pure). No network, no orders,
no money."""
import collections
import os
import subprocess
import sys
from decimal import Decimal as D

import pytest

from src import pmus_pilot_pnl as PP
from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, _fill, bb  # noqa: F401
from tests.test_pmus_best_bid_acquisition import _committed, _mode
from tests.test_pmus_best_bid_pair_admit import \
    test_one_dollar_residual_cap_holds_under_stress as _cap_stress
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged, resting)

# fresh fair 0.55, conservative YES bound 0.50 (a 5c haircut)
WIDE_YES = dict(PROB, p=D("0.55"), lo=D("0.50"), hi=D("0.60"))


def _simple(monkeypatch, edge="0.01", clip="1", min_qty="1", pair=True,
            v=None, fresh=True, skip=True, usd=None):
    """The profile; fresh/skip = the two default-off economic switches
    (most behaviour tests use the relaxed economics so the touch admits)."""
    _mode(monkeypatch, "favorite", pair=pair)
    monkeypatch.setattr(M, "BEST_BID_ACQ_SIMPLE", True)
    monkeypatch.setattr(M, "BEST_BID_ACQ_MIN_EDGE", D(edge))
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP", D(clip))
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP_USD",
                        None if usd is None else usd)
    monkeypatch.setattr(M, "BEST_BID_ACQ_FRESH_FAIR", fresh)
    monkeypatch.setattr(M, "BEST_BID_ACQ_SKIP_NOT_CHEAP", skip)
    if v is not None:
        spec = v.spec
        monkeypatch.setattr(v, "spec", lambda slug: dict(
            spec(slug), min_qty=D(min_qty)))


class _G:
    """intl guard stand-in: a fixed verdict for every price."""

    def __init__(self, why=None):
        self.why = why
        self.stats = collections.defaultdict(int)

    def verdict(self, slug, prices, tick):
        return {"ok": self.why is None, "why": self.why or "intl_confirms"}


# ------------------------------------------------------------- default off
def test_default_off_and_clip_parsing_never_crashes():
    if os.getenv("PMUS_BEST_BID_ACQ_SIMPLE") is None:
        assert M.BEST_BID_ACQ_SIMPLE is False
        assert M._bb_simple() is False
    if os.getenv("PMUS_BEST_BID_ACQ_MIN_EDGE") is None:
        assert M.BEST_BID_ACQ_MIN_EDGE == M.BEST_BID_MIN_EDGE_USD
    if os.getenv("PMUS_BEST_BID_ACQ_PAIR_CAP") is None:
        assert M.BEST_BID_ACQ_PAIR_CAP == R.PAIR_CAP
    if os.getenv("PMUS_BEST_BID_ACQ_FRESH_FAIR") is None:
        assert M.BEST_BID_ACQ_FRESH_FAIR is False
    if os.getenv("PMUS_BEST_BID_ACQ_SKIP_NOT_CHEAP") is None:
        assert M.BEST_BID_ACQ_SKIP_NOT_CHEAP is False
    if os.getenv("PMUS_BEST_BID_ACQ_CLIP_USD") is None:
        assert M.BEST_BID_ACQ_CLIP_USD is None
    # whole contracts unless the simple profile is on; never raises
    assert M._bb_acq_clip(None, False) == 1
    assert M._bb_acq_clip("2", False) == 2
    assert M._bb_acq_clip("0.2", False) == 1
    assert M._bb_acq_clip("junk", False) == 1
    assert M._bb_acq_clip("0.2", True) == D("0.20")
    assert M._bb_acq_clip("0.237", True) == D("0.23")
    # simple profile: FAIL CLOSED on an invalid value (None = no quote)
    for bad in ("0.001", "-1", "0", "junk", "nan", "inf", " "):
        assert M._bb_acq_clip(bad, True) is None, bad
    assert M._bb_acq_usd(None) is None and M._bb_acq_usd("") is None
    assert M._bb_acq_usd("0.20") == D("0.20")
    for bad in ("0", "-0.1", "x", "nan", "inf"):
        assert M._bb_acq_usd(bad) == "invalid", bad


def test_fractional_clip_env_does_not_crash_at_import():
    env = dict(os.environ, PMUS_BEST_BID_ACQ_CLIP="0.2",
               PMUS_BEST_BID_ACQ="favorite", PMUS_BEST_BID_ACQ_SIMPLE="1")
    code = ("from src import pmus_sports_two_sided as M;"
            "print(M.BEST_BID_ACQ_CLIP, M._bb_simple())")
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=os.path
                         .dirname(os.path.dirname(os.path.abspath(__file__))),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.split()[-2:] == ["0.20", "True"]
    # invalid values: the import succeeds, logs, and the profile fails closed
    for k, val in (("PMUS_BEST_BID_ACQ_CLIP", "abc"),
                   ("PMUS_BEST_BID_ACQ_CLIP", "-0.2"),
                   ("PMUS_BEST_BID_ACQ_CLIP_USD", "0"),
                   ("PMUS_BEST_BID_ACQ_CLIP_USD", "ten")):
        env2 = dict(env, **{k: val})
        o2 = subprocess.run([sys.executable, "-c", code], env=env2,
                            cwd=os.path.dirname(os.path.dirname(
                                os.path.abspath(__file__))),
                            capture_output=True, text=True, timeout=120)
        assert o2.returncode == 0, (k, val, o2.stderr[-2000:])
        assert "BEST_BID_ACQ_CONFIG_INVALID" in o2.stdout, (k, val)


def test_flag_off_is_a_no_op(bb, monkeypatch, capsys):
    """Simple off: the favorite path never reaches the simple helpers and
    refuses the edge-failing touch exactly as before."""
    e, v, box = bb
    _mode(monkeypatch, "favorite")

    def boom(*a, **k):
        raise AssertionError("simple profile reached with the flag off")
    for name in ("best_bid_admit_simple", "best_bid_qty_frac",
                 "_bb_simple_raise", "_bb_acq_depth"):
        monkeypatch.setattr(e, name, boom)
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.53"), D("0.55")
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == []
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["why"]["YES"] == "bb_negative_edge"
    assert "simple" not in q["acq"]


def test_simple_needs_favorite_and_the_single_level_path(monkeypatch):
    monkeypatch.setattr(M, "BEST_BID_ACQ_SIMPLE", True)
    for mode in (None, "balanced", "hold", "underdog"):
        monkeypatch.setattr(M, "BEST_BID_ACQ", mode)
        assert M._bb_simple() is False
    monkeypatch.setattr(M, "BEST_BID_ACQ", "favorite")
    assert M._bb_simple() is True
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0, 1))
    assert M._bb_simple() is False
    monkeypatch.setattr(M, "BEST_BID_LEVELS", (0,))
    monkeypatch.setattr(M, "BEST_BID_PROGRESSIVE", True)
    assert M._bb_simple() is False


# ------------------------------------------------------------- admission
def test_simple_admission_default_is_the_production_inequality(monkeypatch):
    """Not an authorization to remove fair-value gates: with the default
    switches the simple admission equals best_bid_admit at every price."""
    monkeypatch.setattr(M, "BEST_BID_ACQ_FRESH_FAIR", False)
    monkeypatch.setattr(M, "BEST_BID_ACQ_MIN_EDGE", M.BEST_BID_MIN_EDGE_USD)
    for side in ("YES", "NO"):
        for c in range(20, 80):
            px = D(c) / 100
            a = M.Engine.best_bid_admit_simple(WIDE_YES, side, px)
            b = M.Engine.best_bid_admit(WIDE_YES, side, px)
            assert (a["ok"], a["net"]) == (b["ok"], b["net"]), (side, px)


def test_simple_default_keeps_gates_rests_conservative_depth(bb, monkeypatch,
                                                              capsys):
    """Defaults: conservative YES fair 0.50, AS 0.01, min 0.01 -> the 0.55
    touch is refused; the profile rests the best admissible price below it
    (0.48); a guard 'not cheap' refusal still refuses (re-checked below)."""
    e, v, box = bb
    _simple(monkeypatch, fresh=False, skip=False,
            edge=str(M.BEST_BID_MIN_EDGE_USD))
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.48", "1")]
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["admission"]["YES"]["fair_kind"] == "conservative"
    assert q["acq"]["simple"]["fresh_fair"] is False
    e.guard = _G("intl_says_not_cheap")
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == []


def test_reason_codes_distinguish_admission_from_no_candidate(bb, monkeypatch,
                                                              capsys):
    e, v, box = bb
    _simple(monkeypatch, fresh=False, skip=False)
    monkeypatch.setattr(M, "BEST_BID_ACQ_DEPTH_MAX_TICKS", 3)
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")       # 0.48 needed: 7 ticks down
    e.step_market(SLUG)
    assert resting(v) == []
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["why"]["YES"] == "bb_price_admission_refused"
    assert q["admission"]["YES"]["depth_tried"] == 3
    # the touch at the price floor: no cheaper candidate can be generated
    box["prob"] = dict(PROB, p=D("0.75"), lo=D("0.20"), hi=D("0.80"))
    v.bid, v.ask = R.PX_MIN, R.PX_MIN + D("0.01")
    e.step_market(SLUG)
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["why"]["YES"] == "bb_no_cheaper_candidate"
    assert q["admission"]["YES"]["depth_tried"] == 0


def test_admission_uses_fresh_fair_and_min_edge(monkeypatch):
    monkeypatch.setattr(M, "BEST_BID_ACQ_FRESH_FAIR", True)
    monkeypatch.setattr(M, "BEST_BID_ACQ_MIN_EDGE", D("0"))
    a = M.Engine.best_bid_admit_simple(WIDE_YES, "YES", D("0.55"))
    fee = R.fee(D("0.55"), R.MAKER_FEE_RATE)
    assert D(a["net"]) == D("0.55") - D("0.55") - fee
    assert a["ok"] is (fee == 0) and a["as"] == "0"
    assert a["fair"] == "0.55" and a["profile"] == "simple"
    # production (conservative 0.50, AS 0.01, min 0.01) refuses it
    assert not M.Engine.best_bid_admit(WIDE_YES, "YES", D("0.55"))["ok"]
    monkeypatch.setattr(M, "BEST_BID_ACQ_MIN_EDGE", D("0.01"))
    assert not M.Engine.best_bid_admit_simple(WIDE_YES, "YES",
                                              D("0.55"))["ok"]
    assert M.Engine.best_bid_admit_simple(WIDE_YES, "YES", D("0.54"))["ok"]
    # NO side: fresh fair 1 - p
    assert M.Engine.best_bid_admit_simple(WIDE_YES, "NO", D("0.44"))["ok"]
    assert M.Engine.best_bid_admit_simple(None, "YES", D("0.1"))["why"] == \
        "bb_no_fair"


def test_min_edge_zero_admits_fair_priced_bid(bb, monkeypatch, capsys):
    e, v, box = bb
    _simple(monkeypatch, edge="0")
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.55", "1")]
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["admission"]["YES"]["profile"] == "simple"
    assert q["acq"]["simple"]["min_edge"] == "0"
    assert q["why"]["NO"] == "acq_favorite:not_favored"


def test_min_edge_rests_best_admissible_price_below_touch(bb, monkeypatch,
                                                          capsys):
    """min edge 0.01: the 0.55 touch fails, the bid rests one tick below
    (0.54 = fair - 0.01): the ACQ_DEPTH logic is implied."""
    e, v, box = bb
    _simple(monkeypatch, edge="0.01")
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.54", "1")]
    assert logged(capsys, "BEST_BID_QUOTE")[-1]["acq"]["depth"] == \
        {"YES": "0.54"}


def test_adaptive_price_reposts_up_when_the_touch_becomes_admissible(
        bb, monkeypatch, capsys):
    e, v, box = bb
    _simple(monkeypatch, edge="0.01")
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.54", "1")]
    capsys.readouterr()
    box["prob"] = dict(WIDE_YES, p=D("0.57"), hi=D("0.62"))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.55", "1")]
    assert [r["reason"] for r in logged(capsys, "BEST_BID_CANCEL")] == \
        ["acq_simple:reprice_up"]
    # the fair falls back: the 0.55 bid is cancelled and re-priced lower
    box["prob"] = dict(WIDE_YES)
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == [("YES", "0.54", "1")]


# ------------------------------------------------------------- intl guard
def test_guard_not_cheap_leg_is_skipped_stale_leg_kept(bb, monkeypatch,
                                                      capsys):
    e, v, box = bb
    _simple(monkeypatch, edge="0")
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    for why in ("intl_says_not_cheap", "kalshi_says_not_cheap"):
        e.guard = _G(why)
        e.step_market(SLUG)
        assert resting(v) == [("YES", "0.55", "1")], why
    assert e.guard.stats["simple_not_cheap_ignored"] >= 1
    # stale / missing international book: refused and cancelled
    e.guard = _G("no_fresh_intl")
    capsys.readouterr()
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == []
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["why"]["YES"] == "intl_guard:no_fresh_intl"
    # skip switch off (its default): the not-cheap leg refuses again
    monkeypatch.setattr(M, "BEST_BID_ACQ_SKIP_NOT_CHEAP", False)
    e.guard = _G("intl_says_not_cheap")
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == []


def test_intl_event_pull_skips_only_the_not_cheap_leg(bb, monkeypatch):
    """drain_intl_events -> _intl_check pulls a flat market's resting bids
    on a refused verdict (the live 0.55 order, cancelled after 6 s). Under
    the profile the not-cheap leg does not pull; no fresh intl still does."""
    e, v, box = bb
    _simple(monkeypatch, edge="0")
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.55", "1")]
    e.guard = _G("intl_says_not_cheap")
    e._intl_check(SLUG, 0.0)
    assert resting(v) == [("YES", "0.55", "1")]
    e.guard = _G("no_fresh_intl")
    e._intl_check(SLUG, 0.0)
    assert resting(v) == []
    assert e.guard.stats["pulled"] == 1
    # flag off: the not-cheap leg pulls as before
    monkeypatch.setattr(M, "BEST_BID_ACQ_SIMPLE", False)
    monkeypatch.setattr(M, "BEST_BID_MIN_EDGE_USD", D("-1"))
    e.guard = None
    e.step_market(SLUG)
    assert resting(v) != []
    e.guard = _G("intl_says_not_cheap")
    e._intl_check(SLUG, 0.0)
    assert resting(v) == []


# ------------------------------------------------------------- fractional
def test_fractional_clip_sized_and_replenished(bb, monkeypatch):
    """Clip 0.2 at 0.55 with venue minimum 0.01: 0.2 lots, re-posted after
    every fill, until the $1 joint residual binds (1.81 contracts); the
    last lot is sized down in 0.01 steps, never above the cap."""
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", pair=False,
            v=v)
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.55", "0.20")]
    sizes = []
    for _ in range(12):
        op = [o for o in v.orders.values() if o["open"]]
        if op:
            sizes.append(D(str(op[0]["qty"])))
            _fill(v, "YES")
        for _ in range(2):
            e.step_market(SLUG)
            assert _committed(e)["unmatched"] <= D("1.00")
    mk = e.b.m(SLUG)
    assert sizes[:9] == [D("0.20")] * 9
    assert D(str(mk["pos"]["YES"])) == D("1.81")       # 1.81 * 0.55 = 0.9955
    assert D(str(mk["cost"]["YES"])) == D("0.9955")
    assert resting(v) == []


def test_fractional_clip_respects_venue_minimum(bb, monkeypatch, capsys):
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="1", v=v)
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert resting(v) == []
    assert logged(capsys, "BEST_BID_QUOTE")[-1]["why"]["YES"] == \
        "bb_clip_below_min"


def test_qty_frac_bisection_matches_linear_scan(bb, monkeypatch):
    e, v, box = bb
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("1.00"))
    import random
    rnd = random.Random(5)
    for _ in range(60):
        y = D(rnd.choice(["0", "0.4", "1", "1.3"]))
        n = D(rnd.choice(["0", "0.25", "1"]))
        mk = {"pos": {"YES": y, "NO": n},
              "cost": {"YES": y * D("0.52"), "NO": n * D("0.41")}}
        side = rnd.choice(["YES", "NO"])
        px = D(rnd.choice(["0.30", "0.45", "0.55", "0.70"]))
        planned = [] if rnd.random() < 0.5 else \
            [("NO" if side == "YES" else "YES", D("0.40"), D("0.3"), False)]
        want = D(rnd.choice(["0.2", "1", "2"]))
        got = e.best_bid_qty_frac(mk, side, px, planned, D("0.01"), want)
        best = D(0)
        q = D("0.01")
        while q <= min(want, D(M.BEST_BID_MAX_QTY), D(str(R.QTY))):
            c = R.committed(mk["pos"], mk["cost"],
                            planned + [(side, px, q, False)])
            if c["spend"] <= R.PER_MARKET_USD and \
                    c["unmatched"] <= R.RESIDUAL_CAP_USD:
                best = q
            q += D("0.01")
        assert got == best, (mk, side, px, planned, want, got, best)


@pytest.mark.parametrize("seed", [3, 7, 19])
def test_joint_one_dollar_cap_holds_with_simple_fractional(bb, monkeypatch,
                                                           seed):
    """The Route B $1.00 joint residual stress (simultaneous fills, a lost
    answer, a crash mid-send) with the simple profile, min edge 0 and a 0.2
    fractional clip."""
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", v=v)
    _cap_stress(bb, monkeypatch, (0,), True, seed)


@pytest.mark.parametrize("seed", [1, 2, 4])
def test_joint_cap_with_fractional_partial_fills(bb, monkeypatch, seed):
    """Fractional partial fills of either side, touch and fair moves: after
    every step the unpaired cost of filled + resting + reserved <= $1.00
    and the per-market spend <= $12; every order is a maker BUY."""
    import random
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.3", min_qty="0.01", v=v)
    monkeypatch.setattr(R, "PER_MARKET_USD", D("12"))
    monkeypatch.setattr(e, "pilot_block", lambda: None)
    rnd = random.Random(seed)
    for i in range(150):
        r = rnd.random()
        op = [o for o in v.orders.values() if o["open"]]
        if r < 0.35 and op:
            o = rnd.choice(op)
            left = D(str(o["qty"])) - D(str(o["filled"]))
            part = (left * D(rnd.choice(["0.3", "0.5", "1"]))).quantize(
                D("0.01"))
            o["filled"] = D(str(o["filled"])) + max(D("0.01"), part)
            if o["filled"] >= D(str(o["qty"])):
                o["filled"], o["open"] = D(str(o["qty"])), False
        elif r < 0.6:
            b = D(rnd.choice(["0.30", "0.45", "0.50", "0.55", "0.62"]))
            v.bid, v.ask = b, b + D(rnd.choice(["0.01", "0.02"]))
        elif r < 0.8:
            p = D(rnd.choice(["0.35", "0.45", "0.55", "0.60", "0.68"]))
            box["prob"] = dict(PROB, p=p, lo=p - D("0.03"),
                               hi=p + D("0.03"))
        e.step_market(SLUG)
        c = _committed(e)
        assert c["unmatched"] <= D("1.00") + D("0.0000001"), (i, c)
        assert c["spend"] <= D("12"), (i, c)
    assert getattr(v, "taker", []) == []
    assert v.n >= 5


def test_fractional_hedge_sizing_and_partial_hedge(bb, monkeypatch, capsys):
    """Held YES 0.60 @0.52 (fractional favourite fills). The NO touch 0.47
    is too dear (0.99 > 0.97): the hedge rests at 0.45, sized 0.60 (not
    floored to 0 as whole-contract sizing would). A partial hedge fill of
    0.25 leaves 0.35 resting = the unpaired quantity."""
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.6", min_qty="0.01", v=v)
    box["prob"] = dict(PROB, p=D("0.61"), lo=D("0.60"), hi=D("0.62"))
    v.bid, v.ask = D("0.52"), D("0.53")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.52", "0.60")]
    _fill(v, "YES")
    capsys.readouterr()
    box["prob"] = dict(PROB, p=D("0.51"), lo=D("0.50"), hi=D("0.52"))
    for _ in range(2):
        e.step_market(SLUG)
        assert _committed(e)["unmatched"] <= D("1.00")
    no = [x for x in resting(v) if x[0] == "NO"]
    assert no == [("NO", "0.45", "0.60")]
    assert logged(capsys, "BEST_BID_QUOTE")[-1]["admission"]["NO"]["why"] \
        == "bb_pairing_depth"
    _fill(v, "NO", part="0.25")
    for _ in range(2):
        e.step_market(SLUG)
    mk = e.b.m(SLUG)
    assert D(str(mk["pos"]["NO"])) == D("0.25")
    left = [D(str(o["qty"])) - D(str(o["filled"])) for o in v.orders.values()
            if o["open"] and o["side"] == "NO"]
    assert left == [D("0.35")]
    assert Mk_unpaired(mk) == D("0.35")


def Mk_unpaired(mk):
    return abs(D(str(mk["pos"]["YES"])) - D(str(mk["pos"]["NO"])))


def test_hedge_pair_cap_parameter_can_only_tighten(bb, monkeypatch):
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="1", min_qty="0.01", v=v)
    monkeypatch.setattr(M, "BEST_BID_ACQ_PAIR_CAP", D("0.95"))
    box["prob"] = dict(PROB, p=D("0.61"), lo=D("0.60"), hi=D("0.62"))
    v.bid, v.ask = D("0.52"), D("0.53")
    e.step_market(SLUG)
    _fill(v, "YES")
    box["prob"] = dict(PROB, p=D("0.51"), lo=D("0.50"), hi=D("0.52"))
    for _ in range(2):
        e.step_market(SLUG)
    assert [x for x in resting(v) if x[0] == "NO"] == [("NO", "0.43", "1")]
    assert M.Engine._bb_pair_cap() == D("0.95")


# --------------------------------------------------- safety still binds
def test_no_fair_blocks_new_exposure(bb, monkeypatch, capsys):
    e, v, box = bb
    _simple(monkeypatch, edge="0")
    box["prob"] = None
    v.bid, v.ask = D("0.55"), D("0.56")
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == []
    q = logged(capsys, "BEST_BID_QUOTE")[-1]
    assert q["why"] == {"YES": "bb_no_fair", "NO": "bb_no_fair"}


@pytest.mark.parametrize("block", ["lock", "loss_stop", "halt", "latch",
                                   "daily_stop"])
def test_lock_loss_stop_halt_still_block(bb, monkeypatch, capsys, block):
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", v=v)
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    if block == "lock":
        monkeypatch.setenv(M.SUBMISSION_LOCK_ENV, "1")
    elif block == "loss_stop":
        monkeypatch.setattr(e, "pilot_block", lambda: "loss")
    elif block == "halt":
        monkeypatch.setattr(e, "shared_halt", lambda: "HALT")
    elif block == "latch":
        e.b.d["safety_latch"] = {"why": "test", "id": "x"}
    else:
        monkeypatch.setattr(e, "daily_stopped", lambda: True)
    for _ in range(2):
        e.step_market(SLUG)
    assert resting(v) == [] and v.n == 0


def test_every_order_is_post_only(bb, monkeypatch):
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", v=v)
    sent = []
    real = v.place

    def spy(slug, side, px, qty, stage, post_only=True):
        sent.append(post_only)
        return real(slug, side, px, qty, stage, post_only)
    monkeypatch.setattr(v, "place", spy)
    box["prob"] = dict(WIDE_YES)
    for b in ("0.55", "0.53", "0.57"):
        v.bid, v.ask = D(b), D(b) + D("0.01")
        e.step_market(SLUG)
        _fill(v, "YES") if any(o["open"] for o in v.orders.values()) \
            else None
        e.step_market(SLUG)
    assert sent and all(sent)
    assert getattr(v, "taker", []) == []


# ---------------------------------------- netting / average cost (pure)
def _v(qty):
    return {"qty": D(str(qty)), "trades": 1, "qty_unreadable": 0,
            "charged": D(0), "credited": D(0), "resolved": False}


def _mk(y, cy, n, cn):
    return {"pos": {"YES": str(y), "NO": str(n)},
            "cost": {"YES": str(cy), "NO": str(cn)},
            "orders": {"a": {"filled": str(D(str(y)) + D(str(n)))}}}


def test_fractional_average_cost_partial_hedge_and_settlement():
    """Favourite YES 0.2 @0.55 + 0.2 @0.53 + 0.2 @0.57 = 0.6 @ avg 0.55;
    partial hedge NO 0.25 @0.40. Pair cash = 0.25 * (1 - 0.55 - 0.40) =
    0.0125 at pairing; the 0.35 residual carries the YES average 0.55."""
    cy = D("0.2") * (D("0.55") + D("0.53") + D("0.57"))
    assert cy / D("0.6") == D("0.55")
    mk = _mk("0.6", cy, "0.25", "0.100")
    r = PP.market_result(mk, _v("0.85"), venue_net=D("0.35"),
                         check_position=True)
    assert r["status"] == "open"
    assert D(r["avg_yes"]) == D("0.55") and D(r["avg_no"]) == D("0.4")
    assert D(r["realized_pair_cash"]) == D("0.0125")
    assert D(r["residual_qty"]) == D("0.35")
    assert D(r["residual_cost"]) == D("0.1925")
    assert D(r["worst_case_net"]) == D("0.25") - cy - D("0.100")
    # settlement, both outcomes: pair cash + residual result = gross
    for px, res in (("1", D("0.35") - D("0.1925")), ("0", -D("0.1925"))):
        mk_ = dict(mk, settle_px=px)
        v = dict(_v("0.85"), resolved=True)
        s = PP.market_result(mk_, v)
        assert s["status"] == "settled"
        assert D(s["gross"]) == D("0.0125") + res
        assert D(s["residual"]) == res
        assert D(s["realized_net"]) == D(s["gross"])
    # the venue must hold the unpaired 0.35; otherwise unproven
    assert PP.market_result(mk, _v("0.85"), venue_net=D("0.6"),
                            check_position=True)["status"] == \
        "position_unconfirmed"


def test_re_split_caveat_with_fractional_fills():
    """A later favourite fill restates the pair/residual SPLIT (not the
    total): YES 0.6 @0.55 + NO 0.25 @0.40 pays 0.0125 pair cash; a further
    YES 0.2 @0.45 moves the YES average to 0.525 and the pair cash to
    0.01875, while pair cash - residual cost changes only by the new
    lot's cost."""
    cy = D("0.33")
    r1 = PP.market_result(_mk("0.6", cy, "0.25", "0.100"), _v("0.85"))
    cy2 = cy + D("0.2") * D("0.45")
    r2 = PP.market_result(_mk("0.8", cy2, "0.25", "0.100"), _v("1.05"))
    assert D(r2["avg_yes"]) == D("0.525")
    assert D(r2["realized_pair_cash"]) == D("0.01875")
    t1 = D(r1["realized_pair_cash"]) - D(r1["residual_cost"])
    t2 = D(r2["realized_pair_cash"]) - D(r2["residual_cost"])
    assert t2 - t1 == -D("0.2") * D("0.45")


def test_engine_book_average_cost_with_fractional_fills(bb, monkeypatch):
    """The engine's own book (_record_fill) keeps Decimal gross quantity and
    cost per side for fractional fills, so average cost = cost / qty."""
    e, v, box = bb
    _simple(monkeypatch, edge="0", clip="0.2", min_qty="0.01", pair=False,
            v=v)
    box["prob"] = dict(WIDE_YES, p=D("0.60"), hi=D("0.65"))
    pxs = []
    for b in ("0.55", "0.53", "0.57"):
        v.bid, v.ask = D(b), D(b) + D("0.01")
        for _ in range(2):
            e.step_market(SLUG)
        op = [o for o in v.orders.values() if o["open"]]
        assert op, b
        pxs.append(D(str(op[0]["px"])))
        _fill(v, "YES")
        e.step_market(SLUG)
    mk = e.b.m(SLUG)
    q = D(str(mk["pos"]["YES"]))
    assert q == D("0.60")
    assert D(str(mk["cost"]["YES"])) == sum(p * D("0.2") for p in pxs)


# ------------------------------------------------- notional clip
@pytest.mark.parametrize("usd,px,want", [
    ("0.20", "0.55", "0.36"), ("0.20", "0.57", "0.35"),
    ("0.10", "0.30", "0.33"), ("0.20", "0.20", "1.00"),
    ("0.10", "0.92", "0.10")])
def test_notional_clip_exact_rounding(monkeypatch, usd, px, want):
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP_USD", D(usd))
    q, why = M.Engine._bb_clip_qty(D(px), {"min_qty": D("0.01")})
    assert why is None and q == D(want)
    assert q * D(px) <= D(usd)                       # never above notional


def test_notional_clip_fail_closed(monkeypatch):
    sp = {"min_qty": D("0.01")}
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP_USD", D("0.20"))
    assert M.Engine._bb_clip_qty(D("0.55"), {"min_qty": D("1")}) == \
        (None, "bb_notional_below_min")
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP_USD", D("0.001"))
    for c in range(int(R.PX_MIN * 100), int(R.PX_MAX * 100) + 1):
        # below the minimum at every price the price band allows
        assert M.Engine._bb_clip_qty(D(c) / 100, sp) == \
            (None, "bb_notional_below_min")
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP_USD", "invalid")
    assert M.Engine._bb_clip_qty(D("0.5"), sp) == \
        (None, "bb_acq_config_invalid")
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP_USD", None)
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP", None)
    assert M.Engine._bb_clip_qty(D("0.5"), sp) == \
        (None, "bb_acq_config_invalid")
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP", D("0.2"))
    assert M.Engine._bb_clip_qty(D("0.5"), {"min_qty": D("1")}) == \
        (None, "bb_clip_below_min")


@pytest.mark.parametrize("usd,clip,why", [
    ("invalid", "1", "bb_acq_config_invalid"),
    (None, None, "bb_acq_config_invalid"),
    ("0.001", "1", "bb_notional_below_min")])
def test_invalid_config_refuses_to_quote_never_crashes(bb, monkeypatch,
                                                       capsys, usd, clip,
                                                       why):
    e, v, box = bb
    _simple(monkeypatch, edge="0", min_qty="0.01", v=v,
            usd=None if usd is None else (usd if usd == "invalid"
                                          else D(usd)))
    monkeypatch.setattr(M, "BEST_BID_ACQ_CLIP",
                        None if clip is None else D(clip))
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    for _ in range(3):
        e.step_market(SLUG)
    assert resting(v) == [] and v.n == 0
    assert logged(capsys, "BEST_BID_QUOTE")[-1]["why"]["YES"] == why


def test_notional_clip_quotes_and_replenishes(bb, monkeypatch):
    """$0.20 per clip: 0.36 @0.55, then 0.37 @0.54 after a dip; the joint
    residual stays <= $1."""
    e, v, box = bb
    _simple(monkeypatch, edge="0", min_qty="0.01", v=v, usd=D("0.20"),
            pair=False)
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.55", "0.36")]
    _fill(v, "YES")
    v.bid, v.ask = D("0.54"), D("0.55")
    for _ in range(2):
        e.step_market(SLUG)
        assert _committed(e)["unmatched"] <= D("1.00")
    assert resting(v) == [("YES", "0.54", "0.37")]


# -------------------------- fractional ORDER SUBMISSION (separate from fills)
def test_fractional_order_body_exact():
    from src import l5_order_body as OB
    from src import pmus_micro_executor as MX
    import json as _j
    for q in ("0.36", "0.01", "1.81", "0.35"):
        b = OB.build(slug="aec-x", side="YES", price=D("0.55"), qty=D(q),
                     post_only=True)
        assert D(repr(b["quantity"])) == D(q)
        assert _j.loads(_j.dumps(b))["quantity"] == float(q)
        assert b["participateDontInitiate"] is True
        b2 = MX._body("aec-x", "NO", D("0.45"), D(q), True)
        assert D(repr(b2["quantity"])) == D(q)


def test_fractional_submission_reserved_counted_and_not_resent(bb,
                                                               monkeypatch):
    """A lost answer after the venue accepted a 0.36 order: the reservation
    (Decimal 0.36) is counted in the joint worst case and blocks a second
    submission on that side until it is resolved."""
    e, v, box = bb
    _simple(monkeypatch, edge="0", min_qty="0.01", v=v, usd=D("0.20"),
            pair=False)
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    real = v.place

    def lose(*a, **k):
        real(*a, **k)
        monkeypatch.setattr(v, "place", real)
        raise TimeoutError("answer lost after the venue accepted")
    monkeypatch.setattr(v, "place", lose)
    try:
        e.step_market(SLUG)
    except TimeoutError:
        pass
    res = e.reserved_orders(SLUG)
    assert [(r["side"], D(str(r["qty"]))) for r in res] == \
        [("YES", D("0.36"))]
    n0 = v.n
    e.step_market(SLUG)
    assert v.n == n0                          # not re-sent while unresolved
    assert _committed(e)["unmatched"] <= D("1.00")


def test_restart_with_fractional_resting_and_position(bb, monkeypatch):
    """Crash/restart: a new Engine on the durable book keeps the fractional
    position (0.36 @0.55) and the fractional resting bid in every cap; it
    sends no duplicate and the joint residual stays <= $1."""
    e, v, box = bb
    _simple(monkeypatch, edge="0", min_qty="0.01", v=v, usd=D("0.20"),
            pair=False)
    box["prob"] = dict(WIDE_YES)
    v.bid, v.ask = D("0.55"), D("0.56")
    e.step_market(SLUG)
    _fill(v, "YES")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.55", "0.36")]
    n0 = v.n
    e2 = M.Engine(v, M.Book(e.b.path))
    monkeypatch.setattr(e2, "rn1_directional_prob", lambda slug: box["prob"])
    e2.guard = None
    for _ in range(3):
        e2.step_market(SLUG)
    mk = e2.b.m(SLUG)
    assert D(str(mk["pos"]["YES"])) == D("0.36")
    assert D(str(mk["cost"]["YES"])) == D("0.1980")
    assert resting(v) == [("YES", "0.55", "0.36")] and v.n == n0
    assert _committed(e2)["unmatched"] <= D("1.00")
    # the resting order fills after the restart: replenished, still capped
    _fill(v, "YES")
    for _ in range(2):
        e2.step_market(SLUG)
    assert D(str(e2.b.m(SLUG)["pos"]["YES"])) == D("0.72")
    assert _committed(e2)["unmatched"] <= D("1.00")


# ------------------------------------- replay: campaign stop with the new bid
def test_replay_stop_counts_the_new_bid_like_final_gate():
    """Replay fix (2 Dec): the campaign stop counting resting bids is judged
    WITH the new bid's worst add, as final_gate does (extra=the order);
    before, a bid could take the worst case past the stop."""
    from src import pmus_directional_backtest as B
    m = B.Market("aec-x", D("0.01"), 1, {"best_bid": True}, dict(
        B.SIM_DEFAULTS))
    assert m._stop_refuses("YES", D("0.50"), D(1), {}) is False   # no stop
    m.stop_room = D("0.60")
    assert m._stop_refuses("YES", D("0.50"), D(1), {}) is False
    m.stop_room = D("0.50")                         # 0.50 - 0.50 <= 0
    assert m._stop_refuses("YES", D("0.50"), D(1), {}) is True
    # a bid that pairs held inventory adds no worst case
    m.pos = {"YES": D(0), "NO": D(1)}
    assert m._stop_refuses("YES", D("0.45"), D(1), {}) is False
    # the planned bids are counted: an opposite NO bid next to a planned
    # YES bid adds only the increase of the worst outcome (0.50 - 0.45)
    m.pos = {"YES": D(0), "NO": D(0)}
    m.stop_room = D("0.06")
    tg = {("YES", 0): {"side": "YES", "px": D("0.45"), "qty": D(1)}}
    assert m._stop_refuses("NO", D("0.50"), D(1), tg) is False
    assert m._stop_refuses("NO", D("0.50"), D(1), {}) is True
