"""dev/l5-rotation-fix (30 Nov): out-of-band ARMED release, whole-contract
directional ladder, RN1_CANCEL Decimal/float. Real engine (eng fixture)."""
import time
from decimal import Decimal as D

from src import pmus_rn1_replica as R
from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    eng)
from tests.test_pmus_sports_scale import ALL, _cfg


def _band_market(e, v, monkeypatch):
    mk0 = ALL[:12]
    mk = _cfg(e, v, monkeypatch, 3, True, {s: "0.985" for s in mk0},
              {s: ("0.98", "0.99") for s in mk0})
    monkeypatch.setattr(R, "PX_MAX", D("0.95"))
    s = mk[0]
    e.b.m(s)
    e.step_market(s)
    e.b.m(s)["idle_since"] = time.time() - 900
    e.b.m(s)["armed_since"] = time.time() - 900
    e.step_market(s)
    return s


def test_flag_off_out_of_band_flat_market_stays_armed(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "RN1_ARMED_BAND_RELEASE", False)
    s = _band_market(e, v, monkeypatch)
    assert not e.b.m(s).get("done")               # production behaviour
    assert not e.b.m(s)["orders"]


def test_flag_on_out_of_band_flat_market_is_released(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "RN1_ARMED_BAND_RELEASE", True)
    s = _band_market(e, v, monkeypatch)
    mk = e.b.m(s)
    assert mk["done"] and mk["released_flat"]
    assert not mk["orders"]                       # nothing sent, nothing held


def test_flag_on_in_band_armed_market_is_kept(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "RN1_ARMED_BAND_RELEASE", True)
    mk0 = ALL[:16]
    mk = _cfg(e, v, monkeypatch, 8, True, {s: "0.495" for s in mk0},
              {s: ("0.49", "0.50") for s in mk0})[:8]
    for s in mk:
        e.b.m(s)
        e.step_market(s)
        e.b.m(s)["idle_since"] = time.time() - 900
        e.step_market(s)
    assert len(e.sports_active()) == 8


def test_flag_on_market_with_inventory_is_never_released(eng, monkeypatch):
    e, v = eng
    monkeypatch.setattr(M, "RN1_ARMED_BAND_RELEASE", True)
    mk0 = ALL[:12]
    mk = _cfg(e, v, monkeypatch, 3, True, {s: "0.985" for s in mk0},
              {s: ("0.98", "0.99") for s in mk0})
    monkeypatch.setattr(R, "PX_MAX", D("0.95"))
    s = mk[0]
    m_ = e.b.m(s)
    m_["pos"]["YES"] = "1"
    m_["cost"]["YES"] = "0.90"
    m_["idle_since"] = time.time() - 900
    e.step_market(s)
    assert not e.b.m(s).get("done")


def _dir(e, v, monkeypatch, whole):
    mk = _cfg(e, v, monkeypatch, 3)
    monkeypatch.setattr(M, "RN1_WHOLE_QTY", whole)
    monkeypatch.setattr(M, "RN1_DIR_CFG",
                        dict(M.RN1_DIR_CFG, risk_aversion="0.0115"))
    s = mk[0]
    m_ = e.b.m(s)
    prob = {"p": D("0.555"), "lo": D("0.555"), "hi": D("0.555")}
    want = {"YES": None,
            "NO": {"px": D("0.42"), "qty": D("1"), "role": "open"}}
    ladder = [{"side": "NO", "px": D("0.40"), "qty": D("2"),
               "role": "open", "level": 1}]
    return e.rn1_directional_ladder(s, m_, {}, want, ladder,
                                    {"bid": "0.53", "ask": "0.58"},
                                    D("0.01"), D("0.01"), prob)


def test_flag_off_directional_ladder_reproduces_fractional_lot(
        eng, monkeypatch):
    e, v = eng
    out = _dir(e, v, monkeypatch, False)
    assert out and out[0]["qty"] != out[0]["qty"].to_integral_value()


def test_flag_on_directional_ladder_is_whole_contracts(eng, monkeypatch):
    e, v = eng
    out = _dir(e, v, monkeypatch, True)
    assert out and all(l_["qty"] == l_["qty"].to_integral_value()
                       and l_["qty"] >= 1 for l_ in out)


def test_cancel_log_decimal_fair_minus_float_px(eng, capsys):
    e, v = eng

    class _I:
        top = {"tok": {"bid": D("0.55"), "ask": D("0.56"), "t": 0.0}}

        @staticmethod
        def clock():
            return 1.0

    class _G:
        intl = _I()

        @staticmethod
        def token(_s):
            return "tok"
    e.guard = _G()
    e._rn1_cancel_log("aec-cfb-x-y-2026-11-29", "OID1",
                      {"side": "NO", "px": "0.40", "qty": "1"}, "test")
    out = capsys.readouterr().out
    assert "RN1_CANCEL" in out and '"trading_edge":0.045' in out


def test_new_flags_default_off():
    import os
    assert os.getenv("PMUS_RN1_ARMED_BAND_RELEASE") is None or \
        not M.RN1_ARMED_BAND_RELEASE
    assert os.getenv("PMUS_RN1_WHOLE_QTY") is None or not M.RN1_WHOLE_QTY
    src = open(M.__file__).read()
    assert 'getenv("PMUS_RN1_ARMED_BAND_RELEASE",\n' in src
    assert 'os.getenv("PMUS_RN1_WHOLE_QTY", "0")' in src
