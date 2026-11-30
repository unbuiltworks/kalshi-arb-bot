"""PMUS_RN1_AE_MARGINAL_INV (default OFF, owner #251): the adaptive edge's
inventory term is the order's marginal whole-book risk, not
AE_INV * unpaired-after-fill."""
from decimal import Decimal as D

import pytest

from src import pmus_directional_alloc as DA
from src import pmus_rn1_marginal_inv as MI
from src import pmus_sports_two_sided as M
from tests.test_pmus_enabled_mode_safety import en, quotes  # noqa: F401
from tests.test_pmus_sports_continuous_controller import SLUG

BAND = DA.probability(D("0.50"), D("0.49"), D("0.51"), source="intl")
SK, CK = D("0.01"), D("0.005")


def _c(side, q, y="0", n="0", others=()):
    return MI.charge(side, D(q), {"YES": D(y), "NO": D(n)}, D("0.5"),
                     list(others), SK, CK)


def test_flat_charge_does_not_scale_with_quantity():
    a, b = _c("YES", 2)["charge"], _c("YES", 5)["charge"]
    assert a == b == D("0.005")          # SIG_K * sqrt(.25)


def test_concentration_grows_with_existing_same_side_imbalance():
    flat = _c("YES", 2)["charge"]
    heavy = _c("YES", 2, y="6")["charge"]
    assert heavy == flat + CK * 6
    # a bid that reduces the imbalance pays nothing for inventory
    assert _c("NO", 2, y="6")["charge"] == 0


def test_other_markets_diversify_the_initial_term():
    alone = _c("YES", 2)["init"]
    div = _c("YES", 2, others=[(D("0.5"), D("10"))])["init"]
    assert 0 < div < alone
    assert MI.conservative_net(D(2), D(0), D(0), D(5)) == D(3)
    assert MI.conservative_net(D(2), D(0), D(3), D(0)) == D(5)


def test_flag_off_keeps_linear_term(en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_AE_MARGINAL_INV", False)
    nd = e.rn1_tf_need({"pos": {"YES": D(0), "NO": D(0)}}, "YES", 2,
                       BAND, SLUG)
    assert nd["need"] == D("0.025")
    assert "marginal_inv" not in nd["adaptive"]


def test_flag_on_need_uses_marginal_term(en, monkeypatch):
    e, _v, _ = en
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_AE_MARGINAL_INV", True)
    mk = {"pos": {"YES": D(0), "NO": D(0)}}
    n2 = e.rn1_tf_need(mk, "YES", 2, BAND, SLUG)
    n5 = e.rn1_tf_need(mk, "YES", 5, BAND, SLUG)
    assert "error" not in n2["adaptive"]["marginal_inv"]
    # base .005 + unc .01 + init .01*.5
    assert n2["need"] == n5["need"] == D("0.020")


@pytest.mark.parametrize("pos_yes", ["0", "3"])
def test_engine_runtime_flag_on_no_errors(en, monkeypatch, pos_yes):
    """Real Engine.step_market with the flag on: the gate runs, records
    the marginal breakdown and never falls back on an error."""
    e, v, _ = en
    monkeypatch.setattr(M, "RN1_TRADING_FIRST", True)
    monkeypatch.setattr(M, "RN1_ADAPTIVE_EDGE", True)
    monkeypatch.setattr(M, "RN1_AE_MARGINAL_INV", True)
    band = DA.probability(D("0.50"), D("0.50"), D("0.50"), source="intl")
    monkeypatch.setattr(e, "rn1_directional_prob", lambda slug: band)
    e.b.m(SLUG)["pos"]["YES"] = D(pos_yes)
    calls = []
    real = e.rn1_marginal_inv

    def spy(*a, **k):
        out = real(*a, **k)
        calls.append(out)
        return out
    monkeypatch.setattr(e, "rn1_marginal_inv", spy)
    e.step_market(SLUG)
    assert calls, "marginal term never evaluated"
    tl = e.b.m(SLUG)["_tf_last"]
    seen = [tl[s]["adaptive"]["marginal_inv"] for s in ("YES", "NO")
            if isinstance(tl.get(s), dict) and "adaptive" in tl[s]
            and "marginal_inv" in tl[s]["adaptive"]]
    assert seen
    for mi in seen:
        assert "error" not in mi
