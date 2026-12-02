"""Simple profile + game pin: a flat, idle pinned game (e.g. no independent
fair for a while) stays selected instead of being released for good
(released flat, a pinned market only came back with PMUS_RN1_RESELECT=1,
default off -- 2 Dec live-run review). Unpinned behaviour is unchanged.
No network, no orders."""
import time

from src import pmus_sports_two_sided as M
from tests.test_pmus_best_bid_20261130 import PROB, bb  # noqa: F401
from tests.test_pmus_best_bid_acq_ladder import _ladder
from tests.test_pmus_sports_continuous_controller import (  # noqa: F401
    SLUG, eng, logged)


def _idle(e, box):
    box["prob"] = None                       # no fair: nothing to quote
    e.step_market(SLUG)
    mk = e.b.m(SLUG)
    mk["idle_since"] = time.time() - 300.0   # quiet for 5 minutes
    e.step_market(SLUG)
    return e.b.m(SLUG)


def test_pinned_game_is_not_released_when_idle(bb, monkeypatch, capsys):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    monkeypatch.setenv("PMUS_RN1_PIN", SLUG)
    mk = _idle(e, box)
    assert not mk.get("done")
    assert logged(capsys, "pinned_market_kept_idle")
    assert not logged(capsys, "released_flat_market")
    assert v.n == 0


def test_unpinned_market_is_still_released_when_idle(bb, monkeypatch,
                                                     capsys):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    monkeypatch.delenv("PMUS_RN1_PIN", raising=False)
    mk = _idle(e, box)
    assert mk.get("done")
    assert logged(capsys, "released_flat_market")


def test_profile_off_pinned_market_released_as_before(bb, monkeypatch,
                                                      capsys):
    e, v, box = bb
    _ladder(monkeypatch, v, n=3)
    monkeypatch.setattr(M, "BEST_BID_ACQ_SIMPLE", False)
    monkeypatch.setenv("PMUS_RN1_PIN", SLUG)
    mk = _idle(e, box)
    assert mk.get("done")
