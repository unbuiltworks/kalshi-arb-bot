"""Opt-in for mechanism tests only. The admission harness never imports this."""
import pytest

from src import l5_btc5m_execution as X
from src import l5_btc5m_runner as RUN
from tests.test_l5_btc5m_runner import LiveVenue


@pytest.fixture(autouse=True)
def research_session(monkeypatch):
    """Start only a scripted venue with clean settings. Apply experimental
    inputs after simulated startup, never as evidence of live readiness.
    """
    start = RUN.Session.start

    def scripted_start(session):
        if not isinstance(session.t, LiveVenue):
            raise AssertionError("research test needs the scripted venue")
        with monkeypatch.context() as scoped:
            for key in X.OPEN_EXPERIMENTS:
                scoped.delenv(key, raising=False)
            return start(session)

    monkeypatch.setattr(RUN.Session, "start", scripted_start)
