"""Log-only Win-Win shadow hook: off by default, never mutates, no order path."""
import copy
import pathlib
import re

from src import sports_winwin_shadow as S

MK = {"pos": {"YES": "5", "NO": "0"}, "cost": {"YES": "2.40", "NO": "0"},
      "orders": {"a": {"open": True, "side": "NO", "px": "0.46", "qty": "5",
                       "filled": "0"}}}
BBO = {"bid": "0.50", "ask": "0.52"}


def test_off_by_default_logs_nothing():
    calls = []
    assert not S.on({})
    S.shadow_pass("aec-x", MK, BBO, lambda *a, **k: calls.append(a), env={})
    assert calls == []


def test_on_logs_and_never_mutates():
    calls = []
    mk = copy.deepcopy(MK)
    r = S.shadow_pass("aec-x", mk, BBO, lambda k, **kw: calls.append((k, kw)),
                      env={S.ENV: "1"})
    assert r is None and mk == MK
    assert calls[0][0] == "WINWIN_SHADOW"
    assert set(calls[0][1]["configs"]) == {"B", "C", "D", "E", "F"}


def test_never_raises_on_bad_input():
    S.shadow_pass("x", {}, {"bid": "junk"}, lambda *a, **k: 1 / 0,
                  env={S.ENV: "1"})


def test_engine_hook_is_log_only():
    src = pathlib.Path("src/pmus_sports_two_sided.py").read_text()
    uses = re.findall(r"WWS\.\w+", src)
    assert set(uses) == {"WWS.on", "WWS.shadow_pass"}
    # its return value is never bound or read
    assert re.search(r"=\s*WWS\.", src) is None
    mod = pathlib.Path("src/sports_winwin_shadow.py").read_text()
    for bad in ("place", "submit", "cancel_order", "post_order", "requests"):
        assert bad not in mod
