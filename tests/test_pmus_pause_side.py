"""PMUS_RN1_PAUSE_SIDE: a jump/volatility pause withholds (or, with
RN1_PAUSE_DEPTH, deepens) only the side the move can run over; unknown
direction = both sides, exactly as before. Enabled-mode fixture: no-fair
market (book 0.48/0.50), paying programme."""
import time
from decimal import Decimal as D

from src import pmus_sports_two_sided as M
from src import pmus_sports_phase as PH
from tests.test_pmus_enabled_mode_safety import (  # noqa: F401
    en, quotes, worst)
from tests.test_pmus_sports_continuous_controller import SLUG, resting
from src import pmus_rn1_replica as R


def _vol_pause(e, monkeypatch, direction):
    monkeypatch.setattr(PH, "pause_until",
                        lambda *a, **k: time.time() + 60.0)
    monkeypatch.setattr(e, "_vol", lambda slug, bbo, now: D("0.04"))
    monkeypatch.setattr(e, "rn1_vol_direction", lambda slug, now: direction)
    e._vol_hist = getattr(e, "_vol_hist", None) or {}


def test_helpers():
    assert M.pause_threatened_sides(-1) == {"YES"}
    assert M.pause_threatened_sides(1) == {"NO"}
    assert M.pause_threatened_sides(0) == {"YES", "NO"}
    assert M.pause_threatened_sides(None) == {"YES", "NO"}
    assert M.pause_threatened_sides("x") == {"YES", "NO"}
    a = {"bid": D("0.48"), "ask": D("0.50")}
    assert M.move_direction(a, {"bid": D("0.45"), "ask": D("0.47")}) == -1
    assert M.move_direction(a, {"bid": D("0.50"), "ask": D("0.52")}) == 1
    assert M.move_direction(a, a) == 0
    assert M.move_direction(None, a) == 0


def test_off_is_unchanged_both_sides_withdrawn(en, monkeypatch, capsys):
    e, v, _ = en
    _vol_pause(e, monkeypatch, -1)
    e.step_market(SLUG)
    assert resting(v) == []
    assert quotes(capsys)[-1]["block"] == "vol_pause"


def test_falling_yes_withholds_only_yes(en, monkeypatch, capsys):
    e, v, _ = en
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", True)
    _vol_pause(e, monkeypatch, -1)
    e.step_market(SLUG)
    q = quotes(capsys)[-1]
    assert q["block"] is None
    sides = {s for s, _p, _q in resting(v)}
    assert "YES" not in sides and "NO" in sides
    assert q["pause_depth"]["threatened_sides"] == ["YES"]
    c = worst(e)
    assert c["unmatched"] <= R.RESIDUAL_CAP_USD
    assert c["spend"] <= R.PER_MARKET_USD


def test_rising_yes_withholds_only_no(en, monkeypatch):
    e, v, _ = en
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", True)
    _vol_pause(e, monkeypatch, 1)
    e.step_market(SLUG)
    sides = {s for s, _p, _q in resting(v)}
    assert "NO" not in sides and "YES" in sides


def test_unknown_direction_withholds_both(en, monkeypatch):
    e, v, _ = en
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", True)
    _vol_pause(e, monkeypatch, 0)
    e.step_market(SLUG)
    assert resting(v) == []


def test_with_pause_depth_only_threatened_side_is_deepened(en, monkeypatch):
    e, v, _ = en
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", True)
    monkeypatch.setattr(M, "RN1_PAUSE_DEPTH", True)
    _vol_pause(e, monkeypatch, -1)
    e.step_market(SLUG)
    got = {s: D(p) for s, p, _q in resting(v)}
    if "YES" in got:
        assert D("0.48") - got["YES"] >= D("0.05")   # pause depth 5 ticks
    if "NO" in got:
        assert D("0.50") - got["NO"] < D("0.05")     # normal placement


def test_completion_never_withheld(en, monkeypatch):
    e, v, _ = en
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", True)
    _vol_pause(e, monkeypatch, 1)                     # NO threatened
    mk = e.b.m(SLUG)
    mk["pos"] = {"YES": "2", "NO": "0"}
    mk["cost"] = {"YES": "0.80", "NO": "0"}
    e.step_market(SLUG)
    od = [(o["side"], o.get("stage")) for o in mk["orders"].values()
          if o.get("open")]
    assert ("NO", "two_sided_complete") in od


def test_vol_direction_from_history(en):
    e, _v, _ = en
    now = time.time()
    e._vol_hist = {SLUG: [(now - 10, D("0.50")), (now - 1, D("0.46"))]}
    assert e.rn1_vol_direction(SLUG, now) == -1
    e._vol_hist = {SLUG: [(now - 1, D("0.46"))]}
    assert e.rn1_vol_direction(SLUG, now) == 0


class _WS:
    def status(self):
        return {}

    def set_slugs(self, *_a):
        pass

    def __getattr__(self, _n):
        return lambda *a, **k: None


def test_jump_pause_uses_recorded_jump_direction(en, monkeypatch):
    e, v, _ = en
    monkeypatch.setattr(M, "RN1_PAUSE_SIDE", True)
    monkeypatch.setattr(e, "ws", _WS(), raising=False)
    mk = e.b.m(SLUG)
    mk["jump_pause_until"] = time.time() + 30
    mk["jump_dir"] = 1                                # YES rose: NO threatened
    e.step_market(SLUG)
    sides = {s for s, _p, _q in resting(v)}
    assert "NO" not in sides and "YES" in sides


def test_jump_pause_off_blocks_both(en, monkeypatch, capsys):
    e, v, _ = en
    monkeypatch.setattr(e, "ws", _WS(), raising=False)
    mk = e.b.m(SLUG)
    mk["jump_pause_until"] = time.time() + 30
    mk["jump_dir"] = 1
    e.step_market(SLUG)
    assert resting(v) == []
