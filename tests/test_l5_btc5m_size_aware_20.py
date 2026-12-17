"""SIZE-AWARE controller through 20 contracts per side (L5_BTC5M_OPEN_QTY 0.01..20) and the STRICT
all-or-nothing opening (always above 10; L5_BTC5M_OPEN_QTY_STRICT=ON at any size). Offline.

Parameterized at 0.5 / 1 / 5 / 10 / 20. Sizes the production limits do not admit use
tests/test_l5_btc5m_size_aware.py's TEST-ONLY `scaled_limits` (the production numbers times q / 0.5, patched
into the module for that test alone). Under the PRODUCTION limits and code ceilings those sizes are shown to
REFUSE. Nothing here changes a limit, a ceiling, a permission, an allowance or a loss budget, and nothing
is venue evidence (book depth and price impact at 5-20 contracts are NOT tested here)."""
from __future__ import annotations

import json
from decimal import Decimal as D, ROUND_CEILING

import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_taker_open as TO
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_open_keep_partial as K
from tests import test_l5_btc5m_size_ab_integration as SI
from tests import test_l5_btc5m_size_aware as SA
from tests import test_l5_btc5m_winwin_live_fix2 as F
from tests import test_l5_btc5m_ww_open_taker as T

UP, DOWN = "UP", "DOWN"
Z = {UP: D("0"), DOWN: D("0")}
SZ = ["0.5", "1", "5", "10", "20"]
PROD = dict(WW.TWO_SIDED_LIMITS)
STRICT = WW.OPEN_QTY_STRICT_ENV


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in SA.ENVS + (STRICT, X.OPEN_KEEP_PARTIAL_ENV):
        monkeypatch.delenv(k, raising=False)
    WW.set_size_arm(None)
    yield
    WW.set_size_arm(None)


def cfg(q, imb=None):
    """the lane's two-sided PAIR params; max_imbalance_shares is EXPLICIT configuration (default 2). The
    request is part of the environment the params are validated in, as in production."""
    return WW.config({WW.PARAMS_ENV: json.dumps({
        "phased": 2, "two_sided_open": True,
        "max_imbalance_shares": str(max(D("2"), D(q)) if imb is None else imb)}), WW.OPEN_QTY_ENV: q})


def pset(qty, cost, *, q, lim, own=(), fills=(), imb=None, c=None):
    return WW.propose_set(qty=dict(qty), cost=dict(cost), pending=[], fills=list(fills), book=SA.book("0.64"),
                          t_in_window_s=10, cfg=c or cfg(q, imb), cap_usd=lim["exposure_usd"], limits=lim,
                          own=list(own))


def scaled(mp, q):
    lim = SA.scaled_limits(q)
    mp.setattr(WW, "TWO_SIDED_LIMITS", lim)                   # TEST-ONLY larger limits
    return lim


# ------------------------------------------------------------------ range, strict switch, params bound
def test_range_is_through_20_and_fails_closed():
    for ok in ("0.01", "10", "10.01", "15", "20", "20.00"):
        assert WW.open_qty({WW.OPEN_QTY_ENV: ok}) == D(ok)
    for bad in ("0", "20.01", "21", "100", "20.005", "-20", "x", "NaN", "inf", "2e1x"):
        assert WW.open_qty({WW.OPEN_QTY_ENV: bad}) == WW.INVALID, bad
    #: the historical A/B still wins: the request is not read at all
    assert WW.open_qty({WW.OPEN_QTY_ENV: "20", WW.SIZE_ENV: "ON"}) is None


def test_strict_is_forced_above_10_and_optional_below():
    assert not WW.open_qty_strict({})
    assert not WW.open_qty_strict({STRICT: "ON"})                         # no request: nothing to be strict about
    assert not WW.open_qty_strict({WW.OPEN_QTY_ENV: "x", STRICT: "ON"})
    for q in ("0.5", "1", "5", "10"):
        assert not WW.open_qty_strict({WW.OPEN_QTY_ENV: q})
        assert WW.open_qty_strict({WW.OPEN_QTY_ENV: q, STRICT: "ON"})
        for v in ("on", "YES", "1"):
            assert not WW.open_qty_strict({WW.OPEN_QTY_ENV: q, STRICT: v})
    for q in ("10.01", "15", "20"):
        assert WW.open_qty_strict({WW.OPEN_QTY_ENV: q})                  # cannot be switched off
        assert WW.open_qty_strict({WW.OPEN_QTY_ENV: q, STRICT: "OFF"})


def test_params_bound_on_max_imbalance_moves_only_with_a_valid_request_above_10():
    def c(imb, **env):
        return WW.config(dict({WW.PARAMS_ENV: json.dumps({"phased": 2, "two_sided_open": True,
                                                         "max_imbalance_shares": imb})}, **env))
    assert c("10") != WW.INVALID and c("10.01") == WW.INVALID and c("20") == WW.INVALID       # unchanged
    assert c("20", **{WW.OPEN_QTY_ENV: "10"}) == WW.INVALID
    assert c("20", **{WW.OPEN_QTY_ENV: "x"}) == WW.INVALID
    assert c("20", **{WW.OPEN_QTY_ENV: "20", WW.SIZE_ENV: "ON"}) == WW.INVALID                # A/B: request unread
    assert c("20", **{WW.OPEN_QTY_ENV: "20"})["max_imbalance_shares"] == D("20")
    assert c("15", **{WW.OPEN_QTY_ENV: "15"})["max_imbalance_shares"] == D("15")
    assert c("15.01", **{WW.OPEN_QTY_ENV: "15"}) == WW.INVALID                               # never above the request
    #: the default does not move
    assert WW.config({WW.OPEN_QTY_ENV: "20"})["max_imbalance_shares"] == D("2")
    assert WW.BOUNDS["max_imbalance_shares"] == (D("0"), D("10"))


# ------------------------------------------------------------------ opening
@pytest.mark.parametrize("strict", [False, True])
@pytest.mark.parametrize("q", SZ)
def test_opening_is_exactly_the_request_under_explicit_test_limits(monkeypatch, q, strict):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    if strict:
        monkeypatch.setenv(STRICT, "ON")
    lim = scaled(monkeypatch, q)
    out, tr = pset(Z, Z, q=q, lim=lim)
    assert sorted((o["side"], o["qty"], o["kind"]) for o in out) == [
        (DOWN, D(q), "OPEN_2S"), (UP, D(q), "OPEN_2S")]
    assert tr["why"] == "OK" and tr["subset_risk"]["ok"]
    assert D(tr["size_aware"]["admitted_open_qty"]) == D(q)
    assert tr["size_aware"].get("strict") is (True if strict or D(q) > 10 else None)
    assert "clips" not in tr["size_aware"] and "refused" not in tr["size_aware"]


@pytest.mark.parametrize("q", SZ)
def test_production_limits_refuse_a_strict_request_they_do_not_admit(monkeypatch, q):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    monkeypatch.setenv(STRICT, "ON")
    out, tr = pset(Z, Z, q=q, lim=PROD)
    assert WW.TWO_SIDED_LIMITS == PROD and WW.bound_limits() == PROD
    if D(q) == D("0.5"):
        assert {o["qty"] for o in out} == {D("0.5")}
        return
    #: never clipped to a smaller opening, never one-sided: nothing at all
    assert out == [] and tr["why"] == WW.OPEN_QTY_NOT_CONFIGURED
    assert tr["size_aware"]["admitted_open_qty"] is None
    assert set(tr["size_aware"]["refused"]["bound"]) & {"WINDOW_LOSS", "UNMATCHED", "PER_SIDE", "EXPOSURE",
                                                        "CAP_ROOM", "SIDE"}
    assert D(tr["size_aware"]["refused"]["requested"]) == D(q)
    assert WW.SIZE_STATE["open_target"] is None


def test_without_the_strict_switch_sizes_up_to_10_still_clip_as_before(monkeypatch):
    for q in ("1", "2", "5", "10"):
        monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
        out, tr = pset(Z, Z, q=q, lim=PROD)
        #: the unchanged 1 / 0.5 / 0.25 ladder: 1, 2 and 5 are clipped to a rung that fits, 10 fits at none
        assert bool(out) is (D(q) <= 5) and all(o["qty"] < D(q) for o in out) and tr["size_aware"]["clips"]
        assert "strict" not in tr["size_aware"]
        assert tr["why"] == ("OK" if out else "NO_ADMISSIBLE_SET")
    #: above 10 there is no clip rule to fall back to
    monkeypatch.setenv(WW.OPEN_QTY_ENV, "20")
    out, tr = pset(Z, Z, q="20", lim=PROD)
    assert out == [] and tr["why"] == WW.OPEN_QTY_NOT_CONFIGURED


def test_a_request_of_20_is_never_served_by_limits_sized_for_10(monkeypatch):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, "20")
    lim = scaled(monkeypatch, "10")
    out, tr = pset(Z, Z, q="20", lim=lim)
    assert out == [] and tr["why"] == WW.OPEN_QTY_NOT_CONFIGURED and tr["size_aware"]["refused"]["bound"]
    assert WW.TWO_SIDED_LIMITS == lim                         # nothing was raised to make it fit


@pytest.mark.parametrize("q,imb", [("20", "2"), ("20", "10"), ("5", "2")])
def test_explicit_imbalance_limit_below_the_request_refuses(monkeypatch, q, imb):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    monkeypatch.setenv(STRICT, "ON")
    lim = scaled(monkeypatch, q)
    out, tr = pset(Z, Z, q=q, lim=lim, imb=imb)
    assert out == [] and tr["why"] == WW.OPEN_QTY_NOT_CONFIGURED
    assert tr["size_aware"]["refused"]["bound"] == ["MAX_IMBALANCE_SHARES"]
    assert tr["size_aware"]["refused"]["quotes"] == {UP: str(WW._q(D(imb))), DOWN: str(WW._q(D(imb)))}


def test_invalid_params_for_the_request_place_nothing():
    #: max_imbalance_shares 20 without a request above 10 is INVALID params (fail closed), as before
    assert WW.config({WW.PARAMS_ENV: json.dumps({"phased": 2, "two_sided_open": True,
                                                 "max_imbalance_shares": "20"})}) == WW.INVALID


# ------------------------------------------------------------------ complement / replenishment / lots
@pytest.mark.parametrize("q", SZ)
def test_complement_is_the_exact_gap_and_the_heavy_side_is_held(monkeypatch, q):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    lim = scaled(monkeypatch, q)
    got = (D(q) * D("0.4")).quantize(D("0.01"))
    out, tr = pset({UP: got, DOWN: D("0")}, {UP: got * D("0.60"), DOWN: D("0")}, q=q, lim=lim,
                   fills=[(UP, got, D("0.60"))])
    assert [(o["side"], o["qty"], o["kind"]) for o in out] == [(DOWN, got, "COMPLEMENT")]
    assert tr["refused"] == {UP: "INITIAL_PAIR_FIRST"} and tr["initial_pair"] == "PENDING"
    #: equal partial fills below the request are NOT an established opening: the remainder is the opening
    out, tr = pset({UP: got, DOWN: got}, {UP: got * D("0.60"), DOWN: got * D("0.30")}, q=q, lim=lim,
                   fills=[(UP, got, D("0.60")), (DOWN, got, D("0.30"))])
    assert not tr["size_aware"]["established"]
    if D(q) <= D("1"):
        assert sorted((o["side"], o["qty"]) for o in out) == [(DOWN, D(q) - got), (UP, D(q) - got)]
    else:
        #: PROFIT RETENTION is in absolute dollars (downside_usd 0.10, not scaled by the request): 0.4 q
        #: matched at 0.90 has locked more than a one-sided remainder fill may give back, so the UNCHANGED
        #: reserve refuses the remainder and the held balanced quantity becomes the opening
        assert out == [] and {t_["why"] for t_ in tr["tries"]} == {"RESERVE"}
        assert tr["size_aware"]["open_remainder"] == "NOT_ADMISSIBLE_OPENING_ACCEPTED_AT_HELD_QTY"
        assert cfg(q)["downside_usd"] == D("0.10") and cfg(q)["retain_frac"] == D("0.5")


@pytest.mark.parametrize("q", SZ)
def test_replenishment_lot_and_ladder_rungs_follow_the_opening(monkeypatch, q):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    c = cfg(q)
    cl = WW.cheap_ladder_config({WW.CHEAP_LADDER_ENV: "ON"})
    #: lots unset: the configured constants at every size (no size is derived)
    assert WW.accum_lot(c) == D("0.5") and WW.ladder_rung_qtys(cl, c) == (D("0.12"), D("0.05"))
    assert WW.replenish_clip(D("0.05"), D("0.5"), c) == (D("0.05"), D("0.5"))
    monkeypatch.setenv(WW.SIZE_LOTS_ENV, "ON")
    Q, k = D(q), D(q) / D("0.5")
    assert WW.open_threshold(c) == Q and WW.accum_lot(c) == Q
    f = lambda x: max(D("0.01"), x.quantize(D("0.01"), rounding="ROUND_DOWN"))   # noqa: E731
    assert WW.ladder_rung_qtys(cl, c) == (f(Q * D("0.24")), f(Q * D("0.10")))
    assert WW.replenish_clip(D("0.05"), D("0.5"), c) == (f(D("0.05") * k), f(D("0.5") * k))


# ------------------------------------------------------------------ outstanding / cancel-race exposure
@pytest.mark.parametrize("q", SZ)
def test_worst_case_counts_every_outstanding_order_incl_a_cancel_in_flight(monkeypatch, q):
    Q = D(q)
    lim = scaled(monkeypatch, q)
    up, dn = (UP, Q, D("0.60"), D("0")), (DOWN, Q, D("0.30"), D("0"))
    rk = WW.subset_risk(Z, Z, [up, dn], lim)
    #: the opening pair: the worst subset is the dearer leg filling ALONE
    assert rk["ok"] and D(rk["worst"]["loss"]) == D(rk["worst"]["unmatched"]) == Q * D("0.60")
    assert D(rk["worst"]["exposure"]) == Q * D("0.90")
    #: a replacement sent while the old order's cancel is NOT confirmed: both may fill, both are counted
    race = WW.subset_risk(Z, Z, [up, dn, (UP, Q, D("0.62"), D("0"))], lim)
    assert D(race["worst"]["loss"]) == Q * D("1.22") and not race["ok"]
    assert {"WINDOW_LOSS", "UNMATCHED"} <= set(race["breach"])
    #: the same pair under the PRODUCTION limits: only 0.5 fits
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", PROD)
    assert WW.subset_risk(Z, Z, [up, dn], PROD)["ok"] is (Q == D("0.5"))


@pytest.mark.parametrize("q", SZ)
def test_partial_fill_queue_retention_rule_at_every_size(monkeypatch, q):
    lim = scaled(monkeypatch, q)
    mine, want, qty, cost, got = K.case(q)
    keep, tr = X.open_keep_partial(mine, want, qty, [], X.KP_RECOVERY, D(q), K.risk(lim, qty, cost))
    assert keep == {"dn": want[0], "up": None} and tr["why"] == "OK"
    assert D(tr["totals"][UP]) == D(tr["totals"][DOWN]) == D(q)
    monkeypatch.setattr(WW, "TWO_SIDED_LIMITS", PROD)
    keep, tr = X.open_keep_partial(mine, want, qty, [], X.KP_RECOVERY, D(q), K.risk(PROD, qty, cost))
    assert bool(keep) is (D(q) == D("0.5"))


# ------------------------------------------------------------------ fee rounding and bounded recovery
@pytest.mark.parametrize("q", SZ)
def test_taker_fee_is_rounded_up_to_the_cent_at_every_size(q):
    Q = D(q)
    exact = D("0.11") * Q * D("0.48") * D("0.52")
    fee = TO.leg_fee(D("0.48"), Q, D("0.11"))
    assert fee == exact.quantize(D("0.01"), rounding=ROUND_CEILING) and fee >= exact and fee - exact < D("0.01")
    #: the venue's documented rounding is never above the conservative one the cost check uses
    assert TO.leg_fee(D("0.48"), Q, D("0.11"), venue_rounding=True) <= fee
    assert TO.worst_fee(D("0.48"), D("0.55"), Q, D("0.11")) == TO.leg_fee(D("0.50"), Q, D("0.11"))


@pytest.mark.parametrize("q", SZ)
def test_dollar_allowance_is_not_scaled_and_recovery_stays_bounded(monkeypatch, q):
    monkeypatch.setenv(WW.OPEN_QTY_ENV, q)
    Q = D(q)
    r = SA.light(q)
    assert r["max_open_loss_usd"] == "0.08"                   # the configured allowance, at every size
    need = Q * (D("0.60") + D("0.48") - D("1")) + TO.leg_fee(D("0.48"), Q, D("0.11"))
    assert D(r["projected_loss_usd"]) == need
    assert (r["ok"], r["why"]) == ((True, None) if need <= D("0.08") else (False, "LOSS_ABOVE_MAX"))
    assert r["ok"] is (Q == D("0.5"))
    #: the allowance the same 1.08 pair WOULD need at this size is above the code ceiling from 1 contract
    #: up: it cannot even be configured (INVALID = no taker at all), let alone derived from the size
    assert X.WW_OPEN_TAKER_LOSS_MAX == TO.MAX_OPEN_LOSS_CEILING == D("0.10")
    if need > D("0.10"):
        assert X.ww_open_taker_cfg(T.terms("1.15", str(need))) == "INVALID"
    #: the crossing is always exactly the gap, never more
    p = SA.light(q, loss=str(Q), gap=str(Q / 2))
    assert p["ok"] and p["legs"][0][1] == Q / 2
    #: the per-contract bound can only refuse
    assert TO.PER_CONTRACT_LOSS_MAX == D("0.20")
    no = SA.light(q, loss=str(Q), per_contract=D("0.05"))
    assert (no["ok"], no["why"]) == (False, "LOSS_ABOVE_PER_CONTRACT")


# ------------------------------------------------------------------ production runner + executor (SIMULATED)
@pytest.mark.parametrize("q", SZ)
@pytest.mark.parametrize("path,settle", [(F.oscillating, "1"), (F.one_way, "0")])
def test_real_lane_strict_opens_the_request_or_nothing(tmp_path, monkeypatch, q, path, settle):
    """tests/test_l5_btc5m_size_aware.py's real lane (runner + executor + C6 engine, behaviour probe,
    accumulation arm) under the 0.80 all-window profile and the production code ceilings, strict."""
    sim = SA._sim(tmp_path, monkeypatch, path, q=q, all80=True, settle_px=settle,
                  extra=dict(K.TAGGED, **{STRICT: "ON"}))
    seen = SA._watch(sim, loss_cap=D("0.80"))
    rep = sim.session.run()
    assert seen["n"] > 10 and WW.TWO_SIDED_LIMITS == PROD
    assert sim.ex._winwin_limits()["window_loss_usd"] == D("0.80")
    sent = F.ww_orders(sim)
    if D(q) <= D("1"):
        #: admitted: the two legs go out together at exactly the request (atomic pre-validated pair; the
        #: shared reservation covers them at every step -- `_watch`)
        assert sorted((s_["side"], D(str(s_["qty"]))) for s_ in sent[:2]) == [(DOWN, D(q)), (UP, D(q))]
        pair = [r for r in sim.ex._ledger["orders"].values() if r.get("open_pair")]
        assert len(pair) >= 2
        assert D(str(rep["settlement"]["settlement_pnl"])) >= -D("0.80")
    else:
        #: 5 / 10 / 20 need limits above the code ceilings: NOTHING is sent in the whole window
        assert sim.venue.sent == [] and seen["committed"] == 0
        sa = [s_["winwin_dyn"]["size_aware"] for s_ in sim.steps()
              if (s_.get("winwin_dyn") or {}).get("size_aware")]
        assert sa and all(x.get("strict") and x.get("refused") for x in sa)
        assert all(D(x["refused"]["requested"]) == D(q) for x in sa)
        inv = sim.ex.inventory(F.M0)
        assert inv[UP]["qty"] == 0 and inv[DOWN]["qty"] == 0


def test_real_lane_20_refuses_without_the_strict_switch(tmp_path, monkeypatch):
    sim = SA._sim(tmp_path, monkeypatch, F.oscillating, q="20", all80=True)
    sim.session.run()
    assert sim.venue.sent == []


@pytest.mark.parametrize("path,settle", [(F.oscillating, "1"), (F.one_way, "0")])
def test_baseline_parity_new_switches_alone_change_nothing(tmp_path, monkeypatch, path, settle):
    with monkeypatch.context() as mp:
        off = SA._sim(tmp_path / "off", mp, path, settle_px=settle)
        off.session.run()
        a = SI._strip(off.venue.sent)
    #: the strict switch and the keep-partial switch without a request / without a tagged opening
    with monkeypatch.context() as mp:
        on = SA._sim(tmp_path / "on", mp, path, settle_px=settle, extra={STRICT: "ON"})
        on.session.run()
        b = SI._strip(on.venue.sent)
    #: a 0.5 request, strict: what the unset lane sends
    with monkeypatch.context() as mp:
        half = SA._sim(tmp_path / "half", mp, path, q="0.5", settle_px=settle, extra={STRICT: "ON"})
        half.session.run()
        c = SI._strip(half.venue.sent)
    assert a == b == c and len(a) > 0


def test_package_generator_accepts_20_and_sets_no_limit():
    from tests import test_l5_btc5m_larger_package as LP
    base = LP.build()
    for q in ("5", "10", "20"):
        pkg = LP.build(open_qty=q)
        assert pkg[WW.OPEN_QTY_ENV] == q
        #: STAGE LIMITS: a request above one contract WITHOUT a stage the documents state is not armable
        #: (the campaign preflight's readiness row); the package itself is otherwise unchanged
        assert LP.validate(pkg) == [("self_closing", None, "OPEN_QTY_ABOVE_ONE_WITHOUT_STAGE_LIMITS")]
        #: the request sets NO limit, NO strict flag and NO taker term: every other variable is the base's
        assert {k: v for k, v in pkg.items() if k != WW.OPEN_QTY_ENV}.keys() == base.keys()
        for k in ("L5_BTC5M_STRADDLE_MAX_WINDOW_LOSS_USD", "L5_BTC5M_STRADDLE_MAX_UNMATCHED_USD",
                  "L5_BTC5M_STRADDLE_MAX_SIDE_USD"):
            assert pkg.get(k) == base.get(k)
        assert WW.SIZE_ALL_LIMITS_ENV not in pkg
    for bad in ("20.01", "21", "0"):
        with pytest.raises(SystemExit):
            LP.build(open_qty=bad)
