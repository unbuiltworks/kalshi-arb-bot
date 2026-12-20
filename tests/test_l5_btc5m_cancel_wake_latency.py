"""Confirmed-cancel wake LATENCY (#259), 15:00 wake switches (OWN_FILL_WAKE + CANCEL_EVENT ON): the order update
naming the cancel-pending order starts the reconciliation step within one wake slice (0.1 s) plus the runner's
MIN_GAP; with the flag off the step waits for the scheduled deadline. Uses the existing runner fixture."""
import pytest
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_own_fill_cancel_event as CE


@pytest.mark.parametrize("t_ev", [5.2, 6.3, 8.9])
def test_cancel_event_wakes_within_one_slice(tmp_path, monkeypatch, t_ev):
    r, vid = CE._pending(tmp_path, monkeypatch, "ON")
    gap = float(RUN.wake_config().get("min_interval_s") or 0)
    r.at(t_ev, lambda: r.session.note_order_event(vid, "CANCELLED"))
    fl = CE._wait(r)
    lat = r.t() - t_ev
    print("t_ev", t_ev, "woke", r.t(), "latency", round(lat, 3), "min_gap", gap)
    assert fl["steps"] == 1 and fl["early"]["why"] == [RUN.HINT_ORDER_EVENT]
    #: bounded by one wake slice once MIN_GAP since the last step has elapsed (6.3, 8.9 s), and by
    #: MIN_GAP + one slice when the event lands right after the cancel's own step (5.2 s -> 6.1 s)
    assert 0 <= lat <= gap + RUN.WAKE_SLICE_S + 1e-9
    if t_ev >= 6.0:
        assert lat <= RUN.WAKE_SLICE_S + 1e-9
    assert r.calls == []                      # the wake books nothing; the step's own poll reconciles


def test_flag_off_waits_for_deadline(tmp_path, monkeypatch):
    r, vid = CE._pending(tmp_path, monkeypatch, None)
    r.at(6.3, lambda: r.session.note_order_event(vid, "CANCELLED"))
    CE._wait(r)
    assert r.t() == pytest.approx(10.0)       # 3.7 s later without the flag
