"""Whole-position completion layer (dev flag L5_BTC5M_WHOLE_POSITION_MODE)."""
from decimal import Decimal as D

import pytest

from src import l5_whole_position as WP
from src import l5_btc5m_execution as E

UP, DN = WP.UP, WP.DOWN

#: window 1505z, 2026-12-04, at 15:08:20 (after the 0.06@0.30 UP extend)
INV_1505 = {UP: (D("0.38"), D("0.0941")), DN: (D("0.32"), D("0.2357"))}
BOOK_1505 = {"bid": D("0.24"), "ask": D("0.25"), "bid_shares": D("162"),
             "ask_shares": D("1050"), "age_s": 0.01}
KW = dict(fee_coef=D("0.095"), tick=D("0.01"), min_qty=D("0.01"),
          step=D("0.01"), slippage_ticks=0, max_usd=D("0.10"),
          margin=D("0.0005"))


def test_1505z_payoffs_match_report():
    assert WP.payoffs(INV_1505) == (D("0.0502"), D("-0.0098"))


def test_1505z_taker_completion_found_although_marginal_pair_above_one():
    r = WP.taker_completion(INV_1505, [], BOOK_1505, **KW)
    assert r["ok"], r
    assert r["side"] == DN and r["limit"] == D("0.76")
    # pair vs the 0.30 extend is 1.06 > 1, yet both outcomes stay > 0
    assert D("0.30") + r["limit"] > 1
    up, dn = (D(x) for x in r["after"])
    assert up > 0 and dn > 0
    assert r["limit"] * r["qty"] <= D("0.10")      # $0.10 taker cap kept
    # max-min quantity: 0.06 equalises the outcomes after fee
    assert r["qty"] == D("0.06")
    assert r["worst_after"] >= D("0.003")


def test_depth_and_cap_bound_quantity():
    thin = dict(BOOK_1505, bid_shares=D("0.08"))   # haircut 0.25 -> 0.02
    r = WP.taker_completion(INV_1505, [], thin, **KW)
    assert not r["ok"]                             # 0.02 cannot lift worst >= margin
    r2 = WP.taker_completion(INV_1505, [], BOOK_1505,
                             **dict(KW, max_usd=D("0.03")))
    assert not r2["ok"] or r2["limit"] * r2["qty"] <= D("0.03")


def test_no_completion_when_fee_makes_it_unprofitable():
    inv = {UP: (D("0.38"), D("0.0941")), DN: (D("0.32"), D("0.2457"))}
    r = WP.taker_completion(inv, [], BOOK_1505, **KW)
    assert not r["ok"]


def test_resting_subsets_are_counted():
    # a resting UP extend that could fill makes the DOWN completion worse
    rest = [{"side": UP, "price": D("0.30"), "qty": D("0.06")}]
    r = WP.taker_completion(INV_1505, rest, BOOK_1505, **KW)
    r0 = WP.taker_completion(INV_1505, [], BOOK_1505, **KW)
    assert r["worst_after"] <= r0["worst_after"]


PRE = {UP: (D("0.32"), D("0.0761")), DN: (D("0.32"), D("0.2357"))}
EXT = {"side": UP, "price": D("0.30"), "qty": D("0.06")}


def _ev(md, inv=PRE, rest=(), order=EXT, book=BOOK_1505, t=200.0):
    return WP.extend_verdict(md, inv, list(rest), order, book, t, 300.0,
                             dip=D("0.02"), **KW)


def test_strict_refuses_extend_that_breaks_win_win():
    assert min(WP.payoffs(PRE)) > 0
    v = _ev(WP.STRICT)
    assert not v["ok"] and v["why"] == "WIN_WIN_PROTECT"


def test_strict_allows_extend_that_keeps_win_win():
    v = _ev(WP.STRICT, order={"side": UP, "price": D("0.05"), "qty": D("0.02")})
    assert v["ok"]


def test_strict_does_not_stop_accumulation_before_win_win():
    inv = {UP: (D("0.10"), D("0.03")), DN: (D("0"), D("0"))}
    v = _ev(WP.STRICT, inv=inv, order={"side": DN, "price": D("0.70"),
                                       "qty": D("0.02")})
    assert v["ok"]


def test_trajectory_allows_recoverable_dip():
    v = _ev(WP.TRAJECTORY)
    assert v["ok"] and v["why"] == "TRAJECTORY_RECOVERABLE"


def test_trajectory_refuses_when_no_recovery_liquidity():
    dry = dict(BOOK_1505, bid_shares=D("0.01"))
    v = _ev(WP.TRAJECTORY, book=dry)
    assert not v["ok"] and v["why"].startswith("RECOVERY_NOT_CREDIBLE")


def test_trajectory_refuses_late_and_beyond_dip():
    assert _ev(WP.TRAJECTORY, t=280.0)["why"] == "END_OF_WINDOW_NO_EXTEND"
    big = {"side": UP, "price": D("0.30"), "qty": D("0.30")}
    assert _ev(WP.TRAJECTORY, order=big)["why"] == "TRAJECTORY_DIP_EXCEEDED"


def test_mode_default_off(monkeypatch):
    monkeypatch.delenv(WP.MODE_ENV, raising=False)
    assert WP.mode() == WP.OFF
    monkeypatch.setenv(WP.MODE_ENV, "bogus")
    assert WP.mode() == WP.OFF
    monkeypatch.setenv(WP.MODE_ENV, "strict")
    assert WP.mode() == WP.STRICT


def _pos(inv):
    return {s: {"qty": inv[s][0], "cost": inv[s][1]} for s in (UP, DN)}


def _order():
    return {"side": DN, "price": D("0.76"), "qty": D("0.06"),
            "post_only": False, "intent": "BUY",
            "reason": "STRADDLE_COMPLETION",
            "book": {"ask": D("0.76"), "ask_shares": D("162"), "age_s": 0.1}}


def test_executor_legacy_refuses_1505z_completion(monkeypatch):
    monkeypatch.delenv(WP.MODE_ENV, raising=False)
    monkeypatch.setenv(E.TAKER_COMPLETION_MAX_USD_ENV, "0.10")
    f = E.completion_taker_fault(_order(), D("0.38"), D("0.30"), D("0"),
                                 position=_pos(INV_1505))
    assert f is not None and f.startswith("TAKER_PAIR_NOT_PROFITABLE")


def test_executor_whole_position_admits_1505z_completion(monkeypatch):
    monkeypatch.setenv(WP.MODE_ENV, "STRICT")
    monkeypatch.setenv(E.TAKER_COMPLETION_MAX_USD_ENV, "0.10")
    monkeypatch.setenv(E.TAKER_SLIPPAGE_TICKS_ENV, "0")
    f = E.completion_taker_fault(_order(), D("0.38"), D("0.30"), D("0"),
                                 position=_pos(INV_1505))
    assert f is None


def test_executor_whole_position_keeps_notional_cap(monkeypatch):
    monkeypatch.setenv(WP.MODE_ENV, "STRICT")
    monkeypatch.setenv(E.TAKER_COMPLETION_MAX_USD_ENV, "0.04")
    monkeypatch.setenv(E.TAKER_SLIPPAGE_TICKS_ENV, "0")
    f = E.completion_taker_fault(_order(), D("0.38"), D("0.30"), D("0"),
                                 position=_pos(INV_1505))
    assert f == "TAKER_COMPLETION_NOTIONAL_CAP"


def test_executor_whole_position_refuses_unprofitable(monkeypatch):
    monkeypatch.setenv(WP.MODE_ENV, "STRICT")
    monkeypatch.setenv(E.TAKER_COMPLETION_MAX_USD_ENV, "0.10")
    monkeypatch.setenv(E.TAKER_SLIPPAGE_TICKS_ENV, "0")
    o = _order()
    o["price"] = D("0.90")
    o["book"]["ask"] = D("0.90")
    f = E.completion_taker_fault(o, D("0.38"), D("0.30"), D("0"),
                                 position=_pos(INV_1505))
    assert f == "WHOLE_POSITION_NOT_PROFITABLE"


def test_apply_adds_taker_completion_and_drops_breaking_extend():
    from src import l5_btc5m_controller as C
    p = C.Params(taker_completion_only=True, straddle_trajectory_dip_usd=D("0.02"))
    legacy = {"action": "OPEN_FAVORITE", "why": "X",
              "orders": [C._place(DN, D("0.71"), D("0.06"), "STRADDLE_COMPLETION"),
                         C._place(UP, D("0.23"), D("0.30"), "STRADDLE_LEG")]}
    out = WP.apply(legacy, md=WP.STRICT, inv=INV_1505, resting=[], pend=[],
                   book=BOOK_1505, t_s=200.0, params=p)
    comp = [o for o in out["orders"] if o.get("reason") == "STRADDLE_COMPLETION"]
    assert len(comp) == 1 and comp[0]["post_only"] is False
    assert comp[0]["price"] == D("0.76") and comp[0]["book"]["ask"] == D("0.76")
    assert all(C._crossing_admitted(o, p) for o in out["orders"])
    # the 0.30-share UP leg would push the completed position below 0
    assert [d["why"] for d in out["whole_position"]["dropped"]] == [
        "REPLACED_BY_WHOLE_POSITION", "WIN_WIN_PROTECT"]


def test_apply_off_is_identity():
    legacy = {"orders": [{"op": "PLACE"}], "why": "X"}
    assert WP.apply(legacy, md=WP.OFF, inv=INV_1505, resting=[], pend=[],
                    book=BOOK_1505, t_s=1.0, params=None) is legacy


@pytest.mark.parametrize("md", [WP.STRICT, WP.TRAJECTORY])
def test_paired_losing_position_refuses_heavy_side_add(md):
    # 1505z after the 0.30 UP rung: paired, DOWN-win outcome negative
    v = _ev(md, inv=INV_1505, order={"side": UP, "price": D("0.24"),
                                     "qty": D("0.06")})
    assert not v["ok"] and v["why"] == "PAIRED_LOSING_NO_DEEPEN"
    v = _ev(md, inv=INV_1505, order={"side": DN, "price": D("0.75"),
                                     "qty": D("0.06")})
    assert v["ok"] and v["why"] == "PAIRED_REPAIRING"


@pytest.mark.parametrize("md", [WP.STRICT, WP.TRAJECTORY])
def test_opening_legs_are_never_refused_mid_window(md):
    flat = {UP: (D("0"), D("0")), DN: (D("0"), D("0"))}
    assert _ev(md, inv=flat, t=10.0)["ok"]
    one = {UP: (D("0.06"), D("0.0126")), DN: (D("0"), D("0"))}
    assert _ev(md, inv=one, order={"side": DN, "price": D("0.78"),
                                   "qty": D("0.06")}, t=10.0)["ok"]


def test_mode_d_parses(monkeypatch):
    monkeypatch.setenv(WP.MODE_ENV, "completion_only")
    assert WP.mode() == WP.COMPLETION_ONLY


def test_d_keeps_all_legacy_accumulation_and_adds_whole_position_taker():
    from src import l5_btc5m_controller as C
    p = C.Params(taker_completion_only=True)
    legacy = {"action": "OPEN_FAVORITE", "why": "X",
              "orders": [C._place(DN, D("0.71"), D("0.06"), "STRADDLE_COMPLETION"),
                         C._place(UP, D("0.23"), D("0.30"), "STRADDLE_LEG")]}
    out = WP.apply(legacy, md=WP.COMPLETION_ONLY, inv=INV_1505, resting=[],
                   pend=[], book=BOOK_1505, t_s=200.0, params=p)
    ups = [o for o in out["orders"] if o["side"] == UP]
    assert ups == [legacy["orders"][1]]          # heavy-side leg untouched
    dn = [o for o in out["orders"] if o["side"] == DN]
    assert len(dn) == 1 and dn[0]["price"] == D("0.76") and not dn[0]["post_only"]


def test_d_without_a_completion_is_identity_on_orders():
    from src import l5_btc5m_controller as C
    p = C.Params(taker_completion_only=True)
    win = {UP: (D("0.32"), D("0.0761")), DN: (D("0.32"), D("0.2357"))}
    legacy = {"action": "X", "why": "X",
              "orders": [C._place(UP, D("0.30"), D("0.06"), "STRADDLE_LEG")]}
    out = WP.apply(legacy, md=WP.COMPLETION_ONLY, inv=win, resting=[],
                   pend=[], book=BOOK_1505, t_s=290.0, params=p)
    assert out["orders"] == legacy["orders"]     # no END/WIN_WIN filtering in D
    assert out["whole_position"]["completion"] is None


def test_decide_off_is_byte_identical(monkeypatch):
    from src import l5_btc5m_controller as C
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    kw = dict(book={"bid": "0.24", "ask": "0.25", "age_s": 0.1,
                    "bid_shares": "162", "ask_shares": "1050"},
              t_in_window_s=200.0,
              inventory={UP: {"qty": "0.38", "cost": "0.0941"},
                         DN: {"qty": "0.32", "cost": "0.2357"}},
              resting=[], params=C.Params())
    monkeypatch.delenv(WP.MODE_ENV, raising=False)
    a = C.decide(**kw)
    b = C._decide_legacy(**kw)
    assert a == b


# ---- Variant E (RECOVERY_GUARD) -------------------------------------------
EKW = dict(fee_coef=D("0.095"), tick=D("0.01"), slippage_ticks=0,
           max_usd=D("0.10"))


def _o(side, px, qty, post_only=True):
    return {"side": side, "price": D(px), "qty": D(qty), "post_only": post_only}


def test_E_1505z_extend_that_spends_guarantee_is_refused():
    # 1505z before the 0.30 UP extend: the pair was win/win; the extend
    # left DOWN at -0.0098 (see INV_1505)
    pre = {UP: (D("0.32"), D("0.0761")), DN: (D("0.32"), D("0.2357"))}
    v = WP.recovery_verdict(pre, [], _o(UP, "0.30", "0.06"), BOOK_1505,
                            180, 300, **EKW)
    assert not v["ok"], v
    assert v["why"] in ("RECOVERY_COST_EXCEEDS_VALUE", "RECOVERY_BELOW_ZERO")


def test_E_opening_is_legacy_so_accumulation_continues():
    flat = {UP: (D("0"), D("0")), DN: (D("0"), D("0"))}
    v = WP.recovery_verdict(flat, [], _o(UP, "0.30", "0.06"), BOOK_1505,
                            20, 300, **EKW)
    assert v["ok"] and v["why"] in ("OPENING_LEGACY", "KEEPS_GUARANTEE")
    one = {UP: (D("0.06"), D("0.018")), DN: (D("0"), D("0"))}
    v = WP.recovery_verdict(one, [], _o(UP, "0.30", "0.06"), BOOK_1505,
                            40, 300, **EKW)
    assert v["ok"]


def test_E_1510z_second_pair_after_profitable_pair_not_blocked():
    # a completed profitable pair must not stop further accumulation: a
    # cheap completing-side buy keeps the guarantee
    done = {UP: (D("0.10"), D("0.045")), DN: (D("0.10"), D("0.045"))}
    v = WP.recovery_verdict(done, [], _o(DN, "0.40", "0.05"),
                            {"bid": D("0.55"), "ask": D("0.56"),
                             "bid_shares": D("100"), "ask_shares": D("100"),
                             "age_s": 0.0}, 100, 300, **EKW)
    assert v["ok"], v


def test_E_1540z_taker_churn_refused():
    # repeated non-post-only buys of the same side into a paired position:
    # each pays spread+fee and spends guarantee -> refused
    inv = {UP: (D("0.20"), D("0.098")), DN: (D("0.20"), D("0.098"))}
    bk = {"bid": D("0.49"), "ask": D("0.51"), "bid_shares": D("200"),
          "ask_shares": D("200"), "age_s": 0.0}
    v = WP.recovery_verdict(inv, [], _o(UP, "0.51", "0.05", post_only=False),
                            bk, 150, 300, **EKW)
    assert not v["ok"], v


def test_E_no_time_to_recover():
    inv = {UP: (D("0.20"), D("0.098")), DN: (D("0.20"), D("0.098"))}
    v = WP.recovery_verdict(inv, [], _o(UP, "0.45", "0.05"),
                            {"bid": D("0.45"), "ask": D("0.46"),
                             "bid_shares": D("200"), "ask_shares": D("200"),
                             "age_s": 0.0}, 285, 300, **EKW)
    assert not v["ok"] and v["why"] == "NO_TIME_TO_RECOVER"


def test_E_mode_parses(monkeypatch):
    monkeypatch.setenv("L5_BTC5M_WHOLE_POSITION_MODE", "RECOVERY_GUARD")
    assert WP.mode() == "RECOVERY_GUARD"
