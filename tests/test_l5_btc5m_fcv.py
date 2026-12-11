"""L5_BTC5M_WINWIN_FCV: fill-conditioned valuation for Win-Win accumulation admission (default off)."""
from __future__ import annotations

import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_fcv as FCV
from src import l5_winwin_decide as WW
from tests.test_l5_btc5m_execution import clean_env  # noqa: F401


@pytest.fixture(autouse=True)
def env(clean_env, monkeypatch):  # noqa: F811
    for k in (FCV.ENV, FCV.PARAMS_ENV, C.WINWIN_FAIR_BAND_ENV, C.WINWIN_SELECTIVE_COMPLETION_ENV):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")


PARAMS = C.Params()
BOOK = {"bid": "0.60", "ask": "0.62", "age_s": 0.1}
INV_UP = {"UP": {"qty": "1", "cost": "0.55"}, "DOWN": {"qty": "0", "cost": "0"}}


def _acc(side, px, qty="1"):
    return C._place(side, D(px), D(qty), C.ACCUM_REASON)


def _narrow(orders, inventory=INV_UP, p_up="0.75", book=BOOK, t=100.0):
    res = {"action": "PLACE", "why": C.ACCUM_REASON, "orders": [dict(o) for o in orders],
           "evaluation": {"accumulation": {"action": "PLACE"}}}
    return C._winwin_narrow_accumulation(res, inventory=inventory, resting=[], params=PARAMS,
                                         p_up=p_up, book=book, t_in_window_s=t)


# ---------------------------------------------------------------- config

def test_flag_parsing_and_fail_closed_params():
    assert not FCV.on({}) and not FCV.on({FCV.ENV: "on"}) and FCV.on({FCV.ENV: "ON"})
    assert FCV.config({}) == FCV.DEFAULTS
    c = FCV.config({FCV.PARAMS_ENV: "w=0.5, k=0"})
    assert c["w"] == D("0.5") and c["k"] == D("0") and c["r0"] == D("0.02")
    for bad in ("w=2", "k=-0.1", "zz=1", "w", "w=abc", "r0=nan", "late_s=900"):
        assert FCV.config({FCV.PARAMS_ENV: bad}) is FCV.INVALID, bad


def test_side_fair_math():
    cfg = dict(FCV.DEFAULTS, w=D("0.5"), k=D("0.5"), r0=D("0.02"))
    r = FCV.side_fair(side="UP", px=D("0.58"), p_up="0.70", bid="0.60", ask="0.62", t_left_s=200, cfg=cfg)
    # base = .5*.61 + .5*.70 = .655 ; res = .02 + .5*(.61-.58) = .035 ; fair = .62
    assert r["base"] == D("0.655") and r["res"] == D("0.035") and r["fair"] == D("0.620")
    r = FCV.side_fair(side="DOWN", px=D("0.30"), p_up="0.70", bid="0.60", ask="0.62", t_left_s=200, cfg=cfg)
    # DOWN mid .39, p .30 -> base .345 ; res .02 + .5*.09 = .065
    assert r["mid"] == D("0.39") and r["fair"] == D("0.280")
    # late-window term only when configured
    c2 = dict(cfg, kt=D("0.1"), late_s=D("100"))
    assert FCV.side_fair(side="UP", px=D("0.58"), p_up="0.70", bid="0.60", ask="0.62", t_left_s=50,
                         cfg=c2)["res"] == D("0.085")
    for bad in (dict(p_up=None), dict(bid=None), dict(bid="0.62", ask="0.60"), dict(p_up="1.5")):
        kw = dict(side="UP", px=D("0.5"), p_up="0.7", bid="0.6", ask="0.62", t_left_s=1, cfg=cfg)
        kw.update(bad)
        assert FCV.side_fair(**kw) is None
    assert FCV.side_fair(side="UP", px=D("0.5"), p_up="0.7", bid="0.6", ask="0.62", t_left_s=1,
                         cfg=FCV.INVALID) is None


def test_prior_reproduces_current_band_exactly():
    """w = k = kt = 0, r0 = band: identical decisions to today's p_up -/+ band (shrinkage prior)."""
    cfg = dict(FCV.DEFAULTS, w=D("0"), k=D("0"), kt=D("0"), r0=D("0.02"))
    rnd = random.Random(3)
    for _ in range(300):
        p = D(rnd.randint(5, 95)) / 100
        bid = D(rnd.randint(2, 96)) / 100
        side = rnd.choice(("YES", "NO"))
        px = D(rnd.randint(2, 97)) / 100
        hu, hd = D(rnd.randint(0, 3)), D(rnd.randint(0, 3))
        inv = {"YES": (hu, hu * D("0.5")), "NO": (hd, hd * D("0.4"))}
        role = "open" if (hu if side == "YES" else hd) == 0 else "extend"
        cand = [{"side": side, "px": px, "qty": D("2"), "role": role}]
        kw = dict(semantics="binary", inventory=inv, outstanding=[], candidates=cand, tick="0.01")
        a = WW.decide(fair_yes_lo=max(D(".01"), p - D(".02")), fair_yes_hi=min(D(".99"), p + D(".02")), **kw)
        lo, hi = max(D(".01"), p - D(".02")), min(D(".99"), p + D(".02"))
        if not (lo <= hi) or lo != p - D(".02") or hi != p + D(".02"):
            continue
        b = WW.decide(fair_fn=FCV.fair_fn(p_up=p, bid=bid, ask=bid + D("0.02"), t_left_s=100, cfg=cfg), **kw)
        assert [(k["px"], k["qty"]) for k in a["kept"]] == [(k["px"], k["qty"]) for k in b["kept"]]
        assert a["decisions"][0]["action"] == b["decisions"][0]["action"]


# ---------------------------------------------------------------- decide(fair_fn=...)

def test_fair_fn_never_raises_price_or_qty_and_never_values_completions():
    calls = []

    def ff(side, px):
        calls.append((side, px))
        return None, {"why": "x"}
    inv = {"YES": (D("2"), D("1.0")), "NO": (D("0"), D("0"))}
    r = WW.decide(semantics="binary", inventory=inv, outstanding=[], fair_fn=ff, candidates=[
        {"side": "NO", "px": D("0.40"), "qty": D("2"), "role": "complete"},
        {"side": "YES", "px": D("0.50"), "qty": D("1"), "role": "extend"}])
    assert [d["action"] for d in r["decisions"]] == ["keep", "drop"]
    assert r["decisions"][0]["why"] == "completion_passthrough"
    assert r["decisions"][1]["why"] == "no_conservative_fair"
    assert calls == [("YES", D("0.50"))]                     # completion never valued
    r = WW.decide(semantics="binary", inventory=inv, outstanding=[],
                  fair_fn=lambda s, p: (D("0.99"), {}), candidates=[
                      {"side": "YES", "px": D("0.50"), "qty": D("1"), "role": "extend"}])
    k = r["kept"][0]
    assert k["px"] <= D("0.50") and k["qty"] <= D("1")


def test_fair_fn_evaluated_at_each_reprice():
    seen = []

    def ff(side, px):
        seen.append(px)
        return D("0.5") + (D("0.5") - px) / 2, {"px": px}   # lower px -> slightly better fair
    inv = {"YES": (D("0"), D("0")), "NO": (D("0"), D("0"))}
    r = WW.decide(semantics="binary", inventory=inv, outstanding=[], fair_fn=ff, candidates=[
        {"side": "YES", "px": D("0.52"), "qty": D("1"), "role": "open"}])
    # 0.52: fair .49 -> EV<0 ; 0.51: fair .495 -> <0 ; 0.50: fair .5 -> 0 (not > 0) -> drop
    assert seen == [D("0.52"), D("0.51"), D("0.50")] and not r["kept"]


# ---------------------------------------------------------------- controller

def test_flag_off_is_identical_and_records_no_fcv(monkeypatch):
    orders = [_acc("UP", "0.60"), _acc("DOWN", "0.38")]
    a = _narrow(orders)
    monkeypatch.setenv(FCV.PARAMS_ENV, "w=1")                # params alone do nothing
    b = _narrow(orders)
    assert a == b
    assert all("fcv" not in c for c in a["evaluation"]["winwin_accum_trace"]["candidates"])


def test_flag_on_changes_valuation_records_trace_and_keeps_completion(monkeypatch):
    monkeypatch.setenv(FCV.ENV, "ON")
    # p_up 0.75 band fair 0.73 keeps UP@0.60 today; mid 0.61: FCV fair = .35*.61+.65*.75 - .02 - .4*.01
    out = _narrow([_acc("UP", "0.60"), _acc("DOWN", "0.38")])
    up, dn = out["evaluation"]["winwin_accum_trace"]["candidates"]
    assert up["decision"] == "keep" and up["fcv"]["mid"] == "0.61" and up["fcv"]["p"] == "0.75"
    assert D(up["fair_used"]) == D("0.35") * D("0.61") + D("0.65") * D("0.75") - D("0.02") - D("0.004")
    assert dn["reason"] == "completion_passthrough" and "fcv" not in dn
    # a p_up far above the market: today admits, FCV (mid-anchored) rejects; completion still kept
    monkeypatch.delenv(FCV.ENV)
    base = _narrow([_acc("UP", "0.55"), _acc("DOWN", "0.38")], p_up="0.80",
                   book={"bid": "0.56", "ask": "0.58"})
    monkeypatch.setenv(FCV.ENV, "ON")
    monkeypatch.setenv(FCV.PARAMS_ENV, "w=1,k=1")
    on = _narrow([_acc("UP", "0.55"), _acc("DOWN", "0.38")], p_up="0.80",
                 book={"bid": "0.56", "ask": "0.58"})
    assert [o["side"] for o in base["orders"]] == ["UP", "DOWN"]
    assert [o["side"] for o in on["orders"]] == ["DOWN"]
    assert on["orders"][0]["price"] == D("0.38") and on["orders"][0]["qty"] == D("1")


def test_invalid_params_drop_adds_never_completions(monkeypatch):
    monkeypatch.setenv(FCV.ENV, "ON")
    monkeypatch.setenv(FCV.PARAMS_ENV, "w=7")
    out = _narrow([_acc("UP", "0.60"), _acc("DOWN", "0.38")])
    assert [o["side"] for o in out["orders"]] == ["DOWN"]
    c = out["evaluation"]["winwin_accum_trace"]["candidates"][0]
    assert c["reason"] == "no_conservative_fair" and c["fcv"]["why"] == "fcv_params_invalid"


def test_limits_never_exceeded_randomised(monkeypatch):
    """Over random books/p_up/inventories: FCV only drops or lowers; qty never grows; maker only;
    completions identical to flag-off."""
    rnd = random.Random(5)
    for _ in range(150):
        b = D(rnd.randint(3, 95)) / 100
        book = {"bid": str(b), "ask": str(b + D("0.01") * rnd.randint(1, 3))}
        p = str(D(rnd.randint(2, 98)) / 100)
        hu, hd = rnd.randint(0, 3), rnd.randint(0, 3)
        inv = {"UP": {"qty": str(hu), "cost": str(D(hu) * D("0.5"))},
               "DOWN": {"qty": str(hd), "cost": str(D(hd) * D("0.45"))}}
        orders = [_acc("UP", str(max(D("0.01"), b - D("0.01") * rnd.randint(0, 5))), str(rnd.randint(1, 4))),
                  _acc("DOWN", str(max(D("0.01"), 1 - b - D("0.01") * rnd.randint(1, 6))), str(rnd.randint(1, 4)))]
        monkeypatch.delenv(FCV.ENV, raising=False)
        off = _narrow(orders, inventory=inv, p_up=p, book=book, t=rnd.uniform(0, 260))
        monkeypatch.setenv(FCV.ENV, "ON")
        on = _narrow(orders, inventory=inv, p_up=p, book=book, t=rnd.uniform(0, 260))
        src = {o["side"]: o for o in orders}
        for o in on["orders"]:
            assert o["price"] <= src[o["side"]]["price"] and o["qty"] <= src[o["side"]]["qty"]
            assert o.get("post_only", True) is True
        roles = {c["side"]: c for c in on["evaluation"]["winwin_accum_trace"]["candidates"]}
        for s in ("UP", "DOWN"):
            if roles[s]["role"] == "completion":
                assert [x for x in on["orders"] if x["side"] == s] == [x for x in off["orders"] if x["side"] == s]


# ---- FCV per-window A/B (L5_BTC5M_WINWIN_FCV=ALTERNATE) -------------------
def test_fcv_arm_alternate_assignment():
    from src import l5_btc5m_fcv as F
    assert F.arm(39, {"L5_BTC5M_WINWIN_FCV": "ALTERNATE"})["arm"] == "B"
    assert F.arm(70, {"L5_BTC5M_WINWIN_FCV": "ALTERNATE"})["arm"] == "A"
    assert F.arm(None, {"L5_BTC5M_WINWIN_FCV": "ALTERNATE"})["on"] is False
    assert F.arm(39, {})["mode"] == "OFF"
    assert F.arm(70, {"L5_BTC5M_WINWIN_FCV": "ON"})["on"] is True
    # ALTERNATE never turns the process-wide flag on
    assert F.on({"L5_BTC5M_WINWIN_FCV": "ALTERNATE"}) is False


def test_params_winwin_fcv_default_false():
    from src import l5_btc5m_controller as C
    assert C.Params().winwin_fcv is False


def test_params_winwin_fcv_equals_flag_on_and_alternate_env_alone_is_off(monkeypatch):
    orders = [_acc("UP", "0.55"), _acc("DOWN", "0.38")]
    kw = dict(p_up="0.80", book={"bid": "0.56", "ask": "0.58"})
    monkeypatch.setenv(FCV.PARAMS_ENV, "w=1,k=1")
    off = _narrow(orders, **kw)
    # ALTERNATE in the env without the per-window Params bit: existing valuation (arm A)
    monkeypatch.setenv(FCV.ENV, "ALTERNATE")
    arm_a = _narrow(orders, **kw)
    assert arm_a == off
    # arm B: executor sets Params.winwin_fcv=True -> identical to the ON flag
    res = {"action": "PLACE", "why": C.ACCUM_REASON, "orders": [dict(o) for o in orders],
           "evaluation": {"accumulation": {"action": "PLACE"}}}
    pb = C.Params(winwin_fcv=True)
    arm_b = C._winwin_narrow_accumulation(res, inventory=INV_UP, resting=[], params=pb,
                                          p_up=kw["p_up"], book=kw["book"], t_in_window_s=100.0)
    monkeypatch.setenv(FCV.ENV, "ON")
    on = _narrow(orders, **kw)
    assert arm_b == on and arm_b != off
