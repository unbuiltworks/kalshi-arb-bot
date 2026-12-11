"""PMUS_REWARD_SELECT (default off): pure scoring/ranking + engine hook."""
import importlib
import os
import subprocess
import sys

import pytest

from src import pmus_reward_select as RS


def _row(**kw):
    r = {"status": "ok", "reward_payable_usd_h": 0.40, "qty": 2.0,
         "fills_per_contract_h": 1.0, "period": "live", "yes_px": 0.49,
         "no_px": 0.49, "capital_usd": 1.96}
    r.update(kw)
    return r


def test_default_off():
    assert os.getenv("PMUS_REWARD_SELECT") in (None, "", "0")
    assert RS.ON is False and RS.VETO is False


def test_score_components():
    s = RS.score(_row(), 0.5)
    # credited 0.40*0.5 ; fills_h = 1*2*2 = 4 ; resid 4*0.025 ; exec 4*0.002
    assert s["status"] == "ok" and s["phase"] == "live"
    assert s["credited_usd_h"] == pytest.approx(0.20)
    assert s["residual_usd_h"] == pytest.approx(0.10)
    assert s["exec_usd_h"] == pytest.approx(0.008)
    assert s["net_usd_h"] == pytest.approx(0.092)


def test_pair_above_one_costs_and_pregame_residual():
    s = RS.score(_row(yes_px=0.52, no_px=0.50, period="day_of"), 1.0)
    assert s["phase"] == "pregame"
    assert s["exec_usd_h"] == pytest.approx(4 * (0.002 + 0.01))
    assert s["residual_usd_h"] == pytest.approx(4 * 0.150)


def test_unknown_paid_fraction_credits_nothing():
    s = RS.score(_row(), None)
    assert s["credited_usd_h"] == 0.0 and s["net_usd_h"] < 0


def test_bad_rows_are_not_ok():
    assert RS.score(None, 1)["status"] != "ok"
    assert RS.score({"status": "stale_book"}, 1)["status"] == "row:stale_book"
    assert RS.score(_row(qty="x"), 1)["status"].startswith("error:")
    r = _row()
    del r["reward_payable_usd_h"]                    # floor not applied
    assert RS.score(r, 1)["status"] != "ok"


def test_rank_orders_and_never_drops_without_veto():
    sc = [(0, 0, "a"), (0, 0, "b"), (0, 0, "c"), (0, 0, "d")]
    scores = {"a": RS.score(_row(reward_payable_usd_h=0.0), 1),
              "b": RS.score(_row(reward_payable_usd_h=2.0), 1),
              "c": {"status": "row:no_paying_programme"}}
    out = RS.rank(sc, scores, veto=False)
    assert [r[2] for r in out] == ["b", "a", "c", "d"]


def test_veto_drops_negative_but_not_held_or_unscored():
    sc = [(0, 0, "a"), (0, 0, "b"), (0, 0, "h"), (0, 0, "u")]
    neg = RS.score(_row(reward_payable_usd_h=0.0), 1)
    scores = {"a": neg, "h": neg,
              "b": RS.score(_row(reward_payable_usd_h=2.0), 1)}
    out = RS.rank(sc, scores, held=["h"], veto=True)
    assert [r[2] for r in out] == ["b", "h", "u"]


def test_veto_requires_select(monkeypatch):
    monkeypatch.setenv("PMUS_REWARD_SELECT_VETO", "1")
    monkeypatch.delenv("PMUS_REWARD_SELECT", raising=False)
    m = importlib.reload(RS)
    try:
        assert m.VETO is False
    finally:
        monkeypatch.delenv("PMUS_REWARD_SELECT_VETO")
        importlib.reload(RS)


def test_engine_hook_guarded_and_module_not_imported_when_unset():
    src = open("src/pmus_sports_two_sided.py").read()
    i = src.index("scored = self.reward_select_rank(scored)")
    guard = src.rfind("if scored and os.getenv(\"PMUS_REWARD_SELECT\"", 0, i)
    assert 0 < guard < i and i - guard < 400
    assert "import pmus_reward_select" not in src.split(
        "def reward_select_rank")[0]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("PMUS_REWARD_SELECT")}
    code = ("import sys; import src.pmus_sports_two_sided; "
            "print('src.pmus_reward_select' in sys.modules)")
    r = subprocess.run([sys.executable, "-c", code], env=env,
                       capture_output=True, text=True, timeout=120)
    assert r.stdout.strip().endswith("False"), r.stderr[-400:]


def test_engine_method_ranks_and_fails_open():
    from src import pmus_sports_two_sided as T

    class Fake:
        __dict__ = {}

        def sports_active(self):
            return ["h"]

        def rwadj_row(self, slug, now_m, now_t, quote=False):
            pay = {"b": 2.0, "a": 0.0, "h": 0.1}.get(slug)
            if pay is None:
                return {"slug": slug, "status": "no_paying_programme"}
            return dict(_row(reward_model_usd_h=pay, projected_usd=5.0,
                             risk_usd_h=0.0), slug=slug, group="g")

    f = Fake()
    f.__dict__ = {}
    T._PAID_FRACTION.update(v=0.8, t=__import__("time").time())
    sc = [(0, 0, "a"), (0, 0, "u"), (0, 0, "b")]
    out = T.Engine.reward_select_rank(f, sc)
    assert [r[2] for r in out] == ["b", "a", "u"]

    class Broken:
        pass
    assert T.Engine.reward_select_rank(Broken(), sc) is sc
