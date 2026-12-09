"""Dynamic sizing observability (dev/l5-btc5m-sizing-diagnostics): the trace
extension must not change any order, and the trace/STEP fields must exist."""
from __future__ import annotations

import copy
import importlib.util
import random
import subprocess
import sys
from pathlib import Path

import pytest

from src import l5_btc5m_controller as C
from src import l5_btc5m_dynamic_sizing as DS
from src import l5_btc5m_runner as R
from tests.test_l5_btc5m_controller import _random_case

ROOT = Path(__file__).resolve().parents[1]
BASE_SHA = "4888d91b"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv(C.CONTROLLER_ENV, "ON")
    monkeypatch.setenv(DS.FLAG_ENV, "ON")
    yield


def _baseline(tmp_path):
    try:
        src = subprocess.run(
            ["git", "show", BASE_SHA + ":src/l5_btc5m_dynamic_sizing.py"],
            cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except Exception:                                          # noqa: BLE001
        pytest.skip("baseline commit not available")
    f = tmp_path / "ds_baseline.py"
    f.write_text(src)
    spec = importlib.util.spec_from_file_location("ds_baseline", f)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ds_baseline"] = mod
    spec.loader.exec_module(mod)
    return mod


def _strip(r):
    return {k: v for k, v in r.items() if k != "dynamic_sizing"}


def _cases():
    rng = random.Random(20261209)
    for i in range(600):
        case = _random_case(rng)
        case.update(p_age_s=1.0, loss_room_usd=["0.2566", "0.05", "1"][i % 3])
        yield case


def test_orders_identical_to_baseline(tmp_path):
    base = _baseline(tmp_path)
    n = 0
    for case in _cases():
        fixed = C._decide_fixed(**copy.deepcopy(case))
        kw = dict(book=case["book"], t_in_window_s=case["t_in_window_s"],
                  inventory=case["inventory"], resting=case["resting"],
                  p_up=case.get("p_up"), p_age_s=1.0,
                  loss_room_usd=case["loss_room_usd"])
        try:
            old = base.apply(copy.deepcopy(fixed), **copy.deepcopy(kw))
        except Exception as exc:                               # noqa: BLE001
            with pytest.raises(type(exc)):
                DS.apply(copy.deepcopy(fixed), **copy.deepcopy(kw))
            continue
        new = DS.apply(copy.deepcopy(fixed), **copy.deepcopy(kw))
        assert _strip(new) == _strip(old)
        if "dynamic_sizing" in old:
            o_tr = old["dynamic_sizing"]["orders"]
            n_tr = new["dynamic_sizing"]["orders"]
            for a, b in zip(o_tr, n_tr):          # old keys keep old values
                assert {k: b[k] for k in a} == a
            n += 1
    assert n > 50


FIELDS = {"q", "raw_edge", "maker_fee", "adverse_allowance",
          "uncertainty_penalty", "robust_edge", "hedge_per_ct", "score",
          "ratio_pre_clamp", "ratio", "time_factor", "inventory_factor",
          "qty_after_multipliers", "depth_visible", "depth_cap",
          "qty_after_depth", "qty_after_floor", "loss_room", "worst_before",
          "worst_after", "qty_after_loss_room", "min_qty", "min_qty_ok",
          "qty_pre_slots"}


def test_trace_fields_and_step_payload():
    from decimal import Decimal as D
    flat = {"UP": {"qty": "0", "cost": "0"}, "DOWN": {"qty": "0", "cost": "0"}}
    book = {"bid": "0.48", "ask": "0.50", "age_s": 0.1,
            "bid_shares": "2", "ask_shares": "300"}
    res = {"action": "X", "why": "X", "evaluation": {}, "orders": [
        C._place("UP", D("0.48"), D("0.20"), "R"),
        C._place("DOWN", D("0.50"), D("0.20"), "R")]}
    out = DS.apply(res, book=book, t_in_window_s=60, inventory=flat,
                   resting=[], p_up="0.50", p_age_s=1.0,
                   loss_room_usd="0.2566")
    ds = out["dynamic_sizing"]
    assert [f["qty"] for f in ds["fixed_counterfactual"]] == ["0.20", "0.20"]
    for tr in ds["orders"]:
        assert FIELDS <= set(tr["components"])
        assert tr["fixed_qty"] == "0.20" and "binding" in tr
    up = ds["orders"][0]["components"]
    assert up["depth_cap"] == "0.2000" and up["depth_visible"] == "2"
    step = R.dynamic_sizing_step_fields({"dynamic_sizing": ds})
    assert step["fixed_counterfactual"][0]["side"] == "UP"
    assert "components" in step["dynamic_sizing"]["orders"][0]
    import json
    json.dumps(step)
    assert R.dynamic_sizing_step_fields({}) == {}
    assert R.dynamic_sizing_step_fields(None) == {}


# ------------------------------------------------ corrected sizer (offline)
from decimal import Decimal as _D  # noqa: E402

_FLAT = {"UP": {"qty": "0", "cost": "0"}, "DOWN": {"qty": "0", "cost": "0"}}
_BOOK = {"bid": "0.48", "ask": "0.50", "age_s": 0.1,
         "bid_shares": "500", "ask_shares": "500"}


def _res(*o):
    return {"action": "X", "why": "X", "evaluation": {}, "orders": list(o)}


def _run_c(r, inv=_FLAT, rest=(), p="0.50", cp=DS.CorrectedParams()):
    return DS.apply_corrected(copy.deepcopy(r), book=_BOOK, t_in_window_s=60,
                              inventory=inv, resting=list(rest), p_up=p,
                              p_age_s=1.0, loss_room_usd="0.2566", cp=cp)


def test_model_switch_parity(monkeypatch, tmp_path):
    """Model unset == CURRENT == baseline apply: decisions byte-identical."""
    base = _baseline(tmp_path)
    for case in list(_cases())[:300]:
        monkeypatch.delenv(DS.MODEL_ENV, raising=False)
        a = C.decide(**copy.deepcopy(case))
        monkeypatch.setenv(DS.MODEL_ENV, "CURRENT")
        b = C.decide(**copy.deepcopy(case))
        assert a == b
        fixed = C._decide_fixed(**copy.deepcopy(case))
        try:
            old = base.apply(copy.deepcopy(fixed), book=case["book"],
                             t_in_window_s=case["t_in_window_s"],
                             inventory=case["inventory"],
                             resting=case["resting"], p_up=case.get("p_up"),
                             p_age_s=1.0, loss_room_usd=case["loss_room_usd"],
                             min_qty=C.Params().min_qty,
                             taker_completion=False, taker={})
        except Exception:                                      # noqa: BLE001
            continue
        assert _strip(a) == _strip(old) or a.get("action") == C.DISABLED


def test_flag_off_ignores_model(monkeypatch):
    monkeypatch.delenv(DS.FLAG_ENV, raising=False)
    monkeypatch.setenv(DS.MODEL_ENV, "CORRECTED")
    rng = random.Random(3)
    for _ in range(200):
        case = _random_case(rng)
        assert C.decide(**copy.deepcopy(case)) == \
            C._decide_fixed(**copy.deepcopy(case))


def test_invalid_model_fails_closed(monkeypatch):
    monkeypatch.setenv(DS.MODEL_ENV, "bogus")
    assert DS.model() == "INVALID"


def test_classify_open_extend_complete():
    z = _D("0")
    flat = {"UP": (z, z), "DOWN": (z, z)}
    assert DS.classify("UP", flat, [])[0] == DS.OPEN
    assert DS.classify("UP", flat, [("DOWN", _D("0.5"), _D("1"))])[0] == DS.OPEN
    long_up = {"UP": (_D("1"), _D("0.5")), "DOWN": (z, z)}
    assert DS.classify("UP", long_up, [])[0] == DS.EXTEND
    assert DS.classify("DOWN", long_up, []) == (DS.COMPLETE, _D("1"))


def test_complete_sized_by_lock_never_over_completes():
    inv = {"UP": {"qty": "0.30", "cost": "0.12"}, "DOWN": {"qty": "0", "cost": "0"}}
    out = _run_c(_res(C._place("DOWN", _D("0.50"), _D("0.20"), "R")), inv=inv)
    tr = out["dynamic_sizing"]["orders"][0]
    assert tr["kind"] == "COMPLETE"
    # lock 1-0.40-0.50=0.10, value 0.08 -> 1.6x clip, capped by unmatched 0.30
    assert [o["qty"] for o in out["orders"]] == [_D("0.30")]
    inv2 = {"UP": {"qty": "0.10", "cost": "0.06"}, "DOWN": {"qty": "0", "cost": "0"}}
    out2 = _run_c(_res(C._place("DOWN", _D("0.50"), _D("0.20"), "R")), inv=inv2)
    assert out2["orders"] == []                 # lock -0.10: refused


def test_open_and_extend_orders():
    r = _res(C._place("UP", _D("0.40"), _D("0.20"), "R"))
    out = _run_c(r, p="0.60")
    assert out["dynamic_sizing"]["orders"][0]["kind"] == "OPEN"
    assert out["orders"][0]["price"] == _D("0.40")
    assert out["orders"][0]["qty"] > 0 and out["orders"][0]["post_only"]
    inv = {"UP": {"qty": "0.40", "cost": "0.16"}, "DOWN": {"qty": "0", "cost": "0"}}
    ext = _run_c(r, inv=inv, p="0.60")
    assert ext["dynamic_sizing"]["orders"][0]["kind"] == "EXTEND"
    assert ext["orders"][0]["qty"] < out["orders"][0]["qty"]   # inventory factor
    assert _run_c(r, p="0.40")["orders"] == []                  # no value


def test_corrected_maker_only_and_caps():
    cross = dict(C._place("UP", _D("0.50"), _D("0.20"), "R"), post_only=False)
    assert _run_c(_res(cross), p="0.90")["orders"] == []
    rng = random.Random(11)
    for _ in range(300):
        case = _random_case(rng)
        case.update(p_age_s=1.0, loss_room_usd="0.2566")
        fixed = C._decide_fixed(**copy.deepcopy(case))
        try:
            out = DS.apply_corrected(copy.deepcopy(fixed), book=case["book"],
                                     t_in_window_s=case["t_in_window_s"],
                                     inventory=case["inventory"],
                                     resting=case["resting"], p_up=case.get("p_up"),
                                     p_age_s=1.0, loss_room_usd="0.2566")
        except Exception:                                      # noqa: BLE001
            continue
        fp = [(o["side"], o["price"], o["qty"]) for o in fixed["orders"] if o["op"] == "PLACE"]
        dp = [(o["side"], o["price"], o["qty"]) for o in out["orders"] if o["op"] == "PLACE"]
        assert len(dp) <= len(fp)
        for s, pz, qq in dp:
            assert any(s == s2 and pz == p2 and qq <= 2 * q2 for s2, p2, q2 in fp)
        assert [o for o in out["orders"] if o["op"] == "CANCEL"] == \
            [o for o in fixed["orders"] if o["op"] == "CANCEL"]
