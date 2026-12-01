"""PMUS_BEST_BID_PAIR_ADMIT with the brain (1 Dec): a pairing bid the
engine admits on pair cost REACHES the brain, which decides COMPLETE / HOLD
/ ADD. Unset PMUS_L5_BRAIN_UNPAIRED_VALUE_USD = the brain's fair-value
model (it may decline); set to the measured value of an unpaired contract =
marginal portfolio economics. Brain off or observing: the admitted pairing
bid stands. Real engine (tests/l5_alloc_world.py). No network, no orders."""
import json
from decimal import Decimal as D

import pytest

from src import pmus_sports_two_sided as M
from tests import l5_alloc_world as W

ATP = "aec-atp-ccc-ddd-2026-11-30"
WIDE = (D("0.44"), D("0.50"))            # NO touch 0.50; held YES at 0.45
ALL = ("brain", "act", "alloc")


def _kinds(out, kind):
    return [json.loads(ln.split(" ", 1)[1]) for ln in out.splitlines()
            if ('"kind":"%s"' % kind) in ln]


def _held(monkeypatch, tmp_path, flags, fair="0.60"):
    """YES 2 @ 0.45 held; fair NO 0.40, so a NO bid at 0.50 fails the fair
    inequality while it would lock a pair at 0.95."""
    e, v, cl, w = W.build(monkeypatch, tmp_path, {ATP: WIDE}, {ATP: fair},
                          flags=flags)
    w["fairs"][ATP] = W.prob(fair, "0")
    M.RN1_PHASE[ATP] = "live"
    W.hold(e, v, ATP, "YES", 2, "0.45", cl.t - 60)
    e.b.m(ATP)["done"] = False
    monkeypatch.setattr(M, "BEST_BID_PAIR_ADMIT", True)
    return e, v, cl, w


def _no(v):
    return [x for x in W.resting(v, ATP) if x[1] == "NO"]


def test_default_unset():
    import os
    if os.getenv("PMUS_L5_BRAIN_UNPAIRED_VALUE_USD") is None:
        assert M.L5_BRAIN_UNPAIRED_VALUE_USD is None


@pytest.mark.parametrize("flags", [(), ("brain",)])
def test_brain_off_or_observing_the_pairing_bid_stands(monkeypatch,
                                                       tmp_path, flags):
    e, v, cl, w = _held(monkeypatch, tmp_path, flags)
    W.tick(e, v, cl, 3)
    no = _no(v)
    assert len(no) == 1 and D(no[0][2]) == D("0.50") and D(no[0][3]) == 2


def test_off_and_observing_send_the_same_orders(monkeypatch, tmp_path):
    out = []
    for i, flags in enumerate([(), ("brain",)]):
        e, v, cl, w = _held(monkeypatch, tmp_path / str(i), flags)
        W.tick(e, v, cl, 4)
        out.append(sorted((x[1], x[2], x[3]) for x in W.resting(v, ATP)))
    assert out[0] == out[1]


def test_acting_brain_on_fair_model_may_decline(monkeypatch, tmp_path,
                                                capsys):
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    W.tick(e, v, cl, 3)
    assert _no(v) == []                  # the fair says NO is not cheap
    d = [x for x in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
         if x.get("admitted")]
    # the candidate reached the brain: it was admitted, then not chosen
    assert any(any(a[0] == "NO" for a in x["admitted"]) for x in d)
    assert all(all(c[0] != "NO" for c in x["chosen"]) for x in d)


def test_acting_brain_completes_on_measured_unpaired_value(
        monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD", D("-0.32"))
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    W.tick(e, v, cl, 3)
    no = _no(v)
    assert len(no) == 1 and D(no[0][2]) == D("0.50") and D(no[0][3]) == 2
    d = [x for x in _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
         if x.get("act") and x["act"].get("inventory_action")]
    assert d and d[0]["act"]["inventory_action"]["action"] in (
        "complete", "both")


def test_acting_brain_holds_when_holding_is_worth_more(monkeypatch,
                                                       tmp_path):
    # an unpaired contract measured at +0.10: the 0.05 pair is not worth it
    monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD", D("0.10"))
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    W.tick(e, v, cl, 3)
    assert _no(v) == []


def test_over_the_pair_cap_never_reaches_the_brain(monkeypatch, tmp_path,
                                                   capsys):
    monkeypatch.setattr(M, "L5_BRAIN_UNPAIRED_VALUE_USD", D("-0.32"))
    e, v, cl, w = _held(monkeypatch, tmp_path, ALL)
    v.books[ATP] = (D("0.44"), D("0.46"))        # NO touch 0.54: 0.99
    W.tick(e, v, cl, 3)
    assert _no(v) == []
    d = _kinds(capsys.readouterr().out, "L5_BRAIN_DECISION")
    assert all(all(a[0] != "NO" for a in x.get("admitted") or [])
               for x in d)
