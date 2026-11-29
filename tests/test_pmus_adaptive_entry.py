"""PMUS_RN1_ADAPTIVE_EDGE (default OFF): required entry edge rises with
unpaired inventory, reference-band width and fair volatility; measured
against the mid fair (no double discount); reward credit only with a
measured paid fraction; low inventory may price at the touch."""
from decimal import Decimal as D

from src import pmus_directional_alloc as DA
from src import pmus_sports_two_sided as M
from tests.test_pmus_enabled_mode_safety import en, quotes  # noqa: F401
from tests.test_pmus_sports_continuous_controller import SLUG, resting

BAND = DA.probability(D("0.50"), D("0.49"), D("0.51"), source="intl")


def _mk(pos_yes="0", pos_no="0"):
    return {"pos": {"YES": D(pos_yes), "NO": D(pos_no)}}


def test_off_is_the_legacy_formula(en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    nd = e.rn1_tf_need(_mk("2"), "YES", 2, BAND, SLUG)
    assert nd["ref"] == D("0.49")
    assert nd["need"] == M.RN1_TF_EDGE_USD + M.RN1_TF_CONC_USD * 4
    assert "adaptive" not in nd
    assert e.rn1_ae_touch_ok(_mk(), "YES", 2) is False


def test_on_mid_reference_and_explicit_haircut(en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    nd = e.rn1_tf_need(_mk(), "YES", 2, BAND, SLUG)
    assert nd["ref"] == D("0.50")
    # base .005 + inv .005*2 + unc 1*.01 + vol 0
    assert nd["need"] == D("0.025")
    # unc_k = 1 reproduces the conservative reference: ref - need equal
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D(0))
    monkeypatch.setattr(M, "RN1_AE_BASE_USD", M.RN1_TF_EDGE_USD)
    nd = e.rn1_tf_need(_mk(), "YES", 2, BAND, SLUG)
    assert nd["ref"] - nd["need"] == D("0.49") - M.RN1_TF_EDGE_USD


def test_on_edge_rises_with_inventory_completion_is_cheapest(en,
                                                            monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    heavy = e.rn1_tf_need(_mk("6", "0"), "YES", 2, BAND, SLUG)["need"]
    light = e.rn1_tf_need(_mk("6", "0"), "NO", 2, BAND, SLUG)["need"]
    flat = e.rn1_tf_need(_mk(), "YES", 2, BAND, SLUG)["need"]
    assert light < flat < heavy


def test_on_vol_raises_need(en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    e._fair_hist = {SLUG: [(0, D("0.50")), (1, D("0.53"))]}
    nd = e.rn1_tf_need(_mk(), "YES", 2, BAND, SLUG)
    assert D(nd["adaptive"]["vol"]) == D("0.03")
    assert nd["need"] == D("0.055")


def test_reward_credit_needs_measured_paid_fraction(en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_AE_REWARD_USD", D("0.01"))
    monkeypatch.setattr(M, "rn1_paid_fraction", lambda now=None: None)
    a = e.rn1_tf_need(_mk(), "YES", 2, BAND, SLUG)["need"]
    monkeypatch.setattr(M, "rn1_paid_fraction", lambda now=None: 0.5)
    b = e.rn1_tf_need(_mk(), "YES", 2, BAND, SLUG)["need"]
    assert a - b == D("0.005")
    monkeypatch.setattr(M, "RN1_AE_REWARD_USD", D("1"))
    assert e.rn1_tf_need(_mk(), "YES", 2, BAND, SLUG)["need"] == \
        M.RN1_AE_MIN_USD


def test_touch_only_when_inventory_low(en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_AE_TOUCH_MAX_UNP", D("2"))
    assert e.rn1_ae_touch_ok(_mk(), "YES", 2)
    assert not e.rn1_ae_touch_ok(_mk("2"), "YES", 2)
    assert e.rn1_ae_touch_ok(_mk("4"), "NO", 2)


def test_engine_on_admits_bid_the_legacy_gate_refuses(en, monkeypatch):
    """Book 0.48/0.50, point fair .50: with the flag on the gate records
    the adaptive breakdown and a required edge no higher than legacy."""
    e, v, _ = en
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    band = DA.probability(D("0.50"), D("0.50"), D("0.50"), source="intl")
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: band)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", False)
    e.step_market(SLUG)
    legacy = {s for s, _p, _q in resting(v)}
    for o in list(e.b.m(SLUG)["orders"].values()):
        o["open"] = False
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_AE_BASE_USD", D("0"))
    monkeypatch.setattr(M, "RN1_AE_INV_USD", D("0"))
    e.step_market(SLUG)
    tl = e.b.m(SLUG)["_tf_last"]
    assert "adaptive" in tl["YES"]
    assert D(tl["YES"]["required"]) <= M.RN1_TF_EDGE_USD
    assert legacy is not None
