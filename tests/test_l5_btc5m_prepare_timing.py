"""No network. Timing belongs to the existing opt-in latency detail."""
import pytest

from src import l5_btc5m_c6_timing as LAT
from tests import test_l5_btc5m_open_presend_redecide as RD


@pytest.mark.parametrize("detail", [False, True])
def test_original_and_repriced_legs_are_visible(tmp_path, monkeypatch, detail):
    monkeypatch.setenv(LAT.MEASURE_ENV, "ON")
    monkeypatch.setenv(LAT.DETAIL_ENV, "ON" if detail else "OFF")
    dec, judge = RD.e2e_books()[0]
    sim, sc, _ = RD.run(tmp_path, monkeypatch, flag="ON", decisions=[dec],
                        presend=[judge] * 4)
    first = sim.steps()[0]
    assert first["open_redecide"]["placed"]
    assert len(RD.aborted(sim)) == 2
    assert sorted([e[2] for e in sc.events if e[0] == "submit"][:2]) == ["DOWN", "UP"]
    timing = first["latency"]
    if not detail:
        assert "prepare" not in timing
        return
    rows = timing["prepare"]
    for side in ("UP", "DOWN"):
        assert [r["phase"] for r in rows if r["side"] == side] == [
            "start", "account_start", "account_done", "loss_checks",
            "claim", "reserve", "ledger", "saved"] * 2
    assert [r["phase"] for r in rows if r["side"] is None] == [
        "pair_ready", "repricing", "pair_ready", "pair_dispatch"]
    assert all(set(r) == {"decision", "side", "elapsed_s", "phase"} for r in rows)
    assert all(r["decision"] == 1 for r in rows)
    assert len(timing["submit_legs"]) == 2


def test_bounded_diagnostic_and_bad_clock_are_inert(monkeypatch):
    from types import SimpleNamespace
    ex = SimpleNamespace()
    LAT.note_prepare(ex, "ignored")
    assert not vars(ex)
    rec = {"submit_legs": [], "decision_t": 100., "decisions": 2}
    ex._lat = {"step": rec}
    def fail():
        raise RuntimeError("clock unavailable")
    monkeypatch.setattr(LAT, "wall", fail)
    LAT.note_prepare(ex, "ignored")
    monkeypatch.setattr(LAT, "wall", lambda: 99.)
    LAT.note_prepare(ex, "ignored")
    assert "prepare" not in rec
    monkeypatch.setattr(LAT, "wall", lambda: 100.75)
    for _ in range(100):
        LAT.note_prepare(ex, "start", "other")
    assert rec["prepare"] == [
        dict(phase="start", side=None, decision=2, elapsed_s=.75)] * 64
