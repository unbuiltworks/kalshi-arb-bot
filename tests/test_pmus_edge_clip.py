"""PMUS_RN1_EDGE_CLIP_QTY / _MIN_USD (owner 2026-11-29, default off): a
trading-first opening or same-side extension may be sized up to the edge
clip only with >= the minimum edge against the conservative fair at its
price; every existing bound holds; the final gate and the safety latch
accept the larger size only for that stage and condition."""
import time
from decimal import Decimal as D

import pytest

from src import pmus_directional_alloc as DA
from src import pmus_rn1_replica as R
from src import pmus_sports_phase as PH
from src import pmus_sports_two_sided as M
from tests.test_pmus_enabled_mode_safety import en, quotes  # noqa: F401
from tests.test_pmus_sports_continuous_controller import SLUG, resting
from tests.test_pmus_sports_two_sided import FakeVenue


def _fair(e, monkeypatch, yes, lo=None, hi=None):
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: (
        None if yes is None else DA.probability(
            D(yes), D(lo or yes), D(hi or yes), source="intl")))
    monkeypatch.setattr(e, "rn1_tf_peek_fair",
                        lambda slug: None if yes is None else D(yes))


def _on(e, monkeypatch, yes="0.60", levels=1, **kw):
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_LADDER_LEVELS", levels)
    monkeypatch.setattr(M, "RN1_EDGE_CLIP_QTY", D("4"))
    monkeypatch.setattr(M, "RN1_EDGE_CLIP_MIN_USD", D("0.03"))
    monkeypatch.setattr(R, "PER_MARKET_USD", D("12"))
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("5"))
    monkeypatch.setattr(R, "TOTAL_SPEND_USD", D("60"))
    monkeypatch.setattr(R, "TOTAL_UNMATCHED_USD", D("10"))
    _fair(e, monkeypatch, yes, **kw)


def _clear(e, v):
    for o in v.orders.values():
        o["open"] = False
    e.b.m(SLUG)["orders"].clear()


def _vol_pause(e, monkeypatch):
    monkeypatch.setattr(PH, "pause_until",
                        lambda *a, **k: time.time() + 60.0)
    monkeypatch.setattr(e, "_vol", lambda slug, bbo, now: D("0.04"))
    e._vol_hist = getattr(e, "_vol_hist", None) or {}


def test_default_off():
    assert M.RN1_EDGE_CLIP_QTY == 0 and M.RN1_EDGE_CLIP_MIN_USD == D("0.03")


def test_unset_keeps_two_contracts_whatever_the_edge(en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch)
    monkeypatch.setattr(M, "RN1_EDGE_CLIP_QTY", D("0"))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "2")]
    assert e.order_clip(SLUG, "rn1_open", side="YES", px=D("0.47"),
                        qty=D("4")) == D("2")


def test_four_contracts_only_with_three_cents_at_the_orders_price(
        en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch, "0.50")                # 3c at 0.47
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "4")]
    o = next(iter(e.b.m(SLUG)["orders"].values()))
    assert o["edge_clip"] == "edge" and o["stage"] == "rn1_open"
    _clear(e, v)
    _fair(e, monkeypatch, "0.499")             # 2.9c: the ordinary clip
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "2")]
    assert "edge_clip" not in next(iter(e.b.m(SLUG)["orders"].values()))


def test_the_edge_is_measured_against_the_conservative_bound(
        en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch, "0.52", lo="0.495", hi="0.53")   # 2.5c vs the low
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "2")]


def test_extension_is_sized_up_and_the_completion_matches_the_imbalance(
        en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch, "0.60")
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "4", "NO": "0"}
    mk["cost"] = {"YES": "1.60", "NO": "0"}
    e.step_market(SLUG)
    od = {(o["side"], o["stage"]): o for o in mk["orders"].values()
          if o["open"]}
    c = od[("NO", "two_sided_complete")]
    assert c["qty"] == "4" and c["edge_clip"] == "completion"
    assert D(c["px"]) + D("0.40") <= R.PAIR_CAP
    x = od.get(("YES", "rn1_extend"))
    assert x is not None and D(x["qty"]) <= D("4")
    legs = [(o["side"], D(o["px"]), D(o["qty"]), False)
            for o in mk["orders"].values() if o["open"]]
    cm = R.committed(mk["pos"], mk["cost"], legs)
    assert cm["unmatched"] <= R.RESIDUAL_CAP_USD
    assert cm["spend"] <= R.PER_MARKET_USD
    e.safety_check(v.account())
    assert e.safety_latch() is None


def test_residual_cap_shrinks_the_larger_size(en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch, "0.60")
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("1.50"))   # 3 x 0.47
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "3")]
    _clear(e, v)
    monkeypatch.setattr(R, "RESIDUAL_CAP_USD", D("1.00"))   # only 2 fit
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "2")]


def test_per_market_and_campaign_caps_bind_the_larger_size(en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch, "0.60")
    monkeypatch.setattr(R, "PER_MARKET_USD", D("3.00"))
    e.step_market(SLUG)
    for _s, p, q in resting(v):
        # cost + reserve to pair at the cap: q x 0.97 <= 3.00 -> 3
        assert D(q) * R.PAIR_CAP <= D("3.00")
    _clear(e, v)
    monkeypatch.setattr(R, "PER_MARKET_USD", D("12"))
    monkeypatch.setattr(R, "TOTAL_UNMATCHED_USD", D("1.00"))
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "2")]


def test_never_in_a_pause_and_ladder_levels_keep_the_ordinary_size(
        en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch, "0.60", levels=3)
    monkeypatch.setattr(M, "RN1_LADDER_STEP_TICKS", 2)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.43", "2"), ("YES", "0.45", "2"),
                          ("YES", "0.47", "4")]
    _clear(e, v)
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    _vol_pause(e, monkeypatch)
    e.step_market(SLUG)
    assert resting(v) and all(D(q) <= 2 for _s, _p, q in resting(v))
    # and the gate refuses a larger order while the pause is in force
    assert e.final_gate(SLUG, "YES", D("0.40"), D("4"), "rn1_open") == \
        "size_above_maximum:4>2"


def test_gate_accepts_the_larger_size_only_for_that_stage_and_condition(
        en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch, "0.60")
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "4")]
    fg = e.final_gate
    no = "size_above_maximum:4>2"
    # the same side and price as the decision's grant: accepted
    assert fg(SLUG, "YES", D("0.47"), D("4"), "rn1_open") is None or \
        not str(fg(SLUG, "YES", D("0.47"), D("4"),
                   "rn1_open")).startswith("size_above")
    # larger than the decision granted: the account clip stands
    assert fg(SLUG, "YES", D("0.47"), D("5"), "rn1_open") == \
        "size_above_maximum:5>2"
    # another price, another side, another stage, another market: refused
    assert fg(SLUG, "YES", D("0.46"), D("4"), "rn1_open") == no
    assert fg(SLUG, "NO", D("0.30"), D("4"), "rn1_open") == no
    assert fg(SLUG, "YES", D("0.47"), D("4"), "two_sided_open") == no
    assert fg("aec-other", "YES", D("0.47"), D("4"), "rn1_open") == no
    # the fair read now no longer gives 3c: refused
    monkeypatch.setattr(e, "rn1_tf_peek_fair", lambda slug: D("0.49"))
    assert fg(SLUG, "YES", D("0.47"), D("4"), "rn1_open") == no
    monkeypatch.setattr(e, "rn1_tf_peek_fair", lambda slug: None)
    assert fg(SLUG, "YES", D("0.47"), D("4"), "rn1_open") == no
    monkeypatch.setattr(e, "rn1_tf_peek_fair", lambda slug: D("0.60"))
    # a stale grant: refused
    e.b.m(SLUG)["_edge_clip"]["YES"]["t"] -= 60
    assert fg(SLUG, "YES", D("0.47"), D("4"), "rn1_open") == no
    e.b.m(SLUG)["_edge_clip"]["YES"]["t"] += 60
    # trading-first off, or the flag off: refused
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", False)
    assert fg(SLUG, "YES", D("0.47"), D("4"), "rn1_open") == no
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_EDGE_CLIP_QTY", D("0"))
    assert fg(SLUG, "YES", D("0.47"), D("4"), "rn1_open") == no
    # a completion larger than the imbalance: refused
    monkeypatch.setattr(M, "RN1_EDGE_CLIP_QTY", D("4"))
    assert fg(SLUG, "NO", D("0.30"), D("4"), "two_sided_complete") == no


def test_latch_trips_on_any_larger_order_without_the_mark(en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch, "0.60")
    e.step_market(SLUG)
    e.safety_check(v.account())
    assert e.safety_latch() is None            # the marked 4-lot is fine
    mk = e.b.m(SLUG)
    mk["orders"]["s1"] = {"side": "YES", "px": "0.45", "qty": "4",
                          "filled": "0", "open": True, "stage": "rn1_open"}
    e.safety_check(v.account())
    assert e.safety_latch()["why"] == "order_qty_exceeds_clip"


@pytest.mark.parametrize("bad", [
    {"stage": "two_sided_open", "edge_clip": "edge"},
    {"stage": "rn1_open", "edge_clip": "completion"},
    {"stage": "rn1_open", "edge_clip": "edge", "qty": "5"},
    {"stage": "rn1_open"}])
def test_latch_mark_must_match_stage_and_size(en, monkeypatch, bad):
    e, v, _ = en
    _on(e, monkeypatch, "0.60")
    mk = e.b.m(SLUG)
    mk["orders"]["s1"] = dict({"side": "YES", "px": "0.45", "qty": "4",
                               "filled": "0", "open": True}, **bad)
    e.safety_check(v.account())
    assert e.safety_latch()["why"] == "order_qty_exceeds_clip"


def test_latch_trips_when_the_flag_is_removed_with_a_marked_order(
        en, monkeypatch):
    e, v, _ = en
    _on(e, monkeypatch, "0.60")
    e.step_market(SLUG)
    monkeypatch.setattr(M, "RN1_EDGE_CLIP_QTY", D("0"))
    e.safety_check(v.account())
    assert e.safety_latch()["why"] == "order_qty_exceeds_clip"


def test_loss_stop_charges_the_larger_bid_in_full(en, monkeypatch):
    """Exact valuation: a 4-contract bid on a flat market can lose 4 x px.
    With $1.50 of room a 4 x 0.47 = $1.88 bid is refused by the gate."""
    e, v, _ = en
    _on(e, monkeypatch, "0.60")
    monkeypatch.setattr(M, "PILOT_LOSS_USD", D("1.50"))
    monkeypatch.setattr(M, "RN1_LOSS_STOP_COUNTS_RESTING", True)
    e._pilot = {"realized_net_usd": "0", "open_residual_worst_usd": "0",
                "unconfirmed": []}
    e._pilot_at = time.monotonic()
    assert e.own_resting_worst(extra=(SLUG, "YES", D("0.47"), D("4"))) == \
        D("1.88")
    e.step_market(SLUG)
    assert all(D(q) * D(p) < D("1.50") for _s, p, q in resting(v))
    assert not any(q == "4" for _s, _p, q in resting(v))


# ------------------------------------------------ 4 and 8 markets
class _G:
    require = True
    max_age = 20.0

    def __init__(self, mids):
        self.mids = dict(mids)
        self.stats = {"blocked": 0, "ok": 0, "no_intl": 0}
        g = self

        class Intl:
            def fresh(self, tok, age):
                m = g.mids.get(tok)
                if m is None:
                    return None
                m = D(str(m))
                return {"bid": m - D("0.005"), "ask": m + D("0.005"),
                        "t": 0}
        self.intl = Intl()

    def token(self, slug):
        return slug

    def prefetch(self, slugs):
        pass

    def track(self, slugs):
        pass

    def verdict(self, slug, prices, tick):
        return {"ok": True, "why": "x"}

    def status(self):
        return {}


@pytest.mark.parametrize("n", [4, 8])
def test_every_bound_holds_with_the_edge_clip_at_n_markets(
        n, tmp_path, monkeypatch):
    """Scripted campaign at 4 and 8 slots, production caps ($12 a market,
    $5 unpaired a market, $60 spend, $10 aggregate unpaired, pair cap
    0.97, $6.50 stop counting resting bids at the exact valuation), fair
    6c above the bid so every opening qualifies for four contracts. After
    every step: all bounds hold, the resting worst case stays inside the
    stop, no order is above 4, every order above 2 carries its mark, and
    the latch stays clear."""
    mks = ["aec-cfb-t%02d-u%02d-2026-11-29" % (i, i) for i in range(n + 2)]
    monkeypatch.setenv(M.ENABLED_ENV, "YES")
    monkeypatch.delenv(M.SUBMISSION_LOCK_ENV, raising=False)
    for mod, name, val in (
            (R, "ON", True), (R, "EDGE_GATE", False), (R, "QTY", D("2")),
            (R, "PAIR_CAP", D("0.97")), (R, "PER_MARKET_USD", D("12")),
            (R, "RESIDUAL_CAP_USD", D("5")),
            (R, "TOTAL_SPEND_USD", D("60")),
            (R, "TOTAL_UNMATCHED_USD", D("10")),
            (M, "TOTAL_CAP", D("200")), (M, "SLATE", "both"),
            (M, "RN1_FAIR_STABLE_S", 0.0), (M, "RN1_PREGAME_QTY", D("2")),
            (M, "RN1_LIVE_QTY", D("2")), (M, "RN1_TRADING_FIRST", True),
            (M, "RN1_TF_SELECT", "only"), (M, "RN1_TF_EDGE_USD", D("0.02")),
            (M, "RN1_TF_HEDGE_GIVE_USD", D("0.01")),
            (M, "RN1_RESELECT", True), (M, "MAX_MARKETS", n),
            (M, "MAX_TRACKED", 2 * n), (M, "FINAL_GATE", True),
            (M, "PILOT_LOSS_USD", D("6.50")),
            (M, "RN1_LOSS_STOP_COUNTS_RESTING", True),
            (M, "RN1_EDGE_CLIP_QTY", D("4")),
            (M, "RN1_EDGE_CLIP_MIN_USD", D("0.03"))):
        monkeypatch.setattr(mod, name, val)
    v = FakeVenue()
    v.states = {}
    v.books = {s: (D("0.48"), D("0.50")) for s in mks}
    v.bbo = lambda slug: {"bid": v.books[slug][0],
                          "ask": v.books[slug][1]} \
        if slug in v.books else None
    e = M.Engine(v, M.Book(tmp_path / "s.json"))
    e.guard = _G({s: "0.54" for s in mks})
    e.since = None
    e._sleep = lambda s: None
    e._pilot = {"realized_net_usd": "0", "open_residual_worst_usd": "0",
                "unconfirmed": []}
    e._pilot_at = time.monotonic() + 10 ** 6
    e.slate_targets = lambda: [
        {"slug": s, "market_meta": {"bestBidQuote": str(b),
                                    "bestAskQuote": str(a)}}
        for s, (b, a) in v.books.items()]
    e.reward_programs = lambda slugs: {}
    from src import pmus_pilot_pnl as PP
    big = 0
    for rnd in range(24):
        e.select(v.account())
        for s in list(e.active()):
            e.step_market(s)
        if rnd % 4 == 1:
            for o in v.orders.values():
                if o["open"]:
                    o.update(filled=o["qty"], open=False)
                    break
        if rnd % 5 == 3:
            s_ = mks[rnd % len(mks)]
            b, a = v.books[s_]
            v.books[s_] = (b - D("0.01"), a - D("0.01"))
        markets = e.b.d["markets"]
        tot_spend = tot_unm = D(0)
        for s, mk in markets.items():
            legs = [(o["side"], D(str(o["px"])), D(str(o["qty"])) -
                     D(str(o.get("filled") or 0)), False)
                    for o in mk["orders"].values() if o.get("open")]
            c = R.committed(mk["pos"], mk["cost"], legs)
            assert c["spend"] <= D("12") and c["unmatched"] <= D("5"), s
            tot_spend += c["spend"]
            tot_unm += c["unmatched"]
            for o in mk["orders"].values():
                if not o.get("open"):
                    continue
                q = D(str(o["qty"]))
                assert q <= 4
                if q > 2:
                    big += 1
                    assert o.get("edge_clip") in ("edge", "completion")
                    if o["edge_clip"] == "edge":
                        assert o["stage"] in M.EDGE_CLIP_STAGES
                        fair = D("0.535") if o["side"] == "YES" \
                            else D("0.455")
                        assert fair - D(str(o["px"])) >= D("0.03")
            y, n_ = D(str(mk["pos"]["YES"])), D(str(mk["pos"]["NO"]))
            if min(y, n_) > 0:
                assert (D(str(mk["cost"]["YES"])) / y +
                        D(str(mk["cost"]["NO"])) / n_) <= D("0.97")
        assert tot_spend <= D("60") and tot_unm <= D("10")
        worst = PP.book_worst_case(markets, e.since) - e.own_resting_worst()
        assert worst > -D("6.50")
        e.safety_check(v.account())
        assert e.safety_latch() is None
    assert big > 0, "the scenario must exercise the larger size"


def test_resting_exposure_budget_is_charged_the_larger_size(
        en, monkeypatch):
    """PMUS_RN1_SCALE: the allocator's intent for this market is the
    exact cost of the 4-contract bid (4 x 0.47), not of two contracts."""
    from src import pmus_sports_scale as SC
    e, v, _ = en
    _on(e, monkeypatch, "0.60")
    monkeypatch.setattr(SC, "ON", True)
    monkeypatch.setattr(SC, "may_rest", lambda *a, **k: True)
    e.step_market(SLUG)
    assert resting(v) == [("YES", "0.47", "4")]
    assert e._scale["intent"][SLUG]["cost"] == D("1.88")
    # and when the budget withholds the market, nothing rests
    _clear(e, v)
    monkeypatch.setattr(SC, "may_rest", lambda *a, **k: False)
    e.step_market(SLUG)
    assert resting(v) == []
