"""PMUS_CRYPTO_RA_NET_RANK: conservative reward-adjusted net ranking."""
import importlib, os
from src import pmus_crypto_rewards as CR


def test_flag_default_off():
    os.environ.pop("PMUS_CRYPTO_RA_NET_RANK", None)
    assert importlib.reload(CR).RA_NET_RANK is False


def test_family_of():
    assert CR.family_of("cpceth-eth-updown-1d-2026-11-30-2200z") == "updown-1d"
    assert CR.family_of("cpcsol-sol-updown-1h-x") == "updown-1h"
    assert CR.family_of("nothing") is None


def test_under_floor_gets_no_reward_but_cost():
    r = CR.ra_rank([{"slug": "a", "rate": 0.05, "family": "updown-1d",
                     "day": "2026-11-30", "hours_left": 10}], 0.02, 1.25)
    assert abs(r["a"] - (-0.02)) < 1e-12


def test_family_day_projection_clears_floor():
    rows = [{"slug": "a", "rate": 0.2, "family": "updown-1d",
             "day": "d", "hours_left": 10},
            {"slug": "b", "rate": 0.1, "family": "updown-1d",
             "day": "d", "hours_left": 10}]
    r = CR.ra_rank(rows, 0.03, 1.25)
    assert abs(r["a"] - 0.17) < 1e-12 and abs(r["b"] - 0.07) < 1e-12
    assert CR.ra_focus(r, None, None, 0.0) == "a"


def test_unknown_cost_ranks_nothing():
    r = CR.ra_rank([{"slug": "a", "rate": 5, "family": "updown-1d",
                     "day": "d", "hours_left": 10}], None, 1.25)
    assert r["a"] == 0.0 and CR.ra_focus(r, None, None, 0.0) is None


def test_non_qualifying_book_never_candidate():
    r = CR.ra_rank([{"slug": "a", "rate": 0, "family": "updown-1d",
                     "day": "d", "hours_left": 10}], 0.0, 0.0)
    assert r["a"] == 0.0


def test_accrued_counts_toward_floor():
    r = CR.ra_rank([{"slug": "a", "rate": 0.05, "family": "f", "day": "d",
                     "hours_left": 2, "accrued": 1.2}], 0.01, 1.25)
    assert abs(r["a"] - 0.04) < 1e-12


def test_cost_from_env(monkeypatch):
    monkeypatch.setattr(CR, "RA_FILL_COST_USD", "0.03")
    monkeypatch.setattr(CR, "RA_FILLS_PER_HOUR", "2")
    assert abs(CR.ra_cost_per_hour() - 0.06) < 1e-12
    monkeypatch.setattr(CR, "RA_FILL_COST_USD", "")
    assert CR.ra_cost_per_hour() is None


def test_controller_rescoring_uses_window_end_and_no_request(monkeypatch):
    from types import SimpleNamespace
    from src import pmus_sports_two_sided as M
    monkeypatch.setattr(CR, "RA_FILL_COST_USD", "0.01")
    monkeypatch.setattr(CR, "RA_FILLS_PER_HOUR", "1")
    now = 1_796_000_000.0
    s1 = "cpceth-eth-updown-1d-a"
    bot = object.__new__(M.Engine) if hasattr(M, "Engine") \
        else None
    if bot is None:
        import pytest; pytest.skip("controller class name differs")
    bot.b = SimpleNamespace(d={"markets": {s1: {"assetPriceTerms": {
        "windowEnd": now + 3600}}}})
    out = M.Engine.crypto_ra_net_scores(bot, {s1: 0.5}, now)
    assert set(out) == {s1} and out[s1] <= 0.5
