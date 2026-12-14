"""Exec corrections v2 (default OFF): stale-leg reprice, synchronized opening, continuous completion.
Flags off: propose_set output is identical to the a778abd9 rules (checked against a grid of states)."""
import itertools
import json
from decimal import Decimal as D

import pytest

from src import l5_btc5m_winwin_seed as WW

FLAGS = (WW.STALE_LEG_TICKS_ENV, WW.OPEN_SYNC_ENV, WW.COMPLETION_CONT_ENV)
Z = D("0")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in FLAGS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv(WW.COMPLETION_REPRICE_ENV, "OFF")
    monkeypatch.setenv(WW.POSTPAIR_SIZING_ENV, "LADDER")
    WW.set_size_arm(None)


def cfg():
    return WW.config({WW.PARAMS_ENV: json.dumps({"phased": 2, "two_sided_open": True})})


def run(qty, cost, own, bid, ask, t=60, fills=()):
    o, tr = WW.propose_set(qty=qty, cost=cost, pending=[], fills=list(fills),
                           book={"bid": D(bid), "ask": D(ask)}, t_in_window_s=D(t), cfg=cfg(), own=own)
    return [(x["side"], str(x["price"]), str(x["qty"])) for x in o], tr


STATES = [
    ({"UP": Z, "DOWN": Z}, {"UP": Z, "DOWN": Z}, [("UP", D("0.5"), D("0.30"))]),
    ({"UP": Z, "DOWN": Z}, {"UP": Z, "DOWN": Z}, [("UP", D("0.5"), D("0.30")), ("DOWN", D("0.5"), D("0.55"))]),
    ({"UP": D("1"), "DOWN": Z}, {"UP": D("0.67"), "DOWN": Z}, [("DOWN", D("1"), D("0.22"))]),
    ({"UP": D("1"), "DOWN": D("1")}, {"UP": D("0.29"), "DOWN": D("0.61")}, []),
]


def test_flags_off_is_unchanged_and_flags_off_values_are_ignored(monkeypatch):
    books = [("0.40", "0.42"), ("0.55", "0.57"), ("0.63", "0.65"), ("0.20", "0.22")]
    base = [run(q, c, o, b, a)[0] for (q, c, o), (b, a) in itertools.product(STATES, books)]
    for k, v in ((WW.STALE_LEG_TICKS_ENV, "0"), (WW.STALE_LEG_TICKS_ENV, "x"), (WW.OPEN_SYNC_ENV, "OFF"),
                 (WW.COMPLETION_CONT_ENV, "")):
        monkeypatch.setenv(k, v)
    again = [run(q, c, o, b, a)[0] for (q, c, o), (b, a) in itertools.product(STATES, books)]
    assert base == again


def test_stale_leg_is_repriced_only_with_flag(monkeypatch):
    q, c, own = STATES[0]
    off, _ = run(q, c, own, "0.55", "0.57")
    monkeypatch.setenv(WW.STALE_LEG_TICKS_ENV, "3")
    on, tr = run(q, c, own, "0.55", "0.57")
    assert ("UP", "0.30") in [(s, p) for s, p, _ in off]
    assert all(not (s == "UP" and p == "0.30") for s, p, _ in on)
    assert "UP" in tr.get("stale_leg", {})


def test_open_sync_reprices_both_legs_on_one_book(monkeypatch):
    q, c, own = STATES[0]
    monkeypatch.setenv(WW.OPEN_SYNC_ENV, "ON")
    on, tr = run(q, c, own, "0.40", "0.42")
    assert tr.get("open_sync", {}).get("side") == "UP"
    assert all(p != "0.30" for s, p, _ in on if s == "UP")


def test_completion_continuous_reprices_within_096(monkeypatch):
    q, c, own = STATES[2]
    _, off = run(q, c, own, "0.55", "0.56", t=100)
    monkeypatch.setenv(WW.COMPLETION_CONT_ENV, "ON")
    _, tr = run(q, c, own, "0.55", "0.56", t=100)
    assert off["completion_reprice_mode"] == "OFF" and "completion_reprice" not in off
    assert tr["completion_reprice_mode"] == "C4" and tr["completion_continuous"] is True
    new = D(tr["completion_reprice"]["new_px"])
    assert D("0.22") < new and new + D("0.67") <= D("0.96")
    # the risk check is unchanged: this state (0.67 one-sided > default 0.40) is still refused
    assert tr["why"] == "NO_ADMISSIBLE_SET"
