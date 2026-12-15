"""L5_BTC5M_MH_OPEN_REF_BID (exact "ON"; default OFF): the maker-hybrid OPENING rests open_ticks_below (2) under
each side's BEST BID on every spread (owner acceptance criterion 1). OFF: unchanged (mid - 2; best bid - 2 only on
a one-tick spread). Pure checks + all-off / non-enabling parity against base 64a31756 on the seven maker-hybrid
sim scenarios (the completion-priority parity driver). Offline."""
from __future__ import annotations

import random
from decimal import Decimal as D

import pytest

from src import l5_btc5m_maker_hybrid as MH
from tests import test_l5_btc5m_completion_priority_parity as CPP

ENV = MH.OPEN_REF_BID_ENV


def _cfg(on):
    env = {MH.ENV: "YES"}
    if on is not None:
        env[ENV] = on
    return MH.config(env)


def _book(bid, ask):
    return {"bid": D(bid), "ask": D(ask), "age_s": 0.1}


def test_switch_is_exact_on():
    assert MH.open_ref_bid_on({}) is False
    for v in ("on", "1", "YES", "true", "ON2", ""):
        assert MH.open_ref_bid_on({ENV: v}) is False, v
    assert MH.open_ref_bid_on({ENV: " ON "}) is True


def test_off_config_is_byte_identical():
    assert _cfg(None) == _cfg("on") == _cfg("YES") == dict(MH.DEFAULTS)
    assert "open_ref_bid" not in _cfg(None)
    assert _cfg("ON")["open_ref_bid"] is True


@pytest.mark.parametrize("bid,ask,want_up,want_dn", [
    ("0.49", "0.51", "0.47", "0.47"),        # 2-tick spread: OFF gives 0.48 / 0.48 (mid - 2)
    ("0.48", "0.51", "0.46", "0.47"),        # 3-tick spread
    ("0.49", "0.50", "0.47", "0.48"),        # 1-tick spread (OFF already bid - 2)
    ("0.45", "0.47", "0.43", "0.51"),        # the 1405z decision book
    ("0.42", "0.46", "0.40", "0.52"),        # 4-tick
])
def test_on_opening_is_best_bid_minus_two_on_wide_and_one_tick_books(bid, ask, want_up, want_dn):
    px, tr = MH.opening_prices_for(_cfg("ON"), _book(bid, ask))
    assert px == {"UP": D(want_up), "DOWN": D(want_dn)}, tr
    assert tr["reference"] in ("BEST_BID", "BEST_BID_ONE_TICK_SPREAD")
    assert all(px[s] < (D(ask) if s == "UP" else 1 - D(bid)) for s in px)   # never at/through the ask


def test_opening_prices_itself_is_untouched():
    """OFF dispatches to the release's `opening_prices`, whose code is unchanged (bytecode-checked vs base in
    tests/test_l5_btc5m_maker_hybrid.py::test_off_mode_parity_with_the_base_commit_on_randomized_states)."""
    b = _book("0.49", "0.51")
    assert MH.opening_prices_for(_cfg(None), b) == MH.opening_prices(_cfg(None), b)
    assert MH.opening_prices(_cfg("ON"), b)[0] == {"UP": D("0.48"), "DOWN": D("0.48")}


def test_off_unchanged_on_random_books():
    """OFF / non-enabling: the opening price is the release's (mid - 2, bid - 2 on a one-tick spread)."""
    rng = random.Random(7)
    for _ in range(3000):
        b = D(rng.randint(30, 68)) / 100
        a = b + D(rng.randint(1, 6)) / 100
        for v in (None, "on", "YES"):
            px, tr = MH.opening_prices_for(_cfg(v), _book(str(b), str(a)))
            if px is None:
                continue
            one = a - b <= D("0.01")
            ref = {"UP": b if one else (a + b) / 2, "DOWN": (1 - a) if one else 1 - (a + b) / 2}
            for s in px:
                want = MH.floor_cent(ref[s] - D("0.02"))
                assert px[s] == want or tr.get("shaded_for_pair_ceiling"), (b, a, s, px, tr)


def test_on_never_above_off_and_never_outside_the_band_or_ceiling():
    rng = random.Random(11)
    for _ in range(3000):
        b = D(rng.randint(30, 68)) / 100
        a = b + D(rng.randint(1, 6)) / 100
        off, _ = MH.opening_prices_for(_cfg(None), _book(str(b), str(a)))
        on, tr = MH.opening_prices_for(_cfg("ON"), _book(str(b), str(a)))
        assert (off is None) == (on is None) or tr.get("why") in ("OPEN_PRICE_INVALID",)
        if on is not None and off is not None:
            assert all(on[s] <= off[s] for s in on)
            assert on["UP"] + on["DOWN"] <= D("0.96")


def test_all_off_and_non_enabling_parity_with_base_64a31756(tmp_path, monkeypatch):
    ns = CPP._driver_ns()
    unset = ns["run_all"](tmp_path / "unset", monkeypatch)
    for v in ("on", "YES", "1"):
        assert ns["run_all"](tmp_path / ("n" + v), monkeypatch, extra_env={ENV: v}) == unset, v
    base = CPP._base_run(tmp_path)
    if base is None:
        pytest.skip("base commit 64a31756 not available to git here")
    assert sorted(base) == sorted(unset)
    for name in unset:
        assert unset[name] == base[name], name
