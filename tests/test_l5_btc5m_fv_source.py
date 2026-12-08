"""L5_BTC5M_FV_SOURCE: MODEL (default) is bit-identical to the pre-change controller; MID substitutes the
book mid for p_up everywhere p_up feeds a gate or a size."""
from __future__ import annotations

import copy
import importlib.util
import subprocess
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest

from src import l5_btc5m_controller as C
from tests.test_l5_btc5m_winwin_decide import _corpus

BASE_SHA = "7c53618e6aba7b560e24a861418cb5ebfb37294f"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    for k in (C.WINWIN_ENV, C.WINWIN_SELECTIVE_COMPLETION_ENV, C.FV_SOURCE_ENV):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """The controller exactly as it was before this change, from git."""
    try:
        src = subprocess.run(["git", "show", f"{BASE_SHA}:src/l5_btc5m_controller.py"], cwd=ROOT,
                             capture_output=True, check=True, timeout=30).stdout
    except Exception:                                     # noqa: BLE001
        pytest.skip("base commit not available in this checkout")
    f = tmp_path_factory.mktemp("base") / "l5_btc5m_controller_base.py"
    f.write_bytes(src)
    spec = importlib.util.spec_from_file_location("src.l5_btc5m_controller_base", f)
    m = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = m
    spec.loader.exec_module(m)
    return m


def _kw(kw, base):
    """Corpus inputs rebuilt with the base module's own Params class."""
    k = copy.deepcopy(kw)
    k["params"] = base.Params(**{f: getattr(kw["params"], f) for f in kw["params"].__dataclass_fields__})
    return k


def test_default_is_model_and_only_exact_mid_switches(monkeypatch):
    assert C.fv_source() == "MODEL"
    for v in ("", "mid", "Mid", "MID ", "MODEL", "MICRO", "1"):
        monkeypatch.setenv(C.FV_SOURCE_ENV, v)
        assert C.fv_source() == "MODEL"
    monkeypatch.setenv(C.FV_SOURCE_ENV, "MID")
    assert C.fv_source() == "MID"


@pytest.mark.parametrize("fv", [None, "MODEL", "mid", ""])
@pytest.mark.parametrize("winwin", [None, "ON"])
def test_model_bit_identical_to_base_commit(monkeypatch, base, fv, winwin):
    if fv is not None:
        monkeypatch.setenv(C.FV_SOURCE_ENV, fv)
    if winwin is not None:
        monkeypatch.setenv(C.WINWIN_ENV, winwin)
    n = 0
    for kw in _corpus(n=600, seed=11):
        for extra in ({}, {"p_age_s": 0.5}):
            k = dict(kw, **extra)
            a = C.decide(**copy.deepcopy(k))
            b = base.decide(**_kw(k, base))
            assert repr(a) == repr(b)
            n += any(o.get("op") == "PLACE" for o in a["orders"])
    assert n > 20   # the corpus exercises placing decisions, not only holds


@pytest.mark.parametrize("winwin", [None, "ON"])
def test_mid_equals_base_fed_the_mid(monkeypatch, base, winwin):
    """MID == the old controller handed p_up = book mid (source BOOK_MID, age 0), plus the fv trace;
    the model p_up the caller passes is ignored."""
    monkeypatch.setenv(C.FV_SOURCE_ENV, "MID")
    if winwin is not None:
        monkeypatch.setenv(C.WINWIN_ENV, winwin)
    for kw in _corpus(n=400, seed=5):
        a = C.decide(**copy.deepcopy(kw))
        bk = kw["book"]
        mid = (D(bk["bid"]) + D(bk["ask"])) / 2
        k = _kw(dict(kw, p_up=mid, p_source="BOOK_MID", p_age_s=0.0), base)
        b = base.decide(**k)
        fv = a["evaluation"].pop("fv")
        assert fv["fv_source"] == "MID" and D(fv["p_mid"]) == mid
        assert repr(a) == repr(b)
        other = C.decide(**dict(copy.deepcopy(kw), p_up="0.99" if kw["p_up"] != "0.99" else "0.01"))
        other["evaluation"].pop("fv")
        assert repr(other) == repr(b)


def test_mid_unreadable_or_crossed_book_gives_no_probability(monkeypatch):
    monkeypatch.setenv(C.FV_SOURCE_ENV, "MID")
    for bk in ({"bid": "0.50", "ask": "0.50"}, {"bid": "0.60", "ask": "0.55"}, {"bid": None, "ask": "0.5"},
               {"bid": "x", "ask": "0.5"}, {}, None):
        assert C.book_mid_p(bk) is None
    assert C.book_mid_p({"bid": "0.40", "ask": "0.43"}) == D("0.415")


def test_mid_one_sided_lone_edge_is_half_spread_minus_allowance():
    p = C.Params()
    inv = {C.UP: (D(0), D(0)), C.DOWN: (D(0), D(0))}
    v = C.one_sided_verdict(side=C.UP, price=D("0.40"), qty=D("1"), inv=inv, rest=[], partner_open=False,
                            p_up=D("0.415"), p_source="BOOK_MID", p_age_s=0.0, params=p)
    assert D(v["lone_edge"]) == D("0.015") - p.adverse_selection_per_share
    assert v["allowed"] is False and v["why"] == "ONE_SIDED_NO_EDGE"
