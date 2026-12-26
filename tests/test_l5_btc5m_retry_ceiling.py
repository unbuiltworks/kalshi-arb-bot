"""Guard both automatic stale-quote retry paths: sends by the cap, aborted attempts by their own bound."""
import pytest
from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests import test_l5_btc5m_stale_recompute as SR
from tests.test_l5_btc5m_open_stale_fresh_retry import FRAME_AT_02


@pytest.mark.parametrize("general,opening", [("ON", ""), ("", "ON"), (" ON ", "ON")])
@pytest.mark.parametrize("cap", [1, 2])
def test_automatic_retry_respects_attempts(tmp_path, monkeypatch, general, opening, cap):
    """Each run has one pre-send stale stop and then a usable book."""
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    SR.stale_first(monkeypatch, 1)
    run = SR.rig(tmp_path, monkeypatch, FRAME_AT_02, srr=general,
                 env={RUN.OPEN_STALE_RETRY_ENV: opening,
                      X.WINDOW_ORDER_CAP_ENV: str(cap)}).trade()
    # REWRITTEN (owner requirement: an aborted attempt does not spend the
    # send cap in any mode; aborted attempts have their own bound of
    # X.WINDOW_ABORT_LIMIT). The staged revision made an abort spend the cap
    # whenever a retry switch was on; the parent's rule is kept instead.
    retry, = SR.recomputes(run)
    assert len(SR.aborted_rows(run)) == 1
    assert not retry["refused"]
    assert len(run.venue.sent) == cap          # the send cap, exactly
    refused = [w for e in run.steps() for w in (e.get("refused") or ())]
    assert "WINDOW_PRESEND_ABORT_CAP" not in refused
    assert len([x for x in run.ex.orders().values() if not x.get("presend_abort")]) <= cap


@pytest.mark.parametrize("general,opening", [("ON", ""), ("", "ON"), ("ON", "ON")])
def test_automatic_retry_is_bounded_by_the_abort_limit(tmp_path, monkeypatch, general, opening):
    """Every pre-send check refuses. Neither retry path can exceed the bound."""
    monkeypatch.setattr(RUN, "emit", lambda *a, **k: None)
    SR.stale_first(monkeypatch, 10 ** 6)
    run = SR.rig(tmp_path, monkeypatch, FRAME_AT_02, srr=general,
                 env={RUN.OPEN_STALE_RETRY_ENV: opening,
                      RUN.STALE_RECOMPUTE_MAX_PER_WINDOW_ENV: "10",
                      X.WINDOW_ORDER_CAP_ENV: "2"}).trade()
    assert not run.venue.sent
    assert len(SR.aborted_rows(run)) == X.WINDOW_ABORT_LIMIT
    assert len(run.ex.orders()) == X.WINDOW_ABORT_LIMIT
