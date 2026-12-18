"""PROGRESSIVE OPENING and OPENING ROOM SHRINK through the production runner + controller + EXECUTOR on the
simulated venue (offline). Nothing here is venue evidence."""
from __future__ import annotations

from decimal import Decimal as D

from src import l5_btc5m_execution as X
from src import l5_btc5m_winwin_seed as WW
from tests import test_l5_btc5m_adaptive_open_e2e as AE
from tests import test_l5_btc5m_stage5_scaled_e2e as E

PG = {WW.OPEN_QTY_STRICT_ENV: "ON", WW.ADAPTIVE_OPEN_ENV: "ON", WW.PROGRESSIVE_OPEN_ENV: "1,3"}


def flat_059(t):
    return {"bid": D("0.59"), "ask": D("0.61"), "age_s": 0.1}


def test_first_venue_orders_are_the_first_stage(tmp_path, monkeypatch):
    sim = AE._run(tmp_path, monkeypatch, PG, path=flat_059)
    pl = E.placed(sim)
    assert pl, E.refusals(sim)
    first = [p for p in pl if p["t"] == pl[0]["t"]]
    assert {p["kind"] for p in first} == {"OPEN_2S"} and {p["qty"] for p in first} == {D("1.00")}
    assert sorted(D(str(s["qty"])) for s in sim.venue.sent[:2]) == [D("1.00"), D("1.00")]
    assert all(s["post_only"] is True for s in sim.venue.sent)


def test_lifecycle_expands_by_stage_and_stays_bounded(tmp_path, monkeypatch):
    sim = AE._run(tmp_path, monkeypatch, PG, path=AE.lifecycle(0.10))
    pl = E.placed(sim)
    assert pl and pl[0]["qty"] == D("1.00")
    #: no single expansion order is larger than the stage step (1->3: 2, 3->5: 2)
    exp = [a["expand"] for _t, a, _l in AE.adaptive_traces(sim)
           if isinstance(a, dict) and isinstance(a.get("expand"), dict)]
    for x in exp:
        assert all(D(v) <= D("2.00") for v in x.values())
    AE.assert_bounded(sim)


def test_unset_is_unchanged_on_the_same_path(tmp_path, monkeypatch):
    a = AE._run(tmp_path / "a", monkeypatch, {WW.OPEN_QTY_STRICT_ENV: "ON", WW.ADAPTIVE_OPEN_ENV: "ON"},
                path=flat_059)
    b = AE._run(tmp_path / "b", monkeypatch, {WW.OPEN_QTY_STRICT_ENV: "ON", WW.ADAPTIVE_OPEN_ENV: "ON",
                                              WW.PROGRESSIVE_OPEN_ENV: ""}, path=flat_059)
    assert [(s["side"], str(s["qty"]), str(s["price"])) for s in a.venue.sent] == \
        [(s["side"], str(s["qty"]), str(s["price"])) for s in b.venue.sent]
    assert a.venue.sent and D(str(a.venue.sent[0]["qty"])) == D("5.00")


# ------------------------------------------------------------------ room shrink
def _room(monkeypatch, room):
    """Force ONLY the account loss room figure the real `_scaled_loss_fault` compares against; every other
    check in the whole-set precheck runs unchanged."""
    real = X.Btc5mExecutor._scaled_loss_fault

    def fault(self, market, legs, now, exposure):
        self._step_loss_room = D(room)
        return real(self, market, legs, now, exposure)
    monkeypatch.setattr(X.Btc5mExecutor, "_scaled_loss_fault", fault)


ROOM_ENV = {WW.OPEN_QTY_STRICT_ENV: "ON", WW.ADAPTIVE_OPEN_ENV: "ON", X.OPEN_PAIR_OR_SKIP_ENV: "ON"}


def test_room_refusal_without_switch_sends_nothing(tmp_path, monkeypatch):
    _room(monkeypatch, "1.3134")
    sim = AE._run(tmp_path, monkeypatch, ROOM_ENV, path=flat_059)
    assert sim.venue.sent == []
    assert any("BTC5M_ROOM_WORST_LOSS" in r for r in E.refusals(sim))


def test_room_shrink_places_the_largest_fitting_pair(tmp_path, monkeypatch):
    _room(monkeypatch, "1.3134")
    sim = AE._run(tmp_path, monkeypatch, dict(ROOM_ENV, **{X.OPEN_ROOM_SHRINK_ENV: "ON"}), path=flat_059)
    assert sim.venue.sent, E.refusals(sim)
    q = {D(str(s["qty"])) for s in sim.venue.sent[:2]}
    assert len(q) == 1
    q = q.pop()
    px = max(D(str(s["price"])) for s in sim.venue.sent[:2])
    #: the worst case of the shrunk pair fits the room; never larger than the request
    assert q * px <= D("1.3134") and D("0.01") <= q < D("5") and q % D("0.01") == 0
    tr = [e["winwin_set"].get("open_room_shrink") for e in sim.steps()
          if (e.get("winwin_set") or {}).get("open_room_shrink")]
    assert tr and tr[0]["precheck"] is None and D(tr[0]["to"]) == q


def test_room_shrink_with_progressive_first_stage_needs_no_shrink(tmp_path, monkeypatch):
    _room(monkeypatch, "1.3134")
    sim = AE._run(tmp_path, monkeypatch, dict(ROOM_ENV, **{X.OPEN_ROOM_SHRINK_ENV: "ON",
                                                         WW.PROGRESSIVE_OPEN_ENV: "1,3"}), path=flat_059)
    assert sorted(D(str(s["qty"])) for s in sim.venue.sent[:2]) == [D("1.00"), D("1.00")]


def test_room_too_small_for_any_pair_still_refuses(tmp_path, monkeypatch):
    _room(monkeypatch, "0.004")
    sim = AE._run(tmp_path, monkeypatch, dict(ROOM_ENV, **{X.OPEN_ROOM_SHRINK_ENV: "ON"}), path=flat_059)
    assert sim.venue.sent == []
