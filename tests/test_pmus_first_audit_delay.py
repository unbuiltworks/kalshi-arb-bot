"""Time from boot to the first COMPLETE audit (reliability review
2026-12-02, analysis/l5/ops/RELIABILITY_20261202.md).

Sixteen production boots, 30 Nov - 2 Dec: first REWARD_CHECK 123-148 s
after `boot`, first ACCOUNT_AUDIT 227-248 s after it. With
PMUS_TWO_SIDED_AUDIT_MAX_AGE_S set (4500 in production) new exposure is
blocked (audit_stale / pilot_meter_unavailable) until that first audit.
120 s of it is a fixed wait before the first audit round is even due; the
rest is the 1 rps activity walk (~99 pages). The wait is now configurable;
the default is unchanged."""
import time

from src import pmus_sports_two_sided as M
from tests.test_pmus_sports_two_sided import FakeVenue  # noqa: F401


def _due_in(e):
    return e._last_reward + M.REWARD_CHECK_S - time.monotonic()


def test_default_first_audit_wait_is_unchanged(tmp_path):
    assert M.FIRST_AUDIT_DELAY_S == 120.0
    e = M.Engine(FakeVenue(), M.Book(tmp_path / "s.json"))
    assert 118 <= _due_in(e) <= 120


def test_first_audit_can_be_due_at_once(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "FIRST_AUDIT_DELAY_S", 0.0)
    e = M.Engine(FakeVenue(), M.Book(tmp_path / "s.json"))
    assert _due_in(e) <= 0


def test_a_negative_wait_is_clamped(tmp_path, monkeypatch):
    monkeypatch.setattr(M, "FIRST_AUDIT_DELAY_S", -500.0)
    e = M.Engine(FakeVenue(), M.Book(tmp_path / "s.json"))
    assert -1 <= _due_in(e) <= 0
