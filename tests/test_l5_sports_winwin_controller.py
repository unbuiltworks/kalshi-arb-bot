"""Sports Win-Win controller (shadow, default OFF) + replay harness."""
import ast
import importlib.util
from decimal import Decimal as D
from pathlib import Path

from src import l5_sports_winwin_controller as WC

ROOT = Path(__file__).resolve().parents[1]
CFG = WC.config({})


def _replay():
    p = ROOT / "analysis/l5/sports/winwin/controller_replay.py"
    spec = importlib.util.spec_from_file_location("wc_replay", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_flag_default_off():
    assert not WC.enabled({})
    assert WC.enabled({"PMUS_SPORTS_WINWIN_CONTROLLER": "1"})


def test_no_order_path_imports():
    src = (ROOT / "src/l5_sports_winwin_controller.py").read_text()
    names = set()
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Import):
            names |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            names.add(n.module or "")
    assert names <= {"__future__", "itertools", "os", "decimal", "typing"}


def test_vector_and_classify():
    pos, cost = {"YES": D(10), "NO": D(0)}, {"YES": D("5"), "NO": D(0)}
    assert WC.vector(pos, cost) == {"YES": D(5), "NO": D(-5)}
    assert WC.classify(pos, cost, "NO", D("0.4")) == "COMPLETE"
    assert WC.classify(pos, cost, "YES", D("0.4")) == "AVG_DOWN"
    assert WC.classify(pos, cost, "YES", D("0.6")) == "EXTEND"
    assert WC.classify({}, {}, "YES", D("0.6")) == "OPEN"


def test_avg_down_refused_without_fair():
    pos, cost = {"YES": D(2), "NO": D(0)}, {"YES": D("1.0"), "NO": D(0)}
    e = WC.evaluate(pos, cost, {"side": "YES", "px": "0.40", "qty": "1"})
    assert e["role"] == "AVG_DOWN" and e["decision"] == "REFUSE"
    assert "avgdown_unproven" in e["reason"]


def test_avg_down_admitted_only_when_payoff_improves():
    pos, cost = {"YES": D(2), "NO": D(0)}, {"YES": D("1.0"), "NO": D(0)}
    # strong conservative edge: EV 2*(0.9-0.4)=1.0 beats floor loss 0.8
    ok = WC.evaluate(pos, cost, {"side": "YES", "px": "0.40", "qty": "2"},
                     fair=(D("0.9"), D("0.9")))
    assert ok["decision"] == "KEEP", ok
    # weak edge: EV 2*(0.45-0.4)=0.1 < floor loss 0.8 -> refused
    bad = WC.evaluate(pos, cost, {"side": "YES", "px": "0.40", "qty": "2"},
                      fair=(D("0.45"), D("0.45")))
    assert bad["decision"] == "REFUSE"
    assert "payoff_not_improved" in bad["reason"]


def test_completion_raises_floor_and_excess_rejudged():
    pos, cost = {"YES": D(5), "NO": D(0)}, {"YES": D("2.5"), "NO": D(0)}
    e = WC.evaluate(pos, cost, {"side": "NO", "px": "0.45", "qty": "5"})
    assert e["decision"] == "KEEP" and D(e["floor_after"]) > D(e["floor_before"])
    # 8 NO: 5 equalise, 3 excess are an extend of NO judged on limits
    tight = WC.config({"PMUS_SPORTS_WINWIN_MAX_IMBALANCE": "1"})
    e2 = WC.evaluate(pos, cost, {"side": "NO", "px": "0.45", "qty": "8"},
                     cfg=tight)
    assert e2["decision"] == "SHRINK" and D(e2["qty"]) == 5


def test_asymmetric_completion_allowed_partial():
    pos, cost = {"YES": D(10), "NO": D(0)}, {"YES": D("5"), "NO": D(0)}
    e = WC.evaluate(pos, cost, {"side": "NO", "px": "0.45", "qty": "3"})
    assert e["decision"] == "KEEP"          # no forced full pairing


def test_taker_limited_to_visible_depth_and_fee_counted():
    pos, cost = {"YES": D(5), "NO": D(0)}, {"YES": D("2.5"), "NO": D(0)}
    book = {"NO": {"asks": [(D("0.45"), D("2")), (D("0.50"), D("9"))]}}
    e = WC.evaluate(pos, cost, {"side": "NO", "px": "0.45", "qty": "5",
                                "taker": True}, book=book)
    assert D(e["qty"]) == 2 and e["depth_limited"] == "2"
    fee = WC.fee(D("0.45"), D(2), True, CFG)
    assert fee > 0
    assert D(e["vector_after"]["NO"]) == 2 - (D("2.5") + D("0.9") + fee)
    none = WC.evaluate(pos, cost, {"side": "NO", "px": "0.40", "qty": "5",
                                   "taker": True}, book=book)
    assert none["decision"] == "REFUSE" and none["reason"] == "not_executable"


def test_outstanding_orders_worst_corner():
    pos, cost = {"YES": D(2), "NO": D(2)}, {"YES": D("1"), "NO": D("0.9")}
    out = [{"side": "YES", "px": "0.5", "qty": "4"}]
    w = WC.worst_case(pos, cost, out, CFG)
    assert w["floor"] == D(2) - D("3.9")        # YES order fills, NO wins
    # the max-loss limit sees the outstanding order: an extend is refused
    cfg = WC.config({"PMUS_SPORTS_WINWIN_MAX_LOSS_USD": "1.5"})
    e = WC.evaluate(pos, cost, {"side": "YES", "px": "0.5", "qty": "2"},
                    outstanding=out, cfg=cfg)
    assert e["decision"] == "REFUSE" and "max_loss" in e["reason"]


def test_rewards_never_in_score():
    pos, cost = {"YES": D(5), "NO": D(0)}, {"YES": D("2.5"), "NO": D(0)}
    a = WC.decide(pos, cost, candidates=[{"side": "YES", "px": "0.4",
                                          "qty": "2"}])
    b = WC.decide(pos, cost, candidates=[{"side": "YES", "px": "0.4",
                                          "qty": "2"}],
                  credited_reward_usd="100")
    assert a["action"] == b["action"] == "HOLD"
    assert b["reward_in_score"] is False
    assert b["reward_credited_usd_separate"] == "100"


def test_decide_prefers_floor_raising_completion():
    pos, cost = {"YES": D(5), "NO": D(0)}, {"YES": D("2.5"), "NO": D(0)}
    book = {"YES": {"bids": [(D("0.48"), D(10))], "asks": [(D("0.50"), 1)]},
            "NO": {"bids": [(D("0.50"), D(10))], "asks": [(D("0.52"), 1)]}}
    d = WC.decide(pos, cost, book=book, clip="2")
    assert d["action"] == "BUY" and d["chosen"]["side"] == "NO"
    assert d["shadow_only"] is True


# ------------------------------------------------------------------ replay
def test_replay_reproduces_historical_and_never_invents_fills():
    R = _replay()
    rows = R.load()
    assert len(rows) == 233
    pf, mk, pr = R.run(rows)
    s = R.summarize(pf, mk, pr)
    h = s["historical"]
    assert round(h["net"], 2) == -21.31
    assert round(h["matched"], 2) == 4.84 and round(h["residual"], 2) == -26.15
    for f in pf:
        assert D(f["kept"]) <= D(f["qty"])        # only KEEP/SHRINK/REFUSE
    assert s["label"].startswith("REPLAY (not realized)")
    # pinned replay figure (regression): change only with a reviewed reason
    assert round(s["controller_replay"]["net"], 2) == -10.45


def test_replay_refuses_never_executable_completion():
    R = _replay()
    ev = {("m", "NO"): [("2026-11-22T02:00", D("0.45"))]}
    assert not R.executable(ev, "m", "NO", D("0.40"), "2026-11-22T01:00")
    assert not R.executable(ev, "m", "NO", D("0.50"), "2026-11-22T03:00")
    assert not R.executable(ev, "m", "YES", D("0.99"), "2026-11-22T01:00")
    assert R.executable(ev, "m", "NO", D("0.45"), "2026-11-22T01:00")
