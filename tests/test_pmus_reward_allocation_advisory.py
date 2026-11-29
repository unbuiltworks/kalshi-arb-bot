import time
from decimal import Decimal as D

from src import pmus_reward_allocation_advisory as RA


class Clk:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t


def _c(slug, cap="1", share="0.5", rate="0.002", period="p1"):
    return RA.candidate(slug, {"pool_rate_usd_s": rate, "period": period},
                        {"capital_usd": cap, "share": share}, 1.8e9)


def _wait(a):
    for _ in range(200):
        if a._thread is None or not a._thread.is_alive():
            return
        time.sleep(0.01)


def test_default_off_and_no_credit():
    assert RA.ON is False
    assert RA.REWARD_CREDIT_USD == 0
    assert "provisional" in RA.DATE_POOLING


def test_candidate_conservative_and_invalid():
    c = _c("a")
    assert c.trading_net_lower == 0 and c.worst_loss == c.capital
    assert c.own_score_lower == D("0.25")
    assert _c("a", period="").verified is False
    assert RA.candidate("x", {}, {}, 0) is None
    assert _c("a", share="1") is None and _c("a", cap="0") is None


def test_background_result_prefers_and_never_drops():
    clk = Clk(); a = RA.Advisor(clk)
    cands = {"a": _c("a", period="pa"), "b": _c("b", cap="5", period="pb")}
    assert a.submit(cands, D("2"), D("2"))
    _wait(a)
    r = a.fresh(D("2"), D("2"))
    assert r and r["slugs"] == ["a"]
    scored = [(0, 0, "b"), (0, 0, "z"), (0, 0, "a")]
    out = RA.prefer(scored, r["slugs"])
    assert out[0][2] == "a" and sorted(out) == sorted(scored)


def test_stale_budget_and_interval_ignored():
    clk = Clk(); a = RA.Advisor(clk)
    a.submit({"a": _c("a")}, D("2"), D("2")); _wait(a)
    assert a.fresh(D("1"), D("2")) is None          # budget shrank
    assert not a.submit({"a": _c("a")}, D("2"), D("2"))  # interval
    clk.t += RA.MAX_AGE_S + 1
    assert a.fresh(D("2"), D("2")) is None          # stale


def test_size_cap_skips(monkeypatch):
    monkeypatch.setattr(RA, "MAX_STATES", 3)
    a = RA.Advisor(Clk())
    cands = {s: _c(s, period=s) for s in "abc"}
    assert not a.submit(cands, D("9"), D("9"))
    assert a.stats["skipped_size"] == 1 and a.fresh(D(9), D(9)) is None


def test_error_result_ignored(monkeypatch):
    def boom(*a, **k): raise ValueError("x")
    monkeypatch.setattr(RA.F, "frontier", boom)
    a = RA.Advisor(Clk())
    a.submit({"a": _c("a")}, D("2"), D("2")); _wait(a)
    assert a.fresh(D("2"), D("2")) is None and a.stats["error"] == 1


def test_late_result_ignored():
    clk = Clk(); a = RA.Advisor(clk)
    a._result = {"slugs": ["a"], "budget": (D(1), D(1)), "started": 0.0,
                 "finished": RA.TIMEOUT_S + 1}
    clk.t = 1.0
    assert a.fresh(D(1), D(1)) is None


def test_controller_hook_orders_only_and_fails_safe(monkeypatch):
    from src import pmus_sports_two_sided as M
    logs = []
    monkeypatch.setattr(M, "log", lambda ev, **k: logs.append((ev, k)))

    class Fake:
        _share_cache = {"b": (0, {"capital_usd": "1", "share": "0.5"})}
        class b:                    # the method lives on the Book
            @staticmethod
            def total_unmatched_all(): return D("0")
    f = Fake()
    rw = {"b": {"pool_rate_usd_s": "0.002", "period": "pb"}}
    scored = [(0, 0, "a"), (1, 0, "b")]
    cls = next(v for v in vars(M).values() if isinstance(v, type)
               and "reward_alloc_advise" in vars(v))
    cls.reward_alloc_advise(f, scored, rw)
    _wait(f._ra_advisor)
    out = cls.reward_alloc_advise(f, scored, rw)
    assert out[0][2] == "b"
    assert sorted(out) == sorted(scored)
    assert any(e == "RN1_REWARD_ALLOC_ADVISORY" and "staleness_s" in k
               for e, k in logs)
    class Bad:
        class b:
            @staticmethod
            def total_unmatched_all(): raise RuntimeError
    assert cls.reward_alloc_advise(Bad(), scored, rw) == scored
