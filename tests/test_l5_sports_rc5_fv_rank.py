"""PMUS_RC4_FV_RANK (default OFF): WARM seats go to markets with a
supported independent fair before reward-only markets; memory only."""
import types

from src import pmus_sports_two_sided as M
from src.pmus_two_sided_ws import TwoSidedWs
from tests.test_l5_hybrid_shadow_e2e import eng, hold, recs  # noqa: F401
from tests.test_pmus_sports_final_gate import g, S1, S2  # noqa: F401
from tests.test_l5_sports_rc4 import Disc


class KR:
    def __init__(self, mapped):
        self.mapped, self.noted = mapped, []

    def ticker(self, s):
        return "KX-" + s if s in self.mapped else None

    def note(self, s):
        self.noted.append(s)


NBA = ["aec-nba-x-y-2026-12-07", "aec-nhl-p-q-2026-12-07"]


def _setup(e, v, monkeypatch, fv_on, okk=(), mapped=()):
    monkeypatch.setattr(M, "RC4_WATCH_SUBSCRIBE", True)
    monkeypatch.setattr(M, "RC4_FUNNEL_FIX", True)
    monkeypatch.setattr(M, "RC4_FV_RANK", fv_on)
    monkeypatch.setattr(M, "RC4_WS_CAP", 3)
    ws = TwoSidedWs(clock=lambda: 100.0, log=lambda *a, **kw: None)
    v.__dict__["ws"] = ws
    e.ws = ws
    atp = ["aec-atp-a%d-2026-12-07" % i for i in range(5)]
    nba = NBA
    e._rl_disc = Disc({s: {"id": s} for s in atp + nba})
    e._rl_scores = {s: (0, {"usd_per_hour": 9.0 - i})
                    for i, s in enumerate(atp)}
    e._rl_scores.update({s: (0, {"usd_per_hour": 0.1}) for s in nba})
    kr = KR(set(mapped))
    e._live_fair = types.SimpleNamespace(
        kalshi=kr, last={s: {"ok": True} for s in okk})
    return ws, atp, nba, kr


def test_off_ranks_by_reward_only(eng, monkeypatch):
    e, v, got, _ = eng
    ws, atp, nba, kr = _setup(e, v, monkeypatch, False, okk=NBA)
    e.drain_ws_events()
    assert ws.wanted() == set(atp[:3]) and kr.noted == []


def test_on_puts_supported_fair_first_then_reward(eng, monkeypatch):
    e, v, got, _ = eng
    ws, atp, nba, kr = _setup(e, v, monkeypatch, True, okk=[NBA[0]],
                              mapped=[NBA[1]])
    e.drain_ws_events()
    # tier 2 (fair ok), tier 1 (mapped), then best reward
    assert e._rc4_tiers["warm"] == [nba[0], nba[1], atp[0]]
    assert set(atp + nba) <= set(kr.noted)        # queued for mapping


def test_on_without_any_fair_keeps_reward_order(eng, monkeypatch):
    e, v, got, _ = eng
    ws, atp, nba, kr = _setup(e, v, monkeypatch, True)
    e.drain_ws_events()
    assert e._rc4_tiers["warm"] == atp[:3]


def test_tier_never_reads_the_network(eng, monkeypatch):
    e, v, got, _ = eng
    _setup(e, v, monkeypatch, True)
    v.gget = lambda *a, **k: (_ for _ in ()).throw(AssertionError("net"))
    assert M.Engine.rc4_fv_tier(e, "aec-nba-x-y-2026-12-07") == 0
