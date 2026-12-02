"""PMUS_MARKET_FAIR / PMUS_MARKET_FAIR_HYBRID: the market-derived fair band
(src/pmus_market_fair.py) -- shape, monotonicity, confidence / freshness
refusals, no network -- and the rn1_directional_prob hook: flags off is the
external chain untouched; flags on uses the market band only as configured
and never replaces a refused external fair."""
import socket
from decimal import Decimal as D

import pytest

from src import pmus_market_fair as MF
from src import pmus_sports_two_sided as M
from tests.test_pmus_directional_engine import _fair, _sharp, dr  # noqa: F401
from tests.test_pmus_enabled_mode_safety import en  # noqa: F401
from tests.test_pmus_sports_continuous_controller import SLUG

T0 = 1_800_000_000.0
ENVS = [k for k in MF._DEFAULTS]


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ENVS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(MF, "_REG", None)


def _c(**kw):
    c = MF.cfg()
    c.update(kw)
    return c


def _feed(mf, bid=0.48, ask=0.50, bq=100.0, aq=100.0, n=4, t0=T0, dt=3.0,
          slug="m"):
    for i in range(n):
        assert mf.observe(slug, t0 + i * dt,
                          [[bid, bq], [round(bid - 0.01, 2), 50]],
                          [[ask, aq], [round(ask + 0.01, 2), 50]])
    return t0 + (n - 1) * dt


# ----------------------------------------------------------------- shape
def test_band_has_the_directional_alloc_shape():
    mf = MF.MarketFair()
    t = _feed(mf)
    b = mf.estimate("m", t + 1, _c())
    assert set(("p", "lo", "hi", "source", "age_s")) <= set(b)
    assert all(isinstance(b[k], D) for k in ("p", "lo", "hi"))
    assert b["lo"] <= b["p"] <= b["hi"]
    assert b["source"] == "market:book" and b["age_s"] == "1.0"
    assert 0 < b["conf"] <= 1
    assert D("0.48") <= b["p"] <= D("0.50")


def test_flags_default_off():
    c = MF.cfg()
    assert c["market"] is False and c["hybrid"] is False and c["valid"]
    assert M.MARKET_FAIR is False or __import__("os").getenv(
        "PMUS_MARKET_FAIR", "0") == "1" or __import__("os").getenv(
        "PMUS_MARKET_FAIR_HYBRID", "0") == "1"


# ----------------------------------------------------------- monotonicity
def test_more_bid_depth_never_lowers_p_and_p_stays_inside_the_touch():
    ps = []
    for bq in (5, 20, 100, 400, 2000):
        mf = MF.MarketFair()
        t = _feed(mf, bq=bq, aq=100)
        ps.append(mf.estimate("m", t, _c())["p"])
    assert ps == sorted(ps) and ps[0] < ps[-1]
    assert all(D("0.48") <= p <= D("0.50") for p in ps)


def test_band_widens_with_age_and_with_the_spread():
    mf = MF.MarketFair()
    t = _feed(mf)
    w = [mf.estimate("m", t + a, _c())
         for a in (0, 2, 5, 9)]
    widths = [b["hi"] - b["lo"] for b in w]
    assert widths == sorted(widths) and widths[0] < widths[-1]
    narrow = MF.MarketFair()
    wide = MF.MarketFair()
    t1 = _feed(narrow, 0.49, 0.50)
    t2 = _feed(wide, 0.47, 0.50)
    bn, bw = narrow.estimate("m", t1, _c()), wide.estimate("m", t2, _c())
    assert bw["hi"] - bw["lo"] > bn["hi"] - bn["lo"]


# ------------------------------------------------- confidence / freshness
@pytest.mark.parametrize("setup,why", [
    (dict(age=11), "stale"),
    (dict(n=2), "warmup"),
    (dict(bq=2), "thin_touch"),
    (dict(bid=0.40, ask=0.50), "wide_spread"),
    (dict(bid=0.02, ask=0.03), "px_out_of_range"),
])
def test_refusals(setup, why):
    mf = MF.MarketFair()
    age = setup.pop("age", 0)
    t = _feed(mf, **setup)
    ex = mf.explain("m", t + age, _c())
    assert ex["ok"] is False and ex["band"] is None and ex["why"] == why


def test_unknown_depth_refused_unless_explicitly_allowed():
    mf = MF.MarketFair()
    for i in range(3):
        mf.observe("m", T0 + i, [[0.48, None]], [[0.50, None]])
    assert mf.explain("m", T0 + 2, _c())["why"] == "depth_unknown"
    assert mf.estimate("m", T0 + 2, _c(require_depth=False)) is not None


def test_low_confidence_and_too_wide_bands_are_refused():
    mf = MF.MarketFair()
    t = _feed(mf, 0.46, 0.50)
    assert mf.explain("m", t, _c(min_conf=0.99))["why"] == "low_confidence"
    assert mf.explain("m", t, _c(max_band=0.01))["why"] == "band_too_wide"


def test_invalid_configuration_fails_closed(monkeypatch):
    monkeypatch.setenv("PMUS_MARKET_FAIR_MAX_AGE_S", "nan")
    c = MF.cfg()
    assert c["valid"] is False
    mf = MF.MarketFair()
    t = _feed(mf)
    assert mf.explain("m", t, c)["why"] == "config_invalid"
    monkeypatch.setenv("PMUS_MARKET_FAIR_MAX_AGE_S", "-1")
    assert MF.cfg()["valid"] is False


def test_crossed_or_one_sided_books_are_not_used():
    mf = MF.MarketFair()
    assert not mf.observe("m", T0, [[0.48, 10]], [])
    mf.observe("m", T0, [[0.50, 10]], [[0.49, 10]])
    assert mf.explain("m", T0, _c())["why"] == "crossed"


def test_related_bands_agreeing_narrow_and_disagreeing_only_widen():
    mf = MF.MarketFair()
    t = _feed(mf)
    base = mf.estimate("m", t, _c())
    agree = mf.estimate("m", t, _c(), related=[
        {"p": "0.49", "lo": "0.485", "hi": "0.495", "age_s": 1}])
    far = mf.estimate("m", t, _c(), related=[
        {"p": "0.70", "lo": "0.69", "hi": "0.71", "age_s": 1}])
    assert agree["hi"] - agree["lo"] <= base["hi"] - base["lo"]
    assert far is None or (far["lo"] <= base["lo"] and
                           far["hi"] >= base["hi"])


# ---------------------------------------------------------------- hybrid
def _b(p, lo, hi, age=None, src="intl"):
    return {"p": D(p), "lo": D(lo), "hi": D(hi), "source": src,
            "age_s": None if age is None else str(age)}


def test_hybrid_combines_by_inverse_variance_when_they_agree():
    ext, mkt = _b("0.60", "0.59", "0.61"), _b("0.58", "0.56", "0.60")
    h = MF.combine(ext, mkt, _c())
    assert D("0.58") < h["p"] < D("0.60")
    assert h["p"] - D("0.58") > D("0.60") - h["p"]   # nearer the tighter
    assert h["hi"] - h["lo"] < D("0.02")
    assert h["source"] == "hybrid:intl+market"


def test_hybrid_refuses_disagreement_and_stale_external():
    assert MF.combine(_b("0.60", "0.59", "0.61"),
                      _b("0.50", "0.49", "0.51"), _c()) is None
    assert MF.combine(_b("0.60", "0.59", "0.61", age=31),
                      _b("0.60", "0.59", "0.61"), _c()) is None
    assert MF.combine(None, _b("0.60", "0.59", "0.61"), _c()) is None
    ext = _b("0.60", "0.59", "0.61")
    assert MF.combine(ext, None, _c()) == ext


# ------------------------------------------------------------ no network
def test_no_network_is_touched(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network")
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    mf = MF.MarketFair()
    t = _feed(mf)
    assert mf.estimate("m", t, _c()) is not None
    src = open(MF.__file__).read()
    for bad in ("import requests", "import urllib", "import socket",
                "http.client", "aiohttp", "websocket"):
        assert bad not in src


def test_external_mapped_fails_closed_on_error():
    class G:
        def token(self, slug):
            raise RuntimeError

    class E:
        guard = G()
    assert MF.external_mapped(E(), "x") is True


# ------------------------------------------------------- engine (flags)
def _depth(e, monkeypatch, bid="0.48", ask="0.50", bq=200, aq=200):
    lv = {"bids": [(bid, str(bq))], "asks": [(ask, str(aq))], "age_s": 0.2,
          "source": "ws_depth_tape"}
    monkeypatch.setattr(e, "taker_shadow_levels", lambda slug: dict(lv))


def test_flag_off_rn1_directional_prob_is_the_external_chain(
        dr, monkeypatch):
    e, _v, _ = dr
    assert M.MARKET_FAIR is False
    monkeypatch.setattr(MF, "engine_prob", lambda *a, **k: (_ for _ in ())
                        .throw(AssertionError("hook called")))
    _depth(e, monkeypatch)
    _fair(e, monkeypatch, "0.60", settled=False)
    assert e.rn1_directional_prob(SLUG) is None
    _fair(e, monkeypatch, "0.60")
    a, b = e.rn1_directional_prob(SLUG), e._rn1_directional_prob_ext(SLUG)
    assert a == b and a["source"] == "intl"


def _on(monkeypatch, market=True, hybrid=False):
    monkeypatch.setattr(M, "MARKET_FAIR", True)
    monkeypatch.setenv("PMUS_MARKET_FAIR", "1" if market else "0")
    monkeypatch.setenv("PMUS_MARKET_FAIR_HYBRID", "1" if hybrid else "0")
    monkeypatch.setenv("PMUS_MARKET_FAIR_MIN_OBS", "1")


def test_flag_on_fallback_used_only_without_any_external_source(
        dr, monkeypatch):
    e, _v, _ = dr
    _on(monkeypatch)
    _depth(e, monkeypatch)
    _fair(e, monkeypatch, "0.60", settled=False)
    p = e.rn1_directional_prob(SLUG)
    assert p is not None and p["source"] == "market:book"
    assert D("0.48") <= p["p"] <= D("0.50")
    # a stale sportsbook fair exists -> the external chain REFUSED: no
    # replacement by the market band
    monkeypatch.setattr(M, "RN1_DIR_SHARP", True)
    _sharp(e, "0.60", age_s=M.RN1_DIR_SHARP_MAX_AGE_S + 5)
    assert e.rn1_directional_prob(SLUG) is None


def test_flag_on_fallback_refuses_stale_or_missing_depth(dr, monkeypatch):
    e, _v, _ = dr
    _on(monkeypatch)
    _fair(e, monkeypatch, "0.60", settled=False)
    monkeypatch.setattr(e, "taker_shadow_levels", lambda slug: None)
    assert e.rn1_directional_prob(SLUG) is None
    lv = {"bids": [("0.48", "200")], "asks": [("0.50", "200")],
          "age_s": 60.0}
    monkeypatch.setattr(e, "taker_shadow_levels", lambda slug: dict(lv))
    assert e.rn1_directional_prob(SLUG) is None


def test_hybrid_only_never_creates_a_fair(dr, monkeypatch):
    e, _v, _ = dr
    _on(monkeypatch, market=False, hybrid=True)
    _depth(e, monkeypatch)
    _fair(e, monkeypatch, "0.60", settled=False)
    assert e.rn1_directional_prob(SLUG) is None


def test_hybrid_combines_with_the_external_band_or_refuses(dr, monkeypatch):
    e, _v, _ = dr
    _on(monkeypatch, market=False, hybrid=True)
    _fair(e, monkeypatch, "0.60")
    _depth(e, monkeypatch, "0.59", "0.61")
    p = e.rn1_directional_prob(SLUG)
    assert p["source"] == "hybrid:intl+market" and "hybrid" in p
    monkeypatch.setattr(MF, "_REG", None)
    _depth(e, monkeypatch, "0.40", "0.42")
    assert e.rn1_directional_prob(SLUG) is None          # disagreement
    # no usable market band -> the external band unchanged
    monkeypatch.setattr(MF, "_REG", None)
    monkeypatch.setattr(e, "taker_shadow_levels", lambda slug: None)
    assert e.rn1_directional_prob(SLUG) == e._rn1_directional_prob_ext(SLUG)


def test_market_flag_alone_leaves_an_external_fair_untouched(
        dr, monkeypatch):
    e, _v, _ = dr
    _on(monkeypatch, market=True, hybrid=False)
    _fair(e, monkeypatch, "0.60")
    _depth(e, monkeypatch, "0.40", "0.42")
    assert e.rn1_directional_prob(SLUG) == e._rn1_directional_prob_ext(SLUG)
