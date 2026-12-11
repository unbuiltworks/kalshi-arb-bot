"""Boot-time pre-arm watchdog gate (incident 2026-12-11 18:09Z)."""
import inspect
import os

from src import l5_btc5m_runner as R
from src import l5_persistent_mode as P


class Clock:
    def __init__(self):
        self.t = 0.0
        self.sleeps = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


def seq(*xs):
    it = iter(xs)
    last = [xs[-1]]

    def f():
        try:
            last[0] = next(it)
        except StopIteration:
            pass
        v = last[0]
        if isinstance(v, BaseException):
            raise v
        return v
    return f


UNAVAIL = {"ok": False, "reason": "HALT:halt_state_unavailable"}
STALE = {"ok": False, "reason": "HALT:halt_record_stale"}
OK = {"ok": True, "reason": None}
ASSERTED = {"ok": False, "reason": "HALT:halt_asserted"}


def _state_file(tmp_path, monkeypatch):
    p = str(tmp_path / "state.json")
    monkeypatch.setenv(P.STATE_PATH_ENV, p)
    return p


def test_watchdog_restarting_at_boot_refuses_without_latch(tmp_path, monkeypatch):
    p = _state_file(tmp_path, monkeypatch)
    c = Clock()
    out = R.prearm_watchdog_gate(seq(UNAVAIL), wait_s=120, poll_s=5,
                                 sleep=c.sleep, clock=c.now)
    assert out["verdict"] == "REFUSE"
    assert out["reason"] == "HALT:halt_state_unavailable"
    assert out["latch_written"] is False
    assert not os.path.exists(p)            # nothing written at all


def test_watchdog_recovers_within_bound_arms():
    c = Clock()
    out = R.prearm_watchdog_gate(seq(UNAVAIL, STALE, OK), wait_s=120,
                                 poll_s=5, sleep=c.sleep, clock=c.now)
    assert out["verdict"] == "ARM_OK" and out["attempts"] == 3


def test_watchdog_healthy_arms_immediately():
    c = Clock()
    out = R.prearm_watchdog_gate(seq(OK), sleep=c.sleep, clock=c.now)
    assert out["verdict"] == "ARM_OK" and c.sleeps == []


def test_exception_is_retried_then_refused():
    c = Clock()
    out = R.prearm_watchdog_gate(seq(RuntimeError("x")), wait_s=20, poll_s=5,
                                 sleep=c.sleep, clock=c.now)
    assert out["verdict"] == "REFUSE"
    assert out["reason"].startswith("HALT_UNREADABLE")


def test_halt_asserted_at_boot_passes_through_to_existing_path():
    c = Clock()
    out = R.prearm_watchdog_gate(seq(ASSERTED), sleep=c.sleep, clock=c.now)
    assert out["verdict"] == "PASSTHROUGH" and c.sleeps == []
    out = R.prearm_watchdog_gate(seq({"ok": False, "reason": "HALT:env_halt"}),
                                 sleep=c.sleep, clock=c.now)
    assert out["verdict"] == "PASSTHROUGH"


def test_wait_is_bounded():
    c = Clock()
    out = R.prearm_watchdog_gate(seq(STALE), wait_s=120, poll_s=5,
                                 sleep=c.sleep, clock=c.now)
    assert out["verdict"] == "REFUSE"
    assert c.t <= 120 and sum(c.sleeps) <= 120
    c2 = Clock()
    R.prearm_watchdog_gate(seq(STALE), wait_s=10 ** 9, poll_s=5,
                           sleep=c2.sleep, clock=c2.now)
    assert c2.t <= R.PREARM_WAIT_MAX_S


def test_wait_env_parsing():
    assert R.prearm_wait_s({}) == 120.0
    assert R.prearm_wait_s({R.PREARM_WAIT_ENV: "30"}) == 30.0
    assert R.prearm_wait_s({R.PREARM_WAIT_ENV: "junk"}) == 120.0
    assert R.prearm_wait_s({R.PREARM_WAIT_ENV: "-1"}) == 120.0
    assert R.prearm_wait_s({R.PREARM_WAIT_ENV: "99999"}) == R.PREARM_WAIT_MAX_S


def test_unreadable_after_arming_still_latches():
    # the armed loop's latch is unchanged: an unreadable halt is not ok and
    # the loop writes HALTED and unwinds on it
    assert R.shared_halt("")["ok"] is False
    assert R.shared_halt("http://127.0.0.1:9/halt")["ok"] is False
    src = inspect.getsource(R.main)
    i = src.index('wd = shared_halt((os.getenv(HALT_URL_ENV) or "").strip())')
    tail = src[i:i + 400]
    assert "PMODE.HALTED" in tail and 'why="WATCHDOG:%s"' in tail
    # and the pre-arm gate runs before the ceremony, refusing with return 0
    assert src.index("prearm_watchdog_gate(") < src.index("PMODE.enter_armed(")
